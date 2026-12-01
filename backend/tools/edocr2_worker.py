"""Isolated eDOCr2 adapter; invoke with its own Python 3.11 environment.
Based on the public javvi51/edocr2 test_drawing.py API. No cloud LLM calls.
"""
import argparse
import json
import os
from pathlib import Path


def read_page(image, models, language):
    import cv2
    from edocr2 import tools
    from edocr2.keras_ocr.recognition import Recognizer
    from edocr2.keras_ocr.detection import Detector
    dim = str(models / 'recognizer_dimensions_2.keras')
    gdt = str(models / 'recognizer_gdts.keras')
    for file in (dim, gdt):
        if not Path(file).is_file():
            raise FileNotFoundError('Required eDOCr2 recognizer weights are missing')
    img = cv2.imread(str(image))
    if img is None:
        raise ValueError('Unable to read rendered page')
    _, frame, gdt_boxes, tables, dim_boxes = tools.layer_segm.segment_img(
        img, autoframe=True, frame_thres=.7, GDT_thres=.02, binary_thres=127)
    alphabet = tools.ocr_pipelines.read_alphabet(dim)
    dim_reader = Recognizer(alphabet=alphabet)
    dim_reader.model.load_weights(dim)
    detector = Detector()
    gdt_reader = None
    if gdt_boxes:
        gdt_reader = Recognizer(alphabet=tools.ocr_pipelines.read_alphabet(gdt))
        gdt_reader.model.load_weights(gdt)
    table_results, _, remaining = tools.ocr_pipelines.ocr_tables(tables, img.copy(), language)
    if gdt_boxes:
        gdt_results, _, remaining = tools.ocr_pipelines.ocr_gdt(remaining, gdt_boxes, gdt_reader)
    else:
        gdt_results = []
    if frame:
        remaining = remaining[frame.y:frame.y + frame.h, frame.x:frame.x + frame.w]
    dimensions, other, _, tess = tools.ocr_pipelines.ocr_dimensions(
        remaining, detector, dim_reader, alphabet, frame, dim_boxes,
        cluster_thres=20, max_img_size=1048, language=language, backg_save=False)
    # Preserve upstream coordinates and labels; their coordinate frame is not
    # assumed to match the original PDF. Do not auto-confirm stock values.
    return {'tables': table_results, 'gdt': gdt_results, 'dimensions': dimensions,
            'other': other, 'tesseract_dimensions': tess,
            'frame': None if not frame else {k:int(getattr(frame,k)) for k in ('x','y','w','h')}}


def serial(value):
    if hasattr(value, 'tolist'):
        return value.tolist()
    if hasattr(value, 'item'):
        return value.item()
    if hasattr(value, '__dict__'):
        return vars(value)
    raise TypeError('Unsupported OCR result type: '+type(value).__name__)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--models', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--language', default='eng')
    p.add_argument('images', nargs='+', type=Path)
    a = p.parse_args()
    os.environ.setdefault('CUDA_VISIBLE_DEVICES', '-1')
    os.environ.setdefault('TF_NUM_INTEROP_THREADS', '2')
    os.environ.setdefault('TF_NUM_INTRAOP_THREADS', '2')
    pages=[]
    for i, path in enumerate(a.images, 1):
        try:
            pages.append({'page':i,'status':'review_required',**read_page(path,a.models,a.language)})
        except Exception as exc:
            pages.append({'page':i,'status':'failed','error':type(exc).__name__})
    a.output.write_text(json.dumps({'pages':pages},default=serial,ensure_ascii=False,allow_nan=False),encoding='utf-8')

if __name__=='__main__':
    main()
