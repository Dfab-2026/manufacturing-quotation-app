"""Recover split CAD label/value rows without treating a nearby number as geometry.

Only exact labels, same-page adjacent values and explicit role/unit syntax are
accepted. No language model or remote call is needed. Keep original regions for
location/evidence; these rows supplement, rather than replace, native text.
"""
from __future__ import annotations
import math
import re
from .stock_roles import ROLES, measurements

_IDENTITY = {
    'DRAWING NO': r'(?:drawing|dwg)\s*(?:no\.?|number|id)',
    'REVISION': r'rev(?:ision)?\.?',
    'TITLE': r'(?:title|description|part name)',
    'MATERIAL': r'(?:material(?:\s+grade)?|matl\.?|grade)',
    'WEIGHT': r'(?:net\s+weight|unit\s+weight|finished\s+weight|weight|mass|wt\.?)',
}
_GEOMETRY = {
    'OVERALL LENGTH': r'overall length', 'OVERALL WIDTH': r'overall width',
    'OVERALL HEIGHT': r'overall height', 'THICKNESS': r'(?:sheet |plate |wall )?(?:thickness|thk\.?|gauge)',
    'OUTSIDE DIAMETER': r'(?:outside diameter|outer diameter|od)',
    'INSIDE DIAMETER': r'(?:inside diameter|inner diameter|id|bore diameter)',
}
_UNITS = r'mm(?:[²³23])?|cm(?:[²³23])?|m(?:[²³23])?|in(?:ch(?:es)?)?|kg\s*/\s*m|kg|g|lbs?|%'
_NUMBER = r'\d+(?:[.,]\d+)?'


def _label(text):
    text=' '.join(str(text or '').split()).rstrip(':=').strip()
    match=re.fullmatch(r'(.+?)\s*\(\s*('+_UNITS+r')\s*\)',text,re.I)
    return (match[1].strip(),match[2]) if match else (text,'')


def _valid_identity(kind, value, unit):
    if kind=='DRAWING NO':
        return bool(re.fullmatch(r'[A-Z0-9][A-Z0-9._/# -]{1,59}',value,re.I) and re.search(r'\d',value) and not re.fullmatch(r'(?:19|20)\d{2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{4}[-/]\d{1,2}[-/]\d{1,2}',value))
    if kind=='REVISION': return bool(re.fullmatch(r'[A-Z0-9][A-Z0-9.-]{0,9}',value,re.I) and not re.fullmatch(r'(?:19|20)\d{2}',value))
    if kind=='TITLE': return bool(3<=len(value)<=120 and re.search(r'[A-Z]{2}',value,re.I) and not re.match(r'(?:section|detail|view|scale)\b',value,re.I))
    if kind=='MATERIAL': return bool(re.fullmatch(r'(?:(?:SS|AISI|SUS)\s*[- ]?\d{3}L?|\d{3}L?\s*SS|(?:304|316)L?|(?:STAINLESS|MILD|CARBON)\s+STEEL(?:\s+[A-Z0-9 .-]+)?|(?:ALUMINIUM|ALUMINUM|AL)\s*[A-Z0-9 .-]*|(?:ASTM|EN|IS)\s*[A-Z0-9 .-]+|(?:COPPER|BRASS|BRONZE)(?:\s+[A-Z0-9 .-]+)?)',value,re.I))
    return bool(re.fullmatch(_NUMBER+r'\s*(?:kg|g|lbs?)',value,re.I))


def _valid_region(r):
    try:
        a,b,c,d=map(float,r['box'])
        return all(math.isfinite(x) for x in (a,b,c,d)) and 0<=a<c<=1.001 and 0<=b<d<=1.001 and float(r.get('score',1))>=.7
    except (TypeError,ValueError,KeyError): return False


