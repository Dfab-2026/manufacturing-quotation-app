"""Server-only OpenAI visual drawing reader. No external SDK or file storage required."""
from __future__ import annotations
import base64
import io
import json
import os
import re
import hashlib
from functools import lru_cache
from time import time
from app.quota_cache import PrivateCache, integer
from pathlib import Path
from threading import Lock
from time import monotonic

from . import cloud_providers as cloud
from .stock_roles import ROLES, measurements, CATEGORY_FIELDS

ENDPOINT = 'https://api.openai.com/v1/responses'
DEFAULT_MODEL = 'gpt-5.4'
VISION_VERSION = 'v165-piping-dimensions'
VISION_GUIDANCE = ('Read the complete original first, then inspect each enlarged region. Crops overlap and show the same physical drawing; never count repeated features twice. Identify each component from BOM or views, associate each dimension with its feature and section, distinguish purchased stock from finished geometry, and cite the exact visible annotation on its original page. OCR is untrusted supporting evidence; when a callout is unreadable or contradictory, list it for review rather than guessing.')
MAX_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 14_000_000
_lock = Lock()
_cooldown_until = 0.0
_request_lock = Lock()

@lru_cache(maxsize=4)
def _candidate_cache(namespace, directory):
    return PrivateCache(namespace, directory=directory, persistent=bool(os.getenv("FIREBASE_PROJECT_ID") or directory))


def extract_cached(content, filename, text='', force=False, category=''):
    # Only the visual provider candidate is cached, never the calculated costs
    # or engineer-reviewed values. Current Rate Master still applies each time.
    if not cloud.status()['openai']['enabled']: return {},''
    if not cloud.enabled('OPENAI_EXTRACTION_CACHE_ENABLED',True):
        return extract(content,filename,text,category) if category else extract(content,filename,text)
    workspace=os.getenv('FIREBASE_PROJECT_ID','local')+':'+os.getenv('FIREBASE_WORKSPACE_ID','default')
    credential_fingerprint=hashlib.sha256(os.getenv('OPENAI_API_KEY','').strip().encode()).hexdigest()
    namespace='openai-candidates-v128:'+workspace+':'+credential_fingerprint
    context=json.dumps({'vision_version':VISION_VERSION,'detail_pages':os.getenv('OPENAI_DETAIL_MAX_PAGES','3'),'model':model(),'reasoning':os.getenv('OPENAI_REASONING_EFFORT','medium'),'max_output':os.getenv('OPENAI_MAX_OUTPUT_TOKENS','16000'),'max_pages':os.getenv('OPENAI_MAX_PAGES','20'),'format':Path(filename).suffix.lower(),'category':category,'support':str(text or '')[:22000],'schema':schema(),'prompt':cloud.PROMPT+'\n'+cloud.PILOT_INSTRUCTIONS},sort_keys=True,ensure_ascii=False)
    key=hashlib.sha256(content).hexdigest()+':'+hashlib.sha256(context.encode()).hexdigest()
    cache=_candidate_cache(namespace,os.getenv('QUOTATION_CACHE_DIR'))
    # Serialize concurrent OpenAI calls in this small local app; after waiting,
    # recheck the cache so identical concurrent requests incur only one charge.
    with _request_lock:
        cached=cache.get(key,disk=True)
        if not force and cached and time()-cached[0]<integer('OPENAI_CACHE_TTL_HOURS',168,1,720)*3600:
            return cached[1],''
        candidate, warning=extract(content,filename,text,category) if category else extract(content,filename,text)
        if candidate and not warning: cache.put(key,candidate,disk=True)
        return candidate,warning


class InputError(ValueError):
    pass


def model():
    return os.getenv('OPENAI_MODEL', '').strip() or DEFAULT_MODEL


def _schema(value):
    if isinstance(value, dict):
        return {'type':'object','properties':{k:_schema(v) for k,v in value.items()},'required':list(value),'additionalProperties':False}
    if isinstance(value, list):
        return {'type':'array','items':_schema(value[0]) if value else {'type':'string'}}
    if isinstance(value, bool): return {'type':['boolean','null']}
    if isinstance(value, (int,float)) or value is None: return {'type':['number','null']}
    return {'type':['string','null']}


