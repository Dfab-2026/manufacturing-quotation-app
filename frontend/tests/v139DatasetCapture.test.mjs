import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
const read=p=>readFileSync(new URL(p,import.meta.url),'utf8');
test('automatic candidate capture uses existing source files and is independent of quotation download',()=>{
 const page=read('../app/page.tsx');
 assert.match(page,/const candidates = batchItems\.filter/);
 assert.match(page,/file && analysis && drawing/);
 assert.match(page,/candidateQueue\.current\?\.enqueue\(key/);
 assert.match(page,/settings\?\.auto_dataset_capture === false/);
 assert.match(page,/Export Automatic Candidates ZIP/);
 const api=read('../lib/api.ts');
 assert.match(api,/form\.append\("file_hash",analysis\.file_hash\)/);
 assert.match(api,/"\/api\/dataset\/candidates"/);
 assert.match(api,/"\/api\/dataset\/candidates\/export"/);
});
