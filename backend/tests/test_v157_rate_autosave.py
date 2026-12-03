from fastapi.testclient import TestClient
from app import main
from app.db import load_store

def test_patch_each_category_and_preserve_zero_on_reload():
    with TestClient(main.app) as client:
        rates=client.get('/api/rates').json()
        for category in ('MATERIAL','PROCESS','LABOUR','OTHER'):
            item=next(r for r in rates if r['category']==category and r['unit']!='sheet' and (category!='MATERIAL' or r['grade']))
            rid=item['id']; url=f'/api/rates/{rid}'
            try:
                response=client.patch(url,json={'price':0,'notes':'','critical_score':77,'active':False})
                assert response.status_code==200,response.text
                saved=next(r for r in client.get('/api/rates').json() if r['id']==rid)
                assert saved['price']==0 and saved['notes']=='' and saved['critical_score']==77 and not saved['active']
                assert saved['name']==item['name'] and saved['unit']==item['unit']
                assert next(r for r in load_store('rates',[]) if r['id']==rid)['user_edited']
                assert client.patch(url,json={'price':-1}).status_code==422
                assert client.patch(url,json={'id':'wrong'}).status_code==422
            finally: assert client.put(url,json=item).status_code==200

def test_linked_stock_quote_rate_updates_exact_master_without_losing_dimensions():
    with TestClient(main.app) as client:
        rates=client.get('/api/rates').json()
        original=next(r for r in rates if r['id']=='STOCK-SHEET-316-2500-1250-2')
        other=next(r for r in rates if r['id']=='STOCK-SHEET-316-1000-500-2')
        row={'id':'ai-material-stock','category':'MATERIAL','item':original['name']+' — '+original['grade'],'drawingQty':'2 pc','costingQty':0.1,'unit':'sheet','rate':20000,'cost':2000,'confidence':'Estimated','rateId':original['id'],'stockUnitWeightKg':50,'stockCapacity':20,'stockOrderQty':2}
        try:
            res=client.post('/api/rates/sync-row',json={'row':row,'material_family':'Stainless Steel','material_grade':'316'})
            assert res.status_code==200,res.text
            saved=res.json()['rate']; assert saved['id']==original['id'] and saved['price']==20000
            for k in ('length_mm','width_mm','thickness_mm','density_kg_m3','sheet_weight_kg','grade','unit','sheet_size'): assert saved[k]==original[k]
            assert res.json()['row']['cost']==2000
            refreshed=client.get('/api/rates').json();assert next(r for r in refreshed if r['id']==other['id'])==other
            assert client.post('/api/rates/sync-row',json={'row':{**row,'unit':'kg'}}).status_code==409
            assert client.patch('/api/rates/'+original['id'],json={'length_mm':2000,'price':19000}).json()['sheet_weight_kg']==40
            assert client.patch('/api/rates/'+original['id'],json={'thickness_mm':0}).status_code==422
        finally: assert client.put('/api/rates/'+original['id'],json=original).status_code==200

def test_commercial_rate_and_settings_share_value_and_metadata_does_not_reset_it():
    with TestClient(main.app) as client:
        old=client.get('/api/settings').json(); url='/api/rates/COMM-OH'; original=next(r for r in client.get('/api/rates').json() if r['id']=='COMM-OH')
        try:
            assert client.put('/api/settings',json={**old,'overhead_pct':17}).status_code==200
            res=client.patch(url,json={'notes':'approved overhead'});assert res.status_code==200,res.text
            assert res.json()['price']==17 and client.get('/api/settings').json()['overhead_pct']==17
            assert client.patch(url,json={'price':23.5}).status_code==200
            assert client.get('/api/settings').json()['overhead_pct']==23.5
            assert next(r for r in client.get('/api/rates').json() if r['id']=='COMM-OH')['price']==23.5
            assert client.patch(url,json={'unit':'kg'}).status_code==422
        finally:
            assert client.put(url,json=original).status_code==200
            assert client.put('/api/settings',json=old).status_code==200

def test_unlinked_rate_created_once_and_duplicate_unit_not_overwritten():
    with TestClient(main.app) as client:
        row={'id':'manual-test','category':'OTHER','item':'V157 TEST SPECIAL ITEM','drawingQty':'2','costingQty':2,'unit':'each','rate':18,'cost':36,'confidence':'Exact'}
        result=client.post('/api/rates/sync-row',json={'row':row});assert result.status_code==200,result.text
        rid=result.json()['rate']['id']
        try:
            result=client.post('/api/rates/sync-row',json={'row':{**row,'rate':20}});assert result.status_code==200,result.text
            assert result.json()['rate']['id']==rid and result.json()['row']['cost']==40
            assert len([r for r in client.get('/api/rates').json() if r['name']==row['item']])==1
        finally: assert client.delete('/api/rates/'+rid).status_code==200
