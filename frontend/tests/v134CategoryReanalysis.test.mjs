import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
const api=readFileSync(new URL('../lib/api.ts',import.meta.url),'utf8');
test('category changes require explicit confirmation, not an immediate review edit',()=>{
 assert.match(page,/onChange=\{\(e\) => \{if\(validQuotationCategory\(e.target.value\)[^\n]*setPendingCategory\(e.target.value\)/);
 assert.match(page,/Reanalyze as \{pendingCategory\}\?/);
 assert.match(page,/onClick=\{\(\)=>setPendingCategory\(""\)\}>Cancel/);
 assert.match(page,/onClick=\{\(\)=>void reanalyzeCategory\(\)\}/);
});
test('category reanalysis validates original source and uses atomic replacement',()=>{
 const fn=page.slice(page.indexOf('const reanalyzeCategory ='),page.indexOf('const refreshPremiumEstimate ='));
 assert.match(fn,/await api.analyzeDrawing\(selected, true, target, drawing.quantity\)/);
 assert.match(fn,/response.file_hash !== previous.file_hash/);
 assert.match(fn,/response.ai_raw\?\.category_reanalysis !== target/);
 assert.match(fn,/await persistLocalWorkspace\(snapshot\)/);
 assert.match(fn,/Previous review retained/);
 assert.ok(!fn.includes('setAnalysis(null)'));
 assert.match(fn,/reviewedMaterialRows/);
 assert.match(fn,/replaceBatchItems/);
 assert.match(api,/force_ai=.*&category=\$\{encodeURIComponent\(category\)\}/);
});
import {refreshCategoryPredictions,stockValue,reviewFieldStatus} from '../lib/reviewCosting.ts';
test('changing thickness updates a calculated bore without replacing extracted or manual values',()=>{
 const data={category_reanalysis:'Piping',outside_diameter_mm:100,inside_diameter_mm:96,stock_role_measurements:{outside_diameter_mm:{value:100,status:'Extracted',basis:'drawing'},inside_diameter_mm:{value:96,status:'Predicted',basis:'OD − 2 × thickness',formula:'pipe_id'}},manual_review_fields:{thickness_mm:true}};
 const next=refreshCategoryPredictions(data,{thickness_mm:3});
 assert.equal(stockValue(next,'inside_diameter_mm'),'94');
 assert.equal(reviewFieldStatus(next,'inside_diameter_mm',94),'Predicted');
 assert.equal(stockValue(next,'outside_diameter_mm'),'100');
 assert.equal(stockValue(data,'inside_diameter_mm'),'96');
 assert.equal(stockValue(refreshCategoryPredictions(next,{thickness_mm:60}),'inside_diameter_mm'),'');
 const manual={...next,inside_diameter_mm:90,manual_review_fields:{inside_diameter_mm:true},manufacturing_review_fields:{inside_diameter_mm:'90'}};
 assert.equal(stockValue(refreshCategoryPredictions(manual,{thickness_mm:4}),'inside_diameter_mm'),'90');
});
