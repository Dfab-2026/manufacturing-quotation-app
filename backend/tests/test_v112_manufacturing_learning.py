from hashlib import sha256
import json
import pytest
import pymupdf as fitz
from fastapi.testclient import TestClient
from app import manufacturing_learning as ml, main
from app.extraction import cloud_providers as cloud


def test_knowledge_covers_core_processes_and_symbols():
    c=ml.catalog(); categories={x['name']:x for x in c['categories']}
    assert {'Sheet Metal','Piping','Turning','CNC Machining','Structural Fabrication','Assembly','Pressure Vessel & Tank'}<=categories.keys()
    assert 'developed_length_mm' in categories['Piping']['fields']
    assert 'stock_od_mm' in categories['Turning']['fields']
    assert 'not OD' in c['symbols']['PCD/BCD']


def test_stock_tube_and_sheet_exact_units_and_material_cost():
    r=ml.stock_calculation('sheet',{'blank_area_mm2':1000000,'thickness_mm':2},8000,300,10,.8,60,12)
    assert r['blank_weight_kg']==16
    assert r['purchasing_weight_kg']==20
    assert r['recoverable_scrap_kg']==4
    assert r['order_material_cost']==57600
    r=ml.stock_calculation('tube',{'outside_diameter_mm':76.2,'thickness_mm':2,'developed_length_mm':1000},8000)
    assert r['blank_weight_kg']==pytest.approx(3.7297,rel=.001)


@pytest.mark.parametrize('form,values', [('tube',{'outside_diameter_mm':20,'thickness_mm':10,'developed_length_mm':100}),('round',{'stock_od_mm':20,'stock_id_mm':30,'stock_length_mm':100}),('block',{'stock_length_mm':5,'stock_width_mm':4})])
def test_invalid_stock_inputs_rejected(form,values):
    with pytest.raises(ValueError): ml.stock_calculation(form,values,8000)


def test_only_verified_opted_in_references_no_target_or_holdout():
    common={'status':'approved','purpose':'reference','allow_ai_reference':True,'category':'Piping'}
    samples=[{**common,'file_hash':'target','expected':{'thickness_mm':999}}, {**common,'file_hash':'holdout','purpose':'benchmark','expected':{'thickness_mm':888}}, {**common,'file_hash':'revoked','status':'revoked','expected':{'thickness_mm':777}},{**common,'file_hash':'unapproved','allow_ai_reference':False,'expected':{'thickness_mm':666}},{**common,'file_hash':'oldrev','expected':{'drawing_no':'PID123','thickness_mm':555}},{**common,'file_hash':'good','expected':{'drawing_no':'PRIVATE','material':'PRIVATE CUSTOMER','thickness_mm':2.0,'outside_diameter_mm':76.2}}]
    prompt,meta=ml.reference_context({'manufacturing_category':'Piping','drawing_no':'PID123'},'target',samples)
    assert meta['reference_hashes']==['good']
    assert 'PRIVATE' not in prompt and '999' not in prompt and '888' not in prompt and '777' not in prompt and '666' not in prompt and '555' not in prompt
    assert 'reference_examples_NOT_current_drawing' in prompt and '76.2' in prompt


def test_evaluation_missing_values_not_reported_as_correct():
    r=ml.evaluate({'thickness_mm':2.0,'weight_kg':3.5,'outside_diameter_mm':76.2,'hole_count':0},{'thickness_mm':0,'weight_kg':3.5},{'dimensions':[{'label':'Outside Diameter','value_mm':76.2}]})
    assert r['matched']==2 and r['total']==4
    assert r['fields'][0]['status']=='missing' and r['fields'][3]['status']=='missing'


def sample_pdf(label='Outlet tube'):
    with fitz.open() as d:
        p=d.new_page(width=500,height=350);p.insert_text((60,60),label,fontsize=12);p.draw_line((60,100),(300,100));p.insert_text((160,90),'120',fontsize=10)
        return d.tobytes()


def test_approval_and_revoke_endpoints_and_benchmark_separation(monkeypatch):
    records={}; originals=[]
    monkeypatch.setattr(main,'get_learning_sample',lambda key:records.get(key));monkeypatch.setattr(main,'save_learning_sample',lambda r:records.update({r['file_hash']:r}));monkeypatch.setattr(main,'list_learning_samples',lambda limit:list(records.values()));monkeypatch.setattr(main,'upsert_training_sample',lambda r,c:originals.append(c))
    from app import db
    monkeypatch.setattr(db,'training_sample_exists',lambda digest:False)
    client=TestClient(main.app); content=sample_pdf(); files={'file':('tube.pdf',content,'application/pdf')};data={'category':'Piping','expected_json':json.dumps({'thickness_mm':2,'outside_diameter_mm':76.2}),'purpose':'reference','allow_ai_reference':'true'}
    assert client.post('/api/learning/samples',data=data,files=files).status_code==400
    r=client.post('/api/learning/samples',data={**data,'confirmed':'true'},files=files);assert r.status_code==200,r.text
    key=r.json()['file_hash']; assert records[key]['expected']['thickness_mm']==2 and originals==[content]
    assert client.post('/api/learning/samples',data={**data,'confirmed':'true','purpose':'benchmark'},files=files).status_code==409
    assert client.get('/api/learning/samples').json()['samples'][0]['status']=='approved'
    assert client.post(f'/api/learning/samples/{key}/revoke').json()['status']=='revoked'
    assert client.post('/api/learning/evaluate',files=files).status_code==400
    assert records[key]['allow_ai_reference'] is False


