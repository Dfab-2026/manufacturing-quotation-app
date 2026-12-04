import type {AIExtraction, CostRow, DrawingDetails, RateItem, EngineeringFeature} from './types';
import {applicableFeature, cleanExtractedFeatures} from './costRelevance.ts';
// Preserve existing estimator rows and user edits. Add only missing evidence-backed items.
const norm=(s:unknown)=>String(s??'').toLowerCase().replace(/[^a-z0-9]/g,'');
const qty=(v:unknown)=>{const n=Number(v);return Number.isSafeInteger(n)&&n>0?n:0;};
const standard=/\b(?:bolt|nut|washer|screw|stud|rivet|bearing|circlip|gasket|valve|elbow|tee|reducer|coupling|union|nipple|pipe cap|weld[ -]neck flange|slip[ -]on flange|blind flange)\b/i;
export function purchasedReviewItems(data:AIExtraction,drawing:DrawingDetails,category:string):NonNullable<AIExtraction['purchased_callouts']>{
 if(data.purchased_callouts?.length)return data.purchased_callouts.filter(applicableFeature);
 if(category!=='Standard Components'||data.assembly_parts?.some(p=>standard.test(String(p.part_name||p.description||'')))||data.studs?.length)return [];
 const description=[data.description,drawing.description,drawing.drawing_no].map(v=>String(v||'').trim()).find(v=>v&&!/^(?:not detected|unknown|review required|predicted \/ review required|[-—]+)$/i.test(v))||'';
 return description?[{description,specification:String(data.material?.specification||''),quantity:1,source:'Standard component classification · one item per product'}]:[];
}
const custom=/\b(?:custom|machined from|fabricate|manufacture|nonstandard|non-standard)\b/i;
// Exact specification matching: normalize multiplication marks, stainless grade aliases,
// and word order only for the explicitly supported catalogue fastener families.
function purchaseKey(value:string):string {
 const text=value.toLowerCase().replace(/[×✕]/g,'x').replace(/\b(?:aisi|sus|ss|stainless steel)\s*[- ]?\s*(304l?|316l?)\b/g,'ss$1').replace(/\bmm\b/g,'');
 const family=text.match(/\b(hex bolt|hex nut|flat washer|spring washer)\b/)?.[1];
 const size=text.match(/\bm\s*(\d+)\s*(?:x\s*(\d+))?/);
 const grade=text.match(/\bss(304l?|316l?)\b/)?.[1];
 if(!family||!size||!grade||(family==='hex bolt'&&!size[2])||(family!=='hex bolt'&&size[2]))return '';
 const rest=text.replace(family,'').replace(size[0],'').replace('ss'+grade,'').replace(/[\s·,;()]+/g,'');
 // Explicit alternate standards, threads and property classes must not be silently discarded.
 if(rest)return '';
 return `${family}|${size[1]}|${size[2]||''}|${grade}`;
}
export function standardPartRate(rates:RateItem[],description:string):RateItem|undefined {
 const key=norm(description.replace(/[×✕]/g,'x'));const structured=purchaseKey(description);
 const matches=rates.filter(r=>r.active&&r.category==='OTHER'&&['each','piece','pc','pcs','nos','no'].includes(r.unit.toLowerCase())&&r.price>0&&([r.name,`${r.name} ${r.grade}`].some(v=>norm(v.replace(/[×✕]/g,'x'))===key)||(structured!==''&&purchaseKey(r.name)===structured)));
 const manual=matches.filter(r=>!r.id.startsWith('STD-WEB-'));
 return manual.length===1?manual[0]:manual.length===0&&matches.length===1?matches[0]:undefined;
}
// Rate Master can arrive after extraction (including a Firebase quota pause).
// Resolve only pending purchase rows, never touch existing negotiated costs.
export function fillMissingStandardRates(rows:CostRow[],rates:RateItem[],drawing:DrawingDetails,category:string):CostRow[]{
 let changed=false;
 const next=rows.map(r=>{
  if(r.category!=='OTHER'||r.rate>0||String(r.rateSource||'').startsWith('Manual Override')||!r.id.startsWith('bom-purchase-'))return r;
  const rate=standardPartRate(rates,r.item)||(category==='Standard Components'?standardPartRate(rates,`${r.item} ${drawing.material||''}`):undefined);
  if(!rate)return r;
  changed=true;return {...r,rate:rate.price,rateId:rate.id,unit:rate.unit,rateSource:rate.id.startsWith('STD-WEB-')?'Web reference · confirm supplier':'Rate Master',cost:r.costingQty*rate.price,criticalScore:rate.critical_score};
 });return changed?next:rows;
}
export function reviewFeatureRows(rows:CostRow[],data:AIExtraction,drawing:DrawingDetails,scope:string,rates:RateItem[]):CostRow[] {
 data=cleanExtractedFeatures(data);
 const featureRows:Record<string,keyof AIExtraction>={'ai-holes':'holes','ai-thread':'threads','ai-bends':'bends','ai-chamfers':'chamfers','ai-studs':'studs','ai-weld':'welds','ai-weld-job':'welds'};
 const result=rows.filter(r=>{
  if(r.manualQuantity||String(r.rateSource||'').startsWith('Manual Override'))return true;
  const key=featureRows[r.id];
  if(!key||!Array.isArray(data[key]))return true;
  if(key==='threads'&&(data.holes||[]).some(h=>/thread|tap|\bm\d/i.test(String(h.type||''))))return true;
  return (data[key] as unknown[]).length>0;
 });const order=qty(drawing.quantity);
 const retained=new Set<string>();
 const makeRow=(id:string,category:string,item:string,n:number,unit:string,note:string,rate?:RateItem):CostRow=>({id,category,item,drawingQty:note,costingQty:n,unit,rate:rate?.price||0,cost:n*(rate?.price||0),confidence:'Estimated',rateId:rate?.id||null,rateSource:rate?(rate.id.startsWith('STD-WEB-')?'Web reference · confirm supplier':'Rate Master · review basis'):'Rate required',criticalScore:100});
 const existing=(pattern:RegExp)=>result.some(r=>r.category==='PROCESS'&&pattern.test(`${r.item} ${r.rateId||''}`));
 const process=(id:string,name:string,pattern:RegExp,features:EngineeringFeature[],units:string[],fallbackUnit:string)=>{
  if(!features.length)return;
  const auto=result.findIndex(r=>r.id===`review-feature-${id}`);
  retained.add(`review-feature-${id}`);
  const existingIndex=result.findIndex(r=>r.category==='PROCESS'&&pattern.test(`${r.item} ${r.rateId||''}`));
  const matches=rates.filter(r=>r.active&&r.category==='PROCESS'&&pattern.test(`${r.name} ${r.id}`)&&units.includes(String(r.unit||'').toLowerCase())&&r.price>0);
  const rate=matches.length===1?matches[0]:undefined;
  const quantities=features.map(f=>qty(f.quantity??f.qty));const n=quantities.every(Boolean)?quantities.reduce((a,b)=>a+b,0)*order:0;
  if(auto<0&&existingIndex>=0){const r=result[existingIndex];if(!r.manualQuantity&&units.includes(String(r.unit||'').toLowerCase()))result[existingIndex]={...r,costingQty:n,cost:n*r.rate,drawingQty:n?`${n} ${r.unit} · detected feature`:'Detected feature · enter quantity'};return;}
  if(auto>=0){const r=result[auto];if(!r.manualQuantity)result[auto]={...r,costingQty:n,cost:n*r.rate,drawingQty:n?`${n} ${fallbackUnit}(s) · detected feature; confirm operation`:'Detected feature · confirm quantity'};return;}
  result.push(makeRow(`review-feature-${id}`,'PROCESS',name,n,rate?.unit||fallbackUnit,n?`${n} ${fallbackUnit}(s) · detected feature; confirm operation`:'Detected feature · confirm quantity',rate));
 };
 const machining=['Complete manufacturing','Customer-supplied raw material','Customer-supplied components','Machining only'].includes(scope);
 const full=['Complete manufacturing','Customer-supplied raw material','Customer-supplied components'].includes(scope);
 const purchased=['Complete manufacturing','Customer-supplied raw material'].includes(scope);
 if(machining&&data.manufacturing_category!=='Standard Components'){
  const holes=data.holes||[];const threaded=holes.filter(h=>/thread|tap|\bm\d/i.test(String(h.type||'')));const plain=holes.filter(h=>!threaded.includes(h));
  // Sheet holes may be laser-cut; do not introduce drilling automatically where cutting already covers them.
  if(!(data.manufacturing_category==='Sheet Metal'&&existing(/laser|waterjet|plasma/i)))process('holes','Hole processing — confirm method',/drill|boring|proc-bore|proc-drill/i,plain,['hole','holes'],'hole');
  process('threads','Threading / tapping',/thread|tapping|proc-thread/i,(data.threads||[]).length?data.threads!:threaded,['thread','hole','each'],'hole');
  process('chamfers','Chamfering',/chamfer/i,data.chamfers||[],['chamfer','each'],'chamfer');
  if(full)process('bends','Bending / forming',/bend|forming|press brake/i,data.bends||[],['bend','bends'],'bend');
 }
 if(full&&data.manufacturing_category!=='Standard Components'){
  // Existing backend process rows are preferred. A missing process is a pending editable row, not a guessed cycle time.
  for(const f of data.manufacturing_processes||[]){const name=String(f.process||'').trim();if(!name)continue;const key=norm(name);if(!key)continue;retained.add(`review-feature-process-${key}`);if(result.some(r=>r.category==='PROCESS'&&(norm(r.item)===key||norm(r.item).includes(key)||key.includes(norm(r.item)))))continue;
   const groups=[/drill|boring/i,/thread|tap/i,/bend|forming/i,/laser|cutting/i,/weld/i,/chamfer/i,/grind|deburr/i,/mill/i,/turn/i];if(groups.some(g=>g.test(name)&&existing(g)))continue;
   const matching=rates.filter(r=>r.active&&r.category==='PROCESS'&&norm(r.name)===key&&r.price>0);const rate=matching.length===1?matching[0]:undefined;const n=rate&&['job','setup'].includes(rate.unit.toLowerCase())?1:0;
   result.push(makeRow(`review-feature-process-${key}`,'PROCESS',name,n,rate?.unit||'job',n?'Predicted · one job per quotation':'Detected process · enter quantity/time and rate',rate));
  }
 }
 if(purchased){
  const candidates:{description:string;specification:string;quantity:number;source:string}[]=[];
  const add=(description:string,specification:string,quantity:unknown,source:string)=>{if(!description.trim())return;const key=norm(description+' '+specification);if(candidates.some(c=>norm(c.description+' '+c.specification)===key))return;candidates.push({description,specification,quantity:qty(quantity),source});};
  for(const part of purchasedReviewItems(data,drawing,data.manufacturing_category||""))add(part.description,part.specification||'',part.quantity,part.source||'Drawing callout');
  for(const part of data.assembly_parts||[]){const name=String(part.part_name||part.description||'');if(standard.test(name)&&!custom.test(name))add(name,String(part.drawing_no||''),part.quantity,'Assembly BOM · verify MAKE/BUY');}
  // Stud callouts may describe a hole; require an actual stud feature, not a thread alone.
  for(const stud of data.studs||[]){if(/hole|tap/i.test(String(stud.callout||'')))continue;add('Stud / Fastener',String(stud.size||stud.thread||''),stud.quantity,'Drawing stud feature');}
  for(const c of candidates){const name=[c.description,c.specification].filter(Boolean).join(' · ');const key=norm(name);const id=`bom-purchase-auto-${key}`;retained.add(id);const old=result.findIndex(r=>r.id===id);const n=c.quantity*order;
   const found=standardPartRate(rates,name)||(data.manufacturing_category==='Standard Components'&&candidates.length===1?standardPartRate(rates,`${name} ${drawing.material||''}`):undefined);const matches=found?[found]:[];
   if(old>=0){const r=result[old];const matched=r.rate<=0&&!String(r.rateSource||'').startsWith('Manual Override')&&matches.length===1?matches[0]:undefined;const costingQty=r.manualQuantity?r.costingQty:n;const price=matched?.price??r.rate;result[old]={...r,...(matched?{rateId:matched.id,rateSource:matched.id.startsWith('STD-WEB-')?'Web reference · confirm supplier':'Rate Master',unit:matched.unit,criticalScore:matched.critical_score}:{}),rate:price,costingQty,cost:costingQty*price,drawingQty:`${c.quantity||'---'} per part × ${order||'---'} · ${c.source}`};continue;}
   const existingRow=result.findIndex(r=>r.category==='OTHER'&&norm(r.item)===key);
   if(existingRow>=0){const r=result[existingRow];if(found&&r.rate<=0&&!String(r.rateSource||'').startsWith('Manual Override'))result[existingRow]={...r,rate:found.price,rateId:found.id,rateSource:found.id.startsWith('STD-WEB-')?'Web reference · confirm supplier':'Rate Master',cost:r.costingQty*found.price};continue;}
   result.push(makeRow(id,'OTHER',name,n,matches.length===1?matches[0].unit:'each',`${c.quantity||'---'} per part × ${order||'---'} · ${c.source}`,matches.length===1?matches[0]:undefined));
  }
 }
 return result.filter(r=>r.manualQuantity||!(/^(review-feature-|bom-purchase-auto-)/.test(r.id))||retained.has(r.id));
}

