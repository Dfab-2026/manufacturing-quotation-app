"""Server-only Firestore repository. Large payloads and binary files use Cloud Storage or local storage when no bucket is configured.
No public object URLs, no browser credentials. A failed write raises, never reports success.
"""
from __future__ import annotations
import hashlib
import gzip
import json
import os
import tempfile
import re
from pathlib import Path
from functools import lru_cache
from threading import RLock
from typing import Any
from time import time
from app.quota_cache import PrivateCache, QuotaGuard, QuotaPaused, integer

LISTS = {'rates','extractions','reviews','revisions','quotations','actuals','approvals','audit'}
SINGLES = {'settings','dataset_meta','workbook_rate_import_v76'}
LOCK = RLock()

class PersistenceError(RuntimeError):
    pass

def _key(value):
    return hashlib.sha256(str(value).encode()).hexdigest()

def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'), default=str).encode()

@lru_cache(maxsize=1)
def clients():
    import firebase_admin
    from firebase_admin import credentials, firestore, storage
    project = os.getenv('FIREBASE_PROJECT_ID','').strip()
    bucket = os.getenv('FIREBASE_STORAGE_BUCKET','').strip()
    if not project:
        raise PersistenceError('FIREBASE_PROJECT_ID is required')
    raw = os.getenv('FIREBASE_SERVICE_ACCOUNT_JSON','').strip()
    if raw:
        cred = credentials.Certificate(json.loads(raw))
    elif os.getenv('FIREBASE_CLIENT_EMAIL') and os.getenv('FIREBASE_PRIVATE_KEY'):
        cred = credentials.Certificate({'type':'service_account','project_id':project,'client_email':os.environ['FIREBASE_CLIENT_EMAIL'],'private_key':os.environ['FIREBASE_PRIVATE_KEY'].replace('\\n','\n'),'token_uri':'https://oauth2.googleapis.com/token'})
    else:
        cred = credentials.ApplicationDefault()
    options = {'projectId': project}
    if bucket:
        options['storageBucket'] = bucket
    app = firebase_admin.initialize_app(cred, options, name='quotation-v109')
    return firestore.client(app=app), storage.bucket(app=app) if bucket else None

