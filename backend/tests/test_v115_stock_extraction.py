from app.extraction.cloud_providers import sanitize, combine

def candidate(key, value, callout):
    return {key:value, 'evidence':[{'field':key,'value':str(value),'callout':callout,'page':1}]}

def test_stock_area_and_mass_use_explicit_units():
    for key, value, callout in [('blank_area_mm2',50000,'Developed blank area 50000 mm²'),('cross_section_mm2',200,'Profile cross-section area 200 mm²'),('mass_per_m_kg',2.5,'Section mass 2.5 kg/m'),('raw_weight_kg',5,'Raw stock weight 5 kg')]:
        cleaned=sanitize(candidate(key,value,callout),'Gemini')
        assert cleaned[key]==value
        result,changed=combine({},candidate(key,value,callout),'Gemini')
        assert changed and result[key]==value

def test_missing_or_inappropriate_units_cannot_populate_stock_fields():
    for key,value,callout in [('blank_area_mm2',50000,'Overall length 50000 mm'),('blank_area_mm2',50000,'Surface area 50000 mm²'),('mass_per_m_kg',2.5,'Mass 2.5 kg'),('raw_weight_kg',5,'Finished weight 5 kg')]:
        assert key not in sanitize(candidate(key,value,callout),'Groq')

def test_existing_stock_measurement_is_not_overwritten_by_ai():
    result,changed=combine({'raw_weight_kg':5},candidate('raw_weight_kg',6,'Raw stock weight 6 kg'),'Gemini')
    assert not changed and result['raw_weight_kg']==5
    assert 'Purchasing weight' in result['conflicting_fields']

def test_reviewed_blank_measurement_is_not_filled_by_parser(monkeypatch):
    import pymupdf as fitz
    from fastapi.testclient import TestClient
    from app import main
    with fitz.open() as doc:
        page=doc.new_page(width=400,height=300)
        page.insert_text((30,50),'THK 2 mm',fontsize=12)
        content=doc.tobytes()
    saved={'drawing':{'drawing_no':'TEST-001','revision':'','description':'','material':'SS316','thickness_mm':0,'weight_kg':0,'quantity':2,'notes':[]},'rows':[], 'ai_raw':{'review_saved':True,'drawing_no':'TEST-001','revision':'','description':'','material':{'family':'SS316'},'thickness_mm':None,'weight_kg':None,'manufacturing_category':'Sheet Metal','manufacturing_review_fields':{'length_mm':''}}}
    monkeypatch.setattr(main,'reviewed_memory',lambda _hash:saved)
    monkeypatch.setattr(main,'_persist_extraction_safely',lambda *args:None)
    response=TestClient(main.app).post('/api/analyze?force_ai=false',files={'file':('reviewed.pdf',content,'application/pdf')})
    assert response.status_code==200,response.text[:1000]
    result=response.json()
    assert result['learning_source']=='reviewed_memory'
    assert result['drawing']['thickness_mm']==0 and result['drawing']['description']==''
    assert result['ai_raw']['thickness_mm'] is None and result['ai_raw']['manufacturing_review_fields']['length_mm']==''
