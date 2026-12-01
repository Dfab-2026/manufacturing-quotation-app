import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {registerHooks} from 'node:module';
// Next resolves extensionless TypeScript imports. Match that behavior in this
// standalone Node 22 regression test without changing production module paths.
const hook=registerHooks({resolve(specifier,context,nextResolve){try{return nextResolve(specifier,context)}catch(e){if(e.code==='ERR_MODULE_NOT_FOUND'&&specifier.startsWith('./')&&!/\.[a-z]+$/i.test(specifier))return nextResolve(specifier+'.ts',context);throw e}}});
const {mergeCostSheetEngineeringEdit,preserveCostSheetMaterialRow}=await import('../lib/costSheetReview.ts');
const {refreshCategoryPredictions,reviewedMaterialRows,stockDensity,reviewFieldValue}=await import('../lib/reviewCosting.ts');
hook.deregister();
const drawing={drawing_no:'15996',revision:'2.01',description:'Straight tube',material:'AISI 316',thickness_mm:2,weight_kg:7.67,quantity:1,notes:[]};
const raw={manufacturing_category:'Piping',part_form:'Tube / Pipe',drawing_no:'15996',revision:'2.01',material:{family:'AISI 316'},thickness_mm:2,weight_kg:7.67,product_quantity:1,weight_source:'drawing_stated',drawing_stated_weight_kg:7.67,assembly_weight_includes_purchased_parts:true,length_mm:1493,developed_length_mm:1450,outside_diameter_mm:101.6,inside_diameter_mm:97.6,stock_role_measurements:{inside_diameter_mm:{value:97.6,status:'Predicted',basis:'OD − 2 × thickness',formula:'pipe_id'},thickness_mm:{value:2,status:'Predicted',basis:'Vector wall'}}};
const recalc=(raw,drawing)=>reviewedMaterialRows([],raw,drawing,'Piping','Complete manufacturing',[],stockDensity(drawing.material));
const price=raw=>({...raw,rate:300,cost:raw.costingQty*300,rateSource:'Manual Override'});
test('reference summary edits update shared drawing and manual provenance, keeping source weight',()=>{
 const next=mergeCostSheetEngineeringEdit(raw,{...raw,thickness_mm:3,weight_kg:8,product_quantity:4,revision:'3',notes:['Check ID'],manufacturing_category:'CNC Machining'},drawing);
 assert.equal(next.drawing.thickness_mm,3);assert.equal(next.drawing.weight_kg,8);assert.equal(next.drawing.quantity,4);assert.equal(next.drawing.revision,'3');assert.deepEqual(next.drawing.notes,['Check ID']);assert.equal(next.raw.drawing_stated_weight_kg,7.67);assert.equal(next.raw.weight_source,'manual');assert.equal(next.raw.manual_review_fields.thickness_mm,true);assert.equal(next.raw.manufacturing_category,'Piping');assert.equal(raw.thickness_mm,2);
 const computed=refreshCategoryPredictions(next.raw,next.drawing);assert.equal(reviewFieldValue(computed,next.drawing,'Piping','inside_diameter_mm'),'95.6');
});
test('unrelated engineering edits retain current purchasing weight and negotiated rate',()=>{
 const base=recalc(raw,drawing)[0];const existing={...price(base),costingQty:8,cost:2400};const merged=mergeCostSheetEngineeringEdit(raw,{...raw,notes:['Inspection required']},drawing);
 const rows=preserveCostSheetMaterialRow([existing],recalc(merged.raw,merged.drawing),raw,merged.raw,drawing,merged.drawing);
 assert.equal(rows[0].costingQty,8);assert.equal(rows[0].rate,300);assert.equal(rows[0].cost,2400);
});
test('changing thickness recalculates material requirement, without losing same material rate',()=>{
 const base=price(recalc(raw,drawing)[0]);const merged=mergeCostSheetEngineeringEdit(raw,{...raw,thickness_mm:3},drawing);const computed=refreshCategoryPredictions(merged.raw,merged.drawing);const rows=preserveCostSheetMaterialRow([base],recalc(computed,merged.drawing),raw,computed,drawing,merged.drawing);
 assert.ok(rows[0].costingQty>base.costingQty);assert.equal(rows[0].rate,300);assert.equal(rows[0].cost,rows[0].costingQty*300);
});
test('reference vertical engineering tables and all original costing actions retained',()=>{
 const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');const start=page.indexOf('{step === 3 && drawing && (');const end=page.indexOf('{step === 4 && drawing && (',start);const section=page.slice(start,end);const engineering=page.slice(page.indexOf('function EngineeringDetails('),page.indexOf('function PremiumEstimatorPanel('));
 for(const text of ['Engineering & Cost Sheet','<EngineeringDetails','Rate Master Cost Rows','<AgGridReact','onCellEditRequest={onCostCellChanged}','<SummaryView','Material Weight & Cost','Export Excel','goWorkflowStep(4)','missingCostRateRows.length > 0'])assert.ok(section.includes(text),text);
 for(const text of ['Engineering Classification','Part Summary','Drawing Features','Assembly Components / Plates','Dimensions & Tolerances','Holes / Slots / Counterbores','Threads / Tapping','Chamfers','Bends','Studs / Fasteners','Welds','Manufacturing Processes','Surface Finish / Coating','simpleStockFields(data, categoryOf(data))'])assert.ok(engineering.includes(text),text);
 assert.ok(section.includes('onChange={applyCostSheetEngineeringEdit}'));assert.ok(page.includes('applyReviewEdit(updated,raw,customer,true)'));
});
test('dimension table corrections feed shared tube dimensions and purchasing weight',()=>{
 const before={...raw,dimensions:[{label:'Outside diameter',value_mm:101.6},{label:'Tube cut length',value_mm:1450},{label:'Hole diameter',value_mm:5}]};
 const next=mergeCostSheetEngineeringEdit(before,{...before,dimensions:[{label:'Outside diameter',value_mm:110},{label:'Tube cut length',value_mm:1500},{label:'Hole diameter',value_mm:6}]},drawing);
 const computed=refreshCategoryPredictions(next.raw,next.drawing);
 assert.equal(reviewFieldValue(computed,next.drawing,'Piping','outside_diameter_mm'),'110');assert.equal(reviewFieldValue(computed,next.drawing,'Piping','inside_diameter_mm'),'106');assert.equal(reviewFieldValue(computed,next.drawing,'Piping','developed_length_mm'),'1500');assert.ok(recalc(computed,next.drawing)[0].costingQty>recalc(before,drawing)[0].costingQty);
});
test('unwanted cards removed only from quotation workflow',()=>{const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');assert.ok(!page.includes('<DrawingEvidence key='));assert.ok(!page.includes('<div id="sheet-notes">'));assert.ok(page.includes('<DrawingEvidenceDisclosure key={dfmEvidenceAnalysis.file_hash}'));});