class Repository:
    def __init__(self, db, bucket):
        self.db, self.bucket = db, bucket
        self.guard = QuotaGuard()
        self.cache = PrivateCache('firestore:'+os.getenv('FIREBASE_PROJECT_ID','')+':'+os.getenv('FIREBASE_WORKSPACE_ID','default'), directory=os.getenv('QUOTATION_CACHE_DIR'), persistent=bool(os.getenv('FIREBASE_PROJECT_ID')))
        self.cache_lock = RLock()
        self.ttl = integer('FIREBASE_CACHE_TTL_SECONDS',600,10,900)
        self.master_fallbacks = {}
        self._upload_sessions = {}
        self.root = db.collection('quotation_app').document(os.getenv('FIREBASE_WORKSPACE_ID','default'))
        self.prefix = 'quotation_app/' + _key(os.getenv('FIREBASE_WORKSPACE_ID','default'))
        backend_dir = Path(__file__).resolve().parent.parent
        storage_dir = Path(os.getenv('LOCAL_STORAGE_DIR', '').strip() or 'local_storage')
        self.local_storage = (backend_dir / storage_dir).resolve()
        if self.bucket is None:
            self.local_storage.mkdir(parents=True, exist_ok=True)
    def col(self, name):
        return self.root.collection(name)
    def ref(self,name,ident):
        return self.col(name).document(_key(ident))
    def _validate_blob_path(self, path):
        if not isinstance(path, str) or not re.fullmatch(
            re.escape(self.prefix) + r'/[A-Za-z0-9_-]+/[0-9a-f]{64}', path
        ):
            raise PersistenceError('Invalid storage reference')
        return path
    def _local_blob_path(self, path):
        target = (self.local_storage / self._validate_blob_path(path)).resolve()
        if not target.is_relative_to(self.local_storage):
            raise PersistenceError('Invalid local storage path')
        return target
    def put_blob(self, group, data, mime):
        path = self._validate_blob_path(f'{self.prefix}/{group}/{hashlib.sha256(data).hexdigest()}')
        if self.bucket is not None:
            # Repeated content-addressed uploads within a worker need no new storage RPC.
            with self.cache_lock:
                if not self.cache.get('blob:'+path):
                    self.bucket.blob(path).upload_from_string(data, content_type=mime, timeout=60)
                    self.cache.put('blob:'+path, True)
            return path
        target = self._local_blob_path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Atomic publication prevents interrupted uploads from leaving partial files.
        if not target.is_file():
            temp_path = None
            try:
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
                    temp_path = Path(temp.name)
                    temp.write(data)
                    temp.flush()
                    os.fsync(temp.fileno())
                os.replace(temp_path, target)
            finally:
                if temp_path is not None:
                    temp_path.unlink(missing_ok=True)
        return 'local:' + path
    def get_blob(self, path):
        # Explicit local references continue to work if cloud storage is enabled later.
        if not isinstance(path, str):
            raise PersistenceError('Invalid storage reference')
        local = path.startswith('local:')
        key = self._validate_blob_path(path[6:] if local else path)
        if not local and self.bucket is not None:
            return self.bucket.blob(key).download_as_bytes(timeout=60)
        target = self._local_blob_path(key)
        if not target.is_file():
            raise PersistenceError('Stored file not found in local storage')
        return target.read_bytes()
    def pack(self,value):
        raw = _json(value)
        compressed = gzip.compress(raw, compresslevel=6, mtime=0)
        # Keep payloads inline when the smaller lossless representation fits.
        # Existing plain JSON and external blob references remain readable.
        if len(compressed) < len(raw) and len(compressed) <= 600_000:
            return {'gzip_json': compressed}
        if len(raw) <= 600_000:
            return {'json':raw.decode()}
        return {'blob':self.put_blob('payloads',raw,'application/json')}
    def unpack(self,data):
        if 'gzip_json' in data:
            return json.loads(gzip.decompress(data['gzip_json']))
        return json.loads(data['json'] if 'json' in data else self.get_blob(data['blob']))
    def get(self,name,ident):
        def read():
            snap = self.ref(name,ident).get(timeout=12, retry=None)
            return snap.to_dict() if snap.exists else None
        return self.guard.run(read)
    def entries(self,name):
        return self.guard.run(lambda: [s.to_dict() for s in self.col(name).stream(timeout=15,retry=None)])
    def write(self,name,ident,payload,**meta):
        self.guard.check()
        packed=self.pack(payload)
        record={'id':str(ident),**meta,**packed}
        self.guard.run(lambda: self.ref(name,ident).set(record,timeout=15,retry=None))
        self.invalidate_metrics(name)
        if name=='state': self.cache.remove('master:'+str(ident),disk=True)
    def invalidate_metrics(self, name):
        with self.cache_lock:
            # Workspace autosaves must not invalidate dashboard/training snapshots.
            if name in {'extractions','reviews','training_samples'}:
                self.cache.remove('counts')
            if name in {'extractions','reviews','training_samples','drawings','rates','revisions','quotations'}:
                self.cache.remove('stats')
            if name in {'quotations','actuals','approvals'}:
                self.cache.remove('premium:kpis')
            if name == 'learning_samples':
                for limit in (100, 200): self.cache.remove(f'learning:{limit}')
            if name == 'training_samples':
                self.cache.remove('weight-training:100')

    def cached_read(self, key, operation, ttl=120):
        # Only read-only derived views use this cache, not write baselines.
        with self.cache_lock:
            self.guard.check()
            cached = self.cache.get(key)
            if cached and time()-cached[0] < ttl:
                self.guard.hits += 1
                return cached[1]
            value = operation()
            self.cache.put(key,value)
            return value

    def _load_remote(self,name,default):
        if name in SINGLES:
            item=self.get('state',name)
            return self.unpack(item) if item else default
        if name not in LISTS: return default
        items=self.entries(name)
        if not items:
            return [] if self.get('state','present:'+name) else default
        if name=='rates':
            result=[self.unpack(x) for x in items]
            return sorted(result,key=lambda x:(x.get('category',''),x.get('name',''),x.get('grade','')))
        return [self.unpack(x) for x in sorted(items,key=lambda x:(x.get('position',0),x.get('created_at',''),x['id']))]
    def load(self,name,default,*,fresh=False):
        if name not in {'rates','settings','workbook_rate_import_v76'}:
            return self._load_remote(name,default)
        key='master:'+name
        with self.cache_lock:
            cached=self.cache.get(key,disk=True)
            if not fresh and cached and time()-cached[0]<self.ttl and self.guard.status()['circuit']!='open':
                self.guard.hits+=1
                return default if cached[1] is None else cached[1]
            try:
                # Do not cache a caller's arbitrary fallback as a cloud value.
                value=self._load_remote(name,None)
            except QuotaPaused:
                if not fresh and cached and cached[1] is not None and time()-cached[0]<=30*86400:
                    self.guard.stale_hits+=1
                    self.master_fallbacks[name]=cached[0]
                    return cached[1]
                raise
            self.master_fallbacks.pop(name,None)
            self.cache.put(key,value,disk=True)
            return default if value is None else value
    def save(self,name,data):
        if name in SINGLES:
            self.write('state',name,data)
            if name in {'settings','workbook_rate_import_v76'}:
                self.cache.put('master:'+name,data,disk=True)
                self.master_fallbacks.pop(name,None)
            return
        if name not in LISTS: raise ValueError('Unknown persistence store')
        if not isinstance(data,list): raise ValueError('Expected list')
        with LOCK,self.cache_lock:
            old={x['id']:x for x in self.entries(name)}
            if name=='rates':
                baseline=self.cache.get('master:rates',disk=True)
                current=sorted([self.unpack(x) for x in old.values()],key=lambda x:(x.get('category',''),x.get('name',''),x.get('grade','')))
                # A stale read must not turn a full-list replacement into deletion
                # of changes another client made. Force the user to refresh.
                if ((not baseline or baseline[1] is None) and current) or (baseline and baseline[1] is not None and baseline[1]!=current):
                    self.cache.remove('master:rates',disk=True)
                    raise PersistenceError('Rate Master changed in Firebase; refresh before saving.')
                self.cache.remove('master:rates',disk=True)
            incoming={}
            for pos,item in enumerate(data):
                if not isinstance(item,dict): raise ValueError('Invalid record')
                ident=str(item.get('id') or _key(_json(item)))
                if ident in incoming: raise ValueError('Duplicate record ID')
                incoming[ident]=item
                meta={'position':pos,'created_at':str(item.get('created_at','')),'file_hash':str(item.get('file_hash',''))}
                previous=old.get(ident)
                # Rates are ordered by category/name, not position, on read.
                if previous and (name=='rates' or previous.get('position')==pos) and self.unpack(previous)==item: continue
                self.write(name,ident,item,**meta)
            for ident in old.keys()-incoming.keys():
                self.guard.run(lambda ident=ident:self.ref(name,ident).delete(timeout=12,retry=None))
            self.write('state','present:'+name,True)
            self.invalidate_metrics(name)
            if name=='rates':
                self.cache.put('master:rates',sorted(data,key=lambda x:(x.get('category',''),x.get('name',''),x.get('grade',''))),disk=True)
                self.master_fallbacks.pop('rates',None)
    def mutate_rate(self, rate_id, transform, setting_field=None, defaults=None, write_setting=True):
        """A rate edit touches one compressed document, not the whole catalogue.
        Commercial formula prices and Settings are committed in the same transaction.
        """
        from google.cloud import firestore
        with LOCK, self.cache_lock:
            @firestore.transactional
            def change(transaction):
                ref = self.ref('rates', rate_id)
                snapshot = ref.get(transaction=transaction, timeout=12, retry=None)
                old_record = snapshot.to_dict() if snapshot.exists else None
                previous = self.unpack(old_record) if old_record else None
                item = transform(previous)
                settings = None
                if setting_field:
                    settings_ref = self.ref('state', 'settings')
                    snap = settings_ref.get(transaction=transaction, timeout=12, retry=None)
                    settings = {**(defaults or {}), **(self.unpack(snap.to_dict()) if snap.exists else {})}
                    if write_setting:
                        settings[setting_field] = item['price']
                    else:
                        item['price'] = settings[setting_field]
                packed = self.pack(item)
                meta = {key: old_record[key] for key in ('position','created_at','file_hash') if old_record and key in old_record}
                transaction.set(ref, {'id': rate_id, **meta, **packed})
                if settings is not None and write_setting:
                    transaction.set(settings_ref, {'id': 'settings', **self.pack(settings)})
                return previous, item, settings
            previous, item, settings = self.guard.run(lambda: change(self.db.transaction()))
            baseline = self.cache.get('master:rates', disk=True)
            if baseline and isinstance(baseline[1], list) and any(r.get('id') == rate_id and r == previous for r in baseline[1]):
                updated = [item if r.get('id') == rate_id else r for r in baseline[1]]
                self.cache.put('master:rates', sorted(updated, key=lambda r:(r.get('category',''),r.get('name',''),r.get('grade',''))), disk=True, stamp=baseline[0])
            else:
                self.cache.remove('master:rates', disk=True)
            if settings is not None:
                self.cache.put('master:settings', settings, disk=True)
                self.master_fallbacks.pop('settings', None)
            self.master_fallbacks.pop('rates', None)
            self.invalidate_metrics('rates')
            return item

    def mutate_quotations(self, ids, operation):
        from google.cloud import firestore
        self.guard.check()
        @firestore.transactional
        def update(transaction):
            previous = {}
            for ident in ids:
                snapshot = self.ref('quotations', ident).get(transaction=transaction, timeout=12, retry=None)
                if snapshot.exists:
                    previous[ident] = snapshot.to_dict()
            records, result = operation([self.unpack(row) for row in previous.values()])
            incoming = {row['id']: row for row in records}
            if len(incoming) != len(records):
                raise ValueError('Duplicate quotation ID')
            for ident, row in incoming.items():
                meta = {'id': ident, 'position': previous.get(ident, {}).get('position', 2147483647),
                        'created_at': str(row.get('created_at', '')), 'file_hash': str(row.get('file_hash', ''))}
                transaction.set(self.ref('quotations', ident), {**meta, **self.pack(row)})
            for ident in previous.keys() - incoming.keys():
                transaction.delete(self.ref('quotations', ident))
            return result
        result = self.guard.run(lambda: update(self.db.transaction()))
        self.invalidate_metrics('quotations')
        return result

    def delete_quotation_ids(self, ids):
        # Firestore batch delete is atomic and idempotent, even when an old
        # quotation references a missing local blob. No document reads needed.
        ids = list(dict.fromkeys(ids))
        if not ids:
            return []
        if len(ids) > 100:
            raise ValueError('Too many quotation IDs')
        def commit():
            batch = self.db.batch()
            for ident in ids:
                batch.delete(self.ref('quotations', ident))
            batch.commit(timeout=25, retry=None)
        self.guard.run(commit)
        self.invalidate_metrics('quotations')
        return ids

    def append(self,name,item):
        ident=str(item.get('id') or '')
        if not ident: raise ValueError('Record ID required')
        self.write(name,ident,item,created_at=str(item.get('created_at','')),file_hash=str(item.get('file_hash','')))
        drawing=item.get('drawing') or {}
        if drawing:
            drawing_id=item.get('file_hash') or drawing.get('drawing_no') or ident
            self.write('drawings',drawing_id,drawing)
    def latest(self,name,file_hash):
        if not file_hash: return None
        from google.cloud.firestore_v1.base_query import FieldFilter
        matches=self.guard.run(lambda:[s.to_dict() for s in self.col(name).where(filter=FieldFilter('file_hash','==',file_hash)).stream(timeout=12,retry=None)])
        return self.unpack(max(matches,key=lambda x:(x.get('created_at',''),x['id']))) if matches else None
    def counts(self):
        return self.cached_read('counts', self._counts_remote, 120)
    def _counts_remote(self):
        e=self.entries('extractions')
        result={'extractions':len(e),'reviews':len(self.entries('reviews')),'training_samples':len(self.entries('training_samples')),'unique_files':len({x.get('file_hash') for x in e if x.get('file_hash')})}
        return result
    def stats(self):
        return self.cached_read('stats', self._stats_remote, 120)
    def _stats_remote(self):
        result=self.counts()
        for name in ('drawings','rates','revisions'): result[name]=len(self.entries(name))
        quotes=self.load('quotations',[]); reviews=self.load('reviews',[])
        result['quotations']=len(quotes)
        result['quotation_items']=sum(len(x.get('items') or [x]) for x in quotes)
        result['cost_rows']=sum(len(i.get('rows') or []) for x in quotes for i in (x.get('items') or [x]))+sum(len(x.get('rows') or []) for x in reviews)
        return result
    @staticmethod
    def _draft_payload(payload):
        return {k:v for k,v in payload.items() if k!='savedAt'}
    def session(self,ident,name,payload,stamp):
        with LOCK:
            old=self.get('workspace_sessions',ident)
            old=self.unpack(old) if old else {}
            final_name=name or old.get('name','Quotation Dataset')
            if old and old.get('name')==final_name and self._draft_payload(old.get('payload') or {})==self._draft_payload(payload):
                self._remember_upload_session(ident)
                return {'status':'saved','id':ident,'updated_at':old.get('updated_at',stamp)}
            self.write('workspace_sessions',ident,{'id':ident,'name':final_name,'created_at':old.get('created_at',stamp),'updated_at':stamp,'payload':payload})
            self._remember_upload_session(ident)
        return {'status':'saved','id':ident,'updated_at':stamp}
    def _remember_upload_session(self, ident):
        self._upload_sessions[ident] = time() + 30
        if len(self._upload_sessions) > 256:
            self._upload_sessions.pop(next(iter(self._upload_sessions)))
    def ensure_session(self, ident, stamp):
        from google.api_core.exceptions import AlreadyExists
        ref = self.ref('workspace_sessions', ident)
        payload = {'id':ident,'name':'Quotation Dataset','created_at':stamp,'updated_at':stamp,'payload':{}}
        try:
            self.guard.run(lambda:ref.create({'id':str(ident), **self.pack(payload)}, timeout=12,retry=None))
        except AlreadyExists:
            pass
    def file(self,session_id,file_id,filename,mime_type,role,size_bytes,file_hash,content,stamp):
        ident=session_id+':'+file_id
        result={'id':file_id,'filename':filename,'role':role,'size_bytes':size_bytes,'file_hash':file_hash}
        with LOCK:
            # Reuse recently confirmed sessions across files in the same upload.
            if self._upload_sessions.get(session_id, 0) <= time():
                if not self.get('workspace_sessions',session_id):
                    self.ensure_session(session_id,stamp)
                self._remember_upload_session(session_id)
            existing=self.get('workspace_files',ident)
            if existing:
                saved=self.unpack(existing) if any(k in existing for k in ('json','gzip_json','blob')) else existing
                if all(saved.get(k)==v for k,v in result.items()) and saved.get('mime_type')==mime_type:
                    # Render local storage can disappear on restart. Re-upload
                    # supplied bytes rather than acknowledge a missing source.
                    path = saved.get('content_path', '')
                    if path and (not path.startswith('local:') or self._local_blob_path(path[6:]).is_file()):
                        return {'status':'uploaded',**result}
            path=self.put_blob('drawings',content,mime_type)
            self.write('workspace_files',ident,{**result,'mime_type':mime_type,'content_path':path,'created_at':stamp},session_id=session_id)
        return {'status':'uploaded',**result}
    def files(self,ident):
        from google.cloud.firestore_v1.base_query import FieldFilter
        return self.guard.run(lambda:[s.to_dict() for s in self.col('workspace_files').where(filter=FieldFilter('session_id','==',ident)).stream(timeout=15,retry=None)])
    def get_session(self,ident):
        item=self.get('workspace_sessions',ident)
        if not item: return None
        result=self.unpack(item)
        result['files']=[{k:v for k,v in self.unpack(x).items() if k not in ('content_path','created_at')} for x in self.files(ident)]
        return result
    def get_file(self,session_id,file_id):
        item=self.get('workspace_files',session_id+':'+file_id)
        if not item: return None
        f=self.unpack(item)
        return {'filename':f['filename'],'mime_type':f['mime_type'],'content':self.get_blob(f['content_path'])}
    def delete_session(self,ident):
        with LOCK:
            self._upload_sessions.pop(ident, None)
            for item in self.files(ident): self.guard.run(lambda item=item:self.ref('workspace_files',item['id']).delete(timeout=12,retry=None))
            self.guard.run(lambda:self.ref('workspace_sessions',ident).delete(timeout=12,retry=None))
        # Shared content-addressed blobs intentionally retained for audit/backup.
    def training(self,item,content):
        digest=str(item.get('file_hash') or '')
        if not digest: raise ValueError('Training sample file_hash required')
        path=self.put_blob('training',content,item.get('content_type') or 'application/octet-stream')
        self.write('training_samples',digest,{'sample':item,'path':path},created_at=str(item.get('created_at','')))
        return item,len(self.entries('training_samples'))
    def export_training(self):
        out=[]
        for record in self.entries('training_samples'):
            data=self.unpack(record); item=data['sample']; out.append((item,self.get_blob(data['path']),item.get('filename','drawing')))
        return sorted(out,key=lambda x:x[0].get('created_at',''))
    def ping(self,force=False):
        with self.cache_lock:
            if self.guard.status()['circuit']=='open': return False
            cached=self.cache.get('health')
            if not force and cached and time()-cached[0]<60: return cached[1]
            try: self.guard.run(lambda:self.root.get(timeout=8,retry=None)); connected=True
            except Exception: connected=False
            self.cache.put('health',connected)
            return connected
    def quota_status(self):
        return {**self.guard.status(),'cache_ttl_seconds':self.ttl,'stale_master':dict(self.master_fallbacks),'disk_cache_enabled':self.cache.path is not None}
    def init(self,data_dir):
        # Explicit import only; never seed private historical data automatically.
        self.guard.run(lambda:self.root.get(timeout=12,retry=None))
        self.cache.put('health',True)
        return {'database':'connected','legacy_migration':{'migrated':[],'skipped':[]}}

@lru_cache(maxsize=1)
def repository():
    return Repository(*clients())
