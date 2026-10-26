# 执行记录

2026-10-26：读取设计、AGENTS、E10、当前研究源码；核对main和旧研究分支，创建managed独立worktree与codex/coverage-v2-full。主目录与旧研究目录未修改。采用已获授权的设计，writing-plans/TDD/subagent-driven分阶段执行。

错误：读取credentials.py/profile_store.py不存在，实际凭据入口为config.get_api_key及历史Node内存runner。未打印或写入凭据。

Task1完成03e97f62：17项新层级检查、165项完整软件检查通过，1已有warning。新字段默认空、OWL多父类保留，LinkML多父类显式UnsupportedTaxonomyError。端点/self/cycle阻止自动断言，继承候选只标未决不声称逻辑推理。独立只读审查spec PASS/quality PASS。Task2已在085b06f0之后实施。

E10旧标签23图非标签同构已核对；DeepSeek当前四份原样均0且主标签为zh。目录GET /models HTTP200指定两Flash及固定嵌入可见，未启动收费生成。预算草案补充确认：只有原版A规划4096，其余阶段12288，符合旧E10实际。

Task2 implemented dc9a9ff0: 42 focused checks passed; 207 application checks passed with the existing Starlette/httpx warning. Fresh task review in progress; no paid generation calls. Common execution status will be separated from V2 native requirement-coverage status.

Task2审查已PASS，逻辑调用计数与物理重试限流的文档边界已修正。Task3因用量中断后恢复，已保留代码与测试进展，继续本地HTTP/预算/未知请求防重验证。尚未启动E11收费生成或新嵌入调用。

Task3软件2a34aba5已交付审查：223相关Python检查、最新17项harness、8项Node本地HTTP、npm test通过。离线32失败fixture仅验证分母和归零，不作为模型结果。19:33再次GET /models为200，指定模型与嵌入标识仍可见；未发E11生成/嵌入请求。

smoke-v1仅完成冻结准备，Node REPL启动因process全局缺失失败；0物理请求、0排队请求、driver未启动。记录在outputs/smoke-v1/startup-failure.json，旧lock与产物保留。bc3c2e02已用UUID锁owner修复，专项先RED后GREEN；复查后新smoke-v2，累计冒烟预算仍未消耗。

真实smoke-v2完成四组：14生成请求/96,276tokens，2嵌入请求/99tokens，未知用量0。四组共享TTL/XML/ID导出、8主评分+8严格评分、预算及冻结检查通过，人工检查已绑定229文件快照。正式formal-v1已冻结32状态，尚未因分数改变配置；smoke不并入主表。

2026-10-26 正式formal-v1完成32状态：30成功、2失败；111生成/736,953tokens，8嵌入/1,111tokens，合计738,064，未知用量0。统一英文ID、失败计零下V2低于E10，为负结果；失败为格式/解析/一致性，不是网络超时。成功子集类F1接近持平，总差距主要来自失败计零，但个别成功单元退化。精简归档与中文报告在results/formal-v1；原始outputs未提交。provenance修复在独立分支codex/coverage-v2-provenance-fix（9ab48f29），原始结果未改，离线导出同构，211项Python测试通过。不扩大实验、不合并main。
