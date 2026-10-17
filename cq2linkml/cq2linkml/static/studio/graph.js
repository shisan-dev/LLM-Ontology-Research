/* Real result data -> directed graph. Layout is local Dagre; no model or CDN calls. */
'use strict';
var StudioGraph = (() => {
 const str = v => v == null ? '' : String(v);
 const esc = v => str(v).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 const unique = list => [...new Set(list.filter(Boolean).map(str))];
 const identity = (type,id) => JSON.stringify([str(type),str(id)]);
 const short = (text,n) => {const chars=Array.from(str(text));return chars.length>n?chars.slice(0,n-1).join('')+'…':chars.join('');};
 const width = text => Array.from(str(text)).reduce((n,c)=>n+(/[^\x00-\xff]/.test(c)?14:7.6),0);
 const color = type => {let h=0;for(const c of str(type))h=(h*31+c.codePointAt(0))>>>0;return h%6;};
 const symbol = name => typeof ico === 'function' ? ico(name) : '';
 const typeIcon = type => /person|technician|reader|student|人员/i.test(type)?'person':/laboratory|room|实验室/i.test(type)?'lab':/maintenance|repair|维修/i.test(type)?'tool':/device|computer|disk|设备/i.test(type)?'device':'layers';
 function build(result,mode='instances',options={}) {
  const display=options.language&&typeof StudioLanguage!=='undefined'?StudioLanguage.create(result,options.language):null;
  const im=result?.intermediate_model||{},classes=im.classes||[],classLabels=new Map(classes.map(c=>[str(c.id),display?display.className(c.id):str(c.label||c.id)]));
  const nodes=[],edges=[],omitted=[],index=new Map(),byId=new Map();
  const addNode=n=>{if(index.has(n.key)){omitted.push('重复节点 '+n.id);return;}index.set(n.key,n);nodes.push(n);if(!byId.has(n.id))byId.set(n.id,[]);byId.get(n.id).push(n);};
  if(mode==='ontology') {
   for(const c of classes){if(!c.id){omitted.push('缺少编号的类');continue;}addNode({key:identity('class',c.id),id:str(c.id),label:display?display.className(c.id):str(c.label||c.id),type:str(c.id),typeLabel:classLabels.get(c.id),searchTerms:display?.searchClass(c.id)||c.id,raw:c,attributes:(im.data_properties||[]).filter(p=>p.domain===c.id),quotes:unique((c.evidence_items||[]).map(e=>e.evidence_quote||e.quote)),segments:unique(c.evidence_ids||[])});}
   for(const [i,p] of (im.object_properties||[]).entries()) {
    const from=index.get(identity('class',p.domain)),to=index.get(identity('class',p.range));
    if(!from||!to){omitted.push(str(p.domain)+'.'+str(p.id)+' → '+str(p.range)+'（类不存在）');continue;}
    edges.push({key:'p'+i,source:from.key,target:to.key,label:display?display.property('object',p.domain,p.id,p.label):str(p.label||p.id),raw:p,quotes:unique((p.evidence_items||[]).map(e=>e.evidence_quote||e.quote)),segments:unique(p.evidence_ids||[])});
   }
  } else {
   const ex=result?.instances||result?.extraction||{};
   for(const e of ex.entities||[]){if(!e.entity_id){omitted.push('缺少编号的实例');continue;}const type=str(e.class_name);addNode({key:identity(type,e.entity_id),id:str(e.entity_id),label:display?display.entity(e):str(e.label||e.entity_id),type,typeLabel:classLabels.get(type)||(display?display.className(type):type)||'未分类',searchTerms:display?.searchEntity(e)||'',raw:e,attributes:e.attributes||[],quotes:unique([e.evidence_quote]),segments:unique(e.evidence_ids||[])});}
   const resolve=(id,type)=>type?index.get(identity(type,id)):byId.get(str(id))?.length===1?byId.get(str(id))[0]:null;
   for(const [i,r] of (ex.relations||[]).entries()){
    const from=resolve(r.source_id,r.source_class),to=resolve(r.target_id,r.target_class);
    if(!from||!to){omitted.push(str(r.source_id)+' — '+str(r.property_name)+' → '+str(r.target_id)+'（端点缺失或不唯一）');continue;}
    edges.push({key:'r'+i,source:from.key,target:to.key,label:display?display.property('object',from.type,r.property_name):str(r.property_name),raw:r,quotes:unique([r.evidence_quote]),segments:unique(r.evidence_ids||[])});
   }
  }
  return {mode,nodes,edges,omitted};
 }
 function layout(model,direction='LR') {
  if(!model.nodes.length)return {...model,width:0,height:0};
  const g=new dagre.graphlib.Graph({multigraph:true});
  g.setGraph({rankdir:direction,nodesep:34,ranksep:64,edgesep:26,marginx:38,marginy:38,acyclicer:'greedy'});
  g.setDefaultEdgeLabel(()=>({}));
  for(const n of model.nodes)g.setNode(n.key,{width:216,height:80});
  for(const e of model.edges)g.setEdge(e.source,e.target,{width:Math.max(48,Math.min(170,width(e.label)+18)),height:22,labelpos:'c'},e.key);
  dagre.layout(g);
  const nodes=model.nodes.map(n=>({...n,...g.node(n.key)}));
  const edges=model.edges.map(e=>({...e,...g.edge({v:e.source,w:e.target,name:e.key})}));
  // Explicitly anchor self relations to the same card in both layout directions.
  for(const e of edges.filter(e=>e.source===e.target)){
   const n=nodes.find(n=>n.key===e.source);
   if(direction==='LR'){
    const y=Math.max(n.y+n.height/2+40,e.y+12);e.x=n.x;e.y=y;
    e.points=[{x:n.x+54,y:n.y+n.height/2},{x:n.x+54,y},{x:n.x,y},{x:n.x-54,y},{x:n.x-54,y:n.y+n.height/2}];
   }else{
    const x=Math.max(n.x+n.width/2+e.width+30,e.x+e.width/2+20),y=n.y-30;e.x=x-e.width/2-12;e.y=y;
    e.points=[{x:n.x+n.width/2,y:n.y-16},{x:n.x+n.width/2+15,y},{x,y},{x,y:n.y+30},{x:n.x+n.width/2+15,y:n.y+30},{x:n.x+n.width/2,y:n.y+16}];
   }
  }
  const maxX=Math.max(...nodes.map(n=>n.x+n.width/2),...edges.flatMap(e=>[e.x+e.width/2,...e.points.map(p=>p.x)]));
  const maxY=Math.max(...nodes.map(n=>n.y+n.height/2),...edges.flatMap(e=>[e.y+12,...e.points.map(p=>p.y)]));
  return {...model,width:maxX+38,height:maxY+38,nodes,edges};
 }
 function curve(points) {
  if(!points?.length)return '';
  let path=`M ${points[0].x} ${points[0].y}`;
  for(let i=1;i<points.length-1;i++){
   const a=points[i-1],b=points[i],c=points[i+1],d1=Math.hypot(b.x-a.x,b.y-a.y),d2=Math.hypot(c.x-b.x,c.y-b.y),r=Math.min(14,d1/2,d2/2);
   if(!d1||!d2)continue;
   path+=` L ${b.x-(b.x-a.x)*r/d1} ${b.y-(b.y-a.y)*r/d1} Q ${b.x} ${b.y} ${b.x+(c.x-b.x)*r/d2} ${b.y+(c.y-b.y)*r/d2}`;
  }
  const end=points.at(-1);return path+` L ${end.x} ${end.y}`;
 }
 function mount(container,result,options={}) {
  const display=options.language&&typeof StudioLanguage!=='undefined'?StudioLanguage.create(result,options.language):null;
  let mode=options.mode||'instances',model,selected=null,selectionKind='node',query='',view={x:0,y:0,k:1},fitted=true,pointer=null,destroyed=false,lastSize=null;
  const marker='rg-arrow-'+Math.random().toString(36).slice(2);
  container.innerHTML=`<section class="rg" aria-label="关系图"><div class="rg-toolbar"><div class="segmented" role="group" aria-label="图谱类型"><button type="button" data-rg-mode="instances" aria-pressed="${mode==='instances'}">实例关系</button><button type="button" data-rg-mode="ontology" aria-pressed="${mode==='ontology'}">本体结构</button></div><label class="rg-search">${symbol('search')}<input aria-label="搜索图中节点" placeholder="查找节点"></label><button type="button" class="ib" data-rg-action="fit" title="适应画布" aria-label="适应画布">${symbol('fit')}</button></div><div class="rg-viewport"><svg class="rg-svg" role="group" aria-label="关系图画布，可拖动、缩放，按 Tab 选择节点"><defs><marker id="${marker}" markerWidth="9" markerHeight="9" refX="7" refY="4" orient="auto" markerUnits="userSpaceOnUse"><path d="M 1 1 L 7 4 L 1 7"/></marker></defs><g class="rg-scene"><g class="rg-edges"></g><g class="rg-nodes"></g></g></svg><div class="rg-empty" hidden></div></div><div class="rg-footer"><div class="rg-legend" aria-label="节点类别"></div><div class="rg-zoom"><button type="button" data-rg-action="out" aria-label="缩小关系图">−</button><output aria-label="关系图缩放比例">100%</output><button type="button" data-rg-action="in" aria-label="放大关系图">+</button></div></div><div class="rg-status" role="status"></div><details class="rg-notice" hidden><summary></summary><ul></ul></details><section class="rg-detail" aria-label="节点或关系详情" hidden></section></section>`;
  const root=container.querySelector('.rg'),svg=root.querySelector('.rg-svg'),viewport=root.querySelector('.rg-viewport'),scene=root.querySelector('.rg-scene'),detail=root.querySelector('.rg-detail');
  const apply=()=>{scene.setAttribute('transform',`translate(${view.x} ${view.y}) scale(${view.k})`);root.querySelector('output').value=Math.round(view.k*100)+'%';};
  function fit(){if(!model?.nodes.length)return;const w=viewport.clientWidth,h=viewport.clientHeight;if(!w||!h)return;view.k=Math.min(1.15,(w-32)/model.width,(h-32)/model.height);view.k=Math.max(.02,view.k);view.x=(w-model.width*view.k)/2;view.y=(h-model.height*view.k)/2;fitted=true;apply();}
  function zoom(factor,x=viewport.clientWidth/2,y=viewport.clientHeight/2){const k=Math.max(.02,Math.min(2.5,view.k*factor)),r=k/view.k;view={k,x:x-(x-view.x)*r,y:y-(y-view.y)*r};fitted=false;apply();}
  function draw(){
   selected=null;detail.hidden=true;
   try{const data=build(result,mode,options),horizontal=layout(data,'LR'),vertical=layout(data,'TB');const score=m=>Math.min((viewport.clientWidth-32)/(m.width||1),(viewport.clientHeight-32)/(m.height||1));model=score(vertical)>score(horizontal)*1.12?vertical:horizontal;}catch(e){root.querySelector('.rg-empty').hidden=false;root.querySelector('.rg-empty').textContent='关系图暂时无法布局，请先查看本体或实例表格。';console.error('Graph layout:',e);return;}
   root.querySelector('.rg-edges').innerHTML=model.edges.map((e,i)=>`<g class="rg-edge" data-edge="${i}" role="button" tabindex="0" aria-label="关系：${esc(e.label)}，${esc(model.nodes.find(n=>n.key===e.source)?.label)} → ${esc(model.nodes.find(n=>n.key===e.target)?.label)}"><title>${esc(e.label)}</title><path class="rg-edge-hit" d="${curve(e.points)}"/><path class="rg-line" d="${curve(e.points)}" marker-end="url(#${marker})"/><text class="rg-edge-label" x="${e.x}" y="${e.y}" text-anchor="middle" dy=".35em">${esc(short(e.label,23))}</text></g>`).join('');
   root.querySelector('.rg-nodes').innerHTML=model.nodes.map((n,i)=>`<g class="rg-node rg-color-${color(n.type)}" data-node="${i}" role="button" tabindex="0" aria-label="${esc(n.label)}，${esc(n.id)}，${esc(n.typeLabel)}" aria-pressed="false" transform="translate(${n.x-n.width/2} ${n.y-n.height/2})"><title>${esc(n.label)} · ${esc(n.id)} · ${esc(n.typeLabel)}</title><rect class="rg-frame" width="${n.width}" height="${n.height}" rx="12"/><rect class="rg-icon-bg" x="16" y="21" width="36" height="36" rx="10"/><svg x="24" y="29" width="20" height="20" viewBox="0 0 24 24" class="rg-symbol">${typeof icons==='object'?(icons[typeIcon(n.type)]||icons.layers):''}</svg><text class="rg-node-label" x="65" y="34">${esc(short(n.label,Math.max(7,Math.floor(140/Math.max(7.6,width(n.label)/Array.from(n.label).length)))))}</text><text class="rg-node-id" x="65" y="56">${esc(short(display?.language==='zh'&&mode==='ontology'?'领域类':n.label===n.id?n.typeLabel:n.id,21))}</text><circle class="rg-selection-dot" cx="201" cy="14" r="3"/></g>`).join('');
   const types=[...new Map(model.nodes.map(n=>[n.type,n])).values()];
   root.querySelector('.rg-legend').innerHTML=types.map(n=>`<span class="rg-color-${color(n.type)}" title="${esc(n.typeLabel)}"><i></i>${esc(n.typeLabel)}</span>`).join('');
   const empty=root.querySelector('.rg-empty');empty.hidden=!!model.nodes.length;empty.innerHTML=mode==='instances'?'暂无实例数据<br><span>可以切换到本体结构，查看已生成的类与关系。</span>':'暂无本体结构';
   const notice=root.querySelector('.rg-notice');notice.hidden=!model.omitted.length;notice.querySelector('summary').textContent=`${model.omitted.length} 项数据未绘制`;notice.querySelector('ul').innerHTML=model.omitted.map(s=>`<li>${esc(display?display.prose(s):s)}</li>`).join('');
   root.querySelector('.rg-status').textContent=`${model.nodes.length} 个${mode==='instances'?'实例':'类'} · ${model.edges.length} 条关系`;
   root.querySelectorAll('[data-rg-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.rgMode===mode)));
   highlight();fit();
  }
  function highlight(){
   const q=query.trim().toLocaleLowerCase(),matches=new Set(model.nodes.filter(n=>[n.label,n.id,n.type,n.typeLabel,n.searchTerms].join(' ').toLocaleLowerCase().includes(q)).map(n=>n.key));
   const selectedNode=selectionKind==='node'&&selected!==null?model.nodes[selected]:null,selectedEdge=selectionKind==='edge'&&selected!==null?model.edges[selected]:null;
   root.querySelectorAll('[data-node]').forEach(el=>{const i=Number(el.dataset.node),n=model.nodes[i],active=selectedNode===n||selectedEdge&&(n.key===selectedEdge.source||n.key===selectedEdge.target);el.classList.toggle('is-selected',!!active);el.classList.toggle('is-dimmed',!!q&&!matches.has(n.key));el.setAttribute('aria-pressed',String(!!active));});
   root.querySelectorAll('[data-edge]').forEach(el=>{const e=model.edges[Number(el.dataset.edge)];el.classList.toggle('is-selected',e===selectedEdge||!!selectedNode&&(e.source===selectedNode.key||e.target===selectedNode.key));el.classList.toggle('is-dimmed',!!q&&!matches.has(e.source)&&!matches.has(e.target));});
   root.querySelector('.rg-status').textContent=q?`匹配 ${matches.size} 个节点`:`${model.nodes.length} 个${mode==='instances'?'实例':'类'} · ${model.edges.length} 条关系`;
  }
  function evidence(item){
   return item.quotes.map((quote,i)=>`<div class="rg-evidence"><blockquote>${esc(quote)}</blockquote><button type="button" class="link-button" data-rg-quote="${i}">查看原文 ↗</button></div>`).join('')+item.segments.map(id=>`<button type="button" class="link-button" data-rg-segment="${esc(id)}">原文 ${esc(id)} ↗</button>`).join(' ');
  }
  function select(kind,i){
   selectionKind=kind;selected=i;const item=(kind==='node'?model.nodes:model.edges)[i];if(!item)return;
   let title=item.label,subtitle,body='';
   if(kind==='node'){
    subtitle=mode==='instances'?item.id+' · '+item.typeLabel:display?.language==='zh'?'本体概念':item.id;
    body=(item.raw.definition?`<p class="rg-definition">${esc(display?display.definition('class','',item.id,item.raw.definition):item.raw.definition)}</p>`:'')+`<dl class="rg-attributes">${item.attributes.map(a=>`<div><dt>${esc(display?display.property(a.property_type==='object'?'object':'data',mode==='ontology'?item.id:item.type,a.attr_name||a.id,a.label):a.attr_name||a.label||a.id)}</dt><dd>${esc(display?(mode==='ontology'?display.datatype(a.datatype||a.range||''):display.value(item.type,a)):(mode==='ontology'?a.datatype||a.range||'':a.property_type==='object'?a.target_id:a.value))}</dd></div>`).join('')}</dl>`;
    const adjacent=model.edges.map((e,index)=>({e,index})).filter(({e})=>e.source===item.key||e.target===item.key);
    if(adjacent.length)body+=`<div class="rg-related">${adjacent.map(({e,index})=>{const out=e.source===item.key,other=model.nodes.find(n=>n.key===(out?e.target:e.source));return `<button type="button" data-rg-edge-link="${index}" title="查看关系详情">${out?'→':'←'} ${esc(e.label)} <span>${esc(other.label)}</span></button>`;}).join('')}</div>`;
   } else {
    const from=model.nodes.find(n=>n.key===item.source),to=model.nodes.find(n=>n.key===item.target);
    subtitle=from.label+' → '+to.label;
    body=`<p class="rg-definition">${esc(from.id)} → ${esc(to.id)}</p>`+(item.raw.inverse_of?`<p class="rg-definition">逆关系：${esc(display?display.property('object',item.raw.range,item.raw.inverse_of):item.raw.inverse_of)}</p>`:'');
   }
   const refs=evidence(item);
   detail.innerHTML=`<header><div><h3>${esc(title)}</h3><p>${esc(subtitle)}</p></div><button type="button" class="ib" data-rg-action="close" aria-label="关闭图谱详情">${symbol('close')}</button></header>${body}${refs||'<p class="rg-no-evidence">此项未提供原文引用</p>'}`;
   detail.hidden=false;highlight();
  }
  function clearSelection(){detail.hidden=true;selected=null;highlight();}
  let suppressClick=false;
  root.addEventListener('click',event=>{
   const node=event.target.closest('[data-node]'),edge=event.target.closest('[data-edge]'),button=event.target.closest('button');
   if(suppressClick){suppressClick=false;return;}
   if(node){select('node',Number(node.dataset.node));return;}
   if(edge){select('edge',Number(edge.dataset.edge));return;}
   if(button?.dataset.rgMode){if(mode!==button.dataset.rgMode){mode=button.dataset.rgMode;options.onMode?.(mode);draw();}return;}
   if(button?.dataset.rgQuote!==undefined){const item=(selectionKind==='node'?model.nodes:model.edges)[selected];options.onEvidence?.(item.quotes[Number(button.dataset.rgQuote)],'');return;}
   if(button?.dataset.rgSegment){options.onEvidence?.('',button.dataset.rgSegment);return;}
   if(button?.dataset.rgEdgeLink!==undefined){select('edge',Number(button.dataset.rgEdgeLink));detail.querySelector('[data-rg-action="close"]').focus({preventScroll:true});return;}
   switch(button?.dataset.rgAction){case 'fit':fit();break;case 'in':zoom(1.25);break;case 'out':zoom(.8);break;case 'close':{const previous=selectionKind==='node'?`[data-node="${selected}"]`:`[data-edge="${selected}"]`;clearSelection();root.querySelector(previous)?.focus({preventScroll:true});break;}}
   if(event.target===svg)clearSelection();
  });
  root.addEventListener('keydown',event=>{
   if(event.target.tagName==='INPUT')return;
   const node=event.target.closest('[data-node]'),edge=event.target.closest('[data-edge]');
   if((node||edge)&&['Enter',' '].includes(event.key)){event.preventDefault();select(node?'node':'edge',Number(node?node.dataset.node:edge.dataset.edge));return;}
   if(['+','=','-','0','Escape'].includes(event.key)){event.preventDefault();if(event.key==='Escape')clearSelection();else if(event.key==='0')fit();else zoom(event.key==='-'?.8:1.25);}
  });
  root.querySelector('input').addEventListener('input',event=>{query=event.target.value;highlight();});
  root.querySelector('input').addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();const n=model.nodes.find(n=>[n.label,n.id,n.type,n.typeLabel,n.searchTerms].join(' ').toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));if(n){view.k=1;view.x=viewport.clientWidth/2-n.x;view.y=viewport.clientHeight/2-n.y;fitted=false;apply();select('node',model.nodes.indexOf(n));}}});
  viewport.addEventListener('wheel',event=>{event.preventDefault();const r=viewport.getBoundingClientRect();zoom(Math.exp(-event.deltaY*.0015),event.clientX-r.left,event.clientY-r.top);},{passive:false});
  viewport.addEventListener('pointerdown',event=>{if(event.button!==0)return;suppressClick=false;pointer={id:event.pointerId,x:event.clientX,y:event.clientY,vx:view.x,vy:view.y,moved:false};});
  viewport.addEventListener('pointermove',event=>{if(!pointer||event.pointerId!==pointer.id)return;const dx=event.clientX-pointer.x,dy=event.clientY-pointer.y;if(!pointer.moved&&Math.hypot(dx,dy)<4)return;if(!pointer.moved){pointer.moved=true;viewport.setPointerCapture(event.pointerId);viewport.classList.add('is-panning');}view.x=pointer.vx+dx;view.y=pointer.vy+dy;fitted=false;apply();});
  const endPointer=event=>{if(pointer?.id!==event.pointerId)return;suppressClick=pointer.moved;if(viewport.hasPointerCapture(event.pointerId))viewport.releasePointerCapture(event.pointerId);pointer=null;viewport.classList.remove('is-panning');};
  viewport.addEventListener('pointerup',endPointer);viewport.addEventListener('pointercancel',endPointer);
  const observer=new ResizeObserver(()=>{if(destroyed)return;const next={w:viewport.clientWidth,h:viewport.clientHeight};if(!next.w||!next.h)return;if(fitted)fit();else if(lastSize){view.x+=(next.w-lastSize.w)/2;view.y+=(next.h-lastSize.h)/2;apply();}lastSize=next;});
  draw();observer.observe(viewport);
  return {destroy(){destroyed=true;observer.disconnect();}};
 }
 return {build,layout,mount};
})();
