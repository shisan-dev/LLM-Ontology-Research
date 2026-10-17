# 中止重复规划：先完成可显示的工作台检查点

继续 `/Users/a1/LLM-Ontology-Research`。上一段输出反复宣称“马上写 CSS/JS”，没有对应落盘结果。本轮请直接执行下面的窄任务，不再全文探索、重列计划或宣布“即将开始”。

本轮只是总任务的第一个检查点，不取消后续字体校准、设置持久化及真实构建接通。

## 已核实的磁盘状态

- `cq2linkml/cq2linkml/static/studio/index.html` 已存在，约 1.3 KB。
- 它引用 `/static/studio/style.css` 和 `/static/studio/app.js`，这两个文件尚不存在。
- `webapp.py` 尚未挂载此静态目录。
- `.planning/claude-studio-integration/progress.md` 尚不存在。

先确认上述文件状态；若有人已补齐相应部分，保留其修改，不回退。

## 现在只做这三件事

1. 复用现成 Demo，不重新生成大文件。若目标 CSS/JS 仍不存在，直接从认可版本复制/拼接：

```python
from pathlib import Path
import shutil
src = Path('docs/ui-demos/2026-10-16/claude-studio/source')
dst = Path('cq2linkml/cq2linkml/static/studio')
dst.mkdir(parents=True, exist_ok=True)
if not (dst / 'style.css').exists():
    shutil.copyfile(src / 'style.css', dst / 'style.css')
if not (dst / 'app.js').exists():
    (dst / 'app.js').write_text(
        (src / 'sample.js').read_text() + '\n' + (src / 'app.js').read_text(),
        encoding='utf-8')
```

这一步先复用静态示例，只证明界面可显示，不得声称已经接通真实构建。

2. 定点修改 `cq2linkml/cq2linkml/webapp.py`：使用 FastAPI `StaticFiles` 挂载 `/static/studio`，增加 `/studio` 页面返回已有 index.html。路径基于 `Path(__file__)` 解析，不能依赖启动目录。不重写整个 webapp.py，不动既有 API。保留 `/` 旧页，避免在还未验证时替换入口。

3. 验证并保存证据：
   - 用项目 Python 对修改文件做语法检查。
   - 用 FastAPI TestClient 检查 `/studio`、`/static/studio/style.css`、`/static/studio/app.js` 均成功返回正确内容。
   - 用浏览器实际打开同一应用的 `/studio`，确认 5 个示例节点、侧栏收起、日夜切换能工作，控制台无脚本错误、资源无 404。
   - 不要随意终止 8766 上已有任务；若需临时测试端口，先确认空闲并标明它只是测试实例，不能冒充已更新的旧服务。
   - 创建 `.planning/claude-studio-integration/progress.md`，只写实际修改的文件、检查命令与结果、可访问地址、下一步。

## 本轮结束时只报告

- 实际修改了哪些文件；
- 三个 URL 的检查结果，以及浏览器是否实际验证；
- 目前只是界面显示，真实提交/设置/历史/导出尚有哪些未接通；
- 下一轮只接通“提交文本 → 查询进度 → 呈现当前运行结果”，之后再逐项完成原任务。

不要再说“现在让我开始写”。请调用工具完成操作。如果工具失败，停止复述计划，报告确切的工具名、错误和未完成项；不要把未落盘的内容当作已完成。
