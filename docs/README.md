# 文档入口

当前应用是 `cq2linkml`，唯一正式页面为 `http://127.0.0.1:8766/studio`。

| 需要了解什么 | 阅读位置 |
| --- | --- |
| 安装、启动、输入与导出 | [根 README](../README.md) |
| 代码职责、路径、测试与已知限制 | [架构说明](architecture.md) |
| 开发时必须遵守的边界 | [AGENTS](../AGENTS.md) |
| 脚本该不该运行 | [脚本索引](../scripts/README.md) |
| 实验结果如何保留 | [结果保留规则](results-policy.md) |
| 科研评价与后续能力 | [科研优化路线](research/2026-10-17-optimization-roadmap.md) |
| 已完成实验、报告和PPT的版本归档 | [2026-10-24材料总索引](../reports/group-meeting/README.md) |
| 基于最新对照结果的下一阶段研究 | [CQ需求覆盖与局部补全方案](research/2026-10-24-coverage-and-repair-roadmap.md) |
| Palantir 式三层 OntologyAgent 重构（规划中，未实施） | [调研与技术路线](research/2026-11-17-palantir-ontology-agent-roadmap.md) |
| 本轮维护的实际结果 | [维护结果](maintenance/2026-10-18.md) |
| 真实联调发现的实例重试契约问题 | [2026-10-24 修复与验证](maintenance/2026-10-24-extraction-retry-contract.md) |
| 本轮维护的范围与验收 | [维护方案](superpowers/plans/2026-10-18-maintenance-and-correctness.md) |
| 早期阶段为什么这样设计 | [历史开发指令索引](claude-code/README.md) |

带日期的调研和开发指令描述的是当时状态。当前行为以源码、实际测试和上述维护入口为准；不要直接执行旧指令中的环境修复、批量迁移或清理操作。
