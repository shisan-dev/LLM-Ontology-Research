from pathlib import Path
import json
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties

ROOT=Path(__file__).resolve().parent;PROJECT=Path("/Users/a1/LLM-Ontology-Research");OUT=ROOT/"outputs";DELIVERY=PROJECT/"reports/group-meeting/2026-10-24-全局规划消融"
NAMES={"deepseek-v4.1-flash-1017":"DeepSeek v4.1 Flash 1017","qwen3.8-flash":"Qwen 3.8 Flash（千问）"}
summary=json.loads((OUT/"analysis/summary.json").read_text());lookup={(r["model"],r["variant"],r["representation"]):r for r in summary["summary"] if r["cohort"]=="live"}
(DELIVERY/"figures").mkdir(parents=True,exist_ok=True)
font=FontProperties(fname=str(PROJECT/'.planning/2026-10-24-public-benchmarks/fonts/NotoSansCJKsc-Regular.otf'))
plt.rcParams['axes.unicode_minus']=False
variants=['all_direct','all_planned','cq_direct','cq_planned'];colors=['#1C6055','#C16525','#86AAA1','#E2AE87']
for representation,filename in [('original','全局规划核心消融.png'),('canonical','全局规划标签诊断.png')]:
 fig,axes=plt.subplots(2,2,figsize=(12,8),constrained_layout=True)
 fig.suptitle('原样术语评价' if representation=='original' else '仅统一标签的表示诊断',fontproperties=font,fontsize=14)
 for col,model in enumerate(NAMES):
  for row,metric in enumerate(['class_f1','property_f1']):
   ax=axes[row,col];values=[lookup[model,v,representation][metric]['mean']*100 for v in variants];sd=[lookup[model,v,representation][metric]['sd']*100 for v in variants]
   bars=ax.bar(range(4),values,yerr=sd,capsize=3,color=colors)
   ax.set_ylim(0,max(75,max(values)+max(sd)+12));ax.set_xticks(range(4));ax.set_xticklabels(['一次\n无规划','一次\n有规划','逐CQ\n无规划','逐CQ\n有规划'],fontproperties=font,fontsize=10)
   ax.set_title(NAMES[model]+'\n'+('类术语 F1' if row==0 else '属性术语 F1'),fontproperties=font,fontsize=12)
   ax.set_ylabel('F1 (%)');ax.spines[['top','right']].set_visible(False)
   for b,v,error in zip(bars,values,sd):ax.text(b.get_x()+b.get_width()/2,v+error+1.5,f'{v:.2f}',ha='center',fontsize=10)
 fig.savefig(DELIVERY/'figures'/filename,dpi=180);plt.close(fig)
