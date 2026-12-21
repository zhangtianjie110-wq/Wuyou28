from .test_website import site, login
from .samples import SampleClient


def test_trend_samples_authentication_order_and_validation(site):
    app, client = site
    assert client.get('/api/trends').status_code == 401
    login(client)
    assert client.get('/api/trends').json()['items'] == []
    rows = []
    for i in range(1010):
        value = i % 28
        digits = [min(9, value), min(9, max(0, value-9)), max(0, value-18)]
        rows.append(dict(nbr=str(900+i), result=value,
                         number='+'.join(map(str,digits))+'='+str(value),
                         combination=('大' if value>=14 else '小')+('双' if value%2==0 else '单'),
                         time='2026-11-08 22:00:00'))
    app.state.store.save_draws(rows)
    for limit in (20,50,100):
        response = client.get(f'/api/trends?limit={limit}')
        assert response.status_code == 200
        data = response.json()
        assert len(data['items']) == limit
        assert [row['nbr'] for row in data['items']] == [str(1909-i) for i in range(limit)]
        assert data['total'] == 1010
    for value in ('0','19','21','49','51','101','500','bad'):
        assert client.get('/api/trends?limit='+value).status_code == 422
    assert SampleClient.calls == []
