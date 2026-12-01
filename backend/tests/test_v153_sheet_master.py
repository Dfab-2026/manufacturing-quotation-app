import gzip, json
import pytest
from app.sheet_master import normalize_sheet
from app.firebase_store import Repository

def test_sheet_normalization_and_price_preservation():
    row={'id':'STOCK-SHEET-316-2500-1250-2','name':'Stock Sheet 2500x1250x2 mm (Full)','grade':'AISI 316','category':'MATERIAL','unit':'sheet','price':18000}
    result=normalize_sheet(row)
    assert result['sheet_weight_kg']==50 and result['price']==18000
    assert normalize_sheet(result)==result
    edited=normalize_sheet({**result,'length_mm':1250,'sheet_size':'Half','price':9000})
    assert edited['sheet_weight_kg']==25 and edited['id']==row['id']
    assert edited['name']=='Stock Sheet 1250x1250x2 mm (Half)'
    with pytest.raises(ValueError): normalize_sheet({**result,'thickness_mm':0})

def test_custom_sheet_local_database_roundtrip(tmp_path):
    from app.db import save_store,load_store,init_database
    init_database()
    old=load_store('rates',[])
    row=normalize_sheet({'id':'TEST-CUSTOM-SHEET-153','category':'MATERIAL','name':'Custom','grade':'TEST ALLOY','unit':'sheet','price':1234,'length_mm':900,'width_mm':300,'thickness_mm':2,'density_kg_m3':6000,'sheet_size':'Custom'})
    try:
        save_store('rates',old+[row])
        stored=next(x for x in load_store('rates',[]) if x['id']==row['id'])
        assert stored['density_kg_m3']==6000 and stored['sheet_weight_kg']==3.24
        assert stored['length_mm']==900 and stored['price']==1234
    finally: save_store('rates',old)

def test_compressed_and_legacy_payload():
    repo=object.__new__(Repository)
    row={'id':'sheet','price':100,'notes':'test'*100}
    raw=json.dumps(row).encode()
    assert repo.unpack({'gzip_json':gzip.compress(raw)})==row
    assert repo.unpack({'json':raw.decode()})==row

def test_sheet_api_add_edit_reload_and_delete():
    from fastapi.testclient import TestClient
    from app import main
    from app.db import load_store
    with TestClient(main.app) as client:
        before=client.get('/api/rates').json()
        original=next(x for x in before if x['id']=='STOCK-SHEET-316-2500-1250-2')
        assert original['sheet_weight_kg']==50
        payload={'category':'MATERIAL','name':'Sheet','grade':'CUSTOM TEST ALLOY','unit':'sheet','price':4321,'length_mm':1200,'width_mm':600,'thickness_mm':2,'density_kg_m3':6500,'sheet_size':'Custom','notes':'Test supplier price'}
        result=client.post('/api/rates',json=payload)
        assert result.status_code==200,result.text
        row=result.json(); rid=row['id']
        try:
            result=client.put(f'/api/rates/{rid}',json={**row,'length_mm':600,'price':2000})
            assert result.status_code==200,result.text
            stored=next(x for x in load_store('rates',[]) if x['id']==rid)
            assert stored['length_mm']==600 and stored['sheet_weight_kg']==4.68 and stored['price']==2000
            refreshed=client.get('/api/rates').json()
            assert next(x for x in refreshed if x['id']==rid)['sheet_weight_kg']==4.68
            assert next(x for x in refreshed if x['id']==original['id'])==original
            assert client.put(f'/api/rates/{rid}',json={**row,'thickness_mm':0}).status_code==422
        finally:
            assert client.delete(f'/api/rates/{rid}').status_code==200
        assert not any(x['id']==rid for x in load_store('rates',[]))
