#!/usr/bin/env bash
# 历史 OntoGPT/SPIRES 复现工具；当前 Studio 不需要运行。用途与副作用见 scripts/README.md。
# fix-ontogpt-webapp.sh
#
# 修复已安装的 ontogpt 的 webapp（web-ontogpt 命令）在 macOS 上起不来的问题。
#
# 背景（前三个是上游 1.2.0 自带的打包/兼容性缺陷，后两个是本机环境问题）：
#   1. PyPI wheel 没声明 webapp 依赖（uvicorn / fastapi / python-multipart），
#      且 METADATA 里没有 Provides-Extra，所以 `pip install ontogpt` 之后
#      一跑 web-ontogpt 就 ModuleNotFoundError: No module named 'uvicorn'。
#   2. wheel 的 RECORD 里只有 webapp/main.py，漏打包 webapp/html/form.html
#      和 results.html，Jinja2 找不到模板，首页会 500。
#   3. main.py 用的是旧版 Starlette 的 TemplateResponse(name, context=...)
#      写法，新版 Starlette 已改为 TemplateResponse(request, name, context)，
#      直接 TypeError。
#   4. ~/.zshrc 里设了 ALL_PROXY=socks5://127.0.0.1:7897（Clash 类代理）。
#      httpx 只要发现 ALL_PROXY 是 socks5://，就在构造 Client 时立刻建 SOCKS
#      传输层，于是 `import litellm` 直接报
#      ImportError: Using SOCKS proxy, but the 'socksio' package is not installed.
#      装 httpx[socks] 即可；注意这是必须的，不只是为了启动——
#      litellm 真正调 OpenAI/Anthropic 时也要走这个代理。
#   5. litellm 被 import 时会去 raw.githubusercontent.com 拉模型价格表，
#      多一个启动期网络依赖（本机实测慢 7.5s，超时要重试 3 次）。
#      包内自带一份等价备份，用 LITELLM_LOCAL_MODEL_COST_MAP=True 关掉联网。
#   6. 上游把可选模型硬编码在 main.py 里（只有 gpt / claude / ollama，
#      没有 deepseek、北理 MaaS）。脚本顺手把它改成
#      「ONTOGPT_WEBAPP_MODELS 环境变量 + 内置默认」，以后换模型不用再动
#      site-packages。配合 scripts/run-web-ontogpt.sh 使用。
#   7. orjson / soundfile 缺失。这两个都是 litellm 的 `proxy` extra 里的，
#      而 ontogpt 只装 litellm 本体。触发路径很隐蔽：
#      ontogpt 的 LLMClient 开了 caching=True，litellm 在**缓存命中**时会执行
#      _should_defer_streaming_cache_hit_callbacks()，该函数内部有一句
#        from litellm.llms.anthropic.experimental_pass_through.messages.response_cache import ...
#      这条链会一路拉到 litellm.proxy.pass_through_endpoints.*，而那里的模块
#      顶层写着 `import soundfile`（orjson 同理，先报 orjson、装完再报 soundfile）。
#      典型症状：同一个请求第一次正常、第二次（命中缓存）才报
#        ModuleNotFoundError: No module named 'soundfile'
#   8. 上游 LLMClient.complete() 的兜底 except 只记一行错误消息、丢掉 traceback，
#      导致上面第 7 条这种问题只能靠猜。脚本补一行 traceback 输出。
#   9. 上游 knowledge_engine.groundings() 里 get_adapter() 在 try 之外：
#      只要有一个标注器不可用（bioportal:* 没 API key、本体库没下载），
#      整次抽取就 500，LLM 抽出来的实体全部丢失。改为跳过该标注器并记 warning。
#  10. 本体库下载源被 Cloudflare 拦截时会返回 HTTP 200 + HTML 提示页，
#      被原样存成 .db.gz 后 pystow 视为“已下载”，每次解压都抛
#      gzip.BadGzipFile 且永不自愈。改为删坏文件、强制重下一次。
#
# 本脚本做八件事：装依赖 -> 补模板 -> main.py 补丁（签名+模型列表）
# -> 标注器降级 -> 下载自愈 -> 异常带完整堆栈 -> litellm 本地价格表 -> 冒烟测试。
# 幂等，可重复执行；pip 重装/升级 ontogpt 之后重跑一次即可。
#
# 相关：同目录 run-web-ontogpt.sh —— 从钥匙串取密钥、注入模型列表并启动。
#       同目录 fetch-ontologies.sh —— 本体库缓存的体检 / 预下载 / 清坏文件。
#
# 用法：
#   bash scripts/fix-ontogpt-webapp.sh
#   ONTOGPT_ENV=/path/to/env bash scripts/fix-ontogpt-webapp.sh

