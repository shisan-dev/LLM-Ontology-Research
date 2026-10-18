#!/usr/bin/env bash
# 历史 OntoGPT/SPIRES 复现工具；当前 Studio 不需要运行。用途与副作用见 scripts/README.md。
# run-web-ontogpt.sh
#
# 一键启动 web-ontogpt，并接上自己的 OpenAI 兼容端点（北理 MaaS / DeepSeek 官方）。
#
# 为什么需要它：
#   - web-ontogpt 的模型下拉是硬编码的（只有 gpt / claude / ollama），没有 deepseek。
#     ontogpt 底层走 litellm，接 OpenAI 兼容端点要用 `openai/<模型名>` 的写法，
#     并配 OPENAI_API_BASE + OPENAI_API_KEY 两个环境变量。
#   - 密钥只存在 macOS 钥匙串里。本脚本在启动瞬间读出并注入当前进程环境，
#     **不落盘、不打印、不进命令行参数**。平台和模型名从 api-ontology 的
#     preferences.json 读（那个文件按设计不含密钥）。
#   - 钥匙串用**本启动器专用条目** local.ontogpt-webapp（可用
#     ONTOGPT_KEYCHAIN_SERVICE 覆盖）。不直接复用工作台那格
#     local.ontology-studio.bit-maas —— 那是北理/DeepSeek 共用一格，
#     后存的会覆盖先存的，一旦覆盖就会把 A 平台的密钥发到 B 平台的地址上。
#     专用条目读不到时才回退到工作台条目，并打印提醒。
#
# 前置：先跑过一次 fix-ontogpt-webapp.sh（补依赖/模板/补丁）。
#
# 用法：
#   bash scripts/run-web-ontogpt.sh                 # 用工作台里保存的平台和模型
#   bash scripts/run-web-ontogpt.sh ~/some/dir      # 指定 uvicorn 的监视目录
#   ONTOGPT_API_KEY=sk-xxx bash scripts/run-web-ontogpt.sh   # 临时用别的密钥
#   DRY_RUN=1 bash scripts/run-web-ontogpt.sh       # 只打印配置，不启动服务
#   bash scripts/run-web-ontogpt.sh --save-key      # 把密钥写进钥匙串，以后不再弹框
#   bash scripts/run-web-ontogpt.sh --key-info      # 只检查当前密钥形态（首尾/长度），不启动
#   FORCE_KEY=1 ...                                 # 跳过密钥形态确认（明知形态特殊时用）
#
# 取密钥的顺序：ONTOGPT_API_KEY 环境变量 -> 钥匙串 -> 交互输入（不回显、不落盘）。
# 交互输入只有**一个**提示符，且会做形态校验：以 sk- 开头、≈35 字符、只出现一次 sk-。
# 形态不对会当场指出原因并重问（最多 3 次），能识出「把命令行当密钥粘进来」。
# 若钥匙串弹出授权框，点「允许」；想一劳永逸用 --save-key（见该分支的说明）。
#
# ⚠️ 维护注意（已经踩过一次）：
#   本文件里变量后面常紧跟中文全角标点，bash 会把多字节字符吃进变量名，
#   `set -u` 下报 `unbound variable`（如曾经的行 100 `$KEYCHAIN_SERVICE）`）。
#   **凡是 $VAR 后面不是空格/引号的，一律写成 ${VAR}。**
#   改完用这条自查：
#     python3 -c "import re,sys;[print(i,l) for i,l in enumerate(open(sys.argv[1],encoding='utf-8'),1) for m in re.finditer(r'(?<!\$)\\\$([A-Za-z_][A-Za-z0-9_]*)(.)',l) if ord(m.group(2))>127]" scripts/run-web-ontogpt.sh

set -euo pipefail

WATCH_DIR=""
SAVE_KEY=""
KEY_INFO=""
for _arg in "$@"; do
  case "$_arg" in
    --save-key) SAVE_KEY=1 ;;
    --key-info) KEY_INFO=1 ;;
    *) WATCH_DIR="$_arg" ;;
  esac
done
WATCH_DIR="${WATCH_DIR:-$HOME/LLM-Ontology-Research}"

ONTOGPT_ENV="${ONTOGPT_ENV:-/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt}"
CONDA_SH="${CONDA_SH:-/opt/homebrew/Caskroom/miniconda/base/etc/profile.d/conda.sh}"
PREFS="$HOME/Library/Application Support/OntologyStudio/preferences.json"
# 启动器专用的钥匙串条目（不和工作台共用，避免北理/DeepSeek 密钥互相覆盖）
KEYCHAIN_SERVICE="${ONTOGPT_KEYCHAIN_SERVICE:-local.ontogpt-webapp}"
# 工作台用的条目（profile_store.py 里的常量，两个平台共用一格），仅作回退
KEYCHAIN_FALLBACK_SERVICE="local.ontology-studio.bit-maas"
KEYCHAIN_ACCOUNT="default"
PORT=8000

