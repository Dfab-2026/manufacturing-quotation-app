"""Exercise the actual Pilot JSON contract and final Analyze response offline."""
import json
import math
import pytest
import pymupdf as fitz
from fastapi.testclient import TestClient
from app.extraction import pilot_primary as pilot, cloud_providers as cloud
from app import main


def m(n, evidence='Page 1: visible measurement', source='extracted'):
    return dict(value=n,evidence=evidence,source=source)


def response(**kwargs):
    return {'category':'Pipe / tube','drawing_number':'P-122','revision':'R2','description':'Straight round tube','material':'SS316','dimensions':{'od':m(76.2,'Page 1: OD 76.2 mm'),'id':m(72.2,'Page 1: ID 72.2 mm'),'developed_length':m(1000,'Page 1: developed length 1000 mm')},'finished_weight':m(3.73,'Page 1: weight 3.73 kg'),'raw_weight':m(3.8,'Stock allowance estimate', 'predicted'),'report':'Review stock allowance.',**kwargs}


def test_primary_replaces_conflicting_local_and_retains_audit():
    local={'material':{'grade':'SS304'},'manufacturing_category':'Turning','weight_kg':1.2,'weight_source':'drawing_stated','drawing_stated_weight_kg':1.2,'length_mm':150,'stock_od_mm':80,'description':'Old shaft','revision':'R1','drawing_no':'2024','product_quantity':7}
    result,changed=cloud.combine(local,{'pilot_primary':pilot.map_response(response())},'Gemini')
    assert changed and result['manufacturing_category']=='Piping'
    assert result['material']['grade']=='SS316' and result['drawing_no']=='P-122'
    assert result['weight_kg']==3.73 and result['thickness_mm']==2
    assert result['product_quantity']==7 and result['weight_source']=='ai_candidate_review_required'
    assert 'drawing_stated_weight_kg' not in result and 'stock_od_mm' not in result
    assert result['pilot_disagreements']['weight_kg']['previous']==1.2
    assert result['stock_role_measurements']['developed_length_mm']['value']==1000
    assert result['stock_role_measurements']['outside_diameter_mm']['status']=='Predicted'

@pytest.mark.parametrize('category,dimensions,key,expected',[
 ('Sheet metal',{'blank_length':m(200)},'flat_length_mm',200),
 ('Plate fabrication',{'blank_length':m(200)},'length_mm',200),
 ('CNC turning',{'stock_od':m(50),'stock_id':m(0,'solid bar stock')},'stock_id_mm',0),
 ('CNC milling',{'stock_height':m(20)},'stock_height_mm',20),
 ('Structural fabrication',{'member_length':m(2.5)},'member_length_mm',2500),
 ('Extrusion',{'stock_length':m(1000)},'developed_length_mm',1000),
 ])
def test_exact_pilot_fields_map(category,dimensions,key,expected):
    r=pilot.map_response({'category':category,'dimensions':dimensions,'material':'SS316'})
    assert r['measurements'][key]['value']==expected


def test_invalid_measurements_not_admitted():
    raw=response();raw['dimensions']['od']=m(float('nan'));raw['dimensions']['id']=m(True);raw['dimensions']['developed_length']=m(1000,'');raw['raw_weight']=m(1)
    r=pilot.map_response(raw)
    assert not {'outside_diameter_mm','inside_diameter_mm','developed_length_mm','raw_weight_kg'} & r['measurements'].keys()
    assert 'raw_weight_kg' in r['blocked']


def test_conflicting_pipe_geometry_does_not_resurface_from_local():
    raw=response();raw['dimensions']['thickness']=m(10)
    mapped=pilot.map_response(raw)
    assert {'outside_diameter_mm','inside_diameter_mm','thickness_mm'}<=set(mapped['blocked'])
    r=pilot.apply({'thickness_mm':2,'dimensions':[{'label':'OD','value_mm':76.2}]},mapped)
    assert 'thickness_mm' not in r and not any(d['label']=='OD' for d in r['dimensions'])


