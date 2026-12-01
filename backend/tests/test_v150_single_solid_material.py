from app.main import CadAnalysisReq, analyze_cad


def test_named_single_solid_is_not_an_assembly_and_has_cost_weight():
    result = analyze_cad(CadAnalysisReq(filename='316SS block.step',file_hash='v150-solid',format='STEP',parser_status='parsed',part_count=1,mesh_count=1,triangle_count=100,dimensions_mm={'x':100,'y':100,'z':100},volume_mm3=5.684/7.98e-6,component_names=['BLOCK','PRODUCT'],shape_hint='prismatic_like',step_metadata={'material_text':'AISI 316'}))
    assert result['ai_raw']['assembly_parts'] == []
    assert abs(result['drawing'].weight_kg-5.684)<1e-6
    material=next(r for r in result['rows'] if (r.category if hasattr(r,'category') else r['category'])=='MATERIAL')
    assert abs((material.costingQty if hasattr(material,'costingQty') else material['costingQty'])-5.684)<1e-6
    assert result['ai_raw']['cad_geometry']['component_names']==['BLOCK','PRODUCT']
