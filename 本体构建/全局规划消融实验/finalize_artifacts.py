"""Package verified artifacts only; excludes raw responses, vectors and QA images."""
from pathlib import Path
import json,hashlib,csv,shutil,zipfile
import study_core as core
ROOT=core.HERE;OUT=ROOT/'outputs';DEST=core.PROJECT/'reports/group-meeting/2026-10-24-全局规划消融'
read=lambda p:json.loads(Path(p).read_text())
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
assert read(OUT/'analysis/final-verification.json')['complete_360_live_states']
assert read(OUT/'analysis/conservative-verification.json')['derived_graphs']==216
qa=read(DEST/'qa/render-verification.json');assert qa['pages']==42 and not qa['old_text_mismatches'] and not qa['old_pixel_mismatches']

for name in ['结果解读.md','后续优化设计.md','研究设计.md','补充对照协议.md','保守合并协议.md']:
 shutil.copy2(ROOT/name,DEST/name)
code=DEST/'复现实验代码';code.mkdir(exist_ok=True)
for p in ROOT.glob('*.py'):shutil.copy2(p,code/p.name)
for p in ROOT.glob('*.mjs'):shutil.copy2(p,code/p.name)
(code/'tests').mkdir(exist_ok=True)
for p in (ROOT/'tests').glob('*.py'):shutil.copy2(p,code/'tests'/p.name)
shutil.copy2(DEST/'qa/render-verification.json',DEST/'版面及旧页核验.json')

candidate=[];candidate_summary=[]
for base,name in [('all_direct','conservative-results.json'),('cq_direct','conservative-cq-results.json')]:
 data=read(OUT/'analysis'/name)
 candidate.extend({'baseline':base,**r} for r in data['per_run'])
 candidate_summary.extend({'baseline':base,**r} for r in data['summary'])
metrics=('class_precision','class_recall','class_f1','property_precision','property_recall','property_f1')
with (DEST/'保守合并逐项结果.csv').open('w',newline='') as f:
 keys=['baseline','model','variant','representation','domain','repeat',*metrics,'property_f1_delta'];w=csv.DictWriter(f,fieldnames=keys,extrasaction='ignore',lineterminator='\n');w.writeheader();w.writerows(candidate)
for name,rows in [('E06汇总指标.csv',read(OUT/'analysis/summary.json')['summary']),('保守合并汇总指标.csv',candidate_summary)]:
 with (DEST/name).open('w',newline='') as f:
  keys=['baseline','cohort','model','variant','representation','attempts','successes']+[m+'_'+s for m in metrics for s in ('mean','sd')];w=csv.DictWriter(f,fieldnames=keys,extrasaction='ignore',lineterminator='\n');w.writeheader()
  for row in rows:w.writerow({**row,**{m+'_'+s:row[m][s] for m in metrics for s in ('mean','sd')}})

(DEST/'交付清单.md').write_text('''# 全局规划及保守增补交付清单

E06完成360份真实生成相关最终状态，352成功、8失败；E07另有216份缓存派生结果，不算新增模型生成。原样及标签诊断完整并列，开发选择不冒称独立盲测。正式源码和旧材料未覆盖。

- [结果解读](结果解读.md)：先读结论、召回瓶颈与配置建议。
- [42页Word](研究进展与实验报告_全局规划消融补充版.docx)：前34页保留，新增内容从第35页开始；旧页逐页文字与像素一致，新增8页已逐页检查。
- [E06逐项CSV](results.csv)、[E06汇总CSV](E06汇总指标.csv)：936行双视图，含历史诊断，52组完整汇总。
- [保守合并逐项CSV](保守合并逐项结果.csv)、[汇总CSV](保守合并汇总指标.csv)：432行，216份派生本体，24组汇总。
- `summary.json`、`conservative-results.json`、`conservative-cq-results.json`：所有成绩、配对差值和审计明细。
- `final-verification.json`、`conservative-verification.json`：完整性、独立汇总、身份/端点、成本和原文件保护核验。
- `复现实验代码/`、三份协议和后续设计：可审阅实现；运行依赖固定数据和原版A克隆，原始数据未打包。
- `figures/`：原样与统一标签两幅科研图。

原始模型请求、响应、usage、失败及向量仍在独立实验目录outputs/，未进Git或本包。实验分支codex/global-planning-ablation；当前67页PPT尚未追加本轮内容。费用未取得单价，不推测金额。完整B实例后端与新材料盲测仍未完成，不作为本轮成果。
''')

for p in DEST.glob('*.csv'):
 original=p.read_bytes();normalized=original.replace(b'\r\n',b'\n')
 assert list(csv.reader(original.decode().splitlines()))==list(csv.reader(normalized.decode().splitlines()))
 p.write_bytes(normalized)
results=ROOT/'results';results.mkdir(exist_ok=True)
for p in DEST.iterdir():
 if p.is_file() and p.suffix in {'.md','.csv','.json','.docx'} and p.name not in {'archive-verification.json','交付SHA256.json'}:shutil.copy2(p,results/p.name)
(results/'figures').mkdir(exist_ok=True)
for p in (DEST/'figures').glob('*.png'):shutil.copy2(p,results/'figures'/p.name)
(results/'README.md').write_text('''# E06与E07归档结果

先看[结果解读](结果解读.md)与[42页Word](研究进展与实验报告_全局规划消融补充版.docx)。原样与标签诊断分开，不按组挑高分；E07属于看过E06后的开发对照。

E06：360份真实生成相关最终状态，352成功、8失败；含历史诊断936评分行。E07：216份缓存派生本体、432评分行，新增生成请求0。物理生成请求1880次、已报告4331217tokens，嵌入108次/16047tokens。

`results.csv`与`E06汇总指标.csv`为E06；`保守合并逐项结果.csv`与`保守合并汇总指标.csv`为E07。CSV数值是0至1比例，乘100为百分数；均值和样本SD按三轮六域计算。失败仍在分母。

独立核验见`final-verification.json`、`conservative-verification.json`与`版面及旧页核验.json`。代码与三个协议位于上一级目录；原始回执、固定数据和向量不提交Git。旧报告前34页渲染像素与文本一致，新版共42页。正式A+B和Studio未改变。
''')

paths=sorted(p for p in DEST.rglob('*') if p.is_file() and 'qa' not in p.relative_to(DEST).parts and p.suffix!='.zip' and p.name not in {'交付SHA256.json','archive-verification.json'})
manifest={str(p.relative_to(DEST)):sha(p) for p in paths};(DEST/'交付SHA256.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
package=DEST/'全局规划消融与保守增补材料.zip'
with zipfile.ZipFile(package,'w',zipfile.ZIP_DEFLATED) as z:
 for p in paths+[DEST/'交付SHA256.json']:z.write(p,str(p.relative_to(DEST)))
with zipfile.ZipFile(package) as z:
 assert z.testzip() is None
 for name,value in manifest.items():assert hashlib.sha256(z.read(name)).hexdigest()==value
proof={'status':'pass','members':len(manifest)+1,'zip_sha256':sha(package),'payload_hashes_verified':len(manifest),'raw_model_responses_included':False,'qa_images_included':False}
(DEST/'archive-verification.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(proof,ensure_ascii=False))
