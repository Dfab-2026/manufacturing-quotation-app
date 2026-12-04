"""Conservative current-drawing stock role recognition. No learned numeric defaults."""
import math
import re
from app.rfq_material import positive, _OD, _ID

# Explicit role vocabulary shared by native annotations and provider validation.
ROLES = {
    'length_mm': r'(?:(?:pipe |tube )?(?:overall(?: axial)?|total(?: axial)?|axial overall)|finished overall|end[- ]to[- ]end|face[- ]to[- ]face) length',
    'width_mm': r'(?:overall(?: envelope)?|total|envelope) width',
    'thickness_mm': r'(?:pipe |tube )?wall (?:thickness|thk\.?)',
    'outside_diameter_mm': _OD,
    'inside_diameter_mm': _ID,
    'finished_diameter_mm': r'(?:finished(?: rod| shaft)?|rod|shaft) diameter',
    'section_profile': r'(?:section|profile) (?:size|designation)',
    'shell_blank_area_mm2': r'(?:developed shell|shell blank) area',
    'other_components_weight_kg': r'(?:other components|heads and nozzles) (?:raw |purchasing )(?:weight|mass)',
    'feedstock_yield_pct': r'(?:feedstock|material utilization|material utilisation) yield',
    'flat_length_mm': r'(?:flat(?: pattern)?|developed blank) length',
    'flat_width_mm': r'(?:flat(?: pattern)?|developed blank) width',
    'blank_area_mm2': r'(?:developed blank|flat pattern|gross blank) area',
    'stock_od_mm': r'(?:raw |purchasing )?stock (?:outside diameter|diameter|od)',
    'stock_id_mm': r'(?:raw |purchasing )?stock (?:inside diameter|bore|id)',
    'stock_length_mm': r'(?:raw |purchasing )?(?:stock|billet|raw block) length',
    'stock_width_mm': r'(?:raw |purchasing )?(?:stock|raw block) width',
    'stock_height_mm': r'(?:raw |purchasing )?(?:stock|raw block) (?:thickness|height)',
    'member_length_mm': r'total (?:member|section)(?: cut)? length',
    'mass_per_m_kg': r'(?:section|profile|member) (?:mass|weight)(?: per (?:m|metre|meter))?',
    'cross_section_mm2': r'(?:profile cross[ -]section|cross[ -]section|profile) area',
    'developed_length_mm': r'(?:developed (?:tube |pipe |centerline |centreline )?length|(?:tube|pipe|profile) cut length|cut length of (?:tube|pipe)|(?:tube|pipe) developed length|(?:tube|pipe) cent(?:er|re)line length|(?:straight tube|straight pipe) length)',
    'shell_diameter_mm': r'shell (?:mean |outside |outer )?diameter',
    'shell_length_mm': r'(?:straight )?shell length',
    'raw_weight_kg': r'(?:raw(?: material| stock)?|purchasing|blank|billet|feedstock) (?:weight|mass)',
    'volume_mm3': r'(?:finished|solid|part) volume',
    'casting_yield_pct': r'casting yield',
    'component_count': r'total component count',
    'weld_length_mm': r'total weld(?:ing)? length',
    'weld_size_mm': r'weld size',
}
SPECIAL = {'blank_area_mm2':{'mm2':1,'cm2':100,'m2':1e6},'cross_section_mm2':{'mm2':1,'cm2':100,'m2':1e6},'volume_mm3':{'mm3':1,'cm3':1000,'m3':1e9},'raw_weight_kg':{'kg':1,'g':.001,'lb':.45359237,'lbs':.45359237},'mass_per_m_kg':{'kg/m':1,'kgperm':1},'casting_yield_pct':{'%':1},'component_count':{'':1}}
SPECIAL.update({'shell_blank_area_mm2':SPECIAL['blank_area_mm2'], 'other_components_weight_kg':SPECIAL['raw_weight_kg'], 'feedstock_yield_pct':{'%':1}})
LINEAR={'mm':1,'cm':10,'m':1000,'in':25.4,'inch':25.4,'inches':25.4,'"':25.4}
CATEGORY_FIELDS = {
 'Sheet Metal':('flat_length_mm','flat_width_mm','blank_area_mm2'),
 'Plate Fabrication':('blank_area_mm2',),
 'Turning':('length_mm','finished_diameter_mm','stock_od_mm','stock_id_mm','stock_length_mm'),
 'CNC Machining':('stock_length_mm','stock_width_mm','stock_height_mm'),
 'Piping':('length_mm','width_mm','thickness_mm','developed_length_mm'),
 'Structural Fabrication':('member_length_mm','mass_per_m_kg'),
 'Extrusion':('cross_section_mm2','developed_length_mm'),
 'Pressure Vessel & Tank':('shell_diameter_mm','shell_length_mm','shell_blank_area_mm2','other_components_weight_kg'),
 'Casting':('casting_yield_pct',), 'Forging':('stock_od_mm','stock_id_mm','stock_length_mm'),
 'Additive Manufacturing':('volume_mm3','feedstock_yield_pct'), 'Assembly':('component_count',),
 'Standard Components':(), 'Review Required':(),
}

