// Exercise service boundaries with real Response objects and an in-memory store.
const assert = require('node:assert/strict');
const {createClient} = require('../cq2linkml/static/studio/api.js');
const {createStore} = require('../cq2linkml/static/studio/preferences.js');

const defaults = {theme:'light', sidebar:true, defaultId:'unit', cqCount:2,
  resultLanguage:'zh', providers:[{id:'unit', name:'测试', protocol:'openai', baseUrl:'https://example.test', model:'unit'}]};
const memory = () => {
  const values = new Map();
  return {values, getItem:key=>values.get(key)??null,
    setItem:(key,value)=>values.set(key,value), removeItem:key=>values.delete(key)};
};

(async () => {
  assert.deepEqual(await createClient(async()=>new Response('{"run_id":"one"}')).request('/api/run'), {run_id:'one'});
  await assert.rejects(createClient(async()=>new Response('{"detail":"任务不存在"}', {status:404})).request('/missing'),
    error=>error.status===404 && error.message==='任务不存在');
  await assert.rejects(createClient(async()=>new Response('<html>failed</html>', {status:503})).request('/failed'),
    error=>error.status===503 && error.message.includes('503'));
  await assert.rejects(createClient(async()=>{throw new TypeError('network failed');}).request('/offline'), /network failed/);

  const storage=memory(), store=createStore(storage);
  const prefs={...defaults,theme:'dark',resultLanguage:'en',api_key:'test-secret',result:{private:'task'},
    providers:[{...defaults.providers[0],apiKey:'test-secret'}]};
  store.save(prefs);
  assert(!storage.getItem('ontology-studio-ui-v2').includes('test-secret'));
  assert(!storage.getItem('ontology-studio-ui-v2').includes('private'));
  assert.deepEqual(store.load(defaults), {...defaults,theme:'dark',resultLanguage:'en'});
  store.rememberRun('abc');assert.equal(store.lastRunId(),'abc');
  storage.setItem('lastResult','private');storage.setItem('lastRunId','legacy');
  store.rememberRun(null);assert.equal(store.lastRunId(),null);assert.equal(storage.getItem('lastResult'),null);

  const legacy=memory();legacy.setItem('ontology-claude-demo-v1', JSON.stringify({theme:'dark',cqCount:5}));
  assert.equal(createStore(legacy).load(defaults).cqCount,5);
  legacy.setItem('ontology-studio-ui-v2','{invalid');
  assert.deepEqual(createStore(legacy).load(defaults),defaults);
  legacy.setItem('ontology-studio-ui-v2',JSON.stringify({theme:'invalid',sidebar:0,cqCount:900,
    defaultId:'missing',providers:[{id:'broken'}],resultLanguage:'de'}));
  assert.deepEqual(createStore(legacy).load(defaults),defaults);
  const unavailable=createStore(undefined);
  assert.deepEqual(unavailable.load(defaults),defaults);assert.equal(unavailable.lastRunId(),null);
  assert.doesNotThrow(()=>{unavailable.save(defaults);unavailable.rememberRun('abc');});
  assert.deepEqual(defaults.providers,[{id:'unit',name:'测试',protocol:'openai',baseUrl:'https://example.test',model:'unit'}]);
  console.log('PASS API errors, preferences whitelist, legacy migration, corrupt/blocked storage and task memory');
})().catch(error=>{console.error(error);process.exit(1);});
