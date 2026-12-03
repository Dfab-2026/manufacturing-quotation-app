import { NextRequest, NextResponse } from 'next/server';
import { accessDecision, backendDestination, isBackendPath, mutationAllowed, privateAccessRequired, upstreamHeaders } from './lib/hostedAccess';

const privateHeaders = { 'Cache-Control': 'private, no-store' };
export function proxy(request: NextRequest) {
  const env = process.env;
  if (!privateAccessRequired(env)) return NextResponse.next();
  const status = accessDecision(request.headers, env);
  if (status === 503) return new NextResponse('Private access is not configured. Contact your administrator.', { status, headers: privateHeaders });
  if (status === 401) return new NextResponse('Private gateway authentication required.', { status, headers: privateHeaders });
  if (!mutationAllowed(request.method, request.headers, request.nextUrl.origin)) {
    return new NextResponse('Cross-origin mutation rejected.', { status: 403, headers: privateHeaders });
  }
  if (isBackendPath(request.nextUrl.pathname)) {
    let destination: URL;
    try { destination = backendDestination(request.nextUrl.pathname, request.nextUrl.search, env); }
    catch { return new NextResponse('Backend origin is not configured correctly.', { status: 503, headers: privateHeaders }); }
    // Forward only after the configured access policy permits the request. The gateway credential is an upstream
    // request header, never a response header or a NEXT_PUBLIC variable.
    const response = NextResponse.rewrite(destination, { request: { headers: upstreamHeaders(request.headers, env.QUOTATION_GATEWAY_SECRET!) } });
    response.headers.set('Cache-Control', privateHeaders['Cache-Control']);
    return response;
  }
  const response = NextResponse.next();
  response.headers.set('Cache-Control', privateHeaders['Cache-Control']);
  return response;
}
