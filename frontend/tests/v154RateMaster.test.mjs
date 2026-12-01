import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
const sheet=readFileSync(new URL('../components/SheetRateMaster.tsx',import.meta.url),'utf8');
test('Sheets has an independent tab and structured dimension editor',()=>{
 assert.match(page,/tab === "SHEETS" \? "Sheets"/);
 assert.match(page,/rateTab === "SHEETS" \? <SheetRateMaster/);
 assert.match(page,/rateTab === "SHEETS" \? rate.category === "MATERIAL" && rate.unit === "sheet"/);
 for(const label of ['Material Grade','Sheet Length (mm)','Sheet Width (mm)','Thickness (mm)']) assert.ok(sheet.includes(label));
 assert.match(sheet,/api.updateRate\(draft\):api.addRate\(draft\)/);
});
test('grade column is restricted to material and stock views or mixed views with materials',()=>{
 const declaration=page.match(/const showRateGrade = ([^;]+);/)[1];
 const show=(rateTab,filteredRates)=>Function('rateTab','filteredRates',`return ${declaration}`)(rateTab,filteredRates);
 for(const tab of ['PROCESS','LABOUR','COMMERCIAL','OTHER']) assert.equal(show(tab,[{category:tab}]),false);
 for(const tab of ['MATERIAL','STOCK']) assert.equal(show(tab,[]),true);
 assert.equal(show('ALL',[{category:'PROCESS'}]),false);
 assert.equal(show('ALL',[{category:'MATERIAL'}]),true);
 assert.match(page,/\{showRateGrade && <th>Grade<\/th>\}/);
 assert.match(page,/\{showRateGrade && <td>\s*\{rate.category === "MATERIAL"/);
 assert.match(page,/colSpan=\{showRateGrade \? 9 : 8\}/);
});
