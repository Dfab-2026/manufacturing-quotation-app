"""Exercise the actual image path and existing Analyze contract without external API calls."""
import base64
import io
import json
from urllib.error import HTTPError
import pymupdf as fitz
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageChops
from fastapi.testclient import TestClient
import pytest
from app.extraction import pilot_vision as pilot, cloud_providers as cloud
from app import main


def pdf(pages=1, rotation=0):
    with fitz.open() as doc:
        for _ in range(pages):
            p=doc.new_page(width=360,height=200)
            p.insert_text((20,40),'DRAWING NO: TEST-121',fontsize=12)
            p.draw_rect(fitz.Rect(20,65,220,150))
            p.set_rotation(rotation)
        return doc.tobytes()


def image_parts(parts):
    return [p['inlineData'] for p in parts if 'inlineData' in p]


def decode(part):
    return Image.open(io.BytesIO(base64.b64decode(part['data'])))


def test_pilot_render_matches_standalone_200dpi_enhancement():
    data=pdf(rotation=90)
    parts,mode=pilot.visual_parts(data,'drawing.pdf')
    assert mode=='pilot_images'
    img=decode(image_parts(parts)[0])
    with fitz.open(stream=data,filetype='pdf') as doc:
        pix=doc[0].get_pixmap(matrix=fitz.Matrix(200/72,200/72),colorspace=fitz.csRGB,alpha=False)
        original=Image.frombytes('RGB',(pix.width,pix.height),pix.samples)
    expected=ImageEnhance.Brightness(ImageEnhance.Contrast(original.filter(ImageFilter.UnsharpMask(radius=1,percent=150,threshold=3))).enhance(1.2)).enhance(1.1)
    assert img.height>img.width and img.size==expected.size
    assert ImageChops.difference(img,expected).getbbox() is None


def test_all_page_images_are_numbered_and_sent():
    parts,mode=pilot.visual_parts(pdf(3),'drawing.pdf')
    assert mode=='pilot_images'
    assert [p['text'] for p in parts if 'text' in p]==['Document page 1:','Document page 2:','Document page 3:']
    assert len(image_parts(parts))==3


def test_larger_document_uses_complete_pdf_not_partial_images():
    data=pdf(4)
    parts,mode=pilot.visual_parts(data,'drawing.pdf')
    assert mode=='native_pdf'
    assert base64.b64decode(image_parts(parts)[0]['data'])==data


def test_image_budget_fallback_and_oversize_rejected(monkeypatch):
    data=pdf()
    monkeypatch.setattr(pilot,'MAX_INLINE_CHARS',10)
    assert pilot.visual_parts(data,'drawing.pdf')[1]=='native_pdf'
    monkeypatch.setattr(pilot,'MAX_NATIVE_BYTES',10)
    with pytest.raises(pilot.VisualInputError,match='budget'):
        pilot.visual_parts(data,'drawing.pdf')


def config(monkeypatch):
    for k,v in {'GEMINI_API_KEY':'mock-only','ENABLE_GEMINI':'true','ALLOW_EXTERNAL_AI_FOR_DRAWINGS':'true','GEMINI_MODEL':'gemini-test','GEMINI_ADVANCED_MODEL':'','ENABLE_OCR_SPACE':'false','ENABLE_GROQ':'false','GOOGLE_CLOUD_VISION_ENABLED':'false','GEMINI_DRAWING_MODE':'pilot','LOCAL_OCR_ENABLED':'false'}.items():
        monkeypatch.setenv(k,v)


def test_invalid_drawing_never_sent(monkeypatch):
    config(monkeypatch)
    monkeypatch.setattr(cloud,'post_json',lambda *a,**k:pytest.fail('Invalid drawing submitted'))
    data,warning=cloud.gemini(b'not a PDF','bad.pdf')
    assert not data and 'Unable to render' in warning


def test_permission_gate_blocks_all_network(monkeypatch):
    config(monkeypatch)
    monkeypatch.setenv('ALLOW_EXTERNAL_AI_FOR_DRAWINGS','false')
    monkeypatch.setattr(cloud,'gemini_models',lambda:pytest.fail('Permission bypass'))
    assert cloud.gemini(pdf(),'drawing.pdf')==({},'')


