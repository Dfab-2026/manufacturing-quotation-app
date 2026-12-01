import test from 'node:test';
import assert from 'node:assert/strict';
import {stockWeight,stockDensity,matchingRate,reviewedMaterialRows,stockValue} from '../lib/reviewCosting.ts';
const drawing={drawing_no:'TEST',revision:'R1',description:'test',material:'316SS',thickness_mm:2,weight_kg:1,quantity:10,notes:[]};
const rate=(grade,price,unit='kg')=>({id:grade,category:'MATERIAL',name:'Stainless Steel',grade,price,unit,active:true,critical_score:100,notes:'',updated_at:''});
const rates=[rate('AISI 316',300),rate('AISI 316L',350)];
const d=(fields)=>({manufacturing_review_fields:fields});
test('sheet stock weight uses developed area not formed envelope',()=>{assert.equal(stockWeight(d({flat_length_mm:'1000',flat_width_mm:'500'}),drawing,'Sheet Metal',8000),8);assert.equal(stockWeight(d({length_mm:'1000',width_mm:'500'}),drawing,'Sheet Metal',8000),null);});
test('pipe uses developed length and consistent wall',()=>{const data=d({outside_diameter_mm:'76.2',inside_diameter_mm:'72.2',developed_length_mm:'1000'});assert.ok(Math.abs(stockWeight(data,drawing,'Piping',8000)-3.7297)<.001);assert.equal(stockWeight(data,{...drawing,thickness_mm:3},'Piping',8000),null);});
test('turning solid stock needs explicit zero bore',()=>{assert.equal(stockWeight(d({stock_od_mm:'40',stock_length_mm:'100'}),drawing,'Turning',8000),null);assert.ok(stockWeight(d({stock_od_mm:'40',stock_id_mm:'0',stock_length_mm:'100'}),drawing,'Turning',8000)>1);});
test('grade aliases never confuse 316 with 316L or per-piece rates',()=>{assert.equal(matchingRate(rates,'316SS').price,300);assert.equal(matchingRate(rates,'SS316L').price,350);assert.equal(matchingRate([rate('AISI 316',300,'piece')],'316SS'),undefined);assert.equal(matchingRate([...rates,rate('AISI 316',500)],'316SS'),undefined);});
test('manual stock mass updates quantity and cost without stale row',()=>{const rows=reviewedMaterialRows([],d({raw_weight_kg:'5'}),drawing,'Piping','Complete manufacturing',rates,8000);assert.equal(rows[0].cost,15000);const next=reviewedMaterialRows(rows,d({raw_weight_kg:'6'}),{...drawing,quantity:2,material:'SS316L'},'Piping','Complete manufacturing',rates,8000);assert.equal(next[0].cost,4200);assert.equal(next.length,1);});
test('welding-only excludes material; missing rate remains unresolved',()=>{const rows=reviewedMaterialRows([],d({raw_weight_kg:'5'}),drawing,'Piping','Complete manufacturing',[],8000);assert.equal(rows[0].rate,0);assert.match(rows[0].rateSource,/not configured/);assert.equal(reviewedMaterialRows(rows,{},drawing,'Piping','Welding only',rates,8000).length,0);});
test('unknown density does not invent material weight; manual value takes precedence',()=>{assert.equal(stockDensity('unknown'),0);assert.equal(stockWeight(d({flat_length_mm:'1000',flat_width_mm:'500'}),drawing,'Sheet Metal',0),null);assert.equal(stockValue({manufacturing_review_fields:{length_mm:''},length_mm:100},'length_mm'),'');});
test('named extracted dimensions populate required fields, generic dimensions stay blank',()=>{
  const data={dimensions:[{label:'Overall length',value_mm:500},{label:'Outside diameter',value_mm:76.2},{label:'Flat pattern width',value_mm:100},{label:'Dimension',value_mm:5000}]};
  assert.equal(stockValue(data,'length_mm'),'500');assert.equal(stockValue(data,'outside_diameter_mm'),'76.2');assert.equal(stockValue(data,'flat_width_mm'),'100');assert.equal(stockValue(data,'developed_length_mm'),'');
  assert.equal(stockValue({dimensions:[{label:'Outside diameter',value_mm:76.2},{label:'OD',value_mm:60}]},'outside_diameter_mm'),'');
});
test('STEP explicit axes and stock units populate without fabricated values',()=>{
  assert.equal(stockValue({cad_geometry:{dimensions_mm:{x:165,y:188,z:20}}},'height_mm'),'20');
  assert.equal(stockValue({stock_id_mm:0},'stock_id_mm'),'0');
  assert.equal(stockValue({blank_area_mm2:50000},'blank_area_mm2'),'50000');
  assert.equal(stockValue({dimensions:[{label:'Developed blank area',value_mm:50000}]},'blank_area_mm2'),'');
});
test('machining blocks, billets, structural and extruded stock formulas',()=>{
 assert.equal(stockWeight(d({stock_length_mm:'100',stock_width_mm:'50',stock_height_mm:'20'}),drawing,'CNC Machining',8000),.8);
 assert.ok(Math.abs(stockWeight(d({stock_od_mm:'100',stock_id_mm:'0',stock_length_mm:'100'}),drawing,'Forging',8000)-6.283185)<.000001);
 assert.equal(stockWeight(d({member_length_mm:'3000',mass_per_m_kg:'2.5'}),drawing,'Structural Fabrication',8000),7.5);
 assert.equal(stockWeight(d({cross_section_mm2:'100',developed_length_mm:'2000'}),drawing,'Extrusion',8000),1.6);
 assert.equal(stockWeight(d({length_mm:'1000',width_mm:'500'}),drawing,'Plate Fabrication',8000),8);
});
test('vessel requires full material basis, additive and casting require stated yields',()=>{
 assert.equal(stockWeight(d({shell_diameter_mm:'1000',shell_length_mm:'1000'}),drawing,'Pressure Vessel & Tank',8000),null);
 assert.equal(stockWeight(d({shell_blank_area_mm2:'1000000'}),drawing,'Pressure Vessel & Tank',8000),null);
 assert.equal(stockWeight(d({shell_blank_area_mm2:'1000000',other_components_weight_kg:'2'}),drawing,'Pressure Vessel & Tank',8000),18);
 assert.equal(stockWeight(d({shell_blank_area_mm2:'1000000',other_components_weight_kg:'0'}),drawing,'Pressure Vessel & Tank',8000),16);
 assert.equal(stockWeight(d({weight_kg:'4',casting_yield_pct:'80'}),drawing,'Casting',8000),5);
 assert.equal(stockWeight(d({volume_mm3:'500000',feedstock_yield_pct:'80'}),{...drawing,weight_kg:0},'Additive Manufacturing',8000),5);
 assert.equal(stockWeight(d({volume_mm3:'500000'}),{...drawing,weight_kg:0},'Additive Manufacturing',8000),null);
});
test('conflicting automatic measurements and intentionally cleared fields stay blank',()=>{
 assert.equal(stockValue({raw_weight_kg:5,conflicting_fields:['Purchasing weight']},'raw_weight_kg'),'');
 assert.equal(stockValue({stock_role_conflicts:['outside_diameter_mm'],dimensions:[{label:'OD',value_mm:50}]},'outside_diameter_mm'),'');
 assert.equal(stockValue({stock_role_conflicts:['outside_diameter_mm'],manufacturing_review_fields:{outside_diameter_mm:'60'}},'outside_diameter_mm'),'60');
});
test('cleared pipe bore is not silently restored by the costing engine',()=>{
 const data=d({outside_diameter_mm:'76.2',inside_diameter_mm:'',developed_length_mm:'1000'});
 assert.equal(stockWeight(data,drawing,'Piping',8000),null);
});
