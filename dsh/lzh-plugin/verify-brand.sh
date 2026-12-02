#!/usr/bin/env bash
# T-125 品牌与外来词闸门（一条命令）：
#   清端口 → 构建 → 落 product profile → 起内核(+梨侧后端) → Playwright 穷举扫描 → 分类 A/B/C → 与基线比对 → 收进程
#
# 退出码：0 = 没有新增泄漏；1 = 有新增泄漏（或起不来）；2 = 用法错误。
#
# 判定口径（用户定性：做完之后只有梨最好食）：
#   A 品牌泄漏   DSH / dsh / DeepSeek Harness / 本地构建 / deepseek-harness / 内核版本号
#   B 内部术语   profile / bundle / cordis / 座位 / tool-face / gate / LZH_* 变量名
#   C 商业残留   订阅 / 套餐 / 余额 / 充值 / 配额 / 账号 / 登录 / API Key 购买
# 三个数字：通过 = 基线内已知残留（放行）；警告 = 基线里已不存在（可收紧）；失败 = 本次新增 → 退出码 1。
#
# 用法：
#   sh dsh/lzh-plugin/verify-brand.sh                     # 判定（有新增即红）
#   sh dsh/lzh-plugin/verify-brand.sh --update-baseline   # 把当前命中写成新基线（清掉存量后收紧用）
#
# 可用环境变量覆盖：DSH_SRC / DSH_HOME / T125_OUT / LZH_BRAND_PROFILE / LZH_BRAND_API_PORT / NODE
# 端口纪律：内核用 3080（本脚本独占，跑完收掉）；梨侧后端用 8027（默认），**不碰用户的 8000 / 5200**。
set -u
unset http_proxy https_proxy all_proxy

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
DSH_SRC="${DSH_SRC:-G:/梨最好食/.dsh-probe/deepseek-harness-dsh-v0.2.1-rc.3}"
DSH_HOME="${DSH_HOME:-G:/梨最好食/.dsh-probe/dsh-home}"
OUT="${T125_OUT:-G:/梨最好食/.dsh-probe/t125}"
PROFILE="${LZH_BRAND_PROFILE:-lzh-ui}"
API_PORT="${LZH_BRAND_API_PORT:-8027}"
API="http://127.0.0.1:$API_PORT"
THREADS_SRC="$DSH_HOME/profiles/lzh-app/node_modules/@kyf-eng/dsh-threads"
UPDATE_BASELINE=""
for arg in "$@"; do
  case "$arg" in
    --update-baseline) UPDATE_BASELINE="--update-baseline" ;;
    *) echo "未知参数: $arg"; exit 2 ;;
  esac
done

if [ -z "${NODE:-}" ]; then
  if command -v node >/dev/null 2>&1; then NODE=$(command -v node); else NODE="/c/Program Files/nodejs/node.exe"; fi
fi

mkdir -p "$OUT"
BOOT_LOG="$OUT/boot.log"
BACKEND_LOG="$OUT/backend.log"
rm -f "$BOOT_LOG"
KPID=""
BPID=""

say() { echo ""; echo "== $* =="; }

