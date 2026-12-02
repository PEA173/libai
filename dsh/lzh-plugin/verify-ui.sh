#!/usr/bin/env bash
# 一条命令跑完界面切片验证：
#   清端口 → 构建 → 落 profile → 起内核 → Playwright 抓图 + 断言 → 收进程
# 退出码：0 = 全部断言通过；1 = 有断言失败或起不来。
#
# 用法：sh dsh/lzh-plugin/verify-ui.sh
# 可用环境变量覆盖：DSH_SRC / DSH_HOME / T102_OUT / NODE
set -u
unset http_proxy https_proxy all_proxy

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
DSH_SRC="${DSH_SRC:-G:/梨最好食/.dsh-probe/deepseek-harness-dsh-v0.2.1-rc.3}"
DSH_HOME="${DSH_HOME:-G:/梨最好食/.dsh-probe/dsh-home}"
OUT="${T102_OUT:-G:/梨最好食/.dsh-probe/t102}"
PROFILE="${LZH_UI_PROFILE:-lzh-ui}"   # 可用 LZH_UI_PROFILE 指定另一个 profile（验"首次启动"用）
THREADS_SRC="$DSH_HOME/profiles/lzh-app/node_modules/@kyf-eng/dsh-threads"

if [ -z "${NODE:-}" ]; then
  if command -v node >/dev/null 2>&1; then NODE=$(command -v node); else NODE="/c/Program Files/nodejs/node.exe"; fi
fi

mkdir -p "$OUT"
BOOT_LOG="$OUT/boot.log"
rm -f "$BOOT_LOG"
KPID=""
BPID=""

say() { echo ""; echo "== $* =="; }

# 1) 清掉可能残留的旧内核进程（端口占用会造成误判）
free_port() {
  port="$1"
  pids=$(netstat -ano | grep -i LISTENING | grep -E "[:.]$port[[:space:]]" | awk '{print $NF}' | sort -u)
  for pid in $pids; do
    case "$pid" in ''|*[!0-9]*) continue ;; esac
    echo "  :$port 仍被 PID $pid 占用 → taskkill /F"
    cmd //c taskkill //F //PID "$pid" >/dev/null 2>&1
  done
}
say "清理残留进程（3080 / 5201）"
free_port 3080
free_port 5201
echo "  done"

# 2) 构建（源码 → 宿主可加载产物）
say "构建 lib/client.js"
( cd "$HERE" && "$NODE" build.mjs ) || { echo "  构建失败"; exit 1; }

# MSYS 里可能没有 cygpath：自己转路径（mklink 只认反斜杠绝对路径，JSON 里用正斜杠）
# 注意：这两个助手必须在**首次使用之前**定义 —— 否则 bash 顺序执行会报 "fspath: command not found"，
#       而 JSON 里的 __REPO__ 替换会静默失败（曾经踩过，见 T-102 报告）。
fspath() {
  printf '%s' "$1" | sed 's#^/\([a-zA-Z]\)/#\1:/#'
}
winpath() {
  printf '%s' "$1" | sed 's#^/\([a-zA-Z]\)/#\1:/#' | tr '/' '\\'
}

# 3) 落 profile：仓库里的模板 + junction（pnpm 对 file: 是复制，junction 才保证改完即生效）
say "落 profile：$DSH_HOME/profiles/$PROFILE"
PROFILE_DIR="$DSH_HOME/profiles/$PROFILE"
mkdir -p "$PROFILE_DIR"
sed "s#__REPO__#$(fspath "$REPO")#g" "$HERE/profile/package.json" > "$PROFILE_DIR/package.json"
cp "$HERE/profile/cordis.yml" "$PROFILE_DIR/cordis.yml"
cp "$HERE/profile/cordis.patch.yml" "$PROFILE_DIR/cordis.patch.yml"
echo "  package.json / cordis.yml / cordis.patch.yml 已写入"