def test_real_pdf_route_supplies_knowledge_and_approved_reference(monkeypatch):
    for k,v in {'GEMINI_API_KEY':'test-key','ENABLE_GEMINI':'true','ALLOW_EXTERNAL_AI_FOR_DRAWINGS':'true','ENABLE_OCR_SPACE':'false','ENABLE_GROQ':'false','GOOGLE_CLOUD_VISION_ENABLED':'false'}.items(): monkeypatch.setenv(k,v)
    monkeypatch.setattr(main,'_local_ocr_runtime_available',lambda:False);monkeypatch.setattr(main,'_persist_extraction_safely',lambda *args:None)
    monkeypatch.setattr(main,'list_learning_samples',lambda limit:[{'file_hash':'reference','category':'Piping','status':'approved','purpose':'reference','allow_ai_reference':True,'expected':{'thickness_mm':7.777,'outside_diameter_mm':101.234}}])
    monkeypatch.setattr(ml,'category',lambda data:'Piping')
    calls=[]
    def model(content,filename,text):
        assert 'MANUFACTURING REFERENCE CONTEXT' in text and 'reference_examples_NOT_current_drawing' in text and '7.777' in text
        calls.append(text)
        return {'provider_model':'mock-model','description':'Stainless tube assembly','thickness_mm':2.0,'evidence':[{'field':'description','value':'Stainless tube assembly','callout':'Stainless tube assembly','page':1},{'field':'thickness_mm','value':'2 mm','callout':'THK 2 mm','page':1}]},''
    monkeypatch.setattr(cloud,'gemini',model)
    r=TestClient(main.app).post('/api/analyze?force_ai=true',files={'file':('tube.pdf',sample_pdf(),'application/pdf')})
    assert r.status_code==200,r.text[:1000];result=r.json()
    assert len(calls)==1 and result['drawing']['thickness_mm']==2.0
    assert result['ai_raw']['learning_context']['reference_count']==1
    assert result['ai_raw']['learning_context']['status']=='context_supplied_to_successful_provider'


def test_benchmark_calls_actual_analysis_fresh_and_persists_metrics(monkeypatch):
    content=sample_pdf('Holdout');digest=sha256(content).hexdigest();record={'file_hash':digest,'category':'Piping','status':'approved','purpose':'benchmark','expected':{'thickness_mm':2}}
    stored=[];monkeypatch.setattr(main,'get_learning_sample',lambda h:record if h==digest else None);monkeypatch.setattr(main,'save_learning_sample',lambda r:stored.append(r))
    async def analyze(background,file,force_ai):
        assert force_ai is True and await file.read()==content
        return {'drawing':{'thickness_mm':2},'ai_raw':{'manufacturing_category':'Piping'},'learning_source':'test'}
    monkeypatch.setattr(main,'analyze',analyze)
    r=TestClient(main.app).post('/api/learning/evaluate',files={'file':('holdout.pdf',content,'application/pdf')})
    assert r.status_code==200,r.text;assert r.json()['matched']==2 and r.json()['total']==2
    assert stored[0]['evaluation']['accuracy_percent']==100


def test_benchmark_original_is_separate_from_training_export(monkeypatch):
    records={}; sources=[]; training=[]
    monkeypatch.setattr(main,'get_learning_sample',lambda h:records.get(h));monkeypatch.setattr(main,'save_learning_sample',lambda r:records.update({r['file_hash']:r}));monkeypatch.setattr(main,'save_learning_benchmark_source',lambda *args:sources.append(args));monkeypatch.setattr(main,'upsert_training_sample',lambda *args:training.append(args))
    from app import db
    monkeypatch.setattr(db,'training_sample_exists',lambda h:False)
    data=sample_pdf('Held-out tube');files={'file':('holdout.pdf',data,'application/pdf')};client=TestClient(main.app)
    params={'category':'Piping','expected_json':'{"thickness_mm":2}','purpose':'benchmark','confirmed':'true','allow_ai_reference':'true'}
    assert client.post('/api/learning/samples',data={**params,'expected_hash':'incorrect'},files=files).status_code==409
    r=client.post('/api/learning/samples',data=params,files=files)
    assert r.status_code==200,r.text
    assert len(sources)==1 and not training and r.json()['allow_ai_reference'] is False
    assert client.post('/api/dataset/training',files=files).status_code==409


def test_material_aliases_preserve_grade_suffix():
    assert ml.material_grade('316SS')==ml.material_grade('Stainless Steel AISI 316')=='ss316'
    assert ml.material_grade('SS316L')!=ml.material_grade('SS316')
    assert ml.evaluate({'material':'SS316'},{'material':'Stainless Steel AISI 316'}, {})['matched']==1
