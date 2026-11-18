# OntologyAgent（Palantir 风格三层可执行本体与智能体）

本项目是一个完全独立的 **Palantir Foundry Ontology 风格三层可执行本体构建、运行时治理与智能体闭环系统**，不包含任何旧版静态知识图谱历史包袱。

## 核心架构（6 个核心模块）

```text
ontology_agent/
├── pyproject.toml                  # 独立包配置（仅依赖 pydantic / fastapi / uvicorn / mcp）
├── README.md
├── ontology_agent/
│   ├── schema.py                   # 1. 核心三层 IR (Pydantic v2) + 类型系统 + 声明式条件 DSL + 引用校验 + JSON 读写
│   ├── runtime.py                  # 2. 运行态与治理：SQLite ObjectStore + 链式多跳 Query + 零 eval 规则求值 + ActionExecutor + 哈希链审计
│   ├── llm.py                      # 3. 模型与凭证层：阿里云百炼 (DashScope) / 北理 MaaS / DeepSeek 客户端 + 内存凭证 + FakeLLM 离线回放
│   ├── builder.py                  # 4. 构建态与评测：段落切分 + V2.0 四步管线（CQ/Plan/Generate/单调Repair/Mapper）+ 金标评测
│   ├── agent.py                    # 5. 智能体与 MCP：共享 OntologyToolkit + 官方 FastMCP Server + 多步工具调用 OntologyAgent
│   ├── app.py                      # 6. 工作台与 CLI：FastAPI 可视化工作台（8776 端口）+ 命令行工具
│   ├── benchmarks/                 # 双领域金标基准（trade_orders 贸易订单 / energy_maintenance 新能源运维）
│   └── static/workbench/           # 半透明毛玻璃风格工作台前端（index.html / style.css / app.js）
└── tests/                          # 4 个分层测试套件（共 88 条用例）
    ├── test_schema.py
    ├── test_runtime.py
    ├── test_builder.py
    └── test_agent_and_app.py
```

## 快速启动

### 1. 启动可视化工作台（端口 8776）

在本目录（`ontology_agent/`）下直接运行：

```sh
python -m ontology_agent.app
# 或安装后运行：
pip install -e ".[dev]" --no-build-isolation
ontology-workbench
```

浏览器打开 `http://127.0.0.1:8776/workbench`，即可体验：
- **关系图** 与 **右侧原文证据检查器**
- **对象浏览**（切换不同角色实时查看 `PII` / `FINANCIAL` 等受限字段自动脱敏，以及多跳关系导航）
- **动作试跑台**（自动生成参数表单、Dry-Run 预检条件解释树、事务执行与人工审批提议）
- **AI Agent 闭环**（基于阿里云百炼 `deepseek-v4.1-flash` 自动调用本体工具完成任务）
- **文档构建新本体**（支持离线夹具回放与真实大模型构建；阿里云自动读取环境变量 `DASHSCOPE_API_KEY`）

### 2. 命令行（CLI）

```sh
# 校验 ontology.json
python -m ontology_agent validate ontology_agent/benchmarks/trade_orders/ontology.json

# 回放双领域 Action 测试用例
python -m ontology_agent run-cases \
  --ontology ontology_agent/benchmarks/trade_orders/ontology.json \
  --cases ontology_agent/benchmarks/trade_orders/cases.json

# 从业务文档构建三层本体（离线夹具或真实模型）
python -m ontology_agent build \
  --input ontology_agent/benchmarks/trade_orders/document.md \
  --output /tmp/trade-build \
  --offline ontology_agent/benchmarks/trade_orders/fake_responses

# 启动标准 stdio MCP Server 供外部 Agent 接入
python -m ontology_agent mcp \
  --ontology ontology_agent/benchmarks/trade_orders/ontology.json \
  --seed ontology_agent/benchmarks/trade_orders/cases.json \
  --actor-id E-SR1 --roles sales-rep
```

### 3. 运行测试

```sh
pytest -v
```
