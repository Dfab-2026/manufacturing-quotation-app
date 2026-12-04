import type {AIExtraction, DrawingDetails, CostRow, RateItem} from './types';
export const stockFields: Record<string, [string,string][]> = {
 'Sheet Metal': [['length_mm','Overall length (mm)'],['width_mm','Overall width (mm)'],['height_mm','Overall height (mm)'],['flat_length_mm','Developed blank length (mm)'],['flat_width_mm','Developed blank width (mm)'],['blank_area_mm2','Developed blank area (mm²)']],
 'Plate Fabrication': [['length_mm','Blank length (mm)'],['width_mm','Blank width (mm)'],['blank_area_mm2','Gross blank area (mm²)']],
 'Piping': [['length_mm','Overall length (mm)'],['outside_diameter_mm','Outside diameter (mm)'],['inside_diameter_mm','Inside diameter (mm)'],['developed_length_mm','Developed tube length (mm)']],
 'Turning': [['length_mm','Finished overall length (mm)'],['finished_diameter_mm','Finished diameter (mm)'],['stock_od_mm','Stock diameter (mm)'],['stock_id_mm','Stock bore (mm; 0 for solid)'],['stock_length_mm','Stock length (mm)']],
 'CNC Machining': [['stock_length_mm','Stock length (mm)'],['stock_width_mm','Stock width (mm)'],['stock_height_mm','Stock thickness (mm)']],
 'Structural Fabrication': [['section_profile','Section profile / size'],['member_length_mm','Total member cut length (mm)'],['mass_per_m_kg','Section mass (kg/m)']],
 'Extrusion': [['cross_section_mm2','Cross-section area (mm²)'],['developed_length_mm','Stock length (mm)']],
 'Pressure Vessel & Tank': [['shell_diameter_mm','Shell diameter (mm)'],['shell_length_mm','Shell length (mm)'],['shell_blank_area_mm2','Developed shell blank area (mm²)'],['other_components_weight_kg','Other components raw weight (kg; 0 if none)']],
 'Casting': [['weight_kg','Finished casting weight (kg)'],['casting_yield_pct','Casting yield (%)']],
 'Forging': [['stock_od_mm','Billet diameter (mm)'],['stock_id_mm','Billet bore (mm; 0 for solid)'],['stock_length_mm','Billet length (mm)']],
 'Additive Manufacturing': [['volume_mm3','Finished solid volume (mm³)'],['weight_kg','Finished part weight (kg)'],['feedstock_yield_pct','Feedstock yield (%)']],
 'Assembly': [['component_count','Component count']],
 'Standard Components': [],
 'Review Required': [],
};
// Keep the detailed engineering schema for costing; expose only the primary dimensions in review.
export function simpleStockFields(data:AIExtraction,category:string):[string,string][] {
 if(category==='Sheet Metal'){const flat=['flat_length_mm','flat_width_mm'].some(k=>stockValue(data,k)!==''||k in (data.manufacturing_review_fields||{}));return [[flat?'flat_length_mm':'length_mm',flat?'Total flat length (mm)':'Total length (mm)'],[flat?'flat_width_mm':'width_mm',flat?'Total flat width (mm)':'Total width (mm)']];}
 if(category==='Plate Fabrication')return stockFields[category].slice(0,2);
 if(category==='Piping')return [stockFields[category][0],['width_mm','Overall width (mm; envelope)'],...stockFields[category].slice(1)];
 if(category==='Casting'||category==='Additive Manufacturing')return [];
 return stockFields[category]||[];
}
function simpleFlatArea(data:AIExtraction,drawing:DrawingDetails):number {
 if(stockValue(data,'flat_length_mm')!==''||stockValue(data,'flat_width_mm')!==''||data.assembly_parts?.length||data.bends?.length||/bend|fold|formed|enclosure|assembly|weldment/i.test(`${drawing.description} ${data.part_form||''}`))return 0;
 if((data.stock_role_conflicts||[]).some(k=>/length|width|area/.test(k))||(data.conflicting_fields||[]).some(k=>/length|width|area/i.test(k)))return 0;
 const l=Number(stockValue(data,'length_mm')),w=Number(stockValue(data,'width_mm'));
 return l>0&&w>0&&Number.isFinite(l*w)?l*w:0;
}
export function simpleReviewThickness(data:AIExtraction,drawing:DrawingDetails,category:string):number {
 if(category==='Piping'&&!data.manual_review_fields?.thickness_mm&&!('thickness_mm' in (data.manufacturing_review_fields||{}))&&!data.stock_role_conflicts?.includes('thickness_mm')&&!(data.conflicting_fields||[]).some(f=>/thickness/i.test(f))&&!(drawing.thickness_mm>0)&&data.stock_role_measurements?.thickness_mm?.value)return Number(reviewPositive(data.stock_role_measurements.thickness_mm.value))||0;
 if(!data.manual_review_fields?.thickness_mm&&data.stock_role_measurements?.thickness_mm?.formula==='inverse_geometry')return Number(reviewPositive(data.stock_role_measurements.thickness_mm.value))||0;
 if(data.manual_review_fields?.thickness_mm||drawing.thickness_mm>0&&!['v130 derived wall','v146 inverse geometry'].includes(data.thickness_basis||'')&&!(['vector wall estimate','CAD paired wall estimate'].includes(data.thickness_basis||'')&&data.manual_review_fields?.inside_diameter_mm))return Number.isFinite(drawing.thickness_mm)&&drawing.thickness_mm>0?drawing.thickness_mm:0;
 if(['Sheet Metal','Plate Fabrication'].includes(category))return Number(reviewFieldValue(data,drawing,category,'thickness_mm'))||0;
 if(category!=='Piping'||data.assembly_parts?.length||/assembly|spool|flange|reducer|adapto?r|elbow|tee|manifold|rectangular|square|\brhs\b|\bshs\b/i.test(`${drawing.description} ${data.part_form||''}`)||(data.conflicting_fields||[]).some(f=>/thickness|diameter/i.test(f)))return 0;
 const od=Number(stockValue(data,'outside_diameter_mm')),id=Number(stockValue(data,'inside_diameter_mm'));
 return od>id&&id>0?Number(((od-id)/2).toFixed(6)):Number(reviewFieldValue(data,drawing,category,'thickness_mm'))||0;
}
export function reviewNeedsThickness(category:string,scope:string):boolean {
 return scope === 'Complete manufacturing' && ['Sheet Metal','Plate Fabrication','Piping','Pressure Vessel & Tank'].includes(category);
}
export function stockDensity(material:string):number { const m=String(material||"").toLowerCase();if(/(?:ss|aisi)\s*304l?\b|304l?ss\b/.test(m))return 7930;if(/^(?:304|304l)$/.test(m.trim()))return 7930;if(/stainless|\bss\s*\d|\dss\b|\baisi\s*3/.test(m)||/^(?:316l?|321|201|202|430)$/.test(m.trim()))return 8000;if(/aluminium|aluminum|\baa\s*(1100|5052)\b/.test(m))return 2700;if(/mild steel|carbon steel|structural steel|galvanized steel|\be250\b|^ms$/.test(m))return 7850;if(/copper|\bc11000\b/.test(m))return 8960;if(/brass|\bcw508l\b/.test(m))return 8500;if(/titanium/.test(m))return 4500;return 0;}
function cadReviewDensity(data:AIExtraction,material:string,density:number):number {
 if(!data.cad_geometry)return density;
 const m=String(material||"").toLowerCase();
 if(/(?:ss|aisi|sus)\s*316l?\b|316l?ss\b|^(?:316|316l)$/.test(m.trim()))return 7980;
 if(/stainless/.test(m)&&!/(?:ss|aisi|sus)\s*\d/.test(m))return 7930;
 return density;
}
const norm=(v:unknown)=>String(v??'').toLowerCase().replace(/[^a-z0-9]/g,'');
const aliases:Record<string,string[]>={length_mm:['length','overall length','overall x','blank length','overall axial length','finished overall length','total axial length','axial overall length','total length','end to end length','face to face length','pipe overall length','tube overall length','overall length mm','total length mm','finished overall length mm'],finished_diameter_mm:['finished diameter','rod diameter','shaft diameter','finished rod diameter','finished shaft diameter','finished diameter mm'],width_mm:['width','overall width','overall y','blank width','total width','envelope width','overall envelope width'],height_mm:['height','overall height','overall z'],blank_area_mm2:['developed blank area','flat pattern area','blank area'],outside_diameter_mm:['od','outside diameter','outer diameter','pipe od','tube od','pipe outside diameter','tube outside diameter','outside diameter mm'],inside_diameter_mm:['id','inside diameter','inner diameter','pipe id','tube id','pipe inside diameter','tube inside diameter','inside diameter mm'],developed_length_mm:['developed length','developed tube length','developed centerline length','developed centreline length','centerline length','centreline length','tube cut length','pipe cut length','straight tube length','straight pipe length','tube developed length','pipe developed length','cut length of tube','cut length of pipe','developed length mm','developed tube length mm'],flat_length_mm:['flat pattern length','flat length'],flat_width_mm:['flat pattern width','flat width'],member_length_mm:['member length','total member length','total member cut length'],shell_diameter_mm:['shell diameter','shell od'],shell_length_mm:['shell length'],stock_od_mm:['stock diameter','stock od','stock outside diameter'],stock_id_mm:['stock id','stock bore','stock inside diameter'],stock_length_mm:['stock length'],stock_width_mm:['stock width'],stock_height_mm:['stock height','stock thickness']};
export function reviewText(value:unknown):string { const text=String(value??''); return /^(?:not detected|not available|not extracted|not found|not provided|unknown|none|null|n\/a|review required|predicted(?: \/ review required)?|engineering drawing|not specified|[-—]+)$/i.test(text.trim())?'':text; }
export function reviewPositive(value:unknown):number|'' {const n=Number(value);return Number.isFinite(n)&&n>0?n:'';}
export function stockValue(data:AIExtraction,key:string):string {
 const custom=data.manufacturing_review_fields||{}; if(key in custom)return custom[key];
 const legacy=stockFields[Object.keys(stockFields).find(c=>stockFields[c].some(([k])=>k===key))||'']?.find(([k])=>k===key)?.[1];if(legacy&&legacy in custom)return custom[legacy];
 if(data.stock_role_conflicts?.includes(key))return '';
 const conflictNames:Record<string,string[]>={length_mm:['Length','Overall length'],width_mm:['Width','Overall width'],thickness_mm:['Thickness','Wall thickness'],finished_diameter_mm:['Finished diameter','Rod diameter'],developed_length_mm:['Developed length','Tube cut length'],raw_weight_kg:['Purchasing weight'],blank_area_mm2:['Developed blank area'],cross_section_mm2:['Profile cross-section area'],mass_per_m_kg:['Section mass per meter'],shell_blank_area_mm2:['Shell blank area'],other_components_weight_kg:['Other components weight'],feedstock_yield_pct:['Feedstock yield'],casting_yield_pct:['Casting yield'],volume_mm3:['Finished solid volume'],component_count:['Component count'],outside_diameter_mm:['Outside diameter'],inside_diameter_mm:['Inside diameter']};
 if((data.conflicting_fields||[]).some(v=>(conflictNames[key]||[]).some(n=>n.toLowerCase()===v.toLowerCase())))return '';
 const role=data.stock_role_measurements?.[key]; if(role&&Number.isFinite(role.value))return role.value>0||(['stock_id_mm','other_components_weight_kg'].includes(key)&&role.value===0)?String(role.value):'';
 const direct=(data as Record<string,unknown>)[key]; if(typeof direct==='number'&&Number.isFinite(direct)&&(direct>0||(['stock_id_mm','other_components_weight_kg'].includes(key)&&direct===0)))return String(direct); if(key==='section_profile')return reviewText(direct); if(key==='length_mm'||key==='width_mm'||key==='height_mm'){const axis=key==='length_mm'?'x':key==='width_mm'?'y':'z';const size=data.cad_geometry?.dimensions_mm?.[axis];if(typeof size==='number'&&size>0&&Number.isFinite(size))return String(size);}
 if(['blank_area_mm2','cross_section_mm2','mass_per_m_kg','volume_mm3','casting_yield_pct','component_count','raw_weight_kg','weight_kg','shell_blank_area_mm2','other_components_weight_kg','feedstock_yield_pct'].includes(key))return '';
 const labels=(aliases[key]||[key.replace(/_mm2?$|_kg$/,'').replace(/_/g,' ')]).map(norm);
 const values=[...new Set((data.dimensions||[]).filter(d=>labels.includes(norm(d.label))&&Number(d.value_mm)>0).map(d=>Number(d.value_mm)))];return values.length===1?String(values[0]):'';
}
// Called only after the original file hash and requested category are verified.
// New evidence wins. Prior same-source measurements fill gaps, not conflicts.
export function recoverReanalysisInputs(fresh:AIExtraction, previous:AIExtraction, nextDrawing:DrawingDetails, oldDrawing:DrawingDetails, category:string):AIExtraction {
 const roles={...fresh.stock_role_measurements};
 const next:AIExtraction={...fresh,stock_role_measurements:roles};
 const same=previous.manufacturing_category===category;
 const finished=new Set(['length_mm','width_mm','finished_diameter_mm']);
 const keys=new Set([...(stockFields[category]||[]).map(([key])=>key),'thickness_mm',...(category==='Piping'?['width_mm']:[])]);
 const blocked=(key:string)=>fresh.stock_role_conflicts?.includes(key)||(fresh.conflicting_fields||[]).some(x=>{
   const names=[key,key.replace(/_mm2?$|_kg$/,'').replace(/_/g,' '),...(aliases[key]||[])];return names.some(n=>norm(n)===norm(x));
 });
 for(const key of keys){
   if(blocked(key)||stockValue(next,key)!==''||fresh.manual_review_fields?.[key]||key in (fresh.manufacturing_review_fields||{}))continue;
   if(previous.stock_role_conflicts?.includes(key)||(previous.conflicting_fields||[]).some(x=>[key,key.replace(/_mm2?$|_kg$/,'').replace(/_/g,' '),...(aliases[key]||[])].some(n=>norm(n)===norm(x))))continue;
   const prior=previous.stock_role_measurements?.[key];
   if(!same && !finished.has(key))continue;
   if(!same && !((previous.dimensions||[]).some(d=>key==='length_mm'?/^(?:overall(?: axial)?|finished overall|total(?: axial)?|axial overall|end.to.end|face.to.face) length$/i.test(String(d.label||'')):key==='width_mm'?/^(?:overall|total|envelope) width$/i.test(String(d.label||'')):/^(?:finished(?: rod| shaft)?|rod|shaft) diameter$/i.test(String(d.label||''))) || (prior?.basis && (key==='length_mm'?/overall|axial|end.to.end|face.to.face/i.test(prior.basis):key==='width_mm'?/overall width|envelope width|total width/i.test(prior.basis):/finished|rod|shaft/i.test(prior.basis)))))continue;
   // Do not recycle formula-derived, manual or category-specific stock guesses.
   if(prior?.formula||previous.manual_review_fields?.[key]||key in (previous.manufacturing_review_fields||{}))continue;
   const text=stockValue(previous,key);
   if(key==='section_profile'&&text){(next as Record<string,unknown>).section_profile=text;continue;}
   const value=Number(text);
   if(!text||!Number.isFinite(value)||value<0||(value===0&&!(['stock_id_mm','other_components_weight_kg'].includes(key)&&prior?.status==='Extracted')))continue;
   roles[key]={value,status:'Predicted',basis:'Previous extraction of the same source: '+(prior?.basis||key)};
   (next as Record<string,unknown>)[key]=value;
 }
 // Common identity fields are independent of the selected costing interpretation.
 for(const key of ['drawing_no','revision','description','material'] as const){
   if(reviewText(nextDrawing[key])||blocked(key)||!reviewText(oldDrawing[key]))continue;
   nextDrawing[key]=oldDrawing[key];
   if(previous.manual_review_fields?.[key])next.manual_review_fields={...next.manual_review_fields,[key]:true};
   if(key==='material')next.material=previous.material;
   else next[key]=oldDrawing[key];
 }
 if(!nextDrawing.thickness_mm&&same&&!blocked('thickness_mm')&&roles.thickness_mm?.value>0)nextDrawing.thickness_mm=roles.thickness_mm.value;
 // Printed weight is independent of costing category; never copy a geometry or history prediction.
 if(!nextDrawing.weight_kg&&!fresh.weight_kg&&!fresh.drawing_stated_weight_kg&&!fresh.drawing_weight_candidate_kg&&!blocked('weight_kg')&&!(fresh.conflicting_fields||[]).some(x=>/weight|mass/i.test(x))&&previous.drawing_stated_weight_kg&&previous.drawing_stated_weight_kg>0&&!(previous.conflicting_fields||[]).some(x=>/weight|mass/i.test(x))){
   next.drawing_stated_weight_kg=previous.drawing_stated_weight_kg;next.weight_kg=previous.drawing_stated_weight_kg;next.weight_source='drawing_stated';nextDrawing.weight_kg=previous.drawing_stated_weight_kg;
 }
 return next;
}

