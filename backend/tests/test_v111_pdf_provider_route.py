import json
from urllib.error import HTTPError
import pymupdf as fitz
from fastapi.testclient import TestClient
from app.extraction import cloud_providers as cloud
from app import main


def test_quota_falls_back_to_next_configured_model(monkeypatch):
    for k,v in {'GEMINI_API_KEY':'test-key','ENABLE_GEMINI':'true','ALLOW_EXTERNAL_AI_FOR_DRAWINGS':'true','GEMINI_MODEL':'gemini-first','GEMINI_ADVANCED_MODEL':'gemini-second'}.items(): monkeypatch.setenv(k,v)
    calls=[]
    def post(url,*args):
        calls.append(url)
        if 'gemini-first' in url: raise HTTPError(url,429,'quota',None,None)
        return {'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps({'description':'Tube assembly'})}]}}]}
    monkeypatch.setattr(cloud,'post_json',post)
    with fitz.open() as doc:
        doc.new_page(width=200,height=100)
        pdf=doc.tobytes()
    result,warning=cloud.gemini(pdf,'test.pdf')
    assert not warning and result['provider_model']=='gemini-second' and len(calls)==2


def test_named_provider_dimensions_survive_existing_generic_dimensions():
    result,changed=cloud.combine({'dimensions':[{'label':'Linear Dimension','value_mm':76.2}]},{'dimensions':[{'label':'Outside Diameter','value_mm':76.2,'callout':'OD 76.2','page':1},{'label':'Inside Diameter','value_mm':72.2,'callout':'ID 72.2','page':1}]},'Gemini')
    assert changed
    assert {d['label'] for d in result['dimensions']}=={'Linear Dimension','Outside Diameter','Inside Diameter'}
    assert result['dimensions'][1]['status']=='review_required'


def test_rotated_pdf_ocr_image_uses_displayed_orientation():
    with fitz.open() as doc:
        page=doc.new_page(width=400,height=200);page.set_rotation(90);data=doc.tobytes()
    _,image=next(cloud._image_pages(data,'rotated.pdf'))
    assert image.height>image.width


def test_real_pdf_upload_merges_mocked_gemini_into_review(monkeypatch):
    for k,v in {'GEMINI_API_KEY':'test-key','ENABLE_GEMINI':'true','ALLOW_EXTERNAL_AI_FOR_DRAWINGS':'true','ENABLE_OCR_SPACE':'false','ENABLE_GROQ':'false','GOOGLE_CLOUD_VISION_ENABLED':'false'}.items(): monkeypatch.setenv(k,v)
    monkeypatch.setattr(main,'_local_ocr_runtime_available',lambda:False)
    monkeypatch.setattr(main,'_persist_extraction_safely',lambda *args:None)
    with fitz.open() as doc:
        page=doc.new_page(width=500,height=350)
        page.insert_text((60,60),'SECTION A-A',fontsize=10)
        page.draw_line((60,110),(300,110));page.insert_text((170,102),'120',fontsize=10)
        data=doc.tobytes()
    called=[]
    def model(content,filename,text):
        assert content==data
        called.append(filename)
        return {'provider_model':'mock-model','description':'Stainless tube assembly','thickness_mm':2.0,'material':{'family':'Stainless Steel','grade':'AISI 316'},'dimensions':[{'label':'Outside Diameter','value_mm':76.2,'callout':'OD 76.2','page':1}], 'evidence':[{'field':'description','value':'Stainless tube assembly','callout':'Stainless tube assembly','page':1},{'field':'thickness_mm','value':'2 mm','callout':'THK 2 mm','page':1},{'field':'material','value':'AISI 316','callout':'Material AISI 316','page':1}]},''
    monkeypatch.setattr(cloud,'gemini',model)
    response=TestClient(main.app).post('/api/analyze?force_ai=true',files={'file':('fixture.pdf',data,'application/pdf')})
    assert response.status_code==200,response.text[:1000]
    result=response.json();assert called==['fixture.pdf']
    assert result['drawing']['thickness_mm']==2
    assert result['drawing']['description']=='Stainless tube assembly'
    assert any(d['label']=='Outside Diameter' for d in result['ai_raw']['dimensions'])
    assert any(r['provider']=='Gemini' and r['status']=='review_required' for r in result['ai_raw']['provider_runs'])
