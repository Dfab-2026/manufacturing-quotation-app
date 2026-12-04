"""Versioned manufacturing knowledge, explicitly approved references and evaluation.
References are contextual examples, never measurements for a new part.
"""
from __future__ import annotations
import math
import re
import json

VERSION = '2026.11-v119'
# Stock formulas use mm, kg, kg/m3; factory allowances and rates must be supplied.
CATEGORIES = {
 'Sheet Metal': ('sheet / plate / coil', ['flat_length_mm','flat_width_mm','blank_area_mm2','thickness_mm','cut_perimeter_mm','hole_count','bend_count','bend_radius_mm','bend_angle_deg','weld_length_mm'], ['Cutting','Deburring','Bending','Joining','Finishing','Inspection'], 'Use developed blank, not formed bounding box; account for nesting yield. Do not infer K-factor.'),
 'Turning': ('round bar / hollow stock / forging', ['finished_diameter_mm','stock_od_mm','stock_id_mm','stock_length_mm','outside_diameter_mm','inside_diameter_mm','length_mm','bore_depth_mm','thread_count','groove_count','chamfer_count'], ['Saw cutting','Facing','Turning','Boring','Threading','Inspection'], 'Distinguish raw stock from finished diameters; include machining allowance only when specified or approved.'),
 'CNC Machining': ('block / plate / near-net blank', ['stock_length_mm','stock_width_mm','stock_height_mm','length_mm','width_mm','height_mm','hole_count','hole_depth_mm','pocket_depth_mm','slot_count','setup_count'], ['Stock cutting','Milling','Drilling','Tapping','Deburring','Inspection'], 'Raw block dimensions and removal volume are not the finished envelope; distinguish blind and through holes.'),
 'Piping': ('tube / pipe / fittings', ['outside_diameter_mm','inside_diameter_mm','thickness_mm','developed_length_mm','bend_count','bend_radius_mm','bend_angle_deg','flange_count','fitting_count','weld_count','weld_length_mm'], ['Cutting','End preparation','Bending','Fit-up','Welding','Finishing','Testing'], 'Identify OD at outer surface and ID at bore of the same continuous round section, never by sorting diameter values. Wall=(OD-ID)/2; if explicit wall conflicts, require review. Developed centerline length excludes purchased fittings. DN/NPS is nominal, not OD. Do not use flange, bolt-circle, hole, counterbore or thread diameter as pipe OD/ID.'),
 'Structural Fabrication': ('sections / plates', ['member_length_mm','member_count','mass_per_m_kg','thickness_mm','hole_count','weld_length_mm'], ['Cutting','Drilling','Fit-up','Welding','Coating','Inspection'], 'Extract member-level cut list with profile, standard and count; use section mass per metre and separate plates.'),
 'Assembly': ('component BOM / purchased parts', ['component_count','weld_count','weld_length_mm','weld_size_mm','fastener_count'], ['Component preparation','Fit-up','Joining','Assembly','Inspection'], 'Distinguish manufactured components and purchased parts, weld symbols and quantities; never double-count repeated views.'),
 'Pressure Vessel & Tank': ('plate / formed head / nozzle / pipe', ['shell_diameter_mm','shell_length_mm','shell_blank_area_mm2','other_components_weight_kg','thickness_mm','head_thickness_mm','nozzle_count','tube_count','weld_length_mm'], ['Plate cutting','Rolling','Head forming','Welding','NDT','Hydrotest'], 'Extract construction code, design pressure/temperature, corrosion allowance and inspection notes. No automatic design certification.'),
 'Plate Fabrication': ('plate', ['blank_area_mm2','thickness_mm','cut_perimeter_mm','hole_count','weld_length_mm'], ['Cutting','Drilling','Deburring','Finishing','Inspection'], 'Separate gross blank and net cut area.'),
 'Casting': ('casting blank', ['weight_kg','raw_weight_kg','casting_yield_pct','length_mm','width_mm','height_mm'], ['Molding','Casting','Fettling','Machining','Inspection'], 'Require alloy, casting yield and machining allowance; no invented yield.'),
 'Forging': ('billet / forging blank', ['weight_kg','raw_weight_kg','stock_od_mm','stock_id_mm','stock_length_mm'], ['Billet cutting','Forging','Trimming','Heat treatment','Inspection'], 'Require billet size, flash allowance and material condition.'),
 'Extrusion': ('profile / billet', ['cross_section_mm2','developed_length_mm','weight_kg'], ['Extrusion','Cutting','Finishing','Inspection'], 'Use actual profile cross-sectional area and length.'),
 'Additive Manufacturing': ('powder / filament', ['volume_mm3','weight_kg','raw_weight_kg','feedstock_yield_pct'], ['Build preparation','Printing','Support removal','Finishing','Inspection'], 'Separate support mass, build time, and material recovery.'),
 'Standard Components': ('purchased component', ['quantity','weight_kg'], ['Procurement','Inspection'], 'Use exact part number, standard, grade and supplier unit price.'),
 'Review Required': ('unknown', ['length_mm','width_mm','height_mm'], ['Engineering review'], 'Classify from actual product evidence; do not assign a stock form without evidence.'),
}
MATERIALS = {'SS304':7930, 'SS316':8000, 'SS316L':8000, 'Mild steel':7850, 'Aluminium 6061':2700, 'Copper':8960, 'Brass':8500, 'Titanium':4500, 'Grey cast iron':7200}
PROCESS_COST_BASIS = {
    'Raw material':'Purchasing mass or stock units × confirmed rate, less recoverable scrap credit',
    'Cutting':'Actual cut perimeter, pierces, thickness, validated cutting speed and machine rate',
    'Bending':'Bend count, tooling, setup time and run time; use developed geometry',
    'Turning / milling':'Setup time allocated across batch + validated cycle time × machine hourly rate',
    'Drilling / tapping':'Hole count, diameter, depth, thread designation and validated process time',
    'Welding':'Joint type, size, length, process, filler deposition and shielding gas',
    'Surface treatment':'Specified finish and actual treatable area, weight or supplier rate',
    'Purchased components':'Component quantity × confirmed supplier unit cost',
    'Inspection / testing':'Specified inspection plan, NDT, test setup and labor',
    'Assembly':'Component count, assembly time, fixtures and fasteners',
    'Commercial':'Separate direct cost, overhead, markup or margin, tax, packing and transport',
}
DRAWING_TYPES = ['Part/detail','Assembly','General arrangement','Fabrication','Flat pattern','Machining','Turning','Piping isometric','Spool','Weldment','Structural','Section view','Exploded assembly','Casting','Forging','Pressure vessel','Tank','Tooling','Jig/fixture','Inspection','Installation','P&ID','Hydraulic/pneumatic schematic','Reverse-engineering sketch']
SYMBOLS = {'Ø':'diameter','R':'radius','SR':'spherical radius','OD':'outside diameter','ID':'inside diameter','THK':'thickness','PCD/BCD':'bolt circle, not OD','DN/NPS':'nominal pipe size','SCH':'pipe schedule','Ra':'surface roughness','±':'tolerance, not nominal dimension','REF':'reference only','A-A':'section view, not part description','M12 × 1.75':'metric thread designation'}
IDENTITY = ['drawing_no','revision','description','material']
COMMON = ['quantity','thickness_mm','weight_kg','length_mm','width_mm','height_mm']
NUMERIC = set(COMMON + [f for _,fields,_,_ in CATEGORIES.values() for f in fields])
TEXT = set(IDENTITY + ['part_form','drawing_type','surface_finish','material_specification','section_profile','pipe_schedule','construction_code','inspection_requirements'])
ALIASES = {'outside_diameter_mm':['od','outside diameter','outer diameter'],'inside_diameter_mm':['id','inside diameter','inner diameter'],'developed_length_mm':['developed length','centerline length','centreline length'],'stock_od_mm':['stock diameter','stock od'],'stock_id_mm':['stock id'],'stock_length_mm':['stock length'],'stock_width_mm':['stock width'],'stock_height_mm':['stock height'],'flat_length_mm':['flat pattern length','flat length'],'flat_width_mm':['flat pattern width','flat width'],'bend_radius_mm':['bend radius','centerline bend radius'],'bore_depth_mm':['bore depth'],'hole_depth_mm':['hole depth'],'pocket_depth_mm':['pocket depth'],'weld_size_mm':['weld size'],'shell_diameter_mm':['shell diameter'],'shell_length_mm':['shell length']}