// Equality is valid only for a positively identified straight single tube.
function straightTubeLength(data:AIExtraction,drawing:DrawingDetails,category:string,key:string):number {
 if(category!=='Piping'||!['length_mm','developed_length_mm'].includes(key))return 0;
 const form=`${data.part_form||''} ${drawing.description||''}`;
 const safe=/\bstraight\b/i.test(form)&&/\b(?:pipe|tube)\b/i.test(form)&&!data.assembly_parts?.length&&!data.bends?.length&&!data.purchased_callouts?.length&&!data.assembly_weight_includes_purchased_parts&&!/assembly|spool|flange|reducer|adapto?r|elbow|tee|manifold|bend|curved|rectangular|square|weldment/i.test(form)&&!(data.stock_role_conflicts||[]).some(k=>/length/.test(k))&&!(data.conflicting_fields||[]).some(k=>/length/i.test(k));
 if(!safe)return 0;
 const other=key==='length_mm'?'developed_length_mm':'length_mm';
 if(data.stock_role_measurements?.[other]?.formula==='straight_tube_length')return 0;
 return Number(reviewPositive(stockValue(data,other)))||0;
}
// Recompute only V134 formula predictions, never overwrite extracted or manually entered values.
export function refreshCategoryPredictions(data:AIExtraction,drawing:DrawingDetails):AIExtraction {
 if(!data.category_reanalysis && data.manufacturing_category!=='Piping' && !Object.values(data.stock_role_measurements||{}).some(r=>r.formula))return refreshInversePredictions(data,drawing);
 const roles={...data.stock_role_measurements};
 const next:AIExtraction={...data,stock_role_measurements:roles};
 const p=(key:string)=>Number(reviewPositive(stockValue(next,key)))||0;
 const manual=(key:string)=>!!data.manual_review_fields?.[key]||key in (data.manufacturing_review_fields||{});
 // Recalculate saved straight-length predictions from independent inputs.
 for(const [key,role] of Object.entries(roles))if(role.formula==='straight_tube_length'){
  delete roles[key];if(!manual(key))(next as Record<string,unknown>)[key]=null;
 }
 for(const key of ['length_mm','developed_length_mm']){
  if(manual(key)||stockValue(next,key)!=='')continue;
  const value=straightTubeLength(next,drawing,data.manufacturing_category||'',key);
  if(value>0){roles[key]={value,status:'Predicted',basis:'Straight single tube: axial length equals developed centreline length',formula:'straight_tube_length'};(next as Record<string,unknown>)[key]=value;}
 }

 const conflict=(data.conflicting_fields||[]).some(x=>/diameter|thickness/i.test(x))||(data.stock_role_conflicts||[]).some(x=>/diameter|thickness/i.test(x));
 const safePipe=(data.manufacturing_category==='Piping'||data.category_reanalysis==='Piping')&&!data.assembly_parts?.length&&!/assembly|spool|flange|reducer|adapto?r|elbow|tee|manifold|rectangular|square|\brhs\b|\bshs\b/i.test(`${drawing.description||''} ${data.part_form||''}`)&&!conflict;
 if(safePipe){
  const od=p('outside_diameter_mm'),id=p('inside_diameter_mm'),t=Number(reviewPositive(drawing.thickness_mm))||0;
  if(['vector wall estimate','CAD paired wall estimate'].includes(data.thickness_basis||'')&&manual('inside_diameter_mm')&&!manual('thickness_mm')&&od>id&&id>0){
   const wall=Number(((od-id)/2).toFixed(6));roles.thickness_mm={value:wall,status:'Predicted',basis:'(OD − manually reviewed ID) / 2',formula:'pipe_thickness'};next.thickness_mm=wall;next.thickness_basis='v130 derived wall';
  }
  if(od>2*t&&t>0&&!id&&!manual('inside_diameter_mm'))roles.inside_diameter_mm={value:od-2*t,status:'Predicted',basis:'OD − 2 × wall thickness',formula:'pipe_id'};
  if(id>0&&t>0&&!od&&!manual('outside_diameter_mm'))roles.outside_diameter_mm={value:id+2*t,status:'Predicted',basis:'ID + 2 × wall thickness',formula:'pipe_od'};
 }
 for(const [key,role] of Object.entries(roles)) {
  if(!role.formula||role.formula==='inverse_geometry'||role.formula==='straight_tube_length')continue;
  if(data.manual_review_fields?.[key]||key in (data.manufacturing_review_fields||{})){delete roles[key];continue;}
  const od=p('outside_diameter_mm'),id=p('inside_diameter_mm'),t=Number(reviewPositive(drawing.thickness_mm))||0;
  const conflict=(data.conflicting_fields||[]).some(x=>/diameter|thickness/i.test(x))||(data.stock_role_conflicts||[]).some(x=>/diameter|thickness/i.test(x));
  let value=0;
  if(role.formula==='pipe_id'&&!conflict&&od>2*t&&t>0)value=od-2*t;
  if(role.formula==='pipe_od'&&!conflict&&id>0&&t>0)value=id+2*t;
  if(role.formula==='pipe_thickness'&&!conflict&&od>id&&id>0)value=(od-id)/2;
  if(role.formula==='flat_area'&&!(data.conflicting_fields||[]).some(x=>/length|width|area/i.test(x)))value=p('flat_length_mm')*p('flat_width_mm');
  value=Number.isFinite(value)&&value>0?Number(value.toFixed(6)):0;
  roles[key]={...role,value};
  (next as Record<string,unknown>)[key]=value||null;
 }
 return refreshInversePredictions(next,drawing);
}
// Inverse geometry uses only independently known inputs; never use assembly mass
// or a predicted mass to infer the dimensions that generated it.
function inverseGeometry(data:AIExtraction,drawing:DrawingDetails,category:string,key:string):number {
 const blocked=(data.stock_role_conflicts||[]).length||(data.conflicting_fields||[]).some(x=>/weight|mass|length|width|height|area|volume|diameter|thickness/i.test(x));
 if(blocked||data.assembly_parts?.length||data.assembly_weight_includes_purchased_parts||data.purchased_callouts?.length)return 0;
 const form=`${drawing.description||''} ${data.part_form||''}`;
 if(/assembly|weldment|spool|flange|reducer|adapto?r|elbow|tee|manifold/i.test(form))return 0;
 const p=(k:string)=>Number(reviewPositive(stockValue(data,k)))||0;
 const density=cadReviewDensity(data,drawing.material||"",stockDensity(drawing.material||""));
 const mass=data.manual_review_fields?.weight_kg?drawing.weight_kg:data.drawing_stated_weight_kg||(data.weight_source==='drawing_stated'?drawing.weight_kg:0);
 const geometryEdited=[...Object.keys(data.manual_review_fields||{}),...Object.keys(data.manufacturing_review_fields||{})].some(k=>/length|width|height|diameter|thickness|area|volume/.test(k));
 const volume=(!geometryEdited?Number(data.cad_geometry?.volume_mm3)||0:0)||(data.manual_review_fields?.volume_mm3?p('volume_mm3'):0)||(density>0&&mass>0?mass*1e9/density:0);
 const t=Number(drawing.thickness_mm)||0;
 if(category==='Extrusion'&&volume>0){const area=p('cross_section_mm2'),l=p('developed_length_mm');if(key==='cross_section_mm2'&&l>0)return volume/l;if(key==='developed_length_mm'&&area>0)return volume/area;}
 if(category==='Structural Fabrication'&&mass>0){const l=p('member_length_mm'),m=p('mass_per_m_kg');if(key==='mass_per_m_kg'&&l>0)return mass*1000/l;if(key==='member_length_mm'&&m>0)return mass*1000/m;}
 if(category==='Piping'&&/tube|pipe|piping/i.test(form+' '+(data.manufacturing_category||''))&&!/rectangular|square|\brhs\b|\bshs\b|bend|curved/i.test(form)&&!data.bends?.length){
  const od=p('outside_diameter_mm'),id=p('inside_diameter_mm'),l=p('developed_length_mm');
  if(key==='inside_diameter_mm'&&volume>0&&od>0&&l>0){const sq=od*od-4*volume/(Math.PI*l);if(sq>0&&sq<od*od)return Math.sqrt(sq);}
  if(key==='outside_diameter_mm'&&volume>0&&id>0&&l>0)return Math.sqrt(id*id+4*volume/(Math.PI*l));
  if(key==='developed_length_mm'&&volume>0&&od>id&&id>0)return 4*volume/(Math.PI*(od*od-id*id));
  if(key==='thickness_mm'&&volume>0&&od>0&&l>0){const sq=od*od-4*volume/(Math.PI*l);if(sq>0&&sq<od*od)return (od-Math.sqrt(sq))/2;}
 }
 // Net mass cannot establish the envelope of a perforated or formed blank.
 if(['Sheet Metal','Plate Fabrication'].includes(category)&&/rectangular|rectangle|flat plate|flat sheet/i.test(form)&&volume>0&&!data.bends?.length&&!data.holes?.length&&!data.slots?.length&&!/bend|fold|formed|enclosure|cutout|perforat/i.test(form)){
  const flat=category==='Sheet Metal'&&(p('flat_length_mm')>0||p('flat_width_mm')>0);const lk=flat?'flat_length_mm':'length_mm',wk=flat?'flat_width_mm':'width_mm';const l=p(lk),w=p(wk);
  if(key===lk&&w>0&&t>0)return volume/(w*t);
  if(key===wk&&l>0&&t>0)return volume/(l*t);
  if(key==='thickness_mm'&&l>0&&w>0)return volume/(l*w);
 }
 return 0;
}
// Persist formula-derived candidates as source-labelled role measurements. Clear
// old inverse values first so stale geometry cannot feed its own next calculation.
function refreshInversePredictions(data:AIExtraction,drawing:DrawingDetails):AIExtraction {
 const roles={...data.stock_role_measurements};const next:AIExtraction={...data,stock_role_measurements:roles};
 const explicit=new Set(Object.keys(data.manufacturing_review_fields||{}));
 for(const [key,role] of Object.entries(roles))if(role.formula==='inverse_geometry'){
   delete roles[key];if(!explicit.has(key)&&!data.manual_review_fields?.[key])(next as Record<string,unknown>)[key]=null;
 }
 const category=data.manufacturing_category||'';
 const keys=['Piping','Sheet Metal','Plate Fabrication'].includes(category)?[...(stockFields[category]||[]).map(([key])=>key),'thickness_mm']:(stockFields[category]||[]).map(([key])=>key);
 const pending:Record<string,number>={};
 for(const key of keys){if(explicit.has(key)||data.manual_review_fields?.[key]||stockValue(next,key)!==''||data.stock_role_conflicts?.includes(key))continue;
   const value=inverseGeometry(next,drawing,category,key);if(Number.isFinite(value)&&value>0)pending[key]=Number(value.toFixed(6));
 }
 // Only infer one independently missing dimension per geometry. Never solve
 // simultaneous unknowns by chaining multiple speculative equations.
 if(category==='Piping'&&pending.inside_diameter_mm&&pending.thickness_mm&&Object.keys(pending).length===2)delete pending.thickness_mm;
 if(Object.keys(pending).length===1)for(const [key,value] of Object.entries(pending)){
   roles[key]={value,status:'Predicted',basis:'Inverse geometry from independent mass/volume and dimensions',formula:'inverse_geometry'};(next as Record<string,unknown>)[key]=value;
   if(key==='thickness_mm')next.thickness_basis='v146 inverse geometry';
 }
 return next;
}
// Derived suggestions are recalculated from the current draft, never a previous drawing.
export function reviewFieldValue(data:AIExtraction,drawing:DrawingDetails,category:string,key:string):string {
 const explicit=stockValue(data,key); if(explicit!=='' || key in (data.manufacturing_review_fields||{}) || data.stock_role_conflicts?.includes(key))return explicit;
 const p=(k:string)=>Number(stockValue(data,k))||0;
 if(key==='weight_kg' && drawing.weight_kg>0)return String(drawing.weight_kg);
 if(key==='volume_mm3'&&category==='Additive Manufacturing'&&drawing.weight_kg>0&&stockDensity(drawing.material)>0)return String(drawing.weight_kg*1e9/stockDensity(drawing.material));
 if(key==='weight_kg'&&category==='Additive Manufacturing'&&p('volume_mm3')>0&&stockDensity(drawing.material)>0)return String(p('volume_mm3')*stockDensity(drawing.material)/1e9);
 if(key==='blank_area_mm2'&&category==='Sheet Metal'&&p('flat_length_mm')>0&&p('flat_width_mm')>0)return String(p('flat_length_mm')*p('flat_width_mm'));
 if(key==='blank_area_mm2'&&category==='Plate Fabrication'&&p('length_mm')>0&&p('width_mm')>0)return String(p('length_mm')*p('width_mm'));
 const straight=straightTubeLength(data,drawing,category,key);if(straight>0)return String(straight);
 if(key==='width_mm'&&category==='Piping'&&/\bstraight\b/i.test(`${data.part_form||''} ${drawing.description||''}`)&&/\b(?:tube|pipe)\b/i.test(`${data.part_form||''} ${drawing.description||''}`)&&!data.assembly_parts?.length&&!data.bends?.length&&!data.purchased_callouts?.length&&!data.assembly_weight_includes_purchased_parts&&!/assembly|spool|flange|reducer|adapto?r|elbow|tee|manifold|rectangular|square|\brhs\b|\bshs\b/i.test(`${drawing.description} ${data.part_form||''}`)&&!(data.conflicting_fields||[]).some(f=>/width|diameter/i.test(f))) {const od=p('outside_diameter_mm');if(od>0)return String(od);}

 // Only for a single round tube, not an assembly, flange or rectangular section.
 if(key!=='thickness_mm'&&category==='Piping'&&!data.assembly_parts?.length&&!/assembly|spool|flange|reducer|adapto?r|elbow|tee|manifold|rectangular|square|\brhs\b|\bshs\b/i.test(`${drawing.description} ${data.part_form||''}`)&& !(data.conflicting_fields||[]).some(f=>/thickness|diameter/i.test(f))) {
   const t=simpleReviewThickness(data,drawing,category),od=p('outside_diameter_mm'),id=p('inside_diameter_mm');
   if(t>0&&key==='inside_diameter_mm'&&od>2*t)return String(Number((od-2*t).toFixed(6)));
   if(t>0&&key==='outside_diameter_mm'&&id>0)return String(Number((id+2*t).toFixed(6)));
 }
 const inferred=inverseGeometry(data,drawing,category,key);
 return Number.isFinite(inferred)&&inferred>0?String(Number(inferred.toFixed(6))):'';
}
export function reviewFieldStatus(data:AIExtraction|null|undefined,key:string,value:unknown):string {
 if(!data||value===null||value===undefined||String(value).trim()===''||(value===0&&!['stock_id_mm','other_components_weight_kg'].includes(key)))return '';
 if(key==='manufacturing_category'&&value==='Review Required')return '';
 if(data.manual_review_fields?.[key] || key in (data.manufacturing_review_fields||{}))return 'Manual';
 if(data.stock_role_measurements?.[key]?.status==='Extracted')return 'Extracted';
 // Existing data may be a visual guess, filename inference or calculation. Mark it
 // provisional unless explicit current-drawing evidence is available.
 if(key==='weight_kg'&&data.weight_source==='drawing_stated')return 'Extracted';
 if(key==='weight_kg'&&data.weight_source==='cad_solid_volume')return 'Predicted';
 return 'Predicted';
}
export function materialIdentity(v:string):string { const x=v.toLowerCase(); const ss=x.match(/(?:\b(?:ss|aisi|sus)\s*|\b)(201|202|304l?|316l?|321|430)(?=\b|ss\b)/);if(ss)return 'ss'+ss[1];return norm(x); }
export function matchingRate(rates:RateItem[],material:string):RateItem|undefined {
 const k=materialIdentity(material);if(!k)return;
 const matches=rates.filter(r=>{
  if(!r.active||r.category!=='MATERIAL'||!['kg','kgs','kilogram','kilograms','inr/kg','₹/kg'].includes(r.unit.toLowerCase().trim())||!(Number(r.price)>0))return false;
  const grade=r.grade.trim(), name=materialIdentity(r.name), combined=materialIdentity(`${r.name} ${grade}`), explicit=materialIdentity(grade);
  // An explicit stainless grade is authoritative over the family label.
  if(grade&&/^ss\d/.test(explicit))return explicit===k;
  return combined===k||(!grade&&name===k)||(!!grade&&norm(grade)===norm(material))||norm(`${r.name} ${grade}`)===norm(material);
 });return matches.length===1?matches[0]:undefined;
}
// Preserve actual grade/specification when the extraction family is a placeholder.
export function resolvedDrawingMaterial(raw:AIExtraction['material'],fallback:string):string {
 const parts=[raw?.family,raw?.grade,raw?.specification].map(reviewText).map(v=>v.trim()).filter(Boolean);
 const alternate=reviewText(fallback).trim();
 if(parts.length===1&&/^(?:stainless steel|stainless|ss)$/i.test(parts[0])&&/^ss\d/.test(materialIdentity(alternate)))return alternate;
 return [...new Set(parts)].join(' ')||alternate;
}
export function stockWeight(data:AIExtraction,drawing:DrawingDetails,category:string,density:number):number|null {
 const p=(k:string)=>{const n=Number(reviewFieldValue(data,drawing,category,k));return Number.isFinite(n)&&n>0?n:0;}; const manual=p('raw_weight_kg'); if(manual)return manual; if('raw_weight_kg' in (data.manufacturing_review_fields||{}))return null;
 const t=simpleReviewThickness(data,drawing,category), l=p('stock_length_mm');let volume=0;
 if(category==='Sheet Metal')volume=(p('blank_area_mm2')||p('flat_length_mm')*p('flat_width_mm'))*t;
 if(category==='Plate Fabrication')volume=(p('blank_area_mm2')||p('length_mm')*p('width_mm'))*t;
 if(category==='Piping'){if(data.stock_role_conflicts?.includes('developed_length_mm')&&!('developed_length_mm' in (data.manufacturing_review_fields||{})))return null;const od=p('outside_diameter_mm'), id=p('inside_diameter_mm');if(od>0&&id>0&&id<od&&(!p('inside_diameter_mm')||!(t>0)||Math.abs((od-id)/2-t)<0.05))volume=Math.PI*(od*od-id*id)/4*p('developed_length_mm');}
 if(category==='Turning'||category==='Forging'){const od=p('stock_od_mm'), id=Number(stockValue(data,'stock_id_mm'));if(stockValue(data,'stock_id_mm').trim()!==''&&id>=0&&id<od)volume=Math.PI*(od*od-id*id)/4*l;}
 if(category==='CNC Machining')volume=l*p('stock_width_mm')*p('stock_height_mm');
 if(category==='Extrusion')volume=p('cross_section_mm2')*p('developed_length_mm');
 if(category==='Structural Fabrication'){const kg=p('member_length_mm')/1000*p('mass_per_m_kg');if(kg>0)return kg;}
 if(category==='Pressure Vessel & Tank'){const rest=stockValue(data,'other_components_weight_kg');const area=p('shell_blank_area_mm2');if(rest.trim()!==''&&Number.isFinite(Number(rest))&&Number(rest)>=0&&area>0&&t>0&&density>0)return area*t*density/1e9+Number(rest);}
 if(category==='Additive Manufacturing'){const yieldPct=p('feedstock_yield_pct'),finished=p('weight_kg');if(yieldPct>0&&yieldPct<=100&&finished>0)return finished/(yieldPct/100);}
 if(category==='Casting'){const yieldPct=p('casting_yield_pct'),finished=p('weight_kg');if(yieldPct>0&&yieldPct<=100&&finished>0)return finished/(yieldPct/100);}
 const kg=volume*density/1e9;return Number.isFinite(kg)&&kg>0?kg:null;
}
// Review weight is per finished piece, never an order total or a costing allowance.
export function reviewWeights(data:AIExtraction|null|undefined,drawing:DrawingDetails,category=data?.manufacturing_category||'') {
 const positive=(v:unknown)=>Number(reviewPositive(v))||0;
 const d=normalizeSingleSolidParts(data||{});
 const manual=!!d.manual_review_fields?.weight_kg || d.weight_source==='manual';
 const conflict=(d.conflicting_fields||[]).some(x=>/^(?:finished |drawing )?(?:weight|mass|weight_kg)$/i.test(x.trim())) || !!d.stock_role_conflicts?.includes('weight_kg');
 const printed=positive(d.drawing_stated_weight_kg) || (d.weight_source==='drawing_stated'&&!manual?positive(d.weight_kg)||positive(drawing.weight_kg):0);
 const visual=positive(d.drawing_weight_candidate_kg);
 const unit=positive(d.weight_kg)||positive(drawing.weight_kg);
 const density=cadReviewDensity(d,drawing.material,stockDensity(drawing.material));
 const volume=positive(d.cad_geometry?.volume_mm3);
 const cadGeometryEdited=Object.keys(d.manual_review_fields||{}).some(k=>k!=='material'&&/thickness|length|width|height|diameter|area|volume|section|stock/.test(k))||Object.keys(d.manufacturing_review_fields||{}).some(k=>/thickness|length|width|height|diameter|area|volume|section|stock/.test(k));
 const geometrySource=['cad_solid_volume','geometry_prediction','calculated_geometry','predicted','calculated'].includes(d.weight_source||'');
 const geometryEdited=Object.keys(d.manual_review_fields||{}).some(k=>k!=='weight_kg'&&/material|thickness|length|width|height|diameter|area|volume|section|stock/.test(k));
 const geometryConflict=(d.stock_role_conflicts||[]).some(k=>k!=='raw_weight_kg'&&k!=='weight_kg') || (d.conflicting_fields||[]).some(x=>/material|thickness|diameter|length|width|height|area|volume/i.test(x));
 let predicted=0, predictionBasis='';
 const cadMassConflict=(d.conflicting_fields||[]).some(x=>/material|weight|mass|volume/i.test(x))||!!d.stock_role_conflicts?.includes('volume_mm3');
 if(density&&volume&&!cadMassConflict&&!cadGeometryEdited) {predicted=volume*density/1e9;predictionBasis='CAD solid volume × material density';}
 if(!predicted&&density&&!geometryConflict&&!(d.category_reanalysis&&d.assembly_weight_includes_purchased_parts)&&!d.assembly_parts?.length&&!/assembly|weldment|spool|manifold/i.test(drawing.description||'')) {
  const p=(key:string)=>positive(reviewFieldValue(d,drawing,category,key));
  const t=positive(simpleReviewThickness(d,drawing,category));let v=0;
  if(category==='Sheet Metal'&&t) {const developed=p('blank_area_mm2')||p('flat_length_mm')*p('flat_width_mm');v=(developed||simpleFlatArea(d,drawing))*t;predictionBasis=developed?'Developed blank geometry; gross estimate before cutouts':'Overall rectangular envelope; provisional estimate before cutouts; confirm flat blank';}
  if(category==='Plate Fabrication'&&t) {v=(p('blank_area_mm2')||p('length_mm')*p('width_mm'))*t;predictionBasis='Plate geometry; gross estimate before cutouts';}
  if(category==='Piping'&&!/flange|reducer|adapto?r|elbow|tee|rectangular|square|\brhs\b|\bshs\b/i.test(`${drawing.description} ${d.part_form||''}`)) {
   const od=p('outside_diameter_mm'),id=p('inside_diameter_mm'),len=p('developed_length_mm');
   if(od>id&&id>0&&len>0&&(!t||Math.abs((od-id)/2-t)<.05)) {v=Math.PI*(od*od-id*id)/4*len;predictionBasis='Same-section tube geometry × material density';}
  }
  if(category==='Turning'&&d.category_reanalysis==='Turning'&&/\bsolid\b/i.test(`${d.part_form||''} ${drawing.description||''}`)&&/\b(?:rod|shaft|bar|cylinder)\b/i.test(`${d.part_form||''} ${drawing.description||''}`)&&!/hollow|bore|step|taper|thread|groove|keyway|assembly/i.test(`${d.part_form||''} ${drawing.description||''}`)&&!d.holes?.length&&!d.slots?.length&&!d.threads?.length&&!d.purchased_callouts?.length){
   const dia=p('finished_diameter_mm'),len=p('length_mm');if(dia>0&&len>0){v=Math.PI*dia*dia*len/4;predictionBasis='Solid cylindrical finished envelope × density; approximate gross weight, confirm machining features';}
  }
  if(category==='Extrusion') {v=p('cross_section_mm2')*p('developed_length_mm');predictionBasis='Profile cross-section × developed length × density';}
  if(category==='Additive Manufacturing') {v=positive(stockValue(d,'volume_mm3'));predictionBasis='Finished solid volume × material density';}
  if(v>0&&Number.isFinite(v))predicted=v*density/1e9;
 }
 if(!predicted&&!manual&&!printed&&!geometryEdited&&!geometryConflict&&density&&(geometrySource||(!d.weight_source&&d.weight_prediction?.source==='geometry_prediction'))) {
  predicted=unit;predictionBasis='Existing engineering geometry prediction';
 }
 if(!Number.isFinite(predicted)||predicted<=0) {predicted=0;predictionBasis='';}
 const candidate=!manual&&!printed&&!visual&&!geometryEdited&&!geometryConflict&&(d.weight_source==='ai_candidate_review_required'||d.weight_source==='detected_unverified'||(!d.weight_source&&unit>0))?unit:0;
 // Visual reading is distinguished from native/OCR confirmation. Never promote
 // a generic model prediction to a printed weight. A manual edit is authoritative
 // for the working review only, and leaves the source values intact.
 const history=d.historical_weight;
 const historical=history&&history.category===category&&materialIdentity(history.material)===materialIdentity(drawing.material)&&!geometryEdited&&!geometryConflict&&!conflict&&history.sample_count>=2&&Object.keys(history.dimensions).length>=2&&Object.entries(history.dimensions).every(([key,value])=>{const current=key==='thickness_mm'?drawing.thickness_mm:Number(reviewFieldValue(d,drawing,category,key));return current>0&&value>0&&Math.abs(current-value)<=Math.max(.001,value*.000001);})?positive(history.weight_kg):0;
 const effective=manual?positive(drawing.weight_kg):printed||visual||(!conflict?(predicted||historical||candidate):0);
 const source=manual?'Manual':printed?'Drawing stated':effective&&visual?'AI-read drawing weight':effective&&predicted?'Predicted / CAD':effective&&historical?'Historical estimate — confirm':effective&&candidate?'Detected weight — unverified':'Not available';
 return {printed,visual,predicted,predictionBasis:predicted?predictionBasis:historical?history!.basis:predictionBasis,candidate,effective,source,conflict};
}
// Older STEP responses populated assembly_parts with product-name metadata even
// for a single measured solid. Keep real assembly rows and all purchase evidence.
export function normalizeSingleSolidParts(data:AIExtraction):AIExtraction {
 const cad=data.cad_geometry;
 if(cad?.parser_status!=='parsed'||Number(cad.part_count)!==1||!(Number(cad.volume_mm3)>0)||data.part_form==='Assembly'||data.manufacturing_category==='Assembly'||data.assembly_weight_includes_purchased_parts||!data.assembly_parts?.length)return data;
 if(!data.assembly_parts.every(p=>p.description==='Component name read from CAD assembly tree'&&!p.material&&!p.drawing_no&&Number(p.quantity)===1&&![p.length_mm,p.width_mm,p.height_mm,p.thickness_mm].some(v=>Number(v)>0)))return data;
 return {...data,assembly_parts:[]};
}
export function reviewMaterialBasis(data:AIExtraction,drawing:DrawingDetails,category:string,density:number) {
 data=normalizeSingleSolidParts(data);
 density=cadReviewDensity(data,drawing.material,density);
 const stock=stockWeight(data,drawing,category,density);
 const explicit='raw_weight_kg' in (data.manufacturing_review_fields||{});
 const weights=reviewWeights(data,drawing,category);
 const single=!data.purchased_callouts?.length && !(Number(data.cad_geometry?.part_count||0)>1) && data.part_form!=='Assembly' && ['Sheet Metal','Plate Fabrication','Piping','Turning','CNC Machining','Extrusion','Structural Fabrication','Forging','Casting','Additive Manufacturing','Pressure Vessel & Tank'].includes(category) && !data.assembly_parts?.length && !/assembly|spool|manifold|weldment/i.test(drawing.description||'');
 if(stock) {
  const predictedTube=category==='Piping'&&['thickness_mm','inside_diameter_mm','outside_diameter_mm'].some(k=>data.stock_role_measurements?.[k]?.status==='Predicted'&&!data.manual_review_fields?.[k]);
  if(single&&!data.assembly_weight_includes_purchased_parts&&weights.effective>0&&stock+Math.max(.001,weights.effective*.005)<weights.effective) {
   if(!explicit&&!weights.conflict&&reviewText(drawing.material).trim()&&!(data.conflicting_fields||[]).some(x=>/material|weight|mass/i.test(x)))return {kg:weights.effective,source:'Finished mass only; calculated stock below net weight; confirm stock allowance',provisional:true};
   return {kg:null,source:'Stock weight is below finished weight — check dimensions',provisional:false};
  }
  return {kg:stock,source:explicit?'Manual stock weight':predictedTube?'Predicted tube-only geometry; confirm wall specification':'Stock geometry / extracted stock weight',provisional:!explicit&&predictedTube};
 }
 const envelope=category==='Sheet Metal'&&!explicit&&density>0?simpleFlatArea(data,drawing)*Number(drawing.thickness_mm)*density/1e9:0;
 if(envelope>0&&!weights.conflict&&!(data.conflicting_fields||[]).some(x=>/material|thickness/i.test(x))&&envelope+Math.max(.001,weights.effective*.005)>=weights.effective)return {kg:envelope,source:'Predicted rectangular blank; confirm developed dimensions and allowances',provisional:true};
 // Never turn an assembly's total mass into a single material grade, or override
 // explicitly cleared/conflicting stock inputs. Finished mass is a provisional
 // lower-bound basis only; scrap and machining allowance still need review.
 const independentCad=Number(data.cad_geometry?.volume_mm3)>0&&Number(data.cad_geometry?.part_count)===1&&(data.cad_geometry?.parser_status==='parsed'||(['CNC Machining','Turning','Forging'].includes(category)&&data.weight_source==='cad_solid_volume'))&&weights.effective>0&&/CAD|Drawing stated|Manual/.test(weights.source);
 const independentStockOnly=(key:string)=>!/weight|mass|material|volume/i.test(key);
 const blocked=(data.stock_role_conflicts||[]).some(k=>!independentCad||!independentStockOnly(k)) || (data.conflicting_fields||[]).some(x=>/weight|mass|material|thickness|diameter|stock|blank|length|width|height/i.test(x)&&!(independentCad&&independentStockOnly(x))) || (stockFields[category]||[]).some(([k])=>k in (data.manufacturing_review_fields||{})&&String(data.manufacturing_review_fields?.[k]??'').trim()==='');
 if(!data.assembly_weight_includes_purchased_parts&&!explicit&&!blocked&&single&&reviewText(drawing.material).trim()&&weights.effective>0&&!weights.conflict) return {kg:weights.effective,source:`${weights.source} · finished mass only; stock allowance pending`,provisional:true};
 return {kg:null,source:'Stock weight required',provisional:false};
}
export function reviewedMaterialRows(rows:CostRow[],data:AIExtraction,drawing:DrawingDetails,category:string,scope:string,rates:RateItem[],density:number,useStock=true):CostRow[] {
 if(scope!=='Complete manufacturing'||category==='Standard Components')return rows.filter(r=>r.category!=='MATERIAL');
 // Multiple independent material components remain editable; never collapse assembly BOM.
 if(rows.filter(r=>r.category==='MATERIAL').length>1)return rows;
 const basis=reviewMaterialBasis(data,drawing,category,density);const kg=basis.kg;const rate=matchingRate(rates,drawing.material);const quantity=Number(drawing.quantity);const total=kg&&Number.isInteger(quantity)&&quantity>0?kg*quantity:0;
 const existing=rows.find(r=>r.category==='MATERIAL'&&r.unit.trim().toLowerCase()==='kg'&&materialIdentity(r.item)===materialIdentity(drawing.material));
 const keepRate=!!existing&&Number.isFinite(existing.rate)&&existing.rate>0&&(!rate||String(existing.rateSource||'').startsWith('Manual Override'));
 const price=keepRate?existing!.rate:rate?.price||0;
 const row:CostRow={id:'reviewed-raw-material',category:'MATERIAL',item:drawing.material||'Material — review required',drawingQty:kg?`${kg.toFixed(3)} kg/pc × ${quantity}${basis.provisional ? (basis.source.includes("finished mass")?" · provisional finished mass":" · provisional material basis") : ""}`:'Stock weight required',costingQty:total,unit:'kg',rate:price,cost:total*price,confidence:'Estimated',rateId:keepRate?existing!.rateId:rate?.id||null,rateSource:(keepRate?existing!.rateSource||'Existing material rate':rate?'Rate Master · grade matched':'Rate not configured / ambiguous')+(basis.provisional?' · '+basis.source:''),criticalScore:100};
 const previous=rows.find(r=>r.stockUnitWeightKg);
 if(previous && useStock && category!=='Assembly')return applyStockPricing(rows,data,drawing,category,scope,rates);
 if(existing && (existing.manualQuantity||String(existing.rateSource||'').startsWith('Manual Override')))return [ {...row, ...(existing.manualQuantity?{costingQty:existing.costingQty,manualQuantity:true,cost:existing.costingQty*price}:{})},...rows.filter(r=>r.category!=='MATERIAL') ];
 const result=[row,...rows.filter(r=>r.category!=='MATERIAL')];
 return useStock?applyStockPricing(result,data,drawing,category,scope,rates):result;
}

