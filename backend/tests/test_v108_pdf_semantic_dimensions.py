import pymupdf as fitz

from app.extraction.product_regions import native_standalone_dimension_callouts
from app.main import _local_fastapi_engineering_extract


def _fixture_pdf():
    doc = fitz.open()
    page = doc.new_page(width=500, height=350)
    # Mechanical dimension baselines; arrowheads may be filled by real CAD
    # exporters, so the fallback only requires proximity to these baselines.
    page.draw_line((70, 70), (300, 70))
    page.insert_text((170, 62), "1014", fontsize=10)
    page.draw_line((350, 90), (350, 230))
    page.insert_text((360, 160), "84.5", fontsize=10)
    # Unrelated bare number: must never become geometry.
    page.insert_text((100, 300), "777", fontsize=9)
    # Administrative values must also remain excluded.
    page.insert_text((360, 300), "DRAWING NO: 16003", fontsize=8)
    page.insert_text((360, 315), "REVISION: R2.01", fontsize=8)
    data = doc.tobytes()
    doc.close()
    return data


def test_native_standalone_dimensions_require_vector_support():
    found = native_standalone_dimension_callouts(_fixture_pdf())
    values = {round(v, 3) for v, _ in found}
    assert 1014.0 in values
    assert 84.5 in values
    assert 777.0 not in values
    assert 16003.0 not in values


def test_pdf_engineering_extract_uses_supported_bare_callouts_without_ocr():
    raw, *_ = _local_fastapi_engineering_extract(_fixture_pdf(), "PID#16003 R2.01.pdf", False)
    values = {round(float(d.get("value_mm") or 0), 3) for d in raw.get("dimensions") or []}
    assert 1014.0 in values
    assert 84.5 in values
    assert 777.0 not in values


def test_pdf_oriented_callouts_map_provisional_axes_without_ocr():
    raw, *_ = _local_fastapi_engineering_extract(_fixture_pdf(), "PID#16003 R2.01.pdf", False)
    assert round(float(raw.get("length_mm") or 0), 3) == 1014.0
    assert round(float(raw.get("width_mm") or 0), 3) == 84.5
    labels={str(d.get("label")) for d in raw.get("dimensions") or []}
    assert "Horizontal Dimension" in labels
    assert "Vertical Dimension" in labels
