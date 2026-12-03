import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const component=readFileSync(new URL('../components/SheetRateMaster.tsx',import.meta.url),'utf8');
const page=readFileSync(new URL('../app/page.tsx',import.meta.url),'utf8');
test('sheet table has inline inputs, row save and no required source',()=>{
 for(const label of ['Material Grade','Stock Format','Stock price (₹)','Rate per kg (₹)','Active','Critical score']) assert.ok(component.includes(`aria-label="${label}"`));
 assert.match(component,/fields\.slice\(0,4\)\.map/);
 assert.match(component,/api\.patchRate\(r\.id,edit\.patch\)/);
 assert.match(component,/onClick=\{\(\)=>void saveRow\(r\)\}/);
 assert.doesNotMatch(component,/Source \/ notes|Supplier \/ source \/ validity notes|draft\.notes\.trim/);
 assert.match(component,/await onSaved\(saved\)/);
 assert.match(page,/onSaved=\{async saved=>[^\n]*await reflectRateMasterInSheet\(undefined,saved\)/);
});
test('inline price conversion and validation use stock dimensions',()=>{
 const mass=Function('r',`return ${component.match(/const mass=\(r:RateItem\)=>([^;]+);/)[1]}`);
 const row={length_mm:2500,width_mm:1250,thickness_mm:2,density_kg_m3:8000,price:18000};
 assert.equal(mass(row),50);
 assert.equal(row.price/mass(row),360);
 assert.equal(mass({...row,thickness_mm:3})*400,30000);
 assert.match(component,/Number\(e\.target\.value\)\*mass\(r\)/);
});
