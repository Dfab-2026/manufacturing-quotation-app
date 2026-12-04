import test from 'node:test';
import assert from 'node:assert/strict';
import {ensureProcessCost,processReleaseIssue} from '../lib/reviewFeatures.ts';
import {ensureMaterialCost} from '../lib/reviewCosting.ts';
const scope='Complete manufacturing';
const rate={id:'PROC-LASER',name:'Laser Cutting',category:'PROCESS',active:true,price:450,unit:'job'};
test('required process route is editable, uses master rate, and cannot release without actual quantity',()=>{
 const rows=ensureProcessCost([],'Sheet Metal',scope,[rate]);
 assert.equal(rows.length,1);assert.equal(rows[0].rate,450);assert.equal(rows[0].costingQty,0);
 assert.match(processReleaseIssue(rows,'Sheet Metal',scope),/quantity/);
 assert.equal(ensureProcessCost(rows,'Sheet Metal',scope,[rate]),rows);
 const edited=[{...rows[0],costingQty:2,cost:900,manualQuantity:true}];
 assert.equal(ensureProcessCost(edited,'Sheet Metal',scope,[rate]),edited);
 assert.equal(processReleaseIssue(edited,'Sheet Metal',scope),'');
 assert.equal(ensureProcessCost([],'Standard Components',scope,[rate]).length,0);
});
test('unknown process must not be released as a priced placeholder',()=>{
 const [row]=ensureProcessCost([],'Assembly',scope,[]);
 assert.match(processReleaseIssue([{...row,costingQty:1,rate:200,cost:200}], 'Assembly',scope),/process/);
 assert.equal(processReleaseIssue([], 'Sheet Metal','Welding only'),'');
});
test('unclassified manufacturing still exposes a raw-material obligation',()=>{
 const d={material:'Not detected',quantity:1,weight_kg:0,thickness_mm:0,description:''};
 const rows=ensureMaterialCost([],{},d,'Review Required',scope,[]);
 assert.equal(rows[0].category,'MATERIAL');assert.equal(rows[0].cost,0);
});
