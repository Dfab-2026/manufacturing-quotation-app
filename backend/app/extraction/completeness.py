"""Category-aware coverage: missing information is not a negative feature count."""
from app.manufacturing_learning import category, actual_fields

CORE = {
    'Sheet Metal': ('thickness_mm','length_mm','width_mm','weight_kg'),
    'Plate Fabrication': ('thickness_mm','length_mm','width_mm','weight_kg'),
    'Piping': ('length_mm','developed_length_mm','outside_diameter_mm','inside_diameter_mm','thickness_mm','weight_kg'),
    'Turning': ('length_mm','finished_diameter_mm','stock_od_mm','stock_length_mm','weight_kg'),
    'CNC Machining': ('stock_length_mm','stock_width_mm','stock_height_mm','weight_kg'),
    'Structural Fabrication': ('member_length_mm','mass_per_m_kg'),
    'Pressure Vessel & Tank': ('shell_diameter_mm','shell_length_mm','thickness_mm'),
    'Casting': ('weight_kg',), 'Forging': ('stock_od_mm','stock_length_mm','weight_kg'),
    'Extrusion': ('cross_section_mm2','developed_length_mm','weight_kg'),
    'Additive Manufacturing': ('volume_mm3','weight_kg'),
    'Standard Components': ('quantity',), 'Assembly': ('component_count','weight_kg'),
    'Review Required': (),
}

def coverage(drawing, raw):
    raw = raw or {}; drawing = drawing or {}
    cat = category(raw)
    fields = list(dict.fromkeys(('drawing_no','revision','material',*CORE[cat])))
    values = actual_fields(drawing, raw, fields)
    # Placeholders are not extracted identity or material data.
    invalid = {'', 'not detected', 'unknown', 'review required', 'predicted / review required', 'n/a', '---'}
    states = {}
    for key in fields:
        value = values.get(key)
        role = (raw.get('stock_role_measurements') or {}).get(key) or {}
        if not isinstance(role,dict): role={}
        conflict = key in (raw.get('stock_role_conflicts') or [])
        if conflict:
            states[key] = 'conflict'
        elif value is None or str(value).strip().lower() in invalid:
            states[key] = 'missing'
        elif str((raw.get('review_confirmations') or {}).get(key,'')) == str(value):
            states[key] = 'confirmed'
        elif str(role.get('status','')).lower() == 'predicted' or (key=='thickness_mm' and any(x in str(raw.get('thickness_basis','')).lower() for x in ('estimate','derived','predict'))) or (key=='weight_kg' and raw.get('weight_source') not in ('drawing_stated','manual')):
            states[key] = 'provisional'
        else:
            states[key] = 'available_unverified'
    return {'category':cat,'fields':states,'missing':[k for k,v in states.items() if v in ('missing','conflict')], 'provisional':[k for k,v in states.items() if v=='provisional']}
