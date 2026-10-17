# cq2linkml 当前实现检查与复盘

日期：2026-10-15。范围：T1–T4、其直接依赖及离线主链路。审计没有修改业务源码、现有夹具、客户端配置，也没有调用真实模型。

## 结论

当前交付尚不满足 T1–T4 验收。问题包括主链路新增回归、逆关系裁决错误、术语合并硬编码，以及原有的数据保留与验证缺口。不能用“语法通过”“出现 inverseOf”“约束数量为 3”代替完整验收。

可以保留的工作：IUnresolved 新字段、基础约束收集、schema_mapping 约束输出、OWL 别名输出，以及仍正确工作的原文定位。无需推倒整个项目；需要先恢复一条可运行的链路，再逐项修正语义行为。

## 检查方法与证据

- 保存了 29 个源码/夹具文件的独立快照，测试针对这个固定版本执行。
- merge.py SHA-256：`4fe8e662342b378fb2df11f8433b072c61833e54dc690a58cd20a4f1e443eb17`。
- 测试后再次比对，所快照的工作区文件均未变化；cq2linkml/tests 下未发现 test*.py 自动测试文件。
- 本机解释器：`/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python`；平台 darwin；Pydantic 2.13.5、RDFLib 7.6.0、PyYAML 6.0.3。
- 26 项针对已知规格风险的检查，8 项符合预期，18 项不符合。它们包含相关联检查，不能解读成 18 个独立缺陷，更不是整体质量百分比。
- 快照和原始结果：`.planning/2026-10-15-cq2linkml-review/` 下的 `snapshot-manifest.json`、`results.json`、`offline-stdout.txt`、`offline-stderr.txt`、`workspace-check.json`。

## 1. 新增阻断回归：模板生成函数消失

位置：merge.py:508。

`assemble()` 仍调用 `build_linkml()`，但当前模块没有该函数定义，也没有导入。完整离线命令在合并阶段以退出码 1 结束：

```text
NameError: name 'build_linkml' is not defined
```

这与只执行 Python 语法检查不冲突：未定义函数通常到实际执行时才报错。此前本对话的七条夹具运行能够到达验收阶段并报告 partial；本次版本连模板生成都无法完成。

日志中“把误命名的重复 assemble 删除”的操作与此回归相吻合，但没有逐次原始 diff，不能还原每一个编辑步骤。确定的是当前定义缺失。

## 2. T1：正例有效，四种反例失败

位置：merge.py:217–275（具体以快照为准）。

| 输入 | 实际结果 | 正确边界 |
|---|---|---|
| BorrowingRecord.reader 与 Reader.borrowings | 双向 inverse_of 正确 | 可保留这一正例 |
| Alpha.forward→Beta；Beta.back→Gamma；声明 inverse_range=Gamma | 两者被配成逆关系，无冲突 | 检查逆属性 range 是否为原属性 domain |
| Beta 中存在 backOne、backTwo 两个反向候选 | 直接选择第一个 | 保留候选并报告歧义 |
| Alpha.peers→Alpha，无明确对称语义 | peers.inverse_of=peers | 不凭端点相同默认自逆 |
| Alpha.ref→Beta 与 Gamma.ref→Delta 同名 | Gamma.ref 被错误配给 Beta.back，Alpha.ref 未配对 | 按所属类与属性身份定位 |

代码原因：反向索引只保存每组端点的第一个属性；当前属性用裸 id 查找；写 inverse_of 前没有完成端点、自逆与已有配对校验。

这些是本轮新增逆关系实现的问题。原有验证器又没有检查逆关系端点互换，导致第一个错误案例在一致性检查中仍返回空错误列表。

## 3. T3：没有按证据合并，且会产生重复类

位置：merge.py:324–352、369–416。

生产代码包含默认启用的 `_SEMANTIC_MERGE_MAP`，将 Borrower 等直接映射为 Reader 等样例名称。注释称“仅在原文证据存在时激活”，实际代码没有读取或核验该证据。

反例：Reader 表示电子文件阅读软件，Borrower 表示银行借款人，无同义声明。实际输出两个 id 都为 Reader 的类，没有冲突。发生了两层问题：先错误判定等价，再仅改 ID 而没有真正聚合实体、定义、来源和属性。

其他未完成细节：

- 同义判断发生在逆关系配对之后，跨别名的配对与配对日志缺少重新校验。
- 归一阶段新建的 unres_list 没有回写到 im.unresolved，追加的冲突不会返回。
- 原规格要求的 LinkML aliases 当前无法验证，因为模板构建函数已缺失。
- schema_mapping 按 id 建字典，重复类 ID 会进一步覆盖信息。

## 4. 原有缺口仍存在：冲突与证据信息丢失

这些行为在之前读取的版本中已存在，应称“未补齐”，不能全部算作本轮新引入。

