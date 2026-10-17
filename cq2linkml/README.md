# cq2linkml — CQ → TBox → LinkML 模板（融合方案第②环）

> 领域文本 → 能力问题（CQ）→ 逐条无记忆生成 TBox 片段 → 合并 → **ontogpt 可直接使用的 LinkML 模板**

这是 A+B 融合方案里的自研粘合层：

| 角色 | 提供 |
|---|---|
| A（fusion-jena）方法论 | CQ 驱动设计、逐条生成（Onto-Generation ESWC 2025 结论）、CQ-RAG 评测闭环 |
| B（ontogpt）工程 | SPIRES 按 LinkML 模板抽取、OAK 接地、LiteLLM 通道 |
| **本包** | 中间缺的一环：CQ → TBox 的产物直接是 LinkML 模板 |

## 为什么逐条 + 回喂重试

- **逐条无记忆**：每条 CQ 独立调 LLM（`stage_tbox/cq_NNN/` 各自独立）。
  依据：Onto-Generation 论文实测「逐条生成再合并」显著优于「一次性全上下文」。
  当前基线把 28 条 CQ 一次塞进单 prompt，正是被该论文否定的做法。
- **回喂重试**：LLM 输出受限 JSON → pydantic 校验（类名 PascalCase / 属性名
  camelCase / range 闭合）→ 失败把**结构化错误列表**回喂重试（默认 3 次）。
  这替代了基线「四行文本裸解析、错一步整轮作废」的 `normalize()`。
- **磁盘缓存**：同 (平台, 模型, prompt) 不重复调用、不重复计费。
  重跑失败环节不烧钱。缓存目录 `cq2linkml/.cache/`（不含密钥）。

## 依赖

跑在 **ontogpt conda env**（有 pydantic≥2、linkml-runtime、PyYAML、ontogpt）：

```bash
conda activate ontogpt   # /opt/homebrew/Caskroom/miniconda/base/envs/ontogpt
```

## 用法

**图形工作台（推荐）**：浏览器里贴文本、点按钮、看每阶段产物。

```bash
bash ~/LLM-Ontology-Research/scripts/run-cq2linkml.sh --web
# 打开 http://127.0.0.1:8766
```

- 密钥框留空 = 环境变量/钥匙串自动取；填了只进本次进程内存，不落盘
- 「冒烟测试」按钮 = 假 LLM 全链演练，不烧一分钱
- 结果页有 5 个标签：CQ 列表 / 片段统计 / 模板 YAML / 合并日志 / 报告
- 同时只允许一个运行（避免并发重复计费），产物在 `api-results/*-cq2linkml-web/`

**命令行**：

```bash
cd ~/LLM-Ontology-Research/cq2linkml

# 1. 冒烟测试（假 LLM，不烧钱，验证整条链）
python -m cq2linkml tests/library-test-data/input.txt \
    --offline-response tests/library-test-data/fake-responses

# 2. 真实运行（密钥：环境变量 ONTOGPT_API_KEY → 钥匙串 local.ontogpt-webapp → 交互输入）
python -m cq2linkml tests/library-test-data/input.txt --n-cqs 6

# 3. 产物接 ontogpt SPIRES 抽取（ABox 环节）
cd <输出目录>
ontogpt extract -t template.yaml -i input.txt -o out.yaml
```

平台/模型默认从 OntologyStudio 的 `preferences.json` 读（与
`scripts/run-web-ontogpt.sh` 同一套约定），`--provider bit|deepseek --model ...` 可覆盖。
DeepSeek 官方通道自动关思考模式（`thinking: disabled`）。

本机三个服务的分工：

| 端口 | 服务 | 干什么 |
|---|---|---|
| 8765 | api-ontology 工作台 | 旧链路：四行文本 -> dlprov.ttl |
| 8000 | web-ontogpt | SPIRES 抽取 + 接地（用模板抽 ABox） |
| **8766** | **cq2linkml 工作台** | **新链路第②环：文本 -> CQ -> TBox -> LinkML 模板** |

## 输出目录契约（对齐《A+B 图书馆原型》规格 §7）

```
api-results/<时间戳>-cq2linkml/
├── input.txt / manifest.json / status.json / report.md / report.json
├── sources.json              # 段落 ID、字符区间 [start,end)、内容 hash
├── stage_cq/                 # cqs.json（带 evidence_ids/answerability）+ 每轮 prompt/response
├── stage_tbox/cq_NNN/        # 每条 CQ 独立：question / evidence_ids / prompt_N / response_N / meta.json
├── stage_merge/              # intermediate_model.json + merge_log.json
├── ontology.ttl              # OWL/Turtle 领域本体（与模板同源派生）
├── template.yaml             # 最终 LinkML 模板（ontogpt 可直接 -t 引用）
├── schema_mapping.json       # 中间模型 ↔ 本体 ↔ 抽取结构 的对应
├── validation_report.json    # 5 层验收结果
├── cq_evaluation.json        # 生成 CQ + 固定验收问题的结构可表达性
├── baseline_comparison.md    # A 链路对照（未执行时明确写未执行）
└── core.yaml                 # 从 ontogpt 拷贝，保证 imports: [core] 可解析
```

未接入：`stage_extract/` 与 `instances.ttl`（需要 OntoGPT 抽取适配层）。
`status.json` 里标 `skipped` 并写明原因，不假装完成。

## 校验链（每一环失败都可定位、可回放）

1. JSON 提取（剥围栏、截花括号）
2. pydantic 结构校验（命名规范、类型、必填字段）
3. 片段内语义检查（属性名重复）
4. 合并：同名类属性并集；range 冲突 / 悬空引用 / 逆关系错配**不自动降级**，
   一律记入 `unresolved` 与 `merge_log.json`，保留两端候选
5. `linkml_runtime.SchemaView` 对最终模板终检（能通过 = ontogpt 一定能加载）

格式与结构检查通过 ≠ 本体语义正确；第 5 层（OntoGPT 实际抽取核对）未执行时，
在 `validation_report.json` 与报告里明确标出，不用模型自评冒充独立评估。

## 已知边界

- 输入上限 50000 字符（长文分块未实现，与 api-ontology/run.py 相同限制）
- 北理 MaaS 会重映射模型名：`served_model` 记录实际返回名，写报告用它
- 合并策略保守：同名类直接属性并集，不做语义去重（同义不同名如
  `Model` vs `DLModel` 不会合并）——留给人工或后续接地环节
- 片段里的 `inverse_relations` 与 `constraints` 目前**不会**进入中间模型
  （`merge.py` 仍是占位实现），因此 `owl:inverseOf` 暂不导出
- `tests/fake-responses/`（dlpipeline）是旧协议夹具，新链路请用
  `tests/library-test-data/fake-responses/`

## 冒烟测试覆盖的用例（library-test-data）

- 8 个段落的字符区间定位校验（`原文[start:end] == 段落内容`，逐段）
- 6 条带证据的 CQ → 6 个片段 → 10 个类定义合并为 3 类
  （`Reader` / `Book` / `BorrowingRecord`，其中 `BorrowingRecord` 跨 4 个片段合并）
- 默认验收仅核对本次生成 CQ 与结构元素的来源关联；不据此宣称语义可回答。
- FQ-01~FQ-06 保留为显式的图书馆基准函数 `check_library_fixture_coverage`，不自动混入其他领域。
- 分层验收 1-4 层通过，各阶段状态写入 `status.json` / `validation_report.json`
- 尚未覆盖：逆关系配对、约束收集、跨片段 range 冲突（夹具里这两项都是空的）
