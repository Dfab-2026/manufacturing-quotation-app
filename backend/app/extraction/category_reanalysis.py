"""Explicit category selection and evidence-based formula fallback."""
from copy import deepcopy
from math import isfinite
from app.extraction.stock_roles import CATEGORY_FIELDS

FOCUS = {
    'Sheet Metal': 'sheet thickness, overall length and width, developed flat length/width or area, bends, holes and weight',
    'Plate Fabrication': 'plate thickness, blank length and width, blank area, cutouts and weight',
    'Piping': 'overall axial or assembly length (including unlabeled printed dimension spanning end faces), overall envelope width, tube cut/developed length, OD, ID, wall thickness, separate fitting quantities and tube-only versus assembly weight',
    'Turning': 'finished overall axial length and finished rod/shaft diameter, explicit raw stock diameter, bore (zero only if solid stock explicitly specified), cut length, turned features and weight',
    'CNC Machining': 'explicit raw block length, width and height, finished dimensions, holes, machined features and weight',
    'Structural Fabrication': 'section designation, total member cut lengths, mass per metre, welds and component list',
    'Extrusion': 'profile cross-section area, developed stock length and weight',
    'Pressure Vessel & Tank': 'shell diameter, straight shell length, wall thickness, developed shell area and separate head/nozzle weights',
    'Casting': 'finished casting weight, explicit casting yield and machining requirements',
    'Forging': 'raw billet OD, bore and cut length, finished weight',
    'Additive Manufacturing': 'finished solid volume, material, weight and explicit feedstock yield',
    'Standard Components': 'standard designation, specifications and purchased quantities',
    'Assembly': 'component identifiers, quantities, component count, material and assembly weight',
}

def category_focus(category):
    return ('USER SELECTED COSTING CATEGORY: '+category+'. Prioritize '+FOCUS[category]+'. '
            'Extract these roles from current original drawing evidence; do not relabel finished geometry as purchasing stock. '
            'Keep independently detected physical form; do not invent a geometry, dimensions, yields or quantities. '
            'Inspect every field for the selected category again, including original page dimensions and section views. '
            'For an unlabeled finished axial length or rod diameter, return both the scalar and the named dimensions entry with the same printed callout and page. '
            'Where a defensible estimate is possible, report the supporting current-drawing measurements and geometry so the server can calculate it. '
            'Return null for genuinely unavailable or conflicting values; never invent stock sizes or machining allowances.')

def positive(value):
    try:
        v=float(value)
        return v if isfinite(v) and v>0 else 0
    except (TypeError, ValueError): return 0

def apply_category(data, category, calculate=True):
    raw=deepcopy(data or {})
    detected=raw.get('category_detected_before_reanalysis') or raw.get('manufacturing_category')
    raw['category_detected_before_reanalysis']=detected
    raw['manufacturing_category']=category
    raw['category_reanalysis']=category
    raw['manual_review_fields']={**(raw.get('manual_review_fields') or {}),'manufacturing_category':True}
    raw['review_confirmations']={}
    raw['manufacturing_review_fields']={}
    raw['review_saved']=False
    if not calculate: return raw
    roles=raw.get('stock_role_measurements') or {}
    blocked=set(raw.get('stock_role_conflicts') or [])
    # Keep original geometric evidence even when selected interpretation differs.
    # Explicitly avoid inferring missing dimensions from an unrelated shape.
    def val(key):
        if key in blocked: return 0
        return positive((roles.get(key) or {}).get('value') or raw.get(key))
    def predict(key,value,basis,formula):
        if key in blocked or val(key) or not positive(value): return
        raw[key]=round(value,6)
        roles[key]={'value':raw[key],'status':'Predicted','basis':basis,'formula':formula}
    conflicts=' '.join(str(x).lower() for x in raw.get('conflicting_fields') or [])
    if category=='Piping' and not any(w in conflicts for w in ('diameter','thickness')):
        from app.rfq_material import is_round_tube, pipe_dimensions, round_form, _COMPLEX
        physical={**raw,'manufacturing_category':detected or ''}
        if is_round_tube(physical) and not raw.get('assembly_parts') and not _COMPLEX.search(round_form(physical)):
            od,inner=pipe_dimensions(raw)
            od=val('outside_diameter_mm') or positive(od)
            inner=val('inside_diameter_mm') or positive(inner)
            t=val('thickness_mm')
            if od>inner>0 and not t: predict('thickness_mm',(od-inner)/2,'(OD − ID) / 2','pipe_thickness')
            elif od>2*t>0 and not inner: predict('inside_diameter_mm',od-2*t,'OD − 2 × wall thickness','pipe_id')
            elif inner>0 and t>0 and not od: predict('outside_diameter_mm',inner+2*t,'ID + 2 × wall thickness','pipe_od')
    if category=='Sheet Metal' and not any(w in conflicts for w in ('length','width','area')):
        l,w=val('flat_length_mm'),val('flat_width_mm')
        if l and w: predict('blank_area_mm2',l*w,'Developed rectangular envelope; gross area before cutouts','flat_area')
    if (roles.get('thickness_mm') or {}).get('formula')=='pipe_thickness':
        raw['thickness_basis']='v130 derived wall'
    raw['stock_role_measurements']=roles
    if detected and detected not in (category,'Review Required'):
        note=f'Selected {category}; source classification was {detected}. Confirm geometry and processes for the selected interpretation.'
        raw['missing_or_uncertain']=list(dict.fromkeys([*(raw.get('missing_or_uncertain') or []),note]))
    return raw


def apply_initial_formulas(data):
    """Use the same safe math on initial extraction without changing classification or review state."""
    category=data.get('manufacturing_category')
    if category not in FOCUS:return data
    calculated=apply_category(data,category)
    out=deepcopy(data)
    for key,role in calculated.get('stock_role_measurements',{}).items():
        if role.get('formula') and key not in (data.get('stock_role_measurements') or {}):
            out[key]=role['value']
            out.setdefault('stock_role_measurements',{})[key]=role
    if calculated.get('thickness_basis') and out.get('thickness_mm')!=data.get('thickness_mm'):
        out['thickness_basis']=calculated['thickness_basis']
    return out
