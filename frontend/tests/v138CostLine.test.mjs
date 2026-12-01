import test from 'node:test';
import assert from 'node:assert/strict';
import {editCostLine} from '../lib/costLineEdit.ts';
import {readFileSync} from 'node:fs';
const row={id:'reviewed-raw-material',category:'MATERIAL',unit:'kg',costingQty:5,rate:200,cost:1000,rateId:'master',rateSource:'Rate Master'};
test('amount edits derive costing weight without mutating rate or source row',()=>{const next=editCostLine(row,'cost',1500);assert.equal(next.costingQty,7.5);assert.equal(next.rate,200);assert.equal(next.cost,1500);assert.equal(next.manualQuantity,true);assert.equal(row.costingQty,5);assert.equal(next.rateId,'master');});
test('all units use the same inverse calculation and default forward calculation',()=>{for(const unit of ['kg','hour','nos','job','m']){const r={...row,unit};assert.equal(editCostLine(r,'cost',400).costingQty,2);assert.equal(editCostLine(r,'rate',100).cost,500);assert.equal(editCostLine(r,'costingQty',2).cost,400);}});
test('invalid edits and missing rates are rejected',()=>{for(const val of [-1,NaN,Infinity,'',null])assert.equal(editCostLine(row,'cost',val),null);assert.equal(editCostLine({...row,rate:0},'cost',100),null);assert.equal(editCostLine(row,'cost',0).costingQty,0);});
test('both grids request immutable edits and shared batch records are updated',()=>{const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');assert.equal((page.match(/onCellEditRequest=\{onCostCellChanged\}/g)||[]).length,3);assert.match(page,/batchItemsRef.current = next; setBatchItems\(next\)/);assert.doesNotMatch(page,/valueSetter: \(p\) =>/);});
