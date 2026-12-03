import { createHash, timingSafeEqual } from 'node:crypto';

type Env = Record<string, string | undefined>;
export function privateAccessRequired(env: Env): boolean {
  return Boolean(env.VERCEL || env.RENDER || env.REQUIRE_PRIVATE_GATEWAY === 'true');
}
function equal(a: string, b: string): boolean {
  return timingSafeEqual(createHash('sha256').update(a).digest(), createHash('sha256').update(b).digest());
}
export function accessDecision(headers: Headers, env: Env): 200 | 401 | 503 {
  if (!privateAccessRequired(env)) return 200;
  const secret = env.QUOTATION_GATEWAY_SECRET || '';
  if (secret.length < 32) return 503;
  // Explicit opt-in: the hosted frontend and its API are open to anyone who
  // can reach the site. Keep the Render credential server-side.
  if (env.QUOTATION_PUBLIC_ACCESS === 'true') return 200;
  return equal(headers.get('x-quotation-gateway') || '', secret) ? 200 : 401;
}
export function isBackendPath(path: string): boolean {
  return path === '/backend-api' || path.startsWith('/backend-api/');
}
export function backendDestination(path: string, search: string, env: Env): URL {
  if (!isBackendPath(path)) throw new Error('Invalid backend path');
  const base = new URL(env.FASTAPI_INTERNAL_URL || (env.VERCEL || env.RENDER ? 'https://ai-quotation-api.onrender.com' : 'http://127.0.0.1:8000'));
  if (base.username || base.password || base.search || base.hash || base.pathname !== '/' || !['http:', 'https:'].includes(base.protocol) || ((env.VERCEL || env.RENDER) && base.protocol !== 'https:')) throw new Error('Invalid backend origin');
  // Assign pathname, rather than resolving a user-controlled relative URL.
  base.pathname = path.slice('/backend-api'.length) || '/';
  base.search = search;
  return base;
}
export function upstreamHeaders(incoming: Headers, secret: string): Headers {
  const headers = new Headers(incoming);
  headers.delete('authorization');
  headers.delete('cookie');
  headers.delete('host');
  headers.delete('x-quotation-gateway');
  headers.set('x-quotation-gateway', secret);
  return headers;
}
export function mutationAllowed(method: string, headers: Headers, origin: string): boolean {
  if (['GET', 'HEAD', 'OPTIONS'].includes(method)) return true;
  const suppliedOrigin = headers.get('origin');
  return headers.get('sec-fetch-site') !== 'cross-site' && (!suppliedOrigin || suppliedOrigin === origin);
}
