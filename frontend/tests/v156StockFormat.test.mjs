import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
const component=readFileSync(new URL('../components/SheetRateMaster.tsx',import.meta.url),'utf8');
const css=readFileSync(new URL('../app/globals.css',import.meta.url),'utf8');
test('all three sheet format selectors render explicit option values and readable width',()=>{
 assert.equal((component.match(/className="(?:rate-select )?sheet-stock-format"/g)||[]).length,3);
 assert.equal((component.match(/<option key=\{s\} value=\{s\}>\{s\}<\/option>/g)||[]).length,3);
 assert.match(css,/\.sheet-rate-master select\.sheet-stock-format\s*\{\s*min-width: 116px/);
 assert.match(css,/\.sheet-rate-master \.rate-table td:nth-child\(2\) \{ min-width: 132px; \}/);
 assert.match(component,/value=\{r\.sheet_size\|\|'Custom'\}/);
 assert.match(component,/patchRow\(original,\{sheet_size:e\.target\.value/);
});