def measurements(text, key, default_unit='mm'):
    """Require explicit labels and units for dimensional classes other than length."""
    if key not in ROLES or key=='section_profile': return []
    line=str(text or '').strip().lower().replace('²','2').replace('³','3').replace('^','')
    if re.search(r'\b(?:revision|approved|scale|reference|ref|tolerance|date|sheet no)\b',line): return []
    if key in ('length_mm','width_mm','thickness_mm','developed_length_mm','outside_diameter_mm','inside_diameter_mm'):
        return piping_measurements(line,key,default_unit)
    units=SPECIAL.get(key,LINEAR)
    unit_pattern='|'.join(re.escape(u) for u in sorted(units,key=len,reverse=True) if u)
    pattern=r'(?<![\w])(?:'+ROLES[key]+r')\s*[:=]?\s*[ø⌀∅]?\s*(\d+(?:[.,]\d+)?)\s*('+unit_pattern+r')?(?![\w./])' if unit_pattern else r'(?<![\w])(?:'+ROLES[key]+r')\s*[:=]?\s*(\d+)(?![\w.])'
    out=[]
    for m in re.finditer(pattern+r'\s*$',line):
        unit=m.group(2) if unit_pattern else ''
        if not unit: unit=default_unit if key not in SPECIAL else ''
        if unit not in units: continue
        value=float(m.group(1).replace(',','.'))*units[unit]
        if not math.isfinite(value) or value>1e12 or value<0 or (value==0 and key not in ('stock_id_mm','other_components_weight_kg')): continue
        if key.endswith('_yield_pct') and value>100: continue
        if key=='component_count' and not value.is_integer(): continue
        out.append(round(value,6))
    return out



def piping_measurements(line,key,default_unit='mm'):
    """Recover explicitly named dimensions, including toleranced and tabulated callouts.
    Do not interpret unlabeled numbers, nominal pipe sizes, or flange thickness.
    """
    number=r'(\d+(?:[.,]\d+)?|[.,]\d+)'
    units=r'(mm|cm|inches|inch|in|m|")?'
    role=r'(?:'+ROLES[key]+r')'
    # A separate role may follow on the same line. A nominal value is usable
    # even when a symmetric tolerance follows; never treat tolerance as size.
    tolerance=r'(?:\s*(?:±|\+/-)\s*(?:\d+(?:[.,]\d+)?|[.,]\d+))?'
    symbol=r'[ø⌀∅]?\s*' if key in ('outside_diameter_mm','inside_diameter_mm') else ''
    prefix=r'^\s*'+role+r'\s*[:=]?\s*'+symbol+number+tolerance+r'\s*'+units+tolerance+r'\s*$'
    suffix=r'^\s*'+symbol+number+r'\s*'+units+tolerance+r'\s*'+role+r'\s*$'
    out=[]
    for part in re.split(r'[;|\n]+',line):
        m=re.fullmatch(prefix,part,re.I) or re.fullmatch(suffix,part,re.I)
        if not m:continue
        unit=(m.group(2) or default_unit).lower()
        value=float(m.group(1).replace(',','.'))*LINEAR.get(unit,0)
        if math.isfinite(value) and 0<value<=1e12:out.append(round(value,6))
    return out

