# 旧基线研究代码

本目录保留原有 A 链路的算法、同名单对照、模型/配置辅助函数和测试，不再提供独立图形界面。

唯一工作台：**http://127.0.0.1:8766/studio#new**。
启动方法见项目根 [README](../README.md)。本目录的 `打开本体工作台.command` 也转到同一入口，不启动第二套工作台。

## 命令行基线

在项目根使用已有 `ontology-llm` 环境：

```bash
conda run --no-capture-output -n ontology-llm python api-ontology/run.py
conda run --no-capture-output -n ontology-llm python api-ontology/run.py --text-file "api-ontology/示例文本.txt"
```

无文本参数时使用原始 28 条 CQ；文本模式使用通用提取提示词。每次结果保存到独立的 `api-results/<运行编号>/`，原始输入和模型响应一并保留。

密钥仅使用本机隐藏输入、环境或钥匙串渠道；不要放到命令行参数、源码或 Git 中。该基线不能替代正式 Studio 的实例抽取流程。

## 保留的研究模块

- `run.py`：旧提取流程与原始规则生成器的调用。
- `second_stage.py`：基于同一份名称清单的第二阶段提示词、RDF 解析与对照检查。
- `web_server.py`：保留供基线对照使用的研究 API 函数；其根路径只重定向到正式 Studio，不再读取 HTML 页面。
- `profile_store.py`：已有平台与本机配置辅助函数。
- `validation/`：历史离线夹具；不能冒充真实模型生成。

旧规则生成器的 self-inverse 等已知局限保留用于研究对照。RDF 可解析不等于语义或逻辑一致性正确。

## 离线测试

```bash
PYTHONPATH="$PWD/api-ontology" /opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python -m pytest api-ontology -q
```

这些测试使用临时目录和模拟 API 响应，不使用用户密钥调用模型。

截至 2026-10-17，旧基线有 3 项既有测试失败，涉及名称归一化与第二阶段提示词的预期不一致；在入口清理前的干净 Git 版本中也可复现。本次未改动这些算法或放宽断言。正式 Studio 的测试位于 `cq2linkml/tests/`。
