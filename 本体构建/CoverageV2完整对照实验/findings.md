# 已核对事实

- 主checkout main@4da543e7有预存修改，保留。E10目录codex/ontology-external-baselines@3d02bc3e干净。
- 新managed worktree /Users/a1/.codex/worktrees/ontology-coverage-v2/LLM-Ontology-Research，分支codex/coverage-v2-full，基于3d02bc3e。
- 用户设计116行已完整读取并复制到新分支；E10输出仅历史参照。
- 现有TBoxFragment/IntermediateModel无层级字段；旧coverage.py明确拒绝层级表达。export_owl英文模式缺label_en时回退主label且标zh，解释DeepSeek原样标签零分。
- 采用单一预测ID评分视图作跨方法表示对照，原样表并列；不通过更名或改参考消除差异。

## 决策
LinkML首版保留单父类is_a；多父类不任取一个，明确不支持但内部和OWL保留。新旧baseline分进程，避免sys.modules或runtime-source污染冻结E10生成行为。
