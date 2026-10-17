# Agent UI 参考与本体工作台改编

2026-10-16。用户认可 Manus 任务组织、Flowith 画布和浅色设计，要求结合 GitHub 的 OpenClaw UI 制作多版静态 Demo。没有给出确切仓库地址，同名项目不能视为同一个。

## 实际核对

- https://github.com/MuhammadDaudNasir/OpenClaw-UI
  - 阅读 README、src/renderer/theme.ts、components/ConversationView.tsx、components/InputBar.tsx 的相关部分。
  - 会话多标签、附件、折叠工具组和输入栏独立组织；暖色中性底与轻量表面层级。
  - 本次借鉴会话组织原则，未安装 Electron、OpenClaw 或网关，未复制其运行代码。
- https://github.com/Paul-JSN/OpenClawUI
  - 阅读 README 及 src/styles/chat/sidebar.css。存在聊天与上下文侧栏结构，窄屏改变侧栏排列。
  - 本次借鉴可开合的上下文/证据区，不采用其服务接口。
- https://manus.im/desktop
  - 参考任务和产物工作空间的分工。
- https://flowith.io/tools/canvas/
  - 参考来源、分支与结果空间化组织。
- https://dribbble.com/shots/27393895-AI-Agent-Workspace-Dashboard-UI-Design
  - 参考浅色、中性灰与克制的强调色。该页为概念设计，非已部署产品验收证据。

## 三个方向

1. task.html：任务与结果。暖白；侧边项目导航，左侧任务过程和输入，右侧本体/实例产物及证据。
2. canvas.html：研究画布。浅灰绿；大画布，左侧材料，右侧检查器，底部悬浮输入。
3. session.html：会话工作台。石白与炭黑；紧凑导航、多标签会话、可折叠过程、内联结果和常驻证据。

所有文件独立 HTML，CSS / JS 内嵌，无第三方网络依赖。固定实验室数据来自已保存运行 20261016-140446-c927580b7543-cq2linkml-web。不接 8765 / 8766，不调用 LLM，不实现新本体算法。材料草稿与示例结果有明确边界；自动 CQ 为待接入的产品选项，非本轮后台实现。
