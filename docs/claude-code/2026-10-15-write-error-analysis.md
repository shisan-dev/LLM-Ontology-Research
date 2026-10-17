# 写文件失败分析与 cq2linkml 当前状态

核查日期：2026-10-15（Asia/Shanghai）。本轮仅审计与编写提示词，没有改动项目源码、夹具、客户端配置或模型服务。

## 1. 对错误原因的判断

用户提供的代理说明正确指出了“工具参数解析失败时，写文件没有成功”。但它没有提供原始参数、解析位置、停止原因与流事件，无法证明这是 Claude Agent SDK 的 Write 实现缺陷，也不能排除输出长度或连接中断。

- 中文是合法 JSON 字符；引号、换行、反斜杠需要由 JSON 序列化器正确转义。花括号处于字符串内部时不需要额外转义。内容包含这些字符，不等于序列化必然失败。
- 模型生成的工具参数如果不完整或转义错误，解析器会拒绝；这与“一个正确的序列化器不能处理中文”是两回事。
- 工具参数也占模型输出。用户看到的文字回复不长，不能排除生成文件内容消耗输出预算。
- `InputValidationError: ... could not be parsed as JSON` 只定位到参数解析失败，不能单凭提示区分不合法转义、控制字符、长度截断或流拼接问题。
- 交接稿另记载一次 `Connection lost mid-response`。这是历史流中断记录，不能直接当成当前 Write 解析失败的同一原因。
- 引号 heredoc 可以避免 shell 展开正文中的变量、命令替换等；如果 Bash/MCP 命令通过 JSON 工具接口发送，命令字符串仍须形成合法 JSON。它不是绕过所有 JSON 层。
- “100–150 行”不是本轮查到的官方阈值。更合适的原则是缩小单次变更、减少长载荷、观察实际字节数/输出 token/中断时机。
- 工具失败后继续声称已写入，是状态核验问题；与最初失败原因应分开修正。

本机通用 JSON 回环检查：250 行包含中文、引号、反斜杠、花括号与制表符的字符串，经 `json.dumps`/`json.loads` 后相等，序列化载荷 15044 UTF-8 字节。它说明这些字符和 200+ 行本身不构成 JSON 的固定限制；这不是对 Claude 工具链的复现或修复验证。

## 2. 外部证据及其边界

- [Anthropic：Fine-grained tool streaming](https://platform.claude.com/docs/en/agents-and-tools/tool-use/fine-grained-tool-streaming)：说明细粒度流式可能收到不完整/无效 JSON，`max_tokens` 可以截在参数中间；应累计 delta，在 block 完成后解析。本次会话是否启用了该功能尚未确认。
- [Anthropic：Stop reasons and fallback](https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons)：用于检查停止原因。没有本次响应的 stop_reason，不能说已经排除预算截断。
- [Claude Code 官方仓库中的用户复现 #79339](https://github.com/anthropics/claude-code/issues/79339)：报告一种 CJK 转义生成错误，完整输入中的反斜杠后直接出现原字符而不是合法 escape，产生同类 InputValidationError。这是特定版本的用户报告，不是对本机问题的官方定责，也不能照搬为当前根因。

要进一步定责，应只对本次相关会话收集：客户端/CLI/SDK 版本、provider/model、工具名与调用 ID、原始参数长度与脱敏解析位置、完整流是否结束、stop_reason、是否走代理/网关。同一逻辑改成小补丁是否成功仅属缓解证据。

排查表：

| 观察 | 支持的方向 | 尚不能推出 |
|---|---|---|
| 完整参数在中部出现非法 escape | 参数生成或转义问题 | 必然是 SDK 序列化缺陷 |
| stop_reason=max_tokens，尾部字段未结束 | 输出预算截断 | 文件行数超过固定限制 |
| 连接中断，未见完整 block 收尾 | 传输/流完整性问题 | 必然是用户网络或必然是服务端 |
| 原始完整参数能严格解析，客户端仍拒绝 | 客户端解析/组装/协议兼容需排查 | 已证明哪一个具体组件有错 |
| 工具成功但文件缺失 | 工作目录/挂载/路径/落盘核验需排查 | 工具参数一定有错 |

## 3. 本轮实际检查的进度

解释器：`/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python`。

在 cq2linkml 目录使用 `--offline-response tests/library-test-data/fake-responses --n-cqs 7`，输出到独立临时目录：

`/var/folders/v3/4j6v20ps41b1swlpq7pz1d340000gn/T/codex-cq2linkml-audit-20261015-taod8kko`

| 项目 | 本轮实测 |
|---|---|
| CQ / TBox 片段 | 7 / 7 |
| 合并类 | 3 |
| 对象属性 | 4：borrowings、reader、book、invalidBook |
| 数据属性 | 7 |
| inverse_of | 全空 |
| constraints | 0 |
| unresolved | 1，BorrowingRecord.invalidBook → NonExistentClass |
| conflict_type | 被丢弃，产物没有此字段 |
| 第一层 | 未通过：悬空 range |
| 第二、三层当前检查 | 通过，但检查范围有限，不等于完整语义正确 |
| 阶段验收状态 | partial；进程退出码仍为 0 |
| OntoGPT 抽取、实例、基线对照 | 未执行 |

因此旧交接稿的“3 类 / 2 对象属性 / 7 数据属性、unresolved=0、1–4 层通过”是六条夹具时期的记录，不能当成七条夹具的当前结果。

## 4. 下一提示词必须修正的契约

1. `InverseDef.inverse_range` 目前没有清晰的端点契约。若按“逆属性的 range”解释，`BorrowingRecord.reader → Reader` 的逆属性应为 `Reader.borrowings → BorrowingRecord`，因此 inverse_range 应是 BorrowingRecord；cq_007 现在写 Reader。先明确兼容策略再修夹具，不能迁就夹具输出错误配对。
2. 相反端点和同一证据段只是候选条件，不足以证明语义互逆。旧交接稿的自动推断建议需要收紧。
3. `IUnresolved` 没有 conflict_type/sources/evidence_ids，Pydantic 默认忽略额外字段。需做向后兼容的结构扩展并验证实际序列化结果。
4. `export.py` 尚不输出类别名，schema_mapping 尚不保留约束。只改 merge.py 无法完成 T2/T3。
5. `merge.py` 记录 range 冲突后仍导出先到的值，未聚合片段 unresolved。需要保留候选并避免把未决项输出为已确认结果。
6. 当前没有 Reader/Borrower 同时作为类进入合并的归一回归；增加第七条并未覆盖 T3。
7. `validate_template` 当前主要检查 slots，生成器使用 attributes；应验证实际生成结构。负例预期保留 partial，不能为了“全通过”吞掉错误。

下一步限定为合并层 T1–T4：逆关系、约束、术语与引用重写、正反例测试；不启动 OntoGPT 真实抽取或 T5–T11。
