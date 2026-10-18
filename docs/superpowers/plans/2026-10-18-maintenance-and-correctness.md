# 本体工作台维护与确定性正确性修复执行方案

> **For agentic workers:** 用户批准本方案后，使用 `superpowers:executing-plans` 在当前会话逐项执行。步骤用复选框记录；用户已于 2026-10-18 批准，实施证据保存在 `.planning/2026-10-18-maintenance/progress.md`。

**Goal:** 给现有 Studio 建立自动回归检查，修复三类已确认的确定性错误，并整理前端职责、维护文档和结果保留规则。

**Architecture:** 保留现有 Python 流水线、统一中间模型和静态 JavaScript 页面。先把现有检查接入 GitHub Actions，再用独立正反例修复归一、属性身份和抽取状态，最后小步整理前端与文档。每项独立提交、独立验收。

**Tech Stack:** Python 3.12、pytest、RDFLib、FastAPI、Node.js 22、Playwright 1.62.1、GitHub Actions。

**Spec:** 用户本轮提出的四项维护需求，以及 `docs/research/2026-10-17-optimization-roadmap.md` 中关卡 0、关卡 1 的确定性缺陷部分。范围以本文件为准，不扩展成整条科研路线。

## 需要用户审核的范围

推荐按“自动检查 → 三项正确性修复 → 前端与文档 → 结果保留规则 → 最终验收与推送”执行。

两种其他安排的取舍：只做目录和排版整理，风险小，但已确认的错误仍会影响结果；一次重写前后端或更换框架，改动大，也没有必要。推荐方案保留可用工作台，逐个修正可复现的问题。

本轮完成标准是软件行为更可靠、维护入口更明确，不承诺一个未经评测的本体准确率。完整的实例与本体语义对齐、人工金标准、自动 CQ 数量和长文分块留在后续科研任务。

## Global Constraints

- 唯一正式应用仍是 `cq2linkml/cq2linkml/`；用户入口仍是 `http://127.0.0.1:8766/studio`。
- 保留现有界面布局、字体、明暗主题、关系图、双语切换、历史和下载功能。
- 只在批准后修改业务代码；本轮调研和方案编写不创建实现提交、不推送 GitHub。
- 实施使用 `codex/maintenance-correctness` 分支；完成验收后按用户已授权的仓库维护流程合入并普通推送，不改写历史。
- 不删除或批量改写 `api-results/`、缓存、用户环境、原始研究数据和负例夹具。
- 不把 `.planning/`、个人历史结果、密钥或本机配置加入 Git 或 CI 附件。
- 默认验收不调用外部 LLM，不读取钥匙串，不使用模型密钥；真实模型测试需与离线/模拟检查分开记录。
- 旧基线 `api-ontology/` 的三项既有失败保留并公开记录；不削弱断言，不用忽略失败的方法制造全绿结果。
- 结果语言切换只改变显示；本轮不自动改变历史类/属性身份或重生成历史 OWL 文件。

## 已核对的起点（2026-10-18）

- 当前提交：`789b508`；调研开始时工作区干净。
- 正式 Python 检查实跑：`94 passed, 1 warning`；现有警告来自 Starlette/httpx 兼容提示。
- `npm test` 实跑：语言检查通过，5 组关系图数据/几何检查通过。
- 仓库尚无 `.github/workflows/` 自动检查配置。
- `normalize_terms()` 将无等价证据的 `Borrower` 与 `Reader` 变成两个 `Reader`；`validate_syntax()` 和 `validate_consistency()` 均返回空错误。
- 合法的 `Student.name` 与 `Teacher.name` 在中间模型一致性校验中仍报“多个 domain”；片段校验虽已放行，末端校验尚未统一。
- `pipeline.py` 在实例抽取开始前写入 `executed=True`；Markdown 报告又固定写 OntoGPT 未执行，口径不一致。
- 浏览器交互检查可拦截请求；`test:graph-browser` 则依赖本机历史任务，不能直接作为干净 CI 环境的必过条件。

复现和测试均以当前文件为依据；旧开发文档中的行号和阶段完成描述不作为新验收证据。

## 阶段一：接入现有自动检查

### Task 1：GitHub Actions 与可移植的浏览器检查

**Files:**
- Create: `.github/workflows/checks.yml`
- Modify: `README.md`、`docs/architecture.md`
- Modify: `cq2linkml/tests/studio-browser-check.cjs`（补一个独立的关系图界面检查组）
- Test: 现有 `cq2linkml/tests/`、`studio-language-check.cjs`、`studio-graph-check.cjs`

