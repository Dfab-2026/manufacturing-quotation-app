/** Coalesces unsent draft revisions and retries only idempotent workspace sync.
 * The browser's IndexedDB remains the durable source while cloud sync is pending.
 * Explicit final quotation writes are deliberately not retried by this queue.
 */
type Job = () => Promise<void>;
type Entry = {job?: Job; running?: Promise<void>; timer?: ReturnType<typeof setTimeout>; failures:number; notBefore:number; cancelled:boolean};
export type SyncState = "pending" | "syncing" | "synced" | "deferred" | "failed";
export class WorkspaceSyncQueue {
  private entries = new Map<string, Entry>();
  private pauseUntil = 0;
  private readonly notify:(id:string,state:SyncState,message?:string)=>void;
  private readonly debounceMs:number;
  private readonly retryBaseMs:number;
  constructor(notify:(id:string,state:SyncState,message?:string)=>void,debounceMs=5000,retryBaseMs=60000) {this.notify=notify;this.debounceMs=debounceMs;this.retryBaseMs=retryBaseMs;}
  enqueue(id:string,job:Job) {
    let e=this.entries.get(id);
    if(!e) { e={failures:0,notBefore:0,cancelled:false};this.entries.set(id,e); }
    if(e.cancelled) return;
    e.job=job;
    this.notify(id,e.failures?"deferred":"pending");
    if(!e.running) this.schedule(id,e);
  }
  private schedule(id:string,e:Entry) {
    if(e.timer) clearTimeout(e.timer);
    if(!e.job || e.cancelled) return;
    e.timer=setTimeout(()=>{e.timer=undefined;void this.run(id,e);},Math.max(this.debounceMs,e.notBefore-Date.now(),this.pauseUntil-Date.now()));
  }
  private async run(id:string,e:Entry) {
    if(e.cancelled || !e.job || e.running) return;
    if(Date.now()<Math.max(e.notBefore,this.pauseUntil)){this.schedule(id,e);return;}
    const job=e.job; e.job=undefined;
    this.notify(id,"syncing");
    const running=Promise.resolve().then(job);
    e.running=running;
    try {
      await running; e.failures=0;e.notBefore=0;
      if(!e.cancelled&&!e.job) this.notify(id,"synced");
    } catch(err) {
      if(!e.cancelled) {
        const error=err as {status?:number;retryAfterMs?:number;message?:string};
        // A malformed payload or permission denial is not a quota retry.
        const permanent=Boolean(error?.status && error.status>=400 && error.status<500 && ![408,429].includes(error.status));
        if(permanent && !e.job){
          this.notify(id,"failed",error.message||"Cloud sync rejected. Check configuration and reopen the draft.");
          return;
        }
        // Do not replace newer pending edits with the failed older version.
        e.job=e.job||job;
        e.failures++;
        const retryAfter=Math.max(0,error?.retryAfterMs||0);
        const delay=Math.max(retryAfter,Math.min(900000,this.retryBaseMs*2**Math.min(e.failures-1,8)));
        e.notBefore=Date.now()+delay;
        if(error?.status===429||error?.status===503) this.pauseUntil=Math.max(this.pauseUntil,e.notBefore);
        this.notify(id,"deferred",error?.message||"Cloud sync failed");
      }
    } finally {
      e.running=undefined;
      if(!e.cancelled && e.job) this.schedule(id,e);
      else if(this.entries.get(id)===e) this.entries.delete(id);
    }
  }
  async cancel(id:string) {
    const e=this.entries.get(id);if(!e)return;
    e.cancelled=true;e.job=undefined;if(e.timer)clearTimeout(e.timer);
    await e.running?.catch(()=>undefined);
    if(this.entries.get(id)===e)this.entries.delete(id);
  }
  dispose(){for(const id of this.entries.keys())void this.cancel(id);}
}
