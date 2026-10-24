"""Create a new Word supplement from independently verified complete results.
Uses the bundled document runtime; never modifies the source report.
"""
from pathlib import Path
import json,hashlib,shutil
from docx import Document
from docx.shared import Pt,Inches,RGBColor
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT

ROOT=Path(__file__).resolve().parent;PROJECT=Path('/Users/a1/LLM-Ontology-Research');OUT=ROOT/'outputs';DELIVERY=PROJECT/'reports/group-meeting/2026-10-24-全局规划消融'
SOURCE=PROJECT/'reports/group-meeting/2026-10-24-CQ4OE原版A对照/研究进展与实验报告_CQ4OE对照补充版.docx'
NAMES={'deepseek-v4.1-flash-1017':'DeepSeek v4.1 Flash 1017','qwen3.8-flash':'Qwen 3.8 Flash（千问）'}
LABELS={'all_direct':'一次生成 无规划','cq_direct':'逐CQ 无规划','all_planned':'一次生成 有规划','cq_planned':'逐CQ 有规划','all_coverage':'一次生成 覆盖提示','all_planned_targeted':'规划后 定点补全','cq_planned_targeted':'逐CQ规划后 定点补全','all_planned_review':'规划后 一般复查','A_shared_plan':'原版A 共享规划','all_reflection_control':'一般思考后 一次生成'}
read=lambda p:json.loads(Path(p).read_text())
summary=read(OUT/'analysis/summary.json');verification=read(OUT/'analysis/final-verification.json')
assert verification['status']=='pass' and verification['complete_360_live_states']
lookup={(r['model'],r['variant'],r['representation']):r for r in summary['summary'] if r['cohort']=='live'}
DELIVERY.mkdir(parents=True,exist_ok=True);(DELIVERY/'figures').mkdir(exist_ok=True)
assert (DELIVERY/"figures/全局规划核心消融.png").exists()

source_hash=hashlib.sha256(SOURCE.read_bytes()).hexdigest();doc=Document(SOURCE);old_p=[p.text for p in doc.paragraphs];old_t=[[[c.text for c in r.cells] for r in t.rows] for t in doc.tables]

def paragraph(text,heading=0):
 p=doc.add_paragraph(style=f'Heading {heading}' if heading else None);r=p.add_run(text);r.font.name='Noto Sans CJK SC';r._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'Noto Sans CJK SC');r.font.size=Pt({1:17,2:14}.get(heading,11));r.font.color.rgb=RGBColor(0,0,0);r.bold=bool(heading)
 p.paragraph_format.line_spacing=1.2;p.paragraph_format.space_after=Pt(6)
 if heading:p.paragraph_format.keep_with_next=True
 return p


def table(headers,rows,weights):
 t=doc.add_table(rows=1,cols=len(headers));t.autofit=False;available=doc.sections[-1].page_width-doc.sections[-1].left_margin-doc.sections[-1].right_margin
 for c,w in zip(t.columns,weights):c.width=int(available*w/sum(weights))
 for c,text in zip(t.rows[0].cells,headers):c.text=str(text)
 for values in rows:
  for c,text in zip(t.add_row().cells,values):c.text=str(text)
 t.rows[0]._tr.get_or_add_trPr().append(OxmlElement('w:tblHeader'))
 for index,row in enumerate(t.rows):
  row._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
  for c in row.cells:
   c.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER;tcpr=c._tc.get_or_add_tcPr();b=OxmlElement('w:tcBorders')
   for edge in ['top','bottom','left','right']:
    x=OxmlElement('w:'+edge);x.set(qn('w:val'),'single');x.set(qn('w:sz'),'5');x.set(qn('w:color'),'D9D9D9');b.append(x)
   tcpr.append(b);shade=OxmlElement('w:shd');shade.set(qn('w:fill'),'E8EFF6' if index==0 else ('F7F9FC' if index%2==0 else 'FFFFFF'));tcpr.append(shade)
   margins=OxmlElement('w:tcMar')
   for edge in ['top','bottom','left','right']:
    x=OxmlElement('w:'+edge);x.set(qn('w:w'),'75');x.set(qn('w:type'),'dxa');margins.append(x)
   tcpr.append(margins)
   for p in c.paragraphs:
    p.paragraph_format.line_spacing=1.05;p.paragraph_format.space_after=Pt(2)
    for r in p.runs:r.font.name='Noto Sans CJK SC';r._element.get_or_add_rPr().rFonts.set(qn('w:eastAsia'),'Noto Sans CJK SC');r.font.size=Pt(10);r.bold=index==0
 doc.add_paragraph().paragraph_format.space_after=Pt(2)


