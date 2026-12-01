from io import BytesIO
from zipfile import ZipFile
from fastapi.testclient import TestClient
from pypdf import PdfReader
from openpyxl import load_workbook
from app.main import app
from test_v95_quotation_parity import QUOTE

def text(data):
    return ' '.join(p.extract_text() or '' for p in PdfReader(BytesIO(data)).pages)

def test_reviewed_weight_in_all_exports():
    client=TestClient(app)
    first={**QUOTE,'drawing':{**QUOTE['drawing'],'weight_kg':7.67,'quantity':2}}
    second={**QUOTE,'drawing':{**QUOTE['drawing'],'drawing_no':'OTHER','weight_kg':4.5,'quantity':3}}
    r=client.post('/api/export/pdf',json=first);assert r.status_code==200,r.text
    assert '7.670 kg' in text(r.content) and '15.340 kg' in text(r.content)
    for mode in ('merge','separate'):
        r=client.post('/api/export/pdf-batch',json={'customer':'Test','items':[first,second],'mode':mode});assert r.status_code==200,r.text
        if mode=='merge': result=text(r.content)
        else:
            with ZipFile(BytesIO(r.content)) as z: result=' '.join(text(z.read(n)) for n in z.namelist())
        for weight in ('7.670 kg','15.340 kg','4.500 kg','13.500 kg'): assert weight in result,result
    r=client.post('/api/export/excel',json=first);assert r.status_code==200,r.text
    ws=load_workbook(BytesIO(r.content)).active
    assert ws['B8'].value==7.67 and ws['B10'].value==15.34

def test_unknown_weight_not_printed_as_zero():
    client=TestClient(app)
    q={**QUOTE,'drawing':{**QUOTE['drawing'],'weight_kg':0}}
    r=client.post('/api/export/pdf',json=q);assert r.status_code==200
    assert 'Not available' in text(r.content)
