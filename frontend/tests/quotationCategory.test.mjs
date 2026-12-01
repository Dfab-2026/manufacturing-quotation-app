import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {quotationCategories,validQuotationCategory,categoryMismatch,categoryNeedsConfirmation} from '../lib/quotationCategory.ts';
import {categories,categoryOf} from '../lib/manufacturing.ts';
import {stockFields,stockWeight} from '../lib/reviewCosting.ts';
const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
test('Sheet Metal first, all existing categories represented exactly once',()=>{
 assert.equal(quotationCategories[0][0],'Sheet Metal');
 assert.deepEqual(quotationCategories.map(([name])=>name).sort(),categories.filter(name=>name!=='Review Required').sort());
 assert.equal(validQuotationCategory('Review Required'),'');assert.equal(validQuotationCategory(null),'');
});
test('pipe uploaded into sheet metal is rejected with route correction',()=>{
 assert.match(categoryMismatch('Sheet Metal',categoryOf({part_form:'Tube / Pipe'})),/Upload this drawing in Piping/);
 assert.match(categoryMismatch('Piping','Sheet Metal'),/Upload this drawing in Sheet Metal/);
 assert.equal(categoryMismatch('Sheet Metal','Sheet Metal'),'');
});
test('unclassified results require explicit review, legacy drafts have no new restriction',()=>{
 assert.equal(categoryMismatch('Sheet Metal','Review Required'),'');
 assert.equal(categoryNeedsConfirmation('Sheet Metal','Review Required'),true);
 assert.equal(categoryNeedsConfirmation('Sheet Metal','Sheet Metal'),false);
 assert.equal(categoryNeedsConfirmation('','Piping'),false);
});
test('Sheet Metal fields exclude piping stock and use developed blank mass',()=>{
 const keys=stockFields['Sheet Metal'].map(([key])=>key);assert.ok(keys.includes('flat_length_mm'));assert.ok(keys.includes('blank_area_mm2'));assert.ok(!keys.includes('outside_diameter_mm'));
 assert.equal(stockWeight({manufacturing_review_fields:{flat_length_mm:'1000',flat_width_mm:'500'}},{thickness_mm:2,weight_kg:0},'Sheet Metal',8000),8);
});
test('both single and batch retries validate before workspace creation; final quote gated',()=>{
 assert.match(page,/validateCategoryResult\(enrichPartSummary\(rawResult\)\)/);assert.match(page,/validateCategoryResult\(enrichPartSummary\(analyzedResult\)\)/);
 assert.match(page,/if \(mismatch\) throw new Error\(mismatch\)/);assert.match(page,/if \(categoryReviewBlocked\(\)\)/);
});
test('category state stored and restored for local and remote drafts; new quote clears',()=>{
 assert.match(page,/setQuotationCategory\(validQuotationCategory\(saved.quotationCategory\)\)/);
 assert.match(page,/quotationCategory: validQuotationCategory\(payload.quotationCategory\)/);
 assert.match(page,/quotationCategory: snapshot.quotationCategory/);
 assert.match(page,/setStep\(1\);\s*setQuotationCategory\(""\)/);
});
test('initial upload-first workflow does not require category selection',()=>{
 assert.match(page,/\{step === 1 && \(\s*<section className="panel upload-workspace-panel">/);
 assert.doesNotMatch(page,/Select a manufacturing category before uploading and analyzing/);
 assert.doesNotMatch(page,/id="quotation-category-heading"/);
});
