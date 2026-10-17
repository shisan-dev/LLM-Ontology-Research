# 给 Claude Code：cq2linkml 收尾交接（2026-10-16）

## 0. 怎么用这份文档

你上一轮在重写 `cq2linkml/cq2linkml/cli.py` 时，SSE 流在半途断掉（`API Error: Connection lost mid-response`）。**那次改写没有落盘**，`cli.py` 随后由另一个 agent 按同一份规格补完，离线链路已跑通。

所以现在的状态是：**前半段通了，后半段空着**。请：

1. 先读 `docs/claude-code/2026-10-14-a-plus-b-library-prompt.md`（规格原文，唯一权威）；
2. 再读本文件（当前真实状态 + 收尾清单）；
3. **不要重写已经跑通的模块**；
4. 按 §2 的顺序做，每项做完先自测再往下。

---

## 1. 环境与当前实测状态（别重复劳动）

**解释器**（唯一可用，勿用系统 python）：

```
/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python
# pydantic 2.13.5 / pyyaml / rdflib / ontogpt 1.2.0 均可用
```

**离线冒烟命令**（假 LLM，不烧钱，随时可跑）：

```bash
cd ~/LLM-Ontology-Research/cq2linkml
/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python -u -m cq2linkml \
  tests/library-test-data/input.txt \
  --output /tmp/probe-cq2linkml \
  --offline-response tests/library-test-data/fake-responses
```

**刚才实测的真实产出**（这是你要接手的起点）：

| 项 | 实测值 |
|---|---|
| 阶段状态 | stage_sources/cq/tbox/merge/export/validate 全 success |
| 验收 | 1–4 层通过 |
| 段落实体 | 8 段，字符区间定位校验通过 |
| 合并结果 | 3 类 / 2 对象属性 / 7 数据属性 |
| 类 | `Reader`、`Book`、`BorrowingRecord` |
| 对象属性 | `reader`: BorrowingRecord → Reader；`book`: BorrowingRecord → Book |
| **`inverse_of`** | **全为空字符串** |
| **`constraints`** | **空** |
| **`unresolved`** | **0 条** |
| 未执行 | `stage_extract`、`stage_instances`、`stage_baseline` |

**版本控制状况（重要）**：`~/LLM-Ontology-Research` 根目录**不是 git 仓库**，只有 `automatic-KG-creation-with-LLM/.git`（上游自己的）。上一轮半改装之所以无法回退就是因为这个。**动手前请自己先复制一份 `cq2linkml/`。**

---

## 2. 不要动的部分（已完成且经实测）

| 文件 | 状态 |
|---|---|
| `sources.py` | 已修 `char_end` 多算换行符的 bug，8 段定位校验通过。**别再退回去。** |
| `schema.py` | 已修「字符串元素走 `CQItem(**str)` 抛未捕获 TypeError」→ 改为结构化错误可回喂重试 |
| `stages.py` | 已修「存 `_ok.json` 时不认 `list[CQItem]` 导致 `json.dumps` 抛 TypeError」 |
| `validate.py` | 已修 FQ-06 的 `details` 少写 f 前缀（原来把代码文本原样打进报告） |
| `cli.py` | 已重写：FakeLLM 认结构性锚点 + 读 `.json` 夹具；`run()` 走 `SourceDocument` 链路；接上 4 个导出；产出规格 §7 要求的全部分层文件 |
| `README.md` | 已更新失效的冒烟命令与输出契约描述 |
| 缓存键 | `llm.py:_cache_path` = sha256(base_url + model + **完整 payload**) → prompt 全文进 key，改证据/提示词会自然换 key。规格 §7 这条**已满足，不用改** |

---

## 3. 必做项（按顺序）

### T1 · `merge.py` 逆关系配对（现在是 `pass` 占位）

