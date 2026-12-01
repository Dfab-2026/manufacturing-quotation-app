import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {reviewWeights,reviewMaterialBasis,reviewedMaterialRows,stockDensity,reviewText} from '../lib/reviewCosting.ts';
const drawing={drawing_no:'P1',revision:'A',description:'Flat plate',material:'SS316',thickness_mm:2,weight_kg:0,quantity:3,notes:[]};
const data={manufacturing_category:'Plate Fabrication',weight_source:'drawing_stated',drawing_stated_weight_kg:1.2,length_mm:250,width_mm:400};
const rates=[{id:'SS316',category:'MATERIAL',name:'Stainless Steel',grade:'316',unit:'kg',price:300,active:true}];
test('drawing stated mass wins; independent gross prediction is per piece, no allowance',()=>{
 const w=reviewWeights(data,drawing);assert.equal(w.printed,1.2);assert.equal(w.predicted,1.6);assert.equal(w.effective,1.2);
 assert.equal(reviewWeights(data,{...drawing,quantity:100}).effective,1.2);
});
test('missing printed weight uses geometry, never an arbitrary default',()=>{
 const d={manufacturing_category:'Plate Fabrication',length_mm:250,width_mm:400};
 assert.equal(reviewWeights(d,drawing).effective,1.6);
 assert.equal(reviewWeights(d,{...drawing,material:'Unknown'}).effective,0);
 assert.equal(reviewWeights({},drawing).effective,0);
 assert.equal(reviewText('Not extracted'),'');
});
test('AI-read weight is provisional drawing evidence, not native or a geometry prediction',()=>{
 const w=reviewWeights({weight_source:'ai_candidate_review_required',drawing_weight_candidate_kg:2.5,weight_kg:2.5},drawing);
 assert.equal(w.printed,0);assert.equal(w.visual,2.5);assert.equal(w.predicted,0);assert.equal(w.effective,2.5);
 assert.equal(reviewWeights({...data,drawing_weight_candidate_kg:2.5,conflicting_fields:['Weight']},drawing).effective,1.2);
});
test('manual weight overrides without destroying printed weight; clearing remains cleared',()=>{
 const d={...data,weight_source:'manual',manual_review_fields:{weight_kg:true}};
 assert.equal(reviewWeights(d,{...drawing,weight_kg:1.1}).effective,1.1);
 assert.equal(reviewWeights(d,drawing).effective,0);assert.equal(reviewWeights(d,drawing).printed,1.2);
});
test('finished mass fallback uses existing rate master and order quantity exactly once',()=>{
 const d={manufacturing_category:'Plate Fabrication',weight_source:'drawing_stated',drawing_stated_weight_kg:1.2};
 const b=reviewMaterialBasis(d,drawing,'Plate Fabrication',8000);assert.equal(b.kg,1.2);assert.equal(b.provisional,true);
 const row=reviewedMaterialRows([],d,drawing,'Plate Fabrication','Complete manufacturing',rates,8000)[0];
 assert.ok(Math.abs(row.cost-1080)<1e-8);assert.match(row.drawingQty,/provisional finished mass/);
 const actual=reviewedMaterialRows([],{...d,manufacturing_review_fields:{raw_weight_kg:'2'}},drawing,'Plate Fabrication','Complete manufacturing',rates,8000)[0];assert.equal(actual.cost,1800);assert.doesNotMatch(actual.drawingQty,/provisional/);
});
test('never use fallback for assemblies, explicitly cleared values, or conflicting stock geometry',()=>{
 const d={weight_source:'drawing_stated',drawing_stated_weight_kg:1.2};
 for(const [v,category] of [[{...d,assembly_parts:[{}]},'Piping'],[{...d,stock_role_conflicts:['developed_length_mm']},'Piping'],[{...d,manufacturing_review_fields:{raw_weight_kg:''}},'Plate Fabrication'],[{...d,manufacturing_review_fields:{length_mm:''}},'Plate Fabrication'],[d,'Assembly']])assert.equal(reviewMaterialBasis(v,drawing,category,8000).kg,null);
 assert.equal(reviewMaterialBasis({...d,manufacturing_review_fields:{raw_weight_kg:'0.5'}},drawing,'Plate Fabrication',8000).kg,null);
});
test('review contains exactly the two new scoped cards and weight/rate fields',()=>{
 const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
 const review=page.slice(page.indexOf('className="panel v114-review"'),page.indexOf('Save Review & Continue',page.indexOf('className="panel v114-review"')));
 assert.equal((review.match(/v129-review-card" aria-label=/g)||[]).length,2);
 for(const marker of ['Drawing-stated weight','Weight (kg/pc)','placeholder="Not available — enter value"'])assert.ok(review.includes(marker),marker);
 assert.ok(!review.includes('Material cost (order)'));assert.ok(page.includes('aria-label="Raw material, manufacturing and purchased component costs"'));
});
