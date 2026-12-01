import json
import subprocess
import sys
from pathlib import Path
import pymupdf
from app.extraction import edocr2_adapter as adapter


def pdf(pages=1):
    with pymupdf.open() as doc:
        for _ in range(pages):
            doc.new_page().insert_text((30,40),'OD 101.6')
        return doc.tobytes()


def configure(monkeypatch,tmp_path):
    for name,value in {'EDOCR2_ENABLED':'true','EDOCR2_PYTHON':sys.executable,'EDOCR2_REPO':str(tmp_path),'EDOCR2_MODELS':str(tmp_path)}.items():
        monkeypatch.setenv(name,value)


def test_disabled(monkeypatch):
    monkeypatch.setenv('EDOCR2_ENABLED','false')
    assert adapter.extract(b'')['status']=='disabled'


def test_missing_configuration(monkeypatch):
    monkeypatch.setenv('EDOCR2_ENABLED','true')
    monkeypatch.setenv('EDOCR2_PYTHON','')
    assert adapter.extract(b'')['status']=='unavailable'


def test_render_and_response(monkeypatch,tmp_path):
    configure(monkeypatch,tmp_path)
    monkeypatch.setenv('OPENAI_API_KEY','test-secret')
    def fake(args,**kwargs):
        assert 'OPENAI_API_KEY' not in kwargs['env']
        images=[Path(a) for a in args if a.endswith('.png')]
        assert len(images)==2 and all(p.read_bytes().startswith(b'\x89PNG') for p in images)
        Path(args[args.index('--output')+1]).write_text(json.dumps({'pages':[{'page':i,'status':'review_required','dimensions':['Ø101.6']} for i in (1,2)]}))
    monkeypatch.setattr(subprocess,'run',fake)
    result=adapter.extract(pdf(2))
    assert result['status']=='review_required'
    assert '101.6' in adapter.prompt(result)
    assert 'unverified' in adapter.prompt(result)
    assert 'weight_kg' not in result


def test_page_limit(monkeypatch,tmp_path):
    configure(monkeypatch,tmp_path)
    monkeypatch.setenv('EDOCR2_MAX_PAGES','1')
    def fake(args,**kwargs):
        Path(args[args.index('--output')+1]).write_text(json.dumps({'pages':[{'page':1,'status':'review_required','dimensions':[]}]}))
    monkeypatch.setattr(subprocess,'run',fake)
    assert adapter.extract(pdf(2))['status']=='partial'


def test_timeout(monkeypatch,tmp_path):
    configure(monkeypatch,tmp_path)
    def fake(*args,**kwargs): raise subprocess.TimeoutExpired('worker',10)
    monkeypatch.setattr(subprocess,'run',fake)
    assert adapter.extract(pdf())['status']=='failed'
    assert adapter.extract(pdf())['status']=='failed'


def test_bad_response(monkeypatch,tmp_path):
    configure(monkeypatch,tmp_path)
    def fake(args,**kwargs): Path(args[args.index('--output')+1]).write_text('{}')
    monkeypatch.setattr(subprocess,'run',fake)
    assert adapter.extract(pdf())['status']=='failed'
