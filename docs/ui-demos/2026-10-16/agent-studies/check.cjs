const {chromium}=require('/Users/a1/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs');const assert=require('assert/strict');
const out='docs/ui-demos/2026-10-16/agent-studies/';
(async()=>{
 const b=await chromium.launch({headless:true,channel:'chrome'});
 const checks=[],errors=[],unexpected=[];
 try{
  const p=await b.newPage({viewport:{width:1440,height:940},deviceScaleFactor:1});
  p.on('pageerror',e=>errors.push(e.message));
  p.on('request',r=>{if(r.url().includes('/api/')||(!r.url().startsWith('http://127.0.0.1:8767/')&&!r.url().startsWith('blob:')&&!r.url().startsWith('file:')))unexpected.push(r.url());});
  for(const variant of ['task','canvas','session']){
   await p.setViewportSize({width:1440,height:940});await p.goto('http://127.0.0.1:8767/agent-studies/'+variant+'.html');await p.waitForLoadState('networkidle');
   assert.equal(await p.locator('.graph-node').count(),5,variant+' nodes');assert.equal(await p.locator('.edge').count(),4);
   await p.screenshot({path:out+variant+'.png',fullPage:true,animations:'disabled'});
   assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
   await p.locator('.graph-node[data-select="M101"]').click();assert((await p.locator('.inspector').innerText()).includes('2026-10-08'));
   if(variant==='canvas')assert.equal(await p.locator('.material-board .source-section.focused').getAttribute('id'),'source-1');
   await p.locator('.graph-node[data-select="D102"]').focus();await p.keyboard.press('Enter');assert((await p.locator('.inspector').innerText()).includes('显微镜'));
   await p.getByRole('button',{name:'放大',exact:true}).click();assert.equal(await p.locator('#zoom-value').innerText(),'115%');await p.getByRole('button',{name:'适应画布'}).click();assert.equal(await p.locator('#zoom-value').innerText(),'100%');
   const g=await p.locator('.graph').boundingBox();await p.mouse.move(g.x+25,g.y+15);await p.mouse.down();await p.mouse.move(g.x+80,g.y+35);await p.mouse.up();assert(!(await p.locator('#graph-inner').getAttribute('transform')).startsWith('translate(0 0)'));await p.getByRole('button',{name:'适应画布'}).click();
   await p.locator('[data-mode="ontology"]').click();assert.equal(await p.locator('.graph-node').count(),4);assert.equal(await p.locator('.edge').count(),3);await p.locator('[data-mode="instance"]').click();
   await p.getByRole('tab',{name:/实例/}).click();await p.getByRole('textbox',{name:'搜索实例'}).fill('D102');assert.equal(await p.locator('tbody tr').count(),1);await p.locator('tbody tr').click();assert.equal(await p.locator('.graph-node.selected').getAttribute('data-select'),'D102');
   await p.getByRole('tab',{name:/能力问题/}).click();assert.equal(await p.locator('.question').count(),3);assert((await p.locator('.question').last().innerText()).includes('材料未提供'));
   await p.getByRole('tab',{name:/校验/}).click();assert((await p.locator('.issue').innerText()).includes('partial'));
   await p.getByRole('tab',{name:'关系图',exact:true}).focus();await p.keyboard.press('ArrowRight');assert.equal(await p.getByRole('tab',{name:/实例/}).getAttribute('aria-selected'),'true');
   await p.getByRole('tab',{name:'关系图',exact:true}).click();
   await p.locator('.cite-link').click();
   if(variant==='task'){assert(await p.locator('dialog').isVisible());await p.keyboard.press('Escape');}
   if(variant==='canvas')assert.equal(await p.locator('.material-board .source-section.focused').getAttribute('id'),'source-0');
   if(variant==='session')assert((await p.locator('#context-content').innerText()).includes('设备 D102 是一台显微镜'));
   await p.locator('[data-action="settings"]:visible').first().click();await p.locator('#cq-mode').selectOption('manual');await p.locator('#cq-number').fill('4');await p.getByRole('button',{name:'应用到预览'}).click();assert(!(await p.locator('dialog').isVisible()));
   await p.locator('#prompt').fill('我自己的文本草稿。');await p.getByRole('button',{name:'预览提交',exact:true}).click();assert((await p.locator('.draft-receipt').innerText()).includes('未发送模型请求'));assert.equal(await p.locator('.graph-node').count(),5);
   const dl=p.waitForEvent('download');await p.locator('[data-action="export"]:visible').first().click();const file=await dl;const data=JSON.parse(fs.readFileSync(await file.path()));assert.equal(data.demo,true);assert.equal(data.entities.length,5);assert.equal(data.relations.length,4);
   if(variant==='canvas'){await p.locator('[data-action="steps"]').click();assert(await p.locator('dialog details').getAttribute('open')!==null);await p.keyboard.press('Escape');}
   else{const details=p.locator('.stage-box');const open=await details.getAttribute('open');await details.locator('summary').click();assert.notEqual(await details.getAttribute('open'),open);}
   for(const [width,height] of [[1280,900],[1024,900],[768,900],[390,844]]){
    await p.setViewportSize({width,height});assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,variant+' horizontal overflow at '+width);
   }
   await p.goto('http://127.0.0.1:8767/agent-studies/'+variant+'.html');await p.screenshot({path:out+variant+'-mobile.png',fullPage:true,animations:'disabled'});
   await p.locator('.graph-node[data-select="M101"]').click();
   if(variant==='task')assert((await p.locator('.inspector').innerText()).includes('2026-10-08'));
   else{assert(await p.locator('dialog').isVisible());assert((await p.locator('dialog').innerText()).includes('2026-10-08'));await p.keyboard.press('Escape');}
   checks.push({variant,passed:['5 desktop viewports including 390px mobile','node selection, keyboard, evidence and properties','graph type, zoom, pan and reset','instance search and table selection','CQ source coverage and partial warning','tabs keyboard navigation and settings','draft boundary and valid JSON download','stage disclosure and mobile inspector']});
  }
  await p.setViewportSize({width:1440,height:940});await p.goto('http://127.0.0.1:8767/agent-studies/');assert.equal(await p.locator('.choice').count(),3);await p.screenshot({path:out+'gallery.png',fullPage:true,animations:'disabled'});
  for(const v of ['task','canvas','session']){await p.goto('file://'+process.cwd()+'/'+out+v+'.html');assert.equal(await p.locator('.graph-node').count(),5,'standalone '+v);}
  assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);
  fs.writeFileSync(out+'checks.json',JSON.stringify({checks,standalone:'All 3 HTML files run via file:// without a server',javascriptErrors:errors,externalOrApiRequests:unexpected},null,2));
  console.log('PASS: 3 independent HTML demos, interactions, 5 viewports, file:// operation, no JS errors or external/API requests.');
 }finally{await b.close();}
})().catch(e=>{console.error(e);process.exit(1)});
