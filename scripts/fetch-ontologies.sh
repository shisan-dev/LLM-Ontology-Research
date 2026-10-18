#!/usr/bin/env bash
# 历史 OntoGPT/SPIRES 复现工具；当前 Studio 不需要运行。用途与副作用见 scripts/README.md。
# fetch-ontologies.sh
#
# 预下载 / 体检 ontogpt 做实体归一化（grounding）时需要的 OBO sqlite 本体库。
#
# 背景：ontogpt 在抽取完成后会对实体做归一化，按 schema 里声明的
#     annotations:
#       annotators: sqlite:obo:chebi, sqlite:obo:envo, ...
# 由 oaklib 从 https://semanticsql.berkeleybop.io/<本体>.db.gz 下载 sqlite 库，
# 缓存到 ~/.data/oaklib/。这条路上有两个坑：
#
#   1) 下载发生在 **HTTP 请求内部**，而且 pystow 传的 download_kwargs 里
#      **没有 timeout** —— 页面会长时间无响应，看起来像"点了没反应"。
#   2) 站点在 Cloudflare 后面。短时间大量下载会被封锁，返回一个 ~4.5KB 的
#      HTML 错误页。pystow 不校验内容，直接命名为 <本体>.db.gz；gunzip 失败
#      后留下一个 **0 字节的 <本体>.db**。pystow 的判断是
#          if gunzipped_path.is_file() and not force: return gunzipped_path
#      也就是说下次它认为"已经下好了"，**永远不再重下**，从此永久坏掉。
#      两种症状：
#        gzip.BadGzipFile: Not a gzipped file (b'<!')
#        sqlite3.OperationalError: no such table: statements
#
#   本脚本把「下载」和「校验」都挪到请求之外：下载后验证 gzip 完整性、
#   解开后验证 sqlite 里真的有 statements 表，通过才放到 pystow 认的路径上。
#   为了省空间，只保留 .db、不留 .gz（pystow 见到 .db 就直接复用，不再要 .gz）。
#
# 用法：
#   bash scripts/fetch-ontologies.sh --check                 # 体检缓存，不改动
#   bash scripts/fetch-ontologies.sh --clean                 # 清除损坏条目（先自动备份）
#   bash scripts/fetch-ontologies.sh --schema drug           # 下载该 schema 需要的全部本体
#   bash scripts/fetch-ontologies.sh --only envo,opmi        # 只下指定本体
#   bash scripts/fetch-ontologies.sh --list                  # 列出"schema -> 需要哪些本体"
#   ONTOGPT_ENV=/path bash scripts/fetch-ontologies.sh --check
#
# 环境变量：
#   ONTOGPT_ENV     conda 环境路径（默认见下）
#   OAKLIB_CACHE    缓存目录（默认 $HOME/.data/oaklib）
#   SEMSQL_URL_BASE 下载源（默认 https://semanticsql.berkeleybop.io）
#
# 维护提醒：本机是 macOS 自带的 bash 3.2，**不支持 mapfile**；
#   另外 `$VAR` 后面紧跟中文会被吃进变量名（set -u 下报 unbound variable），
#   引用变量一律写成 `${VAR}`。

set -euo pipefail

ONTOGPT_ENV="${ONTOGPT_ENV:-/opt/homebrew/Caskroom/miniconda/base/envs/ontogpt}"
CACHE_DIR="${OAKLIB_CACHE:-$HOME/.data/oaklib}"
URL_BASE="${SEMSQL_URL_BASE:-https://semanticsql.berkeleybop.io}"
MIN_FREE_GB="${MIN_FREE_GB:-3}"

if [[ ! -x "$ONTOGPT_ENV/bin/python" ]]; then
  echo "找不到环境：$ONTOGPT_ENV" >&2
  echo "请用 ONTOGPT_ENV=... 指定 conda 环境路径" >&2
  exit 1
