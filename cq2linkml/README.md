# cq2linkml

领域文本 → 带证据的能力问题 → 独立本体片段 → 统一模型 → LinkML / OWL → 直接 LLM 实例抽取。

唯一正式工作台：http://127.0.0.1:8766/studio#new 。安装与启动以[项目 README](../README.md)为准；模块职责、路径约定及旧基线边界见[架构说明](../docs/architecture.md)。

在仓库根目录运行：

```bash
# 使用已有环境启动图形界面
bash scripts/run-cq2linkml.sh --web

# 明确的离线冒烟：不调用模型
bash scripts/run-cq2linkml.sh --smoke

# 自定义材料真实构建：需已有密钥渠道，会调用所选模型
bash scripts/run-cq2linkml.sh /你的材料.txt
```

安装正式包后也可使用 `cq2linkml /你的材料.txt` 和 `cq2linkml-studio`。平台及模型优先使用已保存的偏好，CLI 的 `--provider`、`--model` 可以覆盖；无偏好时与 Studio 统一默认值。

输出目录包含原文和段落定位、CQ、片段、统一模型、LinkML 模板、OWL/Turtle、OWL/RDF/XML、校验和运行报告。真实抽取成功时还包含实例与关系 JSON。每一阶段的实际状态记录在 `status.json`；当前抽取后端是 `direct_llm`。

离线夹具位于包内 `fixtures/library/`，包含 7 条 CQ、正确与错误逆关系、约束和悬空引用负例。冒烟预期为可生成产物的 `partial` 状态，并报告悬空引用；不得把负例清洗掉后声称全面通过。

当前支持的核心测试：

```bash
python -m pytest
npm test  # 可选：语言解析和图数据/布局检查
```

CQ 来源关联、文件可解析和证据可定位，均不等于语义准确。当前未完成的研究问题（同义归一、实例与本体对齐、固定问题答案评估等）见[后续优化路线](../docs/research/2026-10-17-optimization-roadmap.md)。本包不宣称已经验收 OntoGPT/SPIRES 抽取或自动完成 A 链路对照。
