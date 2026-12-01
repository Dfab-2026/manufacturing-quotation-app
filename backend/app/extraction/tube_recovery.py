"""Conservative recovery of straight, two-ended tube drawings from vector evidence.
No drawing-specific numbers or filenames. PDF geometry associates printed values;
unprinted wall dimensions may be estimated from symmetric vector geometry.
"""
import re, math, shutil, subprocess
from collections import Counter
import pymupdf as fitz


def spans(page):
    raw=[(s,l) for b in page.get_text('dict',flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks'] for l in b.get('lines',[]) for s in l.get('spans',[])]
    def decode(t):
        return ''.join('±' if c=='\x93' else '≤' if c=='\x94' else chr(ord(c)+29) if 3<=ord(c)<=97 else c for c in t)
    anchors=re.compile(r'\b(?:material|weight|section|tri.clamp liner|piping fabrication|description|scale|release)\b',re.I)
    fonts={s['font'] for s,l in raw if any(ord(c)<32 for c in s['text']) and anchors.search(decode(s['text']))}
    for s,l in raw:
        t=s['text']; fixed=decode(t) if s['font'] in fonts else t
        box=fitz.Rect(s['bbox'])*page.rotation_matrix
        yield fixed.strip(),box,t,s['font']


def _weight(page, records, ocr=None):
    # A tight crop of the weight value only. Never apply the alphabet font shift
    # to the unrelated CAD symbol font. Require an explicit kg suffix.
    labels=[b for t,b,_,_ in records if re.fullmatch(r'weight\s*:',t,re.I)]
    for b in labels:
        candidates=[(r,t) for t,r,_,_ in records if r.x0>=b.x1 and r.x0-b.x1<100 and abs((r.y0+r.y1-b.y0-b.y1)/2)<max(3,b.height*.6)]
        if not candidates: continue
        r,t=min(candidates,key=lambda x:x[0].x0)
        m=re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*kg\s*',t,re.I)
        if m: return float(m[1].replace(',','.'))
        if not ocr: continue
        clip=fitz.Rect(r.x0-2,r.y0-2,r.x1+3,r.y1+2)&page.rect
        pix=page.get_pixmap(matrix=fitz.Matrix(8,8),clip=clip,alpha=False)
        result=ocr(pix.tobytes('png'))
        m=re.fullmatch(r'\s*(\d+(?:[.,]\d+)?)\s*kg\s*',result or '',re.I)
        if m: return float(m[1].replace(',','.'))
    return None


def local_weight_ocr(png):
    exe=shutil.which('tesseract')
    if exe:
        try:
            result=subprocess.run([exe,'stdin','stdout','--psm','7'],input=png,capture_output=True,timeout=8,check=True)
            text=result.stdout.decode('utf-8','replace').strip()
            if re.fullmatch(r'\d+(?:[.,]\d+)?\s*kg',text,re.I):return text
        except (OSError,subprocess.SubprocessError):pass
    try:
        from PIL import Image
        from io import BytesIO
        from app.main import _ocr_pil_image
        text,score=_ocr_pil_image(Image.open(BytesIO(png)))
        return text.strip() if score>=.75 else ''
    except Exception:return ''


def extract(content,ocr=None):
    results=[]
    with fitz.open(stream=content,filetype='pdf') as doc:
        for i,page in enumerate(doc):
            records=list(spans(page)); text='\n'.join(t for t,*_ in records)
            if not re.search(r'\b(?:tube|piping fabrication|pipe)\b',text,re.I):continue
            liners=[(t,b) for t,b,*_ in records if re.fullmatch(r'\d+(?:\.\d+)?\s*[- ]?inch\s+tri[- ]?clamp\s+liner',t,re.I)]
            if len(liners)!=2 or liners[0][0].casefold()!=liners[1][0].casefold():continue
            if abs(liners[0][1].y0-liners[1][1].y0)<page.rect.height*.2:continue
            vertical=[]; horizontal=[]
            for p in page.get_drawings():
                for it in p.get('items',[]):
                    if it[0]!='l':continue
                    a,b=it[1]*page.rotation_matrix,it[2]*page.rotation_matrix
                    if abs(a.x-b.x)<.3:vertical.append((a.x,*sorted((a.y,b.y))))
                    if abs(a.y-b.y)<.3:horizontal.append((a.y,*sorted((a.x,b.x))))
            nums=[]
            for t,b,raw,font in records:
                m=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:±\s*(\d+(?:\.\d+)?))?\s*',t)
                if m and b.y0>page.rect.height*.08 and b.y1<page.rect.height*.84:
                    nums.append((float(m[1]),m[2],b,t,raw))
            # Find a dimension line alongside a rotated number, and a second
            # nested baseline whose endpoints match the straight body.
            axial=[]
            for n,tol,b,t,raw in nums:
                if b.height<=b.width*1.3:continue
                for x,y0,y1 in vertical:
                    if y1-y0<page.rect.height*.18 or not (y0<(b.y0+b.y1)/2<y1) or abs(x-b.x1)>8:continue
                    axial.append((n,tol,b,t,raw,x,y0,y1))
            matches=[]
            for outer in axial:
                for body in axial:
                    if outer[0]<=body[0] or abs(outer[5]-body[5])<8:continue
                    if not (outer[6]<body[6]<body[7]<outer[7]):continue
                    scale=(body[7]-body[6])/body[0]
                    if abs((outer[7]-outer[6])/outer[0]/scale-1)>.025:continue
                    ends=[]
                    for n,tol,b,t,raw in nums:
                        if b.height<=b.width or abs(b.x1-body[5])>8:continue
                        for low,high in [(outer[6],body[6]),(body[7],outer[7])]:
                            if abs((high-low)/scale-n)<max(.5,n*.035) and abs((b.y0+b.y1)/2-(low+high)/2)<25:ends.append((n,b))
                    # Require the two distinct end labels and arithmetic closure.
                    if len(ends)!=2 or abs(outer[0]-body[0]-sum(x[0] for x in ends))>.05:continue
                    ods=[]
                    for n,tol,b,t,raw in nums:
                        if b.width<=b.height or n<=0:continue
                        for y,x0,x1 in horizontal:
                            if abs(y-b.y1)>6 or not (body[6]<y<body[7]):continue
                            if abs((x1-x0)/scale-n)>max(.8,n*.025):continue
                            # Both endpoints must be the long outer tube walls.
                            if all(any(abs(x-z)<1 and abs(lo-body[6])<2 and abs(hi-body[7])<2 for x,lo,hi in vertical) for z in (x0,x1)):
                                if b.x0<=x0+5 and b.x1>=x0-12:ods.append((n,b,t,raw))
                    if len({x[0] for x in ods})==1:matches.append((outer,body,ends,ods[0]))
            if len({(m[0][0],m[1][0],m[3][0]) for m in matches})!=1:continue
            outer,body,ends,od=matches[0]
            # Decode other title-block fonts only against a specific field grammar.
            def title_value(label, pattern, below=False):
                for t,b,_,_ in records:
                    if t.casefold()!=label.casefold():continue
                    for v,r,raw,_ in records:
                        if below:
                            near=0<=r.y0-b.y1<15 and abs(r.x0-b.x0)<12
                        else:
                            near=0<=r.x0-b.x1<35 and abs(r.y0-b.y0)<4
                        if not near:continue
                        decoded=''.join(chr(ord(c)+29) if 3<=ord(c)<=97 else c for c in raw).strip()
                        for candidate in (v,decoded):
                            if re.fullmatch(pattern,candidate,re.I):return candidate
                return ''
            material=title_value('Material:',r'AISI\s*\d{3}L?')
            pid=title_value('PID',r'\d{4,12}',True)
            revision=title_value('Release',r'\d+\.\d+',True)
            result={'page':i+1,'overall':outer[0],'tolerance':outer[1] or '', 'tube':body[0],'od':od[0],'liner':liners[0][0],'ends':[x[0] for x in ends], 'weight':_weight(page,records,ocr),'material':material, 'pid':pid, 'revision':revision, 'notes':[t for t,*_ in records if re.search(r'\b(?:butt weld|pickling|passivation|PN\d+|wall finish)\b',t,re.I)],'evidence':{k:{'text':v[3] if k!='od' else v[2],'raw':v[4] if k!='od' else v[3],'box':list(v[2] if k!='od' else v[1])} for k,v in [('overall',outer),('tube',body),('od',od)]}}
            # Use the same dimensioned view, not a different projection or assembly mass.
            y0,y1=body[6:8]
            candidates=sorted({round(x,4) for x,lo,hi in vertical if abs(lo-y0)<.15 and abs(hi-y1)<.15})
            scale=(y1-y0)/body[0]
            pairs=[]
            for left in candidates:
                for right in candidates:
                    if abs((right-left)/scale-od[0])>max(.1,od[0]*.002):continue
                    inside=[x for x in candidates if left+.08<x<right-.08]
                    if len(inside)!=2:continue
                    a,b=inside[0]-left,right-inside[1]
                    if min(a,b)<.12 or abs(a-b)>max(.02,.05*max(a,b)):continue
                    wall=od[0]*(a+b)/(2*(right-left))
                    if .3<=wall<od[0]/5:pairs.append(round(wall,2))
            if len(set(pairs))==1:result['wall_estimate']=pairs[0]
            results.append(result)
    return results[0] if len(results)==1 else None


def apply(data,result):
    if not result:return data
    d=dict(data); d['tube_vector_recovery']=result; d['manufacturing_category']='Piping';d['part_form']='Tube / Pipe';d['primary_manufacturing_type']='Tube / Pipe Fabrication';d['manufacturing_category_source']='vector_geometry_prediction'
    roles=dict(d.get('stock_role_measurements') or {})
    fields={'length_mm':('Overall length',result['overall']),'developed_length_mm':('Developed length',result['tube']),'outside_diameter_mm':('Outside diameter',result['od'])}
    dims=list(d.get('dimensions') or [])
    for key,(label,val) in fields.items():
        roles[key]={'value':val,'status':'Extracted','basis':'Printed dimension associated with vector baseline, page '+str(result['page'])}
        d[key]=val
        dims=[x for x in dims if str(x.get('label','')).lower()!=label.lower()]
        dims.append({'label':label,'value_mm':val,'callout':str(val),'page':result['page'],'quantity':1,'confidence':95,'source':'Vector-supported printed dimension','tolerance':('±'+result['tolerance']) if key=='length_mm' and result['tolerance'] else ''})
    d['dimensions']=dims;d['stock_role_measurements']=roles
    d['stock_role_conflicts']=[k for k in d.get('stock_role_conflicts',[]) if k not in fields]
    d['conflicting_fields']=[k for k in d.get('conflicting_fields',[]) if str(k).lower() not in ('length','overall length','outside diameter','developed length')]
    if result['material']:
        d['material']={'family':'Stainless Steel','grade':result['material'],'specification':''};d['material_source']='drawing_stated'
    if result.get('pid'):d['drawing_no']=result['pid']
    if result.get('revision'):d['revision']=result['revision']
    confidence=dict(d.get('confidence') or {})
    for key, value in [('drawing_no',result.get('pid')),('revision',result.get('revision')),('material',result.get('material')),('weight',result.get('weight'))]:
        if value:confidence[key]=95
    d['confidence']=confidence
    if result['weight']:
        d.update(weight_kg=result['weight'],drawing_stated_weight_kg=result['weight'],weight_source='drawing_stated')
    d['assembly_weight_includes_purchased_parts']=True
    d.pop('raw_weight_kg',None);roles.pop('raw_weight_kg',None)
    d.pop('provisional_weight_kg',None)
    d['conflicting_fields']=[k for k in d['conflicting_fields'] if not (result['weight'] and str(k).lower() in ('weight','mass','weight_kg','drawing weight'))]
    if result['weight']:d['stock_role_conflicts']=[k for k in d['stock_role_conflicts'] if k!='weight_kg']
    # Do not retain an unverified wall or bore inferred from total assembly mass.
    for key in ('thickness_mm','inside_diameter_mm'):
        if not any(x.get('source')=='Explicit printed role' and str(x.get('label','')).lower() in ({'thickness','wall thickness'} if key=='thickness_mm' else {'inside diameter','id'}) for x in dims):
            d[key]=None;roles.pop(key,None)
            aliases={'thickness_mm':('thickness','wall thickness','thk'),'inside_diameter_mm':('inside diameter','inner diameter','id','bore')}[key]
            dims[:]=[x for x in dims if str(x.get('label','')).lower() not in aliases]
    wall=result.get('wall_estimate')
    if wall and not any(k in d.get('stock_role_conflicts',[]) for k in ('thickness_mm','inside_diameter_mm')):
        od=result['od']
        # Explicit printed bore/thickness always wins; only fill missing roles.
        t=d.get('thickness_mm'); inner=d.get('inside_diameter_mm')
        if not t:
            t=round((od-inner)/2,4) if inner and 0<inner<od else wall
            d['thickness_mm']=t
            roles['thickness_mm']={'value':t,'status':'Predicted','basis':'Symmetric vector wall spacing scaled by printed OD; confirm supplier specification' if not inner else '(OD − ID) / 2'}
            d['thickness_basis']='vector wall estimate' if not inner else 'v130 derived wall'
        if not inner and 0<t<od/2:
            inner=round(od-2*t,4);d['inside_diameter_mm']=inner
            roles['inside_diameter_mm']={'value':inner,'status':'Predicted','basis':'OD − 2 × wall thickness; confirm supplier specification','formula':'pipe_id'}
    d['purchased_callouts']=[p for p in d.get('purchased_callouts',[]) if not re.search(r'tri[- ]?clamp.*liner',str(p.get('description',''))+' '+str(p.get('specification','')),re.I)]+[{'description':'Tri-Clamp liner','specification':result['liner'].split(' Tri')[0] if ' Tri' in result['liner'] else result['liner'].split(' tri')[0],'quantity':2,'source':'Two end callouts; verify MAKE/BUY'}]
    notes=list(dict.fromkeys([*(d.get('notes') or []),*result['notes']]))
    d['notes']=notes
    processes=list(d.get('manufacturing_processes') or [])
    for name,reason in [('Tube cutting','Straight tube cut length '+str(result['tube'])+' mm'),('Butt welding','Two end joints; verify WPS'),('Pickling','Drawing note'),('Passivation','Drawing note')]:
        if name in ('Pickling','Passivation','Butt welding') and not any(re.search(name.replace(' welding',' weld'),n,re.I) for n in result['notes']):continue
        if not any(name.lower() in str(p.get('process','')).lower() for p in processes):processes.append({'process':name,'reason':reason,'confidence':85})
    d['manufacturing_processes']=processes
    d['missing_or_uncertain']=list(dict.fromkeys([*(d.get('missing_or_uncertain') or []),'Tube wall thickness / ID are provisional unless printed; confirm source specification. Assembly weight includes end fittings and is not tube-only stock weight.']))
    return d
