import test from 'node:test';
import assert from 'node:assert/strict';
import {simpleStockFields,stockValue,reviewFieldValue,simpleReviewThickness,refreshCategoryPredictions,reviewFieldStatus,recoverReanalysisInputs} from '../lib/reviewCosting.ts';
const drawing={description:'Straight tube',material:'SS316',quantity:1,weight_kg:0,thickness_mm:0};
const raw={manufacturing_category:'Piping',part_form:'Straight tube',length_mm:1318.5,outside_diameter_mm:101.6,stock_role_measurements:{thickness_mm:{value:2,status:'Extracted',basis:'Wall thickness 2 mm'}}};
test('pipe envelope width is shown independently of OD and cut length',()=>{
 assert.ok(simpleStockFields(raw,'Piping').some(([key])=>key==='width_mm'));
 assert.equal(stockValue({dimensions:[{label:'Overall envelope width',value_mm:127}]},'width_mm'),'127');
 assert.equal(reviewFieldValue(raw,drawing,'Piping','width_mm'),'101.6');
 assert.equal(reviewFieldStatus(raw,'width_mm',101.6),'Predicted');
 assert.equal(reviewFieldValue({...raw,part_form:'Elbow'},{...drawing,description:'Elbow'},'Piping','width_mm'),'');
 assert.equal(reviewFieldValue({...raw,manufacturing_review_fields:{width_mm:''}},drawing,'Piping','width_mm'),'');
});
test('wall role fills existing thickness form without replacing manual thickness',()=>{
 assert.equal(simpleReviewThickness(raw,drawing,'Piping'),2);
 assert.equal(simpleReviewThickness({...raw,manual_review_fields:{thickness_mm:true}},drawing,'Piping'),0);
 const next=refreshCategoryPredictions(raw,{...drawing,thickness_mm:2});
 assert.equal(next.developed_length_mm,1318.5);
 assert.equal(Number(stockValue(next,'inside_diameter_mm')),97.6);
});
test('previous same source width is recovered only when compatible',()=>{
 const previous={manufacturing_category:'Piping',width_mm:127};
 assert.equal(stockValue(recoverReanalysisInputs({manufacturing_category:'Piping'},previous,{...drawing},drawing,'Piping'),'width_mm'),'127');
 assert.equal(stockValue(recoverReanalysisInputs({manufacturing_category:'Piping',stock_role_conflicts:['width_mm']},previous,{...drawing},drawing,'Piping'),'width_mm'),'');
});
