# 当前真实失败：证据纠正与最小下一步

2026-10-15 重新读取本机 manifest/status 核实。不要使用旧会话压缩摘要中的诊断覆盖这些文件证据。

| 运行目录（api-results 下） | 模式/模型 | 实际结果 |
|---|---|---|
| 20261015-200002-cq2linkml-web | offline / fake-model | CQ 读取旧字符串夹具后校验失败，没有调用真实模型 |
| 20261015-201416-c17bc6ec607a-cq2linkml-web | offline / fake-model | 图书馆新夹具运行 partial，不是真实模型成功证据 |
| 20261015-201331-366dd5f4b7bb-cq2linkml-web | live / deepseek / deepseek-v4-pro | CQ 已成功；TBox 因“属性 name 在片段内重复定义”失败 |

旧英文字符串 CQ 就保存在 cq2linkml/tests/fake-responses/cq_gen.txt。固定假响应在重试时保持相同，不能解释为“真实模型无视修复提示”。“这是用户自己的新文本。”也是 tests/test_webapp.py 的 smoke 测试输入，不能据此责怪用户文本无意义。

当前真实运行的 TBox 原始响应中，Project.name 与 Person.name、FundingAgency.name、Organization.name 分别位于不同所属类。schema.py 约第229行的 seen_attrs 使用全片段裸名称集合，误拒绝了合法的跨类同名属性。重新核实时该检查仍未修改。

下一步直接修这个已证实的缺陷：
1. 先添加测试：不同类有 name 应通过；同一所属类的重复/矛盾属性仍须被发现。
2. 将重复判定改为所属类加属性名身份，保留有用校验；不移除 CQ 结构或证据要求。
3. 用上述 live 运行保存的 TBox 响应离线重放并运行回归，不重新计费即可验证本次修复。
4. 再继续新的真实自定义文本运行，记录实际使用的平台和模型（旧 live 证据使用 DeepSeek 官方，不是学校接口），不能擅自切换。

不要先删 CQ 提示词示例、增加最小文本长度或将字符串 CQ 自动补成“可回答”。这些方案没有命中本次 live 阻断。

当前目标仍是自定义文本真实闭环，包括可明确标注后端的少量事实抽取。进展保存 .planning/custom-text-e2e/progress.md，不重启全面 Phase C/D。若遇到新失败，以本次 live 产物核实并报告，不回到旧离线记录猜测原因。