set -euo pipefail

ONTOGPT_ENV="${ONTOGPT_ENV:-/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt}"

if [[ ! -x "$ONTOGPT_ENV/bin/python" ]]; then
  echo "找不到环境：$ONTOGPT_ENV" >&2
  echo "请用 ONTOGPT_ENV=... 指定 conda 环境路径" >&2
  exit 1
fi

PY="$ONTOGPT_ENV/bin/python"
PIP="$ONTOGPT_ENV/bin/pip"
WEBAPP_DIR="$("$PY" -c 'import os,ontogpt.webapp; print(os.path.dirname(ontogpt.webapp.__file__))')"

echo "==> 环境：$ONTOGPT_ENV"
echo "==> webapp 目录：$WEBAPP_DIR"

# ---------- 1. web 依赖 ----------
echo "==> [1/8] 安装 web 依赖 + SOCKS 支持 + orjson + soundfile"
# httpx[socks] 提供 socksio：本机 ALL_PROXY 是 socks5://，没有它 httpx 连
# Client 都构造不出来（litellm 走真实 API 时同样需要）。
#
# orjson / soundfile 都是 litellm 的 `proxy` extra 里的东西，而 ontogpt 没装 extra。
# 之所以会用到：ontogpt 的 LLMClient 开了 caching=True，litellm 在**缓存命中**时会
# 调 _should_defer_streaming_cache_hit_callbacks()，那个函数里有一句函数内 import
#   from litellm.llms.anthropic.experimental_pass_through.messages.response_cache import ...
# 这条链一路拉到 litellm.proxy.pass_through_endpoints.*，其模块顶层就写着
# `import soundfile`。缺哪个就在真正调模型时报：
#   ModuleNotFoundError: No module named 'orjson' / 'soundfile'
# 表现特征：第一次调用正常、第二次同样的请求（命中缓存）才报错。
"$PIP" install "uvicorn[standard]" fastapi python-multipart "httpx[socks]" orjson soundfile

# ---------- 2. 模板 ----------
echo "==> [2/8] 补齐 html 模板"
mkdir -p "$WEBAPP_DIR/html"

cat > "$WEBAPP_DIR/html/form.html" <<'FORM_HTML'
<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <title>OntoGPT SPIRES: Enter text</title>
    <style>
      body {
        font-family: Arial, sans-serif;
        margin: 0;
        padding: 0;
      }

      form {
        margin: 20px;
      }

      select,
      textarea {
        width: 100%;
        padding: 5px;
        margin-bottom: 10px;
      }

      input[type="submit"] {
        padding: 10px 20px;
        background-color: #4caf50;
        color: white;
        border: none;
        cursor: pointer;
      }

      .loading {
        display: none;
        text-align: center;
        margin-top: 20px;
      }

      .loading img {
        width: 50px;
        height: 50px;
      }

      .footer {
        background-color: #f1f1f1;
        padding: 20px;
        text-align: center;
      }
    </style>
    <script>
      function showLoading() {
        document.getElementById("loading").style.display = "block";
        document.getElementById("submitBtn").disabled = true;
      }
    </script>
  </head>
  <body>
    <div>
      <form method="post">
        <h1>Information Extraction with SPIRES</h1>
        <div>
          Select Schema:
          <select name="datamodel" id="datamodel">
            {% for key, value in datamodels.items() %}
            <option value="{{ key }}">{{ key }} - {{ value }}</option>
            {% endfor %}
          </select>
        </div>
        <div>
          Select LLM (ollama/ models require ollama to be running; API models require the matching provider key):
          <select name="llm_model" id="llm_model">
            {% for llm_model in llm_models %}
            <option value="{{ llm_model }}">{{ llm_model }}</option>
            {% endfor %}
          </select>
        </div>
        <div>
          <textarea name="text" rows="20" cols="80">
