"""Private gateway trust boundary. The gateway authenticates human users.
Never accept a browser-supplied identity header as proof of authentication.
"""
import hmac
import os


def gateway_required():
    return bool(os.getenv('RENDER') or os.getenv('VERCEL') or os.getenv('SERVERLESS') == '1' or os.getenv('REQUIRE_PRIVATE_GATEWAY','').lower() == 'true')


def gateway_decision(provided):
    if not gateway_required():
        return 200
    secret = os.getenv('QUOTATION_GATEWAY_SECRET','')
    if len(secret) < 32:
        return 503
    if not hmac.compare_digest((provided or '').encode(), secret.encode()):
        return 401
    return 200