// Resolve all missing material rates, not just the first line. A generic single
// material line may inherit the reviewed drawing grade; independent BOM lines may not.
export function fillMissingMaterialRates(rows:CostRow[],rates:RateItem[],material:string):CostRow[] {
 const materialRows=rows.filter(r=>r.category.toUpperCase()==='MATERIAL');
 let changed=false;
 const updated=rows.map(row=>{
  if(row.category.toUpperCase()!=='MATERIAL'||!['kg','kgs','kilogram','kilograms','inr/kg','₹/kg'].includes(row.unit.toLowerCase().trim()))return row;
  const generic=!reviewText(row.item).trim()||/^material(?:\s*[—-]\s*review required)?$/i.test(row.item.trim());
  const item=materialRows.length===1&&generic&&reviewText(material).trim()?material.trim():row.item;
  if(String(row.rateSource||'').startsWith('Manual Override')){if(item===row.item)return row;changed=true;return {...row,item};}
  const matched=matchingRate(rates,item);
  // A linked material rate must follow the master, including a disabled/zero rate.
  const linked=row.rateId?rates.find(r=>r.id===row.rateId):undefined;
  const validLinked=linked&&matchingRate([linked],item);
  const rate=validLinked||matched;
  if(row.rate>0&&item===row.item&&(!row.rateId||(!rates.length)||rate?.id===row.rateId&&row.rate===rate.price))return row;
  if(!rate&&item===row.item){
   if(row.rateId&&rates.length&&row.rate>0){changed=true;return {...row,rate:0,cost:0,rateSource:'Rate Master · missing, inactive or incompatible material rate'};}
   return row;
  }
  changed=true;
  return {...row,item,rate:rate?.price||0,rateId:rate?.id||null,rateSource:(rate?'Rate Master · Auto matched material':'Rate not configured / ambiguous')+(row.drawingQty?.includes('provisional')?' · '+row.drawingQty:''),criticalScore:rate?.critical_score??100,cost:row.costingQty*(rate?.price||0)};
 });
 return changed?updated:rows;
}

