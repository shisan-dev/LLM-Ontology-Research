# 历史开发指令索引

本目录保留 2026-10-14 至 2026-10-17 的阶段规格、交接和排错过程，不是当前启动指南。文件中命令、路径及“已完成/未完成”均需按当时上下文理解。

当前入口：[根 README](../../README.md)、[架构说明](../architecture.md)、[脚本用途](../../scripts/README.md)、[维护方案](../superpowers/plans/2026-10-18-maintenance-and-correctness.md)。

| 文档 | 历史主题 |
| --- | --- |
| [2026-10-14-a-plus-b-library-prompt.md](2026-10-14-a-plus-b-library-prompt.md) | 给 Claude Code：实现 A+B 图书馆领域本体构建原型 |
| [2026-10-15-context-window-repair-prompt.md](2026-10-15-context-window-repair-prompt.md) | 修复学校接口与 Claude 客户端上下文管理不匹配 |
| [2026-10-15-cq2linkml-review.md](2026-10-15-cq2linkml-review.md) | cq2linkml 当前实现检查与复盘 |
| [2026-10-15-live-failure-correction.md](2026-10-15-live-failure-correction.md) | 当前真实失败：证据纠正与最小下一步 |
| [2026-10-15-phase-b-execution-prompt.md](2026-10-15-phase-b-execution-prompt.md) | Phase B：直接修复 T1，不重复提交纯分析报告 |
| [2026-10-15-phase-c-execution-prompt.md](2026-10-15-phase-c-execution-prompt.md) | Phase C：证据、冲突与约束支持状态保留 |
| [2026-10-15-phase1-followup-review.md](2026-10-15-phase1-followup-review.md) | 第一阶段交付复核 |
| [2026-10-15-phase1-restore-baseline-prompt.md](2026-10-15-phase1-restore-baseline-prompt.md) | 第一阶段：恢复 cq2linkml 离线运行 |
| [2026-10-15-phase1b-template-fix-prompt.md](2026-10-15-phase1b-template-fix-prompt.md) | 第一阶段补验收：模板忠实导出与入口回归 |
| [2026-10-15-t1-t4-resume-prompt.md](2026-10-15-t1-t4-resume-prompt.md) | 给 Claude：继续完成 cq2linkml 的 T1–T4 |
| [2026-10-15-write-error-analysis.md](2026-10-15-write-error-analysis.md) | 写文件失败分析与 cq2linkml 当前状态 |
| [2026-10-16-claude-studio-integration-prompt.md](2026-10-16-claude-studio-integration-prompt.md) | Claude 风格本体工作台：字体与暗色校准、前后端真实接通 |
| [2026-10-16-claude-studio-recovery-step1.md](2026-10-16-claude-studio-recovery-step1.md) | 中止重复规划：先完成可显示的工作台检查点 |
| [2026-10-16-cq2linkml-handoff.md](2026-10-16-cq2linkml-handoff.md) | 给 Claude Code：cq2linkml 收尾交接（2026-10-16） |
| [2026-10-16-minimum-live-loop-prompt.md](2026-10-16-minimum-live-loop-prompt.md) | 立即完成自定义文本真实最小闭环 |
| [2026-10-16-prompt-to-claude-code.txt](2026-10-16-prompt-to-claude-code.txt) | 你接手 cq2linkml 的收尾工作。工作目录：/Users/a1/LLM-Ontology-Research |
| [2026-10-16-studio-root-path-correction.md](2026-10-16-studio-root-path-correction.md) | Step 1 回归修正：分离静态目录、包根与项目根 |
| [2026-10-16-studio-step2-live-submit.md](2026-10-16-studio-step2-live-submit.md) | Step 2：先接通用户文本 → 真实进度 → 本次结果 |
| [2026-10-17-owl-bilingual-execution-prompt.md](2026-10-17-owl-bilingual-execution-prompt.md) | 正式工作台：OWL 文件导出与中英文切换（继续执行） |

## 已变更的维护入口

- 原 `tests/library-test-data` 夹具已迁入包内 `cq2linkml/cq2linkml/fixtures/library/`。
- CLI 执行已迁入 `pipeline.py`；直接抽取位于 `extraction.py`，共享重试位于 `generation.py`。
- 原 UI demo 和旧独立页面不是正式入口；统一使用 8766 的 `/studio`。
- 此目录的模型、依赖和测试数量不保证仍然有效；以当前配置及实际输出为准。
- 领域需求和负例可以作为参考，但执行前必须核对现有实现，不整份重放旧提示词。
