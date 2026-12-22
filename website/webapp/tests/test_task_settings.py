from .vip_support import grant_vip
from fastapi.testclient import TestClient
from webapp.store import WebStore
from .test_website import site, login
from .samples import PASSWORD, detail


def add_task(store):
    store.watch(detail(),min_rate=0,window=20)
    return store.create_task(store.watches()[0])






