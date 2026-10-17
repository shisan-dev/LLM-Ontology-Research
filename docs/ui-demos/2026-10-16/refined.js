'use strict';
const $=s=>document.querySelector(s);
const $$=s=>[...document.querySelectorAll(s)];
const icon=n=>`<svg class="ico" aria-hidden="true"><use href="#i-${n}"/></svg>`;
const esc=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const paragraphs=[
 '实验室 L201 名称为材料分析实验室。设备 D101 是一台离心机，设备 D102 是一台显微镜，两台设备都放置在实验室 L201。',
 '技术员 T101 姓名为李明。维修记录 M101 表示：李明于2026年10月8日维修了设备 D101，维修内容为更换电机。',
 '本材料没有提供设备 D102 的维修记录，也没有提供这两台设备的购买日期。'
];
const sample=paragraphs.join('\n\n');
const entities=[
 {id:'D101',name:'离心机',type:'设备',class:'Equipment',icon:'device',color:'blue',source:0,attrs:[['编号','D101'],['设备类型','离心机'],['所在实验室','L201']],quote:'设备 D101 是一台离心机',relations:'位于 → 材料分析实验室'},
 {id:'D102',name:'显微镜',type:'设备',class:'Equipment',icon:'device',color:'blue',source:0,attrs:[['编号','D102'],['设备类型','显微镜'],['所在实验室','L201']],quote:'设备 D102 是一台显微镜',relations:'位于 → 材料分析实验室'},
 {id:'L201',name:'材料分析实验室',type:'实验室',class:'Laboratory',icon:'lab',color:'sage',source:0,attrs:[['编号','L201'],['名称','材料分析实验室']],quote:'实验室 L201 名称为材料分析实验室',relations:'关联设备 · 离心机、显微镜'},
 {id:'T101',name:'李明',type:'技术员',class:'Technician',icon:'person',color:'lilac',source:1,attrs:[['编号','T101'],['姓名','李明']],quote:'技术员 T101 姓名为李明',relations:'参与维修 → M101'},
 {id:'M101',name:'更换电机',type:'维修记录',class:'MaintenanceRecord',icon:'tool',color:'amber',source:1,attrs:[['记录编号','M101'],['维修日期','2026-10-08'],['维修设备','D101']],quote:'李明于2026年10月8日维修了设备 D101，维修内容为更换电机。',relations:'维修设备 → D101 · 维修人员 → T101'}
];
const palette={blue:['#edf3fe','#779bd2'],sage:['#eff6f2','#7eaa98'],lilac:['#f3eff9','#a18ebd'],amber:['#f9f3e9','#bd9b70']};
const classes=[
 {id:'Equipment',name:'设备',type:'领域类',class:'Equipment',icon:'device',color:'blue',attrs:[['实例数量','2'],['对象属性','placedInLaboratory']],quote:'设备 D101 是一台离心机，设备 D102 是一台显微镜',source:0},
 {id:'Laboratory',name:'实验室',type:'领域类',class:'Laboratory',icon:'lab',color:'sage',attrs:[['实例数量','1'],['数据属性','name']],quote:'实验室 L201 名称为材料分析实验室',source:0},
 {id:'Technician',name:'技术员',type:'领域类',class:'Technician',icon:'person',color:'lilac',attrs:[['实例数量','1'],['数据属性','name']],quote:'技术员 T101 姓名为李明',source:1},
 {id:'MaintenanceRecord',name:'维修记录',type:'领域类',class:'MaintenanceRecord',icon:'tool',color:'amber',attrs:[['实例数量','1'],['对象属性','设备 / 技术员']],quote:paragraphs[1],source:1}
];
const questions=[
 ['材料分析实验室（L201）中放置了哪些设备？','离心机 D101、显微镜 D102。',0,true],
 ['技术员李明在2026年10月8日对哪台设备进行了维修？维修内容是什么？','维修设备 D101，维修内容为更换电机。',1,true],
 ['设备 D102 的维修记录是什么？','材料明确未提供该设备的维修记录，保留为未知。',2,false]
];
let tab='graph',mode='instances',selected='M101',draft=sample,dirty=false,zoom=1,pan={x:0,y:0},settings={cq:'auto',count:3},compact=innerWidth<=760;
const current=()=>[...entities,...classes].find(e=>e.id===selected)||entities[4];
const entityIcon=e=>`<span class="entity-icon" style="background:${palette[e.color][0]};color:${palette[e.color][1]}">${icon(e.icon)}</span>`;
function toast(t){$('#toast').textContent=t;$('#toast').hidden=false;clearTimeout(toast.timer);toast.timer=setTimeout(()=>$('#toast').hidden=true,4500);}
function renderSource(focus=current().source){
 $('#word-count').textContent=draft.length+' 字';
 const parts=dirty?draft.split(/\n\s*\n/):paragraphs;
 $('#source-content').innerHTML=parts.map((p,i)=>`<p class="source-paragraph ${!dirty&&i===focus?'focused':''}" id="source-${i}"><small>${dirty?'草稿':'S'+(i+1)}</small>${esc(p)}</p>`).join('');
 $('#source-note').innerHTML=icon(dirty?'info':'link')+`<span>${dirty?'草稿已改变，右侧仍为固定示例':'选择结果，定位原文证据'}</span>`;
}
function graphData(){
 const pos=compact?{D101:[22,120],D102:[330,245],L201:[330,120],M101:[22,370],T101:[330,370]}:{D101:[75,130],D102:[370,240],L201:[585,130],M101:[75,335],T101:[585,335]};
 const w=compact?202:190,h=65;
 let nodes=(mode==='instances'?entities:classes).map(e=>{const id=({Equipment:'D101',Laboratory:'L201',Technician:'T101',MaintenanceRecord:'M101'})[e.id]||e.id;return{e,x:pos[id][0],y:pos[id][1],w,h};});
 const links=mode==='instances'?[['D101','L201','位于'],['D102','L201','位于'],['M101','D101','维修设备'],['M101','T101','维修人员']]:[['Equipment','Laboratory','位于'],['MaintenanceRecord','Equipment','维修设备'],['MaintenanceRecord','Technician','维修人员']];
 return {nodes,links,w,h,width:compact?560:850,height:compact?495:460};
}
function renderGraph(){
 const d=graphData(),sel=current();
 const paths=d.links.map(([a,b,label])=>{
  const n=d.nodes.find(n=>n.e.id===a),m=d.nodes.find(n=>n.e.id===b);let path,lx,ly;
  if(n.x===m.x){const x=n.x+n.w/2;path=`M${x} ${n.y} L${x} ${m.y+m.h}`;lx=x+34;ly=(n.y+m.y+m.h)/2;}
  else if(a==='D102'){const x=n.x+n.w/2,y=n.y;const tx=m.x+m.w/2,ty=m.y+m.h;path=`M${x} ${y} C${x} ${y-25} ${tx} ${ty+28} ${tx} ${ty}`;lx=(x+tx)/2-22;ly=(y+ty)/2-2;}
  else{const x=n.x+n.w,y=n.y+n.h/2,tx=m.x,ty=m.y+m.h/2;path=`M${x} ${y} C${(x+tx)/2} ${y} ${(x+tx)/2} ${ty} ${tx} ${ty}`;lx=(x+tx)/2;ly=y-13;}
  const related=a===selected||b===selected;return `<g><path class="edge ${related?'related':'dim'}" d="${path}" marker-end="url(#arrow)"/><text class="edge-label" text-anchor="middle" x="${lx}" y="${ly}">${label}</text></g>`;
 }).join('');
 const nodes=d.nodes.map(({e,x,y,w,h})=>`<g class="node ${e.id===selected?'selected':''}" data-entity="${e.id}" tabindex="0" role="button" aria-label="查看${esc(e.name)}${e.type==='领域类'?'类型':'详情'}" aria-pressed="${e.id===selected}" transform="translate(${x},${y})"><rect class="node-body" width="${w}" height="${h}" rx="10"/><rect x="14" y="16" width="32" height="32" rx="8" fill="${palette[e.color][0]}"/><svg x="21" y="23" width="18" height="18" class="node-icon" stroke="${palette[e.color][1]}"><use href="#i-${e.icon}"/></svg><text class="node-name" x="57" y="29" style="${compact?'font-size:16px':''}">${esc(e.name)}</text><text class="node-id" x="57" y="47" style="${compact?'font-size:11px':''}">${mode==='instances'?e.id:e.class}</text><circle class="selection-dot" cx="${w-11}" cy="11" r="2.5"/></g>`).join('');
 return `<div class="canvas"><div class="canvas-top"><div class="segment" aria-label="图谱层级"><button data-mode="instances" class="${mode==='instances'?'active':''}" aria-pressed="${mode==='instances'}">实例关系</button><button data-mode="ontology" class="${mode==='ontology'?'active':''}" aria-pressed="${mode==='ontology'}">本体结构</button></div><span class="canvas-summary">${mode==='instances'?'5 个实例 · 4 条关系':'4 个领域类 · 3 条关系'}</span></div><svg class="graph" viewBox="0 0 ${d.width} ${d.height}" aria-label="${mode==='instances'?'实例关系图':'本体结构图'}"><defs><filter id="node-shadow" x="-20%" y="-25%" width="140%" height="170%"><feDropShadow dx="0" dy="4" stdDeviation="7" flood-color="#4b648a" flood-opacity=".07"/></filter><marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="5" markerHeight="5" orient="auto"><path d="m0 0 8 4-8 4" fill="none" stroke="#a3b6d0" stroke-width="1.3"/></marker></defs><g id="graph-content">${paths}${nodes}</g></svg><div class="canvas-bottom"><div class="legend">${[['设备','blue'],['实验室','sage'],['人员','lilac'],['维修','amber']].map(([t,c])=>`<span><i style="background:${palette[c][1]}"></i>${t}</span>`).join('')}</div><div class="zoom"><button data-action="zoom-out" aria-label="缩小">−</button><output id="zoom-value">100%</output><button data-action="zoom-in" aria-label="放大">+</button><span class="divider"></span><button data-action="fit" aria-label="适应画布" title="适应画布">${icon('fit')}</button></div></div></div><section class="inspector" aria-label="选中对象详情">${inspector(sel)}</section>`;
}
function inspector(e){
 const raw=paragraphs[e.source],escaped=esc(raw);const quote=escaped.replace(esc(e.quote),`<mark>${esc(e.quote)}</mark>`);
 return `<div class="inspect-heading">${entityIcon(e)}<div><h3 class="inspect-title">${esc(e.name)}</h3><div class="inspect-sub">${esc(e.id)} · ${esc(e.type)}</div></div><span class="badge">${e.type==='领域类'?'类型定义':'原文有据'}</span></div><div class="inspect-body"><div class="attributes">${e.attrs.map(([k,v])=>`<div class="attribute"><span>${esc(k)}</span><span>${esc(v)}</span></div>`).join('')}</div><div class="evidence"><div class="evidence-title"><span>原文证据 · S${e.source+1}</span><button data-source="${e.source}">定位原文 ${icon('arrow')}</button></div><blockquote>${quote}</blockquote></div></div>`;
}
function entityTable(query=''){
 const matches=entities.filter(e=>(e.name+e.id+e.type).toLowerCase().includes(query.toLowerCase()));
 return matches.length?`<table><thead><tr><th>实例</th><th>类型</th><th>证据</th><th></th></tr></thead><tbody>${matches.map(e=>`<tr data-entity="${e.id}" tabindex="0" role="button" aria-label="查看${esc(e.name)}详情"><td><div class="table-name">${entityIcon(e)}<span>${esc(e.name)}<small>${e.id}</small></span></div></td><td><span class="badge">${e.type}</span></td><td><span class="text-link">S${e.source+1}</span></td><td>↗</td></tr>`).join('')}</tbody></table>`:'<div class="empty">没有找到匹配的实例</div>';
}
function render(){
 $$('.result-tabs button').forEach(b=>{b.setAttribute('aria-selected',b.dataset.tab===tab);b.id='tab-'+b.dataset.tab;b.setAttribute('aria-controls','result-view');b.tabIndex=b.dataset.tab===tab?0:-1;});
 $('#result-view').setAttribute('aria-labelledby','tab-'+tab);
 let html='';
 if(tab==='graph')html=renderGraph();
 if(tab==='entities')html=`<div class="view-content"><div class="view-head"><div><h2>抽取实例</h2><p>5 个具体对象，均可追溯至材料</p></div><label class="search-field">${icon('search')}<input id="entity-search" aria-label="搜索名称、类型或编号" placeholder="搜索实例…"></label></div><div id="entity-table">${entityTable()}</div></div>`;
 if(tab==='questions')html=`<div class="view-content"><div class="view-head"><div><h2>能力问题</h2><p>用问题检查材料的覆盖范围</p></div><span class="badge">3 条</span></div>${questions.map(([q,a,s,ok],i)=>`<article class="question-item"><div class="question-meta"><span>CQ · 00${i+1}</span><span class="answer-state ${ok?'':'missing'}">${ok?'材料可回答':'材料未提供'}</span></div><h3>${q}</h3><p class="question-answer">${a}</p><button class="text-link" data-source="${s}">查看材料 S${s+1} ↗</button></article>`).join('')}</div>`;
 if(tab==='issues')html=`<div class="view-content"><div class="view-head"><div><h2>校验提示</h2><p>保留结果，明确需要检查的地方</p></div><span class="badge">1 条待复核</span></div><div class="issue-box"><div class="issue-label">${icon('info')}属性命名 · 非运行失败</div><h3>不同类型中出现同名属性</h3><p>实验室和技术员都使用了 name 属性。</p><div class="issue-code">Laboratory.name<br>Technician.name</div><p>两项属性已有各自的类型标识，应分别保留。当前校验器将跨类同名判为异常，此项属于已识别的误报。</p></div><p class="honest-note">这是原运行结果中的提示。Demo 没有修改校验器，也未把 partial 状态改写为全部通过。</p></div>`;
 $('#result-view').innerHTML=html;
 if(tab==='graph'){applyTransform();setupPan();}
 if(tab==='entities')$('#entity-search').oninput=e=>$('#entity-table').innerHTML=entityTable(e.target.value);
}
function select(id){selected=id;mode=classes.some(e=>e.id===id)?'ontology':'instances';tab='graph';render();renderSource();}
function applyTransform(){const g=$('#graph-content');if(!g)return;const d=graphData();g.setAttribute('transform',`translate(${pan.x} ${pan.y}) translate(${d.width/2} ${d.height/2}) scale(${zoom}) translate(${-d.width/2} ${-d.height/2})`);$('#zoom-value').textContent=Math.round(zoom*100)+'%';}
function setupPan(){const svg=$('.graph');let start=null;
 svg.onpointerdown=e=>{if(e.target.closest('.node'))return;svg.setPointerCapture(e.pointerId);start={x:e.clientX,y:e.clientY,px:pan.x,py:pan.y};};
 svg.onpointermove=e=>{if(!start)return;const ratio=graphData().width/svg.getBoundingClientRect().width;pan={x:start.px+(e.clientX-start.x)*ratio,y:start.py+(e.clientY-start.y)*ratio};applyTransform();};
 svg.onpointerup=svg.onpointercancel=()=>start=null;
}
function modal(title,body){$('#dialog-title').textContent=title;$('#dialog-body').innerHTML=body;$('#dialog').showModal();}
function showSettings(){modal('构建偏好',`<p class="dialog-note">设计预览：仅调整本页选项，不修改正式工作台。</p><div class="form-row"><label for="cq-mode">能力问题</label><select id="cq-mode"><option value="auto" ${settings.cq==='auto'?'selected':''}>根据材料自动生成</option><option value="manual" ${settings.cq==='manual'?'selected':''}>手动指定数量</option></select></div><div class="form-row" id="manual-count" ${settings.cq==='auto'?'hidden':''}><label for="cq-count">问题数量</label><input id="cq-count" type="number" min="1" max="30" value="${settings.count}"></div><div class="form-row"><label>示例运行模型</label><p class="dialog-note">DeepSeek · deepseek-v4-pro</p></div><div class="dialog-actions"><button class="small-button" data-action="save-settings">应用到预览</button></div>`);$('#cq-mode').onchange=e=>$('#manual-count').hidden=e.target.value!=='manual';}
function locate(source){
 if(dirty){toast('输入已修改。请恢复固定样例后对照证据。');return;}
 renderSource(Number(source));$('#dialog').close();$('#source-'+source)?.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth',block:'nearest'});
}
function edit(){ $('#source-content').hidden=true;$('#source-edit').hidden=false;$('#editor').value=draft;$('#editor').focus(); }
function download(){const payload={demo:true,description:'固定样例的设计预览数据，非本次实时抽取',entities,relations:[{subject:'D101',predicate:'placedInLaboratory',object:'L201'},{subject:'D102',predicate:'placedInLaboratory',object:'L201'},{subject:'M101',predicate:'maintainedEquipment',object:'D101'},{subject:'M101',predicate:'maintenanceTechnician',object:'T101'}]};const u=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=u;a.download='ontology-demo-example.json';a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);toast('已导出标注为 Demo 的示例 JSON');}
const actions={
 'workspace':()=>{tab='graph';render();},
 'source':()=>locate(current().source),
 'search':()=>{tab='entities';render();$('#entity-search').focus();},
 'settings':showSettings,
 'close-dialog':()=>$('#dialog').close(),
 'save-settings':()=>{const count=Number($('#cq-count').value);if($('#cq-mode').value==='manual'&&(!Number.isInteger(count)||count<1||count>30)){toast('请输入 1 到 30 之间的整数');return;}settings={cq:$('#cq-mode').value,count};$('.option>span:last-child').innerHTML=(settings.cq==='auto'?'自动生成':settings.count+' 条')+icon('down');$('#dialog').close();toast('已应用到本页预览');},
 'new':()=>modal('新建研究',`<p class="dialog-note">可以编辑材料，体验输入方式。此 Demo 展示固定实验室结果，自定义文本需要在正式工作台运行。</p><div class="dialog-actions"><button class="small-button" data-action="import">导入文本</button><button class="small-button" data-action="new-draft">空白草稿</button></div>`),
 'new-draft':()=>{$('#dialog').close();draft='';dirty=true;renderSource();edit();},
 'import':()=>{$('#dialog').close();$('#file-input').click();},
 'edit':edit,
 'save-text':()=>{draft=$('#editor').value;dirty=draft!==sample;$('#source-content').hidden=false;$('#source-edit').hidden=true;renderSource();toast(dirty?'草稿已保存到本页，右侧示例未改变':'已恢复示例材料');},
 'history':()=>modal('最近打开',`<button class="step" data-action="open-example" style="width:100%;text-align:left">${entityIcon(entities[2])}<span><strong>实验室设备</strong><p>2026年10月16日 · 固定示例</p></span></button><p class="dialog-note">本 Demo 仅提供这一份样例，未连接正式运行历史。</p>`),
 'open-example':()=>{$('#dialog').close();draft=sample;dirty=false;tab='graph';$('#source-content').hidden=false;$('#source-edit').hidden=true;renderSource();render();},
 'preview':()=>modal('构建流程预览',`<p class="dialog-note">以下展示产品流程。当前为固定示例，不处理输入、不发送模型请求。</p>${[['理解材料','分段并保留原文位置'],['构建本体','生成能力问题、类型与属性'],['抽取实例','得到具体对象及其关系'],['对照证据','检查来源、覆盖与未解决问题']].map(([t,s],i)=>`<div class="step"><span class="step-num">${i+1}</span><div><strong>${t}</strong><p>${s}</p></div></div>`).join('')}<div class="dialog-actions"><button class="small-button" data-action="show-results">查看示例结果</button></div>`),
 'show-results':()=>{$('#dialog').close();tab='graph';render();$('.result-card').scrollIntoView({block:'nearest',behavior:'smooth'});},
 'zoom-in':()=>{zoom=Math.min(2,Math.round((zoom+.15)*100)/100);applyTransform();},
 'zoom-out':()=>{zoom=Math.max(.55,Math.round((zoom-.15)*100)/100);applyTransform();},
 'fit':()=>{zoom=1;pan={x:0,y:0};applyTransform();},
 'export':download
};
document.addEventListener('click',e=>{let t=e.target.closest('[data-action],[data-tab],[data-entity],[data-mode],[data-source],[data-skin]');if(!t)return;
 if(t.dataset.action)actions[t.dataset.action]?.();
 else if(t.dataset.tab){tab=t.dataset.tab;render();}
 else if(t.dataset.entity)select(t.dataset.entity);
 else if(t.dataset.mode){mode=t.dataset.mode;selected=mode==='instances'?'M101':'MaintenanceRecord';zoom=1;pan={x:0,y:0};render();renderSource();}
 else if(t.dataset.source!==undefined)locate(t.dataset.source);
 else if(t.dataset.skin){document.body.classList.toggle('skin-linen',t.dataset.skin==='linen');$$('[data-skin]').forEach(b=>{b.classList.toggle('active',b===t);b.setAttribute('aria-pressed',b===t);});$('#skin-name').textContent=t.dataset.skin==='linen'?'暖纸色':'珍珠白';}
});
document.addEventListener('keydown',e=>{const node=e.target.closest('[data-entity]');if(node&&(e.key==='Enter'||e.key===' ')){e.preventDefault();select(node.dataset.entity);$('.node[data-entity="'+selected+'"]')?.focus();}if(e.target.matches('[role=tab]')&&['ArrowLeft','ArrowRight','Home','End'].includes(e.key)){e.preventDefault();const tabs=$$('.result-tabs button');let i=tabs.indexOf(e.target);i=e.key==='Home'?0:e.key==='End'?tabs.length-1:(i+(e.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;tab=tabs[i].dataset.tab;render();tabs[i].focus();}});
$('#file-input').onchange=async e=>{const f=e.target.files[0];if(!f)return;if(f.size>1000000){toast('Demo 请导入小于 1 MB 的文本');return;}draft=await f.text();dirty=draft!==sample;renderSource();edit();toast('文本已载入草稿，示例结果未改变');e.target.value='';};
$('#dialog').addEventListener('click',e=>{if(e.target===$('#dialog')){const r=$('#dialog').getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)$('#dialog').close();}});
window.addEventListener('resize',()=>{const c=innerWidth<=760;if(c!==compact){compact=c;if(tab==='graph')render();}});
renderSource();render();