def recover_stock_roles(data, content, filename):
    """Resolve exact labelled annotations, retaining conflicts rather than averaging."""
    from app.extraction.product_regions import source_text, native_regions, partition
    from app.manufacturing_learning import category
    cat=category(data)
    fields=(*CATEGORY_FIELDS.get(cat,()), 'raw_weight_kg')
    # Source text is already separated from title blocks and revision tables.
    product,metadata,*_=source_text(content,filename,data.get('optical_text_regions') or [])
    # source_text returns strings; avoid extracting geometry from metadata.
    text=product if isinstance(product,str) else ''
    meta=metadata if isinstance(metadata,str) else ''
    native=native_regions(content) if filename.lower().endswith('.pdf') else []
    _,original_metadata,_=partition([*native,*(data.get('optical_text_regions') or [])])
    meta+='\n'+'\n'.join(str(r.get('text') or '') for r in original_metadata)
    default='in' if re.search(r'\bdimensions\s+(?:are\s+)?in\s+inches\b',text+'\n'+meta,re.I) else 'mm'
    resolved={}
    conflicts=[]
    for key in fields:
        lines=(text+'\n'+meta if key=='raw_weight_kg' else text).splitlines()
        hits=[(v,line) for line in lines for v in measurements(line,key,default)]
        if not hits: continue
        values={v for v,_ in hits}
        if len(values)!=1:
            conflicts.append(key);continue
        value=next(iter(values))
        # A conflicting candidate is not allowed to silently replace a native value.
        old=data.get(key)
        if old is not None and (positive(old) or (key=='stock_id_mm' and old==0)) and abs(float(old)-value)>max(.001,abs(value)*.005):
            conflicts.append(key);continue
        resolved[key]={'value':value,'status':'Extracted','basis':'Explicit role annotation: '+hits[0][1][:160]}
        if key in ('length_mm','width_mm','thickness_mm','finished_diameter_mm','developed_length_mm'):
            data[key]=value
    if cat=='Structural Fabrication':
        profiles={m.group(1).strip() for line in text.splitlines() if (m:=re.fullmatch(r'\s*(?:section|profile) (?:size|designation)\s*[:=]\s*([A-Za-z0-9][A-Za-z0-9 ×x./-]{0,100})',line,re.I))}
        if len(profiles)==1:
            data['section_profile']=next(iter(profiles))
        elif len(profiles)>1:
            conflicts.append('section_profile')
    # Carry pipe section compatibility into the review, rather than independently
    # exposing unrelated OD/ID candidates and letting the browser pair them.
    if cat=='Piping':
        from app.rfq_material import pipe_dimensions, is_round_tube, round_form, _COMPLEX, _OD, _ID
        dims=data.get('dimensions') or []
        diameter_keys={'outside_diameter_mm':_OD,'inside_diameter_mm':_ID}
        complex_part=bool(data.get('assembly_parts') or _COMPLEX.search(round_form(data)))
        if complex_part or not is_round_tube(data):
            conflicts.extend(diameter_keys)
            conflicts.append('developed_length_mm')
        else:
            # Collect explicit OD/ID annotations that the earlier generic OCR
            # stage may miss (e.g. toleranced diameter labels). Keep page
            # provenance, so a pair cannot be formed across unrelated pages.
            product_regions,_,_=partition([*native,*(data.get('optical_text_regions') or [])])
            for region in product_regions:
                for key,label in [('outside_diameter_mm','Outside diameter'),('inside_diameter_mm','Inside diameter')]:
                    for value in measurements(region.get('text'),key,default):
                        row={'label':label,'value_mm':value,'callout':str(region.get('text') or '')[:220],'page':region.get('page',0),'quantity':1,'confidence':90,'source':'Explicit printed role'}
                        if not any(isinstance(d,dict) and re.fullmatch(diameter_keys[key],str(d.get('label') or ''),re.I) and abs(positive(d.get('value_mm'))-value)<.001 and d.get('page')==row['page'] for d in dims): dims.append(row)
            data['dimensions']=dims
            od, ident=pipe_dimensions(data)
            if od>ident>0:
                for key,val in zip(diameter_keys,(od,ident)):
                    hits=[d for d in dims if isinstance(d,dict) and re.fullmatch(diameter_keys[key],str(d.get('label') or ''),re.I) and abs(positive(d.get('value_mm'))-val)<.001]
                    explicit=next((d for d in hits if d.get('source')=='Explicit printed role'),None)
                    resolved[key]={'value':val,'status':'Extracted' if explicit else 'Predicted','basis':str((explicit or (hits[0] if hits else {})).get('callout') or 'Named current-drawing section measurement')[:160]}
            else:
                # Single explicitly named side can still be reviewed. Block both
                # only if both were supplied but their pairing cannot be resolved.
                present=[key for key,pat in diameter_keys.items() if any(isinstance(d,dict) and re.fullmatch(pat,str(d.get('label') or ''),re.I) and positive(d.get('value_mm')) for d in dims)]
                if len(present)==2: conflicts.extend(present)
                elif len(present)==1:
                    key=present[0]
                    hits=[d for d in dims if isinstance(d,dict) and re.fullmatch(diameter_keys[key],str(d.get('label') or ''),re.I) and d.get('source')=='Explicit printed role' and positive(d.get('value_mm'))]
                    values={positive(d.get('value_mm')) for d in hits}
                    if len(values)==1:
                        resolved[key]={'value':next(iter(values)),'status':'Extracted','basis':str(hits[0].get('callout') or 'Explicit pipe section')[:160]}
                    elif len(values)>1: conflicts.append(key)
    # The role result is authoritative for automatic field display. Conflicting
    # automatic candidates remain in the audit, but not in the costing input.
    conflicts=sorted(set(conflicts))
    for key in conflicts: resolved.pop(key,None)
    data['stock_role_measurements']=resolved
    data['stock_role_conflicts']=conflicts
    return data
