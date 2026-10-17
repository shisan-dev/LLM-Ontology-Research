# 本体 · Claude 风格交互 Demo

按 2026-10-16 的用户修订制作：参考 **Open Claude UI**，精简工作区文字，支持收起导航、白天/黑夜和独立 API 设置子页。

## 打开

- 工作空间：http://127.0.0.1:8767/claude-studio/
- API 与模型：http://127.0.0.1:8767/claude-studio/#settings/api
- 外观：http://127.0.0.1:8767/claude-studio/#settings/appearance
- 新任务：http://127.0.0.1:8767/claude-studio/#new
- 也可以直接打开 `index.html`，无需安装依赖。

## 已实现的预览交互

- 导航完全收起/恢复；小屏使用带焦点管理的抽屉。侧栏状态本地保留。
- 白天、黑夜、跟随系统；全界面配色，状态本地保留。
- 对话与结果分栏；拖动分隔条、键盘调宽、双击恢复；结果可隐藏。
- 关系图选中、平移、缩放；切换本体结构与实例；查看属性和原文证据。
- 实例搜索、能力问题、校验提示、过程折叠、示例 JSON 下载。
- 独立设置页：API 与模型、外观、构建。
- 添加/编辑/删除服务商，编辑接口格式、地址、模型 ID，设置默认服务商，在输入框切换模型。
- API 密钥显示/隐藏/清除，只在内存保留，刷新即清除。配置持久化按白名单提取字段，不保存密钥。
- 自定义文本及文本文件输入，只形成当前页草稿，不假装生成新结果。
- 中文输入法组合状态不提交；主题、页签、图节点均有键盘交互。

## 范围

纯静态界面，不连接 8765/8766 后端，不发送模型请求，不变更生产配置。

`检查配置` 校验必填字段和地址格式；不验证连接、模型权限或密钥有效性。服务商非敏感配置保存在独立的 `ontology-claude-demo-v1` 浏览器存储项。

结果沿用已保存的 `api-results/20261016-140446-c927580b7543-cq2linkml-web/` 实验室示例：4 个类、5 个实例、4 条实例关系。原有跨类 `name` 属性校验提示仍显示为待复核，未声称修复。CQ 自动数量与证据选项仅预览，尚未接入生产构建流程。

## 源码与验证

`source/shell.html`、`source/style.css`、`source/sample.js`、`source/app.js` 是编辑源。生成的 `index.html` 内嵌全部资源。

```sh
python3 docs/ui-demos/2026-10-16/claude-studio/source/build.py
/Users/a1/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node docs/ui-demos/2026-10-16/claude-studio/check.cjs
```

验证记录见 `checks.json`。覆盖导航、主题及系统主题变化、API 配置生命周期、密钥不持久化、图谱和证据、草稿/上传/下载、中文输入法、键盘操作、6 种视口、独立 file:// 打开。浏览器检查未发现脚本错误或外部/API 请求。截图位于本目录。

旧版 Demo 保留在相邻目录，便于比较。