[[ -f "$CONDA_SH" ]] || { echo "找不到 conda.sh：$CONDA_SH" >&2; exit 1; }

# ---------- 读平台与模型（无密钥）----------
read -r PROVIDER MODEL < <(
  "$ONTOGPT_ENV/bin/python" - <<PYEOF
import json, pathlib
p = pathlib.Path("""$PREFS""")
d = json.loads(p.read_text()) if p.exists() else {}
print(d.get("provider", "bit"), d.get("model", "deepseek-v4-flash-0910"))
PYEOF
)

case "$PROVIDER" in
  bit)
    BASE_URL="https://maas.bit.edu.cn/v1"
    AVAILABLE="deepseek-v4-flash-0910 deepseek-v4-flash DeepSeek-V3.2 glm-4.6 qwen3-32b"
    ;;
  deepseek)
    BASE_URL="https://api.deepseek.com"
    AVAILABLE="deepseek-v4-flash deepseek-v4-pro deepseek-flash"
    ;;
  *)
    echo "未知平台：${PROVIDER}（preferences.json 里只支持 bit / deepseek）" >&2
    exit 1
    ;;
esac

# ---------- 取密钥 ----------
# 依次尝试：环境变量 -> 钥匙串 -> 隐藏输入。
# 注意：这里绝不把 stderr 丢进 /dev/null —— 钥匙串被 ACL 拦住时系统会弹授权框
# 或在终端要登录密码，把提示藏起来会变成「盲输且没有任何反馈」。
KEY=""
KEY_SOURCE=""
KEY_FROM_KEYCHAIN=""

# 1) 环境变量
if [[ -n "${ONTOGPT_API_KEY:-}" ]]; then
  KEY="$ONTOGPT_API_KEY"
  KEY_SOURCE="环境变量 ONTOGPT_API_KEY"
fi

# 2) 钥匙串。用 perl 的 alarm 做超时（macOS 没有 timeout 命令），
#    < /dev/null 防止它在终端里等密码而挂死。
#
#    先读启动器自己的专用条目；没有再退回工作台的共用条目。
#    为什么不用共用条目当默认：工作台那条 local.ontology-studio.bit-maas 是
#    「北理 / DeepSeek 两个平台共用一格」，后存的会覆盖先存的。一旦工作台里
#    存了北理密钥，本启动器就会把北理密钥发到 api.deepseek.com —— 报错和
#    「密钥填错」一模一样，很难查。专用条目把这个交叉污染彻底隔开。
_KC_TIMEOUT=20
_kc_read() {  # $1 = keychain service name，成功则输出密钥，失败输出空
  local _out=""
  if command -v perl >/dev/null 2>&1; then
    _out="$(perl -e 'alarm shift; exec @ARGV' "$_KC_TIMEOUT" \
      security find-generic-password -s "$1" -a "$KEYCHAIN_ACCOUNT" -w \
      2>"$_kc_err" </dev/null)" || _out=""
  else
    _out="$(security find-generic-password -s "$1" -a "$KEYCHAIN_ACCOUNT" -w \
      2>"$_kc_err" </dev/null)" || _out=""
  fi
  printf '%s' "$_out"
}

if [[ -z "$KEY" ]]; then
  _kc_err="$(mktemp -t ontogpt_kc)"
  _kc_val="$(_kc_read "$KEYCHAIN_SERVICE")"
  if [[ -n "$_kc_val" ]]; then
    KEY="$_kc_val"
    KEY_SOURCE="macOS 钥匙串（${KEYCHAIN_SERVICE}）"
    KEY_FROM_KEYCHAIN=1
  else
    _kc_val="$(_kc_read "$KEYCHAIN_FALLBACK_SERVICE")"
    if [[ -n "$_kc_val" ]]; then
      KEY="$_kc_val"
      KEY_SOURCE="macOS 钥匙串（${KEYCHAIN_FALLBACK_SERVICE}，工作台共用条目）"
      KEY_FROM_KEYCHAIN=1
      echo "提示：读到的是工作台共用条目。" >&2
      echo "      那一格是北理 / DeepSeek 共用的，存另一个平台时会被覆盖。" >&2
      echo "      若调模型报 401，跑一次 --save-key 存进本启动器的专用条目即可：" >&2
      echo "      ${KEYCHAIN_SERVICE}" >&2
    else
      echo "提示：钥匙串没读到密钥，命令输出如下 ——" >&2
      sed 's/^/      /' "$_kc_err" >&2
      echo "      若是弹了授权框，点「允许」后重跑本脚本；" >&2
      echo "      想一劳永逸不再弹框：bash $0 --save-key" >&2
    fi
  fi
  rm -f "$_kc_err"
