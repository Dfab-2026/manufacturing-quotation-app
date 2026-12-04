"""Conservative local historical mass estimation from engineer-approved examples."""
import math
from statistics import median
from app.manufacturing_learning import material_grade

FIELDS = {
    'Sheet Metal': ('length_mm', 'width_mm', 'thickness_mm'),
    'Plate Fabrication': ('length_mm', 'width_mm', 'thickness_mm'),
    'Piping': ('outside_diameter_mm', 'inside_diameter_mm', 'developed_length_mm'),
    'Turning': ('stock_od_mm', 'stock_length_mm'),
    'CNC Machining': ('length_mm', 'width_mm', 'height_mm'),
    'Extrusion': ('cross_section_mm2', 'developed_length_mm'),
}

def number(value):
    if isinstance(value, bool):
        return 0
    try:
        n = float(value)
        return n if math.isfinite(n) and n > 0 else 0
    except (ValueError, TypeError):
        return 0

def historical_weight(raw, drawing, samples):
    category = raw.get('manufacturing_category')
    fields = FIELDS.get(category)
    grade = material_grade(drawing.get('material'))
    if not fields or not grade or grade in ('notdetected','unknown','reviewrequired','predictedreviewrequired','material','ss','stainlesssteel','steel','aluminium','aluminum','copper','brass'):
        return None
    if raw.get('part_form')=='Assembly' or raw.get('assembly_parts') or raw.get('purchased_callouts') or raw.get('assembly_weight_includes_purchased_parts') or raw.get('stock_role_conflicts') or raw.get('conflicting_fields'):
        return None
    if any(x in str(drawing.get('description','')).lower() for x in ('assembly','weldment','spool','manifold','flange','reducer','elbow')):
        return None
    if number(drawing.get('weight_kg')) or (raw.get('manual_review_fields') or {}).get('weight_kg'):
        return None
    dims = {}
    for field in fields:
        role = (raw.get('stock_role_measurements') or {}).get(field) or {}
        value = role.get('value') if role.get('status') == 'Extracted' else raw.get(field) if not role else None
        if field == 'thickness_mm' and not role:
            value = drawing.get(field)
        if number(value):
            dims[field] = number(value)
    # Require at least two comparable dimensions, and only one missing dimension.
    if len(dims) < max(2,len(fields)-1):
        return None
    candidates = []
    for sample in samples:
        if sample.get('status') != 'approved' or sample.get('purpose') != 'reference' or sample.get('category') != category:
            continue
        expected = sample.get('expected') or {}
        if material_grade(expected.get('material')) != grade or not number(expected.get('weight_kg')):
            continue
        if any(not number(expected.get(k)) or abs(number(expected[k])/v-1) > .02 for k,v in dims.items()):
            continue
        candidates.append((number(expected['weight_kg']),sample.get('file_hash')))
    # Independent matching examples must agree; do not learn from predictions.
    unique = {h:w for w,h in candidates if h}
    if len(unique)<2:
        return None
    weights=list(unique.values()); mass=median(weights)
    if max(weights)-min(weights) > .10*mass:
        return None
    return {'weight_kg':mass,'category':category,'material':drawing['material'],'dimensions':dims,'sample_count':len(weights),'basis':f'Historical estimate from {len(weights)} approved matching examples (dimensions within 2%; confirm mass)'}


def confirmed_training_references(records):
    """Only explicitly confirmed masses from the existing curated dataset."""
    result=[]
    for record in records:
        if record.get('training_source') != 'quotation_download_confirmation':
            continue
        raw=record.get('ai_raw') or {}
        drawing=record.get('drawing') or {}
        category=raw.get('manufacturing_category')
        if category not in FIELDS or not raw.get('review_saved'):
            continue
        # Do not recursively train on historical or geometry estimates.
        if raw.get('weight_source') not in ('drawing_stated','manual'):
            continue
        if raw.get('weight_source') == 'manual' and not (raw.get('manual_review_fields') or {}).get('weight_kg'):
            continue
        if raw.get('assembly_parts') or raw.get('purchased_callouts') or raw.get('assembly_weight_includes_purchased_parts') or raw.get('conflicting_fields') or raw.get('stock_role_conflicts'):
            continue
        expected={**drawing}
        for field in FIELDS[category]:
            role=(raw.get('stock_role_measurements') or {}).get(field) or {}
            manual=(raw.get('manufacturing_review_fields') or {}).get(field)
            if manual is not None:
                expected[field]=manual
            elif role.get('status')=='Extracted':
                expected[field]=role.get('value')
            elif not role and field!='thickness_mm':
                expected[field]=raw.get(field)
        result.append({'category':category,'expected':expected,'status':'approved','purpose':'reference','file_hash':record.get('file_hash')})
    return result
