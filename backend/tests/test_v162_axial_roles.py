from app.extraction import pilot_primary as pilot
from app.extraction.stock_roles import measurements, recover_stock_roles


def m(value, evidence):
    return dict(value=value, source='extracted', evidence=evidence)


def test_pilot_pipe_overall_is_independent_of_cut_length():
    response=pilot.map_response({'category':'Pipe / tube','description':'Tube','dimensions':{'overall_length':m(1318.5,'Page 1: axial dimension 1318.5'),'developed_length':m(1275.5,'Page 1: cut length 1275.5')}})
    result=pilot.apply({},response)
    assert result['length_mm']==1318.5
    assert result['developed_length_mm']==1275.5
    assert result['stock_role_measurements']['length_mm']['status']=='Predicted'


def test_rod_finished_dimensions_not_stock():
    result=pilot.apply({},pilot.map_response({'category':'CNC turning','description':'Solid rod','dimensions':{'overall_length':m(300,'Page 1: 300'),'finished_diameter':m(25,'Page 1: diameter 25')}}))
    assert result['length_mm']==300 and result['finished_diameter_mm']==25
    assert 'stock_length_mm' not in result and 'stock_od_mm' not in result


def test_explicit_native_roles(monkeypatch):
    from app.extraction import product_regions
    monkeypatch.setattr(product_regions,'source_text',lambda *a:('Overall axial length: 1200 mm\nTube cut length: 1100 mm','','',[]))
    result=recover_stock_roles({'manufacturing_category':'Piping','part_form':'Straight tube'},b'', 'test.png')
    assert result['stock_role_measurements']['length_mm']['value']==1200
    assert result['stock_role_measurements']['developed_length_mm']['value']==1100
    assert measurements('Overall length: 2 in','length_mm')==[50.8]
    assert not measurements('Hole diameter: 25 mm','finished_diameter_mm')
