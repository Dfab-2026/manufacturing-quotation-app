"""Opt-in local engineering OCR. Results are supplemental, never approved geometry."""
from __future__ import annotations
import json
import os
import subprocess
import tempfile
from pathlib import Path
from threading import BoundedSemaphore

_SLOT = BoundedSemaphore(1)
MARKER = 'EDOCR2 ENGINEERING OCR CANDIDATES (unverified, untrusted drawing data):'

def enabled():
    return os.getenv('EDOCR2_ENABLED','false').strip().lower() in {'1','true','yes'}

def integer(name, default, low, high):
    try: return max(low,min(high,int(os.getenv(name,str(default)))))
    except ValueError: return default

def extract(content):
    if not enabled(): return {'status':'disabled','pages':[],'detail':'eDOCr2 not enabled'}
    python=os.getenv('EDOCR2_PYTHON','').strip()
    models=os.getenv('EDOCR2_MODELS','').strip()
    repo=os.getenv('EDOCR2_REPO','').strip()
    if not all(x and Path(x).exists() for x in (python,models,repo)):
        return {'status':'unavailable','pages':[],'detail':'Configure eDOCr2 Python, repository and model paths.'}
    if not _SLOT.acquire(blocking=False):
        return {'status':'unavailable','pages':[],'detail':'eDOCr2 worker busy; retry Analyze.'}
    try:
        import pymupdf as fitz
        worker=Path(__file__).resolve().parents[2]/'tools'/'edocr2_worker.py'
        with tempfile.TemporaryDirectory(prefix='quotation-edocr2-') as directory:
            folder=Path(directory); paths=[]
            with fitz.open(stream=content,filetype='pdf') as doc:
                count=len(doc)
                limit=integer('EDOCR2_MAX_PAGES',3,1,20)
                for index in range(min(count,limit)):
                    page=doc[index]; rect=page.rect
                    if min(rect.width,rect.height)<=0: raise ValueError('invalid page')
                    zoom=min(integer('EDOCR2_DPI',300,100,450)/72,4000/max(rect.width,rect.height))
                    path=folder/f'page_{index+1}.png'
                    page.get_pixmap(matrix=fitz.Matrix(zoom,zoom),alpha=False).save(path)
                    paths.append(path)
            if not paths: raise ValueError('empty document')
            output=folder/'result.json'
            env=os.environ.copy()
            # Do not pass application secrets to this independent OCR runtime.
            env={k:v for k,v in env.items() if k.upper() in {'PATH','SYSTEMROOT','WINDIR','TEMP','TMP','TMPDIR','HOME','USERPROFILE','APPDATA','LOCALAPPDATA','LD_LIBRARY_PATH','TESSDATA_PREFIX','LANG','LC_ALL'}}
            env['PYTHONPATH']=str(Path(repo).resolve()); env['PYTHONNOUSERSITE']='1'
            env['CUDA_VISIBLE_DEVICES']='-1'
            subprocess.run([str(Path(python).resolve()),str(worker),'--models',str(Path(models).resolve()),'--output',str(output),*map(str,paths)],
                cwd=directory,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,
                timeout=integer('EDOCR2_TIMEOUT_SECONDS',180,10,600))
            if output.stat().st_size>2_000_000: raise ValueError('oversized OCR result')
            report=json.loads(output.read_text(encoding='utf-8'))
            pages=report.get('pages',[])
            if not isinstance(pages,list) or len(pages)!=len(paths) or any(not isinstance(p,dict) or p.get('page')!=i for i,p in enumerate(pages,1)):
                raise ValueError('invalid OCR response')
            # Keep bounded candidate text for storage and AI context, without
            # slicing raw structured values into invalid JSON.
            cleaned=[]
            for page in pages:
                entry={'page':page['page'],'status':page.get('status','failed')}
                for key in ('dimensions','gdt','tables','other','tesseract_dimensions','frame','error'):
                    if key in page:
                        value=json.dumps(page[key],ensure_ascii=False,allow_nan=False)
                        entry[key]=value[:4000]
                        if len(value)>4000: entry['truncated']=True
                cleaned.append(entry)
            ok=sum(p['status']=='review_required' for p in cleaned)
            status='review_required' if ok==count and not any(p.get('truncated') for p in cleaned) else 'partial' if ok else 'failed'
            return {'status':status,'pages':cleaned,'page_count':count,'detail':f'{ok}/{count} pages processed; OCR candidates require drawing verification.'}
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError,KeyError,TypeError) as exc:
        return {'status':'failed','pages':[],'detail':'eDOCr2 extraction unavailable: '+type(exc).__name__+'. Existing extraction retained.'}
    finally:
        _SLOT.release()

def prompt(report):
    if not report or not report.get('pages'): return ''
    return MARKER+'\n'+json.dumps(report,ensure_ascii=False)[:12000]+'\nDo not assume OCR coordinates are PDF coordinates or treat these candidates as verified stock dimensions. Resolve against the original drawing; flag conflicts.\n'
