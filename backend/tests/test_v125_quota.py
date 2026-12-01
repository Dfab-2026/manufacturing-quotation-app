"""V125 tests simulate Firestore quota without credentials or paid calls."""
from copy import deepcopy
import pytest
from fastapi.testclient import TestClient
from app.quota_cache import QuotaGuard, QuotaPaused, PrivateCache
from app.firebase_store import Repository, PersistenceError
from app import main

class ResourceExhausted(Exception): pass

class Snapshot:
    def __init__(self,value): self.value=value;self.exists=value is not None
    def to_dict(self): return deepcopy(self.value)

class FakeFirestore:
    def __init__(self): self.docs={};self.reads=0;self.writes=0;self.quota=False
    def collection(self,name): return Ref(self,(name,))
    def check(self,write=False):
        if write:self.writes+=1
        else:self.reads+=1
        if self.quota:raise ResourceExhausted('429 Quota exceeded')

class Ref:
    def __init__(self,db,path):self.db=db;self.path=path
    def document(self,name):return Ref(self.db,self.path+(name,))
    def collection(self,name):return Ref(self.db,self.path+(name,))
    def get(self,**kwargs):
        assert kwargs.get('retry','missing') is None
        self.db.check();return Snapshot(self.db.docs.get(self.path))
    def stream(self,**kwargs):
        assert kwargs.get('retry','missing') is None
        self.db.check();return [Snapshot(v) for k,v in self.db.docs.items() if k[:-1]==self.path]
    def set(self,data,**kwargs):
        assert kwargs.get('retry','missing') is None
        self.db.check(True);self.db.docs[self.path]=deepcopy(data)
    def delete(self,**kwargs):self.db.check(True);self.db.docs.pop(self.path,None)

@pytest.fixture
def repo(tmp_path,monkeypatch):
    monkeypatch.setenv('FIREBASE_PROJECT_ID','test-quota-project')
    monkeypatch.setenv('FIREBASE_WORKSPACE_ID','v125-tests')
    monkeypatch.setenv('LOCAL_STORAGE_DIR',str(tmp_path/'blobs'))
    monkeypatch.setenv('QUOTATION_CACHE_DIR',str(tmp_path/'cache'))
    db=FakeFirestore();r=Repository(db,None)
    return r,db


def test_guard_backoff_and_recovery(monkeypatch):
    import app.quota_cache as qc
    clock=[1000.];monkeypatch.setattr(qc.time,'monotonic',lambda:clock[0])
    monkeypatch.setenv('FIREBASE_QUOTA_COOLDOWN_SECONDS','60')
    g=QuotaGuard();calls=[]
    def fail():calls.append(True);raise ResourceExhausted()
    with pytest.raises(QuotaPaused) as e:g.run(fail)
    assert e.value.retry_after==60
    for _ in range(30):
        with pytest.raises(QuotaPaused):g.run(fail)
    assert len(calls)==1
    clock[0]+=60
    with pytest.raises(QuotaPaused) as e:g.run(fail)
    assert e.value.retry_after==120
    clock[0]+=120
    assert g.run(lambda:'ok')=='ok'
    assert g.status()['circuit']=='ready' and g.status()['quota_errors']==2


def test_rate_reads_are_bounded_and_disk_cache_survives_restart(repo):
    r,db=repo
    rate={'id':'r1','name':'SS316','category':'MATERIAL','grade':'316','price':300}
    r.write('rates','r1',rate)
    assert r.load('rates',[])==[rate]
    reads=db.reads
    for _ in range(50):
        value=r.load('rates',[]);value[0]['price']=9999
    assert db.reads==reads and r.load('rates',[])[0]['price']==300
    # A new process opens its persistent cache, then its first remote health
    # check detects quota exhaustion. Saved data remains available.
    db.quota=True;r2=Repository(db,None)
    assert not r2.ping()
    reads=db.reads
    assert r2.load('rates',[])[0]['price']==300
    assert db.reads==reads
    assert 'rates' in r2.quota_status()['stale_master']
    with pytest.raises(QuotaPaused):r2.load('rates',[],fresh=True)
    with pytest.raises(QuotaPaused):r2.save('rates',[])
    assert r2.quota_status()['blocked_operations']>=2


def test_empty_cache_never_claims_starter_data_as_cloud(repo):
    r,db=repo;db.quota=True
    with pytest.raises(QuotaPaused):r.load('rates',[{'id':'starter'}])
    assert not r.cache.get('master:rates',disk=True)
    with pytest.raises(QuotaPaused):r.save('rates',[{'id':'starter'}])
    assert db.writes==0


