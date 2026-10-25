# 代码完成后的交接

用户于 2026-10-25 明确要求：当前模型只完成代码；不要继续审查、跑测试或实验，等待切换到 GPT-6.1 Sol。该要求优先于先前自动化执行计划。

## 当前状态

- 分支 `codex/ontology-coverage-v2`，工作树 `/Users/a1/.codex/worktrees/ontology-global-plan/LLM-Ontology-Research`。
- 新生成模块、CLI、pipeline 集成已由实现代理提交到 `e54a8bc9`。默认仍是 per-cq，新增 `coverage` / `coverage-no-repair` 可选模式。
- 配套实验脚本：`experiment.py`（生成/评分）、`summarize.py`（只读取结果做报告）、`transport.mjs`（复用原有内存凭证请求队列）、`protocol.json`（固定对照）。
- 没有启动 E08 模型推理或评分，没有 E08 F1 结果。网关 /models 曾返回 200；这不是推理测试。
- 上次中断由 Codex 账号 usage limit 引起，实现代理和审查代理均报错，不是实验网关额度耗尽。实现提交已落盘，实验审查未完成。
- 用户叫停前，控制器独立运行过 package + experiment harness：149 passed，1 个已有 Starlette/httpx 弃用警告。此后修改了新方法的生成解析器并新增 summarize.py、transport.mjs；这些最新修改没有测试或审查。
- 审查代理已停止。不再启动子代理、模型调用、评分或测试，直到用户在新模型下要求继续。

## 已知需要下一模型核对的点

1. 懒加载 coverage 模块的并发问题已加锁，曾有 RED/GREEN 回归证明。最终 runner 仍需要完整审查。
2. 新方法生成使用 coverage._parse_tbox，与正式 opt-in 模式保持一致；旧基线沿用冻结旧解析器。尚未做新版本真实响应验收。
3. 当前 schema 不增加父子类/联合范围表达；保守补全会拒绝旧身份变化、端点变化、未提出的新类、无 CQ 引用的属性。不能宣称解决了全部漏类问题。
4. 实验默认使用冻结旧运行时类型/合并/导出，加新 coverage 模块。正式分支集成使用该 checkout；核对二者兼容后再开始。
5. 当前冻结函数保存了主要代码与 CQ 文件哈希，但可继续增强为完整依赖/上游提示来源清单。不要把修改后的协议与已有产物混为一轮。
6. `summarize.py` 报告生成 tokens，嵌入用量另计；最终材料需汇总真实嵌入回执。失败依赖的请求费用保留且去重。

## 下一模型建议顺序（当前不执行）

1. 审查差异及协议，补齐必要修正；先运行 `cq2linkml/tests` 和本目录 `tests`，再做离线流程检查。
2. 凭证只能注入 Node 内存。不要从历史会话日志挖密钥、写入源文件/环境/argv；需要时使用已授权的安全凭证输入。transport.mjs 不包含密钥。
3. 启动内存请求队列后，小试：`experiment.py run --domains wine awo --repeats 1`。不要先跑没有队列的 runner，它会等待请求。
4. 完成生成后 `experiment.py collect`；用 embedCoverage 补足真实嵌入；然后 `experiment.py score`、`summarize.py`。
5. 六种方法：all_direct、cq_direct、requirements、requirements_targeted、requirements_generic、A_original。同输入同评分，失败计零。两个修补分支共用同一底稿，各自修补，不能串联。
6. 小试只验证可运行性；六域第一轮后依据预设门槛判断是否扩大三轮，不按得分重采样。所有六域都是开发数据。
7. 每轮在 README 增加问题/改动/版本/结果/解释/下一步；保留负结果，不覆盖原始输出。用户此前授权 feature branch GitHub 存档，分支为 `codex/ontology-coverage-v2`；提交/推送只是存档，不代表完成审查或效果验证。

解释器：`/Users/a1/LLM-Ontology-Research/本体构建/原版A复现实验/.venv/bin/python`。
原 main 及其已有未提交编辑保持原样；不要切 main 覆盖原实验或合并未验证新模式。
