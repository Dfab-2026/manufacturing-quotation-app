import test from 'node:test';
import assert from 'node:assert/strict';
import {recoverReanalysisInputs,refreshCategoryPredictions,reviewFieldValue,reviewFieldStatus,reviewWeights,stockValue} from '../lib/reviewCosting.ts';
const draw={drawing_no:'',revision:'',description:'Straight single tube',material:'SS316',thickness_mm:2,weight_kg:0,quantity:2,notes:[]};
test('fresh same-source reanalysis fills missing fields while retaining fresh measurements',()=>{
 const fresh={manufacturing_category:'Piping',category_reanalysis:'Piping',outside_diameter_mm:100};
 const old={manufacturing_category:'Piping',length_mm:200,developed_length_mm:190,outside_diameter_mm:101.6,drawing_stated_weight_kg:2};
 const d={...draw};const out=recoverReanalysisInputs(fresh,old,d,draw,'Piping');
 assert.equal(stockValue(out,'length_mm'),'200');assert.equal(stockValue(out,'developed_length_mm'),'190');assert.equal(stockValue(out,'outside_diameter_mm'),'100');assert.equal(reviewFieldStatus(out,'length_mm',200),'Predicted');assert.equal(d.weight_kg,2);assert.equal(draw.weight_kg,0);
 assert.equal(fresh.length_mm,undefined);
});
test('do not reuse incompatible stock roles, manually cleared fields or fresh conflicts',()=>{
 const old={manufacturing_category:'Turning',length_mm:200,stock_od_mm:30,dimensions:[{label:'Finished overall length',value_mm:200}],stock_role_measurements:{developed_length_mm:{value:999,status:'Predicted',basis:'old'}}};
 const out=recoverReanalysisInputs({manufacturing_category:'Piping',category_reanalysis:'Piping',stock_role_conflicts:['length_mm']},old,{...draw},draw,'Piping');
 assert.equal(stockValue(out,'length_mm'),'');assert.equal(stockValue(out,'developed_length_mm'),'');assert.equal(stockValue(out,'stock_od_mm'),'');
 const prior={manufacturing_category:'Piping',developed_length_mm:100,manual_review_fields:{developed_length_mm:true}};
 assert.equal(stockValue(recoverReanalysisInputs({manufacturing_category:'Piping'},prior,{...draw},draw,'Piping'),'developed_length_mm'),'');
});
test('straight tube can estimate missing cut length, never elbow or conflicting length',()=>{
 const data={manufacturing_category:'Piping',category_reanalysis:'Piping',part_form:'Straight tube',length_mm:250,outside_diameter_mm:100,inside_diameter_mm:96};
 assert.equal(reviewFieldValue(data,draw,'Piping','developed_length_mm'),'250');
 assert.equal(reviewFieldValue({...data,part_form:'Elbow'},{...draw,description:'Elbow'},'Piping','developed_length_mm'),'');
 assert.equal(reviewFieldValue({...data,conflicting_fields:['Length']},draw,'Piping','developed_length_mm'),'');
 assert.equal(reviewFieldValue({...data,manufacturing_review_fields:{developed_length_mm:''}},draw,'Piping','developed_length_mm'),'');
 assert.ok(reviewWeights(data,draw,'Piping').effective>0);
});
test('solid rod estimate uses finished geometry, not invented purchasing stock',()=>{
 const d={...draw,description:'Solid rod',thickness_mm:0};const raw={manufacturing_category:'Turning',category_reanalysis:'Turning',length_mm:200,finished_diameter_mm:20};
 assert.ok(Math.abs(reviewWeights(raw,d,'Turning').effective-Math.PI*100*200*8000/1e9)<1e-9);
 assert.equal(stockValue(raw,'stock_od_mm'),'');assert.equal(stockValue(raw,'stock_length_mm'),'');
 assert.equal(reviewWeights({...raw,holes:[{diameter_mm:4}]},d,'Turning').effective,0);
});

test('straight length is persisted and recalculated, never fed back as independent evidence',()=>{
 const data={manufacturing_category:'Piping',category_reanalysis:'Piping',part_form:'Straight tube',length_mm:250,outside_diameter_mm:100,inside_diameter_mm:96};
 const first=refreshCategoryPredictions(data,draw);
 assert.equal(first.developed_length_mm,250);assert.equal(first.stock_role_measurements.developed_length_mm.formula,'straight_tube_length');
 const edited=refreshCategoryPredictions({...first,length_mm:300,manual_review_fields:{length_mm:true},manufacturing_review_fields:{length_mm:'300'}},draw);
 assert.equal(edited.developed_length_mm,300);
 const changed=refreshCategoryPredictions({...first,part_form:'Elbow'},{...draw,description:'Elbow'});
 assert.equal(stockValue(changed,'developed_length_mm'),'');
});