// Full manufacturing and customer-supplied stock/component jobs require an
// explicit process route. Never treat an absent route as a free operation.
const requiredProcessScopes = new Set(['Complete manufacturing','Customer-supplied raw material','Customer-supplied components']);
const categoryRoute:Record<string,[string,string]> = {
 'Sheet Metal':['PROC-LASER','Sheet cutting'], 'Plate Fabrication':['PROC-LASER','Plate cutting'],
 'CNC Machining':['PROC-MILL','CNC Milling'], 'Turning':['PROC-TURN','CNC Turning'],
};
export function ensureProcessCost(rows:CostRow[],category:string,scope:string,rates:RateItem[]):CostRow[] {
 if(!requiredProcessScopes.has(scope)||category==='Standard Components')return rows;
 const id='required-process-route';
 const existing=rows.find(r=>r.id===id);
 if(rows.some(r=>r.category==='PROCESS'&&r.id!==id))return existing&&!existing.manualQuantity&&!String(existing.rateSource||'').startsWith('Manual Override')?rows.filter(r=>r.id!==id):rows;
 if(existing&&(existing.manualQuantity||String(existing.rateSource||'').startsWith('Manual Override')))return rows;
 const route=categoryRoute[category];
 const rate=route?rates.find(r=>r.category==='PROCESS'&&r.id===route[0]&&r.active&&r.price>0):undefined;
 const row:CostRow={id,category:'PROCESS',item:rate?.name||route?.[1]||'Manufacturing process — review required',drawingQty:route?'Estimated process route from category · confirm method and quantity/time':'Process route not detected · select operation and enter quantity/time',costingQty:0,unit:rate?.unit||'job',rate:rate?.price||0,cost:0,confidence:'Estimated',rateId:rate?.id||null,rateSource:rate?'Rate Master · verify estimated process route':'Rate / process review required',criticalScore:100};
 if(existing&&JSON.stringify(existing)===JSON.stringify(row))return rows;
 return existing?rows.map(r=>r.id===id?row:r):[...rows,row];
}
export function processReleaseIssue(rows:CostRow[],category:string,scope:string):string {
 if(!requiredProcessScopes.has(scope)||category==='Standard Components')return '';
 const process=rows.filter(r=>r.category.toUpperCase()==='PROCESS');
 if(!process.length)return 'Manufacturing process cost list required';
 if(process.some(r=>!r.item.trim()||r.item==='Manufacturing process — review required'||!r.unit.trim()||!Number.isFinite(r.costingQty)||r.costingQty<=0||!Number.isFinite(r.rate)||r.rate<=0||!Number.isFinite(r.cost)||r.cost<=0||Math.abs(r.cost-r.costingQty*r.rate)>Math.max(.01,r.cost*.000001)))return 'Complete manufacturing process, quantity/time and rate';
 return '';
}