**Interfaces:**
- Consumes: 根 `pyproject.toml` 的 `.[dev]`，`package-lock.json`，`STUDIO_URL`。
- Produces: Python/包构建检查、Node 检查、独立浏览器交互检查的 GitHub 状态与失败证据。
- 保留 `npm run test:graph-browser` 为本机真实历史回归，不把私人历史上传到 CI。

- [x] 先在干净依赖环境运行现有命令，记录依赖/平台问题；不能靠去掉现有断言解决平台差异。

  ```bash
  python -m pip install -e '.[dev]'
  python -m pytest -q
  npm ci
  npm test
  npx playwright install --with-deps chromium
  ```

- [x] 在已有交互检查的合成任务上补充关系图检查：切换“实例关系/本体结构”、切换结果语言、打开节点详情和证据，验证没有脚本错误。所有构建和删除请求继续拦截，禁止接触个人任务。
- [x] 创建一个工作流，触发条件为 `push`、`pull_request`、`workflow_dispatch`；`permissions: contents: read`，同分支旧任务取消，每个 job 设置超时。
- [x] 先使用 Ubuntu、Python 3.12、Node.js 22；不增加多操作系统矩阵或定时任务。Actions 版本按实施时官方文档核对；缓存仅限 pip/npm 依赖。
- [x] 快速检查 job 安装 `.[dev]`，运行 `python -m pytest -q`、`npm ci`、`npm test`，并构建 wheel；另用临时环境安装 wheel，在仓库外检查包导入及 Studio 静态资源/夹具可用。
- [x] 浏览器 job 使用独立临时工作目录启动服务；下面的环境隔离方式用于测试，不改本机正式服务：

  ```bash
  export CQ2LINKML_RESULTS_DIR="$RUNNER_TEMP/studio-results"
  export CQ2LINKML_CACHE_DIR="$RUNNER_TEMP/studio-cache"
  export STUDIO_URL=http://127.0.0.1:18766
  python -m uvicorn cq2linkml.webapp:app --host 127.0.0.1 --port 18766 \
    > "$RUNNER_TEMP/studio.log" 2>&1 &
  ```

- [x] 就绪探测每秒一次、最多 30 秒；失败立即打印测试服务日志。随后执行 `npm run test:browser`。使用后台进程清理钩子，测试结束关闭临时服务。
- [x] 只上传 CI 合成测试生成的截图和日志，保留 7 天。不得上传整棵 `.planning/` 或 `api-results/`。
- [x] 本地完整检查后提交独立 commit；推送后核对真实 Actions 运行状态。若平台未启用 Actions 或额度不足，明确报告“本地通过、远程未通过验收”，不能声称已自动检查成功。

**验收：** 干净环境无需个人历史和密钥即可运行；新增的任一测试失败时对应 job 必须失败；一次真实 GitHub 运行完成后，才能报告远程自动检查已接通。

## 阶段二：三个有正反例的正确性修复

### Task 2：停止无证据术语合并，检测重复身份

**Files:**
- Modify: `cq2linkml/cq2linkml/merge.py`
- Modify: `cq2linkml/cq2linkml/property_identity.py`
- Modify: `cq2linkml/cq2linkml/validate.py`
- Create: `cq2linkml/tests/test_term_normalization.py`
- Create: `cq2linkml/tests/test_model_identities.py`

**Interfaces:**
- 保留 `normalize_terms(im, classes_map, unresolved_list) -> (im, term_mapping)` 的调用接口及 `term_mapping.json` 文件。
- 新增 `model_identity_errors(im) -> list[str]`，放在现有 `property_identity.py`；对类 ID、`(kind, domain, local_name)` 属性身份作确定性检查，不修改模型。
- `validate_syntax()` 引用身份检查；`build_linkml()`/`export_property_ids()` 在导出前拒绝重复身份，避免字典后写覆盖。

- [x] 新增并先运行下面的失败测试，证明当前实现的问题确实被测试捕获：

  ```python
  def test_borrower_and_reader_stay_distinct_without_equivalence():
      im = IntermediateModel(
          classes=[IClass(id='Borrower'), IClass(id='Reader')],
          data_properties=[IDataProperty(id='loanAmount', domain='Borrower'),
                           IDataProperty(id='cardNumber', domain='Reader')])
      normalized, _ = normalize_terms(im, {}, [])
      assert [c.id for c in normalized.classes] == ['Borrower', 'Reader']
      assert [p.domain for p in normalized.data_properties] == ['Borrower', 'Reader']

  def test_duplicate_class_identity_is_detected():
      im = IntermediateModel(classes=[IClass(id='Reader'), IClass(id='Reader')])
      assert any('Reader' in error for error in model_identity_errors(im))
  ```