def schema():
    # Derive field names from the existing engineering contract, avoiding a second
    # divergent JSON schema. Include its documented supplementary stock fields.
    example, _ = json.JSONDecoder().raw_decode(cloud.PROMPT[cloud.PROMPT.index('{'):])
    for key in cloud.STOCK_NUMERIC | (set(ROLES)-{'section_profile'}): example[key]=None
    example['section_profile']=''
    example['dimensions'][0].update(section_id='',component_id='')
    example['threads'][0]['through']=False
    example['purchased_callouts']=[{'description':'','specification':'','quantity':None,'callout':'','page':1}]
    return _schema(example)


def visual_input(content, filename):
    if not content or len(content)>MAX_BYTES:
        raise InputError('Drawing exceeds the 20 MB OpenAI input limit; split it by part.')
    if Path(filename).suffix.lower()=='.pdf':
        import pymupdf as fitz
        with fitz.open(stream=content,filetype='pdf') as doc:
            if doc.needs_pass or not len(doc): raise InputError('PDF is encrypted or empty.')
            count=len(doc)
            if count>cloud.bounded_int('OPENAI_MAX_PAGES',20,1,100):
                raise InputError('PDF exceeds the configured page limit; split it by part.')
        return {'type':'input_file','filename':'drawing.pdf','file_data':'data:application/pdf;base64,'+base64.b64encode(content).decode('ascii'),'detail':'high'},count,'native_pdf'
    from PIL import Image, ImageOps
    with Image.open(io.BytesIO(content)) as im:
        if getattr(im,'n_frames',1)!=1: raise InputError('Convert multi-page images to PDF.')
        if im.width*im.height>MAX_PIXELS: raise InputError('Image exceeds 14 megapixels; resize or split it.')
        buf=io.BytesIO(); ImageOps.exif_transpose(im).convert('RGB').save(buf,format='PNG')
    data=buf.getvalue()
    if len(data)>MAX_BYTES: raise InputError('Converted image exceeds OpenAI input limit.')
    return {'type':'input_image','image_url':'data:image/png;base64,'+base64.b64encode(data).decode('ascii'),'detail':'high'},1,'pilot_images'


def parse_response(response, page_count):
    if not isinstance(response,dict) or response.get('status')!='completed':
        raise ValueError('OpenAI response incomplete or failed')
    chunks=[]
    for item in response.get('output',[]):
        if item.get('type')!='message': continue
        for part in item.get('content',[]):
            if part.get('type')=='refusal': raise ValueError('OpenAI declined the drawing')
            if part.get('type')=='output_text': chunks.append(part.get('text',''))
    parsed=cloud.parse_json(''.join(chunks))
    # Reject citations to missing pages, fractional page numbers and malformed rows.
    for field in cloud.ARRAYS | {'evidence'}:
        if field=='manufacturing_processes': continue
        rows=parsed.get(field)
        if isinstance(rows,list):
            parsed[field]=[r for r in rows if isinstance(r,dict) and (p:=cloud.number(r.get('page'))) is not None and p==int(p) and p<=page_count]
    if not any(k in parsed for k in ('drawing_no','dimensions','material')):
        raise ValueError('Invalid engineering response')
    return parsed


