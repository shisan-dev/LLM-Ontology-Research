# 北理工 MaaS API 本体构建

历史说明：初始版本准备时尚未调用API；现已有用户运行的历史结果，以下早期验证说明不代表当前运行状态。默认地址 https://maas.bit.edu.cn/v1，模型 deepseek-v4-flash-0910；地址依据GPUStack官方文档 https://docs.gpustack.ai/2.0/user-guide/openai-compatible-apis/ ，平台实际连通性与模型授权仍需验证。

请本人撤销曾在聊天中发送的密钥，新建后仅在本机隐藏输入提示处输入。

在Mac终端运行：

```bash
cd /Users/a1/LLM-Ontology-Research
conda run --no-capture-output -n ontology-llm python api-ontology/run.py
```

也可双击 `启动本体构建.command`。不会把密钥保存到源码、文件或shell历史。不要把Key作为命令行参数。

读取原项目28条CQs和Prompt，调用API，检查完整回答，调用原create_ontology.py函数。每次运行使用独立目录 api-results/时间戳/，不会覆盖原仓库。
输出：prompt.txt、manifest.json、response.json、raw-response.txt、concept_relation_data_inverse.txt、DeepSeek_API/Ontology/dlprov.ttl、validation.json。

这一步是本体初始构建，不是增量维护系统。保留作者的self-inverse问题，不修正、不把RDF语法检查当成逻辑一致性验证。
截断、缺字段、无法解析时停止并保留已有响应，不能把错误结果当成成功。

如HTTP401/403，检查密钥/权限；404检查平台的实际API地址和授权模型名；429检查配额。连接问题检查校园网或VPN，勿关闭TLS验证。没有自动重试，以避免重复消耗。

本地验证：4项响应检查测试通过；合成fixture到RDFLib输出13个三元组、2个类，保留并报告self-inverse。validation/offline-fixture不是大模型真实生成结果。当前没有使用聊天中的密钥。

网络修复（2026-09-23）：检测到本机代理导致SSLEOFError，而直连/v1/models返回401。此入口已针对固定MaaS地址禁用环境/系统代理，保留TLS验证及禁止重定向；不修改系统设置。

## 输入自己的文本

将资料保存为UTF-8纯文本TXT，运行：

```bash
python api-ontology/run.py --text-file "api-ontology/示例文本.txt"
```

可替换为任何TXT路径（带空格的路径加引号）。不指定参数仍跑原28条CQs。文本模式用新的通用提取Prompt，不限制深度学习领域；沿用原序列化函数，命名空间仍为dlprov，不代表通用领域本体已完成设计。保存input.txt、prompt.txt和原始回答方便核对。此入口只做初步概念和属性提取，不提取具体实例，也尚未建立domain/range或增量维护。空属性列表不会生成空名称IRI。

## 可视化工作台

双击 `打开本体工作台.command`，会启动本机服务并打开 http://127.0.0.1:8765 。保持启动窗口打开即可使用，关闭服务后需重新双击启动。

页面支持粘贴文本、UTF-8 TXT导入、填入示例、选择模型、API Key隐藏输入、生成等待状态、错误提示、分类浏览/搜索、原始回答/TTL/输入原文切换、历史记录和结果下载。历史来自原有api-results目录；密钥不会保存到历史、浏览器存储或文件。提交后密钥输入框清空，重试需重新输入。

生成时不要刷新或关闭页面；即使断开页面，平台请求也可能已经执行。服务不自动重试。模型选择仍受密钥授权限制。当前只做概念与属性分类，不编造图谱连线，原self-inverse问题明确显示。维护、修复、增量更新尚未实现。

服务只监听127.0.0.1，校验Host与Origin，不设置公共访问。无需新增Python依赖，沿用ontology-llm环境。原作者文件不修改。

验证：10项单元/集成测试通过（API响应使用mock，无收费调用）；浏览器实际验证示例填入、历史加载、搜索、TTL切换和错误提示，检查桌面/窄屏布局。真实API密钥仍由用户本人在网页输入，未以用户密钥再发起付费推理。


## 2026-09-24：作者第二阶段本体生成对比

选择已有历史记录，点击 **用同一名单生成对比版（1 次 API 调用）**。
该按钮不会重新提取概念，不改原 TTL，而是将当前已保存的四份名单和 PROV-O 类/属性列表填入作者原始
`Ontology_creation_with_data_props.txt`，通过当前模型 API 再调用一次。

使用步骤：
1. 重新启动工作台服务（已打开的旧服务不会自动加载后端更新）。
2. 个人中心配置有效密钥，只在本机输入。曾发到聊天里的密钥应先撤销并更换。
3. 选择“研究人员开展深度学习实验…”这条16类历史记录。
4. 点击对比按钮，等候一次模型调用完成；不自动重试。
5. 查看两版类/属性计数、自指逆属性、domain/range覆盖、实际逆属性配对、遗漏与新增声明。
6. 下载对比 TTL、原始回答、提示词和报告。检查指标不代表语义已验证。

新结果保存在 `api-results/<原运行编号>/comparisons/<对比编号>/`：
- `concept_relation_data_inverse.txt`：同一份名单快照。
- `prompt.txt` / `manifest.json`：实际提示词、模型、原模板/参考本体/基线hash和适配说明。
- `response.json` / `raw-response.txt`：API响应与原始正文（截断也保留）。
- `candidate.ttl`：仅模型结果可解析且有OWL类时产生；接受RDF/XML或Turtle，统一导出Turtle。
- `report.json`：原版与模型版的结构检查，失败时记录原因；不覆盖原结果。

原作者模板限定“深度学习溯源”，示例含 `##Model`，均保留而不暗改；报告检测双井号IRI。
原作者第二阶段不接收原始资料，因此当前检查不能证明模型新增内容有原文依据。
参考类/属性列表排序是为可重复性增加的适配；没有导入CUDA模型代码。
拒绝模型输出中的DTD/实体声明；不加载owl:imports，不执行推理器。
外部端点是否有效和逆属性语义仍需人工核对。新增声明包括参考本体复用，不能全部当成幻觉。
旧四行结果、规则生成器与历史TTL保持原样。

本次验证：19项离线测试通过，API用合成响应模拟，无真实付费调用；浏览器检查了历史加载和新增入口。
真实二次模型输出、质量与成本尚待使用本人配置的新密钥验证。

## DeepSeek 官方接口（2026-09-24）

网页个人中心可选择北理工 MaaS 或 DeepSeek 官方；后者使用 https://api.deepseek.com/chat/completions。
模型列表根据官方文档 https://api-docs.deepseek.com/zh-cn/ 核对。切换平台必须重新填写对应密钥，后端按保存的平台选择地址，即使两平台模型同名也不混用。
当前只保存一个平台的凭据，切换会替换；不自动迁移未知来源旧密钥。命令行 run.py 的原入口仍限定学校平台，官方接口请使用网页。
验证：22项测试通过；不带密钥的官方 /models 请求返回401，证明DNS/TLS/HTTP连通，不代表账户认证或生成已成功。真实调用需用户在本机输入密钥。
