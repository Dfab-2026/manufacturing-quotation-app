from app.extraction.openai_reader import validated_roles
from app.extraction.category_reanalysis import category_focus


def test_unlabelled_axial_callout_requires_same_page_named_dimension():
    c={'provider_requested_category':'Piping','length_mm':1318.5,'evidence':[{'field':'length_mm','callout':'1318.5','page':1}], 'dimensions':[{'label':'Overall axial length','value_mm':1318.5,'callout':'1318.5','page':1}]}
    assert validated_roles(c)['length_mm']['status']=='Predicted'
    assert not validated_roles({**c,'dimensions':[dict(c['dimensions'][0],page=2)]})
    assert not validated_roles({**c,'dimensions':[dict(c['dimensions'][0],label='Hole diameter')]})
    assert not validated_roles({**c,'length_mm':100})
    assert not validated_roles({**c,'provider_requested_category':'Sheet Metal'})


def test_finished_rod_diameter_not_purchasing_stock():
    c={'provider_requested_category':'Turning','finished_diameter_mm':25,'stock_od_mm':25,'evidence':[{'field':'finished_diameter_mm','callout':'Ø25','page':1},{'field':'stock_od_mm','callout':'Ø25','page':1}], 'dimensions':[{'label':'Finished rod diameter','value_mm':25,'callout':'Ø25','page':1}]}
    assert validated_roles(c)['finished_diameter_mm']['value']==25
    assert 'stock_od_mm' not in validated_roles(c)
    assert not validated_roles({**c,'provider_requested_category':'Piping'})
    assert 'every field' in category_focus('Turning')
