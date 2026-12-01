import type {AIExtraction, CostRow} from './types';

// A missing count is not evidence of absence. A literal zero is, unless a
// human explicitly needs to amend it in the original source/review.
export function explicitZero(value:unknown):boolean {
 return (typeof value==='number'||typeof value==='string'&&value.trim()!=='')&&Number.isFinite(Number(value))&&Number(value)===0;
}
export function applicableFeature<T extends Record<string,unknown>>(feature:T):boolean {
 return !explicitZero(feature.quantity??feature.qty);
}
export function cleanExtractedFeatures(data:AIExtraction):AIExtraction {
 const next={...data};
 for(const key of ['holes','slots','threads','chamfers','bends','studs','welds','assembly_parts','purchased_callouts'] as const){
  const values=data[key];
  if(Array.isArray(values)) (next as Record<string,unknown>)[key]=values.filter(v=>v&&typeof v==='object'&&applicableFeature(v));
 }
 return next;
}
export function costInputMissing(row:CostRow):boolean {
 // Every actual row is an obligation. An undetermined weight, time, area or
 // price must never pass release merely because the current extended cost is 0.
 return !Number.isFinite(Number(row.costingQty))||Number(row.costingQty)<=0||!Number.isFinite(Number(row.rate))||Number(row.rate)<=0||!String(row.unit||'').trim();
}
export function costInputLabel(value:unknown,missing='Enter value'):string {
 const n=Number(value);return Number.isFinite(n)&&n>0?String(Number(n.toFixed(4))):missing;
}
