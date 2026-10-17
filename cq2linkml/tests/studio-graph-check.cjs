// Data identity and geometry tests. No server, API credentials or model calls.
const fs=require('node:fs'),vm=require('node:vm'),path=require('node:path'),assert=require('node:assert/strict');
const context=vm.createContext({console,structuredClone});
for(const name of ['vendor/dagre.min.js','graph.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,'../cq2linkml/static/studio',name),'utf8'),context,{filename:name});
const graph=context.StudioGraph,plain=value=>JSON.parse(JSON.stringify(value));
let groups=0;
const entities=[{entity_id:'A',class_name:'One',label:'甲',attributes:[{attr_name:'name',value:'甲'}],evidence_quote:'原文甲'},{entity_id:'A',class_name:'Two',label:'乙'},{entity_id:'B',class_name:'One',label:'丙'},{entity_id:'C',class_name:'One',label:'孤立节点'}];
const relations=[
 {source_id:'A',source_class:'One',property_name:'first',target_id:'B',target_class:'One',evidence_quote:'甲指向丙'},
 {source_id:'A',source_class:'Two',property_name:'second',target_id:'B'},
 {source_id:'B',property_name:'self',target_id:'B'},
 {source_id:'A',property_name:'ambiguous',target_id:'B'},
 {source_id:'A',source_class:'Wrong',property_name:'wrongType',target_id:'B'},
 {source_id:'B',property_name:'missing',target_id:'UNKNOWN'},
 {source_id:'B',property_name:'reverse',target_id:'A',target_class:'One'},
 {source_id:'A',source_class:'One',property_name:'parallel',target_id:'B'},
];
const built=graph.build({instances:{entities,relations}});
assert.equal(built.nodes.length,4);assert.equal(built.edges.length,5);assert.equal(built.omitted.length,3);
assert.notEqual(built.nodes[0].key,built.nodes[1].key);assert.equal(built.edges[0].source,built.nodes[0].key);assert.equal(built.edges[1].source,built.nodes[1].key);
assert.deepEqual(plain(built.nodes[0].quotes),['原文甲']);assert.deepEqual(plain(built.edges[0].quotes),['甲指向丙']);assert.equal(built.nodes[0].attributes[0].value,'甲');groups++;
function boundary(point,node){const dx=Math.abs(point.x-node.x),dy=Math.abs(point.y-node.y);return (Math.abs(dx-node.width/2)<.001&&dy<=node.height/2+.001)||(Math.abs(dy-node.height/2)<.001&&dx<=node.width/2+.001);}
for(const direction of ['LR','TB']){
 const laid=graph.layout(built,direction);assert(Number.isFinite(laid.width)&&laid.width>0);assert(Number.isFinite(laid.height)&&laid.height>0);
 for(const n of laid.nodes){assert(Number.isFinite(n.x)&&Number.isFinite(n.y));assert(n.x-n.width/2>=0&&n.y-n.height/2>=0);}
 for(const e of laid.edges){assert(e.points.length>=2);assert(e.points.every(p=>Number.isFinite(p.x)&&Number.isFinite(p.y)));assert(boundary(e.points[0],laid.nodes.find(n=>n.key===e.source)));assert(boundary(e.points.at(-1),laid.nodes.find(n=>n.key===e.target)));}
 assert.equal(laid.edges.length,5);assert.equal(new Set(laid.edges.map(e=>e.key)).size,5);
}groups++;
const ontology={intermediate_model:{classes:[{id:'One',label:'甲类',evidence_ids:['S1']},{id:'Two',label:'乙类'}],object_properties:[{id:'sameName',domain:'One',range:'Two'},{id:'sameName',domain:'Two',range:'One'},{id:'self',domain:'One',range:'One'},{id:'dangling',domain:'One',range:'NonExistentClass'}],data_properties:[{id:'name',domain:'One',datatype:'string'},{id:'name',domain:'Two',datatype:'string'}]}};
const im=graph.build(ontology,'ontology');assert.equal(im.nodes.length,2);assert.equal(im.edges.length,3);assert.equal(im.omitted.length,1);assert(!im.nodes.some(n=>n.id==='NonExistentClass'));assert.equal(im.nodes[0].attributes.length,1);assert.deepEqual(plain(im.nodes[0].segments),['S1']);assert.notEqual(im.edges[0].key,im.edges[1].key);groups++;
for(const input of [{},{instances:{entities:[],relations:[]}},{extraction:{entities:[],relations:[]}}]){const m=graph.layout(graph.build(input));assert.equal(m.nodes.length,0);assert.equal(m.width,0);assert.equal(m.height,0);}
assert.equal(graph.build({extraction:{entities:[entities[0]],relations:[]}}).nodes.length,1);groups++;
const many={instances:{entities:Array.from({length:80},(_,i)=>({entity_id:'N'+i,class_name:'Node'})),relations:Array.from({length:60},(_,i)=>({source_id:'N'+i,property_name:'next',target_id:'N'+((i+1)%60)}))}};
const large=graph.layout(graph.build(many));assert.equal(large.nodes.length,80);assert.equal(large.edges.length,60);assert(large.edges.every(e=>e.points.every(p=>Number.isFinite(p.x)&&Number.isFinite(p.y))));groups++;
console.log('PASS',groups,'graph data/geometry groups: class-scoped IDs, ambiguous/missing endpoints, cycles, self loops, parallel links, isolated nodes, ontology evidence, empty/fallback/80-node inputs');
