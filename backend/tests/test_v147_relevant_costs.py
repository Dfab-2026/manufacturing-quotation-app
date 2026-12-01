import os
from pathlib import Path
import pytest
from app.extraction.cost_relevance import clean_extracted_features, match_purchase_rate
from app.main import Drawing, _recommended_processes, _estimated_qty_for_process, process_rate_id

def test_zero_features_and_unknown_counts():
    raw={'holes':[{'quantity':0},{'quantity':'0'},{'quantity':None},{'quantity':2}], 'inside_diameter_mm':0}
    clean=clean_extracted_features(raw)
    assert len(clean['holes'])==2 and clean['inside_diameter_mm']==0 and len(raw['holes'])==4

def test_tube_route_and_unknown_area():
    d=Drawing(drawing_no='test',revision='1',material='SS316',thickness_mm=2,weight_kg=7.2,description='Straight tube',quantity=2)
    route=_recommended_processes({'manufacturing_category':'Piping','developed_length_mm':1450},d)
    assert [r[0] for r in route]==['PROC-SAW']
    assert process_rate_id('Tube cutting')=='PROC-SAW'
    assert _estimated_qty_for_process('PROC-WELD','m',{},d)==0
    assert _estimated_qty_for_process('PROC-WELD','m²',{},d)==0

def test_purchase_exact_grade():
    rate={'id':'STD-WEB-test','name':'SS316 Hex Bolt M8 x 50','category':'OTHER','unit':'each','price':20,'active':True}
    assert match_purchase_rate([rate],'Hex Bolt M8 × 50 AISI 316')==rate
    assert match_purchase_rate([rate],'Hex Bolt M8 × 50 SS316L') is None
    assert match_purchase_rate([rate],'Hex Bolt M8 × 30 SS316') is None

def test_actual_pdf_cost_list():
    path=os.environ.get('V132_TEST_DRAWING')
    if not path: pytest.skip('Authorized PID 15996 PDF required')
    from fastapi.testclient import TestClient
    from app.main import app
    response=TestClient(app).post('/api/analyze?force_ai=false',files={'file':(Path(path).name,Path(path).read_bytes(),'application/pdf')})
    assert response.status_code==200,response.text
    result=response.json(); raw=result['ai_raw']; rows=result['rows']
    assert raw['outside_diameter_mm']==101.6 and raw['inside_diameter_mm']==97.6
    assert sum('saw' in r['item'].lower() or 'tube cutting' in r['item'].lower() for r in rows)==1
    assert not any('turning' in r['item'].lower() for r in rows)
    assert any('liner' in r['item'].lower() and r['costingQty']==2 for r in rows)
