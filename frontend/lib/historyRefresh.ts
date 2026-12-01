/** Coalesce history reads and respect server cooldown without masking failures. */
export class HistoryRefresh<T> {
  private pending: Promise<T> | null = null;
  private blockedUntil = 0;
  private lastError: unknown;
  private now: () => number;
  constructor(now = Date.now) { this.now = now; }
  run(load: () => Promise<T>): Promise<T> {
    if (this.pending) return this.pending;
    if (this.now() < this.blockedUntil) return Promise.reject(this.lastError);
    this.pending = Promise.resolve().then(load).then(value => {
      this.blockedUntil = 0;
      this.lastError = undefined;
      return value;
    }).catch(error => {
      const info = error as {status?: number; retryAfterMs?: number} | null;
      if (info?.status === 429 || info?.status === 503) {
        this.blockedUntil = this.now() + Math.max(1000, info.retryAfterMs || 60000);
        this.lastError = error;
      }
      throw error;
    }).finally(() => { this.pending = null; });
    return this.pending;
  }
}
