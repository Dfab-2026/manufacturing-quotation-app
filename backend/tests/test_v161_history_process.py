from fastapi.testclient import TestClient
from app import main, db
from app.firebase_store import Repository
from test_v95_quotation_parity import QUOTE
from test_v125_quota import FakeFirestore
import pytest


def test_batch_delete_real_store_preserves_unselected_and_removes_children(tmp_path,monkeypatch):
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker
    if db.PERSISTENCE_BACKEND != 'local': pytest.skip('local only')
    engine=create_engine('sqlite+pysqlite:///'+str(tmp_path/'history.sqlite3'))
    db.Base.metadata.create_all(engine)
    monkeypatch.setattr(db,'SessionLocal',sessionmaker(bind=engine))
    c=TestClient(main.app)
    ids=[c.post('/api/quotations',json={**QUOTE,'status':'Draft'}).json()['id'] for _ in range(3)]
    assert c.post('/api/quotations/delete-batch',json={'ids':ids[:2]+[ids[0]]}).json()['ids']==ids[:2]
    assert [r['id'] for r in c.get('/api/quotations').json()]==ids[2:]
    assert c.post('/api/quotations/delete-batch',json={'ids':ids[:2]}).status_code==200
    assert c.post('/api/quotations/delete-batch',json={'ids':['LOCAL-1']}).status_code==422
    with db.SessionLocal() as session:
        assert not session.scalars(select(db.QuotationItemRecord).where(db.QuotationItemRecord.quotation_id.in_(ids[:2]))).all()
        assert not session.scalars(select(db.CostRowRecord).where(db.CostRowRecord.owner_type=='quotation',db.CostRowRecord.owner_id.in_(ids[:2]))).all()
    engine.dispose()


def test_firestore_batch_does_not_read_or_unpack_payloads(tmp_path,monkeypatch):
    monkeypatch.setenv('LOCAL_STORAGE_DIR',str(tmp_path/'storage'))
    monkeypatch.setenv('QUOTATION_CACHE_DIR',str(tmp_path/'cache'))
    class Batch:
        def __init__(self,store): self.store=store;self.refs=[]
        def delete(self,ref): self.refs.append(ref)
        def commit(self,**kwargs):
            self.store.check(True)
            for ref in self.refs:self.store.docs.pop(ref.path,None)
    class Store(FakeFirestore):
        def batch(self): return Batch(self)
    store=Store(); repo=Repository(store,None)
    for ident in ['a','b','c']:
        store.docs[repo.ref('quotations',ident).path]={'id':ident,'blob':'missing'}
    assert repo.delete_quotation_ids(['a','b','a'])==['a','b']
    assert store.reads==0 and store.writes==1
    assert repo.ref('quotations','c').path in store.docs
    assert len(store.docs)==1


def test_process_cost_mandatory_for_complete_manufacturing():
    c=TestClient(main.app)
    q={**QUOTE,'drawing':{**QUOTE['drawing'],'material':'SS316','quotation_scope':'Complete manufacturing','manufacturing_category':'Sheet Metal'},'rows':[r for r in QUOTE['rows'] if r['category']=='MATERIAL']}
    res=c.post('/api/quotations',json={**q,'status':'Completed'})
    assert res.status_code==422 and 'process' in res.text.lower()
    assert c.post('/api/export/pdf',json=q).status_code==422
    assert c.post('/api/quotations',json={**q,'status':'Draft'}).status_code==200


def test_upload_session_cache_and_missing_local_blob_repair(tmp_path,monkeypatch):
    monkeypatch.setenv('LOCAL_STORAGE_DIR',str(tmp_path/'storage'))
    monkeypatch.setenv('QUOTATION_CACHE_DIR',str(tmp_path/'cache'))
    store=FakeFirestore(); repo=Repository(store,None)
    repo.session('s','Draft',{},'t1')
    before=store.reads
    args=('s','f','part.pdf','application/pdf','drawing',3,'hash',b'pdf','t2')
    repo.file(*args)
    assert store.reads-before==1
    meta=repo.unpack(repo.get('workspace_files','s:f'))
    repo._local_blob_path(meta['content_path'][6:]).unlink()
    repo.file(*args)
    assert repo.get_file('s','f')['content']==b'pdf'
