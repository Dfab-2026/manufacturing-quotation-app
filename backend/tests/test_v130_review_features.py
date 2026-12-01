from app.extraction.cloud_providers import sanitize
from app.extraction.openai_reader import schema


def test_purchased_hardware_visual_evidence():
    assert 'purchased_callouts' in schema()['properties']
    candidate={'purchased_callouts':[
        {'description':'Bolt','specification':'M8 x 25','quantity':4,'callout':'4 Nos M8 x 25 bolts','page':1},
        {'description':'Bolt','specification':'M8','quantity':4,'callout':'4 Nos bolt holes','page':1},
        {'description':'Bolt','specification':'M8','quantity':7,'callout':'4 Nos M8 bolts','page':1},
    ]}
    result=sanitize(candidate,'OpenAI')['purchased_callouts']
    assert len(result)==1
    assert result[0]['quantity']==4 and result[0]['specification']=='M8 x 25'