Enter text here (e.g. PubMed abstract)
            </textarea
          >
        </div>
        <input
          type="submit"
          onclick="showLoading(); this.style.backgroundColor='#FFA500'; this.value='Processing...'; return true;"
        />
        <div class="loading" id="loading">
          <img src="static/loading.gif" alt="Loading..." />
        </div>
        <div>GPT models use the OpenAI API and may incur costs.</div>
        <div>
          <i
            >Please be patient, can take up to 10s, or longer if ontology
            resources need to be retrieved and/or using large local models.</i
          >
        </div>
      </form>
    </div>
    <div class="footer">
      <p>
        Powered by
        <a href="https://github.com/monarch-initiative/ontogpt">OntoGPT</a>
      </p>
    </div>
  </body>
</html>
FORM_HTML

cat > "$WEBAPP_DIR/html/results.html" <<'RESULTS_HTML'
<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <title>SPIRES: Results</title>
    <style>
      body {
        font-family: Arial, sans-serif;
        margin: 0;
        padding: 0;
      }

      .container {
        max-width: 800px;
        margin: 0 auto;
        padding: 20px;
      }

      .container a {
        color: #007bff;
        text-decoration: none;
      }
    </style>
  </head>
  <body>
    <div class="container">
      <a href="/">Try another!</a>
    </div>

    {{ inner_html|safe }}
  </body>
</html>
RESULTS_HTML

echo "    form.html / results.html 已就位"

# ---------- 3. main.py 补丁 ----------
echo "==> [3/8] 打 main.py 补丁（Starlette 签名 + 模型列表可扩展）"

WEBAPP_DIR="$WEBAPP_DIR" "$PY" - <<'PATCH_PY'
import os
import pathlib
import re

main_py = pathlib.Path(os.environ["WEBAPP_DIR"]) / "main.py"
src = main_py.read_text(encoding="utf-8")
changed = False

# --- 3a. 适配新版 Starlette 的 TemplateResponse 签名 ---
if 'name="form.html"' in src:
    print("    TemplateResponse：已是新签名，跳过")
else:
    src = re.sub(
        r'templates\.TemplateResponse\(\s*'
        r'"form\.html",\s*'
        r'context=\{"request": request, "datamodels": DATAMODELS, "llm_models": LLM_MODELS\},?\s*'
        r'\)',
        'templates.TemplateResponse(\n'
        '        request=request,\n'
        '        name="form.html",\n'
        '        context={"datamodels": DATAMODELS, "llm_models": LLM_MODELS},\n'
        '    )',
        src,
    )
    src = re.sub(
        r'templates\.TemplateResponse\(\s*'
        r'"results\.html", context=\{"request": request, "inner_html": output\.getvalue\(\)\}\s*'
        r'\)',
        'templates.TemplateResponse(\n'
        '        request=request,\n'
        '        name="results.html",\n'
        '        context={"inner_html": output.getvalue()},\n'
        '    )',
        src,
    )
    changed = True
    print("    TemplateResponse：已改写为新签名")

