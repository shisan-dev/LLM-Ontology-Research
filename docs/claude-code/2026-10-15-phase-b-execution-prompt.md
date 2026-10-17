# Phase B：直接修复 T1，不重复提交纯分析报告

项目：/Users/a1/LLM-Ontology-Research。
Phase A 的主要行为已经由 Codex 在本机复跑确认：pytest 5 passed（另有 4 个返回值警告），七条夹具退出码 0、partial，2 项预期悬空引用错误。不要重新实施 Phase A。

本轮交付是修复 T1 逆关系配对与对应验证，并提供反例测试。不要只分析已经记录的缺陷后停止。

先确认本机解释器 `/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python`，阅读适用 AGENTS.md、当前源码和已有审计的 T1 部分。保留他人修改，在独立工作目录保存本次备份、测试记录和产物。不重写整个 merge.py，不安装依赖，不改客户端配置。

## 先纠正现有测试问题

- tests/test_build_linkml_regression.py 的 test_assemble_entrypoint 中，BorrowingRecord.reader 的 inverse_range 写成了 Reader。按 prompts.py 中“逆属性指向的类”的定义，该正例应为 BorrowingRecord。修正该正例，同时将错误端点声明独立保留为负例，断言它被报告而不是接受。
- 上述集成测试定义在 __main__ 测试运行器及 sys.exit 之后；直接执行脚本会漏跑该测试。统一使用 pytest 并移除过时运行器，或将运行器移至所有测试定义之后。
- 移除测试函数 return True，消除 pytest 返回值警告，不改变实质断言。
- build_linkml 文档串仍声称输出 constraints comments，实际未实现；修正文档，不借此扩展 T2。

## T1 必测行为

先添加可复现的失败测试，再改算法与 validate_consistency：
1. 正常的 A.forward→B / B.back→A，明确逆关系声明，可双向配对。
2. A.forward→B / B.back→C，错误 inverse_range 声明：不接受错误配对，保留 unresolved。
3. 多个未消歧的反向候选：保留候选与歧义，不选第一个。
4. A.peers→A 但无明确对称语义依据：不凭端点相同设为自逆。证据不足时保留待确认。
5. 不同类的同名属性：用 (domain, property_id) 定位，不能后写覆盖或误配。
6. 属性已被配对又收到不兼容声明：保留冲突，不静默覆盖；交换输入顺序不改变实质结论。

索引应保留所有候选，完成端点、身份、自逆和既有配对检查后再写入结果。错误声明的来源、证据引用与原因应可追溯。对 valid / invalid 混合声明明确处理策略：错误声明不能因另一条正例配对成功就消失。

为验证器单独构造错误的 IntermediateModel，不只测试合并函数自产的结果，确保验证器能发现不互换的端点和不一致配对。

不要只在内部用复合键而忽略输出：检查 LinkML、OWL 和 schema_mapping 中同名属性的身份是否仍碰撞。如确有直接阻碍 T1 正确导出的覆盖问题，只做必要的身份映射修正并添加回归，记录兼容影响；不要扩展其他 T2/T3 行为。

## 验收与停止条件

- 运行新增 T1 测试和既有 pytest 回归，保存修复前后结果。
- 用上述本机解释器在 cq2linkml 包根目录运行七条夹具离线流程，输出到新的独立目录，不覆盖 Phase A。
- 核对正例逆关系在中间模型、LinkML、OWL 中保持一致；错误或歧义候选不被导出为已确认逆关系。
- 保留 cq_007 负例，partial 可以是正确结果；报告实际问题项，不硬凑数量、不改负例来获得 success。
- 不推进 T2/T3、真实抽取或文件清理。

普通实现选择自主完成，不在分析完成后等待确认。同一阻断尝试三次仍失败时记录证据并停止。若会话或上下文预算迫使停止，保存已完成改动、失败测试、未完成步骤并明确停止原因；不要只写“留待后续”。

最终报告：修改文件、修复前后测试结果、实际命令与退出码、产物绝对路径、未修问题，以及本轮停止的确切原因。