- [x] 删除默认启用的领域等价映射。不同 ID 本轮一律不自动改名/合并；机械格式差异只记录为候选，不自动认定等价。不新增另一套领域词典或自动 LLM 合并器。
- [x] 保留原 ID、标签、来源、约束和属性端点；`term_mapping` 记录候选与“保留原名/待确认”原因。不因为大小写或下划线候选存在就覆盖原类。
- [x] 新增对大小写/下划线候选、源 CQ/证据、约束和关系端点的保留测试。检查归一函数没有制造重复类。
- [x] 身份检查覆盖重复类、同 kind/同类/同名属性；不同 domain 或不同 kind 的局部同名不直接判错，因为导出已有独立身份规则。
- [x] 在 `assemble` 保存中间模型/合并诊断之后、生成模板之前阻止重复身份导出。直接调用 `build_linkml` 也不能静默丢类。失败时保留已生成的输入、原始片段和诊断。
- [x] 运行聚焦测试和全套 Python 测试，记录新的输出差异，单独提交。

**验收：** 银行借款人与读者不再无依据合并；重复 ID 会被检测；无证据候选不改变端点，所有原始结构和证据保留。历史产物本轮不重写。

### Task 3：按属性身份校验跨类同名

**Files:**
- Modify: `cq2linkml/cq2linkml/validate.py`
- Modify: `cq2linkml/tests/test_same_name_across_classes.py`
- Modify: `cq2linkml/tests/test_bilingual_export.py`

**Interfaces:**
- `validate_consistency(im) -> list[str]` 接口不变。
- 统一使用现有 `export_property_ids(im)` 的身份区分，不能给所有 `name` 共用一个错误的导出 IRI。
- 同一类同 kind 的同名冲突仍报告；合并阶段已有的 range/datatype 冲突 `unresolved` 仍保留。

- [x] 补充中间模型层失败测试；现有测试主要检查片段层，不能代替这一层：

  ```python
  def test_same_name_on_different_domains_is_valid():
      im = IntermediateModel(
          classes=[IClass(id='Student'), IClass(id='Teacher')],
          data_properties=[IDataProperty(id='name', domain='Student'),
                           IDataProperty(id='name', domain='Teacher')])
      assert validate_consistency(im) == []
  ```

- [x] 用 Task 2 的身份检查替换“同一个局部名必须只有一个 domain”的旧规则，不只是删除报错文字。
- [x] 正例覆盖不同类同名/不同 datatype；反例覆盖同类同 kind 重复、同身份不同 datatype、悬空 domain、逆关系端点错误。
- [x] 导出两类同名属性并解析 Turtle/RDF-XML，确认两个独立属性及 domain/datatype 均保留；继续验证两种序列化同构。
- [x] 运行现有逆属性、合并负例、双语导出和全套测试，单独提交。

**验收：** `Student.name`/`Teacher.name` 合法通过；真实重复和冲突仍可定位，导出不覆盖其中任意一个属性。不重新写历史报告以消除旧警告。

### Task 4：抽取状态、JSON 报告和页面口径一致

**Files:**
- Modify: `cq2linkml/cq2linkml/pipeline.py`
- Modify: `cq2linkml/tests/test_webapp.py`
- Create: `cq2linkml/tests/test_pipeline_status.py`
- 按需要 Modify: `cq2linkml/cq2linkml/static/studio/app.js`（只适配状态显示）

**Interfaces:**
- `status.json` 的现有阶段键保留。
- `validation_report.json.layer_5_extraction` 保留兼容键 `executed`、`reason`，新增明确的 `state` 与 `backend`。
- `executed` 表示实际开始尝试过抽取，不能解释为成功；成功以 `state == 'success'` 为准。
- 每次状态变更使用同一组阶段状态产生 JSON/Markdown，避免分别写死。

| 场景 | executed | state | backend | 实例格式化阶段 |
| --- | --- | --- | --- | --- |
| 抽取未开始 | false | pending | direct_llm | pending |
| 抽取进行中 | true | running | direct_llm | pending |
| 离线夹具回放 | false | skipped | null | skipped |
| 抽取成功 | true | success | direct_llm | 按证据检查结果 success/partial |
| 实际尝试后失败 | true | failed | direct_llm | skipped |

