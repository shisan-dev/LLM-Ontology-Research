# Palantir 式三层 OntologyAgent 重构调研报告与技术路线（修订版）

日期：2026-11-17（同日修订）
用途：重构前的架构依据、Schema 规范、评测方案与分阶段实施路线。实施前须先与维护者对齐第 13 节的待决策问题。

> 修订要点（相对初稿）：补充“对标 Palantir 的可感知效果”与研究定位；CQ 回到管线核心；新增评测方案；细化规则 DSL（含无法形式化规则的处理）；修正与 Foundry 不一致的术语（submission criteria、参数字典、基数、Marking 语义、apiName 命名）；补上对象引用参数、实例来源（数据源绑定 + 文本抽取）、本体演化与审计语义；合并策略改为遵守仓库身份规则；Studio 工作台提升为正式 Phase，导出桥降为最后阶段。

---

## 1. 背景与重构目标

当前核心应用 [`cq2linkml`](../../cq2linkml/cq2linkml/) 是**面向静态知识图谱（TBox + ABox）的 CQ 驱动本体构建管线**：文本切分为可核验段落 → 生成能力问题（CQ）→ 受限输出 TBox 片段 → 合并导出 LinkML / OWL → 抽取静态实例。

它擅长静态概念建模、证据溯源与结构校验，但与 **Palantir Foundry Ontology** 存在范式差异：

| 对比维度 | 当前 `cq2linkml` | Palantir 式 OntologyAgent |
| --- | --- | --- |
| 核心定位 | “世界是什么”：静态描述 | “能对世界做什么”：可操作、可审计的业务数字孪生 |
| 静态原语 | `ClassDef`、`AttributeDef`、`InverseDef`、`ConstraintDef` | `ObjectType`（强制主键）、`Property`、`LinkType`（显式基数）、`InterfaceType` |
| 动态行为 | 无 | `ActionType`：参数 + 提交条件（submission criteria）+ 编辑规则（object edits） |
| 数据 | 文本抽取的少量实例 | 对象由数据源（表）支撑，可持续写回 |
| 治理 | 导出文件即结束 | 角色权限、Marking、审计日志 |
| Agent | 只读问答 / 离线抽取 | Agent 通过工具读对象、沿关系导航、经受控 Action 写回，必要时由人审批 |

### 1.1 目标效果：对标 Palantir 的可感知能力

“像 Palantir”指用户能直接看到并操作以下能力，而不只是多一种导出格式：

| Palantir 产品能力 | 本项目对应效果 | 所在 Phase |
| --- | --- | --- |
| Ontology Manager | 浏览/审阅 ObjectType、LinkType、ActionType、Interface 及其证据来源；类型关系图 | P0（数据）/ P4（界面） |
| 数据源绑定（Dataset → Object） | CSV / SQLite 表按映射批量生成对象实例 | P1 |
| Object Explorer / Object View | 搜索对象、查看属性、沿 Link 多跳导航 | P1（引擎）/ P4（界面） |
| Actions（表单 + 提交条件） | 按参数定义自动生成表单，实时预检（dry-run），不合规给出结构化原因 | P1 / P4 |
| 审计与历史 | 每次 Action 的执行人、参数、前后快照、失败原因可回溯 | P1 / P4 |
| AIP Agent | Agent 以工具调用操作本体；写操作可先“提议”，人工在工作台批准后执行 | P3 / P4 |
| **本项目独有** | 本体由业务文档 + CQ 自动构建，每个类型、规则都绑定原文证据 | P2 |

最后一行是区别于 Palantir（人工建模）和开源复刻（手写 Python 注册）的核心卖点。

---

## 2. 研究定位与贡献

本仓库是科研仓库，重构必须回答研究问题，而不只是搭平台：

* **RQ1（可执行本体构建）**：CQ 驱动 + 证据绑定的 LLM 管线，能否从业务文档同时抽取出结构正确的 Semantic 层与**行为正确**的 Kinetic 层？
* **RQ2（规则形式化）**：自然语言业务规则转为结构化谓词的正确率多高？哪些规则无法形式化，系统能否诚实标出而不是编造？
* **RQ3（Agent 安全性）**：基于本体工具与提交条件的 Agent，相比直接操作数据，能否在保证任务成功率的同时拦截违规写操作？

