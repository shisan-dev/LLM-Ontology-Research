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

其他位置可用 `ONTOGPT_ENV=/你的环境目录` 覆盖。该环境需有 FastAPI、Uvicorn、Pydantic 2、RDFLib、PyYAML；完整验证还使用 LinkML Runtime。当前依赖以该已有环境为准，根 `pyproject.toml` 尚不是完整的环境安装清单。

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
| `cq2linkml/cq2linkml/cli.py` | 构建流水线调度 |
| `cq2linkml/cq2linkml/` 其余模块 | 模型调用、合并、证据、导出与校验 |
| `api-ontology/` | 保留的旧基线算法、研究 API 辅助函数及测试；不再提供独立前端 |
| `automatic-KG-creation-with-LLM/` | 原始研究基线 |
| `docs/claude-code/` | 按日期保存的开发任务文档，历史步骤不代表当前入口 |

旧设计 Demo、旧版内联工作台及过期的外层 `cq2linkml/webapp.py` 已移除。旧基线启动快捷方式也指向唯一工作台。

## 验证

在项目根目录运行（可按本机环境位置替换 Python 路径）：

```bash
PYTHONPATH="$PWD/cq2linkml" /opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python -m pytest cq2linkml/tests -q
bash scripts/run-cq2linkml.sh --smoke
```

离线冒烟使用固定图书馆夹具，不调用模型，不能代表自定义文本的真实效果。真实结果质量仍需核对证据、结构及领域语义。

构建结果右上角支持「中文 / 英文」切换，本体名称与定义、实例属性、关系图及图例使用同一套按任务保存的显示名称。中文为默认模式；旧任务若缺少中文，会显示「补齐中文」入口，使用当前模型补译并保存，日后查看或切换无需再次调用模型。编号、原文证据和导出的本体标识保留原值。

OWL/RDF/XML 导出已有实现，但旧历史任务可能缺少 `.owl` 产物；任意自定义 API 构建仍有未接通部分。
