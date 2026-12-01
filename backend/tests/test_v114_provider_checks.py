import pytest
from fastapi.testclient import TestClient
from app import main
from app.extraction import provider_probe as probe
from app.extraction import cloud_providers as cloud

@pytest.fixture(autouse=True)
def clear(monkeypatch):
    monkeypatch.setattr(probe,'_recent',{})
    monkeypatch.setattr(probe,'_running',set())

@pytest.mark.parametrize('provider',['gemini','groq','ocr_space','google_cloud_vision'])
def test_disabled_provider_does_not_call_network(monkeypatch,provider):
    monkeypatch.setattr(cloud,'status',lambda:{provider:{'configured':True,'enabled':False}})
    monkeypatch.setattr(cloud,'google_vision' if provider=='google_cloud_vision' else provider,lambda *args:pytest.fail('disabled provider called'))
    assert TestClient(main.app).post(f'/api/integrations/{provider}/test').json()['status']=='disabled'

def test_probe_verifies_evidence_and_sends_synthetic_image(monkeypatch):
    monkeypatch.setattr(cloud,'status',lambda:{'gemini':{'configured':True,'enabled':True}})
    calls=[]
    def model(data,name):
        assert data.startswith(b'\x89PNG') and name=='synthetic-test.png'
        calls.append(name)
        return {'drawing_no':'TEST-114','thickness_mm':2,'provider_model':'test-model','evidence':[{'field':'drawing_no','value':'TEST-114','callout':'DRAWING NO: TEST-114','page':1},{'field':'thickness_mm','value':'2 mm','callout':'THICKNESS: 2 mm','page':1}]},''
    monkeypatch.setattr(cloud,'gemini',model)
    client=TestClient(main.app)
    result=client.post('/api/integrations/gemini/test').json()
    assert result['status']=='passed',result
    assert client.post('/api/integrations/gemini/test').json()['cached'] and len(calls)==1

def test_ocr_partial_and_unknown_provider(monkeypatch):
    monkeypatch.setattr(cloud,'status',lambda:{'ocr_space':{'configured':True,'enabled':True}})
    monkeypatch.setattr(cloud,'ocr_space',lambda *args:([{'text':'unrelated'}],[]))
    client=TestClient(main.app)
    assert client.post('/api/integrations/ocr_space/test').json()['status']=='partial'
    assert client.post('/api/integrations/unknown/test').status_code==422

def test_secrets_never_exposed_on_exception(monkeypatch):
    monkeypatch.setattr(cloud,'status',lambda:{'groq':{'configured':True,'enabled':True}})
    def fail(*args):raise RuntimeError('private-secret')
    monkeypatch.setattr(cloud,'groq',fail)
    result=TestClient(main.app).post('/api/integrations/groq/test').json()
    assert result['status']=='failed' and 'private-secret' not in str(result)


def test_groq_without_visual_source_never_calls_model(monkeypatch):
    monkeypatch.setenv('GROQ_API_KEY','fake')
    monkeypatch.setenv('ENABLE_GROQ','true')
    monkeypatch.setenv('GROQ_MODEL','test-model')
    monkeypatch.setenv('ALLOW_EXTERNAL_AI_FOR_DRAWINGS','true')
    monkeypatch.setattr(cloud,'_image_pages',lambda *args:[])
    monkeypatch.setattr(cloud,'post_json',lambda *args:pytest.fail('No visual input'))
    assert 'no visual evidence' in cloud.groq(b'bad','bad.pdf')[1]


def test_cache_requires_all_enabled_providers():
    cfg={'gemini':{'enabled':False},'groq':{'enabled':True},'ocr_space':{'enabled':True}}
    runs=[{'provider':'OCR.Space','status':'completed'},{'provider':'Groq','status':'failed'}]
    assert not cloud.cached_providers_complete(runs,cfg)
    runs[1]['status']='review_required'
    assert cloud.cached_providers_complete(runs,cfg)


def test_explicit_vision_credential_and_whitespace_key(monkeypatch):
    monkeypatch.setenv('GOOGLE_VISION_SERVICE_ACCOUNT_JSON','{}')
    monkeypatch.setenv('GOOGLE_CLOUD_VISION_ENABLED','true')
    monkeypatch.setenv('GEMINI_API_KEY','  ')
    monkeypatch.setenv('ALLOW_EXTERNAL_AI_FOR_DRAWINGS','true')
    assert cloud.status()['google_cloud_vision']['configured']
    assert not cloud.status()['gemini']['enabled']


def test_hosted_live_probe_disabled_by_default(monkeypatch):
    monkeypatch.setenv('RENDER','true')
    monkeypatch.delenv('ENABLE_HOSTED_PROVIDER_TESTS',raising=False)
    monkeypatch.setattr(probe,'probe',lambda *a:pytest.fail('hosted probe must not execute'))
    monkeypatch.setenv('QUOTATION_GATEWAY_SECRET','x'*40)
    assert TestClient(main.app).post('/api/integrations/gemini/test',headers={'X-Quotation-Gateway':'x'*40}).status_code==403
