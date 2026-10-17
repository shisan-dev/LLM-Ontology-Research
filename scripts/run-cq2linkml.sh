#!/usr/bin/env bash
# run-cq2linkml.sh
#
# 一键运行 cq2linkml：领域文本 -> CQ -> 逐条 TBox -> LinkML 模板。
#
# 用法：
#   bash scripts/run-cq2linkml.sh --web                    # 图形工作台（127.0.0.1:8766）
#   bash scripts/run-cq2linkml.sh input.txt              # 命令行真实调用（密钥三级获取）
#   bash scripts/run-cq2linkml.sh --smoke                 # 命令行假 LLM 冒烟（不烧钱）
#   bash scripts/run-cq2linkml.sh input.txt --n-cqs 8     # 额外参数原样透传
#
# 密钥约定与 scripts/run-web-ontogpt.sh 一致：
#   环境变量 ONTOGPT_API_KEY -> 钥匙串 local.ontogpt-webapp -> 交互输入。
#   平台/模型从 OntologyStudio preferences.json 读。
#   Web 模式还支持在页面密钥框里输入（只进本次进程内存，不落盘）。

set -euo pipefail

PKG="$HOME/LLM-Ontology-Research/cq2linkml"
ONTOGPT_ENV="${ONTOGPT_ENV:-/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt}"
CONDA_SH="${CONDA_SH:-/opt/homebrew/Caskroom/miniconda/base/etc/profile.d/conda.sh}"

[[ -f "$CONDA_SH" ]] || { echo "找不到 conda.sh：$CONDA_SH" >&2; exit 1; }
[[ -x "$ONTOGPT_ENV/bin/python" ]] || { echo "找不到环境：$ONTOGPT_ENV" >&2; exit 1; }

source "$CONDA_SH"
conda activate ontogpt
cd "$PKG"

if [[ "${1:-}" == "--web" ]]; then
  # 端口占用检查（与 run-web-ontogpt.sh 同样的坑：上次的服务还活着）
  if lsof -nP -iTCP:8766 -sTCP:LISTEN >/dev/null 2>&1; then
    echo "端口 8766 已被占用，多半是上一次的工作台还在跑。" >&2
    echo "回到那个终端按 Ctrl+C，或执行：pkill -f cq2linkml.webapp" >&2
    exit 1
  fi
  echo "=================================================="
  echo " cq2linkml 工作台"
  echo " 访问地址  : http://127.0.0.1:8766"
  echo " 密钥      : 页面输入（只进内存）或环境变量/钥匙串"
  echo " 冒烟      : 页面上点「冒烟测试」按钮（假 LLM，不烧钱）"
  echo "=================================================="
  exec python -m cq2linkml.webapp
fi

if [[ "${1:-}" == "--smoke" ]]; then
  echo "== 假 LLM 冒烟测试（不调 API、不烧钱）=="
  exec python -m cq2linkml examples/dlpipeline.md \
    --offline-response tests/fake-responses \
    --output "$HOME/LLM-Ontology-Research/api-results/smoke-cq2linkml-$(date +%Y%m%d-%H%M%S)"
fi

INPUT="${1:?用法：bash scripts/run-cq2linkml.sh --web | --smoke | <输入文本>}"
shift
exec python -m cq2linkml "$INPUT" "$@"
