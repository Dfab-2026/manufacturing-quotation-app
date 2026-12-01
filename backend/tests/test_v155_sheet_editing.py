from fastapi.testclient import TestClient
from app import main


def test_sheet_save_without_source_and_builtin_edit_survives_reload():
    with TestClient(main.app) as client:
        initial=client.get('/api/rates').json()
        original=next(r for r in initial if r['id']=='STOCK-SHEET-316-2500-1250-2')
        untouched=next(r for r in initial if r['id']!=original['id'])
        payload={'category':'MATERIAL','name':'Stock Sheet','grade':'TEST CUSTOM ALLOY','unit':'sheet','price':18000,'length_mm':2500,'width_mm':1250,'thickness_mm':2,'density_kg_m3':8000,'sheet_size':'Full'}
        response=client.post('/api/rates',json=payload)
        assert response.status_code==200,response.text
        custom=response.json()
        try:
            changed={**original,'length_mm':2000,'width_mm':1000,'thickness_mm':3,'density_kg_m3':7900,'price':18960,'active':False}
            response=client.put('/api/rates/'+original['id'],json=changed)
            assert response.status_code==200,response.text
            response=client.put('/api/rates/'+custom['id'],json={**custom,'price':20000,'notes':''})
            assert response.status_code==200,response.text
            rows={r['id']:r for r in client.get('/api/rates').json()}
            stored=rows[original['id']]
            assert stored['sheet_weight_kg']==47.4 and stored['price']==18960
            assert stored['length_mm']==2000 and stored['width_mm']==1000 and stored['thickness_mm']==3
            assert stored['density_kg_m3']==7900 and stored['active'] is False
            assert stored['notes']==original['notes'] and stored['sheet_reference']==original['sheet_reference']
            assert rows[custom['id']]['price']==20000
            assert rows[untouched['id']]==untouched
        finally:
            assert client.put('/api/rates/'+original['id'],json=original).status_code==200
            assert client.delete('/api/rates/'+custom['id']).status_code==200
