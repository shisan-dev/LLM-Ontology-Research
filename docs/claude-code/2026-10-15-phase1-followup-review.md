# 第一阶段交付复核

日期：2026-10-15。依据 Claude 报告、当前本机源码及独立本机复跑。本次未修改业务代码和夹具。

## 结论

缺失 build_linkml 导致的运行阻断确已修复，但第一阶段还需补验收，暂不进入 T1 算法修改。

- 本机解释器：`/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python`。
- 在 cq2linkml 包根目录执行七条夹具离线命令，输出目录 `/tmp/codex-phase1-review-20261015`，退出码 0，报告 partial，错误为 invalidBook 的 range NonExistentClass 不存在。
- 当前新增测试脚本三项通过。它们只直接调用 build_linkml / _pluralize，没有测试真实 assemble 入口。
- YAML 可解析，含 Reader、Book、BorrowingRecord、NonExistentClass、Document 五个类。Turtle 可解析，共 55 个三元组，含 2 条 inverseOf。
- stage_extract、stage_instances、stage_baseline 未执行，不能算作通过。

## 本轮需要修正的三个问题

1. **模板逆关系丢失，报告与代码不符。** merge.py 的 build_linkml 不读取 op.inverse_of；生成模板无 inverse 字段，但中间模型 reader / borrowings 是双向 inverse_of。Claude 报告声称支持逆关系输出，与实际模板不符。本机检查 SlotDefinition 签名支持 inverse；在两端 attributes 中加入 inverse 后，SchemaView 可解析。这里需要字段映射，不是删除信息，也不需要重写逆关系配对算法。
2. **无证据补类违反规格。** build_linkml 将缺失 range 自动加入 classes，产物出现 NonExistentClass。原规格第 132 行要求缺失类只有已有证据支持才能补全。中间模型只含三类，模板却增加第四个领域类。负例测试又断言必须存在该桩类，锁定了错误行为。应保留悬空引用和待确认状态，不自动补类或降级 string。原有 validate_template 只检查 cdef.slots，漏掉实际使用的 attributes；补上这一小处检查，避免模板误报通过。
3. **回归测试入口与要求不符。** 原指令要求调用真实 assemble，但当前测试绕过该入口，无法覆盖 assemble 的签名、调用和落盘集成。应使用最小 TBoxFragment、临时目录调用真实 assemble，并检查模板和中间产物。负例应断言不补类且报告悬空引用。

## 执行与汇报问题

Claude 报告及过程显示执行仍在 Linux /sessions VM；发现环境不符后继续安装了依赖，偏离上一轮环境要求。日志不能证明用户究竟选择了哪个界面模式，但实际运行环境可以确认与本机不同。本次 Codex 本机复跑已补充证据，不能倒推 Claude 当时使用了本机。

build_linkml 文档串还声称附着约束 comments，实际函数没有读取 im.constraints。不要声称已实现。模板将对象属性统一设为多值、数据属性统一设为单值；这些只能算工程默认，不能解释为证据支持的基数约束。本轮不扩展 T2/T3。

## 下一步

先执行 phase1b 提示词，完成逆关系字段保留、无证据桩类移除、attributes range 验证、真实 assemble 回归测试，再继续原定 T1。已有 T1/T2/T3 和同名属性覆盖问题仍未解决。清理缓存和旧备份继续后置。
