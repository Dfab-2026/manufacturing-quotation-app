"""Bounded supplemental detail crops. The complete original remains the primary input."""
import base64
import io
from pathlib import Path

MAX_INLINE = 8_000_000
MAX_SIDE = 1800


def detail_parts(content, filename, page_count, max_pages=3):
    """Return complete overlapping quadrant coverage or no crops, never partial coverage."""
    from PIL import Image, ImageOps
    if page_count > max_pages or max_pages == 0:
        return []
    parts = []
    total = 0

    def add(image, page, region):
        nonlocal total
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        buf = io.BytesIO()
        image.save(buf, format='PNG')
        encoded = base64.b64encode(buf.getvalue()).decode('ascii')
        total += len(encoded)
        if total > MAX_INLINE:
            return False
        parts.extend([{'type':'input_text','text':f'Enlarged crop of original page {page}, {region}. Same drawing, not an additional component. Cite original page {page}.'},
                      {'type':'input_image','image_url':'data:image/png;base64,'+encoded,'detail':'high'}])
        return True

    def quadrants(w, h):
        return [('upper left',0,0,.58*w,.58*h),('upper right',.42*w,0,w,.58*h),('lower left',0,.42*h,.58*w,h),('lower right',.42*w,.42*h,w,h)]

    if Path(filename).suffix.lower() == '.pdf':
        import pymupdf as fitz
        with fitz.open(stream=content,filetype='pdf') as doc:
            for i,page in enumerate(doc,1):
                rect=page.rect
                if max(rect.width,rect.height)<200: continue
                for name,x0,y0,x1,y1 in quadrants(rect.width,rect.height):
                    clip=fitz.Rect(x0+rect.x0,y0+rect.y0,x1+rect.x0,y1+rect.y0)
                    scale=min(300/72,MAX_SIDE/max(clip.width,clip.height))
                    pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),clip=clip,colorspace=fitz.csRGB,alpha=False)
                    if not add(Image.frombytes('RGB',(pix.width,pix.height),pix.samples),i,name): return []
    else:
        with Image.open(io.BytesIO(content)) as original:
            image=ImageOps.exif_transpose(original).convert('RGB')
            if max(image.size)<=1800: return []
            for name,x0,y0,x1,y1 in quadrants(*image.size):
                if not add(image.crop((int(x0),int(y0),int(x1+.999),int(y1+.999))),1,name): return []
    return parts