**现状**：`merge.py:102-107` 收集 `cls.inverse_relations` 后什么都不做（`pass  # 通过后续属性处理`）。后果：`IObjectProperty.inverse_of` 恒为 `""` → `export.py` 的 `owl:inverseOf` 永远导不出来 → LinkML 里 `slot["inverse"]`（`merge.py:199-200`）永远不写。**旧 A 链路那个「inverse 指向自身」的 bug 正是本次要修的，这里是同一件事的下半截。**

**规格依据**：§5 阶段二「逆关系需成对记录正确端点和推导依据」；§5 阶段二末「合并前后的配对与引用必须一致」；§5 阶段四「inverse 与中间模型保持一致」；§6「逆关系错配被发现；有依据的正确逆关系可以正确导出」。

**建议规则**（可直接采用；若要偏离，请在提交说明里写明理由）：

1. **显式声明优先**：片段里 `InverseDef(property_name=P, inverse_range=R)` 表示「P 的逆属性，其 range 为 R」。取 P 所在类为 domain、R 为 range，若该反向属性确实存在则配对成功。
2. **互为反向推导**：若存在 `P(domain=A, range=B)` 与 `Q(domain=B, range=A)`，且两者来自同一片段或同一 CQ 的证据邻域，视为一对，互相填 `inverse_of`。
3. **禁止自指**：`domain == range` 的属性**绝不**允许 `inverse_of` 指向自己（旧 A 的 bug）。但注意规格明确「不要把数学上有效的对称属性一概判错」——对称关系必须是**由显式证据声明**的，不能默认生成。
4. **配对失败 → 记 `unresolved`**，示例：
   ```json
   {"element": "BorrowingRecord.borrower",
    "reason": "逆关系候选未配对：声明其逆 range=Reader，但模型中未见 Reader→BorrowingRecord 的反向属性",
    "candidates": ["该属性自指（禁止）", "补充反向属性", "改为单一有向关系"],
    "conflict_type": "inverse_mismatch"}
   ```
5. **端点一致性**：声明与属性实际 domain/range 不符 → `conflict_type = "inverse_endpoint_mismatch"`。
6. 在 `stage_merge/merge_log.json` 里落一张 `inverse_pairs` 表（配对成功的对、推导依据、来源 CQ）。

---

### T2 · `merge.py` 读取 `constraints`

**现状**：`ClassDef.constraints`（`ConstraintDef`: `element` / `constraint` / `evidence_quote` / `support_status`）**从未被读取**，`im.constraints` 恒空（实测 0 条）。

**要求**：映射到 `IConstraint`，保留 `support_status`，`evidence_ids` 从片段的 `evidence_id` 带过来。

**⚠️ 关键判断（规格 §5 阶段四明说，别做错）**：

- 模板层的默认值、`multivalued`、工程性限制**不能**直接当成原文支持的 OWL 基数公理；**OWL 的 domain/range 也不等同于数据必填约束**。
- 本材料里「唯一的读者编号」「唯一的馆藏编号」「唯一的借阅编号」是**有原文依据**的唯一性；「归还日期在记录了归还信息时填写」是**条件性**而非必填；「书名必填」这类**没有依据**。
- 建议做法：`IConstraint` 保留在中间模型与 `schema_mapping.json` 中可追溯；OWL 里最多用 `rdfs:comment` 标注；真正要校验数据条件就**另出 `shacl.ttl`** 并在报告里说明它验证哪些数据条件。
- **不允许**把唯一性/必填默默翻译成 `owl:minCardinality` / `owl:FunctionalProperty`。

---

### T3 · 术语归一化与重写映射（当前完全缺失）

**现状**：`merge.py` 只按**同名**聚合；没有别名归一、没有 canonical ID 决策、没有重写映射，`merge_log.json` 里也没有 `term_mapping`。

**规格依据**：§5 阶段三「保存 canonical ID、别名、所有来源、重写映射和决策原因」「同名不自动等价，不同名不自动不同」「同一个属性在多个类中使用，也不应仅凭名称重复就判错」；§4「『读者/借阅者』可合并，因为原文明示同义；B001/B003 不可合并，因为原文明示编号不同」。

**要求**：