def pct(x):return f'{x*100:.2f}'
def page(title):doc.add_page_break();paragraph(title,1)

page('全局规划消融实验结果')
paragraph('本节保留此前报告全部内容，追加新一轮真实API消融。研究问题是全局规划能否改善固定CQ下的本体生成，并检验覆盖提示与局部补全。A和B指方法组件，不是基础模型权重。')
paragraph('固定CQ4OE六领域117个CQ、两种Flash模型、三次重复；主协议324份最终状态，补充一般思考对照36份，共360份。小试36份在正式编号内复用。原样评分为与历史一致的主表，统一标签另作敏感性分析。')
paragraph('全部成功或失败均计入固定六域分母，先每轮六域平均，再三轮均值与样本标准差。生成侧不读取参考本体。当前'+str(verification['state_counts'])+'。')
doc.add_picture(str(DELIVERY/'figures/全局规划核心消融.png'),width=Inches(6.05))
paragraph('图为原样评价，误差线为三轮样本标准差。四组核心固定生成方式后比较规划开关；三次重复不支持普遍显著性结论。')

for model in NAMES:
 page(NAMES[model]+' 对照结果')
 paragraph('下表是原样术语对齐。P为精确率、R为召回率，F1与均值均按固定领域分母计算；失败计零。所有数值为百分数，F1后的数值为三轮样本标准差。')
 values=[]
 for variant in LABELS:
  x=lookup[model,variant,'original'];values.append([LABELS[variant],pct(x['class_precision']['mean']),pct(x['class_recall']['mean']),pct(x['class_f1']['mean'])+' ± '+pct(x['class_f1']['sd']),pct(x['property_f1']['mean'])+' ± '+pct(x['property_f1']['sd']),f"{x['successes']}/{x['attempts']}"])
 table(['方法','类P','类R','类F1','属性F1','成功'],values,[2.8,1,1,1.7,1.7,.9])
 for newer,base,meaning in [('all_planned','all_direct','一次生成的规划作用'),('cq_planned','cq_direct','逐CQ的规划作用'),('all_planned_targeted','all_planned_review','定点补全相对一般复查'),('all_planned','all_reflection_control','全局规划相对一般额外思考')]:
  a=lookup[model,newer,'original'];b=lookup[model,base,'original'];paragraph(meaning+'：类F1差值 '+f"{(a['class_f1']['mean']-b['class_f1']['mean'])*100:+.2f}"+' 个百分点；属性F1差值 '+f"{(a['property_f1']['mean']-b['property_f1']['mean'])*100:+.2f}"+' 个百分点。')
 base=lookup[model,'all_direct','original'];dominant=[v for v in LABELS if v!='A_shared_plan' and lookup[model,v,'original']['class_f1']['mean']>=base['class_f1']['mean'] and lookup[model,v,'original']['property_f1']['mean']>=base['property_f1']['mean']]
 paragraph('两项F1都不低于未规划一次生成的实验组为：'+('、'.join(LABELS[v] for v in dominant) if dominant else '本轮没有此类实验组')+'。这是已查看数据上的开发比较，不是独立盲测或生产默认方案。')

