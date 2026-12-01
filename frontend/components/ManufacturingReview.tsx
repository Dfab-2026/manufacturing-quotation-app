"use client";
import {simpleStockFields,reviewFieldValue,reviewFieldStatus} from "@/lib/reviewCosting";
import type {AIExtraction, AnalysisResponse, DrawingDetails, BomReport} from "@/lib/types";
import {categoryOf} from "@/lib/manufacturing";

export function ExtractionStatus({analysis}:{analysis:AnalysisResponse|null}) {
 const runs=analysis?.ai_raw?.provider_runs || [];
 const warnings=analysis?.extraction_warnings || [];
 return <div className="mi-status" role="status"><div className="mi-heading"><div><small>EXTRACTION REPORT</small><b>{analysis?.source_format || "Drawing"} · {analysis?.learning_source || "Review source"}</b></div><span className="mi-pill">{warnings.length ? `${warnings.length} review notices` : "Review source evidence"}</span></div>
 {analysis?.ai_raw?.learning_context&&<p className="mi-hint">Manufacturing knowledge {analysis.ai_raw.learning_context.version} · {analysis.ai_raw.learning_context.category} · {analysis.ai_raw.learning_context.reference_count} eligible reference example(s) · {analysis.ai_raw.learning_context.status.replace(/_/g," ")}</p>}
 {runs.length>0 && <div className="mi-engines">{runs.map(run=><div key={run.provider}><small>{run.provider}</small><b>{run.status.replace(/_/g," ")}</b><span title={run.detail}>{run.model ? `${run.model} · ` : ""}{run.detail}</span></div>)}</div>}
 {analysis?.ai_raw?.edocr2_evidence && <details><summary>Engineering OCR evidence (eDOCr2)</summary><p className="mi-hint">{analysis.ai_raw.edocr2_evidence.detail} These are unverified candidates, not approved stock dimensions.</p>{analysis.ai_raw.edocr2_evidence.pages.map(p=><div key={p.page}><b>Page {p.page} — {p.status.replace(/_/g," ")}</b>{p.truncated&&<p>Some candidate text was shortened.</p>}{([['Dimensions',p.dimensions],['GD&T',p.gdt],['Tables',p.tables],['Other text',p.other],['Tesseract comparison',p.tesseract_dimensions],['Error',p.error]] as const).filter(([,v])=>v).map(([label,value])=><div key={label}><small>{label}</small><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere',maxHeight:240,overflow:'auto'}}>{value}</pre></div>)}</div>)}</details>}
 {warnings.length>0&&<details><summary>View extraction warnings ({warnings.length})</summary><ul>{warnings.map((w,i)=><li key={i}>{w}</li>)}</ul></details>}</div>;
}
export default function ManufacturingReview({data,drawing,onChange,multipleMaterials=false}:{data:AIExtraction|null;drawing:DrawingDetails;onChange:(d:AIExtraction)=>void;multipleMaterials?:boolean}) {
 if(!data)return null;
 const category=categoryOf(data);
 const scope=data.quotation_scope||"Complete manufacturing";
 const custom=data.manufacturing_review_fields||{};
 const update=(key:string,value:string)=>onChange({...data,manual_review_fields:{...data.manual_review_fields,[key]:true},review_confirmations:{...data.review_confirmations,[key]:""},...{[key]:key==='section_profile'?value:value===''?null:Number(value)},manufacturing_review_fields:{...custom,[key]:value}});
 const fields=scope==='Complete manufacturing'&&category!=='Standard Components'&&category!=='Review Required'?simpleStockFields(data,category):[];
 return <>
 {fields.map(([key,label])=><label key={key}><span>{label}{reviewFieldStatus(data,key,reviewFieldValue(data,drawing,category,key)) && <small className="review-field-source" title={data.stock_role_measurements?.[key]?.basis}>{reviewFieldStatus(data,key,reviewFieldValue(data,drawing,category,key))}</small>}</span><input type={key==='section_profile'?'text':'number'} min="0" step="any" value={reviewFieldValue(data,drawing,category,key)} placeholder="Not available — enter value" onChange={e=>update(key,e.target.value)}/></label>)}
 {multipleMaterials&&<p className="v129-basis-note">Multiple material components: review purchasing weights individually in the cost sheet.</p>}

 </>;
}
export function PlanningSummary({data,bom,onRefresh}:{data:AIExtraction|null;bom?:BomReport;onRefresh:()=>void}){
 const route=data?.engineering_intelligence?.process_route||data?.process_route||[];
 return <section className="mi-review"><div className="mi-heading"><div><small>MANUFACTURING PLAN</small><b>BOM & operation sequence</b></div><button type="button" className="btn secondary" onClick={onRefresh}>Refresh BOM</button></div><div className="mi-route">{route.length?route.map((r,i)=><span key={i}>{i+1}. {r}</span>):<p>Confirm manufacturing operations in the engineering details below.</p>}</div><div className="mi-table"><table><thead><tr><th>Component</th><th>Material</th><th>Quantity</th><th>Weight (kg)</th><th>Source</th></tr></thead><tbody>{bom?.items?.length?bom.items.map((item,i)=><tr key={i}><td>{item.description}</td><td>{item.material||"Review"}</td><td>{item.quantity} {item.unit}</td><td>{item.weight_kg||"—"}</td><td>{item.source}</td></tr>):<tr><td colSpan={5}>BOM is not available yet. Refresh after confirming engineering inputs.</td></tr>}</tbody></table></div><p className="mi-hint">Suggested operations and BOM quantities require engineering confirmation. Edit the existing cost sheet below to set approved rates, quantities and charges.</p></section>;
}
