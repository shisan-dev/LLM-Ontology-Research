# 项目架构与维护约定

当前支持的应用为 `cq2linkml`，唯一正式图形入口为 `http://127.0.0.1:8766/studio`。

## 职责与依赖

```text
cli.py ──────────────────┐
                         ├→ pipeline.py → stages.py → generation.py → llm.py
webapp.py（请求/任务）────┘       │          extraction.py ────┘
                               ├→ merge.py / inverses.py / property_identity.py
                               ├→ export.py
                               └→ validate.py

webapp.py → studio_service.py → 历史文件 / localization.py
static/studio/ → 同源 Web API → 当前任务产物
config.py → 共享的路径、配置与凭证读取
offline.py → 显式选择的夹具回放
```

- `cli.py` 只解析命令行参数和呈现退出错误；`pipeline.run` 是 Web 与 CLI 共用的执行入口。
- `stages.py` 只生成 CQ 和 TBox 片段；`extraction.py` 处理 direct_llm 实例结果。共同的重试与逐次响应文件逻辑位于 `generation.py`。
- `schema.py` 定义模型；`property_identity.py` 决定属性导出身份。修改显示名称不应改变结构身份。
- `config.py` 集中读取路径与非敏感偏好。页面密钥只在请求及调用参数内存中传递，不临时覆盖进程环境。
- `studio_service.py` 读取、下载和可恢复删除任务；`localization.py` 保存按任务派生的中文显示信息。原始输入、本体和证据不因翻译被覆盖。
- 原来从 `cli` 导入的 `run`、`FakeLLM`、`get_api_key`、`read_prefs` 保留兼容导出；`stages` 的抽取和异常导入也保留兼容。

## 路径与安装

根 `pyproject.toml` 是依赖及包构建入口，包位于嵌套目录 `cq2linkml/cq2linkml/`。wheel 只分发正式 Python 包、静态资源及明确的离线夹具，不打包研究结果、环境或规划缓存。

| 位置 | 源码运行默认值 | 安装后的默认值 |
| --- | --- | --- |
| 任务结果 | 仓库根 `api-results/` | 启动目录 `api-results/` |
| 模型缓存 | 仓库内 `cq2linkml/.cache/` | 启动目录 `.cache/cq2linkml/` |
| 页面资源 | 包内 `static/studio/` | 安装包内相同目录 |
| 冒烟夹具 | 包内 `fixtures/library/` | 安装包内相同目录 |

可通过 `CQ2LINKML_PROJECT_ROOT` 指定工作目录，或分别通过 `CQ2LINKML_RESULTS_DIR`、`CQ2LINKML_CACHE_DIR` 指定结果及缓存目录。shell 启动器还接受 `ONTOGPT_ENV` 指向已有 Python 环境。

无用户偏好时，CLI 与 Studio 统一默认 `bit / deepseek-v4-flash`；旧 CLI 单独使用的 `deepseek-v4-flash-0910` 回退值已取消。已保存的偏好和显式模型参数优先，不会被新默认值覆盖。

安装示例、唯一启动脚本和完整工作流见根 README。Node.js 仅供可选前端检查，不参与后端构建流程；Playwright 是开发依赖，没有用户机器专属导入路径。`STUDIO_URL` 可将浏览器检查指向其他测试端口。

原 `cq2linkml/tests/library-test-data/` 已迁入包资源；历史开发文档中的旧路径仅用于说明当时的环境，当前脚本与 API 使用新位置。

## 测试边界

`python -m pytest` 默认只运行正式包的测试，避免把上游复现资料当作当前应用的测试集。`npm test` 验证统一语言解析和图身份/布局。`npm run test:browser` 通过拦截构建请求验证交互，不调用真实模型；`npm run test:graph-browser` 依赖本机已有指定历史任务，属于快照回归，不是全新安装的验收条件。

真实模型、结构检查、语义质量和 UI 检查是不同结论。科研评价计划见 [优化路线](research/2026-10-17-optimization-roadmap.md)。

## 保留的研究基线

`api-ontology/` 保留旧名称抽取/二阶段生成及其测试，`automatic-KG-creation-with-LLM/` 保留上游原始复现资料；`cloud-reproduction/` 是历史计算环境资料。它们没有被改名或混入正式包。

重构开始时，`python -m pytest api-ontology` 为 20 passed、3 failed。原有失败为：

- `test_run.py::ValidationTests::test_fenced_response`
- `test_second_stage.py::SecondStageTests::test_prompt_preserves_author_template`
- `test_second_stage.py::SecondStageTests::test_xml_and_turtle_and_no_inferred_reverse`

原因涉及旧基线的标签规范化与断言预期；本轮保留源码和断言，不将这些失败伪装为已修复。

确定性维护已停止默认领域同义合并、按属性身份消除跨类同名误报，并同步实际抽取状态。拼写候选只记录，不自动改名。本体与实例语义对齐、CQ 答案验收、层级与限制公理仍待科研实现和评价。

## 数据与变更管理

运行数据、用户环境、缓存和 `.planning/` 继续忽略；有价值的维护结论整理进 `docs/`。清理的源码备份可通过 Git 历史找回。不得把 `.planning/`、环境、密钥或 `api-results/` 整体加入提交。

## 自动检查

`.github/workflows/checks.yml` 在 Ubuntu / Python 3.12 / Node.js 22 下检查正式包、独立安装的 wheel 和拦截请求的浏览器交互。浏览器服务使用临时目录和 18766 端口；只保留合成测试日志与截图 7 天，不读取模型密钥或个人实验数据。`test:graph-browser` 仍是本机真实历史只读检查。

前端 `api.js` 负责 JSON 请求与错误，`preferences.js` 只保存白名单偏好和当前任务编号；密钥仍留在页面内存。`app.js` 保留任务流程和视图，`language.js`/`graph.js`/`settings.js` 继续负责各自功能。

历史文档和脚本用途见 [文档入口](README.md)与[脚本索引](../scripts/README.md)；数据保留见[结果规则](results-policy.md)。本轮没有自动清理个人实验或环境。