def test_rate_update_invalidates_cache_and_preserves_other_rows(repo):
    r,db=repo
    a={'id':'a','name':'A','price':20};b={'id':'b','name':'B','price':30}
    r.write('rates','a',a);r.write('rates','b',b)
    data=r.load('rates',[]);writes=db.writes
    data[0]['price']=25;r.save('rates',data)
    assert db.writes-writes==2 # one changed rate plus presence marker
    assert r.load('rates',[])==[dict(a,price=25),b]
    stale=r.load('rates',[]);r.write('rates','c',{'id':'c','name':'C','price':40})
    writes=db.writes
    with pytest.raises(PersistenceError):r.save('rates',stale)
    assert db.writes==writes and len(r.load('rates',[]))==3


def test_duplicate_workspace_session_and_upload_do_not_write_again(repo):
    r,db=repo
    r.session('s','Draft',{'drawing':{'n':1},'savedAt':'t1'},'t1')
    writes=db.writes
    result=r.session('s','Draft',{'drawing':{'n':1},'savedAt':'t2'},'t2')
    assert db.writes==writes and result['updated_at']=='t1'
    args=('s','f','drawing.pdf','application/pdf','drawing',3,'hash',b'pdf','t3')
    first=r.file(*args);writes=db.writes
    assert r.file(*args)==first and db.writes==writes
    assert r.get_file('s','f')['content']==b'pdf'
    r.session('s','Draft',{'drawing':{'n':2}},'t4')
    assert r.unpack(r.get('workspace_sessions','s'))['payload']['drawing']['n']==2


def test_quota_route_is_503_not_unhandled_500(monkeypatch):
    def fail(**kwargs):raise QuotaPaused(60)
    monkeypatch.setattr(main,'save_workspace_session_db',fail)
    response=TestClient(main.app).put('/api/workspaces/test',json={'name':'Draft','payload':{'x':1}})
    assert response.status_code==503 and response.headers['Retry-After']=='60'
    assert response.json()['code']=='FIREBASE_QUOTA_PAUSED'
    assert response.json()['retry_after_seconds']==60


def test_quota_status_has_no_cloud_reads(repo,monkeypatch):
    r,db=repo
    import app.firebase_store as fs
    monkeypatch.setattr(main,'PERSISTENCE_BACKEND','firebase')
    monkeypatch.setattr(fs,'repository',lambda:r)
    response=TestClient(main.app).get('/api/database/quota-status')
    assert response.status_code==200 and response.json()['remote_operations']==0 and db.reads==0


def test_candidate_cache_uses_content_context_model_and_force(tmp_path,monkeypatch):
    from app.extraction import openai_reader as reader
    monkeypatch.setenv('FIREBASE_PROJECT_ID','test-quota-ai')
    monkeypatch.setenv('QUOTATION_CACHE_DIR',str(tmp_path))
    monkeypatch.setenv('ALLOW_EXTERNAL_AI_FOR_DRAWINGS','true')
    monkeypatch.setenv('OPENAI_API_KEY','not-real')
    monkeypatch.setenv('OPENAI_MODEL','model-a')
    calls=[]
    def extract(*args):calls.append(args);return {'description':'Plate'},''
    monkeypatch.setattr(reader,'extract',extract)
    assert reader.extract_cached(b'pdf','a.pdf','context')==({'description':'Plate'},'')
    assert reader.extract_cached(b'pdf','b.pdf','context')==({'description':'Plate'},'')
    assert len(calls)==1
    reader.extract_cached(b'pdf','b.pdf','context',force=True);assert len(calls)==2
    reader.extract_cached(b'pdf','b.pdf','changed');assert len(calls)==3
    monkeypatch.setenv('OPENAI_MODEL','model-b');reader.extract_cached(b'pdf','b.pdf','context');assert len(calls)==4
    monkeypatch.setenv('ALLOW_EXTERNAL_AI_FOR_DRAWINGS','false');assert reader.extract_cached(b'pdf','a.pdf','context')==({},'')
    assert len(calls)==4


def test_cache_namespace_separates_projects(tmp_path):
    a=PrivateCache('project-a',tmp_path);b=PrivateCache('project-b',tmp_path)
    a.put('rates',[1],disk=True)
    assert b.get('rates',disk=True) is None
    assert PrivateCache('project-a',tmp_path).get('rates',disk=True)[1]==[1]


def test_rate_master_route_labels_cached_data_and_rejects_cold_cache(repo,monkeypatch):
    r,db=repo
    from app import firebase_store as fs
    monkeypatch.setattr(main,'PERSISTENCE_BACKEND','firebase')
    monkeypatch.setattr(fs,'repository',lambda:r)
    rate=main.default_rate_items()[0]
    r.write('rates',rate['id'],rate)
    r.load('rates',[])
    db.quota=True;assert not r.ping()
    client=TestClient(main.app)
    response=client.get('/api/rates')
    assert response.status_code==200 and response.headers['X-Rate-Master-Source']=='cached'
    assert response.json()[0]['id']==rate['id']
    r.cache.remove('master:rates',disk=True)
    response=client.get('/api/rates')
    assert response.status_code==503 and response.json()['code']=='FIREBASE_QUOTA_PAUSED'
