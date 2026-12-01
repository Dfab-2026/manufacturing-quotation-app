import hashlib
import io
import json
import zipfile

from fastapi.testclient import TestClient
from app import main, db
from app.extraction.completeness import coverage


def test_category_coverage_preserves_predictions_and_missing():
    raw={'manufacturing_category':'Piping','length_mm':1493,'developed_length_mm':1450,'outside_diameter_mm':101.6,'stock_role_measurements':{'inside_diameter_mm':{'value':97.6,'status':'Predicted'}},'thickness_basis':'vector wall estimate','weight_source':'drawing_stated'}
    data=coverage({'drawing_no':'15996','revision':'2.01','material':'AISI 316','thickness_mm':2,'weight_kg':7.67},raw)
    assert data['fields']['inside_diameter_mm']=='provisional'
    assert data['fields']['thickness_mm']=='provisional'
    assert data['fields']['length_mm']=='available_unverified'
    assert not data['missing']
    raw['stock_role_conflicts']=['outside_diameter_mm']
    assert 'outside_diameter_mm' in coverage({},raw)['missing']


def test_candidate_api_hash_dedup_review_export_and_benchmark(monkeypatch):
    # Exercise real SQLite writes, but only unique test source bytes.
    import uuid
    content=b'test drawing '+uuid.uuid4().hex.encode()
    digest=hashlib.sha256(content).hexdigest()
    monkeypatch.setattr(main,'_require_private_candidate_dataset',lambda:None)
    monkeypatch.setattr(main,'load',lambda name,default:{'auto_dataset_capture':True} if name=='settings' else default)
    monkeypatch.setattr(main,'get_learning_sample',lambda _:None)
    client=TestClient(main.app)
    def post(drawing, raw, digest_arg=digest):
        return client.post('/api/dataset/candidates',files={'file':('example.dxf',content,'application/dxf')},data={'file_hash':digest_arg,'extraction_id':'test','drawing_json':json.dumps(drawing),'ai_raw_json':json.dumps(raw)})
    assert post({}, {}, 'bad').status_code==409
    assert post({'drawing_no':'first'}, {'manufacturing_category':'Sheet Metal'}).json()['status']=='saved'
    assert post({'drawing_no':'corrected'}, {'manufacturing_category':'Sheet Metal','review_saved':True}).json()['status']=='saved'
    db.save_drawing_candidate(main._drawing_candidate_record(digest,'example.dxf','application/dxf','old',{'drawing_no':'old'},{}),content,initial_only=True)
    records=[(record,source) for record,source in db.drawing_candidates_for_export() if record['file_hash']==digest]
    assert len(records)==1 and records[0][0]['drawing']['drawing_no']=='corrected'
    assert records[0][0]['status']=='unverified' and records[0][1]==content
    assert not db.training_sample_exists(digest)
    response=client.get('/api/dataset/candidates/export')
    assert response.status_code==200
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        item=next(json.loads(line) for line in z.read('unverified_candidates.jsonl').splitlines() if digest.encode() in line)
        assert z.read(item['original_file'])==content
    monkeypatch.setattr(main,'get_learning_sample',lambda h:{'purpose':'benchmark'} if h==digest else None)
    assert post({},{}).json()['status']=='benchmark_excluded'
    with zipfile.ZipFile(io.BytesIO(client.get('/api/dataset/candidates/export').content)) as z:
        assert digest.encode() not in z.read('unverified_candidates.jsonl')
    monkeypatch.setattr(main,'load',lambda *_:{'auto_dataset_capture':False})
    assert post({},{}).json()['status']=='disabled'
    with db.SessionLocal.begin() as session:
        session.delete(session.get(db.DrawingCandidateRecord,digest))


def test_private_hosted_gate(monkeypatch):
    monkeypatch.setenv('RENDER','1')
    monkeypatch.delenv('DRAWING_DATASET_PRIVATE_GATEWAY',raising=False)
    monkeypatch.setenv('QUOTATION_GATEWAY_SECRET','x'*40)
    assert TestClient(main.app).get('/api/dataset/candidates/export',headers={'X-Quotation-Gateway':'x'*40}).status_code==403
