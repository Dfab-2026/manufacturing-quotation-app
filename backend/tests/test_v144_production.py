from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from app import main
from app.db import mutate_quotations
from test_v95_quotation_parity import QUOTE


def test_private_gateway_denies_direct_origin(monkeypatch):
    monkeypatch.setenv('REQUIRE_PRIVATE_GATEWAY','true')
    monkeypatch.delenv('QUOTATION_GATEWAY_SECRET',raising=False)
    c=TestClient(main.app)
    assert c.get('/api/quotations').status_code==503
    assert c.get('/healthz').status_code==503
    secret='a'*48
    monkeypatch.setenv('QUOTATION_GATEWAY_SECRET',secret)
    assert c.get('/healthz').status_code==200
    for path in ['/','/docs','/api/health','/api/quotations','/api/rates']:
        assert c.get(path).status_code==401
        assert c.get(path,headers={'X-Quotation-Gateway':'invalid'}).status_code==401
    assert c.get('/api/quotations',headers={'X-Quotation-Gateway':secret}).status_code==200


def test_concurrent_history_create_rename_delete():
    c=TestClient(main.app)
    def create(i):
        response=c.post('/api/quotations',json={**QUOTE,'customer':f'V144 test {i}','status':'Draft'})
        assert response.status_code==200,response.text
        return response.json()['id']
    ids=[]
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            ids=list(pool.map(create,range(12)))
        assert len(set(ids))==12
        assert set(ids)<=set(r['id'] for r in c.get('/api/quotations').json())
        def edit(pair):
            i,ident=pair
            if i%2: return c.delete(f'/api/quotations/{ident}').status_code
            return c.put(f'/api/quotations/{ident}/rename',json={'name':f'V144 renamed {i}'}).status_code
        with ThreadPoolExecutor(max_workers=6) as pool:
            assert list(pool.map(edit,enumerate(ids)))==[200]*12
        result={r['id']:r for r in c.get('/api/quotations').json()}
        for i,ident in enumerate(ids):
            if i%2: assert ident not in result
            else: assert result[ident]['name']==f'V144 renamed {i}'
    finally:
        for ident in ids: c.delete(f'/api/quotations/{ident}')


def test_failed_mutation_not_reported_saved(monkeypatch):
    def fail(*args): raise RuntimeError('unavailable')
    monkeypatch.setattr(main,'mutate_quotations',fail)
    c=TestClient(main.app)
    assert c.post('/api/quotations',json=QUOTE).status_code==503


def test_cad_and_pdf_share_upload_limit(monkeypatch):
    monkeypatch.setattr(main,'MAX_UPLOAD_BYTES',32)
    c=TestClient(main.app)
    for endpoint, name in [('/api/analyze','sample.pdf'),('/api/analyze-cad-file','sample.step')]:
        assert c.post(endpoint,files={'file':(name,b'x'*33)}).status_code==413
        assert c.post(endpoint,files={'file':(name,b'')}).status_code==400


def test_cross_origin_mutation_rejected(monkeypatch):
    monkeypatch.setenv('REQUIRE_PRIVATE_GATEWAY','true')
    monkeypatch.setenv('QUOTATION_GATEWAY_SECRET','x'*48)
    c=TestClient(main.app)
    headers={'X-Quotation-Gateway':'x'*48,'Origin':'https://untrusted.example','Sec-Fetch-Site':'cross-site'}
    assert c.post('/api/quotations',headers=headers,json=QUOTE).status_code==403


def test_excel_export_filename_is_safe():
    c=TestClient(main.app)
    payload={**QUOTE,'drawing':{**QUOTE['drawing'],'drawing_no':'測試\r\n"quoted"'}}
    response=c.post('/api/export/excel',json=payload)
    assert response.status_code==200,response.text
    assert response.headers['content-disposition']=='attachment; filename="quoted_cost_estimate.xlsx"'


def test_review_cost_edit_saved_and_exported():
    from io import BytesIO
    from pypdf import PdfReader
    c=TestClient(main.app)
    rows=[{**row} for row in QUOTE['rows']]
    rows[0].update(costingQty=3,rate=1500,cost=4500)
    calculation=c.post('/api/calculate',json={'rows':rows,'material_wastage_pct':0,'overhead_pct':20,'markup_pct':20})
    assert calculation.status_code==200,calculation.text
    summary=calculation.json()
    assert summary['direct_cost']==6500 and summary['selling_price']==9360
    body={**QUOTE,'rows':rows,'summary':summary,'status':'Draft'}
    saved=c.post('/api/quotations',json=body)
    assert saved.status_code==200,saved.text
    ident=saved.json()['id']
    try:
        restored=next(r for r in c.get('/api/quotations').json() if r['id']==ident)
        assert restored['rows'][0]['costingQty']==3
        assert restored['summary']['selling_price']==9360
        pdf=c.post('/api/export/pdf',json=body)
        assert pdf.status_code==200
        assert '9,360.00' in '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf.content)).pages)
    finally:
        c.delete(f'/api/quotations/{ident}')


def test_firestore_mutation_targets_only_selected_documents(monkeypatch, tmp_path):
    # This is a simulated transaction contract, not a live Firebase test.
    import sys
    from types import SimpleNamespace
    import google.cloud
    from app.firebase_store import Repository
    from test_v125_quota import FakeFirestore
    monkeypatch.setenv('FIREBASE_PROJECT_ID','test-v144')
    monkeypatch.setenv('LOCAL_STORAGE_DIR',str(tmp_path/'storage'))
    monkeypatch.setenv('QUOTATION_CACHE_DIR',str(tmp_path/'cache'))
    class Transaction:
        def __init__(self): self.ops=[]
        def set(self,ref,data): self.ops.append((ref,data))
        def delete(self,ref): self.ops.append((ref,None))
        def commit(self):
            for ref,data in self.ops:
                if data is None: ref.delete()
                else: ref.set(data,retry=None)
    def transactional(fn):
        def wrapped(transaction):
            result=fn(transaction); transaction.commit(); return result
        return wrapped
    fake=SimpleNamespace(transactional=transactional)
    monkeypatch.setattr(google.cloud,'firestore',fake,raising=False)
    monkeypatch.setitem(sys.modules,'google.cloud.firestore',fake)
    db=FakeFirestore(); db.transaction=Transaction
    repo=Repository(db,None)
    repo.write('quotations','A',{'id':'A','name':'original'})
    repo.write('quotations','B',{'id':'B','name':'untouched'})
    before=db.writes
    repo.mutate_quotations(['A'],lambda current: ([{**current[0],'name':'renamed'}],None))
    assert db.writes==before+1
    assert repo.unpack(repo.get('quotations','B'))['name']=='untouched'
    assert repo.unpack(repo.get('quotations','A'))['name']=='renamed'
    repo.mutate_quotations(['A'],lambda current: ([],None))
    assert repo.get('quotations','A') is None
    assert repo.get('quotations','B') is not None
