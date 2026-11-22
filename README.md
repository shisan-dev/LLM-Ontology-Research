# LLM Ontology Research (Archived Baseline Repository)

> **仓库归档说明（2026-11-22）**：本仓库已于标签 `archive-2026-11-22` 完成阶段归档。旧代码基线（`cq2linkml/`、`api-ontology/`、`automatic-KG-creation-with-LLM/`、`cloud-reproduction/`）已统一移至 [`archive/`](archive/README.md)，原始实验结果与证据（`api-results/`、`本体构建/`、`reports/`、`docs/`）完整保留未删除。
>
> 最新主线 **Palantir 风格三层可执行本体与智能体（OntologyAgent）** 已独立拆分至新仓库：
> - 本地目录：`/Users/a1/coding/ontology-agent-palantir`
> - GitHub：https://github.com/shisan-dev/ontology-agent-palantir

从自定义文本生成带证据的能力问题（CQ）、本体结构与实例关系，并导出 LinkML 和 OWL/Turtle。

**唯一图形工作台：[http://127.0.0.1:8766/studio#new](http://127.0.0.1:8766/studio#new)**

## 启动

在 macOS 上双击项目根目录的 **打开本体工作台.command**。也可在项目根运行：

```bash
bash scripts/run-cq2linkml.sh --web
```

已启动时复用现有服务。访问根地址 `/` 会跳转到 `/studio#new`；历史任务仍使用 `/studio#task/<run_id>`。不需要启动其他端口。

启动脚本默认使用已有的 `ontogpt` conda 环境：

```text
/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt
```

其他位置可用 `ONTOGPT_ENV=/你的环境目录` 覆盖。

新环境可以从项目根目录安装（Python 3.12 或以上）：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
cq2linkml-studio
```

核心依赖和可选依赖由根 `pyproject.toml` 管理。只运行应用可安装 `'.[validation]'`；`dev` 额外包含测试工具。CLI 入口为 `cq2linkml <输入文件>`，也兼容 `python -m cq2linkml <输入文件>`。应用运行不需要 Node.js 或 OntoGPT/SPIRES。

模型密钥在本机页面临时输入，或使用已有环境变量/钥匙串渠道；不要写入代码、Git 或浏览器持久化存储。

## 当前工作流

```text
文本 → 段落证据 → CQ → 独立本体片段 → 合并与校验
                              ↓
                  LinkML / OWL 文件 + 直接 LLM 实例抽取
                              ↓
                    关系图、表格、证据与下载
```

结果保存在 `api-results/<任务目录>/`，不提交到 Git。历史删除移入 `api-results/.trash/`，不清除其他任务。

## 代码位置

| 目录 | 职责 |
| --- | --- |
| `cq2linkml/cq2linkml/static/studio/` | 唯一正式前端：界面、设置、关系图 |
| `cq2linkml/cq2linkml/webapp.py` | FastAPI 服务与构建接口 |
| `cq2linkml/cq2linkml/studio_service.py` | 历史、结果、下载和字体 |
| `cq2linkml/cq2linkml/cli.py` | 命令行参数与兼容入口 |
| `cq2linkml/cq2linkml/pipeline.py` | CLI 与 Web 共用的流水线调度 |
| `cq2linkml/cq2linkml/config.py` | 运行路径、非敏感配置与凭证读取 |
| `cq2linkml/cq2linkml/stages.py` / `extraction.py` | CQ、本体片段生成 / 实例抽取 |
| `cq2linkml/cq2linkml/generation.py` / `offline.py` | 有界重试 / 显式离线响应回放 |
| `cq2linkml/cq2linkml/fixtures/library/` | 随安装包提供的图书馆冒烟数据 |
| `cq2linkml/cq2linkml/` 其余模块 | 模型调用、合并、证据、导出与校验 |
| `api-ontology/` | 保留的旧基线算法、研究 API 辅助函数及测试；不再提供独立前端 |
| `automatic-KG-creation-with-LLM/` | 原始研究基线 |
| `docs/claude-code/` | 按日期保存的开发任务文档，历史步骤不代表当前入口 |

旧设计 Demo、旧版内联工作台及过期的外层 `cq2linkml/webapp.py` 已移除。旧基线启动快捷方式也指向唯一工作台。

## 验证

在项目根目录运行（可按本机环境位置替换 Python 路径）：

```bash
python -m pytest
bash scripts/run-cq2linkml.sh --smoke
```

离线冒烟使用固定图书馆夹具，不调用模型，不能代表自定义文本的真实效果。真实结果质量仍需核对证据、结构及领域语义。

可选的浏览器开发检查使用 Node.js：`npm ci`、`npx playwright install chromium`，然后运行 `npm test`（请求/偏好存储、语言与图数据检查）或 `npm run test:browser`（需已启动 Studio；构建请求使用测试拦截）。已有 Chrome 时可设置 `STUDIO_BROWSER_CHANNEL=chrome`。旧基线测试使用单独命令 `python -m pytest api-ontology`，其已知失败和架构边界见 [架构说明](docs/architecture.md)。

构建结果右上角支持「中文 / 英文」切换，本体名称与定义、实例属性、关系图及图例使用同一套按任务保存的显示名称。中文为默认模式；旧任务若缺少中文，会显示「补齐中文」入口，使用当前模型补译并保存，日后查看或切换无需再次调用模型。编号、原文证据和导出的本体标识保留原值。

OWL/RDF/XML 导出已有实现，但旧历史任务可能缺少 `.owl` 产物；任意自定义 API 构建仍有未接通部分。

源码运行继续使用本仓库的历史与缓存位置；wheel 安装后默认把结果写入启动目录的 `api-results/`，不写入 `site-packages`。需要自定义时使用 `CQ2LINKML_PROJECT_ROOT`、`CQ2LINKML_RESULTS_DIR` 和 `CQ2LINKML_CACHE_DIR`，详情见 [架构说明](docs/architecture.md)。

GitHub Actions 在 push、PR 和手动触发时检查正式 Python 测试、Node 检查、独立浏览器交互和 wheel 安装。CI 不调用真实模型，也不依赖本机历史；通过仅表示软件回归检查通过，不代表本体语义准确率。

维护入口：[文档索引](docs/README.md)、[脚本用途](scripts/README.md)、[实验结果保留规则](docs/results-policy.md)。历史提示词用于追溯，不能替代当前源码与测试。

## 实验与汇报归档（2026-10-24）

本阶段标记为 **`2026-10-24-baseline-v1`：已完成实验与材料的本地归档基线**。旧报告、PPT、原始响应和失败记录保留，后续研究另建版本。

- [材料与版本总索引](reports/group-meeting/README.md)：6个正式实验节点（E01—E06）与E07保守合并开发对照、试跑及原因审计、科研节点（R01—R05）的执行状态，以及最新42页Word、现有67页PPT、数据表和原始证据入口。
- [最新CQ4OE对照说明](reports/group-meeting/2026-10-24-CQ4OE原版A对照/README.md)：原版A领域适配版与新架构的比较、指标边界及局限。
- [下一阶段科研方案](docs/research/2026-10-24-coverage-and-repair-roadmap.md)：以CQ需求覆盖检查与局部补全为研究主线；[独立实验E06](本体构建/全局规划消融实验/README.md)已完成全量E06和保守合并E07，原样/统一标签、失败、成本与开发结果均已归档。

当前结果未证明新架构整体F1优于原版A；67页PPT尚未加入最新CQ4OE原版A对照，补充结果见34页Word第29页起。归档清单记录文件SHA256，不代表已经提交Git或完成异地备份。