def recover_split_fields(regions, product):
    """Return (metadata, geometry) synthetic label/value lines.

    Do not jump across an intervening cell. Conflicting same-row OCR readings
    are rejected. Geometry may only come from regions classified as product.
    """
    rows=[r for r in regions if _valid_region(r)][:4000]
    product_ids={id(r) for r in product}
    meta=[]; geometry=[]
    for row in rows:
        label,unit=_label(row.get('text'))
        kind=next((key for key,pattern in _IDENTITY.items() if re.fullmatch(pattern,label,re.I)),None)
        geom=next((key for key,pattern in _GEOMETRY.items() if re.fullmatch(pattern,label,re.I)),None)
        stock=next((key for key,pattern in ROLES.items() if re.fullmatch(pattern,label,re.I)),None)
        if not (kind or geom or stock): continue
        if not kind and id(row) not in product_ids: continue
        a,b,c,d=row['box']; h=d-b; mid=(b+d)/2
        matches=[]
        for candidate in rows:
            if candidate is row or candidate.get('page',0)!=row.get('page',0): continue
            x,y,x1,y1=candidate['box']
            # Same baseline / substantial vertical overlap. A value on the next
            # revision row or below a dimension is not an adjacent cell.
            if x<c-.002 or x-c>min(.24,max(.045,12*h)): continue
            if abs((y+y1)/2-mid)>max(.003,.65*h) or min(d,y1)-max(b,y)<.35*min(h,y1-y): continue
            matches.append((max(0,x-c),candidate))
        if not matches: continue
        matches.sort(key=lambda item:item[0]); distance=matches[0][0]
        nearby=[r for gap,r in matches if gap<=distance+.003]
        values={' '.join(str(r.get('text') or '').split()).strip() for r in nearby}
        if len(values)!=1: continue
        value=next(iter(values))
        if not value or (not kind and any(id(r) not in product_ids for r in nearby)): continue
        if unit and re.fullmatch(_NUMBER,value): value+=' '+unit
        if kind:
            if _valid_identity(kind,value,unit): meta.append(f'{kind}: {value}')
        elif stock:
            line=f'{label}: {value}'
            if stock=='section_profile':
                if re.fullmatch(r'[A-Z0-9][A-Z0-9 ×x./-]{0,100}',value,re.I): geometry.append(line)
            elif measurements(line,stock): geometry.append(line)
        elif geom and re.fullmatch(r'[Øø⌀∅]?\s*'+_NUMBER+r'\s*(?:mm|cm|m|in|inch(?:es)?)?',value,re.I):
            geometry.append(f'{geom}: {value}')
    return list(dict.fromkeys(meta)),list(dict.fromkeys(geometry))


# Explicit product/stock wording, not a filename or the largest dimension.
# Multiple applicable manufacturing routes are intentionally not forced into
# a single stock category (e.g. welded pipe and machined flange assembly).
_CATEGORY_PATTERNS = {
    'Sheet Metal': r'\b(?:sheet[ -]metal|flat pattern|developed blank)\b',
    'Plate Fabrication': r'\b(?:plate fabrication|plate blank)\b',
    'Piping': r'\b(?:pipe spool|tube fabrication|pipe fabrication|round tube|straight pipe|piping isometric)\b',
    'Turning': r'\b(?:cnc turning|turned shaft|turning blank|round bar stock)\b',
    'CNC Machining': r'\b(?:cnc milling|milled block|raw block|cnc machining)\b',
    'Structural Fabrication': r'\b(?:structural fabrication|structural frame|total member cut length)\b',
    'Pressure Vessel & Tank': r'\b(?:pressure vessel|tank fabrication|shell blank area)\b',
    'Casting': r'\b(?:casting drawing|casting yield|cast blank)\b',
    'Forging': r'\b(?:forging drawing|forging blank|forged billet)\b',
    'Extrusion': r'\b(?:extrusion drawing|extruded profile|extrusion profile)\b',
    'Additive Manufacturing': r'\b(?:additive manufacturing|3d printed|feedstock yield)\b',
}


def category_from_source(product, metadata):
    """Conservative local prediction from explicit source wording."""
    title_lines=[line for line in str(metadata or '').splitlines() if line.startswith('TITLE:')]
    text='\n'.join([str(product or ''),*title_lines])
    hits=[name for name,pattern in _CATEGORY_PATTERNS.items() if re.search(pattern,text,re.I)]
    if len(hits)==1:
        return hits[0]
    return ''
