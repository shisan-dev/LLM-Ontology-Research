const { chromium } = require('/Users/a1/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs = require('fs');
(async()=>{
 const browser=await chromium.launch({headless:true,channel:'chrome'});
 const out='docs/ui-demos/2026-10-16/';
 const checks=[];
 try{
  const page=await browser.newPage({viewport:{width:1440,height:1080},deviceScaleFactor:1});
  const errors=[];const api=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.on('request',r=>{if(r.url().includes('/api/'))api.push(r.url());});
  await page.goto('http://127.0.0.1:8767/previous.html');await page.waitForLoadState('networkidle');
  for(const mode of ['studio','document','pro']){
   await page.locator('[data-design="'+mode+'"]').click();
   await page.evaluate(()=>document.getElementById('toast').hidden=true);
   await page.screenshot({path:out+mode+'.png',fullPage:true});
   if(await page.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth))throw new Error(mode+' horizontal overflow');
   await page.locator('[data-mode="ontology"]').click();
   if(await page.locator('svg.graph .node').count()!==4)throw new Error(mode+' ontology nodes');
   await page.locator('[data-mode="instance"]').click();
   if(await page.locator('svg.graph .node').count()!==5)throw new Error(mode+' instance nodes');
   await page.locator('svg.graph [data-entity="D101"]').click();
   if(mode==='pro'){
    if(!(await page.locator('#inspector').innerText()).includes('设备 D101 是一台离心机'))throw new Error('Inspector');
   }else{
    await page.getByRole('dialog',{name:'实例详情'}).waitFor();
    await page.keyboard.press('Escape');
    if(await page.getByRole('dialog').count())throw new Error('Escape failed');
   }
   await page.locator('[data-view="entities"]').first().click();
   if(await page.locator('.entitytable tbody tr').count()!==5)throw new Error(mode+' entity count');
   await page.locator('[data-view="issues"]').first().click();
   if(!(await page.locator('.issue').innerText()).includes('Technician.name'))throw new Error(mode+' issue view');
   await page.locator('[data-action="settings"]').first().click();
   await page.getByRole('dialog',{name:'构建设置'}).waitFor();
   await page.keyboard.press('Escape');
   await page.locator('[data-view="graph"]').first().click();
   await page.getByRole('button',{name:'预览构建',exact:true}).click();
   if(!(await page.getByRole('status').innerText()).includes('不处理输入或调用模型'))throw new Error(mode+' demo boundary');
   checks.push(mode+': graph, entities, evidence, settings, preview passed');
  }
  await page.setViewportSize({width:390,height:844});
  for(const mode of ['studio','document','pro']){
   await page.locator('[data-design="'+mode+'"]').click();
   await page.evaluate(()=>document.getElementById('toast').hidden=true);
   await page.screenshot({path:out+mode+'-mobile.png',fullPage:true});
   if(await page.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth))throw new Error(mode+' mobile overflow');
  }
  if(errors.length)throw new Error(errors.join('\n'));
  if(api.length)throw new Error('Unexpected API request');
  fs.writeFileSync(out+'checks.json',JSON.stringify({passed:checks,mobile:'All 3 layouts fit 390px',javascriptErrors:errors,apiRequests:api},null,2));
  console.log('PASS: all 3 desktop/mobile designs; graph switching, evidence, settings, tables; no JS errors or API calls.');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