def catalog():
    return {'version':VERSION,'categories':[{'name':name,'stock_form':v[0],'fields':list(dict.fromkeys(IDENTITY+COMMON+v[1]+['drawing_type','part_form','material_specification','surface_finish','inspection_requirements']+(['pipe_schedule'] if name=='Piping' else ['section_profile'] if name=='Structural Fabrication' else ['construction_code'] if name=='Pressure Vessel & Tank' else []))), 'operations':v[2], 'rule':v[3]} for name,v in CATEGORIES.items()], 'materials':[{'name':k,'density_kg_m3':v} for k,v in MATERIALS.items()], 'drawing_types':DRAWING_TYPES,'symbols':SYMBOLS,'process_cost_basis':PROCESS_COST_BASIS, 'quality_rule':'Extract tolerances, GD&T, finish, inspection and standards only if stated. Rates and cycle times require company inputs.'}

def normalized(x): return re.sub(r'[^a-z0-9]','',str(x or '').lower())

def material_grade(value):
    if isinstance(value,dict): value=' '.join(str(value.get(k) or '') for k in ('family','grade','specification'))
    text=str(value or '').lower()
    # Grade suffix remains significant: SS316L is not SS316.
    m=re.search(r'\b(?:aisi\s*|ss\s*)?(304l?|316l?)\s*(?:ss\b|\b)',text)
    if m: return 'ss'+m.group(1)
    if re.search(r'\b(?:aluminium|aluminum|al)\s*6061\b',text): return 'al6061'
    return normalized(value)


