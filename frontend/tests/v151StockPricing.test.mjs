import test from 'node:test';import assert from 'node:assert/strict';
import {applyStockPricing,reviewedMaterialRows} from '../lib/reviewCosting.ts';
const d={material:'AISI 316',description:'Flat plate',quantity:1,weight_kg:0,thickness_mm:2};
const a={manufacturing_category:'Sheet Metal',length_mm:120,width_mm:150};
const row={id:'reviewed-raw-material',category:'MATERIAL',item:d.material,costingQty:0,unit:'kg',rate:380,cost:0,rateSource:'Rate Master',confidence:'Estimated',criticalScore:100};
const sheet={id:'STOCK-SHEET-316',category:'MATERIAL',name:'Stock Sheet 1000x500x2 mm (Half)',grade:'AISI 316',unit:'sheet',price:2880,active:true,critical_score:90};
const run=(rows=[row],raw=a,drawing=d,rates=[sheet],category='Sheet Metal')=>applyStockPricing(rows,raw,drawing,category,'Complete manufacturing',rates);
test('sheet allocation uses fit with gap, fractional stock qty and full purchase cost',()=>{const result=run();const r=result[0];assert.equal(r.id,'ai-material-stock');assert.equal(r.unit,'sheet');assert.equal(r.costingQty,1/24);assert.equal(r.cost,120);assert.match(r.drawingQty,/24 pc\/sheet.*1 stock to buy/);assert.equal(r.stockUnitWeightKg,8);assert.equal(run(result),result);});
test('quantity, geometry and grade changes reselect stock; inactive and wrong thickness rejected',()=>{assert.equal(run([row],a,{...d,quantity:25})[0].cost,3000);assert.equal(run([row],{...a,length_mm:1500})[0],row);assert.equal(run([row],a,{...d,material:'SS316L'})[0],row);assert.equal(run([row],a,{...d,thickness_mm:3})[0],row);assert.equal(run([row],a,d,[{...sheet,active:false}])[0],row);const r=run();assert.equal(run(r,a,{...d,thickness_mm:3})[0].unit,'kg');});
test('manual cost lines and assembly material allocations are not replaced',()=>{const manual={...row,manualQuantity:true};assert.equal(run([manual])[0],manual);assert.equal(run([row],{...a,bends:[{}]})[0],row);assert.equal(run([row],{...a,assembly_parts:[{}]})[0],row);assert.equal(run([row],{...a,drawing_stated_weight_kg:9,weight_source:"drawing_stated"},{...d,weight_kg:9})[0],row);});
test('straight tube and raw round bar use length cutting and exact dimensions',()=>{const tube={...sheet,id:'tube',name:'Stock Tube 6000x101.6x2 mm',unit:'length',price:12000};const td={...d,description:'Straight tube'};const tr={outside_diameter_mm:101.6,inside_diameter_mm:97.6,developed_length_mm:1450};assert.equal(run([row],tr,td,[tube],'Piping')[0].cost,3000);const bar={...sheet,id:'bar',name:'Stock Round Bar 3000x20 mm',unit:'bar',price:1000};const br={stock_length_mm:500,stock_od_mm:20,stock_id_mm:0};assert.equal(run([row],br,{...d,description:'Round bar'},[bar],'Turning')[0].cost,200);assert.equal(run([row],{...br,stock_id_mm:10},d,[bar],'Turning')[0],row);});
test('review-generated cost row uses stock automatically and late price refresh is reflected',()=>{const rows=reviewedMaterialRows([],a,d,'Sheet Metal','Complete manufacturing',[sheet],8000);assert.equal(rows[0].cost,120);assert.equal(run(rows,a,d,[{...sheet,price:2400}])[0].cost,100);});

test('stock manual rate survives compatible dimensional edits; physical purchase count stays derived',()=>{const base=run()[0];const manual={...base,rate:2400,rateSource:'Manual Override',cost:100};const edited=run([manual],a,{...d,quantity:25})[0];assert.equal(edited.rate,2400);assert.equal(edited.cost,2500);assert.equal(edited.stockOrderQty,25);assert.equal(edited.stockCapacity,24);assert.match(edited.drawingQty,/2 stock to buy/);});
test('structural profile stock uses explicit section identity and measured mass per metre',()=>{const profile={...sheet,id:'profile',name:'Stock Profile 6000 mm | RHS 50x50x3',unit:'length',price:6000};const raw={section_profile:'RHS 50x50x3',member_length_mm:1500,mass_per_m_kg:4};const result=run([row],raw,{...d,description:'Structural member'},[profile],'Structural Fabrication')[0];assert.equal(result.stockCapacity,3);assert.equal(result.cost,2000);assert.equal(run([row],{...raw,section_profile:'RHS 60x60x3'},d,[profile],'Structural Fabrication')[0],row);});

test('reviewed sheet weight drives price while stock measurements determine fit and physical purchase',()=>{
 const drawing={...d,weight_kg:0.2,quantity:2};
 const raw={...a,weight_source:'manual',manual_review_fields:{weight_kg:true}};
 const result=run([row],raw,drawing);const r=result[0];
 assert.equal(r.stockCapacity,24);assert.equal(r.stockUnitWeightKg,8);
 assert.equal(r.costingQty,0.4/8);assert.equal(r.cost,144);
 assert.match(r.drawingQty,/0.200 kg\/pc/);assert.match(r.drawingQty,/1 stock to buy/);
 assert.ok(Math.abs(run(result,raw,{...drawing,weight_kg:0.24})[0].cost-172.8)<1e-9);
 assert.equal(run(result,raw,drawing),result);
 assert.equal(run([row],{...raw,length_mm:1500},drawing)[0],row);
});

test('custom sheet density and size from master determine cost, with detected weight unchanged',()=>{
 const custom={...sheet,grade:'CUSTOM ALLOY',name:'Stock Sheet 1000x500x2 mm (Custom)',density_kg_m3:6000,price:2400};
 const drawing={...d,material:'CUSTOM ALLOY',weight_kg:0.15,quantity:2};
 const result=run([{...row,item:drawing.material}],{...a,weight_source:'manual',manual_review_fields:{weight_kg:true}},drawing,[custom])[0];
 assert.equal(result.stockUnitWeightKg,6);assert.ok(Math.abs(result.cost-120)<1e-9);assert.match(result.drawingQty,/0.150 kg\/pc/);
});