fi
PY="$ONTOGPT_ENV/bin/python"
TEMPLATES_DIR="$("$PY" -c 'import os,ontogpt.templates; print(os.path.dirname(ontogpt.templates.__file__))' 2>/dev/null || echo "")"
if [[ -z "$TEMPLATES_DIR" || ! -d "$TEMPLATES_DIR" ]]; then
  echo "找不到 ontogpt 的 templates 目录" >&2
  exit 1
fi

mkdir -p "$CACHE_DIR"

# ---------- 校验工具 ----------
# 是不是合法的 gzip（魔数 1f 8b）
is_gzip() {
  [[ -f "$1" ]] || return 1
  [[ "$(head -c 2 "$1" 2>/dev/null | od -An -tx1 | tr -d ' \n')" == "1f8b" ]]
}

# 是不是能用的 OAK sqlite 库（有 statements 表）
is_oak_db() {
  [[ -f "$1" ]] || return 1
  [[ "$(head -c 15 "$1" 2>/dev/null)" == "SQLite format 3" ]] || return 1
  "$PY" - "$1" <<'PYEOF' >/dev/null 2>&1
import sqlite3, sys
con = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
try:
    n = con.execute(
        "select count(*) from sqlite_master where type='table' and name='statements'"
    ).fetchone()[0]
finally:
    con.close()
sys.exit(0 if n else 1)
PYEOF
}

# 这个文件是不是 Cloudflare 的封锁页
is_block_page() {
  [[ -f "$1" ]] || return 1
  head -c 400 "$1" 2>/dev/null | grep -qE "Cloudflare|<!DOCTYPE html>" 
}

human() { du -h "$1" 2>/dev/null | awk '{print $1}'; }

check_disk() {
  local free; free="$(df -g "$CACHE_DIR" 2>/dev/null | awk 'NR==2{print $4}')"
  if [[ -n "$free" && "$free" -lt "$MIN_FREE_GB" ]]; then
    echo "⚠️  磁盘只剩 ${free} GB，建议先删掉不再需要的 <本体>.db 再继续。" >&2
  fi
}