- [x] 先用 monkeypatch 替换生成和抽取函数写状态测试：离线跳过、抽取成功、抽取抛错、原句证据不匹配、成功但零实体；不触发网络或钥匙串。
- [x] 离线用例应先对旧的 `executed=True` 失败；成功用例对固定的“OntoGPT 未执行”措辞与 direct_llm 结果不一致提出断言。
- [x] 删除抽取前的成功暗示，开始/结束抽取时持久化准确状态；更新 skipped/failed 的原因。`stage_instances` 和语义准确率单独呈现，不能从“抽到了实例”推导“事实已被验证”。
- [x] `report.md` 明确区分“direct_llm 抽取已完成/失败/跳过”与“OntoGPT/SPIRES 未运行”；修改阶段说明中误称使用模板的文字，实际以统一中间模型构造抽取提示。
- [x] 页面、历史 API、`status.json`、`validation_report.json` 和 `report.md` 对同一合成任务的抽取状态一致；保留失败前的已生成本体及原始响应。
- [x] 运行聚焦测试与全套回归，单独提交。

**验收：** 离线不再称已抽取，失败不称成功，零实体成功不被伪装成异常；仍明确标注语义正确性尚未自动验收。

## 阶段三：整理前端和维护入口

### Task 5：先整理请求与偏好存储，保留任务主流程

**Files:**
- Create: `cq2linkml/cq2linkml/static/studio/api.js`
- Create: `cq2linkml/cq2linkml/static/studio/preferences.js`
- Modify: `cq2linkml/cq2linkml/static/studio/app.js`
- Modify: `cq2linkml/cq2linkml/static/studio/index.html`
- Create: `cq2linkml/tests/studio-services-check.cjs`
- Modify: `cq2linkml/tests/studio-browser-check.cjs`、`package.json`

**Interfaces:**
- 沿用现有静态脚本风格，不引入框架、打包器或状态管理依赖。
- `StudioAPI.createClient(fetchImpl)` 返回 `{ request(url, options = {}) }`，沿用当前返回 JSON 和带 `status` 的错误接口。
- `StudioPreferences.createStore(storage)` 返回 `{ load(defaults), save(prefs), rememberRun(id), lastRunId() }`。
- 偏好存储只保存现有白名单字段；页面密钥继续放在 `app.js` 的内存 `secrets` 中，不交给持久化模块。
- 两个脚本在 `app.js` 之前加载；现有静态包数据通配符已覆盖新 `.js`，仍需做 wheel 验证。

- [x] 先写 Node 独立测试：成功 JSON、非 2xx 的字符串错误、非 JSON 错误；偏好白名单、旧存储迁移、损坏 JSON、存储不可用、当前任务记忆与清除。
- [x] 使用假的 fetch/storage，不依赖 DOM；测试证明 `api_key`、`secrets`、完整任务结果不会写入持久化存储。
- [x] 迁移现有 `request` 和偏好读取/保存代码；`app.js` 使用上述模块。整理相关函数排版、职责注释和启动顺序，不同时拆迁结果渲染、设置页和轮询状态机。
- [x] 追加浏览器回归：提交一次、输入法回车不误发、重复提交拦截、刷新打开同一任务、删除后刷新不复现、连续切换任务、设置页往返、中文图谱/证据、明暗主题。
- [x] 执行 `npm test`、`npm run test:browser`；在本机另执行只读真实历史图谱检查。截图核对原有界面，没有视觉重做。
- [x] 所有检查通过后单独提交；原有任务状态机进一步模块化作为下一轮候选，避免一次拆得过细。

**验收：** 界面和 API 合同不变，新增模块可独立检查，密钥不进浏览器持久化存储，现有功能均可操作。

### Task 6：给文档和脚本标明当前职责

**Files:**
- Create: `docs/README.md`、`docs/claude-code/README.md`、`scripts/README.md`
- Modify: `README.md`、`AGENTS.md`、`docs/architecture.md`
- Modify: `scripts/run-web-ontogpt.sh`、`scripts/fix-ontogpt-webapp.sh`、`scripts/fetch-ontologies.sh`（仅文件头用途说明）
- Modify: `docs/research/2026-10-17-optimization-roadmap.md`（修正已迁移的代码链接，注明原调研日期）

