"""V110 regression tests for provider discovery, review status and blob persistence."""
import json
import pymupdf as fitz
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
import pytest
from app.extraction import cloud_providers as cloud
from app.engineering_intelligence import enrich_engineering_intelligence
from app.firebase_store import Repository, PersistenceError


def valid_pdf():
    with fitz.open() as doc:
        doc.new_page(width=200,height=100)
        return doc.tobytes()


def test_blank_gemini_model_uses_account_models_and_returns_candidate(monkeypatch):
    monkeypatch.setenv('GEMINI_API_KEY','test-key-not-real')
    monkeypatch.setenv('GEMINI_DRAWING_MODE','native')
    monkeypatch.setenv('GEMINI_MODEL','')
    monkeypatch.setenv('GEMINI_ADVANCED_MODEL','')
    monkeypatch.setenv('ALLOW_EXTERNAL_AI_FOR_DRAWINGS','true')
    monkeypatch.setenv('ENABLE_GEMINI','true')
    monkeypatch.setattr(cloud,'_MODEL_CACHE',{})
    monkeypatch.setattr(cloud,'_get_json',lambda url,headers:{'models':[
        {'name':'models/gemini-test-flash','supportedGenerationMethods':['generateContent']},
        {'name':'models/gemini-test-image','supportedGenerationMethods':['generateContent']},
        {'name':'models/text-embedding','supportedGenerationMethods':['embedContent']}]})
    def post(url,body,headers,timeout):
        assert url.endswith('/gemini-test-flash:generateContent')
        assert body['contents'][0]['parts'][1]['inlineData']['mimeType']=='application/pdf'
        return {'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps({'description':'Outlet tube','dimensions':[]})}]}}]}
    monkeypatch.setattr(cloud,'post_json',post)
    result,warning=cloud.gemini(valid_pdf(),'test.pdf')
    assert not warning and result['description']=='Outlet tube'
    assert result['provider_model']=='gemini-test-flash'


def test_provider_quota_is_reported_without_secret(monkeypatch):
    monkeypatch.setenv('GEMINI_API_KEY','test-secret')
    monkeypatch.setenv('GEMINI_MODEL','gemini-test-flash')
    monkeypatch.setenv('ALLOW_EXTERNAL_AI_FOR_DRAWINGS','true')
    monkeypatch.setenv('ENABLE_GEMINI','true')
    def post(*args,**kwargs):raise HTTPError('https://example.com/?key=test-secret',429,'quota',None,None)
    monkeypatch.setattr(cloud,'post_json',post)
    result,warning=cloud.gemini(valid_pdf(),'test.pdf')
    assert result=={} and '429' in warning and 'quota' in warning and 'test-secret' not in warning


def test_review_never_treats_missing_geometry_as_ready():
    result=enrich_engineering_intelligence({'description':'SECTION A-A','material':{'family':'Predicted / Review Required'},'manufacturing_category':'Piping','dimensions':[{'label':'Length','value_mm':0}], 'confidence':{'material':99},'product_quantity':1})
    c=result['engineering_intelligence']['completeness']
    assert c['release_state']!='READY'
    fields={f['key']:f for f in c['field_review']}
    assert fields['description']['status']=='Missing'
    assert fields['thickness_mm']['status']=='Missing'
    assert fields['developed_length']['status']=='Missing'


def test_view_labels_are_rejected_as_product_descriptions():
    assert cloud.is_view_label('SECTION A-A')
    assert cloud.is_view_label('FRONT VIEW')
    assert not cloud.is_view_label('Tube assembly, top outlet')
    result=cloud.sanitize({'description':'SECTION A-A','evidence':[{'field':'description','value':'SECTION A-A','callout':'SECTION A-A','page':1}]},'Gemini')
    assert 'description' not in result


class FakeDB:
    def collection(self,name):return self
    def document(self,name):return self


def test_local_blob_round_trip_and_large_json(tmp_path,monkeypatch):
    monkeypatch.setenv('LOCAL_STORAGE_DIR',str(tmp_path))
    r=Repository(FakeDB(),None)
    a=r.put_blob('drawings',b'pdf data','application/pdf')
    assert a.startswith('local:') and r.get_blob(a)==b'pdf data'
    assert r.put_blob('drawings',b'pdf data','application/pdf')==a
    big={'value':'x'*650000}
    assert r.unpack(r.pack(big))==big
    with pytest.raises(PersistenceError):r.get_blob('local:../../invalid')


def test_upload_creates_missing_workspace_without_overwriting_existing(tmp_path,monkeypatch):
    monkeypatch.setenv('LOCAL_STORAGE_DIR',str(tmp_path))
    r=Repository(FakeDB(),None)
    documents={}
    created=[]
    def get(name,ident):return documents.get((name,ident))
    def ensure(ident,stamp):
        created.append(ident);documents.setdefault(('workspace_sessions',ident),{'payload':{'keep':'original'}})
    def write(name,ident,payload,**meta):documents[(name,ident)]=payload
    monkeypatch.setattr(r,'get',get);monkeypatch.setattr(r,'ensure_session',ensure);monkeypatch.setattr(r,'write',write)
    args=('session','file','drawing.pdf','application/pdf','drawing',3,'hash',b'pdf','stamp')
    assert r.file(*args)['status']=='uploaded'
    assert r.file(*args)['status']=='uploaded'
    assert created==['session']
    assert documents[('workspace_sessions','session')]['payload']=={'keep':'original'}
    assert len([k for k in documents if k[0]=='workspace_files'])==1
