'use strict';
const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
const escape=s=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icons={
 network:'<path d="m8 7 7 3M8 8l1 8m3 2 5-5"/><circle cx="5" cy="5" r="3"/><circle cx="19" cy="11" r="3"/><circle cx="10" cy="19" r="3"/>',
 plus:'<path d="M12 5v14M5 12h14"/>',clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
 grid:'<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/>',
 file:'<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9Zm0 0v6h6M8 13h8m-8 4h5"/>',
 settings:'<path d="M3 7h5m4 0h9M3 17h9m4 0h5"/><circle cx="10" cy="7" r="2"/><circle cx="14" cy="17" r="2"/>',
 arrow:'<path d="M5 12h14m-5-5 5 5-5 5"/>',down:'<path d="m7 10 5 5 5-5"/>',chevron:'<path d="m9 6 6 6-6 6"/>',up:'<path d="M12 19V5m-5 5 5-5 5 5"/>',
 download:'<path d="M12 3v12m-4-4 4 4 4-4M4 15v5h16v-5"/>',search:'<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',close:'<path d="m6 6 12 12M18 6 6 18"/>',
 check:'<path d="m5 12 4 4L19 6"/>',device:'<rect x="4" y="3" width="16" height="18" rx="3"/><circle cx="12" cy="12" r="4"/><path d="M8 6h2m6 0h.01M12 8v4l3 2"/>',
 lab:'<path d="M5 21V5h14v16M3 21h18M9 21v-5h6v5M9 8h1m4 0h1m-6 4h1m4 0h1"/>',person:'<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',
 tool:'<path d="M14 4a6 6 0 0 0-7 8L3 17a3 3 0 0 0 4 4l5-5a6 6 0 0 0 8-7l-4 3-4-4Z"/>',fit:'<path d="M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5"/>',
 info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v.5"/>',attach:'<path d="m8 13 7-7a3 3 0 0 1 4 4l-9 9a5 5 0 0 1-7-7l9-9"/>',
 copy:'<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V3H3v13h5"/>',steps:'<path d="M9 5h12M9 12h12M9 19h12M3 5h.1M3 12h.1M3 19h.1"/>',
 panel:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16"/>',spark:'<path d="m12 2 2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5Z"/>',layers:'<path d="m12 3 10 6-10 6L2 9Zm-9 11 9 5 9-5m-18 5 9 5 9-5"/>'
};
const ico=n=>`<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${icons[n]||icons.file}</svg>`;
const I=(n,action,label)=>`<button class="ib" data-action="${action}" aria-label="${label}" title="${label}">${ico(n)}</button>`;
const paragraphs=['实验室 L201 名称为材料分析实验室。设备 D101 是一台离心机，设备 D102 是一台显微镜，两台设备都放置在实验室 L201。','技术员 T101 姓名为李明。维修记录 M101 表示：李明于2026年10月8日维修了设备 D101，维修内容为更换电机。','本材料没有提供设备 D102 的维修记录，也没有提供这两台设备的购买日期。'];
const sample=paragraphs.join('\n\n');
const entities=[
 {id:'D101',name:'离心机',type:'设备',class:'Equipment',icon:'device',color:'blue',source:0,attrs:[['编号','D101'],['设备类型','离心机'],['所在实验室','L201']],quote:'设备 D101 是一台离心机',relations:[['位于','L201']]},
 {id:'D102',name:'显微镜',type:'设备',class:'Equipment',icon:'device',color:'blue',source:0,attrs:[['编号','D102'],['设备类型','显微镜'],['所在实验室','L201']],quote:'设备 D102 是一台显微镜',relations:[['位于','L201']]},
 {id:'L201',name:'材料分析实验室',type:'实验室',class:'Laboratory',icon:'lab',color:'green',source:0,attrs:[['编号','L201'],['名称','材料分析实验室']],quote:'实验室 L201 名称为材料分析实验室',relations:[['关联设备','D101'],['关联设备','D102']]},
 {id:'T101',name:'李明',type:'技术员',class:'Technician',icon:'person',color:'violet',source:1,attrs:[['编号','T101'],['姓名','李明']],quote:'技术员 T101 姓名为李明',relations:[['参与维修','M101']]},
 {id:'M101',name:'更换电机',type:'维修记录',class:'MaintenanceRecord',icon:'tool',color:'tan',source:1,attrs:[['记录编号','M101'],['维修日期','2026-10-08'],['维修设备','D101']],quote:'李明于2026年10月8日维修了设备 D101，维修内容为更换电机。',relations:[['维修设备','D101'],['维修人员','T101']]}
];
const colors={blue:['#f0f4f6','#7e9ca9'],green:['#f0f5ef','#8a9e7e'],violet:['#f4f1f6','#a393ae'],tan:['#f8f3ed','#baa184']};
const classes=[['Equipment','设备','device','blue',0],['Laboratory','实验室','lab','green',0],['Technician','技术员','person','violet',1],['MaintenanceRecord','维修记录','tool','tan',1]].map(([id,name,icon,color,source])=>({id,name,icon,color,source,type:'领域类',class:id,attrs:[['类型标识',id],['实例数量',id==='Equipment'?'2':'1']],quote:paragraphs[source],relations:[]}));
const questions=[['材料分析实验室（L201）中放置了哪些设备？','离心机 D101 与显微镜 D102。',0,true],['技术员李明在2026年10月8日对哪台设备进行了维修？维修内容是什么？','设备 D101，维修内容为更换电机。',1,true],['设备 D102 的维修记录是什么？','材料未提供，保留为未知。',2,false]];
