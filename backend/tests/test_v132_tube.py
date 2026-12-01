import os
from pathlib import Path
import pytest
from app.extraction.tube_recovery import extract, apply, local_weight_ocr

def test_actual_drawing():
    path=os.environ.get('V132_TEST_DRAWING')
    if not path: pytest.skip('Set V132_TEST_DRAWING to authorized PID 15996 PDF')
    r=extract(Path(path).read_bytes(),local_weight_ocr)
    assert r['overall']==1493 and r['tube']==1450 and r['od']==101.6
    assert r['weight']==7.67 and r['material']=='AISI 316' and r['pid']=='15996' and r['revision']=='2.01'
    d=apply({'thickness_mm':100,'inside_diameter_mm':50,'dimensions':[{'label':'ID','value_mm':50}]},r)
    assert d['thickness_mm'] == 2 and d['inside_diameter_mm'] == 97.6
    assert not any(x['label']=='ID' for x in d['dimensions'])
    assert d['purchased_callouts'][0]['quantity']==2
    assert d['assembly_weight_includes_purchased_parts']
    assert {'Pickling','Passivation','Butt welding'} <= {x['process'] for x in d['manufacturing_processes']}

def test_unrelated_pdf():
    import pymupdf
    with pymupdf.open() as doc:
        p=doc.new_page();p.insert_text((50,50),'Tube OD 50 mm')
        assert extract(doc.tobytes()) is None
