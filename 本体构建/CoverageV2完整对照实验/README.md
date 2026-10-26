# E11 Coverage V2完整对照

2026-10-26，正式实验已完成：32 状态中 30 成功、2 失败；本轮为负结果，详见文末「正式结果」。

基线提交3d02bc3e，独立codex/coverage-v2-full分支与managed worktree；E10原目录和main用户修改保留。完整设计见docs/research/2026-10-26-coverage-v2-integrated-design.md。

## 预定步骤

显式层级→完整需求与决策检查→候选重审→事务补丁→最多两轮反馈；先软件验证，再独立冒烟，再正式冻结32状态。

协议草案protocol-draft.json已经写明每组请求/token上限。A每状态最多4次/5万tokens，E10最多12次/9万，V2及普通复查均最多12次/14万；32状态总生成派发上限320次/336万tokens。它们是停止上限，不是预计实际消耗或金额。普通复查享有相同额外预算，但不得凑无效调用。

真实冒烟单独四状态，上限40次/42万tokens，不混入正式结果。不据成绩挑重跑；正式配置须在冒烟产物、评分和用量可核对后冻结。未经授权不自动扩大。

生成侧只看固定CQ和允许文本；gold只供独立评价。原样标签与预测英文ID视图并列。DeepSeek E10英文导出缺label_en时回退中文主标签，是原样近零原因；本轮不改历史标签或参考答案制造提分。

统一部分成功政策：所有组若后续阶段失败但已有有效本体，保留最后有效快照、标partial并评分；无图为failed计零。另列完整成功门槛表（非success计零），不隐藏失败。层级只有独立参考边才算指标；不把模型检查结果当语义正确率。

## 当前已核对

- 基线软件148 passed，1已有Starlette/httpx弃用warning。
- E10生成/主目录源码93哈希、固定数据30文件一致；wine5+awo7=12CQ。
- Provider /models HTTP200，指定两个Flash与固定嵌入ID可见，尚未以此声称真实生成权限或效果。

结果、状态、请求消耗与限制后续只追加，不覆盖旧批次。

嵌入评价也单独设上限：正式最多100次/10万tokens，冒烟最多20次/2万tokens；只补固定嵌入缓存缺失词，统计实际消耗。历史E10新增嵌入仅5次/761tokens，这里的数额是安全停止上限。

预算依据：历史E10的8份A每份均2次请求，平均4,801、最多5,964 tokens；8份改进版每份3–4次请求，平均16,238.88、最多20,715 tokens。详见historical-budget-basis.json。这是历史实耗，只用于解释本轮安全上限，不是E11新结果或预计金额。

## 正式结果（2026-10-26）

正式 32 状态完成：30 成功、2 失败。两次失败均为生成格式/解析/草稿一致性错误（`unresolved` 未知字段、重复类定义），不是网络超时；无最后有效图，按预先政策计零。

统一预测英文 ID、失败计零：类 F1 DeepSeek E10 82.74%、V2 62.05%；Qwen E10 76.05%、V2 57.38%。属性 F1 也下降。成功子集类 F1 接近持平（DeepSeek 82.74% 对 82.74%，Qwen 76.51% 对 76.05%），总差距主要来自两个失败计零；但 Qwen awo r1 与 DeepSeek wine r2 确有成功样本退化，不能挑分。

成本：生成 111 次/736,953 tokens，嵌入 8 次/1,111 tokens，合计 738,064 tokens，未知用量 0。V2 生成 354,668 tokens，是 E10 的 2.69 倍；按成功图计每份 59,111 tokens。预算是上限，V2 实际用量为总额度 10.6%，单状态最高 67,688/140,000。

已证实原因：Qwen awo 规划把 `eats` 当类、补丁新增无用的 `Eats` 类；Qwen wine r1 把 `RedWine`/`WhiteWine` 当成 `WineColor` 子类，存在类与属性值混淆；domain-scoped 属性导出 ID 明显压低 ID 视图的属性名称匹配（本地名 `eats` 被导出为 `object.Animal.eats`）。待验证假设与局限见报告，不能把层级参考边全零当作质量结论。

结果与索引：`results/formal-v1/结果报告.md`、`index.json`、`SHA256.json`、两份 CSV 与评分 JSON。原始 105MB 输出保留在本地 `outputs/formal-v1`，未提交 Git。原样标签与 ID 视图并列；DeepSeek E10 原样为零是缺 `label_en` 的标签契约问题，不是能力提升。

provenance 修复在独立分支 `codex/coverage-v2-provenance-fix`（代码提交 `9ab48f29`）：`source_cq_ids` 只保存真实 CQ，片段位置改存 `source_fragment_indexes`；原始结果未改，离线导出对照的类/属性 ID、端点与 Turtle/RDFXML 图同构，211 项 Python 测试通过，未调用付费模型。

`network_retries` 在 `protocol-draft.json` 中声明为 1，但客户端与传输均未消费；V2 的实际阶段重试来自 `format_retries` 并捕获客户端异常，旧实验臂会直接传播传输错误。本批 111 个回执全部结算、零错误、零未知，因此没有观察影响；不要给冻结批次补加重试，未来协议应删除该字段或写成可执行策略。本轮不扩大实验、不合并 `main`、不切换 Studio 默认策略。
