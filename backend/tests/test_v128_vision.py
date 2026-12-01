import io
from PIL import Image
from app.extraction.openai_tiles import detail_parts
from app.extraction import openai_reader as reader, cloud_providers as cloud
from test_v124_openai import fixture_pdf, candidate, response, config


def test_pdf_overlapping_crops_complete_and_page_labels():
    parts=detail_parts(fixture_pdf(),'drawing.pdf',2)
    assert len(parts)==16
    assert 'page 1' in parts[0]['text'] and 'page 2' in parts[8]['text']
    assert all(p['detail']=='high' for p in parts[1::2])
    assert detail_parts(fixture_pdf(),'drawing.pdf',2,1)==[]


def test_image_crops_and_small_image():
    def image(w,h):
        buf=io.BytesIO(); Image.new('RGB',(w,h),'white').save(buf,format='PNG'); return buf.getvalue()
    assert len(detail_parts(image(2400,1600),'drawing.png',1))==8
    assert detail_parts(image(500,400),'drawing.png',1)==[]


def test_original_and_crops_sent_together(config,monkeypatch):
    def post(url,body,*args):
        items=body['input'][1]['content']
        assert items[0]['type']=='input_file'
        assert sum(p['type']=='input_image' for p in items)==8
        assert 'never count repeated features twice' in body['input'][0]['content']
        return response(candidate())
    monkeypatch.setattr(cloud,'post_json',post)
    result,warning=reader.extract(fixture_pdf(),'drawing.pdf')
    assert not warning and result['provider_detail_crops']==8


def test_crop_budget_preserves_original(config,monkeypatch):
    monkeypatch.setenv('OPENAI_DETAIL_MAX_PAGES','0')
    def post(url,body,*args):
        assert len(body['input'][1]['content'])==2
        return response(candidate())
    monkeypatch.setattr(cloud,'post_json',post)
    result,warning=reader.extract(fixture_pdf(),'drawing.pdf')
    assert not warning and result['provider_detail_crops']==0
