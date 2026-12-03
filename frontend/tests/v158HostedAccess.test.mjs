import {test} from 'node:test';
import assert from 'node:assert/strict';
import {accessDecision, backendDestination, isBackendPath, mutationAllowed, upstreamHeaders} from '../lib/hostedAccess.ts';
const env={VERCEL:'1',QUOTATION_GATEWAY_SECRET:'g'.repeat(64)};
test('hosted access is closed by default and requires a valid gateway secret',()=>{
 assert.equal(accessDecision(new Headers(),env),401);
 assert.equal(accessDecision(new Headers(),{...env,REQUIRE_PRIVATE_GATEWAY:'false'}),401);
 assert.equal(accessDecision(new Headers(),{...env,QUOTATION_PUBLIC_ACCESS:'true',QUOTATION_GATEWAY_SECRET:''}),503);
 assert.equal(accessDecision(new Headers(),{...env,QUOTATION_PUBLIC_ACCESS:'true',QUOTATION_GATEWAY_SECRET:'short'}),503);
});
test('explicit public access opens browser and API without login credentials',()=>{
 const publicEnv={...env,QUOTATION_PUBLIC_ACCESS:'true'};
 assert.equal(accessDecision(new Headers(),publicEnv),200);
 assert.equal(accessDecision(new Headers({authorization:'Basic invalid'}),publicEnv),200);
 assert.equal(accessDecision(new Headers(),{...env,QUOTATION_PUBLIC_ACCESS:'false'}),401);
 assert.equal(accessDecision(new Headers(),{...env,QUOTATION_PUBLIC_ACCESS:'TRUE'}),401);
});
test('localhost is unchanged and trusted external gateway remains compatible',()=>{
 assert.equal(accessDecision(new Headers(),{}),200);
 assert.equal(accessDecision(new Headers({'x-quotation-gateway':env.QUOTATION_GATEWAY_SECRET}),env),200);
 assert.equal(accessDecision(new Headers({'x-quotation-gateway':'fake'}),env),401);
});
test('backend forwarding strips browser credentials and replaces spoofed secret',()=>{
 const input=new Headers({authorization:'Basic abc',cookie:'session=abc',host:'example.com','x-quotation-gateway':'fake','content-type':'multipart/form-data; boundary=abc'});
 const output=upstreamHeaders(input,env.QUOTATION_GATEWAY_SECRET);
 assert.equal(output.get('authorization'),null);assert.equal(output.get('cookie'),null);assert.equal(output.get('host'),null);
 assert.equal(output.get('x-quotation-gateway'),env.QUOTATION_GATEWAY_SECRET);
 assert.equal(output.get('content-type'),input.get('content-type'));
 assert.equal(input.get('x-quotation-gateway'),'fake');
});
test('rewrite destination retains query and cannot escape configured backend',()=>{
 assert.equal(backendDestination('/backend-api/api/analyze','?force_ai=true',env).href,'https://ai-quotation-api.onrender.com/api/analyze?force_ai=true');
 assert.equal(backendDestination('/backend-api//evil.example/path','',env).origin,'https://ai-quotation-api.onrender.com');
 assert.equal(isBackendPath('/backend-api-evil'),false);
 assert.throws(()=>backendDestination('/elsewhere','',env));
 assert.throws(()=>backendDestination('/backend-api/api/health','',{...env,FASTAPI_INTERNAL_URL:'http://example.com'}));
});
test('cross-origin mutations rejected while legitimate browser requests work',()=>{
 const origin='https://dfab-quotation.vercel.app';
 assert.equal(mutationAllowed('POST',new Headers({origin,'sec-fetch-site':'same-origin'}),origin),true);
 assert.equal(mutationAllowed('POST',new Headers({origin:'https://evil.example'}),origin),false);
 assert.equal(mutationAllowed('DELETE',new Headers({'sec-fetch-site':'cross-site'}),origin),false);
 assert.equal(mutationAllowed('GET',new Headers(),origin),true);
});

import {resolveApplicationApiRouting, DEFAULT_LOCAL_API, DEFAULT_RENDER_API} from '../lib/apiRouting.ts';
test('hosted quotation requests use same-origin gateway even with stale direct URLs',()=>{
 assert.deepEqual(resolveApplicationApiRouting('dfab-quotation.vercel.app',DEFAULT_RENDER_API,DEFAULT_RENDER_API,false,true),{primary:'/backend-api',targets:['/backend-api']});
 assert.deepEqual(resolveApplicationApiRouting('localhost',DEFAULT_RENDER_API,DEFAULT_RENDER_API,false,true),{primary:DEFAULT_LOCAL_API,targets:[DEFAULT_LOCAL_API]});
 assert.deepEqual(resolveApplicationApiRouting('localhost',DEFAULT_LOCAL_API,'',false,false),{primary:DEFAULT_LOCAL_API,targets:[DEFAULT_LOCAL_API]});
 assert.deepEqual(resolveApplicationApiRouting('localhost',DEFAULT_LOCAL_API,'',true,false),{primary:'/backend-api',targets:['/backend-api']});
});