// Repair unresolved automatic material lines in active and restored workspaces.
// Net weight is a provisional lower bound, never a replacement for explicit stock or BOM.
export function repairMissingMaterialQuantity(rows:CostRow[],data:AIExtraction,drawing:DrawingDetails,category:string,scope:string):CostRow[] {
 if(scope!=='Complete manufacturing'||category==='Standard Components'||rows.some(r=>r.id.startsWith('bom-purchase-')&&r.costingQty>0))return rows;
 const materials=rows.filter(r=>r.category==='MATERIAL');
 if(materials.length!==1)return rows;
 const old=materials[0];
 if(old.manualQuantity||old.costingQty>0||old.unit.trim().toLowerCase()!=='kg')return rows;
 const basis=reviewMaterialBasis(data,drawing,category,stockDensity(drawing.material));
 const qty=Number(drawing.quantity);
 if(!basis.kg||!Number.isSafeInteger(qty)||qty<=0)return rows;
 const total=Number((basis.kg*qty).toFixed(6));
 return rows.map(r=>r===old?{...r,costingQty:total,cost:total*r.rate,confidence:basis.provisional?'Estimated':r.confidence,drawingQty:`${basis.kg!.toFixed(3)} kg/pc × ${qty}${basis.provisional?' · provisional material basis':''}`,rateSource:`${r.rateSource||'Rate Master'} · ${basis.source}`}:r);
}

