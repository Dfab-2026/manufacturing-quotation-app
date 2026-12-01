"""Explicit integration checks with synthetic (non-customer) drawing input."""
from io import BytesIO
from threading import Lock
from time import monotonic
from PIL import Image, ImageDraw
from . import cloud_providers as cloud

PROVIDERS = ('openai', 'gemini', 'groq', 'ocr_space', 'google_cloud_vision')
_lock = Lock()
_running = set()
_recent = {}


def sample_png():
    im = Image.new('RGB', (1000, 520), 'white')
    draw = ImageDraw.Draw(im)
    for i, text in enumerate(('DRAWING NO: TEST-114', 'DESCRIPTION: Test plate', 'MATERIAL: SS316', 'THICKNESS: 2 mm')):
        draw.text((30, 24 + i * 65), text, fill='black', font_size=32)
    draw.rectangle((620, 80, 920, 380), outline='black', width=3)
    out = BytesIO(); im.save(out, format='PNG'); return out.getvalue()


def probe(name):
    cfg = cloud.status()[name]
    if not cfg['configured']:
        return {'provider':name,'status':'not_configured','detail':'Add the provider credentials on the backend.'}
    if not cfg['enabled']:
        return {'provider':name,'status':'disabled','detail':'Provider disabled or external processing not authorized.'}
    with _lock:
        if name in _running:
            return {'provider':name,'status':'busy','detail':'A test is already running.'}
        if name in _recent and monotonic()-_recent[name][0]<30:
            return {**_recent[name][1], 'cached':True}
        _running.add(name)
    start = monotonic()
    result = {'provider':name,'status':'failed','detail':'No usable response.'}
    try:
        data = sample_png()
        if name in ('openai','gemini','groq'):
            candidate, warning = getattr(cloud,'google_vision' if name=='google_cloud_vision' else name)(data,'synthetic-test.png')
            if name=='gemini' and isinstance((candidate or {}).get('pilot_primary'),dict):
                from . import pilot_primary
                validated=pilot_primary.apply({},candidate['pilot_primary'])
            else:
                validated = cloud.sanitize(candidate, name) if candidate else {}
            # A successful transport is not sufficient: validate known printed fields.
            correct = str(validated.get('drawing_no','')).upper() == 'TEST-114' and validated.get('thickness_mm') == 2
            result.update(status='passed' if correct else 'partial' if candidate else 'failed', detail='Synthetic drawing number and thickness verified.' if correct else (warning or 'Response received; expected drawing fields were not both recovered.'), model=str(candidate.get('provider_model',''))[:100] if candidate else '')
        else:
            regions,warnings=getattr(cloud,'google_vision' if name=='google_cloud_vision' else name)(data,'synthetic-test.png')
            text=' '.join(str(r.get('text','')) for r in regions).upper()
            correct='TEST' in text and '114' in text
            result.update(status='passed' if correct else 'partial' if regions else 'failed', detail=f'{len(regions)} text regions returned.' + (' Synthetic identifier verified.' if correct else ' Identifier not verified.') if regions else '; '.join(warnings) or 'No text regions returned.')
    except Exception as exc:
        result['detail']=cloud.safe_error(name,exc)
    finally:
        result['elapsed_ms']=round((monotonic()-start)*1000)
        with _lock:
            _running.discard(name)
            _recent[name]=(monotonic(),dict(result))
    return result