page('表示影响与结构检查')
paragraph('复用108次历史输出，原样216项类和属性F1复算与旧报告完全一致。仅替换显示标签、保留URI与端点后，DeepSeek v4.1 Flash 1017逐CQ类F1由26.81变为41.69；这不是新的生成能力。')
hist={(x['model'],x['variant'],x['representation']):x for x in summary['summary'] if x['cohort']=='historical'}
values=[]
for model,variant in [(m,v) for m in NAMES for v in ['all_at_once','cq_by_cq']]:values.append([NAMES[model], '一次' if variant=='all_at_once' else '逐CQ',pct(hist[model,variant,'original']['class_f1']['mean']),pct(hist[model,variant,'canonical']['class_f1']['mean'])])
table(['模型','策略','原样类F1','标签诊断类F1'],values,[3.4,.9,1.3,1.7])
paragraph('其他模型的派生分数可能下降，说明评价表示会改变匹配，不能为每个模型选较高的一套分数。新实验两套完整结果均保留在CSV及JSON。')
paragraph('新的检查器逐CQ提出概念角色和属性路径候选；独立代码再核对指定类、属性名称、domain/range和方向是否存在。空的需求列表不能证明问题已经可回答。检查器需求本身仍可能错误或不完整，需要独立金标准。')
paragraph('参考公理中的CQ编号存在版本映射待核对项，例如VGO和ODRL的CQNew标记；本轮只报告审计，不按未经核对的映射伪造完整CQ可回答率。')
paragraph('补全过程独立核验已有类和属性端点，原始模型响应保留。其他公理保留状况见结构审计。原中间模型未保存完整基数，LinkML可加载也不代表已实现完整SPIRES或完整OWL语义。')

page('成本失败与复用边界')
u=verification['cost'];paragraph('实际生成请求 '+str(u['generation_attempts'])+' 次，其中HTTP200 '+str(u['http_200'])+' 次；已报告 '+str(u['generation_reported_tokens'])+' tokens，缺usage '+str(u['generation_usage_unknown'])+' 次。嵌入 '+str(u['embedding_attempts'])+' 次，已报告 '+str(u['embedding_reported_tokens'])+' tokens。没有单价，不推测金额。')
paragraph('同一全局规划供两种新架构策略和原版A复用；同一初始本体供补全和一般复查复用。每组依赖成本可单独计算，但不能将这些逻辑成本相加当成物理总消耗。具体每组请求数和tokens见final-verification.json。')
paragraph('一般思考对照与有规划一次生成的阶段数、输出上限相同，实际输入输出仍不同；只有一次生成条件增加了这个补充对照，逐CQ条件不冒称已经严格排除额外计算因素。一般思考还可能隐含概念规划，原文保留供核对。')
paragraph('失败不删除，包含结构或模板无法表达的输出与依赖失败。不能将可解析率、结构检查或接口成功率当作语义准确率。报告主表与共同成功配对诊断应分开阅读。')
paragraph('当前统一中间模型、LinkML模板、OWL及候选增补均可复用；实例后端仍是direct_llm。CQ4OE本轮没有测试B实例抽取，因此本轮提升不能解释为完整B收益。后续需固定本体和文本，单独在Text2KGBench检验实例机制。')
paragraph('本轮六领域及历史结果已查看。后续选择配置属于开发工作，应另找不参与调参的材料冻结验证，避免把事后选择称作盲测。')
paragraph('代码版本见GitHub私有仓库shisan-dev/LLM-Ontology-Research的codex/global-planning-ablation分支。原始请求与向量不提交Git，协议、实现与摘要分阶段提交。原报告和正式A+B源码保持原样。')

TARGET=DELIVERY/'研究进展与实验报告_全局规划消融补充版.docx';doc.save(TARGET);check=Document(TARGET)
assert [p.text for p in check.paragraphs[:len(old_p)]]==old_p
assert [[[c.text for c in r.cells] for r in t.rows] for t in check.tables[:len(old_t)]]==old_t
assert hashlib.sha256(SOURCE.read_bytes()).hexdigest()==source_hash
proof={'source':str(SOURCE),'source_sha256':source_hash,'output':str(TARGET),'original_paragraphs_preserved':len(old_p),'original_tables_preserved':len(old_t),'added_paragraphs':len(check.paragraphs)-len(old_p),'added_tables':len(check.tables)-len(old_t),'old_source_unchanged':True}
(DELIVERY/'Word保留核验.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n')
for filename in ['summary.json','results.csv','final-verification.json','historical-reproduction-check.json','cq-mapping-audit.json','repair-structure-audit.json','structural-reviews.json']:
 shutil.copy2(OUT/'analysis'/filename,DELIVERY/filename)
shutil.copy2(OUT/'研究结果.md',DELIVERY/'结果与全部指标.md')
print(json.dumps(proof,ensure_ascii=False))