- **先确定性、后判断**：先做机械归一（大小写、下划线/驼峰、单复数），再对确有歧义的候选做受约束判断。顺序不能反。
- 产出 `stage_merge/term_mapping.json`，每条含：`canonical_id` / `aliases` / `sources` / `rewrite`（原名 → canonical）/ `decision` / `decision_reason` / `evidence_ids`。
- 别名必须**回写**到 `IClass.aliases`、LinkML 的 `aliases`、OWL 的 `skos:altLabel`（或 `rdfs:label` 多值）。
- **术语合并 ≠ 实例身份解析**：`Reader`/`Borrower` 可合并；`B001`/`B003` 是**实例层**，即使书名相同也绝不合并。两者必须分开报告。

---

### T4 · 夹具补测（不做这步，T1–T3 等于没测）

**现状**：6 个片段夹具 `inverse=0 / constraints=0`，**合并后 `unresolved` 实测也是 0** —— 也就是说「逆关系错配」「悬空 range 不降级」「约束保留」这三条规格验收项**全在空转**。

**要求**：在 `tests/library-test-data/fake-responses/` 补夹具，至少覆盖：

| 用例 | 期望 |
|---|---|
| 正确逆关系一对（`BorrowingRecord.borrower` ↔ `Reader.borrowings`，两端 domain/range 正确） | `inverse_pairs` 里有这对，`ontology.ttl` 里出现 `owl:inverseOf` |
| 错误逆关系一处（端点反了，或自指） | 出现在 `unresolved`，`conflict_type` 为 `inverse_mismatch` / `inverse_endpoint_mismatch` |
| 有依据的唯一性约束两条（`readerId`、`borrowingId`） | 进入 `im.constraints`，`support_status="explicit"` |
| 无依据的约束一条（如「书名必填」） | `support_status="unconfirmed"`，**不得**当公理导出 |
| 悬空 range 一处（属性 range 指向未定义类） | `unresolved` 里 `conflict_type="dangling_range"`，**不降级为 string** |

补完**必须复跑 §1 的离线冒烟命令**，并在 `merge_log.json` / `validation_report.json` 里能看到上述每一类。

---

### T5 · 阶段五：OntoGPT 抽取适配层（当前完全空缺）

**现状**：`cli.py` 明确把 `stage_extract` / `stage_instances` 标 `skipped`；`export.py` 的 `export_instances()` **已写好但从没被调用**；`instances.ttl`、`stage_extract/` 目录都不产出；第 5 层验收未执行。

**规格依据**：§5 阶段五、§6 第 5 层。**不能用自写抽取器或固定答案冒充 OntoGPT。**

**要求**：

- 用**本轮动态生成的 `template.yaml`** 真实调用 ontogpt（本机 1.2.0，路径见 §1）；
- 落盘：`stage_extract/` 下原始输出（raw）、规范化事实（normalized）、实际调用信息（命令 / 模型 / 时间 / 耗时）、错误；
- **实例对齐规则**：`R001/R002`、`B001/B002/B003`、`L001/L002/L003` 以编号对齐；`B001` 与 `B003` 书名同为《深度学习》但**不得合并**；关系配对**不能**把两个名单做笛卡尔积；
- **缺失保持未知**：未提供的归还日期**不得**填今天、借阅日期、空串或「未归还」；原文没提到的借阅记录不生成；
- **逐事实证据**：ontogpt 本身**不提供**可用的逐事实 provenance，**不要编造这个功能**。通过模板设计或适配层补齐，并在报告里明确写出「哪一步是 ontogpt 完成的、哪一步是适配层补的」；
- 调 `export.export_instances()` 产出 `instances.ttl`，并保存与 `ontology.ttl` 的映射；
- 未抽到有证据的事实要**报告漏抽**，不能用测试答案偷偷修补成成功。

---

### T6 · 固定 6 条验收问题的答案（必须来自实例图查询）

**现状**：`cq_evaluation.json` 的 `answer_details` 只是文字说明，指向未执行的 `stage_extract`。

