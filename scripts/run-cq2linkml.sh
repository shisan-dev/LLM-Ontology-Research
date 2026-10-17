#!/usr/bin/env bash
# run-cq2linkml.sh
#
# 一键运行 cq2linkml：领域文本 -> CQ -> 逐条 TBox -> LinkML 模板。
#
# 用法：
#   bash scripts/run-cq2linkml.sh --web                    # 唯一工作台（8766/studio#new）
#   bash scripts/run-cq2linkml.sh input.txt              # 命令行真实调用（密钥三级获取）
#   bash scripts/run-cq2linkml.sh --smoke                 # 命令行假 LLM 冒烟（不烧钱）
#   bash scripts/run-cq2linkml.sh input.txt --n-cqs 8     # 额外参数原样透传
#
# 密钥约定与 scripts/run-web-ontogpt.sh 一致：
#   环境变量 ONTOGPT_API_KEY -> 钥匙串 local.ontogpt-webapp -> 交互输入。
#   平台/模型从 OntologyStudio preferences.json 读。
#   Web 模式还支持在页面密钥框里输入（只进本次进程内存，不落盘）。

set -euo pipefail

PROJ_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG="$PROJ_ROOT/cq2linkml"
RESULTS_ROOT="${CQ2LINKML_RESULTS_DIR:-${CQ2LINKML_PROJECT_ROOT:-$PROJ_ROOT}/api-results}"
STUDIO_URL="http://127.0.0.1:8766/studio#new"
ONTOGPT_ENV="${ONTOGPT_ENV:-/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt}"

if [[ "${1:-}" == "--web" ]]; then
  if curl --noproxy '*' -fsS --max-time 2 http://127.0.0.1:8766/studio 2>/dev/null | grep -q '/static/studio/app.js'; then
    echo "工作台已在运行：$STUDIO_URL"
    exit 0
  fi
  if lsof -nP -iTCP:8766 -sTCP:LISTEN >/dev/null 2>&1; then
    echo "端口 8766 已被其他服务占用，请先检查该服务。" >&2
    exit 1
  fi
fi

[[ -x "$ONTOGPT_ENV/bin/python" ]] || { echo "找不到环境：$ONTOGPT_ENV；可用 ONTOGPT_ENV 指定已有环境。" >&2; exit 1; }
export PYTHONPATH="$PKG${PYTHONPATH:+:$PYTHONPATH}"
cd "$PKG"

if [[ "${1:-}" == "--web" ]]; then
  echo "=================================================="
  echo " cq2linkml 工作台"
  echo " 访问地址  : $STUDIO_URL"
  echo " 密钥      : 页面输入（只进内存）或环境变量/钥匙串"
  echo " 离线冒烟  : 另一个终端运行本脚本 --smoke（不调用模型）"
  echo "=================================================="
  exec "$ONTOGPT_ENV/bin/python" -m cq2linkml.webapp
fi

if [[ "${1:-}" == "--smoke" ]]; then
  echo "== 假 LLM 冒烟测试（不调 API、不烧钱）=="
  exec "$ONTOGPT_ENV/bin/python" -m cq2linkml cq2linkml/fixtures/library/input.txt \
    --offline-response cq2linkml/fixtures/library/fake-responses \
    --output "$RESULTS_ROOT/smoke-cq2linkml-$(date +%Y%m%d-%H%M%S)"
fi

INPUT="${1:?用法：bash scripts/run-cq2linkml.sh --web | --smoke | <输入文本>}"
shift
exec "$ONTOGPT_ENV/bin/python" -m cq2linkml "$INPUT" "$@"