free_port() {
  port="$1"
  pids=$(netstat -ano | grep -i LISTENING | grep -E "[:.]$port[[:space:]]" | awk '{print $NF}' | sort -u)
  for pid in $pids; do
    case "$pid" in ''|*[!0-9]*) continue ;; esac
    echo "  :$port 仍被 PID $pid 占用 → taskkill /F"
    cmd //c taskkill //F //T //PID "$pid" >/dev/null 2>&1
  done
}
port_up() { python -c "
import socket, sys
s = socket.socket()
try:
    s.connect(('127.0.0.1', int(sys.argv[1]))); s.close()
except Exception:
    sys.exit(1)
" "$1"; }

say "清理残留进程（3080）"
free_port 3080
echo "  done"

say "构建 lib/client.js"
( cd "$HERE" && "$NODE" build.mjs ) || { echo "  构建失败"; exit 1; }

fspath() { printf '%s' "$1" | sed 's#^/\([a-zA-Z]\)/#\1:/#'; }
winpath() { printf '%s' "$1" | sed 's#^/\([a-zA-Z]\)/#\1:/#' | tr '/' '\\'; }

say "落 profile：$DSH_HOME/profiles/$PROFILE"
PROFILE_DIR="$DSH_HOME/profiles/$PROFILE"
mkdir -p "$PROFILE_DIR"
sed "s#__REPO__#$(fspath "$REPO")#g" "$HERE/profile/package.json" > "$PROFILE_DIR/package.json"
cp "$HERE/profile/cordis.yml" "$PROFILE_DIR/cordis.yml"
cp "$HERE/profile/cordis.patch.yml" "$PROFILE_DIR/cordis.patch.yml"
echo "  package.json / cordis.yml / cordis.patch.yml 已写入"

remove_link() {
  dst="$1"
  [ -e "$dst" ] || return 0
  cmd //c rmdir "$(winpath "$dst")" >/dev/null 2>&1
  if [ -e "$dst" ]; then rm -rf "$dst"; fi
  return 0
}
link_dir() {
  dst="$1"; src="$2"
  mkdir -p "$(dirname "$dst")"
  remove_link "$dst"
  cmd //c mklink //J "$(winpath "$dst")" "$(winpath "$src")" >/dev/null 2>&1
  if [ -e "$dst" ]; then echo "  junction: $dst"; else echo "  junction 不可用，退化为复制: $dst"; cp -r "$src" "$dst"; fi
}
link_dir "$PROFILE_DIR/node_modules/@lzh/lzh-plugin" "$HERE"
link_dir "$PROFILE_DIR/node_modules/@kyf-eng/dsh-threads" "$THREADS_SRC"

say "启动内核（profile $PROFILE）"
cd "$DSH_SRC" || { echo "  DSH_SRC 不存在: $DSH_SRC"; exit 1; }
DSH_HOME="$DSH_HOME" DSH_CLIENT_COMMIT_HASH=0000000 "$NODE" apps/cli/lib/bin.js --profile "$PROFILE" --no-open > "$BOOT_LOG" 2>&1 &
KPID=$!
cleanup() {
  if [ -n "$KPID" ]; then cmd //c taskkill //F //T //PID "$KPID" >/dev/null 2>&1; fi
  if [ -n "$BPID" ]; then
    cmd //c taskkill //F //T //PID "$BPID" >/dev/null 2>&1
    free_port "$API_PORT" >/dev/null 2>&1
  fi
  free_port 3080 >/dev/null 2>&1
}
trap cleanup EXIT INT TERM

URL=""
for i in $(seq 1 60); do
  sleep 2
  if grep -q "dsh web: http" "$BOOT_LOG" 2>/dev/null; then
    URL=$(grep -o "http://127.0.0.1:[0-9]*/?token=[A-Za-z0-9_-]*" "$BOOT_LOG" | head -1)
    break
  fi
done
if [ -z "$URL" ]; then
  echo "  起不来（60 次轮询没有拿到 URL），日志尾部："
  tail -25 "$BOOT_LOG"
  exit 1
fi
echo "  就绪: $(echo "$URL" | sed 's/token=.*/token=***/')"
KPORT=$(echo "$URL" | sed -E 's#^http://[^:]+:([0-9]+)/.*#\1#')

say "梨侧后端（$API_PORT，不碰用户的 8000）"
api_ok() { curl -s --max-time 3 "$API/api/novel/list" | grep -q '"code":0'; }
if api_ok; then
  echo "  $API_PORT 上已有可用后端，直接复用"
else
  ( cd "$REPO/backend" && LZH_CORS_ORIGIN_PORTS="5200,$KPORT" python -m uvicorn app.main:app --port "$API_PORT" --loop asyncio > "$BACKEND_LOG" 2>&1 ) &
  BPID=$!
  READY=0
  for i in $(seq 1 45); do
    sleep 2
    if api_ok; then READY=1; break; fi
  done
  if [ "$READY" != "1" ]; then
    echo "  后端起不来（数据面降级：界面会走空态/错误态），日志尾部："
    tail -12 "$BACKEND_LOG"
    echo "  仍继续扫描（错误态本身也是要扫的一面）"
  fi
fi
CODE=$(curl -s -o /dev/null -w "%{http_code}" --max-time 10 -X OPTIONS \
  -H "Origin: http://127.0.0.1:$KPORT" -H "Access-Control-Request-Method: GET" \
  -H "Access-Control-Request-Headers: content-type" "$API/api/novel/list")
echo "  预检（Origin=内核端口 $KPORT）: $CODE"

say "Playwright 穷举扫描（A/B/C）"
"$NODE" "$HERE/tools/verify-brand.mjs" "$REPO" "$URL" "$OUT" "$API" $UPDATE_BASELINE
RC=$?
say "退出码 $RC"
exit $RC
