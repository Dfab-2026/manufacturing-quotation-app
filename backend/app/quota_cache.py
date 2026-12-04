"""Private, bounded read-through cache and Firestore quota circuit breaker.
Never serves as a write authority. SQLite is optional; failures leave cloud semantics intact.
"""
from __future__ import annotations
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path
from threading import RLock
from copy import deepcopy
from contextlib import contextmanager, closing


def integer(name, default, minimum, maximum):
    try: return max(minimum, min(maximum, int(os.getenv(name, str(default)))))
    except ValueError: return default


class QuotaPaused(RuntimeError):
    def __init__(self, seconds):
        self.retry_after = max(1, int(seconds + .999))
        super().__init__('Firestore quota temporarily exhausted. Cloud changes are not saved; retry after cooldown.')


class QuotaGuard:
    def __init__(self):
        self.lock = RLock()
        self.until = 0.0
        self.failures = 0
        self.calls = self.blocked = self.quota_errors = self.hits = self.stale_hits = 0

    def check(self):
        with self.lock:
            remaining=self.until-time.monotonic()
            if remaining>0:
                self.blocked+=1
                raise QuotaPaused(remaining)

    def run(self, operation):
        # Serialize the actual remote call so concurrent requests do not stampede
        # the database after a quota error or during the first recovery probe.
        with self.lock:
            remaining = self.until - time.monotonic()
            if remaining > 0:
                self.blocked += 1
                raise QuotaPaused(remaining)
            self.calls += 1
            try:
                value = operation()
            except Exception as exc:
                # google.api_core ResourceExhausted maps gRPC RESOURCE_EXHAUSTED.
                if type(exc).__name__ in {'ResourceExhausted', 'TooManyRequests'} or getattr(exc, 'code', None) == 429:
                    self.failures += 1
                    self.quota_errors += 1
                    base = integer('FIREBASE_QUOTA_COOLDOWN_SECONDS', 60, 5, 3600)
                    delay = min(900, base * 2 ** min(self.failures - 1, 8))
                    self.until = time.monotonic() + delay
                    print(f'[FIREBASE QUOTA] Cloud requests paused for {delay}s; local drafts retained.')
                    raise QuotaPaused(delay) from exc
                raise
            self.failures = 0
            self.until = 0.0
            return value

    def status(self):
        with self.lock:
            return {'circuit': 'open' if self.until > time.monotonic() else 'ready',
                    'retry_after_seconds': max(0, int(self.until-time.monotonic()+.999)),
                    'remote_operations': self.calls, 'blocked_operations': self.blocked,
                    'quota_errors': self.quota_errors, 'cache_hits': self.hits,
                    'stale_cache_hits': self.stale_hits}


class PrivateCache:
    def __init__(self, namespace, directory=None, persistent=True):
        self.lock = RLock()
        self.memory = {}
        self.namespace = hashlib.sha256(namespace.encode()).hexdigest()
        self.path = None
        # Hosted ephemeral workers use memory only; do not pretend disk is durable.
        hosted = bool(os.getenv('VERCEL') or os.getenv('RENDER') or os.getenv('SERVERLESS') == '1')
        # Explicit opt-in only on a private mounted persistent volume.
        hosted_disk = bool(os.getenv('RENDER') and os.getenv('QUOTATION_CACHE_DIR') and os.getenv('QUOTATION_CACHE_PERSISTENT_DISK','').lower() == 'true')
        if persistent and (not hosted or hosted_disk):
            folder = Path(directory or os.getenv('QUOTATION_CACHE_DIR') or Path(__file__).resolve().parent.parent / 'quota_cache')
            try:
                folder.mkdir(parents=True, exist_ok=True, mode=0o700)
                self.path = folder / 'cache.sqlite3'
                with self._connect() as db:
                    db.execute('CREATE TABLE IF NOT EXISTS cache (namespace TEXT, key TEXT, stamp REAL, value TEXT, PRIMARY KEY(namespace,key))')
                if os.name != 'nt': self.path.chmod(0o600)
            except (OSError, sqlite3.Error): self.path = None

    @contextmanager
    def _connect(self):
        with closing(sqlite3.connect(self.path,timeout=3)) as db, db:
            yield db

    def get(self, key, disk=False):
        with self.lock:
            item = self.memory.get(key)
            if item is None and disk and self.path:
                try:
                    with self._connect() as db:
                        row = db.execute('SELECT stamp,value FROM cache WHERE namespace=? AND key=?',(self.namespace,key)).fetchone()
                    if row: item = (row[0],json.loads(row[1])); self.memory[key] = item
                except (sqlite3.Error, ValueError, OSError): pass
            return deepcopy(item)

    def put(self, key, value, disk=False, stamp=None):
        with self.lock:
            stamp = time.time() if stamp is None else stamp
            self.memory[key] = (stamp, deepcopy(value))
            while len(self.memory)>256: self.memory.pop(next(iter(self.memory)))
            if disk and self.path:
                try:
                    raw=json.dumps(value,ensure_ascii=False,allow_nan=False,default=str)
                    if len(raw)>4_000_000: return
                    with self._connect() as db:
                        db.execute('INSERT OR REPLACE INTO cache VALUES (?,?,?,?)',(self.namespace,key,stamp,raw))
                        db.execute('DELETE FROM cache WHERE namespace=? AND stamp<?',(self.namespace,stamp-30*86400))
                        db.execute('DELETE FROM cache WHERE namespace=? AND key IN (SELECT key FROM cache WHERE namespace=? ORDER BY stamp DESC LIMIT -1 OFFSET 128)',(self.namespace,self.namespace))
                except (sqlite3.Error, ValueError, OSError): pass

    def remove(self, key, disk=False):
        with self.lock:
            self.memory.pop(key,None)
            if disk and self.path:
                try:
                    with self._connect() as db: db.execute('DELETE FROM cache WHERE namespace=? AND key=?',(self.namespace,key))
                except (sqlite3.Error,OSError): pass
