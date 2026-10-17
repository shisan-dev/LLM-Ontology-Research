# 给 Claude：继续完成 cq2linkml 的 T1–T4

工作目录：`/Users/a1/LLM-Ontology-Research`。本轮直接执行已授权的 T1–T4，完成后停下汇报。不再问“要我继续写 merge.py 吗”。先回答用户问题，再汇报进度。进度只以工具结果、磁盘文件和验收产物为依据。

## 一、先读规格，核对磁盘

按顺序读取：

1. `docs/claude-code/2026-10-14-a-plus-b-library-prompt.md`：目标与验收标准。
2. `docs/claude-code/2026-10-16-cq2linkml-handoff.md`：旧交接清单，具体状态要重新验证。
3. `docs/claude-code/2026-10-15-write-error-analysis.md`：本轮核查与旧交接建议的修正。
4. 当前 schema.py、merge.py、export.py、validate.py、cli.py 的调用契约及七条夹具。

上述日期是现有文件名，不据此推断执行时间。不要照抄旧的六条夹具统计。若文件较本提示词继续变化，以最新磁盘内容为准，保护其他人的改动。

2026-10-15 离线实测起点：7 条 CQ / 7 个片段，3 类 / 4 对象属性 / 7 数据属性；inverse_of 全空、constraints=0、unresolved=1。悬空项是 BorrowingRecord.invalidBook → NonExistentClass，conflict_type 已在序列化时丢失，验收为 partial。stage_extract / stage_instances / stage_baseline 未执行。

## 二、控制范围与写文件方式

- 主改 merge.py，补 T1–T4 所需的最小 schema.py、export.py、测试、README 改动。为证据传递或验收确有必要时，允许最小修改 cli.py、prompts.py、validate.py，并说明依赖原因。不要整文件重写已经跑通的模块。
- 保留 sources.py 的字符区间修复、CQ 结构化错误回喂、stages 的 CQItem 序列化、FakeLLM 阶段识别、密钥机制与完整 payload 缓存键。不要扩展 T5–T11、改界面、初始化 Git、调用真实付费模型或修改 SDK/代理配置。
- 工作区根不是 Git 仓库。修改前将拟修改文件备份到独立目录并记录路径，避免把凭据、缓存和历史结果整树复制进备份。
- 优先使用运行环境实际提供的小范围补丁工具。若 Write/Edit 对长载荷解析失败，可用 Bash 的引号 heredoc 或本地脚本辅助小步修改；不要假定存在某个特定 MCP 工具名。
- heredoc 只控制 shell 解释，不是绕过工具 JSON。不要再把“中文导致 JSON 无法处理”“200 行必截断”“已确定 SDK 缺陷”当已证实事实。
- 每次做一个完整的小改动。若必须替换完整文件，先写临时文件、检查内容与语法，确认原文件自读取后未被别人修改，再替换。失败不能留下半截目标文件。
- 工具失败后先检查文件是否真的变化，再选择更小补丁或不同路径；不要原样反复重发长文件。每个失败步骤最多三次有依据的尝试，仍失败就保存现状、错误与阻塞点，不虚报完成。
- 必要时记录本次相关错误的工具名、载荷长度、解析位置、stop_reason 或连接中断信息；取不到就写未知。只检查相关会话，原始参数若含凭据先脱敏，不把完整会话或密钥贴进报告。诊断不能无限拖延 T1–T4。

## 三、先修契约，再实现

### T1：有依据的逆关系配对

先明确：P 的 domain=A、range=B，则其逆属性 Q 必须 domain=B、range=A；互相填 inverse_of，引用真实存在且唯一的属性。

现有 InverseDef 只有 property_name / inverse_range / evidence_quote，不足以明确所有配对。若保留“inverse_range 表示逆属性 range”的定义，则它应等于 A。cq_007 中 BorrowingRecord.reader 的 inverse_range=Reader 与此不符，正确逆属性 Reader.borrowings 的 range 应为 BorrowingRecord。先给出明确字段定义；允许增加有默认值的 inverse_property_name 等字段，并同步必要的提示词和夹具。兼容旧输入，遇到矛盾不能静默换一种解释。

配对要求：

- 端点相反、名称相近、同一 CQ 或同一证据段，只能产生候选；还需逆关系声明或可追溯的语义依据。不能仅凭端点互换就自动配对。
- 正例 BorrowingRecord.reader ↔ Reader.borrowings 要有明确依据；多候选无法消歧、缺失反向属性、端点不符分别保留到 unresolved，含 conflict_type、候选、来源与证据。
- 不自动生成自逆。明确有依据的对称关系在数学上可以成立；若当前表示无法可靠承载，标待确认，不一概宣称对称关系非法。
- 不凭空补出反向属性来让测试通过。inverse_pairs 日志记录成功配对、端点、决策类型、依据和来源 CQ。
- 验证中间模型、LinkML inverse、OWL inverseOf、schema_mapping 四处一致。

### T2：约束和冲突信息完整保留

