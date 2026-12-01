import { NextRequest, NextResponse } from 'next/server';
import { timingSafeEqual } from 'node:crypto';

// A private external gateway must authenticate users and overwrite this header.
// The origin must reject bypass requests; no secret is exposed to browser code.
export function proxy(request: NextRequest) {
  const required = Boolean(process.env.VERCEL || process.env.RENDER || process.env.REQUIRE_PRIVATE_GATEWAY === 'true');
  if (!required) return NextResponse.next();
  const secret = process.env.QUOTATION_GATEWAY_SECRET || '';
  const supplied = Buffer.from(request.headers.get('x-quotation-gateway') || '');
  const expected = Buffer.from(secret);
  const headers = { 'Cache-Control': 'private, no-store' };
  if (secret.length < 32) return new NextResponse('Private gateway is not configured.', { status: 503, headers });
  if (supplied.length !== expected.length || !timingSafeEqual(supplied, expected)) {
    return new NextResponse('Private gateway authentication required.', { status: 401, headers });
  }
  const response = NextResponse.next();
  response.headers.set('Cache-Control', 'private, no-store');
  return response;
}