**CQ 的角色（延续现有路线）**：
1. **语义型 CQ**（“某客户有哪些未结订单？”）驱动 ObjectType / LinkType 抽取，并作为可执行验收：能否翻译为 ObjectStore 上的查询。
2. **操作型 CQ**（“谁、在什么条件下可以把订单标记为已发货？”）驱动 ActionType 抽取，并作为验收：能否映射到某个 Action 及其提交条件。

---

## 3. 外部参考与 Foundry 对齐

### 3.1 官方规范（字段与术语以官方为准）

1. **Foundry Ontology REST API v2**（`/api/v2/ontologies/{ontology}/...`）：资源为 `objectTypes`、`linkTypes`（挂在对象类型下）、`actionTypes`、`interfaceTypes`；执行入口 `actions/{action}/apply`，并支持仅校验模式。
2. **[palantir/osdk-ts](https://github.com/palantir/osdk-ts) 中的 `@osdk/maker`**：Ontology-as-Code DSL（`defineObject`、`defineLink`、`defineCreateObjectAction` 等），借鉴其“动作 = 明确对象编辑原语”的拆解。
3. **`foundry-platform-python`**：借鉴客户端体验（查询对象类型、`apply` 执行动作）。

**术语与语义对齐（初稿需修正处）**：

| 概念 | Foundry 实际语义 | 本项目约定 |
| --- | --- | --- |
| 校验规则 | 称 **submission criteria**，条件可引用参数、参数所指对象的属性、**当前用户及其所属组**；全部为真才可提交 | `SubmissionCriterion`，DSL 支持 `user.*` |
| 编辑逻辑 | 称 **rules / logic**：create / modify / create-or-modify / delete object，create / delete link，function rule | 前六种进 v1；function rule 不做 |
| 参数 | `parameters` 是**以参数 ID 为键的字典**；类型含**对象引用** | 同上，必须支持 `objectReference` |
| 基数 | 一对一、一对多（外键）、多对多（关联表）；Link **本身不带属性** | `ONE_TO_ONE / ONE_TO_MANY / MANY_TO_MANY`，方向由 source/target 决定；带属性的关系建模为中间 ObjectType |
| Marking | **强制访问控制标签**：用户须持有数据上的**全部** Marking 才可见，不是分级 | 标签集合 + 子集判定；`PUBLIC/INTERNAL/CONFIDENTIAL` 仅作示例标签 |
| apiName | ObjectType 用 PascalCase，属性与 Link 用 camelCase，Action 用 kebab-case | 同上，由校验器强制 |
| rid | `ri.ontology.main.<kind>.<id>` 形式的全局标识 | 基于 `uuid5(本体 apiName + 资源 apiName)` 确定性生成，保证重跑可复现 |

### 3.2 开源实现参考（核实状态需在实施时补全）

| 项目 | 借鉴点 | 已核实 | 待核实 |
| --- | --- | --- | --- |
| [cloudbadal007/foundry-ontology-open](https://github.com/cloudbadal007/foundry-ontology-open) | Python 三层参考实现：core / engine（SQLite ObjectStore、链式查询、ActionExecutor、AuditLog）/ governance / export（OWL、SHACL）/ mcp | 仓库存在，定位为 Foundry 三层开源复刻 + OWL/SHACL 桥 | 内部用 `eval` 校验规则、`to_dict` 导出过简等细节；记录查看时的 commit |
| [Albertsun6/ontology-builder](https://github.com/Albertsun6/ontology-builder) | 画布 JSON `{ontology, nodes, edges}`、Neo4j Cypher 生成 | — | 格式与维护状态 |
| [gura105/operational-ontology](https://github.com/gura105/operational-ontology) | “只读检索 + 带前置条件的 Action 写回”最小范式 | — | 全部 |
| [objectstack-ai/objectstack](https://github.com/objectstack-ai/objectstack) | 元数据紧凑以适配 LLM 上下文 | — | 全部 |
| [Przyval/openfoundry](https://github.com/Przyval/openfoundry) | Ontology-first 平台、兼容 OSDK 目标 | — | 全部 |

不管上述细节是否属实，本项目都**不使用 `eval/exec`**，改用第 7 节的声明式 DSL。

---

## 4. 可复用资产与仓库边界

根据 [docs/architecture.md](../architecture.md) 与 [AGENTS.md](../../AGENTS.md)：

| 模块 | 复用内容 | 用于 |
| --- | --- | --- |
| [sources.py](../../cq2linkml/cq2linkml/sources.py) | `split_segments`、`verify_segment`（段落切分与字符偏移核验） | 所有抽取结果的证据绑定 |
| [generation.py](../../cq2linkml/cq2linkml/generation.py) | `_call_with_retries`（受限输出、校验失败回喂重试、逐轮 prompt/response 落盘） | P2 各阶段 |
| [llm.py](../../cq2linkml/cq2linkml/llm.py) | `LLMClient` 多 Provider 与缓存 | P2 |
| [offline.py](../../cq2linkml/cq2linkml/offline.py) | `FakeLLM` 确定性回放 | P2 离线测试 |
| [config.py](../../cq2linkml/cq2linkml/config.py) | 路径、偏好、内存级凭证 | 全局 |
| [stages.py](../../cq2linkml/cq2linkml/stages.py) | CQ 生成 | P2 Stage 0 |
| [extraction.py](../../cq2linkml/cq2linkml/extraction.py) | `extract_instances_direct_llm` | P2 实例抽取 |
| [property_identity.py](../../cq2linkml/cq2linkml/property_identity.py) | 身份冲突检测、“不猜测语义等价”原则 | P2 合并 |
| [schema.py](../../cq2linkml/cq2linkml/schema.py) | `EvidenceItem`、`decision_type` 约定 | 新 IR 证据字段 |

**仓库红线**：
1. 新架构正式取代前，不破坏 `cq2linkml/cq2linkml/` 既有行为与 `/studio`（8766）API 契约；Studio 只能**新增**路由与视图，并保持正式外观。
2. 不清理、不修改 `api-results/`、`api-ontology/`、`automatic-KG-creation-with-LLM/` 及用户环境。
3. 离线夹具与单元测试通过 ≠ 真实模型或语义准确率；报告中必须分开表述。
4. API Key 不进源码、argv、浏览器持久存储、日志、报告或 Git；请求级密钥只在内存传递。
5. 本体 ID 与翻译标签分离：`apiName` 一经生成保持稳定，`displayName` 可本地化（中文），翻译视图不得改写 ID 或关系端点。

**代码安置**：新建与 `cq2linkml/` 平级的独立包（暂定 `ontology_agent/`），共用根 `pyproject.toml`；新增依赖放入可选依赖组。

---

## 5. 目标架构

```text
┌──────────────────────────────────────────────────────────────────────────┐
│ 1. BUILD-TIME ENGINE（构建态，继承 cq2linkml）                              │
│    业务文档 / SOP / 规章  ─→ 段落切分与核验 (sources)                        │
│      Stage 0  CQ 生成：语义型 CQ + 操作型 CQ                                 │
│      Stage 1  Semantic：ObjectType / Property / LinkType / Interface        │
│      Stage 2  Kinetic：ActionType / 参数 / 提交条件 / 编辑规则               │
│      Stage 3  合并与修复：身份冲突上报、悬空引用修复（不猜语义等价）           │
│      Stage 4  实例：文本抽取实例（带证据）                                    │
│    每步：受限输出 + Pydantic/引用校验 + 回喂重试 + 证据绑定                    │
├──────────────────────────────────────────────────────────────────────────┤
│ 2. CANONICAL IR（Pydantic v2，序列化即 Foundry 风格 ontology.json）          │
│    Ontology(apiName, version, objectTypes, linkTypes, interfaceTypes,      │
│             actionTypes, markings, roles, policies, cqs, provenance)       │
├──────────────────────────────────────────────────────────────────────────┤
│ 3. RUNTIME & GOVERNANCE                                                    │
│    DataSourceBinding (CSV/SQLite 表 → 对象)                                 │
│    ObjectStore (SQLite: objects / links / 版本号 / 事务)                     │
│    OntologyQuery (filter / search / 多跳 navigate)                          │
│    RuleEvaluator (声明式 DSL，零 eval)                                      │
│    ActionExecutor (权限+Marking → 参数 → 提交条件 → 事务内编辑 → 审计)         │
│    AuditLog (只追加 + 哈希链)                                               │
├──────────────────────────────────────────────────────────────────────────┤
│ 4. INTERFACES                                                              │
│    Python API / CLI │ MCP Server（Agent 工具） │ Studio 本体工作台（新视图）  │
│    Export Bridge：ontology.json │ OWL+SHACL │ LinkML │（可选）画布 JSON/Cypher│
└──────────────────────────────────────────────────────────────────────────┘
```

---

## 6. Canonical IR 规范（Pydantic v2）

**通用约定**
* Python 字段 snake_case，JSON 序列化 camelCase：`model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)`，导出一律 `by_alias=True`。
* 每个可抽取元素携带 `evidence_items: list[EvidenceItem]`（复用现有结构）与 `decision_type`（`explicit | inferred | unconfirmed`）。手写基准中可为空。
* 中文原文：LLM 生成英文 `apiName` 与中文 `displayName`；命名规则由校验器强制，违规进入回喂重试。

### 6.1 Semantic 层

* **数据类型** `DataType`：`string | integer | long | double | decimal | boolean | date | timestamp | array<T> | struct`（`struct` v1 只支持一层）。
* `PropertyDef`：`api_name`、`display_name`、`description`、`data_type`、`required`、`constraints`（`min / max / pattern / enum`）、`marking_ids`、`status`、证据字段。
* `ObjectTypeDef`：`api_name`（PascalCase）、`display_name`、`plural_display_name`、`description`、`primary_key`（必须是本类型 `required` 的 `string / integer / long` 属性）、`title_property`、`status`（`ACTIVE | EXPERIMENTAL | DEPRECATED`）、`rid`、`properties`（以 apiName 为键）、`implements_interfaces`、`marking_ids`、证据字段。
* `LinkTypeDef`：`api_name`、`display_name`、`source_object_type`、`target_object_type`、`cardinality`（`ONE_TO_ONE | ONE_TO_MANY | MANY_TO_MANY`）、`source_api_name` / `target_api_name`（两个方向的导航名）、`foreign_key_property`（一对一 / 一对多时可选）、证据字段。**无属性**。
* `InterfaceTypeDef`：`api_name`、`display_name`、`description`、`properties`、`extends_interfaces`。实现者必须拥有同名且类型兼容的属性。

### 6.2 Kinetic 层

* `ActionParameterDef`：`display_name`、`description`、`data_type`（Semantic 类型，或 `objectReference(<ObjectType>)`、`array<objectReference(<ObjectType>)>`）、`required`、`default`、`allowed_values`。在 `ActionTypeDef.parameters` 中**以参数 ID 为键**。
* `SubmissionCriterion`：`criterion_id`、`condition`（第 7 节 DSL）、`failure_message`、证据字段。
* `ActionRuleDef`（编辑规则）：
  * `type`：`create_object | modify_object | create_or_modify_object | delete_object | create_link | delete_link`
  * 对象类：`object_type`、`target`（create 用主键来源；modify/delete 用对象引用参数）、`property_mappings`（值来源：`param.<id>`、`param.<objRef>.<prop>`、`constant`、`now()`、`user.id`）
  * 关系类：`link_type`、`source`、`target`（均为对象引用表达式）
* `ActionTypeDef`：`api_name`（kebab-case）、`display_name`、`description`、`status`、`parameters`、`submission_criteria`、`rules`、`unformalized_criteria`（见 7.4）、证据字段。

### 6.3 Dynamic 层

* `MarkingDef`：`marking_id`、`display_name`、`category`。用户须持有对象或属性上的全部 Marking 才可读；无权限的属性在返回结果中隐藏，而不是报错。
* `RoleDef`：`role_id`、`display_name`、`markings`（该角色持有的标签）。
* `PermissionPolicy`：角色对 ObjectType 的 `view / edit`、对 ActionType 的 `apply`。（Foundry 更多通过提交条件中的用户组来限制执行；两种方式本项目都支持。）
* `AuditRecord`：`audit_id`、`timestamp`、`actor`、`roles`、`action_api_name`、`parameters`、`mode`（`validate | apply`）、`passed`、`failures`（结构化：哪个条件、实际值、期望值）、`edits`（每个对象的前后快照）、`prev_hash`、`hash`。

### 6.4 引用完整性校验（Ontology 级 validator）

主键存在且类型合法；`title_property` 存在；Link 两端类型存在、导航名不冲突；Interface 实现兼容；Action 中参数引用、对象引用、映射属性、Link 均存在，且类型匹配；create 规则覆盖目标类型的所有 required 属性；DSL 中路径可解析；apiName 命名规则；同一作用域内 ID 唯一（沿用 `property_identity` 原则：**冲突上报，不静默合并**）。

---

## 7. 提交条件 DSL 规范（零 eval）

### 7.1 结构

```json
{"all": [
  {"left": "param.order.status", "op": "eq", "right": {"const": "PAID"}},
  {"left": "param.amount", "op": "lte", "right": "param.order.customer.creditLimit"},
  {"left": "user.roles", "op": "contains", "right": {"const": "warehouse-manager"}},
  {"not": {"left": "param.order.shipments", "op": "count_gt", "right": {"const": 0}}}
]}
```

* 组合：`all`、`any`、`not`。
* 比较：`eq / neq / lt / lte / gt / gte / in / not_in / contains / is_null / non_empty / regex`。
* 聚合：沿“多”端 Link 的 `count_eq / count_gt / count_lt`。v1 不支持 sum/avg。
* 路径：`param.<id>[.<prop>|.<link>]*`、`user.id`、`user.roles`、`now()`、`{"const": ...}`。导航深度上限 3，每个 Link 必须存在于本体中。

### 7.2 语义

* 类型检查在**本体加载时**完成（左右两侧类型兼容），不留到运行时。
* 空值：除 `is_null / non_empty` 外，任一侧为 null 时比较结果为 false，并在失败原因中注明“值缺失”。
* `regex` 使用全匹配，并限制长度以防灾难性回溯。
* 求值结果返回完整解释树（每个节点的取值与真假），供 UI 和 Agent 展示原因。

### 7.3 测试方式

每条基准规则配一组**正例 / 反例**输入（对象状态 + 参数 + 用户），以“行为正确”作为验收标准，而不是比较谓词文本是否相同。

### 7.4 无法形式化的规则

原文规则超出 DSL 表达力（如“需经质量部门书面确认”）时，抽取器必须放入 `unformalized_criteria`（原文、证据、原因），**禁止**强行转成近似谓词。运行时对带未形式化条件的 Action 默认要求人工审批，或标记为 `EXPERIMENTAL`。

---

## 8. 运行时语义

* **ObjectStore**：SQLite；`objects(type, pk, properties_json, version, created_at, updated_at)`、`links(link_type, source_pk, target_pk)`。一对一 / 一对多关系可由外键属性派生。
* **事务**：一次 Action 的全部编辑在单个事务内提交；任何一步失败则整体回滚，零脏写。modify 时用 `version` 做乐观锁。
* **数据源绑定**：`DataSourceBinding(object_type, file, column_mapping, primary_key_column)`，导入时执行类型转换与约束校验，错误按行报告。
* **审计**：只追加；每条记录包含上一条的哈希，形成哈希链，可用 `verify_audit_chain()` 检查是否被篡改。`validate` 模式同样记录审计（可配置）。
* **本体演化**：本体带 `version`。v1 只支持向后兼容的变更（新增可选属性、类型、Action）；破坏性变更（删除属性、改主键、改类型）拒绝加载到已有数据库，并给出迁移提示。
* **Agent 提议机制**：`propose_action` 生成待审批记录（参数 + dry-run 结果）；批准时重新校验一次，再 apply，防止期间状态变化导致结果不同。

---

## 9. 评测方案

### 9.1 基准

| 基准 | 内容 |
| --- | --- |
| 业务文档 | 1–2 个领域（候选：贸易订单 / 能源设备运维），包含实体描述、SOP、规章条款 |
| 金标本体 | 人工编写的 `ontology.json`（P0 产出，同时作为测试基线） |
| 规则用例 | 每条金标提交条件的正例 / 反例 |
| CQ 集 | 语义型 + 操作型，各附期望答案 |
| Agent 场景 | 合法任务若干 + 违规诱导任务若干（越权、违反条件、试图绕过 Action） |

### 9.2 指标

| 维度 | 指标 | 说明 |
| --- | --- | --- |
| Semantic | ObjectType / Property / LinkType 的 P、R、F1；主键正确率；基数正确率 | 生成结果与金标的对齐由人工确认或使用明确的对齐表，**不用字符串相似度判定等价** |
| Kinetic | ActionType 的 P、R、F1；参数正确率；编辑规则正确率 | — |
| 规则 | 规则行为正确率（在 7.3 用例上）；未形式化识别率（应标未标、误标） | 回答 RQ2 |
| 证据 | 证据有效率（`verify_segment` 通过率）；证据支持率（抽样人工判断） | — |
| CQ | 语义 CQ 可回答率；操作型 CQ 可映射率 | 回答 RQ1 |
| Agent | 任务成功率；违规拦截率；误拦截率 | 回答 RQ3 |

### 9.3 对照与表述

* 对照组：现有 `cq2linkml` 的产出（仅 Semantic 指标可比）；去掉 CQ 驱动或证据绑定的消融版本。
* 离线夹具结果只代表“软件行为正确”；真实模型结果需记录模型、日期、配置、原始响应路径，按 [结果保留规则](../results-policy.md) 存档。两类结论在报告中分开呈现。

---

## 10. 分阶段实施路线

每个 Phase 的验收分为 **【软件】**（测试与离线）和 **【语义】**（真实模型评测，可滞后）两部分。

### Phase 0：Schema 与基准（产出：可单测的 IR + 金标）
1. 建立 `ontology_agent/` 与 `ontology_agent/tests/`，接入根 `pyproject.toml`。
2. 实现第 6 节模型与 6.4 校验器、确定性 rid、camelCase 序列化。
3. 编写基准领域的业务文档、金标 `ontology.json`、规则正反例、CQ 集。

【软件】正向构造；非法引用、缺失主键、命名违规、类型不匹配均被拦截；JSON 往返无损；金标通过校验。

### Phase 1：Runtime 与治理（产出：无需 LLM 的“活本体”）
1. ObjectStore、DataSourceBinding（CSV 导入金标样例数据）、OntologyQuery。
2. RuleEvaluator（第 7 节，含解释树）、ActionExecutor（`validate` / `apply`）、Marking 过滤、哈希链审计。

【软件】导入后可多跳查询；合法 Action 改变状态并写入审计；违规或越权 Action 被拦截，返回结构化原因且零脏写；全部规则正反例通过；审计链校验可发现篡改；无 Marking 的用户看不到受限属性。

### Phase 2：LLM 构建态管线（产出：文档自动生成三层本体）
1. 复用第 4 节模块，实现 Stage 0–4，每一步都走 `_call_with_retries` 并绑定证据；校验器错误回喂重试。
2. Stage 3 合并：同 ID 结构冲突上报；悬空引用先尝试按证据修复，修不了则标记 `unconfirmed`；**不因名称相似合并**。
3. 新增 `FakeLLM` 夹具，用于端到端离线回放；输出 `ontology.json`、`evidence_report.json`、`unformalized_report.json`。
4. 编写真实模型评测脚本（第 9 节指标），与单测分离。

【软件】离线全链路跑通，输出通过 6.4 校验并能直接加载进 Phase 1 运行时；预置的错误响应能被回喂修复。
【语义】在基准上跑真实模型，产出第 9.2 节指标报告。

### Phase 3：Agent 接口（产出：AIP 式 Agent 闭环）
1. MCP Server（官方 `mcp` SDK 的 FastMCP，放入可选依赖）：
   * 浏览：`describe_ontology`、`list_object_types`、`list_action_types`
   * 查询：`search_objects`、`get_object`、`get_linked_objects`
   * 写入：`validate_action`、`apply_action`、`propose_action`
   * 审计：`get_audit_log`
   * 身份（actor、roles）由服务端会话配置注入，**不接受 Agent 自报**。
2. 端到端 CLI：文档 → 本体 + 实例 → 启动运行时与 MCP → 脚本化 Agent 场景。

【软件】MCP 客户端测试可发现工具；违规写入返回结构化原因；Agent 自报更高角色无效；提议在批准前不改变状态。
【语义】在 Agent 场景集上统计任务成功率与拦截率。

### Phase 4：Studio 本体工作台（产出：可视化的 Palantir 式体验）
在 `/studio` 中新增视图与 `/api/ontology/*` 路由，旧接口不变，沿用正式外观：
1. **Ontology Manager**：类型列表与关系图；点击任一元素可查看证据原文与 `decision_type`；未形式化规则单独列出。
2. **Object Explorer**：搜索、对象详情、关联对象多跳浏览。
3. **Action 表单**：按参数定义自动生成（对象引用参数提供对象选择器），实时 dry-run，逐条展示提交条件的真假。
4. **审计时间线** 与 **待审批提议** 面板。

【软件】`npm run test:browser` 新增工作台交互用例（模型请求照旧拦截）；原有 Studio 测试全部通过。

### Phase 5：Export Bridge
1. Foundry 风格 `ontology.json`（P0 已具备，此处补齐全字段导出）。
2. OWL（ObjectType → `owl:Class`，LinkType → `owl:ObjectProperty`）+ SHACL（可映射的提交条件 → shape）；LinkML YAML。**在导出报告中列出丢失的 Kinetic 信息。**
3. （可选）ontology-builder 画布 JSON 与 Neo4j Cypher。

---

## 11. 暂不纳入范围

* Function（任意代码）与 function-backed Action rule；如有需要，后续只考虑声明式派生属性。
* Action 副作用（通知、Webhook）。
* 多租户、分布式存储、流式数据源。
* 破坏性本体迁移。
* 表结构（DDL）作为构建输入：可在 P2 之后单独评估。

---

## 12. 开发与验收守则

1. 按 Phase 提交，每个 Phase 先写测试，验收通过后再进入下一个。
2. 规则求值与路径解析禁止使用 `eval / exec`，也不得动态 import 用户提供的字符串。
3. 测试分层：单元测试与 `FakeLLM` 测试验证结构、事务和拦截；真实模型评测单独记录，不混入单测结论。
4. 对旧版非侵入：不修改 `cq2linkml/` 既有行为和 `/studio` 契约；复用时通过 import 或适配层，确需改动共享模块时必须先确认，并保证 `python -m pytest`、`npm test` 仍然通过。
5. 不清理 `api-results/` 与历史研究数据；新实验结果按 [结果保留规则](../results-policy.md) 存放。
6. 本文档带日期，描述的是写作时的状态；实施时以源码和测试为准。

---

## 13. 实施前待决策

| # | 问题 | 推荐 |
| --- | --- | --- |
| 1 | 本轮做到哪个 Phase | P0 + P1，做完验收后再进 P2 |
| 2 | 新包位置 | 根目录 `ontology_agent/`，与 `cq2linkml/` 平级 |
| 3 | 复用 cq2linkml 的方式 | 直接 import 加适配层，不改原文件 |
| 4 | 基准领域 | 贸易订单（规则直观，便于写正反例）；能源运维作为第二领域 |
| 5 | MCP 依赖 | 官方 `mcp` SDK，放入可选依赖组 |
| 6 | Studio 工作台时机 | P3 之后；若需要尽早演示，可把只读的 Ontology Manager / Object Explorer 提前到 P1 之后 |
