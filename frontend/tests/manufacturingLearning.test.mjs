import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
const read=p=>readFileSync(new URL(p,import.meta.url),'utf8');
test('training UI is mounted inside existing dataset view and unique review key',()=>{
  const page=read('../app/page.tsx');assert.match(page,/<ManufacturingLearning\/>/);assert.match(page,/<ReviewLearningApproval key=\{`learning-approval-/);assert.match(page,/sourceHash=\{analysis\?\.file_hash\}/);
});
test('manual and review approval actions call backend and require explicit confirmation',()=>{
  const src=read('../components/ManufacturingLearning.tsx');assert.match(src,/api\.approveLearningSample\(file,category,expected,purpose,sharing\)/);assert.match(src,/api\.approveLearningSample\(file,category,expected,"reference",consent,sourceHash/);assert.match(src,/disabled=\{!approved\|\|!file\|\|busy\}/);assert.match(src,/confirmations\[key\]===current/);assert.match(src,/api\.evaluateLearningSample\(benchmarkFile\)/);assert.match(src,/api\.calculateLearningStock/);
});
