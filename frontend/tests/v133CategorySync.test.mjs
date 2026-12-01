import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {categories,categoryOf} from '../lib/manufacturing.ts';
import {reviewFieldStatus,simpleReviewThickness,stockFields} from '../lib/reviewCosting.ts';
const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
test('predicted type survives stale Review Required and invalid provider category',()=>{
 assert.equal(categoryOf({manufacturing_category:'Review Required',part_form:'Tube / Pipe'}),'Piping');
 assert.equal(categoryOf({manufacturing_category:'tube',part_form:'Tube / Pipe'}),'Piping');
 assert.equal(categoryOf({manufacturing_category:'Review Required',description:'316SS Tube Primary Supply'}),'Piping');
 assert.equal(categoryOf({manufacturing_category:'Review Required',description:'unknown'}),'Review Required');
 assert.equal(categoryOf({description:'tube casting'}),'Review Required');
 assert.equal(categoryOf({manufacturing_category:'Review Required',manual_review_fields:{manufacturing_category:true},part_form:'Tube / Pipe'}),'Review Required');
 assert.equal(categoryOf({manufacturing_category:'Turning',part_form:'Tube / Pipe'}),'Turning');
});
test('all dropdown categories have a costing schema and can be selected',()=>{
 assert.equal(categories.length,14); for(const c of categories)assert.ok(c in stockFields);
 assert.match(page,/categories\.map\(item => <option key=\{item\} value=\{item\}/);
 assert.equal(reviewFieldStatus({},'manufacturing_category','Piping'),'Predicted');
 assert.equal(reviewFieldStatus({},'manufacturing_category','Review Required'),'');
});
test('assembly mass cannot be replaced with a frontend purchasing-weight prediction',()=>{
 assert.match(page,/if \(raw\.assembly_weight_includes_purchased_parts\) \{[\s\S]*?return \{\.\.\.result, ai_raw:raw\};/);
 assert.equal(simpleReviewThickness({manual_review_fields:{thickness_mm:true}},{thickness_mm:-47},'Piping'),0);
});
