import json
from urllib.error import HTTPError
import pytest
import pymupdf as fitz
from fastapi.testclient import TestClient
from app.extraction import cloud_providers as cloud, openai_reader as reader, provider_probe
from app import main

@pytest.fixture
def config(monkeypatch):
    for k,v in {'OPENAI_API_KEY':'fake-key-test-only','ENABLE_OPENAI':'true','OPENAI_MODEL':'gpt-6.2-sol','ALLOW_EXTERNAL_AI_FOR_DRAWINGS':'true','OPENAI_ALLOW_OTHER_PROVIDERS':'false','GEMINI_API_KEY':'another-fake-key','ENABLE_GEMINI':'true','LOCAL_OCR_ENABLED':'false'}.items(): monkeypatch.setenv(k,v)
    monkeypatch.setattr(reader,'_cooldown_until',0)
    monkeypatch.setattr(main,'_local_ocr_runtime_available',lambda:False)
    monkeypatch.setattr(main,'_persist_extraction_safely',lambda *a:None)


def fixture_pdf():
    with fitz.open() as doc:
        page=doc.new_page(width=500,height=350)
        page.draw_rect(fitz.Rect(100,100,400,250))
        doc.new_page(width=500,height=350)
        return doc.tobytes()


def candidate():
    return {'drawing_no':'TEST-114','revision':'B','description':'Bent plate','manufacturing_category':'Sheet Metal','material':{'family':'Stainless Steel','grade':'SS316','specification':''},'thickness_mm':2,'length_mm':200,'dimensions':[{'label':'Flat pattern length','value_mm':220,'page':2,'callout':'220','quantity':1},{'label':'Flat pattern width','value_mm':100,'page':2,'callout':'100','quantity':1}], 'evidence':[{'field':k,'value':v,'page':2,'callout':v} for k,v in [('drawing_no','TEST-114'),('revision','B'),('description','Bent plate'),('material','SS316'),('thickness_mm','THK 2 mm'),('length_mm','200 mm')]],'holes':[{'diameter_mm':5,'quantity':4,'page':2,'callout':'4x Ø5'}],'notes':['Deburr all edges'],'missing_or_uncertain':['Weight not printed']}


def response(c): return {'status':'completed','output':[{'type':'reasoning'},{'type':'message','content':[{'type':'output_text','text':json.dumps(c)}]}]}


def test_pdf_complete_and_json_contract(config,monkeypatch):
    pdf=fixture_pdf();calls=[]
    def post(url,body,headers,timeout):
        calls.append(body)
        assert url==reader.ENDPOINT and headers['Authorization']=='Bearer fake-key-test-only'
        assert body['store'] is False and body['model']=='gpt-6.2-sol'
        assert body['text']['format']['strict'] is True
        import base64
        v=body['input'][1]['content'][0]
        assert v['detail']=='high' and base64.b64decode(v['file_data'].split(',')[1])==pdf
        return response(candidate())
    monkeypatch.setattr(cloud,'post_json',post)
    result,warning=cloud.openai(pdf,'drawing.pdf')
    assert len(calls)==1 and not warning and result['dimensions'][0]['page']==2
    assert not cloud.status()['gemini']['enabled']
    assert cloud.cached_providers_complete([{'provider':'OpenAI','status':'review_required','model':'gpt-6.2-sol'}])
    assert not cloud.cached_providers_complete([{'provider':'OpenAI','status':'review_required','model':'other'}])


def test_real_route_mapping(config,monkeypatch):
    monkeypatch.setattr(cloud,'post_json',lambda *a:response(candidate()))
    result=TestClient(main.app).post('/api/analyze?force_ai=true',files={'file':('fixture.pdf',fixture_pdf(),'application/pdf')})
    assert result.status_code==200,result.text[:1000]
    data=result.json(); ai=data['ai_raw'];d=data['drawing']
    assert d['drawing_no']=='TEST-114' and d['revision']=='B' and d['thickness_mm']==2
    assert 'SS316' in d['material'] and ai['manufacturing_category']=='Sheet Metal'
    assert any(x['label']=='Flat pattern length' and x['value_mm']==220 for x in ai['dimensions'])
    assert any(r['provider']=='OpenAI' and r['status']=='review_required' for r in ai['provider_runs'])
    assert ai['holes'][0]['quantity']==4


def test_disabled_or_no_permission(config,monkeypatch):
    monkeypatch.setenv('ALLOW_EXTERNAL_AI_FOR_DRAWINGS','false')
    monkeypatch.setattr(cloud,'post_json',lambda *a:pytest.fail('network called'))
    assert cloud.openai(fixture_pdf(),'test.pdf')==({},'')


def test_quota_safe_and_cooldown(config,monkeypatch):
    def fail(*a): raise HTTPError(reader.ENDPOINT,429,'SECRET',None,None)
    monkeypatch.setattr(cloud,'post_json',fail)
    _,message=cloud.openai(fixture_pdf(),'test.pdf')
    assert '429' in message and 'SECRET' not in message
    monkeypatch.setattr(cloud,'post_json',lambda *a:pytest.fail('repeated quota call'))
    assert 'paused' in cloud.openai(fixture_pdf(),'test.pdf')[1]

@pytest.mark.parametrize('body',[{'status':'incomplete','output':[]},{'status':'completed','output':[{'type':'message','content':[{'type':'refusal','refusal':'not available'}]}]}])
def test_incomplete_or_refused(body):
    with pytest.raises(ValueError): reader.parse_response(body,2)


def test_out_of_range_pages_removed():
    c=candidate();c['evidence'][0]['page']=9;c['holes'][0]['page']=0
    result=reader.parse_response(response(c),2)
    validated=cloud.sanitize(result,'OpenAI')
    assert 'drawing_no' not in validated and 'holes' not in validated


def test_image_and_probe(config,monkeypatch):
    def post(url,body,*a):
        assert body['input'][1]['content'][0]['type']=='input_image'
        c=candidate();c['evidence']=[dict(e,page=1) for e in c['evidence']]
        return response(c)
    monkeypatch.setattr(cloud,'post_json',post)
    assert provider_probe.probe('openai')['status']=='passed'


def test_stock_role_explicit_zero_and_conflict():
    c={'stock_id_mm':0,'stock_od_mm':50,'stock_length_mm':120,'evidence':[{'field':k,'callout':text,'page':1} for k,text in [('stock_id_mm','Stock bore 0 mm'),('stock_od_mm','Stock diameter 50 mm'),('stock_length_mm','Stock length 100 mm')]]}
    roles=reader.validated_roles(c)
    assert roles['stock_id_mm']['value']==0 and roles['stock_od_mm']['value']==50
    assert 'stock_length_mm' not in roles
    data=reader.apply_roles({'manufacturing_category':'Turning','openai_stock_candidates':roles,'stock_role_measurements':{'stock_od_mm':{'value':45,'status':'Extracted','basis':'native'}},'stock_role_conflicts':[]})
    assert data['stock_role_measurements']['stock_id_mm']['value']==0
    assert 'stock_od_mm' in data['stock_role_conflicts'] and 'stock_od_mm' not in data['stock_role_measurements']
