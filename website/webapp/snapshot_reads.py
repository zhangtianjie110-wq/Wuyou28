"""Bounded memoization of validation facts from a freshly pinned SQLite snapshot."""
from collections import OrderedDict
import sqlite3
import threading


class SnapshotReads:
    def __init__(self,store,limit=128):
        self.store=store;self.limit=limit
        self.lock=threading.RLock();self.observer=None;self.identity=None
        self.generation=0;self.cache=OrderedDict();self.closed=False

    def pin(self,db):
        """Must be the first read after BEGIN, never use on an older snapshot.

        A real schema-table read pins the caller's database snapshot between
        observer samples. A racing commit disables reuse for this transaction.
        Tokens belong to one observer connection, including after file replacement.
        """
        with self.lock:
            if self.closed:raise RuntimeError('Snapshot reader is closed')
            path=self.store.path.resolve();stat=path.stat()
            identity=(str(path),stat.st_dev,stat.st_ino)
            if self.identity!=identity:
                if self.observer is not None:self.observer.close()
                self.observer=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,
                    check_same_thread=False,isolation_level=None)
                self.observer.execute('PRAGMA query_only=ON')
                self.identity=identity;self.generation+=1;self.cache.clear()
            before=self.observer.execute('PRAGMA data_version').fetchone()[0]
            db.execute('SELECT rootpage FROM sqlite_schema LIMIT 1').fetchone()
            after=self.observer.execute('PRAGMA data_version').fetchone()[0]
            return (self.generation,before) if before==after else None

    def read(self,token,key,compute):
        # Values are immutable validation facts. Expensive computations run
        # outside the observer lock so unrelated conditions can still progress.
        # Account payloads and dynamic freshness information never belong here.
        if token is None:return compute()
        with self.lock:
            if self.closed:raise RuntimeError('Snapshot reader is closed')
            cache_key=(token,key)
            if cache_key in self.cache:
                self.cache.move_to_end(cache_key)
                return self.cache[cache_key]
        value=compute()
        with self.lock:
            if self.closed:raise RuntimeError('Snapshot reader is closed')
            self.cache[cache_key]=value
            self.cache.move_to_end(cache_key)
            while len(self.cache)>self.limit:self.cache.popitem(last=False)
        return value

    def close(self):
        with self.lock:
            self.closed=True
            if self.observer is not None:self.observer.close()
            self.observer=None;self.identity=None;self.cache.clear()
