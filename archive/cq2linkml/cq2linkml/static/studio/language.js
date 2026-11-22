/* One display contract for tables, graph, legend and details. No network calls. */
'use strict';
var StudioLanguage=(()=>{
 const text=value=>value==null?'':String(value),key=(kind,domain,id)=>JSON.stringify([kind,text(domain),text(id)]);
 const chinese=value=>/[\u3400-\u9fff]/.test(text(value))&&!/[A-Za-z]/.test(text(value));
 const types={string:'文本',integer:'整数',float:'小数',double:'小数',boolean:'布尔值',date:'日期',datetime:'日期时间',dateTime:'日期时间',true:'是',false:'否',object:'对象属性',data:'数据属性'};
 function create(result,language='zh'){
  const terms=result?.display_labels?.terms||{},im=result?.intermediate_model||{},classes=new Map((im.classes||[]).map(c=>[c.id,c]));
  const lookup=(kind,domain,id)=>terms[key(kind,domain,id)]||{};
  function label(kind,domain,id,original=''){
   const item=lookup(kind,domain,id),raw=kind==='class'?classes.get(id):null;
   if(language==='en')return item.en||raw?.bilingual?.label_en||original||raw?.label||text(id);
   const candidates=[item.zh,raw?.bilingual?.label_zh,raw?.label,original];
   return candidates.find(chinese)||'中文名称待补齐';
  }
  function property(kind,domain,id,original=''){
   let item=lookup(kind,domain,id);
   if(!Object.keys(item).length){
    const matches=Object.entries(terms).filter(([k])=>{const parts=JSON.parse(k);return parts[0]===kind&&parts[2]===id;});
    if(matches.length===1)item=matches[0][1];
   }
   if(language==='en')return item.en||original||text(id);
   return [item.zh,original].find(chinese)||'中文属性名待补齐';
  }
  function definition(kind,domain,id,original=''){
   const item=lookup(kind,domain,id);
   if(language==='en')return item.definition_en||original;
   return [item.definition_zh,original].find(chinese)||(original?'中文说明待补齐':'');
  }
  function prose(value){
   let output=text(value);if(language==='en')return output;
   const candidates=new Map(Object.entries(types));
   for(const [k,item] of Object.entries(terms)){const [,domain,id]=JSON.parse(k);if(item.zh)candidates.set(id,item.zh);if(domain&&id&&item.zh)candidates.set(domain+'.'+id,item.zh);}
   for(const [from,to] of [...candidates].sort((a,b)=>b[0].length-a[0].length)){
    if(!from)continue;const escaped=from.replace(/[.*+?^${}()|[\]\\]/g,'\\$&');output=output.replace(new RegExp('\\b'+escaped+'\\b','g'),()=>to);
   }
   return /[A-Za-z]/.test(output)?'此项存在待复核内容，请展开完整技术记录核对。':output;
  }
  function issue(item){
   const raw=typeof item==='string'?{element:'待复核',reason:item}:item||{};
   if(language==='en')return {title:raw.element||'待复核',reason:raw.reason||'此项需要进一步核对。'};
   const element=text(raw.element),reason=text(raw.reason),dot=element.lastIndexOf('.');
   let title=prose(element||'待复核');
   if(dot>0){
    const domain=element.slice(0,dot),id=element.slice(dot+1);
    const kind=(im.object_properties||[]).some(p=>p.domain===domain&&p.id===id)?'object':'data';
    title=className(domain)+' · '+property(kind,domain,id);
   }
   const ranges=raw.candidates?.length?raw.candidates:[...reason.matchAll(/['"]([^'"]+)['"]/g)].map(m=>m[1]);
   if(/range.*conflict/.test(raw.conflict_type||'')||/range 冲突/.test(reason)){
    const names=ranges.map(id=>types[id]||className(id));
    return {title,reason:'同一属性的取值类型不一致：'+names.join('与')+'。请核对原文后确定应使用的类型。'};
   }
   const repeated=reason.match(/^数据属性 (.+?) 出现在多个 domain 中[：:](.+)$/);
   if(repeated){
    const id=repeated[1],domains=[...repeated[2].matchAll(/['"]([^'"]+)['"]/g)].map(m=>m[1]);
    const names=[...new Set(domains.map(domain=>property('data',domain,id)))];
    return {title:'跨类同名属性 · '+names.join('、'),reason:'“'+names.join('、')+'”同时用于'+domains.map(className).join('、')+'。跨类同名属性不一定是错误，请核对各自含义和取值类型。'};
   }
   return {title,reason:prose(reason||'此项需要进一步核对。')};
  }
  const className=id=>label('class','',id);
  const entity=e=>label('entity',e.class_name,e.entity_id,e.label||className(e.class_name));
  const searchClass=id=>[id,classes.get(id)?.label,lookup('class','',id).zh,lookup('class','',id).en].filter(Boolean).join(' ');
  function value(domain,attr){
   const raw=text(attr.value);if(attr.property_type==='object')return text(attr.target_id);
   if(language==='en')return raw;
   if(types[raw])return types[raw];
   if(!/[A-Za-z]/.test(raw)||/^[A-Z]+\d+$/.test(raw))return raw;
   return lookup('value',domain,JSON.stringify([attr.attr_name,raw])).zh||'中文属性值待补齐';
  }
  return {language,label,property,definition,prose,issue,className,entity,searchClass,value,
   datatype:id=>language==='zh'?(types[id]||className(id)):text(id),
   searchEntity:e=>[e.entity_id,e.label,entity(e),searchClass(e.class_name)].join(' ')};
 }
 return {create,key,chinese};
})();
