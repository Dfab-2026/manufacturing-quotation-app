from io import BytesIO
from zipfile import ZipFile
from fastapi.testclient import TestClient
from pypdf import PdfReader
from app.main import app
from test_v95_quotation_parity import QUOTE


def pdf_text(data):
    return ' '.join(page.extract_text() or '' for page in PdfReader(BytesIO(data)).pages)


def test_material_grade_and_prices_in_both_batch_exports():
    first = {k: QUOTE[k] for k in ('drawing','rows','summary')}
    second = {**first, 'drawing': {**first['drawing'], 'drawing_no':'P-2', 'material':'SS304 & finish'}, 'summary': {**first['summary'], 'selling_price': 4500}}
    client = TestClient(app)
    body = {'customer':'Test & Co', 'items':[first,second], 'mode':'merge'}
    response = client.post('/api/export/pdf-batch', json=body)
    assert response.status_code == 200, response.text
    text = pdf_text(response.content)
    for expected in ('Material','AISI 316','SS304 & finish','7,200.00','4,500.00','11,700.00'):
        assert expected in text, text
    response = client.post('/api/export/pdf-batch', json={**body,'mode':'separate'})
    assert response.status_code == 200, response.text
    with ZipFile(BytesIO(response.content)) as z:
        texts = [pdf_text(z.read(f)) for f in z.namelist()]
    assert 'AISI 316' in texts[0]
    assert 'SS304 & finish' in texts[1]
