import type {AIExtraction,CostRow,DrawingDetails} from './types';
import {categoryOf} from './manufacturing';
import {reviewPositive,reviewWeights,reviewMaterialBasis,stockDensity,reviewFieldValue} from './reviewCosting';

// Adapt the reference engineering table to the current single review transaction.
// Source evidence, manually reviewed stock roles and category selection stay separate.
export function mergeCostSheetEngineeringEdit(previous:AIExtraction,next:AIExtraction,drawing:DrawingDetails):{drawing:DrawingDetails;raw:AIExtraction} {
 const changed=(key:keyof AIExtraction)=>next[key]!==previous[key];
 const manual={...next.manual_review_fields}, confirmations={...next.review_confirmations};
 const raw:AIExtraction={...next,manual_review_fields:manual,review_confirmations:confirmations};
 const updated={...drawing};
 const mark=(key:string)=>{manual[key]=true;confirmations[key]='';};
 for(const key of ['drawing_no','revision'] as const)if(changed(key)){updated[key]=String(next[key]??'');mark(key);}
 if(changed('material')){updated.material=[next.material?.family,next.material?.grade,next.material?.specification].map(v=>String(v||'').trim()).filter(Boolean).join(' ');mark('material');}
 for(const key of ['thickness_mm','weight_kg'] as const)if(changed(key)){updated[key]=Number(reviewPositive(next[key]))||0;mark(key);}
 if(changed('weight_kg')){raw.weight_source='manual';raw.drawing_stated_weight_kg=reviewWeights(previous,drawing,categoryOf(previous)).printed||undefined;}
 if(changed('product_quantity')){const qty=Number(next.product_quantity);updated.quantity=Number.isSafeInteger(qty)&&qty>0?qty:drawing.quantity;raw.product_quantity=updated.quantity;mark('quantity');}
 if(changed('dimensions')){
  for(const key of Object.keys(dimensionLabels)){
   const before=dimensionValues(previous,key),after=dimensionValues(next,key);
   if(JSON.stringify(before)===JSON.stringify(after)||after.length!==1)continue;
   const value=after[0];
   if(key==='thickness_mm'){updated.thickness_mm=value;raw.thickness_mm=value;mark(key);continue;}
   raw.manufacturing_review_fields={...raw.manufacturing_review_fields,[key]:String(value)};
   (raw as Record<string,unknown>)[key]=value;mark(key);
  }
 }
 if(changed('notes'))updated.notes=(next.notes||[]).map(String);
 // Classification metadata can be edited, but selecting a different costing
 // category must still use the Step 2 confirmation/reanalysis path.
 raw.manufacturing_category=categoryOf(previous);
 return {drawing:updated,raw};
}

// Opening the detailed sheet must not undo an operator's existing negotiated rate.
// If the reviewed material or purchasing basis actually changes, recalculate the
// quantity; preserve the rate only for the identical material and unit.
export function preserveCostSheetMaterialRow(before:CostRow[],after:CostRow[],previous:AIExtraction,next:AIExtraction,oldDrawing:DrawingDetails,newDrawing:DrawingDetails):CostRow[] {
 const old=before.find(r=>r.id==='reviewed-raw-material');
 if(!old || oldDrawing.material!==newDrawing.material)return after;
 const oldBasis=reviewMaterialBasis(previous,oldDrawing,categoryOf(previous),stockDensity(oldDrawing.material));
 const newBasis=reviewMaterialBasis(next,newDrawing,categoryOf(next),stockDensity(newDrawing.material));
 const sameBasis=oldBasis.kg===newBasis.kg && oldDrawing.quantity===newDrawing.quantity && categoryOf(previous)===categoryOf(next);
 return after.map(r=>{
   if(r.id!==old.id||r.item!==old.item||r.unit!==old.unit)return r;
   const preserveRate=Number.isFinite(old.rate)&&(old.rate>0||old.rate===0&&String(old.rateSource||'').startsWith('Manual Override'));
   const rate=preserveRate?old.rate:r.rate;
   const costingQty=sameBasis&&Number.isFinite(old.costingQty)&&(old.costingQty>0||old.manualQuantity)&&(newBasis.kg!==null||old.manualQuantity)?old.costingQty:r.costingQty;
   return {...r,...(preserveRate?{rateId:old.rateId,rateSource:old.rateSource,criticalScore:old.criticalScore}:{}),rate,costingQty,manualQuantity:sameBasis?old.manualQuantity:undefined,cost:rate*costingQty};
 });
}

// Explicit semantic labels only: do not confuse local hole or fitting dimensions with overall axes.
const dimensionLabels:Record<string,string[]>={length_mm:['overall length','overall assembly length'],width_mm:['overall width'],height_mm:['overall height'],developed_length_mm:['tube cut length','main tube length','developed tube length','developed length'],outside_diameter_mm:['outside diameter','outer diameter','od','tube od'],inside_diameter_mm:['inside diameter','inner diameter','id','tube id'],thickness_mm:['wall thickness','tube wall thickness','thickness'],flat_length_mm:['flat length','flat pattern length'],flat_width_mm:['flat width','flat pattern width'],stock_length_mm:['stock length'],stock_width_mm:['stock width'],stock_height_mm:['stock thickness','stock height']};
const labelKey=(label:unknown)=>Object.keys(dimensionLabels).find(k=>dimensionLabels[k].includes(String(label||'').trim().toLowerCase()));
function dimensionValues(raw:AIExtraction,key:string):number[]{return [...new Set((raw.dimensions||[]).filter(d=>labelKey(d.label)===key).map(d=>Number(d.value_mm)).filter(v=>Number.isFinite(v)&&v>0))];}
export function synchronizeReviewDimensions(raw:AIExtraction,drawing:DrawingDetails):AIExtraction{
 return {...raw,dimensions:(raw.dimensions||[]).map(d=>{
  const key=labelKey(d.label);if(!key||dimensionValues(raw,key).length!==1)return d;
  if(!raw.manual_review_fields?.[key]&&!raw.stock_role_measurements?.[key]?.formula)return d;
  const value=key==='thickness_mm'?drawing.thickness_mm:Number(reviewFieldValue(raw,drawing,categoryOf(raw),key));
  return {...d,value_mm:Number.isFinite(value)&&value>0?value:null};
 })};
}