fi

# ---------- 密钥形态判定 ----------
# 为什么必须有这一步：写入后的「回读校验」只能证明「写入 == 读出」，
# 证明不了密钥本身是对的。实测踩过：钥匙串里被存进了一整条命令行，
# 回读校验照样通过，直到调模型才报 `api key: ****-key is invalid`。
key_sk_count() { printf '%s' "$1" | grep -o 'sk-' | wc -l | tr -d ' ' || true; }

key_shape_of() {  # $1 = 要描述的值
  printf '  长度=%s  前 4 位=%s  后 4 位=%s  "sk-" 出现 %s 次\n' \
    "${#1}" "${1:0:4}" "${1: -4}" "$(key_sk_count "$1")"
}

key_shape_ok() {  # 形态像不像一个真密钥
  [[ "$1" == sk-* ]] && [[ ${#1} -ge 20 ]] && [[ "$(key_sk_count "$1")" -le 1 ]]
}

key_looks_like_command() {  # 误把命令当密钥粘进来（密钥不含空格）
  [[ "$1" == *" "* ]] || [[ "$1" == bash* ]] || [[ "$1" == *run-web-ontogpt* ]]
}

# 只想查不改
if [[ "${KEY_INFO:-}" == "1" ]]; then
  echo "当前密钥形态（只显示首尾，中间不打印）："
  if [[ -n "$KEY" ]]; then key_shape_of "$KEY"; else echo "  （没有读到密钥）"; fi
  exit 0
fi

# ---------- 需要时向用户要密钥 ----------
# 只在两种情况问：① 手里没有；② 手里那份形态不对（例如存进了一整条命令）。
# 全程只有一个提示符 —— 之前设计了「覆盖确认 + 形态确认」两个连续提示符，
# 用户把密钥粘到了第二个，被当成「不是 yes」取消了，容易误伤。
# --save-key 一定走这里：它存在的意义就是换一份密钥。
OLD_KEY="$KEY"
OLD_OK=""
if [[ -n "$OLD_KEY" ]] && key_shape_ok "$OLD_KEY"; then OLD_OK=1; fi

NEED_NEW=""
if [[ "${SAVE_KEY:-}" == "1" ]]; then
  NEED_NEW=1
elif [[ -z "$OLD_OK" ]]; then
  NEED_NEW=1
fi

if [[ -n "$NEED_NEW" ]]; then
  if [[ -n "$OLD_KEY" && -z "$OLD_OK" ]]; then
    {
      echo
      echo "⚠️  已有一份密钥，但形态不对（来源：${KEY_SOURCE}）："
      key_shape_of "$OLD_KEY"
      if key_looks_like_command "$OLD_KEY"; then
        echo "    这看着是一条命令，不是密钥 —— 多半是把命令行粘进了密钥提示符。"
        echo "    密钥本身是 sk- 开头的一长串字符，不含空格、不含 bash。"
      else
        echo "    正常密钥应以 sk- 开头、长约 35 个字符、且只出现一次 sk-。"
      fi
      echo
    } >&2
  fi

  if [[ -n "$OLD_OK" ]]; then
    echo "当前已有一份密钥，形态如下："
    key_shape_of "$OLD_KEY"
    echo "直接回车 = 保留它；粘贴新密钥回车 = 覆盖它。"
  else
    echo "请粘贴 ${PROVIDER} 平台的 API 密钥（输入不回显，直接回车放弃）："
  fi

  for _try in 1 2 3; do
    _in=""
    read -r -s _in || _in=""
    echo
    if [[ -z "$_in" ]]; then
      if [[ -n "$OLD_OK" ]]; then
        KEY="$OLD_KEY"
        echo "已保留原密钥。"
        break
      fi
      echo "没有密钥就无法调用模型，退出。" >&2
      exit 1
    fi
    if [[ -n "${FORCE_KEY:-}" ]] || key_shape_ok "$_in"; then
      KEY="$_in"
      KEY_SOURCE="手动输入（仅本次进程，不落盘、不入命令行参数）"
      break
    fi
    {
      echo "⚠️  这一份还是不对："
      key_shape_of "$_in"
      if key_looks_like_command "$_in"; then
        echo "    粘进来的是一条命令，不是密钥。请去 DeepSeek 平台复制密钥本身。"
      else
        echo "    密钥应以 sk- 开头、长约 35 个字符、只出现一次 sk-。"
        echo "    常见错法：复制时多选了前后内容，或粘了两遍。"
      fi
      if [[ "$_try" -lt 3 ]]; then
        echo "    再试一次（输入不回显）："
      else
        echo "    连续 3 次不对，退出。"
      fi
    } >&2
  done
  [[ -n "$KEY" ]] || exit 1
fi

KEY_SK_COUNT="$(key_sk_count "$KEY")"

if [[ "${SAVE_KEY:-}" == "1" ]]; then
  # -U 覆盖写入，-A 允许任意程序读取、不再弹授权框（这样以后才不用每次输入）。
  # 两点如实说明：
  #   1) 密钥会作为参数传给 security，那一瞬间能在 ps 里看到（本机、瞬时）。
  #   2) -A 比默认 ACL 宽松：之后本机任何程序都能静默读走它。
  # 不想接受这两点就别用 --save-key，走隐藏输入兜底即可。
  if security add-generic-password -U -A -s "$KEYCHAIN_SERVICE" -a "$KEYCHAIN_ACCOUNT" -w "$KEY"; then
    echo "已写入钥匙串：$KEYCHAIN_SERVICE"
    # 立刻回读校验，确认「以后真的不用再输」不是空话。
    # 注意把 stderr 留在一个临时文件里而不是丢进 /dev/null —— 钥匙串操作
    # 的提示信息（授权框、权限不足）必须让用户看见，否则就是盲目折腾。
    _v_err="$(mktemp -t ontogpt_kc_v)"
    _verify="$(security find-generic-password -s "$KEYCHAIN_SERVICE" -a "$KEYCHAIN_ACCOUNT" -w 2>"$_v_err" || true)"
    if [[ "$_verify" == "$KEY" ]]; then
      echo "回读校验通过：以后直接跑本脚本就会自动读取，不用再输入密钥。"
      echo "（密钥形态：$(printf '长度=%s 前 4 位=%s 后 4 位=%s' "${#KEY}" "${KEY:0:4}" "${KEY: -4}")）"
    else
      echo "警告：写入后回读不一致（读到 ${#_verify} 字符，应为 ${#KEY} 字符）。" >&2
      sed 's/^/      /' "$_v_err" >&2
      echo "      请把上面这几行贴给助手看。" >&2
    fi
    rm -f "$_v_err"
    echo "注意：-A 使该条目对本机所有程序可读，比默认 ACL 宽松。"
  else
    echo "写入钥匙串失败，密钥未保存（本次仍可用，只是下次要重新输入）。" >&2
  fi
  echo
fi

# --save-key 只保存、不启动：避免和正在跑的服务抢 8000 端口造成误解
if [[ "${SAVE_KEY:-}" == "1" ]]; then
  echo "密钥已处理完。启动服务：bash $0"
  exit 0
fi

# ---------- 组模型列表：当前模型排第一，其余跟在后面 ----------
read -r -a _avail <<< "$AVAILABLE"
_ordered=("$MODEL")
for _m in "${_avail[@]}"; do
  [[ "$_m" == "$MODEL" ]] && continue
  _ordered+=("$_m")
done
_prefixed=()
for _m in "${_ordered[@]}"; do _prefixed+=("openai/$_m"); done
IFS=','; ONTOGPT_WEBAPP_MODELS="${_prefixed[*]}"; unset IFS

# ---------- DRY_RUN：只打印配置，不启动服务 ----------
if [[ -n "${DRY_RUN:-}" ]]; then
  echo "[DRY_RUN] 平台=$PROVIDER 模型=$MODEL"
  echo "[DRY_RUN] OPENAI_API_BASE=$BASE_URL"
  echo "[DRY_RUN] 密钥长度=${#KEY}（来源：${KEY_SOURCE}）"
  echo "[DRY_RUN] 密钥形态：前 4 位=${KEY:0:4} 后 4 位=${KEY: -4} 'sk-' 出现 ${KEY_SK_COUNT:-0} 次"
  echo "[DRY_RUN] ONTOGPT_WEBAPP_MODELS=$ONTOGPT_WEBAPP_MODELS"
  exit 0
fi

# ---------- 端口占用检查（uvicorn 起的进程要先用 Ctrl+C 停掉）----------
if lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  echo "端口 $PORT 已被占用，web-ontogpt 起不来。" >&2
  echo "多半是上一次的服务还在跑，回到那个终端按 Ctrl+C，或执行：" >&2
  echo "  pkill -f 'ontogpt.webapp.main'" >&2
  exit 1
fi

# ---------- 启动 ----------
source "$CONDA_SH"
conda activate ontogpt
cd "$WATCH_DIR"

echo "=================================================="
echo " 平台      : $PROVIDER"
echo " 模型      : ${MODEL}（下拉框已置顶）"
echo " 接口      : $BASE_URL"
echo " 密钥来源  : $KEY_SOURCE"
echo " 监视目录  : $WATCH_DIR"
echo " 访问地址  : http://127.0.0.1:$PORT"
echo "=================================================="
echo

export OPENAI_API_KEY="$KEY"
export OPENAI_API_BASE="$BASE_URL"
export ONTOGPT_WEBAPP_MODELS

exec web-ontogpt
