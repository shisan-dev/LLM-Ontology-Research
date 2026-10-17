const{chromium}=require('/Users/a1/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs');
const assert=require('assert/strict');
const out='docs/ui-demos/2026-10-16/';
(async()=>{
 const b=await chromium.launch({headless:true,channel:'chrome'});
 const errors=[],external=[],checks=[];
 try{
  const p=await b.newPage({viewport:{width:1440,height:940},deviceScaleFactor:1});
  p.on('pageerror',e=>errors.push(e.message));
  p.on('request',r=>{if(!r.url().startsWith('http://127.0.0.1:8767/')&&!r.url().startsWith('blob:'))external.push(r.url());if(r.url().includes('/api/'))external.push(r.url());});
  await p.goto('http://127.0.0.1:8767/');await p.waitForLoadState('networkidle');
  assert.equal(await p.locator('.node').count(),5);
  assert.equal(await p.locator('.edge').count(),4);
  assert((await p.locator('.inspector').innerText()).includes('M101'));
  await p.screenshot({path:out+'refined-desktop.png',fullPage:true,animations:"disabled"});
  await p.locator('.node[data-entity="D101"]').click();
  assert((await p.locator('.inspector').innerText()).includes('离心机'));
  assert.equal(await p.locator('.source-paragraph.focused').getAttribute('id'),'source-0');
  await p.getByRole('button',{name:'定位原文'}).click();
  await p.locator('.node[data-entity="T101"]').focus();await p.keyboard.press('Enter');
  assert((await p.locator('.inspector').innerText()).includes('李明'));
  checks.push('节点与键盘选择、属性、原文证据联动');
  await p.getByRole('button',{name:'放大',exact:true}).click();assert.equal(await p.locator('#zoom-value').innerText(),'115%');
  await p.getByRole('button',{name:'适应画布'}).click();assert.equal(await p.locator('#zoom-value').innerText(),'100%');
  const box=await p.locator('.graph').boundingBox();await p.mouse.move(box.x+20,box.y+110);await p.mouse.down();await p.mouse.move(box.x+70,box.y+130);await p.mouse.up();
  assert(!(await p.locator('#graph-content').getAttribute('transform')).startsWith('translate(0 0)'));
  await p.getByRole('button',{name:'适应画布'}).click();
  await p.locator('[data-mode="ontology"]').click();assert.equal(await p.locator('.node').count(),4);assert.equal(await p.locator('.edge').count(),3);
  await p.locator('[data-mode="instances"]').click();checks.push('图谱层级切换、缩放、平移与复位');
  await p.getByRole('tab',{name:'实例'}).click();await p.getByRole('textbox',{name:'搜索名称、类型或编号'}).fill('D102');assert.equal(await p.locator('tbody tr').count(),1);
  await p.locator('tbody tr').click();assert((await p.locator('.inspector').innerText()).includes('显微镜'));
  await p.getByRole('tab',{name:'能力问题'}).click();assert.equal(await p.locator('.question-item').count(),3);assert((await p.locator('.question-item').last().innerText()).includes('材料未提供'));
  await p.getByRole('tab',{name:'校验'}).click();assert((await p.locator('.issue-box').innerText()).includes('误报'));
  checks.push('实例搜索、能力问题、缺失信息与真实校验提示');
  await p.getByRole('tab',{name:'关系图'}).focus();await p.keyboard.press('ArrowRight');assert.equal(await p.getByRole('tab',{name:'实例'}).getAttribute('aria-selected'),'true');
  await p.locator('.profile').click();assert(await p.locator('dialog').isVisible());await p.locator('#cq-mode').selectOption('manual');await p.locator('#cq-count').fill('4');await p.getByRole('button',{name:'应用到预览'}).click();assert((await p.locator('.option').innerText()).includes('4 条'));
  await p.locator('.profile').click();await p.keyboard.press('Escape');assert(!(await p.locator('dialog').isVisible()));
  checks.push('键盘切换标签、设置输入、对话框 Escape');
  await p.getByRole('button',{name:'编辑材料',exact:true}).click();await p.locator('#editor').fill('新的自定义材料。');await p.getByRole('button',{name:'保存草稿'}).click();assert((await p.locator('#source-note').innerText()).includes('右侧仍为固定示例'));
  await p.getByRole('button',{name:'预览构建流程'}).click();assert((await p.locator('dialog').innerText()).includes('不发送模型请求'));await p.keyboard.press('Escape');
  await p.locator('[data-action="history"]').click();await p.locator('[data-action="open-example"]').click();assert.equal(await p.locator('.node').count(),5);
  checks.push('输入草稿及固定示例边界，没有虚假构建');
  const dl=p.waitForEvent('download');await p.locator('[data-action="export"]').click();const file=await dl;const path=await file.path();const exported=JSON.parse(fs.readFileSync(path));assert.equal(exported.demo,true);assert.equal(exported.relations.length,4);
  checks.push('导出可解析 JSON 且明确标注 demo');
  await p.locator('[data-skin="linen"]').click();await p.waitForTimeout(250);await p.evaluate(()=>document.getElementById('toast').hidden=true);await p.screenshot({path:out+'refined-linen.png',fullPage:true,animations:"disabled"});
  await p.locator('[data-skin="pearl"]').click();
  for(const [width,height] of [[1440,940],[1280,900],[1024,900],[768,900],[390,844]]){
   await p.setViewportSize({width,height});
   assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,'overflow at '+width);
   if(width===390){await p.screenshot({path:out+'refined-mobile.png',fullPage:true,animations:"disabled"});await p.locator('.node[data-entity="L201"]').click();assert((await p.locator('.inspector').innerText()).includes('材料分析实验室'));}
  }
  checks.push('5 种视口无横向溢出，手机节点交互正常');
  await p.setViewportSize({width:1440,height:940});await p.goto('http://127.0.0.1:8767/previous.html#studio');assert.equal(await p.locator('[data-design]').count(),3);checks.push('上一版三种方案仍可比较');
  assert.deepEqual(errors,[]);assert.deepEqual(external,[]);
  fs.writeFileSync(out+'refined-checks.json',JSON.stringify({checks,javascriptErrors:errors,externalOrApiRequests:external},null,2));
  console.log('PASS '+checks.length+' interaction groups; 5 viewport sizes; no JS errors, external or API requests.');
 }finally{await b.close()}
})().catch(e=>{console.error(e);process.exit(1)});