- 收集 ClassDef.constraints，映射 IConstraint，保留 support_status、原始约束、真实证据及来源；同一约束跨片段的证据合并去重，但不得把 unconfirmed 升为 explicit。
- 两条有依据的唯一性约束进入中间模型和 schema_mapping；“书名必填”保留 unconfirmed，不导出为已确认公理。
- 工程默认值、multivalued、domain/range 不能自动变成必填或 OWL 基数公理。此轮保留约束和可追溯说明即可，不必另扩 SHACL 功能。
- 为 IUnresolved 补默认值字段，使 conflict_type、sources、evidence_ids 等需要的信息真实保留到 JSON；不能只在临时 dict 里出现。
- 聚合片段自身的 unresolved。range/type 冲突保留所有候选及其来源，不降级 string，也不记录冲突后继续把首个值当作确定答案。
- 悬空引用保留原值与错误信息。可把冲突项隔离出可用导出，或保留候选并标 partial；明确所选策略。没有虚构类或静默修复。

### T3：证据驱动归一化与全引用重写

- 先做大小写、下划线/驼峰、单复数等机械候选规范化，再按定义与证据判断是否等价；机械相似不直接等于语义相同。
- Reader/Borrower 可在有“读者/借阅者同义”的真实材料与片段映射支持时归一；不得在生产代码硬编码这个词对或固定图书馆 schema。证据通过显式参数或结构字段进入流程，不让 merge 偷读测试输入。
- canonical ID 决策确定、可复查；保留 aliases、全部来源、evidence_ids 和决策原因。无法确认的候选进入 unresolved。
- 输出 stage_merge/term_mapping.json，含 canonical_id / aliases / sources / rewrite / decision / decision_reason / evidence_ids。重写映射应能分辨来源与类/属性作用域。
- 同步重写类引用、属性 domain/range、逆关系引用、约束 element、日志映射。IClass.aliases、LinkML aliases、OWL skos:altLabel 和 schema_mapping 保持一致。
- 不把同名属性在不同类中使用直接判作冲突，也不让字典覆盖或 IRI 碰撞把不同属性误合并。必要时使用有作用域的稳定标识符并保留映射。
- 术语归一与实例身份解析分开；本轮未实现实例抽取，不宣称已经验证 B001/B003 实例图。不得因书名相同在任何运行时规则中合并编号不同的实例。

## 四、T4：真正测到这些行为

保留已有七条夹具的已完成工作，纠正其字段语义。补自动化断言，正例和负例分别验收：

1. 有依据的正确逆关系：两端互相引用，OWL 存在正确 inverseOf，LinkML 和映射一致。
2. 缺失逆属性、错误端点、自逆无依据、多候选歧义：产生可序列化的指定冲突类型，不输出错误 inverseOf。相反端点但不互逆的两个关系不配对。
3. 两条 explicit 唯一性、一条 unconfirmed 必填：内容、状态、来源不丢；无不当 FunctionalProperty 或基数公理。
4. dangling_range、跨片段 range/type 冲突：保留候选和 conflict_type，不能自动 string 或 first-wins；片段已有 unresolved 能进入总模型。
5. 新增真正同时包含 Reader/Borrower 的归一测试，有真实材料依据并验证 aliases、domain/range、逆关系、约束引用和导出全部重写。至少有一个名称相似但语义不同的反例。
6. 调整片段顺序：canonical ID、归一与配对结论稳定；比较语义内容，避免只比较 JSON 排列顺序。

检查实际文件内容，不能只检查数量或“命令退出码 0”。若修验收器，覆盖实际生成的 attributes，检查 inverse 存在、互配和端点一致。正例应通过对应检查；故意包含负例的组合运行可以 partial，但必须精确断言预期错误，不吞掉错误以制造全通过。

不要伪造 evidence_quote。逐字引文须可在所引段落定位；改写或推导标明其性质。测试预期和固定答案不进入正常生成提示词。

解释器先确认可执行，再使用：

`/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python`

从 `/Users/a1/LLM-Ontology-Research/cq2linkml` 运行离线链路，使用新的唯一输出目录避免混入旧产物：

```bash
/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python -u -m cq2linkml \
  tests/library-test-data/input.txt \
  --n-cqs 7 \
  --output /tmp/cq2linkml-t1-t4-本轮唯一后缀 \
  --offline-response tests/library-test-data/fake-responses
```

上面的后缀实际执行时换成唯一值；另运行你新增的回归测试，给出真实执行命令。无 pytest 时可复用标准库 unittest，不为此扩大依赖。

## 五、完成时交付

先简短回答：“写文件错误已确认到哪一层，哪些原因仍未知，采用何种办法后实际写入是否核验成功。”再汇报：

- 修改/新增文件与必要的兼容扩展、备份位置。
- T1–T4 各自通过与未通过的断言、实际命令和测试结果。
- 本轮输出目录；正确 inverseOf、两类约束、冲突类型、term_mapping 和 aliases 的具体证据位置。
- 仍待确认的冲突，以及正例通过和负例 partial 各自意味着什么。
- 明确本轮未执行 OntoGPT 抽取、实例图查询、A/B 真实对照和 T5–T11。

不要只说“merge.py 已写完”或贴长代码。以可复查产物结束本轮。