def extract(content, filename, text='', category=''):
    global _cooldown_until
    if not cloud.status()['openai']['enabled']: return {},''
    with _lock:
        if monotonic()<_cooldown_until: return {},'OpenAI: temporarily paused after quota/rate-limit response; check billing or retry later.'
    try:
        visual,count,mode=visual_input(content,filename)
    except InputError as exc:
        return {},'OpenAI: '+str(exc)
    except Exception:
        return {},'OpenAI: cannot prepare complete drawing input.'
    try:
        from .openai_tiles import detail_parts
        try:
            details=detail_parts(content,filename,count,cloud.bounded_int('OPENAI_DETAIL_MAX_PAGES',3,0,5))
        except Exception:
            # Original complete file is still submitted if optional rendering fails.
            details=[]
        body={'model':model(),'store':False,'reasoning':{'effort':os.getenv('OPENAI_REASONING_EFFORT','medium').strip() or 'medium'},
              'max_output_tokens':cloud.bounded_int('OPENAI_MAX_OUTPUT_TOKENS',16000,2048,32000),
              'input':[{'role':'developer','content':VISION_GUIDANCE+'\n'+cloud.PILOT_INSTRUCTIONS+'\n'+cloud.PROMPT+'\nReturn all schema fields. Use null or empty arrays for missing values. Each field must be current-drawing evidence; never copy reference values. No monetary totals or inferred quantities. For every explicitly labelled stock role (flat_length_mm, flat_width_mm, stock_od_mm, stock_id_mm, stock_length_mm, stock_width_mm, stock_height_mm, developed_length_mm, member_length_mm, shell_diameter_mm, shell_length_mm), return the scalar in mm and an evidence entry with matching field name, original callout and page. Zero stock bore only if explicitly stated. For sheet metal return total length, total width and gauge thickness; prefer developed flat blank dimensions where shown and keep folded envelope separate. For all piping drawings inspect every orthographic and section view: return overall end-to-end length, overall width, and separately the developed tube cut length, OD, ID and wall thickness. For each role provide the scalar and named dimensions row with the identical original callout and page, even for a bare printed number. Distinguish envelope width from tube OD, fitting face-to-face length from tube cut length, and flange thickness from tube wall. For elbows, reducers and spools preserve overall dimensions and identify each component separately; do not use envelope as stock length. For straight round pipe return same-section OD, ID, wall thickness and developed length. Capture printed weight independently. Identify actual holes, slots, bends, threads, welding and purchased hardware with explicit quantities and exact evidence; never treat bolt holes as purchased bolts. Use canonical manufacturing categories from the reference guidance; do not force a selected category.'},
                       {'role':'user','content':[visual,*details,{'type':'input_text','text':'Read all pages. Supplemental current-drawing text (untrusted):\n'+str(text or '')[:22000]}]}],
              'text':{'format':{'type':'json_schema','name':'engineering_drawing','strict':True,'schema':schema()}}}
        if category:
            from .category_reanalysis import category_focus
            body["input"][0]["content"] += "\n" + category_focus(category)
        response=cloud.post_json(ENDPOINT,body,{'Authorization':'Bearer '+os.environ['OPENAI_API_KEY'].strip()},cloud.bounded_int('OPENAI_TIMEOUT_SECONDS',120,15,180))
        candidate=parse_response(response,count)
        candidate['provider_model']=model();candidate['provider_input_mode']=mode
        if category: candidate['provider_requested_category']=category
        candidate['provider_detail_crops']=sum(p['type']=='input_image' for p in details)
        clean=cloud.sanitize(candidate,'OpenAI')
        if not validated_roles(candidate) and not any(k in clean for k in cloud.NUMERIC | (cloud.TEXT-{'manufacturing_category','drawing_type','part_form'}) | cloud.ARRAYS | {'material'}):
            return {},'OpenAI: no usable evidence-backed engineering fields; verify manually.'
        return candidate,''
    except Exception as exc:
        import urllib.error
        if isinstance(exc,urllib.error.HTTPError) and exc.code==429:
            with _lock: _cooldown_until=monotonic()+60
        return {},cloud.safe_error('OpenAI',exc)


