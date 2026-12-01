from pathlib import Path
import os
import pytest
from fastapi.testclient import TestClient
from app import main
from app.extraction.category_reanalysis import apply_category, category_focus, FOCUS
from app.extraction.stock_roles import CATEGORY_FIELDS
from app.extraction import cloud_providers


def test_all_categories_have_focused_requirements():
    assert set(FOCUS)==set(CATEGORY_FIELDS)-{'Review Required'}
    for category in FOCUS:
        assert category in category_focus(category)
        assert apply_category({'manufacturing_category':'Piping'},category)['manufacturing_category']==category


def test_pipe_math_preserves_extracted_dimensions_and_labels_prediction():
    source={'manufacturing_category':'Piping','part_form':'Tube / Pipe','outside_diameter_mm':100,'thickness_mm':2}
    out=apply_category(source,'Piping')
    assert out['inside_diameter_mm']==96
    assert out['stock_role_measurements']['inside_diameter_mm']['status']=='Predicted'
    assert 'inside_diameter_mm' not in source
    assert apply_category({**source,'inside_diameter_mm':95},'Piping')['inside_diameter_mm']==95
    assert 'inside_diameter_mm' not in apply_category({**source,'stock_role_conflicts':['inside_diameter_mm']},'Piping')
    assert 'inside_diameter_mm' not in apply_category({**source,'assembly_parts':[{'name':'tube'}]},'Piping')
    assert 'inside_diameter_mm' not in apply_category({**source,'manufacturing_category':'Sheet Metal','part_form':'Sheet'},'Piping')
    assert apply_category({'manufacturing_category':'Piping','part_form':'Tube / Pipe','outside_diameter_mm':100,'inside_diameter_mm':96},'Piping')['thickness_mm']==2


def test_flat_area_and_missing_dimensions():
    result=apply_category({'manufacturing_category':'Sheet Metal','flat_length_mm':120,'flat_width_mm':50},'Sheet Metal')
    assert result['blank_area_mm2']==6000
    assert result['stock_role_measurements']['blank_area_mm2']['status']=='Predicted'
    assert 'blank_area_mm2' not in apply_category({'manufacturing_category':'Sheet Metal','flat_length_mm':120},'Sheet Metal')


def test_invalid_category_http_rejected():
    response=TestClient(main.app).post('/api/analyze?category=not-a-category',files={'file':('test.pdf',b'data','application/pdf')})
    assert response.status_code==422


def test_cad_category_and_quantity():
    payload={'filename':'test.step','file_hash':'a'*64,'format':'STEP','parser_status':'parsed','root_name':'test','part_count':1,'mesh_count':1,'triangle_count':100,'dimensions_mm':{'x':100,'y':50,'z':5},'surface_area_mm2':1000,'volume_mm3':25000,'component_names':[],'shape_hint':'plate'}
    response=TestClient(main.app).post('/api/analyze-cad?category=Plate%20Fabrication&order_quantity=3',json=payload)
    assert response.status_code==200,response.text[:500]
    result=response.json()
    assert result['ai_raw']['category_reanalysis']=='Plate Fabrication'
    assert result['drawing']['quantity']==3


def test_actual_pdf_selected_category(monkeypatch):
    path=os.environ.get('V132_TEST_DRAWING')
    if not path: pytest.skip('Set V132_TEST_DRAWING to authorized test drawing')
    monkeypatch.setattr(cloud_providers,'permitted',lambda:False)
    monkeypatch.setattr(main,'_local_ocr_runtime_available',lambda:False)
    def fail(*a,**k): pytest.fail('Selected reanalysis must not reuse exact-hash cache or persist over it')
    monkeypatch.setattr(main,'reviewed_memory',fail)
    monkeypatch.setattr(main,'latest_extraction_by_hash',fail)
    monkeypatch.setattr(main,'_persist_extraction_safely',fail)
    response=TestClient(main.app).post('/api/analyze?force_ai=false&category=Turning&order_quantity=4',files={'file':(Path(path).name,Path(path).read_bytes(),'application/pdf')})
    assert response.status_code==200,response.text[:1000]
    result=response.json(); raw=result['ai_raw']
    assert raw['category_reanalysis']=='Turning' and raw['manufacturing_category']=='Turning'
    assert raw['category_detected_before_reanalysis']=='Piping'
    assert result['drawing']['quantity']==4
    assert raw['length_mm']==1493 and raw['outside_diameter_mm']==101.6
    assert raw.get('stock_od_mm') is None # finished OD is not raw stock OD
    assert raw.get('inside_diameter_mm') == 97.6

def test_selected_category_sent_as_trusted_openai_instruction(monkeypatch):
    from app.extraction import openai_reader as reader
    from test_v124_openai import fixture_pdf, candidate, response
    monkeypatch.setenv('ALLOW_EXTERNAL_AI_FOR_DRAWINGS','true')
    monkeypatch.setenv('OPENAI_API_KEY','test-not-a-real-key')
    monkeypatch.setenv('ENABLE_OPENAI','true')
    monkeypatch.setattr(reader,'_cooldown_until',0)
    def post(url,body,*args):
        assert 'USER SELECTED COSTING CATEGORY: Piping' in body['input'][0]['content']
        assert 'tube cut/developed length' in body['input'][0]['content']
        assert body['input'][1]['content'][0]['type']=='input_file'
        return response(candidate())
    monkeypatch.setattr(cloud_providers,'post_json',post)
    result,warning=reader.extract(fixture_pdf(),'drawing.pdf',category='Piping')
    assert result and not warning
