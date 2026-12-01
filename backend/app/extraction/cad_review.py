"""Map measured CAD topology into the shared engineering review schema."""
import math
import re
from app.extraction.category_reanalysis import positive


def map_cad_review(raw):
    cad = raw.get('cad_geometry') or {}
    meta = cad.get('step_metadata') or {}
    if cad.get('parser_status') != 'parsed':
        return raw
    roles = raw.setdefault('stock_role_measurements', {})
    def put(key, value, basis, formula=None):
        if not positive(value): return
        raw[key] = round(value, 6)
        roles[key] = {'value':raw[key], 'status':'Predicted', 'basis':basis}
        if formula: roles[key]['formula'] = formula
    volume = positive(cad.get('volume_mm3'))
    put('volume_mm3', volume, 'CAD net solid volume')
    if cad.get('part_count', 1) != 1:
        put('component_count', positive(cad.get('part_count')), 'CAD component count; verify assembly identities')
        return raw
    wall = meta.get('wall_thickness') or {}
    ev = wall.get('evidence') or {}
    basis = wall.get('basis')
    od, ident = positive(ev.get('outer_diameter_mm')), positive(ev.get('inner_diameter_mm'))
    if basis == 'paired_toroidal_surfaces':
        od, ident = 2*positive(ev.get('outer_minor_radius_mm')), 2*positive(ev.get('inner_minor_radius_mm'))
    if basis not in ('paired_coaxial_internal_external_faces','paired_toroidal_surfaces') or not od > ident > 0:
        return raw
    t = (od-ident)/2
    if abs(t-positive(wall.get('value_mm'))) > .02: return raw
    put('outside_diameter_mm', od, 'Paired CAD wall surfaces')
    put('inside_diameter_mm', ident, 'Paired CAD wall surfaces; OD − 2 × thickness', 'pipe_id')
    put('thickness_mm', t, 'Paired CAD wall surfaces')
    raw['thickness_basis'] = 'CAD paired wall estimate'
    text = ' '.join(str(x or '') for x in (raw.get('description'),cad.get('root_name')))
    if re.search(r'\b(?:tube|pipe|elbow|bend)\b',text,re.I):
        raw['manufacturing_category']='Piping'
        raw['part_form']='Tube / Pipe'
        raw['primary_manufacturing_type']='Tube / Pipe Fabrication'
        raw['process_route']=['Tube / Pipe Fabrication','Inspection & Handling']
        raw['manufacturing_types']=list(raw['process_route'])
        raw['manufacturing_processes']=[{'process':'Inspection & Handling','reason':'Provisional CAD inspection; confirm scope','confidence':75}]
        # Only a uniform straight tube may use its solid volume to infer cut length.
        # A bent tube, flange, taper or fitting may have additional geometry.
        area=math.pi*(od*od-ident*ident)/4
        axes=sorted(positive(v) for v in (cad.get('dimensions_mm') or {}).values())
        if basis=='paired_coaxial_internal_external_faces' and len(axes)==3 and area>0 and volume>0 and not re.search(r'\b(?:elbow|bend|tee|flange|reducer|adaptor|adapter|manifold)\b',text,re.I):
            length=volume/area
            # AABB is only used for aligned straight tubes whose dimensions and mass agree.
            if abs(axes[0]-od)<max(.05,od*.005) and abs(axes[1]-od)<max(.05,od*.005) and abs(axes[2]-length)<max(.05,length*.005):
                put('length_mm',axes[2],'CAD aligned overall envelope')
                put('developed_length_mm',length,'Uniform tube net volume ÷ annular area; confirm cut allowance')
                raw['manufacturing_processes'].append({'process':'Tube cutting','reason':'Uniform straight tube; confirm stock cutting method','confidence':75})
    if raw.get('manufacturing_category') == 'Piping':
        labels = {'length_mm':'Overall length','developed_length_mm':'Tube cut length','outside_diameter_mm':'Outside diameter','inside_diameter_mm':'Inside diameter','thickness_mm':'Wall thickness'}
        dims = raw.setdefault('dimensions', [])
        for key, label in labels.items():
            if key in roles and not any(str(d.get('label','')).casefold()==label.casefold() for d in dims if isinstance(d,dict)):
                dims.append({'label':label,'value_mm':roles[key]['value'],'quantity':1,'confidence':85,'review_required':True,'basis':roles[key]['basis']})
    return raw