# --- 3b. 模型列表支持环境变量扩展（接入 OpenAI 兼容端点用）---
# 上游把可选模型写死在 main.py 里，没有 deepseek/bit-maas，只能改源码。
# 这里改成「环境变量里的模型 + 内置默认」，由 run-web-ontogpt.sh 注入，
# 以后换模型不用再动 site-packages。
if "ONTOGPT_WEBAPP_MODELS" in src:
    print("    模型列表：已支持环境变量，跳过")
else:
    if not re.search(r"^import os$", src, re.M):
        src = src.replace("from io import StringIO", "import os\nfrom io import StringIO", 1)
    src = re.sub(r"^LLM_MODELS = \[", "_DEFAULT_LLM_MODELS = [", src, count=1, flags=re.M)
    src = src.replace(
        "class Query(BaseModel):",
        '_env_models = [\n'
        '    m.strip()\n'
        '    for m in os.environ.get("ONTOGPT_WEBAPP_MODELS", "").split(",")\n'
        '    if m.strip()\n'
        ']\n'
        'LLM_MODELS = _env_models + _DEFAULT_LLM_MODELS\n'
        '\n'
        '\n'
        'class Query(BaseModel):',
        1,
    )
    changed = True
    print("    模型列表：已改为 ONTOGPT_WEBAPP_MODELS + 内置默认")

if changed:
    main_py.write_text(src, encoding="utf-8")
PATCH_PY

# ---------- 4. 标注器降级 ----------
echo "==> [4/8] 让不可用的本体标注器降级（不再整页 500）"

# 上游 knowledge_engine.groundings() 里 get_adapter() 在 try 之外：
# 只要有一个标注器加载失败，整次抽取就 500，前面 LLM 抽出来的实体全丢。
#   场景① bioportal:XXX 需要 BIOPORTAL_API_KEY，本地没配 -> ValueError
#   场景② 本体库没下载/下载被 Cloudflare 拦成 HTML -> sqlite 打不开
# 改成：加载失败记 warning 并置 None，其它标注器继续 grounding。
"$PY" -W ignore - <<'PATCH_PY'
import pathlib

import ontogpt.engines.knowledge_engine as m

tgt = pathlib.Path(m.__file__)
src = tgt.read_text(encoding="utf-8")

MARK = "skipping it: {load_error}"
if MARK in src:
    print("    knowledge_engine：已打过补丁，跳过")
else:
    old = (
        "                    if annotator not in self.annotators:\n"
        '                        logger.info(f"Loading annotator {annotator}")\n'
        "                        self.annotators[annotator] = get_adapter(annotator)\n"
        "                    annotator = self.annotators[annotator]\n"
        "                if not matches_whole_text and not isinstance(\n"
    )
    assert old in src, "knowledge_engine.py 结构有变，补丁未应用（请检查该文件）"
    new = (
        "                    if annotator not in self.annotators:\n"
        '                        logger.info(f"Loading annotator {annotator}")\n'
        "                        # PATCH (ontogpt-webapp): 标注器不可用时跳过，\n"
        "                        # 而不是让整次抽取崩掉（get_adapter 在 try 之外）。\n"
        "                        try:\n"
        "                            self.annotators[annotator] = get_adapter(annotator)\n"
        "                        except Exception as load_error:\n"
        "                            logger.warning(\n"
        '                                f"Annotator {annotator} is unavailable, skipping it: {load_error}"\n'
        "                            )\n"
        "                            self.annotators[annotator] = None\n"
        "                    annotator = self.annotators[annotator]\n"
        "                if annotator is None:\n"
        "                    continue\n"
        "                if not matches_whole_text and not isinstance(\n"
    )
    tgt.write_text(src.replace(old, new, 1), encoding="utf-8")
    print("    knowledge_engine：不可用标注器现在会跳过并记 warning")
PATCH_PY

# ---------- 5. 下载自愈 ----------
echo "==> [5/8] 本体库下载到坏文件时自愈（删掉重下一次）"

