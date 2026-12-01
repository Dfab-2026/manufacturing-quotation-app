"""Real synthetic CAD-PDF upload tests; no cloud model or customer data required."""
import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient
from app.extraction.positioned_fields import recover_split_fields
from app.extraction.product_regions import source_text
from app.main import app, _local_fastapi_engineering_extract


def row(text,x,y,page=0,w=.09):
    return {'text':text,'box':[x,y,x+w,y+.018],'page':page,'score':1}


def test_split_stock_fields_and_units():
    rows=[row('Flat pattern length (mm)',.1,.1,w=.18),row('200',.32,.1),row('Stock OD (in)',.1,.2,w=.15),row('2',.28,.2)]
    _, geometry=recover_split_fields(rows,rows)
    assert 'Flat pattern length: 200 mm' in geometry
    assert 'Stock OD: 2 in' in geometry


def test_never_skip_intervening_cell_or_cross_page():
    rows=[row('OD',.1,.1),row('UNKNOWN',.21,.1),row('76.2',.35,.1),row('ID',.1,.2),row('72.2',.23,.2,page=1)]
    assert recover_split_fields(rows,rows)==([],[])


def test_conflicting_same_position_ocr_rejected():
    rows=[row('OD',.1,.1),row('76.2',.24,.1),row('78.2',.241,.1)]
    assert recover_split_fields(rows,rows)==([],[])


def test_geometry_never_recovered_from_admin_regions():
    rows=[row('Stock length',.1,.1),row('2024',.24,.1)]
    assert recover_split_fields(rows,[])==([],[])


def test_metadata_weight_unit_in_label_and_drawing_identity():
    rows=[row('DRAWING NO',.1,.1),row('DF-122',.24,.1),row('WEIGHT (g)',.1,.2),row('142',.24,.2),row('REVISION',.1,.3),row('R2.01',.24,.3)]
    metadata,_=recover_split_fields(rows,[])
    assert metadata==['DRAWING NO: DF-122','WEIGHT: 142 g','REVISION: R2.01']


def fixture_pdf():
    with fitz.open() as doc:
        p=doc.new_page(width=650,height=480)
        p.insert_text((50,50),'FLAT PATTERN SHEET METAL BRACKET',fontsize=10)
        for y,label,value in [(95,'FLAT PATTERN LENGTH (mm)','200'),(120,'FLAT PATTERN WIDTH (mm)','100'),(145,'THICKNESS (mm)','2')]:
            p.insert_text((50,y),label,fontsize=10)
            p.insert_text((235,y),value,fontsize=10)
        for y,label,value in [(345,'DRAWING NO','DF-122'),(370,'REVISION','R2.01'),(395,'MATERIAL','SS 316'),(420,'WEIGHT (g)','142')]:
            p.insert_text((340,y),label,fontsize=10)
            p.insert_text((450,y),value,fontsize=10)
        return doc.tobytes()


def test_local_pdf_metadata_and_stock_fields_reach_analyze(monkeypatch):
    monkeypatch.setenv('LOCAL_OCR_ENABLED','false')
    monkeypatch.setenv('ALLOW_EXTERNAL_AI_FOR_DRAWINGS','false')
    pdf=fixture_pdf()
    product,meta,full,_=source_text(pdf,'fixture.pdf')
    assert 'DRAWING NO: DF-122' in meta
    assert 'WEIGHT: 142 g' in meta
    raw,drawing,*_=_local_fastapi_engineering_extract(pdf,'fixture.pdf',False)
    assert drawing.drawing_no=='DF-122'
    assert drawing.revision=='R2.01'
    assert drawing.weight_kg==pytest.approx(.142)
    assert drawing.thickness_mm==pytest.approx(2)
    response=TestClient(app).post('/api/analyze?force_ai=true',files={'file':('fixture.pdf',pdf,'application/pdf')})
    assert response.status_code==200,response.text[:1000]
    result=response.json()
    assert result['ai_raw']['semantic_rules_version']=='v122-pilot-primary'
    assert result['drawing']['drawing_no']=='DF-122'
    measurements=result['ai_raw']['stock_role_measurements']
    assert measurements['flat_length_mm']['value']==200
    assert measurements['flat_width_mm']['value']==100


@pytest.mark.parametrize('category,text',[
    ('Sheet Metal','FLAT PATTERN LENGTH 100 mm'),('Piping','PIPE SPOOL'),
    ('Turning','CNC TURNING'),('CNC Machining','RAW BLOCK LENGTH 100 mm'),
    ('Structural Fabrication','TOTAL MEMBER CUT LENGTH 3000 mm'),
    ('Pressure Vessel & Tank','PRESSURE VESSEL'),('Casting','CASTING YIELD 80%'),
    ('Forging','FORGED BILLET'),('Extrusion','EXTRUDED PROFILE'),
    ('Additive Manufacturing','ADDITIVE MANUFACTURING'),('Plate Fabrication','PLATE BLANK'),
])
def test_source_classification(category,text):
    from app.extraction.positioned_fields import category_from_source
    assert category_from_source(text,'')==category


def test_mixed_or_ambiguous_source_does_not_force_a_category():
    from app.extraction.positioned_fields import category_from_source
    assert category_from_source('PIPE SPOOL, CNC MILLING','')==''
    assert category_from_source('100 50 2.5','')==''


def test_provider_can_resolve_unknown_category_without_overwriting_known_category():
    from app.extraction.cloud_providers import combine
    result,changed=combine({'manufacturing_category':'Review Required'},{'manufacturing_category':'pipe/tube'},'Gemini')
    assert changed and result['manufacturing_category']=='Piping'
    result,changed=combine({'manufacturing_category':'Sheet Metal'},{'manufacturing_category':'CNC milling'},'Gemini')
    assert not changed and result['manufacturing_category']=='Sheet Metal'


@pytest.mark.parametrize('key,callout,value,correct',[
    ('blank_area_mm2','Developed blank area 2 m²',2,2000000),
    ('cross_section_mm2','Profile cross-section area 2 cm²',2,200),
    ('raw_weight_kg','Raw stock weight 5000 g',5000,5),
    ('mass_per_m_kg','Section mass 2.5 kg/m',25,2.5),
])
def test_provider_stock_value_must_match_cited_units(key,callout,value,correct):
    from app.extraction.cloud_providers import sanitize
    def make(n):return {key:n,'evidence':[{'field':key,'value':str(n),'callout':callout,'page':1}]}
    assert key not in sanitize(make(value),'Gemini')
    assert sanitize(make(correct),'Gemini')[key]==correct
