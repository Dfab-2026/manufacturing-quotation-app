import test from 'node:test';
import assert from 'node:assert/strict';
import { HistoryRefresh } from '../lib/historyRefresh.ts';
test('coalesces concurrent reads', async () => {
  let calls = 0;
  const gate = new HistoryRefresh();
  const load = async () => ++calls;
  assert.deepEqual(await Promise.all([gate.run(load), gate.run(load)]), [1,1]);
  assert.equal(calls,1);
});
test('honors cooldown then permits recovery', async () => {
  let now = 0, calls = 0;
  const gate = new HistoryRefresh(() => now);
  const error = Object.assign(new Error('quota'), {status:503,retryAfterMs:3000});
  const load = async () => { if (++calls === 1) throw error; return 'live'; };
  await assert.rejects(gate.run(load), /quota/);
  now = 2999;
  await assert.rejects(gate.run(load), /quota/);
  assert.equal(calls,1);
  now = 3000;
  assert.equal(await gate.run(load),'live');
});
test('does not suppress permission failures or fabricate records',async()=>{
  const gate=new HistoryRefresh();
  await assert.rejects(gate.run(async()=>{throw Object.assign(new Error('denied'),{status:403})}),/denied/);
  assert.deepEqual(await gate.run(async()=>['confirmed']),['confirmed']);
});
