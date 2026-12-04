import test from 'node:test';
import assert from 'node:assert/strict';
import {reviewWeights,ensureMaterialCost,fillMissingMaterialRates,materialReleaseIssue,applyStockPricing} from '../lib/reviewCosting.ts';
const scope='Complete manufacturing';
const drawing={drawing_no:'D1',revision:'A',description:'Flat plate',material:'SS316',weight_kg:1.2,thickness_mm:0,quantity:3,notes:[]};
const reference={weight_kg:1.2,category:'Plate Fabrication',material:'AISI 316',dimensions:{length_mm:250,width_mm:400},sample_count:2,basis:'Two verified examples'};
const raw={manufacturing_category:'Plate Fabrication',weight_source:'historical_prediction',weight_kg:1.2,historical_weight:reference,length_mm:250,width_mm:400};
const rate={id:'316',category:'MATERIAL',name:'SS316',grade:'316',unit:'kg',price:300,active:true};
const row={id:'material',category:'MATERIAL',item:'SS316',unit:'kg',rate:300,rateId:'316',costingQty:4.6,cost:1380,confidence:'Estimated',rateSource:'Rate Master'};
test('historical estimate is per piece, labelled and invalidated on grade or dimension changes',()=>{
 assert.equal(reviewWeights(raw,drawing).effective,1.2);
 assert.match(reviewWeights(raw,drawing).source,/Historical/);
 assert.equal(reviewWeights(raw,{...drawing,quantity:12}).effective,1.2);
 assert.equal(reviewWeights(raw,{...drawing,material:'SS316L'}).effective,0);
 assert.equal(reviewWeights({...raw,length_mm:300},drawing).effective,0);
 assert.equal(reviewWeights({...raw,historical_weight:{...reference,sample_count:1}},drawing).effective,0);
 assert.equal(reviewWeights({...raw,manual_review_fields:{weight_kg:true}},{...drawing,weight_kg:1.1}).effective,1.1);
});
test('missing material line is recreated and historical price follows net mass exactly once',()=>{
 const r=ensureMaterialCost([],raw,drawing,'Plate Fabrication',scope,[rate]);
 assert.equal(r.length,1);assert.ok(Math.abs(r[0].cost-1080)<1e-9);
 assert.ok(Math.abs(r[0].costingQty-3.6)<1e-9);
 assert.equal(ensureMaterialCost(r,raw,drawing,'Plate Fabrication',scope,[rate]),r);
 const fixed=ensureMaterialCost([row],raw,drawing,'Plate Fabrication',scope,[rate]);
 assert.ok(Math.abs(fixed[0].cost-1080)<1e-9);
 const manual={...row,manualQuantity:true};assert.equal(ensureMaterialCost([manual],raw,drawing,'Plate Fabrication',scope,[rate])[0],manual);
 assert.equal(ensureMaterialCost([],raw,drawing,'Plate Fabrication','Welding only',[rate]).length,0);
});
test('linked material price follows rate master, disabled or zero becomes pending',()=>{
 const updated=fillMissingMaterialRates([row],[{...rate,price:400}],drawing.material);assert.equal(updated[0].rate,400);assert.ok(Math.abs(updated[0].cost-1840)<1e-8);
 assert.equal(fillMissingMaterialRates(updated,[{...rate,price:400}],drawing.material),updated);
 for(const r of [{...rate,active:false},{...rate,price:0}])assert.equal(fillMissingMaterialRates([row],[r],drawing.material)[0].cost,0);
});
test('release validation rejects missing material weight/price and inconsistent totals; customer-supplied scopes preserved',()=>{
 const check=(d,rows,category='Plate Fabrication',s=scope)=>materialReleaseIssue(d,rows,category,s);
 assert.equal(check(drawing,[row]),'');
 assert.match(check(drawing,[]),/Raw material/);
 assert.match(check({...drawing,weight_kg:0},[row]),/Weight/);
 assert.match(check(drawing,[{...row,rate:0,cost:0}]),/rate/);
 assert.match(check(drawing,[{...row,cost:1}]),/rate/);
 assert.equal(check({...drawing,weight_kg:0},[],'Assembly','Welding only'),'');
 assert.equal(check({...drawing,weight_kg:0},[],'Standard Components'),'');
});
test('sheet stock cost still uses net part mass and actual compatible sheet price',()=>{
 const d={...drawing,weight_kg:.2,quantity:2,thickness_mm:2};
 const a={manufacturing_category:'Plate Fabrication',length_mm:120,width_mm:150,weight_source:'manual',manual_review_fields:{weight_kg:true}};
 const sheet={id:'sheet',category:'MATERIAL',name:'Stock Sheet 1000x500x2 mm (Full)',grade:'SS316',unit:'sheet',price:2880,active:true,density_kg_m3:8000};
 const result=applyStockPricing(ensureMaterialCost([row],a,d,'Plate Fabrication',scope,[rate,sheet]),a,d,'Plate Fabrication',scope,[rate,sheet]);
 assert.equal(result[0].cost,144);assert.equal(result[0].costingQty*result[0].stockUnitWeightKg,.4);
});
test('sheet-only master can provide a provisional material price when blank size is incomplete',()=>{
 const d={...drawing,description:'Plate component',weight_kg:.2,quantity:2,thickness_mm:2};
 const a={manufacturing_category:'Plate Fabrication',length_mm:120,weight_source:'drawing_stated',drawing_stated_weight_kg:.2};
 const r={...row,rate:0,cost:0,rateId:null};
 const sheet={id:'sheet',category:'MATERIAL',name:'Stock Sheet 1000x500x2 mm (Full)',grade:'SS316',unit:'sheet',price:2880,active:true,density_kg_m3:8000};
 const result=applyStockPricing([r],a,d,'Plate Fabrication',scope,[sheet]);
 assert.equal(result[0].cost,144);assert.equal(result[0].stockCapacity,undefined);assert.match(result[0].drawingQty,/fit pending/);
 assert.equal(applyStockPricing(result,a,d,'Plate Fabrication',scope,[sheet]),result);
 assert.equal(applyStockPricing([r],{...a,length_mm:1500},d,'Plate Fabrication',scope,[sheet])[0],r);
 assert.equal(applyStockPricing([r],a,{...d,thickness_mm:4},'Plate Fabrication',scope,[sheet])[0],r);
 assert.equal(applyStockPricing([r],a,{...d,material:'SS316L'},'Plate Fabrication',scope,[sheet])[0],r);
});
test('obsolete or wrong-grade material rate never carries into the quotation silently',()=>{
 assert.equal(fillMissingMaterialRates([row],[{...rate,id:'different',grade:'316L'}],drawing.material)[0].rate,0);
 assert.equal(fillMissingMaterialRates([row],[{...rate,grade:'316L'},{...rate,id:'correct',price:320}],drawing.material)[0].rateId,'correct');
});
