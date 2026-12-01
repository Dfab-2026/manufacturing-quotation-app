import pytest
from app.extraction.stock_roles import measurements, recover_stock_roles
from app.extraction.cloud_providers import sanitize
from app.manufacturing_learning import clean_expected

@pytest.mark.parametrize('key,text,expected',[
 ('flat_length_mm','Flat pattern length 1.2 m',1200),('flat_width_mm','Developed blank width 50 cm',500),
 ('blank_area_mm2','Gross blank area 2 m²',2000000),('stock_od_mm','Stock OD 2 in',50.8),
 ('stock_id_mm','Stock bore 0 mm',0),('stock_length_mm','Billet length 100 mm',100),
 ('stock_height_mm','Raw block thickness 25 mm',25),('member_length_mm','Total member cut length 3 m',3000),
 ('mass_per_m_kg','Section mass 2.5 kg/m',2.5),('cross_section_mm2','Profile area 3 cm²',300),
 ('shell_blank_area_mm2','Shell blank area 1 m²',1000000),('other_components_weight_kg','Other components raw weight 2 kg',2),
 ('other_components_weight_kg','Other components raw weight 0 kg',0),('volume_mm3','Finished solid volume 20 cm³',20000),
 ('casting_yield_pct','Casting yield 80%',80),('feedstock_yield_pct','Feedstock yield 80%',80),
 ('component_count','Total component count 5',5),('raw_weight_kg','Raw stock weight 5000 g',5),
])
def test_role_units(key,text,expected):
 assert measurements(text,key)==[expected]

@pytest.mark.parametrize('key,text',[
 ('blank_area_mm2','Surface area 500 mm²'),('raw_weight_kg','Finished weight 2 kg'),
 ('stock_od_mm','Flange outside diameter 100 mm'),('casting_yield_pct','Casting yield 120%'),
 ('volume_mm3','Bounding box volume 50 cm³'),('feedstock_yield_pct','Feedstock yield 50'),
 ('stock_length_mm','Revision stock length 100 mm'),('mass_per_m_kg','Section mass 3 kg'),
])
def test_reject_wrong_role_or_units(key,text):
 assert measurements(text,key)==[]

def test_model_cannot_report_wrong_conversion():
 key='volume_mm3'; candidate={key:20,'evidence':[{'field':key,'value':'20 mm3','callout':'Finished solid volume 20 cm³','page':1}]}
 assert key not in sanitize(candidate,'Gemini')
 candidate[key]=20000
 assert sanitize(candidate,'Gemini')[key]==20000

def test_new_verified_sample_fields():
 assert clean_expected({'shell_blank_area_mm2':1000,'other_components_weight_kg':0,'feedstock_yield_pct':90})['other_components_weight_kg']==0
 with pytest.raises(ValueError): clean_expected({'feedstock_yield_pct':110})

def test_same_section_compatibility_reaches_review(monkeypatch):
 from app.extraction import product_regions
 monkeypatch.setattr(product_regions,'source_text',lambda *_:('','','',0))
 monkeypatch.setattr(product_regions,'native_regions',lambda *_:[])
 d={'manufacturing_category':'Piping','description':'Round tube','dimensions':[{'label':'OD','value_mm':50,'page':0},{'label':'ID','value_mm':44,'page':1}]}
 recover_stock_roles(d,b'', 'pipe.pdf')
 assert {'outside_diameter_mm','inside_diameter_mm'}<=set(d['stock_role_conflicts'])
 d['dimensions'][1]['page']=0
 recover_stock_roles(d,b'', 'pipe.pdf')
 assert d['stock_role_measurements']['inside_diameter_mm']['value']==44

def test_diameter_dedup_preserves_distinct_sections():
 from app.extraction.dimension_cleanup import clean_dimensions
 rows=[{'label':'OD','value_mm':50,'page':0,'section_id':'A'},{'label':'OD','value_mm':50,'page':1,'section_id':'B'}]
 assert len(clean_dimensions(rows))==2