def category(data):
    value=data.get('manufacturing_category') or ''
    if value in CATEGORIES and value!='Review Required': return value
    hint=' '.join(str(data.get(k) or '') for k in ('part_form','primary_manufacturing_type','description')).lower()
    for name,pattern in [('Piping',r'\b(pipe|tube|spool|elbow|manifold)\b'),('Pressure Vessel & Tank',r'\b(vessel|tank|heat exchanger)\b'),('Structural Fabrication',r'\b(frame|structural|skid)\b'),('Sheet Metal',r'\b(sheet|enclosure|press.brake)\b'),('Turning',r'\b(turning|shaft|bush|cylindrical|solid rod|round rod|round bar)\b'),('CNC Machining',r'\b(milling|machining|machined)\b'),('Plate Fabrication',r'\bplate\b'),('Assembly',r'\b(assembly|weldment|welding)\b')]:
        if re.search(pattern,hint): return name
    return 'Review Required'

def clean_expected(values):
    if not isinstance(values,dict) or not values or len(values)>80: raise ValueError('Provide verified engineering fields.')
    result={}
    for k,v in values.items():
        if k in NUMERIC:
            if isinstance(v,bool): raise ValueError(f'{k}: enter a number')
            try: v=float(v)
            except (ValueError,TypeError): raise ValueError(f'{k}: enter a number')
            if not math.isfinite(v) or v<0 or v>1e12 or (v==0 and not(k.endswith('_count') or k in ('stock_id_mm','other_components_weight_kg'))): raise ValueError(f'{k}: invalid measurement')
            if k.endswith('_yield_pct') and v>100: raise ValueError('Casting yield must not exceed 100 percent')
            if k.endswith('_count') or k=='quantity':
                if not v.is_integer(): raise ValueError(f'{k}: whole number required')
                v=int(v)
            result[k]=v
        elif k in TEXT:
            if not isinstance(v,str) or not v.strip() or len(v)>180: raise ValueError(f'{k}: enter a valid value')
            if re.match(r'^(unknown|not detected|predicted|review required|n/a|section\s+[a-z]\s*[-–])',v.strip(),re.I): raise ValueError(f'{k}: supply a verified value, not a placeholder or section label')
            result[k]=v.strip()
        else: raise ValueError(f'Unsupported field: {k}')
    return result

