# 设计来源

用户纠正参考目标为 **Open Claude UI**，不是 OpenClaw UI。

实际查阅仓库：[Caho1/open-claude-ui](https://github.com/Caho1/open-claude-ui)，2026-10-16。

查阅的源文件：
- [cds-theme.css](https://github.com/Caho1/open-claude-ui/blob/main/code-examples/cds-theme.css)：浅/深表面层级、陶土强调色、细边框和圆角。
- [ChatComposer.tsx](https://github.com/Caho1/open-claude-ui/blob/main/code-examples/ChatComposer.tsx)：输入框、CJK 输入法组合守卫。
- [ArtifactsSplitPaneResizer.tsx](https://github.com/Caho1/open-claude-ui/blob/main/code-examples/ArtifactsSplitPaneResizer.tsx)：对话/结果分栏、调宽、双击恢复。

本版按本体研究任务重新实现原生 HTML/CSS/JS，并复用本项目上轮 Demo 的样例数据与自绘图标。未安装、运行或接入第三方客户端；未复制其 React 组件。暖白和炭黑配色做了适配，并不声称与 Claude 官方界面逐像素一致。

API 地址与模型只用于表单呈现，不由本页发起联网验证。真实服务商配置仍在现有应用中管理。