- **range 仍是 first-wins**（merge.py:85–103）：Alpha.ref 的候选为 Beta/Gamma 时，换一下片段顺序，输出 range 就从 Beta 变成 Gamma。虽记录 unresolved，仍把先到的候选作为普通属性导出。
- **属性证据只保留第一份**（merge.py:78–103）：两片段相同属性的证据分别为 S1、S2，类的证据合并了，属性只剩 S1。
- **片段自身 unresolved 未聚合**：输入明确的待确认项在最终模型中消失。
- **同名属性映射覆盖**（export.py:146–154）：模型中 Alpha.ref 与 Gamma.ref 两项，schema_mapping 只剩后一项；OWL 同样按裸 id 形成同一属性 IRI。

本轮新约束逻辑另有缺口（merge.py:177–179）：合并同一约束时，仅根据输入标签即可将 unconfirmed 升为 explicit；测试中没有任何证据，也发生提升。若未来有经过核验的新增证据，可以重新裁决，但应保留每项声明的支持状态与来源，不能只凭标签覆盖。

## 5. 验收器不能充分保护实现

原有验证缺口目前仍未修复：

- validate_consistency 不验证 inverse 两端 domain/range 是否互换。
- validate_syntax 不检测重复类 ID。
- validate_template 遍历 slots，而当前模板约定使用 attributes。含 MissingClass range 的 attributes 测试仍返回空错误列表。
- validate_evidence 只检查类的段落 ID，没有检测属性中的无效证据 ID。
- check_cq_coverage 主要检查名称。只有 reader/book 两个数据属性、完全没有借阅关联对象属性的模型，仍被判定支持“借阅记录关联”问题。

这些检查不是毫无作用，但“通过”只能代表它们实际覆盖的条件，不能等同于语义正确。

## 6. 哪些成果有实际价值

针对当前七条夹具的合并函数，已经得到：3 类、4 对象属性、7 数据属性、1 对逆关系、3 条约束、2 条待确认项。

以下检查成立：

1. 已快照的 Python 源文件语法可解析。
2. 正例 reader/borrowings 能配对。
3. 两条 explicit 唯一性和一条 unconfirmed 必填能进入中间模型。
4. 悬空 range 保留原名称，没有变成 string。
5. IUnresolved 的 conflict_type 能序列化保存。
6. 八段原文字符位置仍正确。
7. schema_mapping 能输出三条约束。
8. OWL 能输出传入的别名；该探针未产生 minCardinality。

这些局部成果不抵消主链路失败，也不等于 T1–T4 全部完成。

## 7. 工作方式复盘

### 环境没有先验证

用户日志显示 Bash 在隔离 VM 的 /sessions 环境运行，却反复寻找 Mac 的 /opt/homebrew 路径；后来尝试安装依赖。日志不能证明当前界面究竟叫什么模式，但能说明那次 Bash 执行环境没有使用项目原有的 Mac conda 环境。

应先用一个小检查确认执行端、解释器和依赖，再改代码。在 VM 中完成语法检查不能替代 Mac 项目运行验证。本机现有依赖此次均可用。

### 把解释、编辑和验收混在一起

日志反复解释已明确的 inverse_range，编辑后才计划补测试；删除函数后仅做语法检查，直到本次审计才暴露运行错误。关键缺陷不是文字多本身，而是没有用失败反例和可运行基线约束修改。

### 任务粒度过大

T1–T4 实际横跨模型契约、合并、归一、导出和验收。此前给 Claude 的长交接虽然列出了约束，但单轮任务仍过大，容易先改大量逻辑、最后才发现接口不一致。后续指令应减少范围，要求每个小闭环先具备测试，再推进下一步。

不能从这份记录断言具体底层模型的能力，也不能把所有问题归因于 JSON、上下文长度或 SDK。当前已证实的是这次执行的实现与验证质量不达标。

## 8. 建议后续顺序（供与用户复盘后确定指令）

1. **恢复可运行基线**：确认本机环境、保存当前状态、恢复 build_linkml 及调用契约，离线主链路能到验收阶段。原夹具故意含错误，partial 可以是预期结果；不能靠删除负例换取 success。
2. **单独修 T1 与相关验收**：正确逆关系、错误端点、多候选、自逆、同名属性作用域五类断言一起通过。先校验，再写双向引用。
3. **修数据保留和 T2**：去除 first-wins，补齐来源、片段 unresolved 与约束支持状态的保留。
4. **最后做 T3**：先确定证据输入和 canonical ID 契约，再做真正的合并、去重、引用重写和多格式一致性检查。不得使用默认启用的样例语义映射。

每轮指令只覆盖一个上述阶段，并指定可观察的通过条件；无需同时重做整个系统或接入 T5–T11。

## 复跑说明

本轮审计探针默认验证保存的快照。它的脚本退出码只代表审计成功执行，**是否符合要求看 results.json 中各项 passed**。修复后若要检查当前工作区，必须显式指定源码目录与新的输出目录，例如：

```bash
/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python -B \
  /Users/a1/LLM-Ontology-Research/.planning/2026-10-15-cq2linkml-review/probe.py \
  --source-root /Users/a1/LLM-Ontology-Research/cq2linkml \
  --output-dir /tmp/cq2linkml-review-new-run
```

这份探针是审计证据，不替代正式回归测试。新增设计如果采用隔离冲突项等有效策略，可调整相关断言以对应明确契约，但必须保留原反例和失败原因，不能降低语义要求。