// Stock allocation uses compatible geometry and catalogue prices, never net mass
// as a substitute for a missing developed blank or raw machining dimensions.
export function applyStockPricing(rows:CostRow[],input:AIExtraction,drawing:DrawingDetails,category:string,scope:string,rates:RateItem[]):CostRow[] {
 const data=normalizeSingleSolidParts(input);
 if(scope!=='Complete manufacturing'||category==='Standard Components'||category==='Assembly')return rows;
 const materialRows=rows.filter(r=>r.category==='MATERIAL');
 if(materialRows.length!==1)return rows;
 const old=materialRows[0];
 const manualRate=String(old.rateSource||'').startsWith('Manual Override');
 if(!old.stockUnitWeightKg&&(old.manualQuantity||manualRate||old.id.startsWith('manual-')||old.rateSource?.startsWith('Material Calculator')))return rows;
 const fallback=()=>old.stockUnitWeightKg?reviewedMaterialRows(rows.filter(r=>r!==old),data,drawing,category,scope,rates,stockDensity(drawing.material),false):rows;
 if(!rates.length)return rows;
 if(data.assembly_parts?.length||Number(data.cad_geometry?.part_count||0)>1||'raw_weight_kg' in (data.manufacturing_review_fields||{})||data.stock_role_conflicts?.length||(data.conflicting_fields||[]).some(x=>/material|weight|thickness|diameter|length|width|stock|blank/i.test(x)))return fallback();
 const form=`${drawing.description||''} ${data.part_form||''}`;
 if(/assembly|weldment|spool|manifold/i.test(form))return fallback();
 const p=(key:string)=>Number(reviewFieldValue(data,drawing,category,key))||0;
 const quantity=Number(drawing.quantity);if(!Number.isSafeInteger(quantity)||quantity<=0)return fallback();
 // If blank size is incomplete, a confirmed/estimated net mass and matching
 // sheet thickness still provide a provisional prorated cost. Do not pretend
 // to know pieces-per-sheet, nesting or the physical purchase count.
 if(['Sheet Metal','Plate Fabrication'].includes(category)&&!data.purchased_callouts?.length&&!data.assembly_weight_includes_purchased_parts&&!old.manualQuantity&&!manualRate){
  const flat=category==='Sheet Metal'&&(p('flat_length_mm')>0||p('flat_width_mm')>0);
  const l=p(flat?'flat_length_mm':'length_mm'),w=p(flat?'flat_width_mm':'width_mm');
  const t=simpleReviewThickness(data,drawing,category),mass=reviewWeights(data,drawing,category).effective;
  const compatibleGrade=materialIdentity(drawing.material);
  const noKgRate=!matchingRate(rates,drawing.material)&&(!(old.rate>0)||!!old.stockUnitWeightKg);
  if(noKgRate&&compatibleGrade&&mass>0&&t>0&&(!l||!w)&&!(data.bends?.length||/bend|fold|formed|enclosure/i.test(form))){
   const options=rates.flatMap(r=>{
    if(!r.active||r.category!=='MATERIAL'||r.unit!=='sheet'||materialIdentity(r.grade)!==compatibleGrade||!(r.price>0&&Number.isFinite(r.price)))return [];
    const match=r.name.match(/^Stock Sheet (\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?) mm(?: \((?:Full|Half|Quarter|Custom)\))?$/);
    const sl=Number(r.length_mm||match?.[1]),sw=Number(r.width_mm||match?.[2]),st=Number(r.thickness_mm||match?.[3]);
    const density=Number(r.density_kg_m3)||stockDensity(drawing.material);
    const stockKg=sl*sw*st*density/1e9;
    if(!(sl>0&&sw>0&&st>0&&Number.isFinite(stockKg)&&stockKg>=mass)||Math.abs(st-t)>.001||Math.max(l,w)>Math.max(sl,sw))return [];
    return [{r,stockKg,cost:mass*quantity/stockKg*r.price}];
   }).sort((a,b)=>a.cost-b.cost||a.r.id.localeCompare(b.r.id));
   const best=old.manualStockSelection?options.find(o=>o.r.id===old.rateId)||options[0]:options[0];
   if(best){const {r,stockKg,cost}=best;const row:CostRow={id:'ai-material-stock',category:'MATERIAL',item:`${r.name} — ${r.grade}`,unit:'sheet',rate:r.price,rateId:r.id,costingQty:mass*quantity/stockKg,cost,confidence:'Estimated',criticalScore:r.critical_score,stockUnitWeightKg:stockKg,stockOrderQty:quantity,drawingQty:`${mass.toFixed(3)} kg/pc × ${quantity} · sheet fit pending`,rateSource:'Rate Master · provisional weight × sheet price / sheet weight; verify blank dimensions',...(old.manualStockSelection&&old.rateId===r.id?{manualStockSelection:true}:{})};return JSON.stringify(row)===JSON.stringify(old)?rows:rows.map(r=>r===old?row:r);}
  }
 }
 let shape='',l=0,w=0,t=0,od=0,area=0,profile='';
 if(['Sheet Metal','Plate Fabrication','CNC Machining'].includes(category)){
   if(data.purchased_callouts?.length||data.assembly_weight_includes_purchased_parts)return fallback();
   shape='sheet';
   if(category==='CNC Machining'){l=p('stock_length_mm');w=p('stock_width_mm');t=p('stock_height_mm');}
   else {const flat=category==='Sheet Metal'&&(p('flat_length_mm')>0||p('flat_width_mm')>0);if(category==='Sheet Metal'&&!flat&&!simpleFlatArea(data,drawing))return fallback();l=p(flat?'flat_length_mm':'length_mm');w=p(flat?'flat_width_mm':'width_mm');t=simpleReviewThickness(data,drawing,category);}
   area=w*t;
 } else if(category==='Piping'){
   if(/flange|reducer|adapto?r|elbow|tee|rectangular|square|bend|curved/i.test(form)||data.bends?.length)return fallback();
   shape='length'; l=p('developed_length_mm');od=p('outside_diameter_mm');t=simpleReviewThickness(data,drawing,category); const id=p('inside_diameter_mm');
   if(!(od>2*t&&t>0&&id>0&&Math.abs(od-2*t-id)<.05))return fallback();area=Math.PI*(od*od-id*id)/4;
 } else if(['Turning','Forging'].includes(category)){
   shape='bar';l=p('stock_length_mm');od=p('stock_od_mm');if(stockValue(data,'stock_id_mm').trim()!=='0')return fallback();area=Math.PI*od*od/4;
 } else if(['Structural Fabrication','Extrusion'].includes(category)){
   // A profile designation is essential: equal section areas do not imply equal profiles.
   profile=stockValue(data,'section_profile').trim();if(!profile)return fallback();
   shape='profile';l=p(category==='Structural Fabrication'?'member_length_mm':'developed_length_mm');
   const d=cadReviewDensity(data,drawing.material,stockDensity(drawing.material));
   area=category==='Structural Fabrication'&&d>0?p('mass_per_m_kg')*1e6/d:p('cross_section_mm2');
 } else return fallback();
 // Explicit grade aliases, no broad family matching or suffix substitution.
 const grade=(v:string)=>{const s=materialIdentity(v);if(/^ss\d/.test(s))return s;const m=v.toUpperCase().match(/\b(E250|1100|5052|C11000|CW508L)\b/);return m?.[1]||s;};
 const key=grade(drawing.material);
 const sheetDensities=shape==='sheet'?rates.filter(r=>r.active&&r.category==='MATERIAL'&&r.unit==='sheet'&&grade(r.grade)===key&&Number(r.density_kg_m3)>0).map(r=>Number(r.density_kg_m3)):[];
 const density=sheetDensities.length?Math.max(...sheetDensities):cadReviewDensity(data,drawing.material,stockDensity(drawing.material));
 if(!key||!(l>0&&area>0&&density>0))return fallback();
 const net=reviewWeights(data,drawing,category).effective;
 if(!data.assembly_weight_includes_purchased_parts&&!data.purchased_callouts?.length&&net>0&&area*l*density/1e9+Math.max(.001,net*.005)<net)return fallback();
 if(shape==='sheet'&&!(w>0&&t>0))return fallback();
 const gap=3, fit=(a:number,b:number)=>Math.floor((a+gap)/(b+gap));
 // Sheet/plate prices are prorated by the reviewed finished mass, not by
 // the number of rectangular blanks. Dimensions still validate stock fit.
 const pieceWeight=Number(drawing.weight_kg);
 const weightPricedSheet=shape==='sheet'&&['Sheet Metal','Plate Fabrication'].includes(category)&&Number.isFinite(pieceWeight)&&pieceWeight>0;
 const options=rates.flatMap(rate=>{
   if(!rate.active||rate.category!=='MATERIAL'||rate.unit!==(shape==='profile'?'length':shape)||grade(rate.grade)!==key||!(rate.price>0&&Number.isFinite(rate.price)))return [];
   if(shape==='profile'){const m=rate.name.match(/^Stock Profile (\d+(?:\.\d+)?) mm \| (.+)$/);if(!m||m[2].trim().toLowerCase()!==profile.toLowerCase())return [];const sl=Number(m[1]),capacity=fit(sl,l);if(!Number.isSafeInteger(capacity)||capacity<=0)return [];const stockKg=sl*area*density/1e9,allocated=quantity/capacity,purchase=Math.ceil(allocated)*rate.price;return stockKg>0&&Number.isFinite(purchase)?[{rate,capacity,stockKg,allocated,purchase,amount:allocated*rate.price}]:[];}
   const pattern=shape==='sheet'?/^Stock Sheet (\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?) mm(?: \((?:Full|Half|Quarter|Custom)\))?$/:shape==='length'?/^Stock Tube (\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?) mm$/:/^Stock Round Bar (\d+(?:\.\d+)?)x(\d+(?:\.\d+)?) mm$/;
   const m=rate.name.match(pattern);if(!m)return [];const sl=Number(m[1]),sw=Number(m[2]),st=Number(m[3]);
   if(!(sl>0&&sw>0)||Math.abs((shape==='sheet'?st:sw)-(shape==='sheet'?t:od))>.001||shape==='length'&&Math.abs(st-t)>.001)return [];
   const capacity=shape==='sheet'?Math.max(fit(sl,l)*fit(sw,w),fit(sl,w)*fit(sw,l)):fit(sl,l);
   if(!Number.isSafeInteger(capacity)||capacity<=0)return [];
   const optionDensity=shape==='sheet'&&Number(rate.density_kg_m3)>0?Number(rate.density_kg_m3):density;
   if(shape==='sheet'&&net>0&&area*l*optionDensity/1e9+Math.max(.001,net*.005)<net)return [];
   const stockKg=(shape==='sheet'?sl*sw*t:sl*area)*optionDensity/1e9;
   const allocated=weightPricedSheet?pieceWeight*quantity/stockKg:quantity/capacity, purchase=Math.ceil(quantity/capacity)*rate.price;
   if(!(stockKg>0&&Number.isFinite(purchase)))return [];
   return [{rate,capacity,stockKg,allocated,purchase,amount:allocated*rate.price}];
 }).sort((a,b)=>a.amount-b.amount||a.purchase-b.purchase||a.rate.id.localeCompare(b.rate.id));
 const matchingOverride=old.stockUnitWeightKg&&(old.manualQuantity||manualRate)?options.find(o=>o.rate.id===old.rateId&&o.rate.unit===old.unit&&`${o.rate.name} — ${o.rate.grade}`===old.item):undefined;
 const explicitlySelected=old.manualStockSelection?options.find(o=>o.rate.id===old.rateId&&o.rate.unit===old.unit):undefined;
 const best=matchingOverride||explicitlySelected||options[0];if(!best)return fallback();
 const {rate,capacity,stockKg,allocated}=best;
 const price=matchingOverride&&manualRate?old.rate:rate.price;
 const costingQty=matchingOverride&&old.manualQuantity?old.costingQty:allocated;
 const row:CostRow={id:'ai-material-stock',category:'MATERIAL',item:`${rate.name} — ${rate.grade}`,unit:rate.unit,rate:price,rateId:rate.id,costingQty,cost:costingQty*price,confidence:'Estimated',criticalScore:rate.critical_score,stockUnitWeightKg:stockKg,stockCapacity:capacity,stockOrderQty:quantity, ...(explicitlySelected?{manualStockSelection:true}:{}), ...(matchingOverride&&old.manualQuantity?{manualQuantity:true}:{}),drawingQty:`${quantity} pc · ${capacity} pc/${rate.unit} · ${Math.ceil(quantity/capacity)} stock to buy${weightPricedSheet?` · ${pieceWeight.toFixed(3)} kg/pc`:""}`,rateSource:matchingOverride&&manualRate?old.rateSource:weightPricedSheet?"Rate Master · reviewed weight × sheet price / sheet weight · 3 mm fit gap; offcuts excluded":'Rate Master · allocated stock cost · 3 mm gap · provisional offcut reuse; verify stock/finish'};
 if(JSON.stringify(row)===JSON.stringify(old))return rows;
 return rows.map(r=>r===old?row:r);
}


