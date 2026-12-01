import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app import main
from app.engineering_intelligence import enrich_engineering_intelligence
from app.extraction import cloud_providers


def test_category_recomputed_and_manual_preserved():
    assert enrich_engineering_intelligence({'manufacturing_category':'Review Required','part_form':'Tube / Pipe'})['manufacturing_category']=='Piping'
    assert enrich_engineering_intelligence({'manufacturing_category':'Review Required','part_form':'Standard Part'})['manufacturing_category']=='Standard Components'
    assert enrich_engineering_intelligence({'manufacturing_category':'Sheet Metal','part_form':'Tube / Pipe','manual_review_fields':{'manufacturing_category':True}})['manufacturing_category']=='Sheet Metal'


def test_actual_pdf_http_response(monkeypatch):
    path=os.environ.get('V132_TEST_DRAWING')
    if not path: pytest.skip('Set V132_TEST_DRAWING to authorized test drawing')
    monkeypatch.setattr(main,'reviewed_memory',lambda *a:None)
    monkeypatch.setattr(main,'latest_extraction_by_hash',lambda *a:None)
    monkeypatch.setattr(main,'_persist_extraction_safely',lambda *a:None)
    monkeypatch.setattr(cloud_providers,'permitted',lambda:True)
    def fail(*a,**k): pytest.fail('Verified local route must not wait for a cloud provider')
    monkeypatch.setattr(cloud_providers,'openai',fail)
    monkeypatch.setattr(main,'_local_ocr_runtime_available',fail)
    response=TestClient(main.app).post('/api/analyze?force_ai=false',files={'file':(Path(path).name,Path(path).read_bytes(),'application/pdf')})
    assert response.status_code==200,response.text[:1000]
    result=response.json(); raw=result['ai_raw']; drawing=result['drawing']
    assert raw['manufacturing_category']=='Piping'
    assert (raw['length_mm'],raw['developed_length_mm'],raw['outside_diameter_mm'])==(1493,1450,101.6)
    assert drawing['drawing_no']=='15996' and drawing['revision']=='2.01' and drawing['weight_kg']==7.67
    assert raw['confidence']['drawing_no']==95 and raw['confidence']['revision']==95
    assert raw['thickness_mm'] == 2 and raw['inside_diameter_mm'] == 97.6
    material_rows=[r for r in result['rows'] if r['category']=='MATERIAL']
    assert len(material_rows)==1 and abs(material_rows[0]['costingQty']-7.25934)<.01
    assert drawing['thickness_mm']==2
    assert raw['stock_role_measurements']['inside_diameter_mm']['status']=='Predicted'
    assert any(p['provider']=='Vector tube recovery' for p in raw['provider_runs'])
