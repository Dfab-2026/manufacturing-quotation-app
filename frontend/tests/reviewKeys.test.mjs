import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
const source=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
test('Step 2 sibling components have distinct stable drawing-scoped keys',()=>{
  assert.match(source,/<ManufacturingReview key=\{`manufacturing-review-\$\{analysis\?\.file_hash \?\? "pending"\}`\}/);
  assert.doesNotMatch(source,/<DrawingEvidenceDisclosure key=\{`drawing-evidence-/);
  assert.doesNotMatch(source,/<ManufacturingReview key=\{analysis\?\.file_hash\}/);
});
