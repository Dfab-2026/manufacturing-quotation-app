import test from 'node:test';
import assert from 'node:assert/strict';
import {stockValue,simpleStockFields} from '../lib/reviewCosting.ts';
test('axial and cut dimensions populate independently from named callouts',()=>{
 const d={dimensions:[{label:'Overall axial length',value_mm:1318.5},{label:'Tube cut length',value_mm:1275.5},{label:'Tube OD',value_mm:101.6}]};
 assert.equal(stockValue(d,'length_mm'),'1318.5');assert.equal(stockValue(d,'developed_length_mm'),'1275.5');assert.equal(stockValue(d,'outside_diameter_mm'),'101.6');
 assert.equal(stockValue({...d,manufacturing_review_fields:{length_mm:''}},'length_mm'),'');
 assert.equal(stockValue({...d,stock_role_conflicts:['length_mm']},'length_mm'),'');
});
test('rod finished dimensions visible without fabricating purchasing stock',()=>{
 const d={dimensions:[{label:'Rod diameter',value_mm:25},{label:'Finished overall length',value_mm:300}]};
 assert.equal(stockValue(d,'finished_diameter_mm'),'25');assert.equal(stockValue(d,'length_mm'),'300');assert.equal(stockValue(d,'stock_length_mm'),'');assert.equal(stockValue(d,'stock_od_mm'),'');
 assert.ok(simpleStockFields(d,'Turning').some(([k])=>k==='finished_diameter_mm'));
});
