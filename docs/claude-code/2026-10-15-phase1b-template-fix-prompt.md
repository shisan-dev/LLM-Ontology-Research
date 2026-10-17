# 第一阶段补验收：模板忠实导出与入口回归

项目：`/Users/a1/LLM-Ontology-Research`。只完成本文件任务，完成后停止；不进入 T1 配对算法、T2 证据裁决、T3 归一化或真实模型调用。

## 环境与读取边界

先输出实际操作系统、工作目录、解释器路径和版本。预期使用本机已有 `/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python`。上一轮仍在 Linux `/sessions` VM 并临时安装依赖；这次若仍无法访问本机解释器，请停止运行与修改，明确报告环境阻断，等待切换到本地终端 Claude Code。不得自行安装依赖或使用 --break-system-packages。

阅读适用 AGENTS.md，以及 `docs/claude-code/2026-10-15-phase1-followup-review.md`。按需读取 merge.py 的 build_linkml / assemble、validate.py 的 validate_template、相关模型与现有测试。先核对当前文件，避免覆盖其他人的修改；修改前保存本次涉及文件的可恢复副本。不要反复读取全库和历史聊天。

## 三项修正

1. **保留已有逆关系。** 在 build_linkml 中将中间模型对象属性的非空 inverse_of 映射到 LinkML 属性的 `inverse` 字段，不输出 `inverse_of`。本机已验证 SlotDefinition 与 attributes 支持 inverse；以当前安装库再次验证。不修改 fragments_to_intermediate 的配对算法。正例 reader 与 borrowings 的模板应双向保留 inverse，与中间模型和 OWL 对应。
2. **不凭空补类。** 移除对缺失 range / datatype 自动生成桩类的逻辑。对于无证据的 NonExistentClass，保留原始 range 和待确认信息，不加入 classes，不降级 string，不改夹具。validate_template 必须覆盖实际生成的 attributes 的 range 检查，保留已有 slots 检查，识别已定义类与合法 LinkML 类型。悬空引用应明确报告，而不是为了模板通过改变语义。该变化导致负例多一项模板错误是正常结果。
3. **测试真实入口。** 更新现有回归测试，使用最小 TBoxFragment 和临时目录调用真实 assemble，验证模板及中间模型等实际文件。保留有用测试，删除或改正“必须生成 stub 类”的错误断言。至少覆盖：正常生成与 Document 根类；已知双向逆关系完整保留且 SchemaView 可读；缺失 range 不补类且模板验证报告问题。可以保留直接测试 build_linkml 的单测，但不能替代 assemble 集成测试。先记录当前失败，再验证修复后的同一断言。

不要通过修改负例输入、删验收步骤、弱化断言或自动生成新实体来让测试通过。修正文档串和报告中不属实的功能声明，例如当前并未输出 constraints comments；本轮不因此扩展约束导出功能。工程默认 multivalued 不作为原文基数结论。

## 验收与交付

运行回归测试，并在 cq2linkml 包根目录使用本机解释器运行：

```text
python -B -u -m cq2linkml tests/library-test-data/input.txt --n-cqs 7 --output <本次新建独立目录> --offline-response tests/library-test-data/fake-responses
```

将 python 换成验证过的解释器绝对路径，替换输出目录占位符；不得覆盖旧结果。保存完整命令、退出码、标准输出和错误输出。

核查：
- 七条夹具完整保留；离线流程完成，报告 partial 及真实错误项，不要求负例得到 success。
- 模板含三个人工输入领域类和 Document，共四个类，不含 NonExistentClass 的类定义，但 invalidBook.range 仍是 NonExistentClass。
- 模板 reader / borrowings 各有 inverse；中间模型与 Turtle 的对应逆关系仍保留。
- YAML 与 Turtle 能解析；结构解析和悬空引用检查分别报告，不混为“全部通过”。
- stage_extract、stage_instances、stage_baseline 继续明确未执行。

最终只汇报修改文件、修复前后测试结果、实际命令与退出码、产物绝对路径、验收错误、未修问题。不要声称 T1–T4 已完成，不清理备份、审计快照或历史产物，不修改客户端配置，不自动保存跨会话记忆。完成本阶段后停止。
