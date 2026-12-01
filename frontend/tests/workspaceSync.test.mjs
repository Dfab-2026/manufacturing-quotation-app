import assert from 'node:assert/strict';
import test from 'node:test';
import {WorkspaceSyncQueue} from '../lib/workspaceSync.ts';
const wait=ms=>new Promise(r=>setTimeout(r,ms));

test('debounces unsent edits and sends only the latest workspace revision',async()=>{
 const calls=[],states=[];const q=new WorkspaceSyncQueue((id,state)=>states.push(state),10,20);
 q.enqueue('a',async()=>{calls.push(1)});q.enqueue('a',async()=>{calls.push(2)});q.enqueue('a',async()=>{calls.push(3)});
 await wait(45);q.dispose();assert.deepEqual(calls,[3]);assert.equal(states.at(-1),'synced');
});

test('quota failures honor Retry-After and never replace newer edits with older ones',async()=>{
 const calls=[],states=[];const q=new WorkspaceSyncQueue((id,state)=>states.push(state),5,10);
 q.enqueue('a',async()=>{calls.push('old');throw Object.assign(new Error('quota'),{status:503,retryAfterMs:70})});
 await wait(20);q.enqueue('a',async()=>{calls.push('new')});
 await wait(25);assert.deepEqual(calls,['old']);assert(states.includes('deferred'));
 await wait(90);q.dispose();assert.deepEqual(calls,['old','new']);assert.equal(states.at(-1),'synced');
});

test('cancel prevents queued writes after explicit workspace discard',async()=>{
 let calls=0;const q=new WorkspaceSyncQueue(()=>{},20,20);
 q.enqueue('a',async()=>{calls++});await q.cancel('a');await wait(40);assert.equal(calls,0);q.dispose();
});

test('while an in-flight write runs, keep only the newest pending edit',async()=>{
 const calls=[];let release;const gate=new Promise(r=>release=r);const q=new WorkspaceSyncQueue(()=>{},5,10);
 q.enqueue('a',async()=>{calls.push(1);await gate});await wait(15);
 q.enqueue('a',async()=>{calls.push(2)});q.enqueue('a',async()=>{calls.push(3)});release();await wait(40);q.dispose();assert.deepEqual(calls,[1,3]);
});

test('does not retry permanent permission failures',async()=>{
 let calls=0;const states=[];const q=new WorkspaceSyncQueue((id,state)=>states.push(state),5,10);
 q.enqueue('a',async()=>{calls++;throw Object.assign(new Error('permission denied'),{status:403})});
 await wait(65);q.dispose();assert.equal(calls,1);assert.equal(states.at(-1),'failed');
});
