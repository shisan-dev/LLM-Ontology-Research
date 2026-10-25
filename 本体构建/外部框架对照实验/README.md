# E09：外部本体生成方法小试

日期：2026-10-26。分支：`codex/ontology-external-baselines`；启动前提交：`22aa5db1`。状态：协议已冻结，正在真实调用；尚无完整评分结论。

数据：之前固定版本CQ4OE（ded082853bf4e8d0a84070063c67c9f156654594），wine 5 CQ、awo 7 CQ，DeepSeek v4.1 Flash 1017与Qwen 3.8 Flash（千问），各一轮。五方法共20份最终状态，失败保留计零；先小试，不自动扩大。

方法：新鲜运行的原版A领域适配、需求清单+一般补全、作者Memoryless CQbyCQ提示、Ontogenia作者提示不带模式、带八个作者ODP模式。

复现边界：2025仓库主要提供README提示模板，本轮以2024作者程序文件作为procedure和patterns的固定来源；保留作者模板、逐CQ独立/携带前次完整本体的区别，API/模型/token上限按本轮固定适配。标记“作者提示适配”，不宣称完整原论文精确复现。模式组含额外野生动物知识，不能把收益全归于架构。源码通过GitHub连接器按commit下载；git克隆失败，不冒充克隆成功。

评分：沿用E08作者函数+固定Qwen1024维嵌入，报告类/属性P、R、F1；原样与预测英文ID标签两列都保留，参考标签不变。不是默认排行榜配置，不等于事实准确率或完整CQ可回答率。

输出：本地outputs保存每次原始提示、响应、usage、RDF和失败；完成后results保存汇总、每领域分数和消耗，README留节点。正式Studio和默认流程不改。

更多候选：[仓库调研](仓库调研.md)。计划与过程：[task_plan](task_plan.md)、[findings](findings.md)、[progress](progress.md)。预先协议：[protocol.json](protocol.json)；作者源码来源：[source-manifest.json](source-manifest.json)。

运行环境复用原版A的`.venv/bin/python`；凭证只在Node内存中注入队列，不放在文件、命令行参数或环境变量。入口：`external.py run`；完成后`evaluate.py collect`→真实嵌入补齐→`evaluate.py score`→`evaluate.py report`。
