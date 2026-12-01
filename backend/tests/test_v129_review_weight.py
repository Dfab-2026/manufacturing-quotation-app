from app.extraction import cloud_providers as cloud
import pytest

@pytest.mark.parametrize('callout,kg',[('WEIGHT: 2.4 kg',2.4),('MASS (kg): 2.4',2.4),('Weight: 2400 g',2.4),('Weight: 1 lb',.45359237),('2.4 kg',2.4)])
def test_visual_weight_citation_keeps_candidate_separate(callout,kg):
    raw={'weight_kg':kg,'evidence':[{'field':'weight_kg','value':f'{kg} kg','callout':callout,'page':1}]}
    result,changed=cloud.combine({},raw,'OpenAI')
    assert changed and result['drawing_weight_candidate_kg']==kg
    assert result['weight_source']=='ai_candidate_review_required'
    assert 'drawing_stated_weight_kg' not in result

@pytest.mark.parametrize('callout',['Weight: 9 kg','Raw weight: 2.4 kg','Total weight: 2.4 kg','2.4 kg/m','Weight: 2.4'])
def test_ambiguous_or_wrong_visual_citation_is_not_printed(callout):
    raw={'weight_kg':2.4,'evidence':[{'field':'weight_kg','value':'2.4 kg','callout':callout,'page':1}]}
    result,_=cloud.combine({},raw,'OpenAI')
    assert 'drawing_weight_candidate_kg' not in result and 'weight_kg' not in result

def test_native_weight_remains_unchanged_on_disagreement():
    raw={'weight_kg':2.4,'evidence':[{'field':'weight_kg','value':'2.4 kg','callout':'Weight 2.4 kg','page':1}]}
    result,_=cloud.combine({'weight_kg':1.2,'drawing_stated_weight_kg':1.2,'weight_source':'drawing_stated'},raw,'OpenAI')
    assert result['weight_kg']==1.2 and result['drawing_stated_weight_kg']==1.2
    assert result['drawing_weight_candidate_kg']==2.4 and 'Weight' in result['conflicting_fields']
