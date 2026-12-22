import logging
import pytest
from app.yu28 import YU28Error
from app.yu28_openapi import RainClient
from webapp.tests.samples import KEY


def test_transport_diagnostic_is_safe_and_timeout_does_not_burst_retry(caplog):
    class Connection:
        closed=False
        count=0
        def request(self,*args,**kwargs):self.count+=1
        def getresponse(self):raise TimeoutError('request secret '+KEY)
        def close(self):self.closed=True
    c=Connection()
    client=RainClient(KEY,connection_factory=lambda *a,**kw:c)
    with caplog.at_level(logging.WARNING),pytest.raises(YU28Error):
        client._request_json('https://yu28.top/api/kj.json?nbr=1')
    assert c.closed and c.count==1
    assert 'endpoint=kj phase=headers type=TimeoutError' in caplog.text
    assert KEY not in caplog.text and 'request secret' not in caplog.text
    client.close()