def actual_fields(drawing,raw,keys):
    raw=raw or {}; drawing=drawing or {}; result={}
    for k in keys:
        value=(drawing.get(k) if k in IDENTITY+['quantity','thickness_mm','weight_kg'] else raw.get(k))
        if k in (raw.get('stock_role_conflicts') or []): continue
        if k in (raw.get('stock_role_measurements') or {}): value=raw['stock_role_measurements'][k].get('value')
        if k=='quantity' and raw.get('product_quantity'): value=raw['product_quantity']
        if k.endswith('_count'):
            group={'hole_count':'holes','bend_count':'bends','thread_count':'threads','slot_count':'slots','chamfer_count':'chamfers','weld_count':'welds','component_count':'assembly_parts'}.get(k)
            if group and raw.get(group): value=sum(float(d.get('quantity') or 1) for d in raw[group] if isinstance(d,dict))
        if value is None or value==0 or value=='':
            aliases={normalized(k.removesuffix('_mm').removesuffix('_mm2'))}|{normalized(s) for s in ALIASES.get(k,[])}
            vals={d.get('value_mm') for d in raw.get('dimensions',[]) if isinstance(d,dict) and normalized(d.get('label')) in aliases and isinstance(d.get('value_mm'),(float,int)) and d['value_mm']>0}
            if len(vals)==1: value=vals.pop()
        if isinstance(value,(str,int,float)) and value not in ('',None,0): result[k]=value
        elif value==0 and (k.endswith('_count') or k in ('stock_id_mm','other_components_weight_kg')) and k in raw and raw.get(k)==0: result[k]=0
    return result

def evaluate(expected,drawing,raw,category_expected=None):
    actual=actual_fields(drawing,raw,expected); fields=[]
    for k,want in expected.items():
        got=actual.get(k)
        if isinstance(want,(float,int)):
            # Exact feature counts; 0.01 mm / 0.001 kg rounding allowance only, no blanket 2% dimensions.
            tol=0 if k.endswith('_count') or k=='quantity' else .001 if k.endswith('_kg') else .01
            matched=isinstance(got,(float,int)) and math.isfinite(got) and abs(got-want)<=tol
        else: matched=(material_grade(want)==material_grade(got) if k=='material' else normalized(want)==normalized(got))
        fields.append({'field':k,'expected':want,'actual':got,'status':'match' if matched else 'missing' if got is None else 'mismatch'})
    if category_expected:
        got=category(raw or {});fields.append({'field':'manufacturing_category','expected':category_expected,'actual':got,'status':'match' if got==category_expected else 'mismatch'})
    hits=sum(x['status']=='match' for x in fields)
    return {'fields':fields,'matched':hits,'total':len(fields),'accuracy_percent':round(100*hits/len(fields),1) if fields else None}

