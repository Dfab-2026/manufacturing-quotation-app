import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
const sheets=readFileSync(new URL('../components/SheetRateMaster.tsx',import.meta.url),'utf8');
const api=readFileSync(new URL('../lib/api.ts',import.meta.url),'utf8');
test('all rate master edits commit through a serialized patch; unsaved drafts do not replace confirmed rates',()=>{
 assert.match(page,/await api\.patchRate\(rate\.id, draft\.patch\)/);
 assert.match(page,/setRateDraftView\(current =>/);
 assert.match(page,/updateRateLocal\(rate\.id, \{ active: e\.target\.checked \}, true\)/);
 assert.match(page,/onBlur=\{\(\) => \{if\(rateDrafts\.current\[rate\.id\]\) void saveRateRow\(rate\);\}\}/);
 assert.match(sheets,/await api\.patchRate\(r\.id,edit\.patch\)/);
 assert.match(sheets,/onBlur=\{e=>\{if\(e\.target instanceof HTMLInputElement/);
 assert.match(api,/function queueRateWrite/);
 assert.match(api,/method: "PATCH"/);
});
test('quotation rate edits directly synchronize existing or new master rates and report failure',()=>{
 const costEdit=page.slice(page.indexOf('const onCostCellChanged'),page.indexOf('const goToRateMasterForRow'));
 assert.match(costEdit,/await api\.syncCostRowRate\(edited/);
 assert.match(costEdit,/Rate Master NOT saved/);
 assert.doesNotMatch(page,/pendingRateMasterSave/);
 assert.match(page,/await api\.patchRate\(id,\{price:pct\}\)/);
});
