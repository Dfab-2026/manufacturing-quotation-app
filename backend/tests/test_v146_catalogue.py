from app.standard_catalog import catalog_rows
from app import main

def test_catalogue_seed_and_persistence(monkeypatch):
    rows=list(catalog_rows()); ids={r[0] for r in rows}
    assert len(ids)==len(rows) and len(rows)>=70
    assert all(r[4]=='piece' and r[5]>0 and 'https://' in r[6] for r in rows)
    state=[]
    monkeypatch.setattr(main,'PERSISTENCE_BACKEND','firebase')
    monkeypatch.setattr(main,'load_store',lambda name,default: state.copy())
    def save(name,records):
        assert name=='rates';state[:]=records
    monkeypatch.setattr(main,'save_store',save)
    repaired,changed=main.ensure_default_rates();assert changed>0 and ids.issubset({r['id'] for r in state})
    row=next(r for r in state if r['id']=='STD-WEB-HB-304-M8-50');assert row['price']==28;row['price']=25
    repaired,changed=main.ensure_default_rates();assert next(r for r in repaired if r['id']==row['id'])['price']==25
