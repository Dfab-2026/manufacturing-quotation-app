import pytest
from app.firebase_store import Repository
from app.quota_cache import QuotaPaused, PrivateCache
from test_v125_quota import FakeFirestore

@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv('LOCAL_STORAGE_DIR',str(tmp_path/'files'))
    monkeypatch.setenv('QUOTATION_CACHE_DIR',str(tmp_path/'cache'))
    monkeypatch.setenv('FIREBASE_PROJECT_ID','v163-tests')
    db=FakeFirestore()
    return Repository(db,None),db


def test_compression_is_lossless_and_supports_legacy_and_large_inline(repo):
    r,db=repo
    payload={'drawing':'316L Ø101.6','rows':[{'length_mm':1200,'weight_kg':1.4}]*30000}
    packed=r.pack(payload)
    assert 'gzip_json' in packed and len(packed['gzip_json'])<600000
    assert r.unpack(packed)==payload
    assert r.unpack({'json':'{"old":true}'})=={'old':True}
    path=r.put_blob('payloads',b'{"old_blob":true}','application/json')
    assert r.unpack({'blob':path})=={'old_blob':True}
    r.write('quotations','q',payload)
    assert r.unpack(r.get('quotations','q'))==payload


def test_compressed_file_metadata_deduplicates_and_recovers(repo):
    r,db=repo
    r.session('s','Draft',{},'t1')
    args=('s','f','long-drawing-name-'*20+'.pdf','application/pdf','drawing',3,'hash',b'pdf','t2')
    result=r.file(*args)
    metadata=r.get('workspace_files','s:f')
    assert 'gzip_json' in metadata
    writes=db.writes
    assert r.file(*args)==result and db.writes==writes
    assert r.get_file('s','f')['content']==b'pdf'


def test_metrics_cache_not_invalidated_by_unrelated_autosaves(repo):
    r,db=repo
    calls=[]
    def metric():
        calls.append(1)
        return {'quotes':len(calls)}
    assert r.cached_read('premium:kpis',metric)=={'quotes':1}
    for i in range(10):
        r.write('workspace_sessions','s',{'i':i})
        assert r.cached_read('premium:kpis',metric)=={'quotes':1}
    r.write('quotations','q',{'id':'q'})
    assert r.cached_read('premium:kpis',metric)=={'quotes':2}
    db.quota=True
    with pytest.raises(QuotaPaused):r.guard.run(lambda:db.check())
    with pytest.raises(QuotaPaused):r.cached_read('premium:kpis',metric)


def test_private_hosted_cache_requires_explicit_disk(tmp_path,monkeypatch):
    monkeypatch.setenv('RENDER','true')
    monkeypatch.setenv('QUOTATION_CACHE_DIR',str(tmp_path))
    monkeypatch.delenv('QUOTATION_CACHE_PERSISTENT_DISK',raising=False)
    assert PrivateCache('test').path is None
    monkeypatch.setenv('QUOTATION_CACHE_PERSISTENT_DISK','true')
    c=PrivateCache('test');c.put('rates',[1],disk=True)
    assert PrivateCache('test').get('rates',disk=True)[1]==[1]