def test_model_discovery_keeps_flash_lite_fallback(monkeypatch):
    config(monkeypatch)
    monkeypatch.setenv('GEMINI_MODEL','')
    monkeypatch.setattr(cloud,'_MODEL_CACHE',{})
    names=['gemini-3.8-flash','gemini-3.7-flash','gemini-3.6-flash','gemini-3.5-flash-lite','gemini-3.8-flash-image']
    monkeypatch.setattr(cloud,'_get_json',lambda *a:{'models':[{'name':'models/'+n,'supportedGenerationMethods':['generateContent']} for n in names]})
    assert cloud.gemini_models()==['gemini-3.8-flash','gemini-3.5-flash-lite','gemini-3.7-flash']


def test_real_analyze_route_sends_raster_and_maps_engineering_fields(monkeypatch):
    config(monkeypatch)
    monkeypatch.setattr(main,'_local_ocr_runtime_available',lambda:False)
    monkeypatch.setattr(main,'_persist_extraction_safely',lambda *a:None)
    # Raster-only fixture, so the native parser cannot read the labels. The
    # model response below is mocked, not a claim of real inference accuracy.
    im=Image.new('RGB',(800,400),'white');d=ImageDraw.Draw(im)
    for i,line in enumerate(['DRAWING NO: PX-121','REVISION: R2','MATERIAL: SS316','FLAT PATTERN SHEET METAL BRACKET','FLAT PATTERN LENGTH: 200 mm','FLAT PATTERN WIDTH: 100 mm','THICKNESS: 2 mm','WEIGHT: 0.32 kg']):
        d.text((20,20+i*35),line,fill='black')
    buffer=io.BytesIO();im.save(buffer,format='PNG')
    with fitz.open() as doc:
        page=doc.new_page(width=400,height=200)
        page.insert_image(page.rect,stream=buffer.getvalue())
        content=doc.tobytes()
    raw={'drawing_no':'PX-121','revision':'R2','description':'FLAT PATTERN SHEET METAL BRACKET','manufacturing_category':'Sheet Metal','part_form':'Sheet metal','material':{'family':'Stainless Steel','grade':'SS316'},'thickness_mm':2,'weight_kg':.32,'dimensions':[{'label':'Flat pattern length','value_mm':200,'callout':'FLAT PATTERN LENGTH: 200 mm','page':1},{'label':'Flat pattern width','value_mm':100,'callout':'FLAT PATTERN WIDTH: 100 mm','page':1}], 'evidence':[{'field':k,'value':v,'callout':c,'page':1} for k,v,c in [('drawing_no','PX-121','DRAWING NO: PX-121'),('revision','R2','REVISION: R2'),('description','FLAT PATTERN SHEET METAL BRACKET','FLAT PATTERN SHEET METAL BRACKET'),('material','SS316','MATERIAL: SS316'),('thickness_mm','2 mm','THICKNESS: 2 mm'),('weight_kg','0.32 kg','WEIGHT: 0.32 kg')]]}
    calls=[]
    def post(url,payload,headers,timeout):
        calls.append(url)
        assert 'senior manufacturing RFQ estimator' in payload['systemInstruction']['parts'][0]['text']
        images=image_parts(payload['contents'][0]['parts'])
        assert len(images)==1 and images[0]['mimeType']=='image/png'
        assert decode(images[0]).width>1000
        assert payload['generationConfig']['responseMimeType']=='application/json'
        return {'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(raw)}]}}]}
    monkeypatch.setattr(cloud,'post_json',post)
    response=TestClient(main.app).post('/api/analyze?force_ai=true',files={'file':('fixture.pdf',content,'application/pdf')})
    assert response.status_code==200,response.text[:1000]
    result=response.json();data=result['ai_raw'];drawing=result['drawing']
    assert len(calls)==1
    assert drawing['drawing_no']=='PX-121' and drawing['revision']=='R2'
    assert drawing['thickness_mm']==2 and '316' in drawing['material']
    assert data['manufacturing_category']=='Sheet Metal'
    assert {d['label']:d['value_mm'] for d in data['dimensions']}['Flat pattern length']==200
    assert any(r.get('input_mode')=='pilot_images' and r['status']=='review_required' for r in data['provider_runs'])
    assert data['semantic_rules_version']=='v122-pilot-primary'