def test_missing_primary_values_preserve_local_same_category():
    mapped=pilot.map_response({'category':'Sheet metal','material':'SS316','dimensions':{}})
    r=pilot.apply({'manufacturing_category':'Sheet Metal','drawing_no':'LOCAL','thickness_mm':2,'stock_role_measurements':{'flat_length_mm':{'value':200,'status':'Extracted'}}},mapped)
    assert r['drawing_no']=='LOCAL' and r['thickness_mm']==2 and r['stock_role_measurements']['flat_length_mm']['value']==200


def test_original_pilot_contract_survives_final_analyze(monkeypatch):
    for k,v in {'ENABLE_GEMINI':'true','GEMINI_API_KEY':'mock-only','GEMINI_MODEL':'gemini-test','GEMINI_ADVANCED_MODEL':'','ALLOW_EXTERNAL_AI_FOR_DRAWINGS':'true','ENABLE_OCR_SPACE':'false','ENABLE_GROQ':'false','GOOGLE_CLOUD_VISION_ENABLED':'false','LOCAL_OCR_ENABLED':'false','GEMINI_DRAWING_MODE':'pilot'}.items():monkeypatch.setenv(k,v)
    monkeypatch.setattr(main,'_local_ocr_runtime_available',lambda:False)
    monkeypatch.setattr(main,'_persist_extraction_safely',lambda *a:None)
    with fitz.open() as doc:
        p=doc.new_page(width=600,height=400)
        p.insert_text((30,30),'CNC TURNING SHAFT',fontsize=12)
        p.insert_text((30,70),'MATERIAL: SS304',fontsize=12)
        p.insert_text((30,100),'WEIGHT: 1.2 kg',fontsize=12)
        p.insert_text((30,130),'DRAWING NO: OLD-001',fontsize=12)
        p.insert_text((30,160),'REVISION: R1',fontsize=12)
        content=doc.tobytes()
    calls=[]
    def post(url,payload,headers,timeout):
        calls.append(payload)
        assert payload['systemInstruction']['parts'][0]['text']==pilot.SYSTEM
        assert payload['contents'][0]['parts'][0]['text']==pilot.context(content,'fixture.pdf')
        assert payload['contents'][0]['parts'][2]['inlineData']['mimeType']=='image/png'
        return {'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':json.dumps(response())}]}}]}
    monkeypatch.setattr(cloud,'post_json',post)
    r=TestClient(main.app).post('/api/analyze?force_ai=true',files={'file':('fixture.pdf',content,'application/pdf')})
    assert r.status_code==200,r.text[:2000]
    data=r.json();a=data['ai_raw'];d=data['drawing']
    assert len(calls)==1
    assert d['drawing_no']=='P-122' and d['revision']=='R2' and d['material']=='SS316'
    assert d['weight_kg']==3.73 and d['thickness_mm']==2
    assert a['manufacturing_category']=='Piping'
    assert a['stock_role_measurements']['outside_diameter_mm']['value']==76.2
    assert a['stock_role_measurements']['raw_weight_kg']['value']==3.8
    assert a['semantic_rules_version']=='v122-pilot-primary'
    assert a['pilot_disagreements']


def test_probe_accepts_real_pilot_contract(monkeypatch):
    from app.extraction import provider_probe as probe
    monkeypatch.setattr(probe,'_recent',{})
    monkeypatch.setattr(probe,'_running',set())
    monkeypatch.setattr(cloud,'status',lambda:{'gemini':{'configured':True,'enabled':True}})
    mapped=pilot.map_response({'category':'Plate fabrication','drawing_number':'TEST-114','dimensions':{'thickness':m(2,'Page 1: thickness 2 mm')}})
    monkeypatch.setattr(cloud,'gemini',lambda *a:({'pilot_primary':mapped,'provider_model':'test'},''))
    assert probe.probe('gemini')['status']=='passed'


def test_category_only_is_not_successful_extraction():
    assert pilot.map_response({'category':'Sheet metal'}) is None


def test_different_page_diameter_pair_not_used_for_thickness():
    raw=response();raw['dimensions']['id']=m(72.2,'Page 2: ID 72.2 mm')
    mapped=pilot.map_response(raw)
    assert {'outside_diameter_mm','inside_diameter_mm'}<=set(mapped['blocked'])
    assert 'thickness_mm' not in mapped['measurements']
