const {chromium}=require('/Users/a1/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const assert=require('node:assert/strict');const fs=require('node:fs');const path=require('node:path');
const url='http://127.0.0.1:8767/claude-studio/';
const screenshot=(p,name)=>p.screenshot({path:path.join(__dirname,name+'.png'),animations:'disabled',fullPage:true});
(async()=>{
 const browser=await chromium.launch({headless:true,channel:'chrome'});
 const errors=[],unexpected=[],checks=[];
 const context=await browser.newContext({viewport:{width:1440,height:940},reducedMotion:'reduce'});
 const p=await context.newPage();
 p.on('pageerror',e=>errors.push(e.message));p.on('request',r=>{if(!r.url().startsWith(url)&&!r.url().startsWith('data:')&&!r.url().startsWith('blob:')&&!r.url().startsWith('file:'))unexpected.push(r.url());});
 const click=async(name)=>p.getByRole('button',{name,exact:true}).click();
 const nav=async(hash)=>{await p.goto(url+hash);await p.waitForLoadState('networkidle');};
 try{
  await nav('');assert.equal(await p.locator('.graph-node').count(),5);assert.equal(await p.locator('.edge').count(),4);
  await screenshot(p,'workspace-light');
  await click('收起侧边栏');assert.equal(await p.locator('#sidebar').evaluate(el=>el.inert),true);assert.equal(Math.round((await p.locator('#main').boundingBox()).x),0);await screenshot(p,'workspace-collapsed');
  await p.reload();assert.equal(Math.round((await p.locator('#main').boundingBox()).x),0);await click('展开侧边栏');assert.equal(await p.locator('#sidebar').evaluate(el=>el.inert),false);
  await click('切换到黑夜模式');assert.equal(await p.locator('html').getAttribute('data-theme'),'dark');await screenshot(p,'workspace-dark');await p.reload();assert.equal(await p.locator('html').getAttribute('data-theme'),'dark');
  checks.push('Sidebar collapse/reopen and theme persist after reload');
  await p.locator('.graph-node[data-select="M101"]').click();assert((await p.locator('.inspector').innerText()).includes('2026-10-08'));
  await p.locator('.inspector [data-source]').click();assert(await p.locator('dialog').isVisible());assert((await p.locator('.source-paragraph.focused').innerText()).includes('李明'));await p.keyboard.press('Escape');
  await click('放大');assert.equal(await p.locator('#zoom-value').innerText(),'115%');await click('适应画布');
  const g=await p.locator('.graph-svg').boundingBox();await p.mouse.move(g.x+8,g.y+8);await p.mouse.down();await p.mouse.move(g.x+80,g.y+45);await p.mouse.up();assert(!(await p.locator('#graph-inner').getAttribute('transform')).startsWith('translate(0 0)'));await click('适应画布');
  await click('本体结构');assert.equal(await p.locator('.graph-node').count(),4);assert.equal(await p.locator('.edge').count(),3);await click('实例关系');
  await p.getByRole('tab',{name:/实例/}).click();await p.getByRole('textbox',{name:'搜索实例'}).fill('D102');assert.equal(await p.locator('tbody tr').count(),1);await p.locator('tbody tr').click();assert.equal(await p.locator('.graph-node.selected').getAttribute('data-select'),'D102');
  await p.getByRole('tab',{name:/能力问题/}).click();assert.equal(await p.locator('.question').count(),3);assert((await p.locator('.question').last().innerText()).includes('材料未提供'));
  await p.getByRole('tab',{name:/校验/}).click();assert((await p.locator('.list-view').innerText()).includes('partial'));
  await p.getByRole('tab',{name:'关系图'}).focus();await p.keyboard.press('ArrowRight');assert.equal(await p.getByRole('tab',{name:/实例/}).getAttribute('aria-selected'),'true');await p.getByRole('tab',{name:'关系图'}).click();
  const divider=p.getByRole('separator');await divider.focus();await p.keyboard.press('ArrowRight');assert.equal(await divider.getAttribute('aria-valuenow'),'370');await p.keyboard.press('Home');
  await click('收起结果');assert.equal(await p.locator('.artifact').isVisible(),false);await click('查看结果');assert.equal(await p.locator('.artifact').isVisible(),true);
  checks.push('Graph selection/evidence, pan/zoom, ontology layer, tables, CQs, warning, keyboard tabs and resizer');
  await nav('#settings/api');await screenshot(p,'settings-dark');await click('切换到白天模式');await screenshot(p,'settings-light');
  await click('检查配置');assert((await p.locator('#form-status').innerText()).includes('未验证'));
  await click('添加服务商');await p.getByLabel('服务商名称',{exact:true}).fill('学校 API');await p.getByLabel('接口格式').selectOption('anthropic');await p.getByLabel('API 地址').fill('https://example.invalid/v1?key=not-a-secret');await p.getByLabel('模型 ID').fill('test-model');await click('检查配置');assert((await p.locator('#form-status').innerText()).includes('不含密钥'));
  await p.getByLabel('API 地址').fill('https://example.invalid/v1');await p.getByLabel('API 密钥',{exact:true}).fill('DEMO-NOT-A-REAL-KEY-5320');await click('显示密钥');assert.equal(await p.locator('#api-key').getAttribute('type'),'text');await click('隐藏密钥');assert.equal(await p.locator('#api-key').getAttribute('type'),'password');
  await p.locator('#default-provider').check();await click('保存配置');assert.equal(await p.locator('.provider-card').count(),2);assert((await p.locator('.provider-card[aria-pressed="true"]').innerText()).includes('默认'));
  let store=await p.evaluate(()=>JSON.stringify({local:{...localStorage},session:{...sessionStorage}}));assert(!store.includes('DEMO-NOT-A-REAL-KEY'));assert(store.includes('example.invalid'));assert.equal(await p.locator('#api-key').inputValue(),'DEMO-NOT-A-REAL-KEY-5320');
  await p.getByRole('link',{name:'外观',exact:true}).click();await screenshot(p,'appearance-light');await click('跟随系统');await p.emulateMedia({colorScheme:'dark'});await p.waitForFunction(()=>document.documentElement.dataset.theme==='dark');assert.equal(await p.locator('html').getAttribute('data-theme'),'dark');await p.emulateMedia({colorScheme:'light'});await p.waitForFunction(()=>document.documentElement.dataset.theme==='light');assert.equal(await p.locator('html').getAttribute('data-theme'),'light');await click('黑夜');await screenshot(p,'appearance-dark');await click('白天');
  await p.getByRole('link',{name:'API 与模型',exact:true}).click();assert.equal(await p.locator('#api-key').inputValue(),'DEMO-NOT-A-REAL-KEY-5320');await p.reload();assert.equal(await p.locator('#api-key').inputValue(),'');assert.equal(await p.locator('#protocol').inputValue(),'anthropic');assert.equal(await p.locator('#base-url').inputValue(),'https://example.invalid/v1');
  await p.getByLabel('API 密钥',{exact:true}).fill('DELETE-ME');await click('清除密钥');assert.equal(await p.locator('#api-key').inputValue(),'');
  await p.getByRole('link',{name:'构建',exact:true}).click();assert.equal(await p.locator('#cq-count-row').isVisible(),false);await p.getByLabel('能力问题数量方式').selectOption('manual');assert.equal(await p.locator('#cq-count-row').isVisible(),true);await p.getByLabel('问题数量',{exact:true}).fill('8');await p.getByLabel('问题数量',{exact:true}).blur();await p.getByLabel('保留原文证据').uncheck();await p.reload();assert.equal(await p.getByLabel('问题数量',{exact:true}).inputValue(),'8');assert.equal(await p.getByLabel('保留原文证据').isChecked(),false);
  await nav('#workspace');assert((await p.locator('.model-button').innerText()).includes('test-model'));await p.locator('.model-button').click();await p.getByRole('button',{name:/deepseek-v4-pro/}).click();assert((await p.locator('.model-button').innerText()).includes('deepseek-v4-pro'));
  checks.push('Custom provider create/save/default/model selection, protocol/address validation, theme system following, build settings');
  checks.push('Secret visibility/clear, memory-only across views, absent from storage, cleared on reload');
  await nav('#settings/api');await click('删除');await p.locator('dialog').getByRole('button',{name:'删除',exact:true}).click();assert.equal(await p.locator('.provider-card').count(),1);assert.equal(await p.locator('#model-name').inputValue(),'deepseek-v4-pro');
  await nav('#workspace');await p.locator('#prompt').fill('我的中文输入');await p.locator('#prompt').dispatchEvent('keydown',{key:'Enter',isComposing:true});assert.equal(await p.locator('.draft-message').count(),0);assert.equal(await p.locator('#prompt').inputValue(),'我的中文输入');await p.locator('#prompt').press('Enter');assert.equal(await p.locator('.draft-message').count(),1);assert.equal(await p.locator('.graph-node').count(),5);
  await p.locator('#upload').setInputFiles({name:'试用.txt',mimeType:'text/plain',buffer:Buffer.from('设备 A 位于实验室 B。')});assert.equal(await p.locator('#prompt').inputValue(),'设备 A 位于实验室 B。');await click('保存预览草稿');
  const dlPromise=p.waitForEvent('download');await click('导出');const dl=await dlPromise;const downloaded=fs.readFileSync(await dl.path(),'utf8');assert(!downloaded.includes('DEMO-NOT-A-REAL-KEY'));const data=JSON.parse(downloaded);assert.equal(data.demo,true);assert.equal(data.entities.length,5);assert.equal(data.relations.length,4);
  await click('搜索');await p.getByRole('textbox',{name:'搜索任务'}).fill('实验');assert.equal(await p.locator('.search-results button:visible').count(),1);await p.keyboard.press('Escape');
  await click('新建任务');await p.locator('.new-workspace').waitFor();assert.equal(await p.locator('.graph-node').count(),0);assert(await p.getByRole('heading',{name:'从一段材料开始'}).isVisible());await p.locator('#prompt').fill('新任务材料');await click('保存预览草稿');assert((await p.locator('.draft-answer').last().innerText()).includes('不执行模型调用'));await click('查看示例');await p.locator('.graph-node').first().waitFor();assert.equal(await p.locator('.graph-node').count(),5);
  checks.push('Provider delete, input composition guard, file import, drafts, search, new task and sample JSON export');
  for(const [width,height] of [[1920,1080],[1440,940],[1280,900],[1024,768],[768,900],[390,844]]){
   await p.setViewportSize({width,height});await nav('#workspace');assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,'workspace overflow '+width);assert.equal(await p.locator('.graph-node').count(),5);
   if(width===390){await screenshot(p,'workspace-mobile');await click('展开侧边栏');assert(await p.locator('dialog.nav-dialog').isVisible());await p.locator('dialog').getByRole('link',{name:'设置',exact:true}).click();assert(!(await p.locator('dialog').isVisible()));}
   await nav('#settings/api');assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false,'settings overflow '+width);if(width===390)await screenshot(p,'settings-mobile');
  }
  await nav('#workspace');await click('收起结果');assert(await p.locator('#prompt').isVisible());await p.locator('#prompt').fill('手机输入');await click('保存预览草稿');await screenshot(p,'conversation-mobile');
  await p.setViewportSize({width:1440,height:940});await p.goto('file://'+path.join(__dirname,'index.html'));assert.equal(await p.locator('.graph-node').count(),5);await p.locator('#sidebar').getByRole('link',{name:'设置',exact:true}).click();await p.locator('#provider-form').waitFor();assert(await p.locator('#provider-form').isVisible());
  assert.deepEqual(errors,[]);assert.deepEqual(unexpected,[]);checks.push('Six viewports without horizontal overflow, mobile drawer/chat/results/settings, standalone file://');
  fs.writeFileSync(path.join(__dirname,'checks.json'),JSON.stringify({checkedAt:new Date().toISOString(),checks,javascriptErrors:errors,externalOrApiRequests:unexpected},null,2));
  console.log('PASS:',checks.length,'functional groups; no JavaScript errors, external or API requests.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
