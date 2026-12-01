import test from 'node:test';import assert from 'node:assert/strict';
import {reviewFieldValue,refreshCategoryPredictions,simpleReviewThickness} from '../lib/reviewCosting.ts';
import {standardPartRate,reviewFeatureRows,fillMissingStandardRates} from '../lib/reviewFeatures.ts';
const rate={id:'STD-WEB-HB-304-M8-50',name:'Hex Bolt M8x50 SS304',grade:'A2-70',category:'OTHER',unit:'piece',price:28,active:true,critical_score:60};
test('catalogue matches exact dimension and grade; preserves custom price priority',()=>{
 assert.equal(standardPartRate([rate],'SS 304 Hex Bolt M8 × 50 mm')?.price,28);
 for(const text of ['Hex Bolt M8x30 SS304','Hex Bolt M8x50 SS316','Hex Bolt M8x50 SS304L','Hex Bolt M8x50','Hex Bolt M8x50 SS304 fine pitch'])assert.equal(standardPartRate([rate],text),undefined);
 assert.equal(standardPartRate([rate,{...rate,id:'CUSTOM',price:24}],'Hex Bolt M8x50 SS304')?.price,24);
});
test('purchased item multiplies quoted quantity and unit reference price',()=>{
 const drawing={description:'Hex Bolt M8x50 SS304',material:'SS304',quantity:3};const data={manufacturing_category:'Standard Components'};
 const rows=reviewFeatureRows([],data,drawing,'Complete manufacturing',[rate]);assert.equal(rows[0].cost,84);assert.match(rows[0].rateSource,/Web reference/);
});
test('inverse tube geometry derives bore and wall only from independent tube mass',()=>{
 const od=100,id=96,l=1000,mass=Math.PI/4*(od*od-id*id)*l*8000/1e9;
 const drawing={description:'Straight tube',material:'SS316',thickness_mm:0,weight_kg:mass,quantity:1};
 const data={manufacturing_category:'Piping',outside_diameter_mm:od,developed_length_mm:l,drawing_stated_weight_kg:mass,weight_source:'drawing_stated'};
 assert.equal(reviewFieldValue(data,drawing,'Piping','inside_diameter_mm'),'96');assert.equal(simpleReviewThickness(data,drawing,'Piping'),2);
 const next=refreshCategoryPredictions(data,drawing);assert.equal(next.stock_role_measurements.inside_diameter_mm.value,96);assert.equal(next.stock_role_measurements.inside_diameter_mm.status,'Predicted');
 assert.equal(reviewFieldValue({...data,assembly_weight_includes_purchased_parts:true},drawing,'Piping','inside_diameter_mm'),'');
 assert.equal(reviewFieldValue({...data,drawing_stated_weight_kg:undefined,weight_source:'geometry_prediction'},drawing,'Piping','inside_diameter_mm'),'');
});
test('rectangular plate inverse uses known volume and rejects holes or bends',()=>{
 const drawing={description:'Flat rectangular plate',material:'SS316',thickness_mm:2,weight_kg:0};const data={manufacturing_category:'Plate Fabrication',width_mm:100,cad_geometry:{volume_mm3:40000}};
 assert.equal(reviewFieldValue(data,drawing,'Plate Fabrication','length_mm'),'200');assert.equal(reviewFieldValue({...data,holes:[{}]},drawing,'Plate Fabrication','length_mm'),'');
});

test('late catalogue rates resolve pending purchase rows without altering manual rows',()=>{const drawing={description:'Hex Bolt M8x50 SS304',material:'SS304',quantity:3};const data={manufacturing_category:'Standard Components'};const rows=reviewFeatureRows([],data,drawing,'Complete manufacturing',[]);const updated=fillMissingStandardRates(rows,[rate],drawing,'Standard Components');assert.equal(updated[0].cost,84);const manual=[{...rows[0],rateSource:'Manual Override'}];assert.equal(fillMissingStandardRates(manual,[rate],drawing,'Standard Components'),manual);});
