import pytest
import pymupdf as fitz
from app.extraction.stock_roles import measurements,recover_stock_roles
from app.extraction.openai_reader import validated_roles,apply_roles
from app.extraction.category_reanalysis import apply_category
from app.extraction.pilot_primary import map_response,apply

@pytest.mark.parametrize('key,text,value',[
 ('length_mm','Overall axial length: 1318.5 ± 0.5 mm',1318.5),
 ('length_mm','1.2 m face-to-face length',1200),
 ('width_mm','Overall envelope width: 127 mm',127),
 ('developed_length_mm','1275.5 mm tube cut length',1275.5),
 ('thickness_mm','Tube wall thickness .08 inch',2.032),
 ('outside_diameter_mm','Tube OD Ø101.6 ± .1 mm',101.6),
 ('inside_diameter_mm','97.6 mm tube ID',97.6),
])
def test_explicit_dimension_syntax(key,text,value):
    assert measurements(text,key)==[value]

@pytest.mark.parametrize('key,text',[
 ('length_mm','Sheet overall length 420 mm'),('length_mm','Hole diameter 120 mm'),
 ('width_mm','Stock width 127 mm'),('thickness_mm','Flange thickness 21.5 mm'),
 ('outside_diameter_mm','Flange OD 120 mm'),('developed_length_mm','Overall length 120 mm'),
 ('inside_diameter_mm','NPS 4'),
])
def test_unrelated_callouts_not_mapped(key,text):
    assert measurements(text,key)==[]

def fixture_pdf():
    with fitz.open() as doc:
        page=doc.new_page(width=600,height=500)
        page.draw_rect(fitz.Rect(80,90,510,190))
        for i,text in enumerate(['Overall axial length: 1318.5 mm','Overall width: 101.6 mm','1275.5 mm tube cut length','Tube wall thickness: 2 mm','Tube OD: 101.6 mm','Tube ID: 97.6 mm']):
            page.insert_text((100,230+i*23),text,fontsize=12)
        return doc.tobytes()

def test_real_native_pdf_role_recovery():
    raw=recover_stock_roles({'manufacturing_category':'Piping','part_form':'Straight tube'},fixture_pdf(),'tube.pdf')
    roles=raw['stock_role_measurements']
    for key,value in {'length_mm':1318.5,'width_mm':101.6,'developed_length_mm':1275.5,'thickness_mm':2,'outside_diameter_mm':101.6,'inside_diameter_mm':97.6}.items():
        assert roles[key]['value']==value,key
        assert roles[key]['status']=='Extracted'
    assert raw['stock_role_conflicts']==[]

def test_model_missing_duplicate_scalar_fills_from_named_dimension():
    candidate={'manufacturing_category':'Piping','dimensions':[{'label':'Overall width','value_mm':127,'page':1,'callout':'127'},{'label':'Overall axial length','value_mm':1318.5,'page':1,'callout':'1318.5 ± 0.5'},{'label':'Tube wall thickness','value_mm':2,'page':1,'callout':'2'},{'label':'Tube cut length','value_mm':1275.5,'page':1,'callout':'1275.5'}]}
    roles=validated_roles(candidate)
    raw=apply_roles({'manufacturing_category':'Piping','openai_stock_candidates':roles})
    assert [raw[k] for k in ['width_mm','length_mm','thickness_mm','developed_length_mm']]==[127,1318.5,2,1275.5]
    assert all(x['status']=='Predicted' for x in roles.values())
    wrong={**candidate,'dimensions':candidate['dimensions']+[{'label':'Overall width','value_mm':144,'page':2,'callout':'144'}]}
    assert 'width_mm' not in validated_roles(wrong)
    assert 'width_mm' not in validated_roles({**candidate,'width_mm':144})

def test_complex_pipe_envelope_visible_but_not_purchasing_length():
    raw=recover_stock_roles({'manufacturing_category':'Piping','part_form':'Elbow'},fixture_pdf(),'elbow.pdf')
    assert raw['stock_role_measurements']['length_mm']['value']==1318.5
    assert raw['stock_role_measurements']['width_mm']['value']==101.6
    assert 'developed_length_mm' in raw['stock_role_conflicts']
    assert 'outside_diameter_mm' in raw['stock_role_conflicts']

def test_pilot_width():
    candidate=map_response({'category':'Pipe / tube','description':'Straight tube','dimensions':{'overall_width':{'value':101.6,'source':'extracted','evidence':'Page 1: overall width 101.6'}}})
    assert apply({},candidate)['width_mm']==101.6


def test_native_pdf_reanalysis_route_populates_review(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from app.extraction import cloud_providers
    monkeypatch.setattr(cloud_providers,'permitted',lambda:False)
    monkeypatch.setattr(main,'_local_ocr_runtime_available',lambda:False)
    monkeypatch.setattr(main,'_persist_extraction_safely',lambda *args:None)
    for query in ('force_ai=true','category=Piping&force_ai=true'):
        response=TestClient(main.app).post('/api/analyze?'+query,files={'file':('Straight tube.pdf',fixture_pdf(),'application/pdf')})
        assert response.status_code==200,response.text[:500]
        data=response.json();raw=data['ai_raw'];roles=raw['stock_role_measurements']
        assert data['drawing']['thickness_mm']==2
        assert raw['manufacturing_category']=='Piping'
        assert not raw['stock_role_conflicts']
        for key,value in {'length_mm':1318.5,'width_mm':101.6,'developed_length_mm':1275.5,'thickness_mm':2,'outside_diameter_mm':101.6,'inside_diameter_mm':97.6}.items():
            assert roles[key]['value']==value,key
