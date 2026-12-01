import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {reviewText,reviewPositive,stockValue} from '../lib/reviewCosting.ts';
const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
const review=page.slice(page.indexOf('className="panel v114-review"'),page.indexOf('Save Review & Continue',page.indexOf('className="panel v114-review"')));
test('review contains preview and editable fields only, no diagnostics/evidence/learning panels',()=>{
  for(const marker of ['<ExtractionStatus','<IntegrationChecks','<DrawingEvidenceDisclosure','<ReviewLearningApproval','engineering-classification-ribbon','analysis-one-line'])assert.ok(!review.includes(marker),marker);
  for(const marker of ['<ModelViewer','<iframe','v115-simple-form','placeholder="Not available — enter value"','<ManufacturingReview'])assert.ok(review.includes(marker),marker);
});
test('missing values are blank, valid values and text spacing are preserved',()=>{
  for(const v of ['Not detected','Predicted / Review Required','N/A','Unknown','Engineering Drawing',null])assert.equal(reviewText(v),'');
  assert.equal(reviewText('Stainless steel '),'Stainless steel ');assert.equal(reviewPositive(0),'');assert.equal(reviewPositive(null),'');assert.equal(reviewPositive(2.5),2.5);
  assert.equal(stockValue({manufacturing_review_fields:{length_mm:''},length_mm:150},'length_mm'),'');
});
test('save review uses cleaned data and leaves explicit learning outside review',()=>{
  assert.match(page,/review_saved: true/);assert.match(page,/if \(raw.review_saved \|\| result.learning_source === "reviewed_memory"\) return \{\.\.\.result,ai_raw:raw\}/);
  assert.match(page,/reviewedMaterialRows\(scopedReviewRows, raw, reviewedDrawing/);assert.ok(page.indexOf('<ReviewLearningApproval')>page.indexOf('{view === "dataset" && ('));
});
