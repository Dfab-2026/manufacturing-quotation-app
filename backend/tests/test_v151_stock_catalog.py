from app.stock_catalog import stock_rows
from app import main

def test_stock_catalog_seed_preserves_approved_rate():
    stock=list(stock_rows())
    assert len(stock)>=579 and len({r[0] for r in stock})==len(stock)
    assert all(r[5]>0 and 'https://' in r[7] for r in stock)
    rows,changed=main._repair_default_rates([])
    row=next(r for r in rows if r['id']=='STOCK-SHEET-316-1000-500-2')
    assert row['price']==2880 and row['unit']=='sheet'
    row['price']=3000
    updated,_=main._repair_default_rates(rows)
    assert next(r for r in updated if r['id']==row['id'])['price']==3000

def test_stock_rate_apply_and_manual_override(monkeypatch):
    rate=next(r for r in main.default_rate_items() if r['id']=='STOCK-SHEET-316-1000-500-2')
    monkeypatch.setattr(main,'rate_by_id',lambda _:rate)
    row=main.Row(id='ai-material-stock',category='MATERIAL',item=f"{rate['name']} — {rate['grade']}",drawingQty='1 pc',costingQty=1/24,unit='sheet',rate=2400,cost=100,confidence='Estimated',rateId=rate['id'],stockUnitWeightKg=8)
    updated=main.apply_saved_rates(main.CostReq(rows=[row]))[0]
    assert updated.cost==120 and updated.unit=='sheet' and updated.stockUnitWeightKg==8
    row.rateSource='Manual Override';row.rate=2400;row.cost=100
    assert main.apply_saved_rates(main.CostReq(rows=[row]))[0].cost==100

def test_stock_api_persistence_and_waste_exclusion():
    from fastapi.testclient import TestClient
    from app.db import load_store
    with TestClient(main.app) as client:
        r=client.get('/api/rates');assert r.status_code==200
        stored=load_store('rates',[])
        ids={row['id'] for row in stored}
        assert {row[0] for row in stock_rows()}.issubset(ids)
        rate=next(x for x in r.json() if x['id']=='STOCK-SHEET-316-1000-500-2')
        row=dict(id='ai-material-stock',category='MATERIAL',item=f"{rate['name']} — {rate['grade']}",drawingQty='1 pc · 24 pc/sheet · 1 stock to buy',costingQty=1/24,unit='sheet',rate=rate['price'],cost=rate['price']/24,confidence='Estimated',rateId=rate['id'],stockUnitWeightKg=8,stockCapacity=24,stockOrderQty=1)
        r=client.post('/api/calculate',json={'rows':[row],'material_wastage_pct':10,'overhead_pct':0,'markup_pct':0})
        assert r.status_code==200 and r.json()['direct_cost']==round(rate['price']/24,2) and r.json()['material_wastage']==0
        r=client.post('/api/rates/apply',json={'rows':[row]});assert r.status_code==200
        assert r.json()[0]['stockCapacity']==24 and r.json()[0]['stockOrderQty']==1