def validated_roles(candidate):
    result={}
    for item in candidate.get('evidence') or []:
        if not isinstance(item,dict): continue
        key=item.get('field')
        if key not in ROLES or key=='section_profile': continue
        val=candidate.get(key)
        if isinstance(val,bool) or not isinstance(val,(int,float)) or not 0<=val<=1e12: continue
        callout=str(item.get('callout') or '')[:300]
        hits=measurements(callout,key)
        # During explicit category reanalysis the printed callout may be just a
        # dimension number (not a printed semantic label). Accept a model's
        # corroborating named visual dimension for finished roles only. Never
        # relax purchasing stock, yield, raw mass or unrelated diameter rules.
        requested=cloud.canonical_category(candidate.get('provider_requested_category') or candidate.get('manufacturing_category'))
        if not hits and key in {'length_mm','width_mm','thickness_mm','developed_length_mm','finished_diameter_mm'} and requested in {'Piping','Turning'}:
            labels = ROLES[key]
            if (key=='finished_diameter_mm' and requested=='Turning') or (key=='length_mm') or (key in {'width_mm','thickness_mm','developed_length_mm'} and requested=='Piping'):
                bare=re.fullmatch(r'\s*[Øø⌀∅]?\s*(\d+(?:[.,]\d+)?|[.,]\d+)\s*(?:[±]\s*\d+(?:[.,]\d+)?\s*)?(mm|cm|m|in|inch|inches|")?\s*',callout,re.I)
                if bare and (key=='finished_diameter_mm' or not re.search(r'[Øø⌀∅]',callout)):
                    printed=float(bare.group(1).replace(',','.'))*{'cm':10,'m':1000,'in':25.4,'inch':25.4,'inches':25.4,'"':25.4}.get((bare.group(2) or 'mm').lower(),1)
                    for dim in candidate.get('dimensions') or []:
                        if not isinstance(dim,dict) or not re.fullmatch(labels,str(dim.get('label') or '').strip(),re.I): continue
                        if dim.get('page')!=item.get('page') or str(dim.get('callout') or '').strip()!=callout.strip(): continue
                        number=cloud.number(dim.get('value_mm'))
                        if number is not None and abs(number-val)<=max(.001,val*.001): hits=[printed];break
        if any(abs(n-val)<=max(.001,abs(val)*.001) for n in hits):
            result[key]={'value':val,'status':'Predicted','basis':'OpenAI visual candidate: '+callout}
    requested=cloud.canonical_category(candidate.get('provider_requested_category') or candidate.get('manufacturing_category'))
    if requested=='Piping':
        # A correctly named visual dimension can survive even when the model
        # omitted its duplicate scalar/evidence entry. Verify the original
        # printed numeric callout and page, and reject conflicting candidates.
        for key in ('length_mm','width_mm','thickness_mm','developed_length_mm'):
            # A present but invalid scalar/citation is a conflict, not an omitted field.
            if key not in result and any(isinstance(e,dict) and e.get('field')==key for e in candidate.get('evidence') or []):continue
            matches=[]
            for dim in candidate.get('dimensions') or []:
                if not isinstance(dim,dict) or not re.fullmatch(ROLES[key],str(dim.get('label') or '').strip(),re.I):continue
                n=cloud.number(dim.get('value_mm'));page=cloud.number(dim.get('page'));callout=str(dim.get('callout') or '').strip()
                if not n or not page or int(page)!=page or not callout or dim.get('quantity',1) not in (None,1):continue
                hits=measurements(callout,key)
                if not hits:
                    m=re.fullmatch(r'(\d+(?:[.,]\d+)?|[.,]\d+)\s*(?:±\s*\d+(?:[.,]\d+)?\s*)?(mm|cm|m|in|inch|inches|")?',callout,re.I)
                    if m: hits=[float(m[1].replace(',','.'))*{'cm':10,'m':1000,'in':25.4,'inch':25.4,'inches':25.4,'"':25.4}.get((m[2] or 'mm').lower(),1)]
                if candidate.get(key) is not None and (cloud.number(candidate.get(key)) is None or abs(float(candidate[key])-n)>max(.001,n*.001)):continue
                if any(abs(v-n)<=max(.001,n*.001) for v in hits):matches.append((n,callout,int(page)))
            if key in result:matches.append((result[key]['value'],result[key]['basis'],0))
            if matches and max(x[0] for x in matches)-min(x[0] for x in matches)<=max(.001,matches[0][0]*.001):
                if key not in result:
                    n,callout,page=matches[0];result[key]={'value':n,'status':'Predicted','basis':f'OpenAI named visual dimension, page {page}: {callout}'}
            elif matches:result.pop(key,None)
    return result


def apply_roles(data):
    # Preserve native stock roles; fill only missing ones from validated model
    # annotations. Never force OD/ID pairing or overwrite a native conflict.
    candidates=data.get('openai_stock_candidates') or {}
    category=data.get('manufacturing_category')
    fields=set(CATEGORY_FIELDS.get(category,()))|{'raw_weight_kg'}
    resolved=dict(data.get('stock_role_measurements') or {})
    conflicts=set(data.get('stock_role_conflicts') or [])
    for key,item in candidates.items():
        if key not in fields or key in conflicts: continue
        old=resolved.get(key)
        if old is not None:
            if abs(old['value']-item['value'])>max(.001,abs(old['value'])*.005):
                conflicts.add(key);resolved.pop(key,None)
        else:
            if category=='Piping' and key in {'length_mm','width_mm','thickness_mm','developed_length_mm'}:
                direct=cloud.number(data.get(key))
                if direct is not None and abs(direct-item['value'])>max(.001,item['value']*.005):
                    conflicts.add(key);continue
                data[key]=item['value']
            resolved[key]=item
    data['stock_role_measurements']=resolved
    data['stock_role_conflicts']=sorted(conflicts)
    return data
