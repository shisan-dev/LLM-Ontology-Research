# LLM Ontology Research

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

## E08 需求覆盖优化记录（2026-10-25）

已完成六领域首轮双模型对照、相关173项检查与审查。原样评分未通过扩大门槛；统一预测英文ID显示后发现千问一般补全的改进信号，仍为事后开发诊断。保留全部负结果、失败分母及消耗记录。详见[实验README](本体构建/覆盖优化实验/README.md)与[结论及下一步](本体构建/覆盖优化实验/结论与下一步.md)。研究分支 `codex/ontology-coverage-v2`，正式默认流程保持不变。

## E09 外部本体框架小试（2026-10-26）

已完成Ontogenia/Memoryless作者提示适配、原版A与当前方案的小规模对照；沿用CQ4OE旧固定版本wine、awo，两Flash各一轮。原始及解析兼容恢复结果分别保留，没有自动扩大。详见[实验README](本体构建/外部框架对照实验/README.md)、[结果与边界](本体构建/外部框架对照实验/结论与下一步.md)、[更多仓库调研](本体构建/外部框架对照实验/仓库调研.md)。

## E10 三方复验与漏类诊断（2026-10-26）

用户授权继续推进。固定原版A、最初逐CQ研究适配、当前需求+一般补全三方，同两领域、两Flash、两个新重复；保留原样与预测ID显示视图、所有失败和消耗，不切换正式默认。首先核实E09高分受两领域范围影响，不能把六领域56.91%直接与两领域77.44%当作代码增益。进度及可验证产物见[实验README](本体构建/三方复验与漏类诊断/README.md)。

E10已完成24状态（23成功），90次生成/210843tokens、5次嵌入/761tokens；168项相关检查通过。相同两领域两轮ID视图：当前类F1 DeepSeek84.55%、千问73.81%，高于本轮A78.57%/66.31%；千问属性F1仍低于A，DeepSeek原样标签问题保留。完整分母、双方成功子集和版本解释均落盘，不推断六领域泛化提升。

## E11 Coverage V2 正式对照（2026-10-26）

完成32状态（30成功、2失败），统一英文ID、失败计零：类F1 DeepSeek E10为82.74%、V2为62.05%；千问E10为76.05%、V2为57.38%；属性F1也下降。两次失败均为生成格式/解析/草稿一致性错误，不是网络超时。成功子集类F1接近持平（DeepSeek 82.74%对82.74%，千问76.51%对76.05%），总差距主要来自两个失败计零；但个别成功单元确有退化，不能挑分。原样标签与ID视图并列，DeepSeek E10原样为零是缺少`label_en`的标签契约问题，不是能力提升。

正式实验共738,064 tokens（生成111次/736,953，嵌入8次/1,111），未知用量0；V2消耗354,668 tokens，是E10的2.69倍。已证实原因包括规划把`eats`当类后补丁新增无用的`Eats`类、部分层级类与属性值混淆、domain-scoped属性导出ID压低ID视图的属性名称匹配。保留负结果，不扩大实验、不删除失败、不合并`main`、不切换Studio默认策略。

详见[结果报告](本体构建/CoverageV2完整对照实验/results/formal-v1/结果报告.md)、[CSV/JSON索引](本体构建/CoverageV2完整对照实验/results/formal-v1/index.json)与[实验README](本体构建/CoverageV2完整对照实验/README.md)。provenance修复在独立分支`codex/coverage-v2-provenance-fix`，原始结果未改，离线导出ID与RDF图同构，211项Python测试通过。
