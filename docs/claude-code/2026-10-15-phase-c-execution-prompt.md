# Phase C：证据、冲突与约束支持状态保留

直接继续本地项目 `/Users/a1/LLM-Ontology-Research`。Phase B 已由 Codex 实现，回归为 22 passed；不要重新实施 Phase A/B，也不要只输出下一步计划。本轮完成 Phase C，验收后停止。

## 启动与边界

- 确认适用 AGENTS.md、当前源码与本机解释器 `/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python`。如果实际仍在无法使用该环境的 Linux VM，明确报告阻断，不安装依赖。
- 阅读 `.planning/phase-b-resume/final-report.md`，以及原规格 `docs/claude-code/2026-10-14-a-plus-b-library-prompt.md` 中关于证据、冲突、约束和导出的要求。按需读取 merge.py、schema.py、export.py、validate.py、inverses.py 和测试。
- 先保存涉及文件的可恢复备份，将简短进展和实际结果持续写到 `.planning/phase-c-work/progress.md`。保留他人修改，不重复读取旧聊天、全量日志和整个仓库。
- 不推进 T3 术语归一化、T5–T11、真实模型或 OntoGPT 调用，不修改客户端配置、不清理文件、不提交或推送代码。

## 本轮必须修复

1. **同一声明的证据保留**：跨片段合并相同类、属性和约束时，保留全部来源 CQ、证据段落 ID 和支持原句，不能只保留第一份。保留每条原始声明的来源关联，避免把所有 quotes 与所有 evidence_ids 简单做笛卡尔积。必要时向中间模型添加向后兼容的声明记录字段，旧夹具仍能读取。
2. **输入 unresolved 聚合**：片段原有 unresolved 必须进入最终模型和 schema_mapping，携带来源与证据，不得丢弃；可确定性去重，但不能吞掉不同来源或候选。
3. **冲突不再 first-wins**：对同一 (所属类, 属性名) 出现不同 range、datatype 或对象/数据类型的情况，保留全部候选及各自依据，分别报告冲突类型。未裁决冲突不能以第一个或最后一个候选作为普通已确认属性导出，也不能降级 string。可将冲突声明保存在 unresolved/声明记录中，并从已确认属性集合中隔离；说明该策略对逆关系和导出的影响。交换输入顺序不得改变实质结果。
4. **约束支持状态**：同一约束遇到 unconfirmed / explicit / derived 等不同标签时，不能仅按“更确定”的标签覆盖升级。保存逐声明状态、原句和来源；没有新增可核验证据与明确裁决时，聚合结果保守标为待确认并报告分歧。不要用“证据 ID 非空”或“quote 非空”代替语义支持判断。若本轮没有实现语义裁决，明确记录其边界，不自动宣称约束已被证据证实。
5. **同源导出和验收**：中间模型新增的来源、声明与冲突信息应能在 schema_mapping 和运行报告中追踪；OWL/LinkML 不能重新带回已隔离的冲突结论。继承 Phase B 的属性身份映射与逆关系保护，不退回裸名称覆盖。

## 测试与执行

先写能够暴露当前缺陷的失败测试，记录失败后再做最小修改。至少包括：
- 相同属性分别来自 S1/S2，证据与来源均保留，且重复合并不重复增加记录；
- 输入片段 unresolved 不丢失；
- 对象 range 冲突、datatype 冲突、对象/数据类型冲突分别保留，交换片段顺序结果一致；
- 冲突属性不以任一候选作为普通属性出现在 OWL/LinkML，原候选仍可追溯；
- 无依据的约束状态升级被拒绝，冲突声明和证据仍保留；
- 冲突属性参与逆关系时不能形成已确认配对；
- 既有正常配对、同名属性分离和 assemble 入口测试不回归。

运行全部 pytest 回归，再运行七条夹具离线命令：

```text
cd /Users/a1/LLM-Ontology-Research/cq2linkml
/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python -B -m pytest tests/ -q -p no:cacheprovider
/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python -B -u -m cq2linkml tests/library-test-data/input.txt --n-cqs 7 --output <本次独立输出目录> --offline-response tests/library-test-data/fake-responses
```

替换输出目录占位符，保存完整命令、退出码、输出与产物。七条原夹具不修改；partial 可以是正确结果，新增检查导致错误数量变化时按实际说明。解析通过、结构正确、证据支持分别报告。抽取、实例与基线未执行时继续标注 skipped。

最终交付 `.planning/phase-c-work/final-report.md`：修改文件、修复前后测试、实际命令与退出码、产物绝对路径、冲突隔离策略、字段兼容性、未修问题和恢复位置。完成后停止。若阻断，报告确切证据与已保存进展，不重复无限分析或宣称完成。