# ---------- 体检 / 清理 ----------
# 遍历缓存目录，把条目分成 好 / 坏 两类
scan_cache() {
  local good=0 bad=0
  local f base name
  shopt -s nullglob
  for f in "$CACHE_DIR"/*.db "$CACHE_DIR"/*.db.gz; do
    base="$(basename "$f")"
    name="${base%.gz}"
    name="${name%.db}"
    if [[ "$base" == *.db.gz ]]; then
      # 有 .db 就不需要 .gz 了；只有孤立 .gz 才关心
      [[ -f "$CACHE_DIR/$name.db" ]] && continue
      if is_gzip "$f"; then
        printf '  ⚠️  %-24s 孤立压缩包（可解压后删掉，省空间）  %s\n' "$base" "$(human "$f")"
        good=$((good + 1))
      else
        printf '  ❌ %-24s 不是 gzip%s  %s\n' "$base" \
          "$(is_block_page "$f" && echo '（Cloudflare 封锁页）' || echo '')" "$(human "$f")"
        bad=$((bad + 1))
      fi
    else
      if is_oak_db "$f"; then
        printf '  ✅ %-24s 可用  %s\n' "$base" "$(human "$f")"
        good=$((good + 1))
      else
        printf '  ❌ %-24s 不是可用的 OAK sqlite（大小 %s）\n' "$base" "$(human "$f")"
        bad=$((bad + 1))
      fi
    fi
  done
  shopt -u nullglob
  echo
  echo "  可用条目：$good    损坏条目：$bad"
  echo "  缓存目录：${CACHE_DIR}（合计 $(du -sh "$CACHE_DIR" 2>/dev/null | awk '{print $1}')）"
  echo "  磁盘剩余：$(df -h "$CACHE_DIR" 2>/dev/null | awk 'NR==2{print $4}')"
  return 0
}

clean_cache() {
  local q; q="$(mktemp -d -t oaklib_bad)"
  local n=0 f base name
  shopt -s nullglob
  for f in "$CACHE_DIR"/*.db.gz "$CACHE_DIR"/*.db; do
    base="$(basename "$f")"
    name="${base%.gz}"
    name="${name%.db}"
    if [[ "$base" == *.db.gz ]]; then
      [[ -f "$CACHE_DIR/$name.db" ]] && continue
      is_gzip "$f" && continue
    else
      is_oak_db "$f" && continue
    fi
    cp -p "$f" "$q/" 2>/dev/null || true
    rm -f "$f"
    echo "  已移除损坏条目：$base"
    n=$((n + 1))
  done
  shopt -u nullglob
  if [[ "$n" -gt 0 ]]; then
    echo "  共移除 ${n} 个（原始内容备份在 ${q}）"
    echo "  下一步：bash $0 --schema <你用的 template> 重新下载"
  else
    echo "  没有发现损坏条目。"
    rmdir "$q" 2>/dev/null || true
  fi
}

# ---------- 下载 ----------
fetch_one() {
  local o="$1"
  local db="$CACHE_DIR/$o.db"
  if is_oak_db "$db"; then
    printf '  ✅ %-12s 已存在且可用，跳过  %s\n' "$o" "$(human "$db")"
    return 0
  fi
  # 清掉可能的 0 字节残留 / 半成品，否则 pystow 会误判"已下好"
  rm -f "$db" "$CACHE_DIR/.$o.db.part" "$CACHE_DIR/.$o.db.gz.part" "$CACHE_DIR/$o.db.gz"

  printf '  ⬇️  %-12s 下载中 … ' "$o"
  local tmp="$CACHE_DIR/.$o.db.gz.part"
  if ! curl -fL --retry 5 --retry-delay 3 --connect-timeout 20 --max-time 1800 \
       -A "oaklib" -o "$tmp" "$URL_BASE/$o.db.gz" 2>/dev/null; then
    printf '\r  ❌ %-12s 下载失败（网络 / 404）\n' "$o"
    rm -f "$tmp"
    return 1
  fi

  if ! is_gzip "$tmp"; then
    printf '\r  ❌ %-12s 返回的不是 gzip' "$o"
    if is_block_page "$tmp"; then
      printf '（Cloudflare 封锁页，等几分钟重试）\n'
    else
      printf '（%s 字节）\n' "$(stat -f%z "$tmp" 2>/dev/null || echo 0)"
    fi
    rm -f "$tmp"
    return 1
  fi

  printf '\r  🔧 %-12s 校验中 … ' "$o"
  local part="$CACHE_DIR/.$o.db.part"
  rm -f "$part"
  if ! gunzip -c "$tmp" > "$part" 2>/dev/null; then
    printf '\r  ❌ %-12s 解压失败（压缩包损坏）\n' "$o"
    rm -f "$tmp" "$part"
    return 1
  fi
  if ! is_oak_db "$part"; then
    printf '\r  ❌ %-12s 解压后不是有效的 OAK 库（缺 statements 表）\n' "$o"
    rm -f "$tmp" "$part"
    return 1
  fi
  mv "$part" "$db"
  rm -f "$tmp"   # 只留 .db：pystow 见到 .db 就直接复用，不再需要 .gz
  printf '\r  ✅ %-12s 就绪  %s\n' "$o" "$(human "$db")"
}

# ---------- schema -> 本体清单 ----------
# 所有模板只 import core，且 core 不含 annotators 声明，所以扫这两个文件即为全集。
schema_ontologies() {
  local name="$1"
  local f="$TEMPLATES_DIR/$name.yaml"
  if [[ ! -f "$f" ]]; then
    echo "找不到 schema：$f" >&2
    return 1
  fi
  { grep -ohE "sqlite:obo:[A-Za-z0-9_]+" "$f" 2>/dev/null || true
    grep -ohE "sqlite:obo:[A-Za-z0-9_]+" "$TEMPLATES_DIR/core.yaml" 2>/dev/null || true
  } | sed 's|^sqlite:obo:||' | sort -u
}

cmd_list() {
  printf '%-34s %s\n' "schema" "需要的本体（sqlite:obo:*）"
  printf '%-34s %s\n' "------" "----------------------"
  local f name onto n
  shopt -s nullglob
  for f in "$TEMPLATES_DIR"/*.yaml; do
    name="$(basename "$f" .yaml)"
    [[ "$name" == "core" ]] && continue
    onto="$(schema_ontologies "$name" | tr '\n' ',' | sed 's/,$//')"
    [[ -z "$onto" ]] && onto="(无需 grounding)"
    n="$(schema_ontologies "$name" | wc -l | tr -d ' ')"
    printf '%-34s %2s 个：%s\n' "$name" "$n" "$onto"
  done
  shopt -u nullglob
}

# ---------- 入口 ----------
MODE=""; SCHEMA=""; ONLY=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --check)   MODE=check ;;
    --clean)   MODE=clean ;;
    --list)    MODE=list ;;
    --schema)  MODE=schema; SCHEMA="${2:-}"; shift ;;
    --only)    MODE=only;   ONLY="${2:-}"; shift ;;
    -h|--help) sed -n '2,38p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "未知参数：$1（用 -h 看用法）" >&2; exit 2 ;;
  esac
  shift
done

echo "==> 环境    ：$ONTOGPT_ENV"
echo "==> 缓存目录：$CACHE_DIR"
if [[ "$MODE" != "list" ]]; then
  echo "==> 下载源  ：$URL_BASE"
fi
echo

case "$MODE" in
  check)
    scan_cache
    ;;
  clean)
    clean_cache
    echo
    scan_cache
    ;;
  list)
    cmd_list
    ;;
  schema)
    [[ -n "$SCHEMA" ]] || { echo "--schema 后面要给 template 名" >&2; exit 2; }
    ONTOS=()
    while IFS= read -r _o; do
      [[ -n "$_o" ]] && ONTOS[${#ONTOS[@]}]="$_o"
    done < <(schema_ontologies "$SCHEMA") || exit 1
    if [[ "${#ONTOS[@]}" -eq 0 ]]; then
      echo "schema '$SCHEMA' 没有声明任何 sqlite:obo:* 标注器，无需下载。"
      exit 0
    fi
    echo "schema '$SCHEMA' 需要 ${#ONTOS[@]} 个本体：${ONTOS[*]}"
    echo
    check_disk
    fail=0
    for o in "${ONTOS[@]}"; do
      fetch_one "$o" || fail=$((fail + 1))
    done
    echo
    if [[ "$fail" -eq 0 ]]; then
      echo "全部就绪。"
    else
      echo "有 $fail 个没下成功（多半是 Cloudflare 限流）。等几分钟重跑同一条命令即可，"
      echo "已下好的会自动跳过。"
    fi
    echo "缓存合计：$(du -sh "$CACHE_DIR" 2>/dev/null | awk '{print $1}')    磁盘剩余：$(df -h "$CACHE_DIR" 2>/dev/null | awk 'NR==2{print $4}')"
    ;;
  only)
    [[ -n "$ONLY" ]] || { echo "--only 后面要给逗号分隔的本体名，如 envo,opmi" >&2; exit 2; }
    IFS=',' read -r -a ONTOS <<< "$ONLY"
    check_disk
    fail=0
    for o in "${ONTOS[@]}"; do
      fetch_one "$o" || fail=$((fail + 1))
    done
    echo
    [[ "$fail" -eq 0 ]] && echo "全部就绪。" || echo "有 $fail 个没下成功，稍后重跑即可。"
    echo "缓存合计：$(du -sh "$CACHE_DIR" 2>/dev/null | awk '{print $1}')    磁盘剩余：$(df -h "$CACHE_DIR" 2>/dev/null | awk 'NR==2{print $4}')"
    ;;
  *)
    echo "请指定操作，例如：bash $0 --check    （用 -h 看完整用法）" >&2
    exit 2
    ;;
esac
