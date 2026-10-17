// Display labels are derived; graph endpoint identity and original input stay intact.
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),assert=require('node:assert/strict');
const context=vm.createContext({console});
const root=path.join(__dirname,'../cq2linkml/static/studio');
vm.runInContext(fs.readFileSync(path.join(root,'language.js'),'utf8'),context);
const input={intermediate_model:{classes:[{id:'Terrain',label:'Terrain',definition:'A landform.'},{id:'TerrainRegion',label:'TerrainRegion'}],object_properties:[{id:'locatedIn',domain:'TerrainRegion',range:'Terrain'}],data_properties:[{id:'name',domain:'Terrain'},{id:'name',domain:'TerrainRegion'}]},display_labels:{terms:{
 '["class","","Terrain"]':{zh:'地形类型',en:'Terrain',definition_zh:'地表的形态类型。',definition_en:'A landform.'},
 '["class","","TerrainRegion"]':{zh:'地形区',en:'Terrain region'},
 '["object","TerrainRegion","locatedIn"]':{zh:'位于',en:'located in'},
 '["data","Terrain","name"]':{zh:'类型名称',en:'name'},
 '["data","TerrainRegion","name"]':{zh:'地区名称',en:'name'}
}}};
const before=JSON.stringify(input),zh=context.StudioLanguage.create(input,'zh'),en=context.StudioLanguage.create(input,'en');
assert.equal(zh.className('Terrain'),'地形类型');
assert.equal(zh.property('data','Terrain','name'),'类型名称');
assert.equal(zh.property('data','TerrainRegion','name'),'地区名称');
assert.equal(zh.property('object','TerrainRegion','locatedIn'),'位于');
assert.equal(zh.definition('class','','Terrain','A landform.'),'地表的形态类型。');
assert.equal(en.className('TerrainRegion'),'Terrain region');
assert.equal(zh.className('Missing'),'中文名称待补齐');
assert(!/[A-Za-z]/.test(zh.prose('TerrainRegion 与 Missing 发生冲突。')));
assert(zh.searchClass('TerrainRegion').includes('Terrain region'));
assert.equal(JSON.stringify(input),before);
vm.runInContext(fs.readFileSync(path.join(root,'graph.js'),'utf8'),context);
input.instances={entities:[{entity_id:'R1',class_name:'TerrainRegion',label:'青藏高原'},{entity_id:'T1',class_name:'Terrain',label:'高原'}],relations:[{source_id:'R1',property_name:'locatedIn',target_id:'T1'}]};
const graph=context.StudioGraph.build(input,'instances',{language:'zh'});
assert.equal(graph.nodes[0].typeLabel,'地形区');assert.equal(graph.edges[0].label,'位于');
assert.equal(graph.nodes[0].id,'R1');assert.equal(graph.nodes[0].label,'青藏高原');
const issueDisplay=context.StudioLanguage.create({display_labels:{terms:{
 '["class","","Terrain"]':{zh:'地形'},
 '["class","","TerrainRegion"]':{zh:'地形区'},
 '["data","TerrainRegion","elevation"]':{zh:'海拔'},
 '["data","Terrain","name"]':{zh:'名称'},
 '["data","TerrainRegion","name"]':{zh:'名称'}
}}},'zh');
const conflict=issueDisplay.issue({element:'TerrainRegion.elevation',reason:"range 冲突：'float' vs 'string'",conflict_type:'data_property_range_conflict',candidates:['float','string']});
assert(conflict.title.includes('地形区')&&conflict.title.includes('海拔'));
assert(conflict.reason.includes('小数')&&conflict.reason.includes('文本'));
assert(!conflict.reason.includes('请展开完整技术记录'));
const shared=issueDisplay.issue({element:'一致性校验',reason:"数据属性 name 出现在多个 domain 中：{'Terrain', 'TerrainRegion'}。"});
assert(shared.reason.includes('名称')&&shared.reason.includes('地形')&&shared.reason.includes('地形区'));
assert(shared.reason.includes('不一定是错误'));
for(const item of [conflict,shared])assert(!/[A-Za-z]/.test(item.title+item.reason));
console.log('PASS display language: scoped names, definitions, strict Chinese fallback, bilingual search, graph labels and stable identity');
