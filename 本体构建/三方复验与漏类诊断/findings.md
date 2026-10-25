# 当前核查发现

- E08六领域千问当前候选ID视图类F1 56.9054%；同轮仅wine/awo为74.5192%；E09两领域77.44%。跨范围的20.53个百分点不是代码增益。
- E08与E09共有41项生成依赖哈希完全一致，包括coverage.py、experiment.py、run_study.py、study_core.py、pilot.py。新一轮当前候选没有更换生成模块。
- DeepSeek同两领域当前候选从82.3810%降到76.30%，不能把单轮差值归因于新代码。
- E09外部Memoryless解析恢复不影响当前候选；ODP模式库只用于外部Ontogenia模式组，没有接入当前方法。
- 仍须分开原样标签与英文ID视图；DeepSeek新流程原样为0，默认导出回退问题没有自动消失。
- E08逐CQ适配提示包含全部CQ作为命名上下文，但仅要求生成目标CQ；正式stages.py则传入单CQ与原文段落。研究适配不等于完整生产端到端复现。

## 已遇到的小错误
- 在研究worktree寻找旧.planning/pilot.py不存在；真实依赖在主目录.planning固定快照。已依据study_core.OLD读取。
- 研究worktree不包含原版A环境/transport脚本，复用主目录既有绝对路径。
