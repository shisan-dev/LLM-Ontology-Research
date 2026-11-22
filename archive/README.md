# Legacy Code Baselines Archive (2026-11-22)

本目录归档保存早期静态知识图谱与本体构建代码基线，保留完整源码与历史记录以供溯源与论文复查：

- `cq2linkml/`：旧版正式静态本体应用（CQ → TBox 片段 → LinkML/OWL → direct_llm 实例抽取，原 `/studio` 8766 端口）。
- `api-ontology/`：早期名称抽取 / 二阶段生成研究基线及测试。
- `automatic-KG-creation-with-LLM/`：上游论文原始复现代码。
- `cloud-reproduction/`：历史云端计算环境配置资料。

> **原始数据未删除**：仓库根目录的 `api-results/`、`本体构建/`、`reports/`、`docs/` 等历史实验证据原位保留。

## 最新主线入口

Palantir 风格三层可执行本体与智能体（`OntologyAgent`）已拆分至独立仓库持续开发：

- 本地路径：`/Users/a1/coding/ontology-agent-palantir`
- GitHub：`https://github.com/shisan-dev/ontology-agent-palantir`