# 删掉旧的联接/副本：rmdir 只摘掉 junction 本体，不会顺着删目标目录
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
  if [ -e "$dst" ]; then
    echo "  junction: $dst"
  else
    # 退化为复制时每次都重拷一遍——这就是「pnpm 对 file: 是复制」那个坑，
    # 改了源码忘了重建 = 页面还是旧代码。
    echo "  junction 不可用，本次退化为复制: $dst"
    cp -r "$src" "$dst"
  fi
}
link_dir "$PROFILE_DIR/node_modules/@lzh/lzh-plugin" "$REPO/dsh/lzh-plugin"
link_dir "$PROFILE_DIR/node_modules/@kyf-eng/dsh-threads" "$THREADS_SRC"

# 4) 起内核（按启动 rev 供给客户端产物 ⇒ 每次都要重启）
say "启动内核（profile $PROFILE）"
cd "$DSH_SRC" || { echo "  DSH_SRC 不存在: $DSH_SRC"; exit 1; }
DSH_HOME="$DSH_HOME" DSH_CLIENT_COMMIT_HASH=0000000 "$NODE" apps/cli/lib/bin.js --profile "$PROFILE" --no-open > "$BOOT_LOG" 2>&1 &
KPID=$!
cleanup() {
  if [ -n "$KPID" ]; then
    cmd //c taskkill //F //T //PID "$KPID" >/dev/null 2>&1
  fi
  # 只收拾"本次起的"后端；已经在跑的（用户的开发后端）不碰。
  # PID 可能是外层子 shell，真正的 python 是它的孩子 —— 所以再按端口兜一次底，
  # 否则残留会占着 8000，下一轮就变成"复用旧进程"。
  if [ -n "$BPID" ]; then
    cmd //c taskkill //F //T //PID "$BPID" >/dev/null 2>&1
    free_port 8000 >/dev/null 2>&1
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
echo "  内核端口: $KPORT"

# 5) 后端：界面里的数据来自 /api/novel/list，所以验收必须有后端在跑。
#    CORS 只放行"明确的本机 origin"，内核端口通过 LZH_CORS_ORIGIN_PORTS 传进去
#    （端口可变，代码里不写死）。已经在跑的后端不杀，但必须先验证它认这个 origin。
say "后端（8000）"
API="http://127.0.0.1:8000"
cors_code() {
  curl -s -o /dev/null -w "%{http_code}" --max-time 10 -X OPTIONS \
    -H "Origin: http://127.0.0.1:$KPORT" \
    -H "Access-Control-Request-Method: GET" \
    -H "Access-Control-Request-Headers: content-type" \
    "$API/api/novel/list"
}
if curl -s -o /dev/null --max-time 3 "$API/api/novel/list"; then
  CODE=$(cors_code)
  if [ "$CODE" != "200" ]; then
    echo "  8000 上已有后端，但它的 CORS 不认内核 origin（预检返回 $CODE）"
    echo "  请重启那个后端（新代码按 LZH_CORS_ORIGIN_PORTS 放行回环 origin），或先停掉它再跑本脚本。"
    exit 1
  fi
  echo "  复用已在运行的后端（预检 $CODE）"
else
  echo "  没有后端，本次临时启动（退出时收掉）"
  ( cd "$REPO/backend" && LZH_CORS_ORIGIN_PORTS="5200,$KPORT" python -m uvicorn app.main:app --port 8000 --loop asyncio > "$OUT/backend.log" 2>&1 ) &
  BPID=$!
  READY=0
  for i in $(seq 1 60); do
    sleep 2
    if curl -s --max-time 3 "$API/api/novel/list" | grep -q '"code":0'; then READY=1; break; fi
  done
  if [ "$READY" != "1" ]; then
    echo "  后端起不来，日志尾部："
    tail -20 "$OUT/backend.log"
    exit 1
  fi
  CODE=$(cors_code)
  if [ "$CODE" != "200" ]; then
    echo "  后端起来了但预检不通过（$CODE）——CORS 配置有问题"
    exit 1
  fi
  echo "  就绪（预检 $CODE）"
fi

# 6) 断言 + 截图
say "Playwright 断言（S0 自检 + A1-A11）"
"$NODE" "$HERE/tools/verify-ui.mjs" "$REPO" "$URL" "$OUT" "$API"
RC=$?
say "退出码 $RC"
exit $RC
