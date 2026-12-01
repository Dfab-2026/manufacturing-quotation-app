from app.extraction.category_reanalysis import apply_initial_formulas
from app.extraction.tube_recovery import apply

def test_initial_formula_does_not_change_classification_or_manual_flags():
    src={'manufacturing_category':'Piping','part_form':'Tube / Pipe','outside_diameter_mm':100,'thickness_mm':2}
    out=apply_initial_formulas(src)
    assert out['inside_diameter_mm']==96
    assert out['stock_role_measurements']['inside_diameter_mm']['status']=='Predicted'
    assert 'category_reanalysis' not in out and 'manual_review_fields' not in out
    assert 'inside_diameter_mm' not in src

def test_vector_prediction_requires_wall_evidence():
    base={'page':1,'overall':100,'tube':90,'od':20,'tolerance':'','material':'AISI 316','pid':'','revision':'','weight':1,'liner':'1-Inch Tri-Clamp Liner','notes':[]}
    out=apply({},base)
    assert out['inside_diameter_mm'] is None and out['thickness_mm'] is None
    out=apply({},dict(base,wall_estimate=1))
    assert out['inside_diameter_mm']==18 and out['thickness_mm']==1
    assert out['stock_role_measurements']['thickness_mm']['status']=='Predicted'
