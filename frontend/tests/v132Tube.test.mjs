import test from 'node:test';import assert from 'node:assert/strict';
import {simpleStockFields,reviewFieldValue,reviewMaterialBasis} from '../lib/reviewCosting.ts';
import {reviewFeatureRows} from '../lib/reviewFeatures.ts';
const d={manufacturing_category:'Piping',assembly_weight_includes_purchased_parts:true,length_mm:1493,developed_length_mm:1450,outside_diameter_mm:101.6,weight_kg:7.67,weight_source:'drawing_stated',purchased_callouts:[{description:'Tri-Clamp liner',specification:'4-Inch',quantity:2}]};
const drawing={description:'Tube',material:'AISI 316',weight_kg:7.67,thickness_mm:0,quantity:1};
test('overall and cut lengths distinct; assembly mass not used as tube stock',()=>{assert.ok(simpleStockFields(d,'Piping').some(x=>x[0]==='length_mm'));assert.equal(reviewFieldValue(d,drawing,'Piping','length_mm'),'1493');assert.equal(reviewFieldValue(d,drawing,'Piping','developed_length_mm'),'1450');assert.equal(reviewMaterialBasis(d,drawing,'Piping',8000).kg,null);assert.ok(reviewMaterialBasis(d,{...drawing,thickness_mm:2},'Piping',8000).kg>0);});
test('two liners handed off to cost sheet',()=>assert.equal(reviewFeatureRows([],d,drawing,'Complete manufacturing',[])[0].costingQty,2));
