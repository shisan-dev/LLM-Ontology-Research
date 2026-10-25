# 复现发现

- 2025 Onto-Generation 在 PromptingTechniques/README.md 公布作者提示模板和逐步程序，没有独立运行脚本；压缩包为数据模块。本轮标注“作者提示适配”，不声称逐字复现全部论文设置。
- 2024 Ontogenia 仓库提供脚本、procedure.txt 和 patterns.csv，须另行固定版本。
- CQ4OE旧固定版本：wine 5 CQ、awo 7 CQ，共12 CQ，跨两模型。
- NeOn-GPT 配置含人工关键词、目标规模、few-shot及自动生成CQ，适配CQ4OE不能引入参考答案。
- GrOIL 输入是文档/UDH图；仅CQ无法公平直接运行完整系统。
- GitHub git克隆出现HTTP2错误和连接超时；raw源码请求也超时，改试GitHub contents API（固定commit）下载，不修改全局代理。
- 额外候选：OLLM（NeurIPS2024，分类层次骨架）；FrODO（CQ→OWL，依赖FRED）；OntoGen（科学文献→taxonomy）；CurateGPT/DRAGON-AI（词条补全）。
- 既有实验回归9 passed；不自动安装环境。所有后续Python命令固定使用原版A .venv/bin/python，避免shell解析差异。

最终观察：Memoryless作者提示明确要求说明，初版解析器因此误判Qwen；在未见F1前固定独立兼容协议，原始失败不改。带模式额外知识成本高，本轮未取得更好术语F1。DeepSeek高召回候选精度低，后续可研究有证据的候选筛选，但当前未验证。
