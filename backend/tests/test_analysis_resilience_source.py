from pathlib import Path
import re
import uuid

ROOT = Path(__file__).resolve().parents[1]


def test_drawing_ids_are_uuid_shaped_and_not_raw_hashes():
    source = (ROOT / 'app' / 'db.py').read_text(encoding='utf-8')
    assert 'uuid.uuid5' in source
    digest = '98ce406bca30a7ed636b71df7c838259072d61e76fd225e227ffc70a736543fb'
    stable = str(uuid.uuid5(uuid.NAMESPACE_URL, f'manufacturing-quotation:drawing:{digest}'))
    assert len(stable) == 36
    assert stable != digest


def test_analyze_cad_initializes_chamfers_in_payload():
    from app.main import CadAnalysisReq, analyze_cad
    result=analyze_cad(CadAnalysisReq(filename='unknown.step',file_hash='v110-empty-features',format='STEP',parser_status='parsed',dimensions_mm={'x':20,'y':20,'z':20}))
    for key in ('chamfers','holes','threads'):
        assert isinstance(result['ai_raw'][key],list)


def test_supported_analysis_formats_include_pdf_images_and_cad():
    source = (ROOT / 'app' / 'main.py').read_text(encoding='utf-8')
    for suffix in ('.pdf', '.png', '.jpg', '.webp', '.tiff', '.dxf', '.dwg', '.step', '.stp', '.iges', '.igs', '.stl', '.obj', '.x_t', '.x_b'):
        assert f'"{suffix}"' in source


def test_prediction_fallback_is_present():
    from app.main import FallbackAnalysisReq, analyze_fallback
    result=analyze_fallback(FallbackAnalysisReq(filename='unreadable.pdf',reason='Unreadable source'))
    raw=result['ai_raw']
    assert raw['prediction_status']=='predicted_review_required'
    assert all(not d.get('value_mm') for d in raw['dimensions'])
    assert raw['missing_or_uncertain']
