import math
from app.extraction.cad_review import map_cad_review
from app.main import CadAnalysisReq, analyze_cad


def test_unpaired_cylinders_do_not_invent_wall():
    result=analyze_cad(CadAnalysisReq(filename='shaft.step',file_hash='shaft',format='STEP',shape_hint='rotational_like',dimensions_mm={'x':100,'y':50,'z':50},step_metadata={'cylindrical_diameters_mm':[50,48]}))
    assert not result['ai_raw']['thickness_mm']


def test_real_step_upload(tmp_path):
    import pytest
    pytest.importorskip('OCP')
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.STEPControl import STEPControl_Writer, STEPControl_AsIs
    from fastapi.testclient import TestClient
    from app.main import app
    outer=BRepPrimAPI_MakeCylinder(50.8,1450).Shape()
    inner=BRepPrimAPI_MakeCylinder(48.8,1450).Shape()
    tube=BRepAlgoAPI_Cut(outer,inner).Shape()
    path=tmp_path/'tube.step'
    writer=STEPControl_Writer();writer.Transfer(tube,STEPControl_AsIs);writer.Write(str(path))
    response=TestClient(app).post('/api/analyze-cad-file',files={'file':('316SS tube.step',path.read_bytes(),'application/step')})
    assert response.status_code==200,response.text
    raw=response.json()['ai_raw']
    assert raw['manufacturing_category']=='Piping',raw
    assert abs(raw['outside_diameter_mm']-101.6)<.01
    assert abs(raw['inside_diameter_mm']-97.6)<.01
    assert abs(raw['thickness_mm']-2)<.01
    assert abs(raw['developed_length_mm']-1450)<.1
    assert raw['stock_role_measurements']['inside_diameter_mm']['status']=='Predicted'
    assert abs(raw['weight_kg']-math.pi*(50.8**2-48.8**2)*1450*7.98e-6)<.001
    # Same original upload, different costing interpretation, preserve geometry.
    response=TestClient(app).post('/api/analyze-cad-file?category=Turning&order_quantity=3',files={'file':('316SS tube.step',path.read_bytes(),'application/step')})
    assert response.status_code==200,response.text
    assert response.json()['ai_raw']['manufacturing_category']=='Turning'
    assert response.json()['drawing']['quantity']==3
    assert response.json()['ai_raw']['outside_diameter_mm']==raw['outside_diameter_mm']