# 下载源返回 HTTP 200 + 非 gzip 内容时（典型：被 Cloudflare 拦截，回一个
# HTML 提示页），文件被原样存成 .db.gz 并被视为“已下载”，于是每次解压都抛
#   gzip.BadGzipFile: Not a gzipped file (b'<!')
# 且永远不会自行恢复。这里在解压失败时删掉坏文件并强制重下一次。
"$PY" -W ignore - <<'PATCH_PY'
import pathlib

import pystow.impl as m  # 借它拿到真实路径

tgt = pathlib.Path(m.__file__)
src = tgt.read_text(encoding="utf-8")

MARK = "not a valid gzip archive"
if MARK in src:
    print("    pystow：已打过补丁，跳过")
else:
    old = (
        "        gunzip(path, gunzipped_path)\n"
        "        if autoclean:\n"
        '            logger.info("removing original gzipped file %s", path)\n'
        "            path.unlink()\n"
        "        return gunzipped_path\n"
    )
    assert old in src, "pystow/impl.py 结构有变，补丁未应用（请检查该文件）"
    new = (
        "        try:\n"
        "            gunzip(path, gunzipped_path)\n"
        "        except (gzip.BadGzipFile, EOFError) as _e:\n"
        "            # PATCH (ontogpt-webapp): 下载到非 gzip 内容（如拦截页）时\n"
        "            # 删掉坏文件并强制重下一次；仍失败则照常抛出。\n"
        "            logger.warning(\n"
        '                "downloaded file %s is not a valid gzip archive (%s); "\n'
        '                "deleting it and re-downloading once",\n'
        "                path,\n"
        "                _e,\n"
        "            )\n"
        "            path.unlink(missing_ok=True)\n"
        "            gunzipped_path.unlink(missing_ok=True)\n"
        "            path = self.ensure(\n"
        "                *subkeys, url=url, name=name, force=True, download_kwargs=download_kwargs\n"
        "            )\n"
        "            gunzip(path, gunzipped_path)\n"
        "        if autoclean:\n"
        '            logger.info("removing original gzipped file %s", path)\n'
        "            path.unlink()\n"
        "        return gunzipped_path\n"
    )
    tgt.write_text(src.replace(old, new, 1), encoding="utf-8")
    print("    pystow：坏 gzip 现在会自动删除并重下一次")
PATCH_PY

# ---------- 6. 异常堆栈 ----------
echo "==> [6/8] 让模型调用异常打印完整堆栈"

# 上游 LLMClient.complete() 的最后一个 except 只记一行
#   Encountered error: <class 'ModuleNotFoundError'>, Error: No module named 'xxx'
# 光看这一行无法知道是谁 import 的、从哪条路径过来的
# （排查 soundfile 那次就是靠这个才定位到 litellm 缓存命中路径）。
# 这里补一行 traceback，不改变任何行为。
"$PY" -W ignore - <<'PATCH_PY'
import pathlib
import re

import ontogpt.clients.llm_client as m  # 借它拿到真实路径，避免硬编码 python 版本号

tgt = pathlib.Path(m.__file__)
src = tgt.read_text(encoding="utf-8")

if "完整堆栈" in src:
    print("    llm_client：已打过补丁，跳过")
else:
    old = (
        '            except Exception as e:\n'
        '                logger.error(f"Encountered error: {type(e)}, Error: {e}")\n'
    )
    assert old in src, "llm_client.py 结构有变，补丁未应用（请检查该文件）"
    new = old + '                logger.error("完整堆栈:\\n%s", traceback.format_exc())\n'
    src = src.replace(old, new, 1)
    if not re.search(r"^import traceback$", src, re.M):
        src = src.replace("import sys\n", "import sys\nimport traceback\n", 1)
    tgt.write_text(src, encoding="utf-8")
    print("    llm_client：已加上完整堆栈输出")
PATCH_PY

# ---------- 5. litellm 本地价格表 ----------
echo "==> [7/8] 关闭 litellm 启动期联网取价格表"