**要求**：6 条固定问题（规格 §4 表格 / `tests/library-test-data/evaluation_cqs.md`）的答案必须由**实例图的查询或计算**得出（SPARQL 或等价的图遍历），**不允许大模型凭原文重答**。逐条输出归类：正确 / 漏抽 / 错误 / 未知。

---

### T7 · 第 5 层验收 + A/B 对照

- `validation_report.json` 的 `layer_5_extraction` 从 `{"executed": false}` 改成真实结果；
- `baseline_comparison.md` 从占位改成真实对照：A 链路（`automatic-KG-creation-with-LLM`）用**同一份输入**、尽可能一致的 provider/model 跑一遍，记录两边实际参数、调用次数、token/成本（可获取时）；
- 比较维度：关系端点完整性、数据属性归属、错误逆关系、来源追溯、固定 CQ 结构覆盖；基线没有的抽取功能标「不适用」；**基线失败就报告失败，不虚构比较分数**；单样例结论不作跨领域泛化证明。

---

### T8 · 回归变体（规格 §6）

用小样本变体做回归，验证是否硬编码与基本鲁棒性：

- 更换姓名 / 编号 / 书名；
- 调整段落顺序；
- 删除一条记录；
- **只保留制度说明、去掉全部具体事实**（此时结构仍应成立，具体事实应为空或不足，**不得凭空补全**）。

变体的测试预期可以改，但**不得**把它们传进生产生成提示词。不要把结果包装成跨领域泛化证明。

---

### T9 · 真实运行（一次完整产物）

用真实密钥跑一遍完整链路。密钥三级获取逻辑 `cli.py` 已实现：环境变量 `ONTOGPT_API_KEY` → macOS 钥匙串 `local.ontogpt-webapp` → 交互输入。**不要让用户把 key 发到聊天，不要写进代码/日志/结果文件/命令行参数。** 跑完在报告里明确区分：哪些是离线验证、哪些是真实调用。

---

### T10 · 提示词中文说明（规格 §7）

`prompts.py` 已是集中定义（合规），但缺规格要求的**中文说明**：各自的输入、输出、**不能补造的内容**、证据要求、失败修复方式。补一份 `cq2linkml/PROMPTS.md`（或等价文档）。

---

### T11 · git 纳管（建议，但价值高）

仓库根现在不是 git 仓库，上一轮半改装无法回退。建议 `git init` + 首次提交 + 之后每项一提交，至少纳管 `cq2linkml/` 与 `docs/`。`.litellm_cache/`、`api-results/`、`.cache/`、`__pycache__/` **不要提交**。

---

## 4. 汇报口径（规格 §7 结尾 6 条）

最终交付必须能回答这 6 个问题：

1. 改了哪些关键模块，如何复用已有系统；
2. 用户在本机可直接执行的运行命令及输出位置；
3. 一次真实运行的完整产物；若未完成，明确失败环节和现有证据；
4. 每个固定 CQ 的结构支持、实际答案和原文依据；
5. A 与 A+B 在该样例上的对照，哪些改善已验证、哪些还没有；
6. 剩余待确认冲突、局限及下一步最有价值的改进。

**红线**：不要把格式校验或 SHACL 通过写成「证明整个本体语义正确」；不要声称完成了未执行的 OWL 推理一致性验证；依赖人工语义评阅的部分要明确标出，**不用模型自评冒充独立评估**。

---

## 5. 边界与工作方式

- 每步最多 3 次总尝试（规格 §5 阶段三）；修复时**同时保留**原任务、原文证据和具体错误；不能无限循环。
- 不要覆盖或回退工作区里其他人的改动；先确认哪些子目录实际受 Git 管理。
- 只有会**实质改变范围或结果**的未知事项才停下来问，普通实现细节自己决定并写进提交说明。
- 建议推进顺序：**T1 → T2 → T3 → T4（自测）→ T5 → T6 → T7 → T8 → T9 → T10 → T11**。T1–T4 是同一件事（把合并层做完并测到），做完先给用户看一次结果再往下。

