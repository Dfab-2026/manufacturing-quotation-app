"""Structured sheet stock metadata, compatible with legacy rate names."""
import re
import math
from app.stock_catalog import SHEET, SHEET_REFERENCES

DENSITIES = {grade: density for _, grade, density, *_ in SHEET}
DENSITIES.update({'AA 1100':2710,'C11000':8940,'CW508L':8440})
REFERENCES = {grade:SHEET_REFERENCES[code] for code,grade,*_ in SHEET}
PATTERN = re.compile(r'^Stock Sheet (\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?) mm(?: \((Full|Half|Quarter|Custom)\))?$')

def normalize_sheet(row):
    if row.get('category') != 'MATERIAL' or row.get('unit') != 'sheet':
        return row
    fields = ('length_mm','width_mm','thickness_mm','density_kg_m3')
    if any(row.get(k) is not None for k in fields):
        values = [row.get(k) for k in fields]
        if not all(isinstance(v,(int,float)) and math.isfinite(v) and 0<v<=1e6 for v in values):
            raise ValueError('Sheet dimensions and density must be positive finite numbers')
        l,w,t,d = values
        size = row.get('sheet_size') or 'Custom'
    else:
        match = PATTERN.fullmatch(row.get('name',''))
        d = DENSITIES.get(row.get('grade'))
        if not match or not d: return row
        l,w,t = map(float,match.groups()[:3]); size=match[4] or 'Custom'
    if size not in ('Full','Half','Quarter','Custom'): raise ValueError('Invalid sheet size')
    name=f'Stock Sheet {l:.10f}'.rstrip('0').rstrip('.')+'x'+f'{w:.10f}'.rstrip('0').rstrip('.')+'x'+f'{t:.10f}'.rstrip('0').rstrip('.')+f' mm ({size})'
    return {**row,'sheet_reference':row.get('sheet_reference') or REFERENCES.get(row.get('grade'),''),'name':name,'length_mm':l,'width_mm':w,'thickness_mm':t,'density_kg_m3':d,'sheet_size':size,'sheet_weight_kg':l*w*t*d/1e9}
