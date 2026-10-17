# Step 1 回归修正：分离静态目录、包根与项目根

继续 `/Users/a1/LLM-Ontology-Research`，本轮只修正挂载界面时引入的目录回归，验证后再进入前后端接通。

## Codex 已实测的现状

- `/studio` 与 CSS/JS 均返回 200；真实浏览器能看到 5 个示例节点，主题切换及导航收起工作正常，没有脚本错误或失败资源。
- 但是 `/api/example` 返回 500，`/api/history` 返回空列表。
- 现有 `cq2linkml/tests/test_webapp.py` 两项测试均因错误的样例路径而失败。
- 新界面仍使用固定样例，提交只保存草稿，没有真实构建请求。
- 约定的 `.planning/claude-studio-integration/progress.md` 仍不存在。

原因已经定位：你将共享的 `PKG_ROOT` 从外层 cq2linkml 改成了内层 Python 包目录，连带让 PROJ_ROOT、RESULTS、LIBRARY_DATA 全部偏了一层。

当前错误结果目录是 `/Users/a1/LLM-Ontology-Research/cq2linkml/api-results`；真实历史仍保存在 `/Users/a1/LLM-Ontology-Research/api-results`，并未因接口返回空列表就消失。不要移动或删除历史数据。

## 定点修改

在 `cq2linkml/cq2linkml/webapp.py` 中分别定义目录。可使用以下等价结构，避免再次用公共根变量迁就静态目录：

```python
PACKAGE_DIR = Path(__file__).resolve().parent
PKG_ROOT = PACKAGE_DIR.parent
PROJ_ROOT = PKG_ROOT.parent
RESULTS = PROJ_ROOT / "api-results"
LIBRARY_DATA = PKG_ROOT / "tests" / "library-test-data"
FAKE_RESPONSES = LIBRARY_DATA / "fake-responses"
STATIC_STUDIO = PACKAGE_DIR / "static" / "studio"
```

保持已经工作的 StaticFiles 挂载和 `/studio` 路由。不要重写 CSS/JS，不要移动静态目录、样例或结果去凑错误路径，不要改坏其他模块的根目录。

## 用已有环境验证，不再安装系统依赖

从项目根目录运行：

```sh
PYTHONPATH="$PWD/cq2linkml" /opt/homebrew/Caskroom/miniconda/base/envs/ontogpt/bin/python -m pytest cq2linkml/tests/test_webapp.py -q
```

这个环境已被 Codex 实际用于运行上述测试，FastAPI/TestClient 可以导入，不需要 pip install 或 pip install -e .。

验收：

1. 上述两项已有测试通过。补充必要的静态页面响应回归检查，避免只测 HTML 而漏掉资源路径。
2. 用实际服务确认 `/studio`、CSS、JS、`/`、`/api/example` 成功响应，样例内容是真实的图书馆文本；`/api/history` 可读到项目根目录下已有历史结果。
3. 若运行中的旧服务未重载，先确认没有正在生成的任务再按现有方式更新。不确定时使用空闲临时端口验证，报告真实端口；不能拿 TestClient 的结果冒充运行中旧服务已更新。
4. 保存 `.planning/claude-studio-integration/progress.md`，记录实际文件、命令、通过/失败项和下一步。报告须准确区分“界面可显示”和“真实构建已接通”。

本轮不调用付费模型。完成本轮后，下一步才接“提交用户文本 → 查询真实进度 → 加载当前运行结果”。直接执行，不重复规划。