// Guarantee an editable material obligation for complete manufacturing, even
// when extraction misses the material line entirely. Keep explicit/BOM rows.
export function ensureMaterialCost(rows:CostRow[],data:AIExtraction,drawing:DrawingDetails,category:string,scope:string,rates:RateItem[]):CostRow[]{
 if(scope!=='Complete manufacturing'||category==='Standard Components')return rows;
 const material=rows.filter(r=>r.category.toUpperCase()==='MATERIAL');
 if(!material.length)return ensureMaterialCost(reviewedMaterialRows(rows,data,drawing,category,scope,rates,stockDensity(drawing.material)),data,drawing,category,scope,rates);
 if(material.length!==1)return rows;
 const old=material[0];
 if(old.manualQuantity||old.id.startsWith('manual-')||old.rateSource?.startsWith('Manual Override')||old.rateSource?.startsWith('Material Calculator')||old.stockUnitWeightKg)return rows;
 const weight=reviewWeights(data,drawing,category);
 const quantity=Number(drawing.quantity);
 if(!['Sheet Metal','Plate Fabrication'].includes(category)&&data.weight_source!=='historical_prediction')return rows;
 if(data.assembly_parts?.length||data.purchased_callouts?.length||data.assembly_weight_includes_purchased_parts||'raw_weight_kg' in (data.manufacturing_review_fields||{})||data.stock_role_conflicts?.length||weight.conflict)return rows;
 if(!['kg','kgs','kilogram','kilograms'].includes(old.unit.toLowerCase().trim())||!Number.isSafeInteger(quantity)||quantity<1)return rows;
 if(!reviewText(drawing.material).trim()||materialIdentity(old.item)!==materialIdentity(drawing.material))return rows;
 const kg=weight.effective*quantity;
 if(old.costingQty===kg&&old.cost===kg*old.rate)return rows;
 return rows.map(r=>r===old?{...r,costingQty:kg,cost:kg*r.rate,drawingQty:kg>0?`${weight.effective.toFixed(3)} kg/pc × ${quantity} · ${weight.source}`:'Weight required',confidence:'Estimated'}:r);
}

// Final release checks apply to each drawing, not just the active tab.
export function materialReleaseIssue(drawing:DrawingDetails,rows:CostRow[],category:string,scope:string):string{
 const material=rows.filter(r=>r.category.toUpperCase()==='MATERIAL');
 if(scope!=='Complete manufacturing'||category==='Standard Components')return '';
 if(!reviewText(drawing.material).trim()||/^material$/i.test(drawing.material.trim()))return 'Material grade required';
 if(drawing.weight_basis?.startsWith('Conflicting weight'))return 'Resolve conflicting weight sources';
 if(!Number.isFinite(drawing.weight_kg)||drawing.weight_kg<=0)return 'Weight per piece required';
 if(!Number.isSafeInteger(drawing.quantity)||drawing.quantity<=0)return 'Product quantity required';
 if(!material.length)return 'Raw material cost required';
 if(material.some(r=>!Number.isFinite(r.costingQty)||r.costingQty<=0||!Number.isFinite(r.rate)||r.rate<=0||!r.unit.trim()||!Number.isFinite(r.cost)||r.cost<=0||Math.abs(r.cost-r.rate*r.costingQty)>Math.max(.01,r.cost*.000001)))return 'Complete raw material quantity and rate';
 return '';
}
