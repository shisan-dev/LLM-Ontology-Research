'use strict';
const STORAGE='ontology-studio-ui-v2', RUN_STORAGE='ontology-studio-current-run';
const builtins={deepseek:{id:'deepseek',name:'DeepSeek',protocol:'openai',baseUrl:'https://api.deepseek.com',model:'deepseek-v4-pro'},bit:{id:'bit',name:'学校平台',protocol:'openai',baseUrl:'https://maas.bit.edu.cn/v1',model:'deepseek-v4-flash'}};
let prefs={theme:'light',sidebar:true,defaultId:'deepseek',cqCount:2,resultLanguage:'zh',providers:[{...builtins.deepseek}]};
try{
 const old=JSON.parse(localStorage.getItem(STORAGE)||localStorage.getItem('ontology-claude-demo-v1')||'null');
 if(old){
  if(['light','dark','system'].includes(old.theme))prefs.theme=old.theme;
  if(typeof old.sidebar==='boolean')prefs.sidebar=old.sidebar;
  if(['zh','en'].includes(old.resultLanguage))prefs.resultLanguage=old.resultLanguage;
  if(Number.isInteger(old.cqCount)&&old.cqCount>=1&&old.cqCount<=30)prefs.cqCount=old.cqCount;
  if(Array.isArray(old.providers)){
   const valid=old.providers.filter(p=>p&&['id','name','protocol','baseUrl','model'].every(k=>typeof p[k]==='string'));
   if(valid.length)prefs.providers=valid.map(({id,name,protocol,baseUrl,model})=>({id,name,protocol,baseUrl,model}));
  }
  if(prefs.providers.some(p=>p.id===old.defaultId))prefs.defaultId=old.defaultId;
 }
}catch{}
const secrets=new Map(),formDrafts=new Map();
let editingId=prefs.defaultId,activeModelId=prefs.defaultId;
let pageRoute='new',currentTask=null,historyItems=[],draft='',uploadName='',tab='graph',resultOpen=true;
let activeRunId=null,submitting=false,pollTimer=null,historyError='',loadVersion=0,toastTimer,dialogReturnFocus;
let localizing=false,localizationError='';
const mediaTheme=matchMedia('(prefers-color-scheme: dark)'),mobileNav=()=>innerWidth<=930;
function persist(){try{localStorage.setItem(STORAGE,JSON.stringify({theme:prefs.theme,sidebar:prefs.sidebar,defaultId:prefs.defaultId,cqCount:prefs.cqCount,resultLanguage:prefs.resultLanguage,providers:prefs.providers.map(({id,name,protocol,baseUrl,model})=>({id,name,protocol,baseUrl,model}))}));}catch{}}
function remember(id){try{if(id)localStorage.setItem(RUN_STORAGE,id);else localStorage.removeItem(RUN_STORAGE);localStorage.removeItem('lastResult');localStorage.removeItem('lastRunId');}catch{}}
function effectiveTheme(){return prefs.theme==='system'?(mediaTheme.matches?'dark':'light'):prefs.theme;}
function applyTheme(){document.documentElement.dataset.theme=effectiveTheme();const button=$('[data-action="theme"]');if(button){button.innerHTML=ico(effectiveTheme()==='dark'?'sun':'moon');button.setAttribute('aria-label',effectiveTheme()==='dark'?'切换到白天模式':'切换到黑夜模式');button.title=button.getAttribute('aria-label');}}
mediaTheme.addEventListener('change',applyTheme);
function toast(message){clearTimeout(toastTimer);$('#toast').textContent=message;$('#toast').hidden=false;toastTimer=setTimeout(()=>$('#toast').hidden=true,4000);}
function modal(title,html,cls=''){dialogReturnFocus=document.activeElement;$('#dialog').className=cls;$('#dialog-title').textContent=title;$('#dialog-body').innerHTML=html;if(!$('#dialog').open)$('#dialog').showModal();}
function closeDialog(){if($('#dialog').open)$('#dialog').close();}
$('#dialog').addEventListener('close',()=>{if(dialogReturnFocus?.isConnected)dialogReturnFocus.focus();});
$('#dialog').addEventListener('click',e=>{if(e.target===e.currentTarget){const r=e.currentTarget.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeDialog();}});
async function request(url,options={}){
 const response=await fetch(url,options);
 const data=await response.json().catch(()=>({}));
 if(!response.ok){const detail=typeof data.detail==='string'?data.detail:`请求失败（${response.status}）`;const error=new Error(detail);error.status=response.status;throw error;}
 return data;
}
function taskTitle(text,filename=''){
 if(filename)return filename.replace(/\.[^.]+$/,'').slice(0,40);
 const line=text.trim().replace(/\s+/g,' ').split('。')[0];return line.length>25?line.slice(0,25)+'…':line||'新建任务';
}
function historyRows(items=historyItems){return items.map(item=>`<div class="history-row ${currentTask?.runId===item.run_id?'active':''}"><button class="history-open" data-open-run="${escape(item.run_id)}" title="${escape(item.title)}"><span class="history-dot ${item.status==='running'?'running':''}"></span><span>${escape(item.title)}</span></button><button class="ib history-delete" data-delete-dir="${escape(item.dir)}" data-delete-title="${escape(item.title)}" aria-label="删除任务：${escape(item.title)}" title="删除任务" ${item.status==='running'?'disabled':''}>${ico('trash')}</button></div>`).join('');}
function navigation(inDialog=false){return `${!inDialog?`<div class="brand-line"><a href="#new" class="brand">${ico('network')}<span>本体</span></a>${ib('sidebar','sidebar','收起侧边栏')}</div>`:''}<button class="nav-item new" data-action="new">${ico('edit')}新建任务</button><button class="nav-item" data-action="search">${ico('search')}搜索任务</button><div class="nav-label">最近任务</div><div class="history-list">${historyError?'<p class="nav-empty">历史加载失败<button data-action="reload-history">重试</button></p>':historyItems.length?historyRows():'<p class="nav-empty">暂无任务</p>'}</div><div class="side-bottom"><a class="nav-item ${pageRoute.startsWith('settings')?'active':''}" href="#settings/api">${ico('settings')}设置</a></div>`;}
function renderNav(){const side=$('#sidebar');side.innerHTML=navigation();const hidden=!prefs.sidebar||mobileNav();$('#app').classList.toggle('nav-closed',!prefs.sidebar);side.inert=hidden;side.setAttribute('aria-hidden',String(hidden));}
function renderHeader(){const settings=pageRoute.startsWith('settings');const title=settings?'设置':currentTask?.title||'新建任务';$('#topbar').innerHTML=`${mobileNav()||!prefs.sidebar?ib('sidebar','sidebar','展开侧边栏'):''}${settings?'<button class="back" data-action="return">'+ico('back')+'返回</button>':''}<h1>${settings?'':escape(title)}</h1>${!settings&&currentTask?ib('panel','toggle-result',resultOpen?'收起结果':'查看结果','aria-pressed="'+resultOpen+'"'):''}${ib(effectiveTheme()==='dark'?'sun':'moon','theme',effectiveTheme()==='dark'?'切换到白天模式':'切换到黑夜模式')}`;document.title=`${title} · 本体`;}
function navigate(hash){closeDialog();if(location.hash===hash)route();else location.hash=hash;}
async function route(){
 captureProvider();clearTimeout(toastTimer);$('#toast').hidden=true;
 const hash=location.hash.slice(1)||'new';
 if(hash.startsWith('settings/')){pageRoute=['settings/api','settings/appearance','settings/build'].includes(hash)?hash:'settings/api';render();return;}
 if(hash.startsWith('task/')){pageRoute='task';const id=decodeURIComponent(hash.slice(5));if(currentTask?.runId!==id){await openTask(id);return;}render();return;}
 pageRoute='new';currentTask=null;loadVersion++;render();
}
window.addEventListener('hashchange',route);
function render(){disposeGraph();renderNav();renderHeader();if(pageRoute.startsWith('settings'))renderSettings();else renderWorkspace();applyTheme();}
async function refreshHistory(){try{historyItems=(await request('/api/history')).runs||[];historyError='';}catch(e){historyError=e.message;}renderNav();}
function extraction(d){return d?.instances||d?.extraction||{};}
function stats(d){const ex=extraction(d);return{classes:d?.intermediate_model?.classes?.length??d?.merge_log?.classes??0,entities:ex.entities?.length??0,relations:ex.relations?.length??0};}
function outcome(d){if(!d)return 'running';const values=Object.values(d.status?.stages||{});if(d.state==='error')return 'failed';if(values.includes('failed'))return values.includes('success')?'partial':'failed';if(values.includes('partial'))return 'partial';if(values.includes('pending')||values.includes('running'))return 'failed';return 'success';}
const statusNames={running:'正在构建',success:'构建完成',partial:'部分完成',failed:'构建失败'};
function composer(){const model=prefs.providers.find(p=>p.id===activeModelId)||prefs.providers[0];const busy=submitting||!!activeRunId;return `<form class="composer" id="composer"><label class="sr" for="prompt">任务输入</label>${uploadName?`<div class="upload-chip">${ico('file')}<span>${escape(uploadName)}</span>${ib('close','clear-upload','移除文本附件')}</div>`:''}<textarea id="prompt" placeholder="粘贴待构建的材料…" spellcheck="false" ${submitting?'disabled':''}>${escape(draft)}</textarea><div class="composer-tools">${ib('plus','upload','添加文本文件')}<button type="button" class="model-button" data-action="models"><span>${escape(model.model)}</span>${ico('down')}</button><button class="send" type="submit" aria-label="构建本体" title="构建本体" ${busy?'disabled':''}>${ico('up')}</button></div></form>`;}
function stageDetails(){const d=currentTask?.result,stages=d?.status?.stages||{},state=currentTask?.state||'running';const labels={stage_sources:'处理原始材料',stage_cq:'生成能力问题',stage_tbox:'生成本体片段',stage_merge:'合并本体',stage_export:'导出本体',stage_validate:'校验本体',stage_extract:'抽取实例与关系',stage_instances:'整理实例'};return `<details class="stage-box"><summary>${ico(state==='success'?'check':'clock')}${statusNames[state]||state}${ico('down')}</summary><div class="stage-steps">${Object.entries(stages).filter(([key])=>labels[key]).map(([key,value])=>`<div>${labels[key]}<small>${({success:'完成',partial:'待复核',failed:'失败',pending:'未完成',skipped:'未执行',running:'进行中'})[value]||escape(value)}</small></div>`).join('')}${currentTask?.log?.length?`<pre class="run-log">${escape(currentTask.log.slice(-15).join('\n'))}</pre>`:''}</div></details>`;}
function renderWorkspace(){
 if(!currentTask){$('#page').innerHTML=`<section class="new-workspace page-in"><div class="new-content"><span class="new-symbol">${ico('network')}</span><h2>从一段材料开始</h2>${composer()}</div></section>`;return;}
 const d=currentTask.result,s=stats(d),state=currentTask.state;
 const summary=state==='running'?'正在处理材料，结果会在构建结束后显示。':d?`已整理出 <b>${s.classes} 个类</b>、<b>${s.entities} 个实例</b>和 <b>${s.relations} 条关系</b>。`:escape(currentTask.error||'没有可用结果。');
 $('#page').innerHTML=`<section class="workspace ${resultOpen?'':'result-hidden'}"><div class="conversation"><div class="conversation-scroll"><div class="user-message"><button class="attachment" data-action="source">${ico('file')}<span>${escape(currentTask.sourceName||'原始材料.txt')}</span>${ico('chevron')}</button><p class="submitted-text">${escape(currentTask.input)}</p></div><div class="assistant-mark">${ico('network')}本体助手</div><div class="response"><p>${summary}</p>${state==='partial'?'<p class="inline-note">部分阶段存在待复核项，已生成的结果仍可查看。</p>':''}${currentTask.error?`<p class="inline-note">${escape(currentTask.error)}</p>`:''}</div>${stageDetails()}${d?`<button class="result-link" data-action="show-result">${ico('network')}<span><strong>${escape(currentTask.title)}</strong><small>本体与实例</small></span>${ico('chevron')}</button>`:''}</div>${composer()}<div class="compose-bottom"></div></div><div class="splitter" role="separator" aria-orientation="vertical" aria-label="调整对话与结果宽度" aria-valuemin="270" aria-valuemax="520" aria-valuenow="350" tabindex="0"></div><section class="artifact" aria-label="本体构建结果"><div class="artifact-heading">${ico('network')}<h2>构建结果</h2>${d?resultLanguageControls():''}${d?'<button class="btn" data-action="export">'+ico('download')+'导出</button>':''}</div><div id="result-language-notice"></div><nav class="tabs" role="tablist" aria-label="结果视图"></nav><div class="result-body" role="tabpanel" id="result-body"></div></section></section>`;
 renderResult();installSplitter();
}
function issues(d){
 const validation=d?.validation||{},items=[],seen=new Set();
 const add=(item,label='待复核')=>{const value=typeof item==='string'?{element:label,reason:item}:item;const key=(value.element||'')+'|'+(value.reason||JSON.stringify(value));if(!seen.has(key)){seen.add(key);items.push(value);}};
 for(const item of (Array.isArray(validation.unresolved)?validation.unresolved:[]))add(item);
 const labels={layer_1_syntax:'语法校验',layer_2_consistency:'一致性校验',layer_3_evidence:'证据校验',layer_4_cq_coverage:'问题覆盖',layer_5_extraction:'实例抽取'};
 for(const [layer,label] of Object.entries(labels))for(const error of validation[layer]?.errors||[])add(error,label);
 for(const [stage,errors] of Object.entries(d?.status?.errors||{}))for(const error of errors||[])add(error,stage==='stage_extract'?'实例抽取':'构建阶段');
 return items;
}
function resultTabs(){const d=currentTask?.result;return d?[['graph','关系图',null],['ontology','本体',stats(d).classes],['entities','实例',stats(d).entities],['questions','能力问题',d.cqs?.length||0],['issues','校验',issues(d).length]]:[];}
function sourceLink(quote,label='查看证据'){return quote?`<button class="link-button evidence-link" data-quote="${escape(quote)}">${escape(label)} ↗</button>`:'<span class="muted">未提供证据</span>';}
function resultLanguageControls(){
 return `<div class="result-language" role="group" aria-label="结果语言"><button type="button" data-result-language="zh" aria-pressed="${prefs.resultLanguage==='zh'}">中文</button><button type="button" data-result-language="en" aria-pressed="${prefs.resultLanguage==='en'}">英文</button></div>`;
}
function updateResultLanguage(){
 $$('[data-result-language]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.resultLanguage===prefs.resultLanguage)));
 const notice=$('#result-language-notice');if(!notice)return;
 const missing=currentTask?.result?.display_labels?.missing_count||0;
 notice.hidden=!missing&&!localizationError;
 notice.innerHTML=missing?`<span>${localizationError||`还有 ${missing} 项中文名称或说明待补齐。`}</span><button class="link-button" data-action="localize" ${localizing?'disabled':''}>${localizing?'正在补齐…':'补齐中文'}</button>`:escape(localizationError);
}
async function localizeCurrentResult(){
 if(localizing||!currentTask?.runId)return;
 const id=currentTask.runId;localizing=true;localizationError='';updateResultLanguage();
 try{
  const provider=selectedProvider(),body={provider:provider.id,model:provider.model};
  if(secrets.get(provider.id))body.api_key=secrets.get(provider.id);
  const labels=await request('/api/localize/'+encodeURIComponent(id),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  if(currentTask?.runId===id){currentTask.result.display_labels=labels;renderResult();toast('中文名称与说明已保存');}
 }catch(e){if(currentTask?.runId===id)localizationError=e.message;}
 finally{localizing=false;updateResultLanguage();}
}
function renderResult(){
 disposeGraph();const box=$('#result-body');if(!box)return;const d=currentTask?.result;
 if(!d){$('.tabs').innerHTML='';box.innerHTML=`<section class="result-placeholder" role="status">${ico(currentTask?.state==='running'?'clock':'info')}<h3>${currentTask?.state==='running'?'正在构建本体':'暂无构建结果'}</h3><p>${escape(currentTask?.error||currentTask?.log?.slice(-1)[0]||'正在提交材料…')}</p></section>`;return;}
 updateResultLanguage();
 const L=StudioLanguage.create(d,prefs.resultLanguage),tabs=resultTabs();
 if(!tabs.some(([id])=>id===tab))tab='graph';
 $('.tabs').innerHTML=tabs.map(([id,label,count])=>`<button id="tab-${id}" role="tab" aria-controls="result-body" aria-selected="${id===tab}" tabindex="${id===tab?0:-1}" data-tab="${id}">${label}${count===null?'':`<small>${count}</small>`}</button>`).join('');box.setAttribute('aria-labelledby','tab-'+tab);
 const ex=extraction(d),entities=ex.entities||[],relations=ex.relations||[];
 const relationClass=r=>{if(r.source_class)return r.source_class;const values=[...new Set(entities.filter(e=>e.entity_id===r.source_id).map(e=>e.class_name))];return values.length===1?values[0]:'';};
 if(tab==='graph')graphView=StudioGraph.mount(box,d,{mode:graphMode,language:prefs.resultLanguage,onMode:mode=>graphMode=mode,onEvidence:showSource});
 if(tab==='entities'){
  const filtered=entities.filter(e=>L.searchEntity(e).toLowerCase().includes(entityQuery.toLowerCase()));
  box.innerHTML=`<section class="list-view"><div class="list-head"><h3>${entities.length} 个实例 · ${relations.length} 条关系</h3><label class="search-field">${ico('search')}<input id="entity-search" aria-label="搜索实例" placeholder="搜索中文、英文或编号" value="${escape(entityQuery)}"></label></div><div class="table-scroll"><table><thead><tr><th>编号</th><th>类</th><th>名称</th><th>属性</th><th>证据</th></tr></thead><tbody>${filtered.map(e=>`<tr><td class="identifier">${escape(e.entity_id)}</td><td>${escape(L.className(e.class_name))}</td><td>${escape(L.entity(e))}</td><td>${(e.attributes||[]).map(a=>`<div class="attr-value"><span>${escape(L.property(a.property_type==='object'?'object':'data',e.class_name,a.attr_name))}</span> ${escape(L.value(e.class_name,a))}</div>`).join('')||'—'}</td><td>${sourceLink(e.evidence_quote)}</td></tr>`).join('')}</tbody></table></div>${!filtered.length?'<p class="empty-search">暂无匹配实例</p>':''}<h3 class="section-heading">关系</h3>${relations.length?`<div class="table-scroll"><table><thead><tr><th>源实例</th><th>关系</th><th>目标实例</th><th>证据</th></tr></thead><tbody>${relations.map(r=>`<tr><td class="identifier">${escape(r.source_id)}</td><td>${escape(L.property('object',relationClass(r),r.property_name))}</td><td class="identifier">${escape(r.target_id)}</td><td>${sourceLink(r.evidence_quote)}</td></tr>`).join('')}</tbody></table></div>`:'<p class="muted empty-search">暂无实例关系</p>'}</section>`;
 }
 if(tab==='ontology'){
  const im=d.intermediate_model||{},classes=im.classes||[],properties=[...(im.object_properties||[]).map(p=>({...p,kind:'object'})),...(im.data_properties||[]).map(p=>({...p,kind:'data'}))];
  box.innerHTML=`<section class="list-view"><h3>领域类</h3><div class="class-list">${classes.map(c=>`<div><strong>${escape(L.className(c.id))}</strong><p>${escape(L.definition('class','',c.id,c.definition||''))}</p><details class="term-technical"><summary>技术标识</summary><code>${escape(c.id)}</code></details></div>`).join('')||'<p class="empty-search">暂无类定义</p>'}</div><h3 class="section-heading">属性</h3><div class="table-scroll"><table><thead><tr><th>名称</th><th>类型</th><th>所属类</th><th>指向 / 数据类型</th></tr></thead><tbody>${properties.map(p=>`<tr><td>${escape(L.property(p.kind,p.domain,p.id,p.label))}</td><td>${p.kind==='object'?'对象属性':'数据属性'}</td><td>${escape(L.className(p.domain))}</td><td>${escape(p.kind==='object'?L.className(p.range):L.datatype(p.datatype))}</td></tr>`).join('')}</tbody></table></div></section>`;
 }
 if(tab==='questions')box.innerHTML=`<section class="list-view">${(d.cqs||[]).map((q,i)=>`<article class="question"><h3>${i+1}. ${escape(q.question)}</h3><div class="question-footer"><span>${({answerable:'可从材料回答',partially_answerable:'可部分回答',unanswerable_from_material:'材料未提供'})[q.answerability]||'待核对'}</span><span>${(q.evidence_ids||[]).map(id=>`<button class="link-button" data-segment="${escape(id)}">原文 ${escape(id)} ↗</button>`).join(' ')}</span></div></article>`).join('')||'<p class="empty-search">暂无能力问题</p>'}</section>`;
 if(tab==='issues')box.innerHTML=`<section class="list-view"><div class="issue-status">${ico(outcome(d)==='success'?'check':'info')}<h3>${statusNames[outcome(d)]}</h3></div>${issues(d).map(item=>{const display=L.issue(item);return `<article class="issue-row"><h3>${escape(display.title)}</h3><p>${escape(display.reason)}</p><details class="term-technical"><summary>原始记录</summary><pre class="run-log">${escape(typeof item==='string'?item:JSON.stringify(item,null,2))}</pre></details></article>`;}).join('')||'<p class="muted">没有待复核条目。</p>'}<details class="raw-validation"><summary>完整技术记录</summary><pre>${escape(JSON.stringify(d.validation||{},null,2))}</pre></details></section>`;
}
let entityQuery='';
let graphView=null,graphMode='instances';
function disposeGraph(){graphView?.destroy();graphView=null;}
function showSource(quote='',segment=''){
 const d=currentTask?.result,segments=d?.sources?.segments||[];
 const html=segments.length?segments.map(s=>{const focused=segment===s.segment_id||!!(quote&&s.content.includes(quote));let content=escape(s.content);if(quote&&s.content.includes(quote))content=content.replace(escape(quote),`<mark>${escape(quote)}</mark>`);return `<section class="source-paragraph ${focused?'focused':''}"><h3>${escape(s.segment_id)}</h3><p>${content}</p></section>`;}).join(''):`<p class="source-text">${escape(currentTask?.input||'')}</p>`;
 modal(currentTask?.sourceName||'原始材料',html);
 if(quote&&!segments.some(s=>s.content.includes(quote)))$('#dialog-body').insertAdjacentHTML('afterbegin',`<div class="quote-review"><h3>抽取结果中的引用</h3><blockquote>${escape(quote)}</blockquote><p class="muted">请与下方原文核对。</p></div>`);
 $('.source-paragraph.focused')?.scrollIntoView({block:'nearest'});
}

function installSplitter(){const divider=$('.splitter'),workspace=$('.workspace');if(!divider)return;let start=null;
 const setWidth=w=>{const max=Math.max(270,Math.min(520,workspace.clientWidth-400));const value=Math.max(270,Math.min(max,w));workspace.style.setProperty('--chat-w',value+'px');divider.setAttribute('aria-valuenow',Math.round(value));divider.setAttribute('aria-valuemax',Math.round(max));};
 divider.addEventListener('pointerdown',e=>{start={x:e.clientX,w:$('.conversation').getBoundingClientRect().width};divider.setPointerCapture(e.pointerId);});
 divider.addEventListener('pointermove',e=>{if(start)setWidth(start.w+e.clientX-start.x);});divider.addEventListener('pointerup',()=>start=null);divider.addEventListener('pointercancel',()=>start=null);
 divider.addEventListener('dblclick',()=>setWidth(350));divider.addEventListener('keydown',e=>{if(['ArrowLeft','ArrowRight','Home'].includes(e.key)){e.preventDefault();setWidth(e.key==='Home'?350:$('.conversation').getBoundingClientRect().width+(e.key==='ArrowLeft'?-20:20));}});
}

async function openTask(id){
 const version=++loadVersion;
 try{
  const result=await request('/api/result/'+encodeURIComponent(id));if(version!==loadVersion)return;
  currentTask={runId:result.run_id||id,title:result.title||'任务',sourceName:result.source_name,input:result.input_text||'',result:result.state==='running'?null:result,state:result.state==='running'?'running':outcome(result),error:result.error||'',log:[]};
  localizationError='';resultOpen=true;pageRoute='task';tab='graph';entityQuery='';remember(currentTask.runId);render();
  if(result.state==='running')startPolling(currentTask.runId);
 }catch(e){if(version!==loadVersion)return;currentTask=null;remember(null);navigate('#new');toast(e.message);}
}
function selectedProvider(){
 const profile=prefs.providers.find(p=>p.id===activeModelId)||prefs.providers[0];
 if(!builtins[profile.id]||profile.protocol!=='openai')throw new Error('此自定义接口尚未接入构建，请选择内置服务商。');
 const actual=new URL(profile.baseUrl),expected=new URL(builtins[profile.id].baseUrl);
 if(actual.origin!==expected.origin||!['','/','/v1','/v1/'].includes(actual.pathname))throw new Error('此自定义地址尚未接入构建，请恢复内置服务商地址。');
 return profile;
}
async function startBuild(){
 const input=$('#prompt');if(!input)return;
 const text=input.value.trim();if(!text){input.focus();toast('请先输入或上传材料');return;}
 if(text.length>50000){toast('材料超过 50000 字符，请缩短后提交');return;}
 if(submitting||activeRunId){toast('已有任务正在构建，请等待完成');return;}
 let provider;try{provider=selectedProvider();}catch(e){toast(e.message);return;}
 const sourceName=uploadName||'原始材料.txt',title=taskTitle(text,uploadName);
 submitting=true;loadVersion++;draft='';uploadName='';
 currentTask={runId:null,title,sourceName,input:text,result:null,state:'running',log:['正在提交材料…']};pageRoute='task';resultOpen=true;tab='graph';entityQuery='';render();
 try{
  const body={text,title,source_name:sourceName,n_cqs:prefs.cqCount,provider:provider.id,model:provider.model,smoke:false};
  if(secrets.get(provider.id))body.api_key=secrets.get(provider.id);
  const response=await request('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  currentTask.runId=response.run_id;remember(response.run_id);submitting=false;
  navigate('#task/'+encodeURIComponent(response.run_id));startPolling(response.run_id);refreshHistory();
 }catch(e){submitting=false;currentTask.state='failed';currentTask.error=e.message;draft=text;uploadName=sourceName==='原始材料.txt'?'':sourceName;render();toast('构建启动失败：'+e.message);}
}
function startPolling(id){clearTimeout(pollTimer);activeRunId=id;pollBuild(id);}
async function pollBuild(id){
 if(activeRunId!==id)return;
 try{
  const status=await request('/api/status/'+encodeURIComponent(id));
  if(currentTask?.runId===id){currentTask.error='';currentTask.log=status.log||[];if(status.state==='running'&&!pageRoute.startsWith('settings'))renderStatus();}
  if(status.state==='running'){pollTimer=setTimeout(()=>pollBuild(id),1800);return;}
  activeRunId=null;const result=await request('/api/result/'+encodeURIComponent(id));
  if(currentTask?.runId===id){currentTask.result=result;currentTask.state=outcome(result);if(status.state==='error')currentTask.error=(status.log||[]).slice(-1)[0]||'构建未完成';if(!pageRoute.startsWith('settings'))render();}
  await refreshHistory();
 }catch(e){
  if(e.status===404){activeRunId=null;if(currentTask?.runId===id){currentTask.state='failed';currentTask.error=e.message;if(!pageRoute.startsWith('settings'))render();}return;}
  if(currentTask?.runId===id){currentTask.error='暂时无法获取进度：'+e.message;if(!pageRoute.startsWith('settings'))render();}
  pollTimer=setTimeout(()=>pollBuild(id),5000);
 }
}
function renderStatus(){
 // Preserve the user's draft, focus and scroll while status is polled.
 const old=$('.stage-box');if(old){const open=old.open;old.outerHTML=stageDetails();$('.stage-box').open=open;}
 if(currentTask?.state==='running')renderResult();
}
function sidebarToggle(){if(mobileNav()){modal('本体',navigation(true),'nav-dialog');return;}prefs.sidebar=!prefs.sidebar;persist();renderNav();renderHeader();(prefs.sidebar?$('#sidebar [data-action="sidebar"]'):$('#topbar [data-action="sidebar"]'))?.focus();}
function showModels(){modal('选择模型',prefs.providers.map(p=>`<button class="dialog-choice" data-model-provider="${escape(p.id)}"><span class="provider-mark">${escape(p.name.slice(0,1))}</span><span>${escape(p.model)}<small>${escape(p.name)}${!builtins[p.id]?' · 暂未接入构建':''}</small></span>${p.id===activeModelId?ico('check'):''}</button>`).join('')+'<div class="form-divider" style="margin:12px 0"></div><button class="dialog-choice" data-action="api-settings">'+ico('settings')+'管理 API 与模型</button>');}
function showExports(){const d=currentTask?.result;if(!d)return;const items=[['result.json','结构化结果 JSON',true],['ontology.ttl','OWL / Turtle 本体',!!d.ontology],['ontology.owl','OWL / RDF/XML 本体',!!d.ontology],['template.yaml','LinkML 模板',!!d.template],['report.md','构建报告',!!d.report]];modal('导出结果',items.filter(([, ,available])=>available).map(([name,label])=>`<a class="dialog-choice" href="/api/download/${encodeURIComponent(currentTask.runId)}/${name}" download>${ico('download')}${label}</a>`).join(''));}
function askDelete(directory,title){const item=historyItems.find(x=>x.dir===directory);if(!item)return;modal('删除任务',`<p>确定删除“${escape(title)}”？删除后将从历史列表中移除。</p><div class="form-actions" style="border:0"><button class="btn" data-action="close-dialog">取消</button><button class="btn primary" data-confirm-delete="${escape(directory)}">删除任务</button></div>`);}
async function deleteTask(directory,button){
 if(button.disabled)return;button.disabled=true;
 try{
  const result=await request('/api/history/'+encodeURIComponent(directory),{method:'DELETE'});closeDialog();
  if(currentTask?.runId===result.run_id){currentTask=null;draft='';uploadName='';remember(null);navigate('#new');}
  await refreshHistory();toast('任务已删除');
 }catch(e){button.disabled=false;toast(e.message);}
}
function showSearch(){modal('搜索任务',`<label class="search-field" style="max-width:none">${ico('search')}<input id="task-search" aria-label="搜索任务" placeholder="搜索任务名称"></label><div class="search-results">${historyRows()}</div>`);$('#task-search').focus();}
document.addEventListener('click',e=>{
 const target=e.target.closest('button,a');if(!target)return;
 if(target.dataset.resultLanguage){prefs.resultLanguage=target.dataset.resultLanguage;persist();renderResult();return;}
 if(target.dataset.openRun){if(submitting){toast('材料正在提交，请稍候');return;}closeDialog();navigate('#task/'+encodeURIComponent(target.dataset.openRun));return;}
 if(target.dataset.deleteDir){askDelete(target.dataset.deleteDir,target.dataset.deleteTitle);return;}
 if(target.dataset.confirmDelete){deleteTask(target.dataset.confirmDelete,target);return;}
 if(target.dataset.tab){tab=target.dataset.tab;renderResult();$('#tab-'+tab)?.focus();return;}
 if(target.dataset.quote){showSource(target.dataset.quote);return;}
 if(target.dataset.segment){showSource('',target.dataset.segment);return;}
 if(target.dataset.themeChoice){prefs.theme=target.dataset.themeChoice;persist();applyTheme();renderAppearance();$(`[data-theme-choice="${prefs.theme}"]`).focus();return;}
 if(target.dataset.provider){captureProvider();editingId=target.dataset.provider;renderProvider();return;}
 if(target.dataset.modelProvider){activeModelId=target.dataset.modelProvider;closeDialog();render();return;}
 if(target.tagName==='A'&&target.closest('#dialog'))closeDialog();
 switch(target.dataset.action){
  case 'new':if(submitting){toast('材料正在提交，请稍候');break;}draft='';uploadName='';remember(null);navigate('#new');break;
  case 'return':navigate(currentTask?.runId?'#task/'+currentTask.runId:'#new');break;
  case 'sidebar':sidebarToggle();break;
  case 'theme':captureProvider();prefs.theme=effectiveTheme()==='dark'?'light':'dark';persist();applyTheme();if(pageRoute==='settings/appearance')renderAppearance();break;
  case 'toggle-result':resultOpen=!resultOpen;renderHeader();$('.workspace')?.classList.toggle('result-hidden',!resultOpen);break;
  case 'show-result':resultOpen=true;renderHeader();$('.workspace')?.classList.remove('result-hidden');break;
  case 'source':showSource();break;
  case 'close-dialog':closeDialog();break;
  case 'models':showModels();break;
  case 'api-settings':navigate('#settings/api');break;
  case 'upload':$('#upload').click();break;
  case 'clear-upload':uploadName='';draft='';render();$('#prompt')?.focus();break;
  case 'export':showExports();break;
  case 'localize':localizeCurrentResult();break;
  case 'search':showSearch();break;
  case 'reload-history':refreshHistory();break;
  case 'reveal-key':{const field=$('#api-key'),hidden=field.type==='password';field.type=hidden?'text':'password';target.innerHTML=ico(hidden?'eyeoff':'eye');target.setAttribute('aria-label',hidden?'隐藏密钥':'显示密钥');break;}
  case 'clear-key':$('#api-key').value='';secrets.delete(editingId);toast('密钥已清除');break;
  case 'add-provider':captureProvider();editingId='custom-'+Date.now().toString(36);formDrafts.set(editingId,{id:editingId,name:'',protocol:'openai',baseUrl:'',model:'',isDefault:false});renderProvider();$('#provider-name').focus();break;
  case 'check-provider':$('#form-status').textContent=validateProvider(getProvider())||'填写格式正确。';break;
  case 'remove-provider':modal('删除服务商','<p>删除此服务商配置？</p><div class="form-actions" style="border:0"><button class="btn" data-action="close-dialog">取消</button><button class="btn primary" data-action="confirm-remove-provider">删除</button></div>');break;
  case 'confirm-remove-provider':prefs.providers=prefs.providers.filter(p=>p.id!==editingId);secrets.delete(editingId);formDrafts.delete(editingId);if(prefs.defaultId===editingId)prefs.defaultId=prefs.providers[0].id;if(activeModelId===editingId)activeModelId=prefs.defaultId;editingId=prefs.defaultId;persist();closeDialog();renderProvider();toast('服务商已删除');break;
 }
});
document.addEventListener('submit',e=>{if(e.target.id==='composer'){e.preventDefault();startBuild();}if(e.target.id==='provider-form'){e.preventDefault();saveProvider();}});
document.addEventListener('input',e=>{
 if(e.target.id==='prompt')draft=e.target.value;
 if(e.target.id==='entity-search'){const start=e.target.selectionStart;entityQuery=e.target.value;renderResult();$('#entity-search').focus();$('#entity-search').setSelectionRange(start,start);}
 if(e.target.id==='task-search'){const q=e.target.value.toLowerCase();$$('.search-results .history-row').forEach(row=>row.hidden=!row.textContent.toLowerCase().includes(q));}
});
document.addEventListener('change',e=>{
 if(e.target.id==='sidebar-pref'){prefs.sidebar=e.target.checked;persist();renderNav();renderHeader();}
 if(e.target.id==='cq-count'){prefs.cqCount=Math.max(1,Math.min(30,Number(e.target.value)||2));e.target.value=prefs.cqCount;persist();}
});
document.addEventListener('keydown',e=>{
 if(e.isComposing||e.keyCode===229)return;
 if(e.target.id==='prompt'&&e.key==='Enter'&&!e.shiftKey){e.preventDefault();startBuild();return;}
 if(e.target.getAttribute('role')==='tab'&&['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){
  e.preventDefault();const keys=resultTabs().map(([id])=>id),i=keys.indexOf(e.target.dataset.tab);tab=e.key==='Home'?keys[0]:e.key==='End'?keys.at(-1):keys[(i+(e.key==='ArrowLeft'?keys.length-1:1))%keys.length];renderResult();$('#tab-'+tab)?.focus();
 }
});
$('#upload').addEventListener('change',async e=>{
 const file=e.target.files?.[0];if(!file)return;
 if(file.size>1024*1024){toast('请使用小于 1 MB 的文本文件');e.target.value='';return;}
 try{const text=await file.text();if(text.length>50000){toast('材料超过 50000 字符，请缩短后上传');return;}draft=text;uploadName=file.name;if(pageRoute.startsWith('settings'))navigate('#new');else renderWorkspace();$('#prompt')?.focus();toast('文本已加入输入框');}catch{toast('无法读取此文本文件');}finally{e.target.value='';}
});
let previousMobile=mobileNav();window.addEventListener('resize',()=>{if(previousMobile!==mobileNav()){previousMobile=mobileNav();renderNav();renderHeader();}if(!mobileNav()&&$('#dialog').classList.contains('nav-dialog'))closeDialog();});
async function initialize(){
 applyTheme();
 try{const config=await request('/api/ui-config');if(builtins[config.provider]){let provider=prefs.providers.find(p=>p.id===config.provider);if(!provider){provider={...builtins[config.provider]};prefs.providers.push(provider);}provider.model=config.model;activeModelId=provider.id;editingId=provider.id;}}
 catch{toast('无法读取模型配置，请检查服务是否已更新');}
 const hash=location.hash;
 if(!hash||hash==='#workspace'){
  const previous=localStorage.getItem(RUN_STORAGE)||localStorage.getItem('lastRunId');
  if(previous){location.hash='#task/'+encodeURIComponent(previous);}else{await route();}
 }else await route();
 await refreshHistory();
}
initialize();