- [x] 文档入口分清：当前启动与维护说明、科研路线、历史阶段指令。
- [x] 将 `docs/claude-code/` 定义为历史任务资料；索引列出阶段、主题、已知旧路径及当前替代入口。部分科研要求仍可参考，不自动将整份历史提示词作为当前执行命令。
- [x] 标明 `run-cq2linkml.sh --web` 是正式入口；另外三份脚本用于 OntoGPT/SPIRES 旧复现或维护，当前 direct_llm 工作台不需要运行。
- [x] 对会安装依赖或修改 site-packages 的旧修复脚本标清实际作用，不在本轮执行它们；保留 shebang 和脚本逻辑，不搬迁路径。
- [x] 对照真实文件检查相对链接和命令；对脚本运行 `bash -n`，不联网运行安装/补丁步骤。
- [x] 文档整理单独提交，不把历史实验数据或 `.planning/` 整体纳入仓库。

**验收：** 新会话只需阅读根 README、AGENTS、架构文档即可找到唯一入口；旧复现脚本与当前运行方式不会混淆。

## 阶段四：数据保留规则和最终验收

### Task 7：只制定保留规则，本轮不删除数据

**Files:**
- Create: `docs/results-policy.md`
- Modify: `README.md`、`docs/architecture.md`（链接到规则）

- [x] 定义分类：正式实验、代表性成功/失败案例、临时调试、可重建缓存、可恢复删除区 `.trash`。
- [x] 正式实验保留输入、原始响应、来源定位、模型/运行 manifest、报告、本体和双语显示文件。已有记录缺少的元数据如实标为未记录，不补写猜测值。
- [x] 仅说明如何由人工标记保留案例；不按“失败”“年代久”“没有实例”自动认定垃圾。
- [x] 写明 `.trash` 是可恢复删除，不设自动清空期限；缓存与虚拟环境可重建但当前不清除。
- [x] 后续如需迁移结果，要先核对恢复/历史加载路径；本轮不实现自动迁移、删除按钮或保留期脚本。
- [x] 保持结果在 Git 外，通过本机备份管理；CI 仅保留合成测试证据。

**验收：** 文件和历史任务数量不因本任务减少；现有产物内容哈希与实施前快照一致。

### Task 8：回归、差异报告和 GitHub 验收

- [x] 实施前在忽略的 `.planning/2026-10-18-maintenance/` 记录基线、关键历史文件哈希和历史列表；每个任务更新简短进度、命令、退出码、提交号及下一步。
- [x] 三个 bug 各保留修复前失败测试和修复后通过输出，避免只以测试总数判断修复完成。
- [x] 全套正式 Python、Node、拦截式浏览器和本机真实历史只读图谱回归通过；保持现有字体和暗色文字亮度。
- [x] 独立安装最终 wheel，在仓库外验证 `/studio`、静态资源和明确离线夹具；七条图书馆负例仍应报告悬空引用，不能通过修改夹具变绿。
- [x] 核对历史输入、原始模型结果、本体、翻译文件哈希及任务列表未变；API 密钥未出现在变更、日志、附件和 Git。
- [x] 审查本轮 diff；根据测试结果合入主线并普通推送；记录远程提交号和 Actions 结果。远程检查失败就修复或明确报告首个失败点，不拿本地成功代替远程成功。
- [x] 最终报告分别列出：确定性修复、维护整理、本地软件检查、GitHub 检查、保留的已知问题。没有真实 LLM 运行时明确注明，不称语义准确率提高了多少。

## 预期可看到的结果

1. GitHub 每次提交能自动检查正式软件功能，失败能定位。
2. 无依据的借款人/读者合并消失，合法跨类同名属性不再误报。
3. 页面、JSON、Markdown 对抽取是否尝试/成功/跳过说法一致。
4. 前端请求与存储可独立维护，文档明确正式入口和历史用途。
5. 实验记录完整保留，后续进入人工标注与科研评估更容易复现。

## 实施依据

- [GitHub 官方 Python CI 指南](https://docs.github.com/en/actions/tutorials/build-and-test-code/python)：安装依赖、运行测试与构建检查的基本流程。
- [Playwright 官方 CI 指南](https://playwright.dev/docs/ci)：在 runner 安装浏览器依赖并运行测试。本项目复用现有 Node 检查脚本，不机械照搬 `npx playwright test`。

## 审批与执行记录

用户已批准范围及顺序；业务修改和本地/维护分支 CI 验收已完成。实测结果见 [维护记录](../../maintenance/2026-10-18.md)，主线发布及服务状态另记本机进度。
