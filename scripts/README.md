# 脚本用途

| 脚本 | 状态与用途 | 是否是正式 Studio 必需步骤 |
| --- | --- | --- |
| `run-cq2linkml.sh --web` | 正式启动入口，复用 8766 上的 Studio | 是，也可用安装后的 `cq2linkml-studio` |
| `run-cq2linkml.sh <输入文件>` | 同一流水线的 CLI；会真实调用所选模型 | 按需 |
| `run-cq2linkml.sh --smoke` | 显式回放固定图书馆夹具；不代表自定义文本效果 | 开发检查 |
| `check-installed-package.py` | 安装 wheel 后用 `python -I` 验证资源与离线流水线；使用临时目录 | CI/打包检查 |
| `run-web-ontogpt.sh` | 旧 OntoGPT/SPIRES 页面复现；独立于当前 direct_llm Studio | 否 |
| `fix-ontogpt-webapp.sh` | 历史环境修复：安装依赖、写模板和修改已安装包的 site-packages | 否；仅复现旧环境时按明确任务使用 |
| `fetch-ontologies.sh` | 旧 OntoGPT grounding 本体库下载/体检工具，使用本机缓存 | 否 |

当前启动和依赖安装以[根 README](../README.md)为准。旧工具仍保留研究用途，不因为文件在本目录就自动执行。尤其不要为启动当前 Studio 而先运行旧包补丁脚本。

检查 shell 语法可以使用 `bash -n scripts/某脚本.sh`，这不会执行脚本中的安装、联网或修改环境步骤。