ACTIVATE_D="$ONTOGPT_ENV/etc/conda/activate.d"
mkdir -p "$ACTIVATE_D"
cat > "$ACTIVATE_D/litellm_local_cost_map.sh" <<'ACTIVATE_SH'
#!/bin/sh
# 让 litellm 直接用包内自带的模型价格表，不要在 import 时联网。
# httpx 会因 ALL_PROXY=socks5:// 走 SOCKS，关掉后启动不再依赖代理是否开着。
# 仅在本 conda 环境生效。
export LITELLM_LOCAL_MODEL_COST_MAP=True
ACTIVATE_SH
chmod 644 "$ACTIVATE_D/litellm_local_cost_map.sh"
echo "    已写入 $ACTIVATE_D/litellm_local_cost_map.sh（conda activate 时自动生效）"

# ---------- 5. 冒烟测试 ----------
echo "==> [8/8] 冒烟测试"
cd /tmp
LITELLM_LOCAL_MODEL_COST_MAP=True \
ONTOGPT_WEBAPP_MODELS="_smoke/model-a,_smoke/model-b" \
"$PY" -W ignore - <<'SMOKE_PY'
import logging

import litellm  # noqa: F401  —— 先确保它在当前代理环境下 import 得动

# 缓存命中路径会拉到 litellm 的 proxy 那套模块；这一步把链上最外层的
# 模块先导入一次，缺依赖会立刻在这里失败，而不是等到用户点提交才报。
import litellm.llms.anthropic.experimental_pass_through.messages.response_cache  # noqa: F401
import litellm.proxy.pass_through_endpoints.success_handler  # noqa: F401

from starlette.testclient import TestClient
from ontogpt.webapp.main import app, DATAMODELS, LLM_MODELS

assert LLM_MODELS[0] == "_smoke/model-a", "ONTOGPT_WEBAPP_MODELS 未生效"
with TestClient(app) as c:
    r = c.get("/")
assert r.status_code == 200, f"首页返回 {r.status_code}"
assert "<option value=" in r.text, "表单未渲染出 schema 选项"
assert "_smoke/model-a" in r.text, "环境变量里的模型没进下拉框"
print(
    f"    litellm import 正常（含缓存命中路径的依赖链）；模型列表可由环境变量扩展；"
    f"GET / -> 200，加载 {len(DATAMODELS)} 个 schema，渲染正常"
)

# --- 标注器降级：带 bioportal 标注器的 class 不应因缺 API key 而抛异常 ---
# 上游 get_adapter() 在 try 之外，缺 key / 缺本体库会让整页 500。
logging.getLogger("ontogpt").setLevel(logging.CRITICAL)
from ontogpt.engines.spires_engine import SPIRESEngine
from ontogpt.io.template_loader import get_template_details

td = get_template_details(template="biomed_terminology")
sv = td[3]  # (ClassDefinition, module, pyclass, SchemaView)
engine = SPIRESEngine(model="openai/_smoke/model-a", template_details=td)
target = next(
    c.name
    for c in sv.all_classes().values()
    if c.annotations.get("annotators") and "bioportal" in str(c.annotations["annotators"].value)
)
list(engine.groundings("aspirin", sv.get_class(target)))  # 关键：不抛异常才算通过
skipped = [k for k, v in (engine.annotators or {}).items() if v is None]
print(f"    标注器降级生效：不可用的标注器已跳过 {skipped or '（本次无）'}，未抛异常")
SMOKE_PY

echo
echo "完成。启动方式："
echo "  conda activate ontogpt && cd <项目目录> && web-ontogpt"
echo "  浏览器打开 http://127.0.0.1:8000"
echo "注意：main.py 等补丁是在 site-packages 里改的，pip 重装 ontogpt 后要重跑本脚本。"
echo "本体库缓存：bash scripts/fetch-ontologies.sh --check   # 体检查坏文件"
