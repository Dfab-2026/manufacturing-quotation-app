"""No external storage or paid services: verify actual history routes with isolated store."""
from copy import deepcopy
import pytest
from fastapi.testclient import TestClient
from app import main
from test_v95_quotation_parity import QUOTE

@pytest.fixture
def client(monkeypatch):
    records=[]
    monkeypatch.setattr(main,'load',lambda name,default:deepcopy(records) if name=='quotations' else default)
    def mutate(ids, operation):
        replacements,result=operation(deepcopy([r for r in records if r['id'] in ids]))
        records[:]=[r for r in records if r['id'] not in ids]+deepcopy(replacements)
        return result
    monkeypatch.setattr(main,'mutate_quotations',mutate)
    def delete_ids(ids):
        records[:]=[r for r in records if r['id'] not in ids]
        return ids
    monkeypatch.setattr(main,'delete_quotation_ids',delete_ids)
    return TestClient(main.app)

def test_end_updates_same_draft_and_history_actions(client):
    first=client.post('/api/quotations',json={**QUOTE,'status':'Draft'}).json()
    renamed=client.put(f"/api/quotations/{first['id']}/rename",json={'name':'Renamed'}).json()
    payload={**QUOTE,'status':'Draft / Ended','draft_id':first['id'],'drawing':{**QUOTE['drawing'],'quantity':7}}
    response=client.post('/api/quotations',json=payload)
    assert response.status_code==200,response.text
    ended=response.json();assert ended['id']==first['id'];assert ended['name']==renamed['name'];assert ended['drawing']['quantity']==7
    assert len(client.get('/api/quotations').json())==1
    assert client.delete(f"/api/quotations/{first['id']}").status_code==200
    assert client.get('/api/quotations').json()==[]

def test_completed_quotes_immutable(client):
    first=client.post('/api/quotations',json={**QUOTE,'status':'Completed'}).json()
    assert client.post('/api/quotations',json={**QUOTE,'draft_id':first['id'],'status':'Draft / Ended'}).status_code==409
    assert client.get('/api/quotations').json()==[first]

@pytest.mark.parametrize('mode,count',[('merge',1),('separate',2)])
def test_batch_archive_updates_without_duplicates(client,mode,count):
    item={key:QUOTE[key] for key in ('drawing','rows','summary')}
    body={'customer':'Buyer','mode':mode,'items':[item,item],'status':'Draft'}
    created=client.post('/api/quotations/batch',json=body).json();ids=[r['id'] for r in created['records']]
    assert len(ids)==count
    result=client.post('/api/quotations/batch',json={**body,'status':'Draft / Ended','draft_ids':ids})
    assert result.status_code==200,result.text
    assert [r['id'] for r in result.json()['records']]==ids
    assert len(client.get('/api/quotations').json())==count
    assert client.post('/api/quotations/batch',json={**body,'draft_ids':['bogus']}).status_code in (400,409)