def reference_context(data, file_hash, samples, include_examples=True):
    """Only opted-in approved training samples, never the target hash/revision family.
    Send numeric examples and field names only; omit descriptions, filenames, identities,
    customer names, drawings, rates and free-text notes from other jobs.
    """
    cat=category(data); current_no=normalized(data.get('drawing_no'))
    rule=CATEGORIES[cat]
    ranked=[]
    current_grade=material_grade(data.get('material'))
    current_form=normalized(data.get('part_form'))
    if include_examples and cat!='Review Required':
        for sample in samples:
            if sample.get('status')!='approved' or sample.get('purpose')!='reference' or not sample.get('allow_ai_reference') or sample.get('file_hash')==file_hash or sample.get('category')!=cat: continue
            if current_no and normalized((sample.get('expected') or {}).get('drawing_no'))==current_no: continue
            expected=sample.get('expected') or {}
            numeric={k:v for k,v in expected.items() if k in NUMERIC and isinstance(v,(int,float)) and math.isfinite(v)}
            if not numeric: continue
            score=len(set(numeric)&set(rule[1]))
            if current_grade and current_grade==material_grade(expected.get('material')): score+=10
            if current_form and current_form==normalized(expected.get('part_form')): score+=5
            ranked.append((score,str(sample.get('updated_at') or ''),sample.get('file_hash'),numeric))
    chosen=[(h,v) for _,_,h,v in sorted(ranked,key=lambda item:(item[0],item[1]),reverse=True)[:3]]
    instructions={'knowledge_version':VERSION,'candidate_category':cat,'expected_fields':rule[1],'rule':rule[3],'operation_candidates':rule[2],'symbol_rules':SYMBOLS,'process_costing_basis':PROCESS_COST_BASIS,'reference_examples_NOT_current_drawing':[v for _,v in chosen]}
    # For an unclassified drawing, make the alternative category rules available.
    instructions['category_guidance']={name:{'fields':v[1],'rule':v[3]} for name,v in CATEGORIES.items()}
    return ('\nMANUFACTURING REFERENCE CONTEXT (not current drawing evidence; never copy example values or infer missing dimensions; propose operations only if applicable):\n'+json.dumps(instructions,ensure_ascii=False), {'version':VERSION,'category':cat,'reference_count':len(chosen),'reference_hashes':[k for k,_ in chosen]})


def stock_calculation(form, values, density, rate=0, quantity=1, yield_fraction=1, scrap_rate=0, finished_weight=None):
    """Explicit reviewed stock inputs only; no use of finished bounding-box guesses."""
    def number(v,name,allow_zero=False):
        if isinstance(v,bool): raise ValueError(f'{name}: invalid number')
        try: n=float(v)
        except (TypeError,ValueError): raise ValueError(f'{name}: required')
        if not math.isfinite(n) or n<0 or (not allow_zero and n==0) or n>1e12: raise ValueError(f'{name}: invalid number')
        return n
    density=number(density,'density'); rate=number(rate,'rate',True); q=number(quantity,'quantity'); y=number(yield_fraction,'yield'); scrap_rate=number(scrap_rate,'scrap rate',True)
    if q%1 or y>1: raise ValueError('Quantity must be a whole number; yield must be between 0 and 1.')
    def val(k,zero=False): return number(values.get(k),k,zero)
    if form=='sheet': volume=val('blank_area_mm2')*val('thickness_mm')
    elif form=='round':
        od=val('stock_od_mm'); inner=val('stock_id_mm',True); length=val('stock_length_mm')
        if inner>=od: raise ValueError('Stock ID must be smaller than OD')
        volume=math.pi*(od**2-inner**2)*length/4
    elif form=='block': volume=val('stock_length_mm')*val('stock_width_mm')*val('stock_height_mm')
    elif form=='tube':
        od=val('outside_diameter_mm'); t=val('thickness_mm'); length=val('developed_length_mm')
        if t>=od/2: raise ValueError('Tube wall thickness must be less than radius')
        volume=math.pi*(od**2-(od-2*t)**2)*length/4
    elif form=='section': volume=None; blank=val('member_length_mm')/1000*val('mass_per_m_kg')
    elif form=='profile': volume=val('cross_section_mm2')*val('developed_length_mm')
    else: raise ValueError('Unsupported stock form; calculate component stock separately.')
    if volume is not None: blank=volume*density/1e9
    purchasing=blank/y
    finished=number(finished_weight,'finished weight') if finished_weight is not None else None
    if finished is not None and finished>blank+1e-8: raise ValueError('Finished weight cannot exceed blank weight.')
    # Only credit explicitly recoverable removed blank material; no credit for nesting losses.
    scrap=blank-finished if finished is not None else 0
    credit=scrap*scrap_rate
    gross=purchasing*rate
    return {'blank_weight_kg':blank,'purchasing_weight_kg':purchasing,'recoverable_scrap_kg':scrap,'gross_material_cost':gross,'scrap_credit':credit,'net_material_cost':gross-credit,'order_material_cost':(gross-credit)*q,'quantity':int(q),'status':'calculated_from_user_inputs'}
