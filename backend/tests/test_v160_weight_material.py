import pytest
from fastapi.testclient import TestClient
from app import main
from app.weight_history import historical_weight, confirmed_training_references
from test_v95_quotation_parity import QUOTE

RAW={'manufacturing_category':'Plate Fabrication','length_mm':250,'width_mm':400}
DRAW={'drawing_no':'new','description':'Flat plate','material':'SS316','thickness_mm':0,'weight_kg':0,'quantity':3}
def sample(h,weight=1.2,**overrides):
    return {'file_hash':h,'status':'approved','purpose':'reference','category':'Plate Fabrication','expected':{'material':'AISI 316','length_mm':250,'width_mm':400,'thickness_mm':2,'weight_kg':weight,**overrides}}

def test_history_same_grade_category_and_dimensions_consensus():
    assert historical_weight(RAW,DRAW,[sample('a'),sample('b',1.21)])['weight_kg']==pytest.approx(1.205)
    for rows in [[sample('a')],[sample('a'),sample('a')],[sample('a'),sample('b',material='SS316L')],[sample('a'),sample('b',length_mm=280)],[sample('a'),sample('b',4)], [sample('a'),{**sample('b'),'status':'unverified'}]]:
        assert historical_weight(RAW,DRAW,rows) is None
    assert historical_weight(RAW,{**DRAW,'weight_kg':2},[sample('a'),sample('b')]) is None
    assert historical_weight({**RAW,'assembly_parts':[{}]},DRAW,[sample('a'),sample('b')]) is None
    assert historical_weight({**RAW,'conflicting_fields':['Weight']},DRAW,[sample('a'),sample('b')]) is None

def test_curated_history_does_not_relearn_predicted_mass():
    r={'training_source':'quotation_download_confirmation','file_hash':'a','drawing':{**DRAW,'weight_kg':1.2},'ai_raw':{**RAW,'review_saved':True,'weight_source':'manual','manual_review_fields':{'weight_kg':True}}}
    assert confirmed_training_references([r])[0]['expected']['weight_kg']==1.2
    for source in ('historical_prediction','geometry_prediction','detected_unverified'):
        assert not confirmed_training_references([{**r,'ai_raw':{**r['ai_raw'],'weight_source':source}}])
    assert not confirmed_training_references([{**r,'ai_raw':{**r['ai_raw'],'review_saved':False}}])

def test_exact_stainless_suffix_never_substituted(monkeypatch):
    rates=[{'id':'316','category':'MATERIAL','grade':'AISI 316','name':'Stainless Steel','unit':'kg','price':380,'active':True},{'id':'316L','category':'MATERIAL','grade':'AISI 316L','name':'Stainless Steel','unit':'kg','price':400,'active':True}]
    monkeypatch.setattr(main,'rates_list',lambda:rates)
    assert main.find_material_rate_from_ai({'material':{'family':'Stainless Steel','grade':'AISI 316L'}})['id']=='316L'
    rates[1]['active']=False
    assert main.find_material_rate_from_ai({'material':{'family':'Stainless Steel','grade':'316L'}}) is None

def test_final_apis_reject_unpriced_material_and_missing_weight(monkeypatch):
    monkeypatch.setattr(main,'_archive_export',lambda *a:None)
    q={**QUOTE,'drawing':{**QUOTE['drawing'],'quotation_scope':'Complete manufacturing','manufacturing_category':'Plate Fabrication','weight_kg':0},'rows':[]}
    c=TestClient(main.app)
    for path,body in [('/api/export/pdf',q),('/api/quotations',{**q,'status':'Completed'}),('/api/export/pdf-batch',{'customer':'X','mode':'merge','items':[q]}),('/api/quotations/batch',{'customer':'X','mode':'merge','status':'Completed','items':[q]}),('/api/premium/approvals',{'action':'approve','items':[q]})]:
        result=c.post(path,json=body);assert result.status_code==422,(path,result.text)
    q['drawing']['weight_kg']=1.2
    result=c.post('/api/export/pdf',json=q);assert result.status_code==422,result.text
    q['drawing']['quotation_scope']='Welding only'
    assert c.post('/api/export/pdf',json=q).status_code==200

def test_training_weight_metadata_is_read_from_local_store_without_original_file(tmp_path,monkeypatch):
    from app import db
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    if db.PERSISTENCE_BACKEND != "local": pytest.skip("Local-only persistence test")
    engine=create_engine("sqlite+pysqlite:///"+str(tmp_path/"weight.sqlite3"))
    db.Base.metadata.create_all(engine)
    monkeypatch.setattr(db,"SessionLocal",sessionmaker(bind=engine))
    r={'training_source':'quotation_download_confirmation','id':'TRN-V160-UNIT','file_hash':'v160-test-weight-reference','filename':'verified.pdf','content_type':'application/pdf','created_at':'2026-12-04T00:00:00Z','drawing':{**DRAW,'weight_kg':1.2},'ai_raw':{**RAW,'review_saved':True,'weight_source':'manual','manual_review_fields':{'weight_kg':True}}}
    try:
        db.upsert_training_sample(r,b'test only')
        saved=next(x for x in db.list_weight_training_metadata(100) if x['id']==r['id'])
        assert confirmed_training_references([saved])[0]['expected']['weight_kg']==1.2
    finally: engine.dispose()
