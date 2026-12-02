#!/usr/bin/env bash
# T-115：一条命令验证「内核能用梨侧只读工具、且每次调用都回门禁」。
#
# 做的事（顺序固定）：
#   ① 落 profile：仓库模板 → $DSH_HOME/profiles/lzh-tools，再把我们的插件接上（junction）
#   ② --dump-config 按档断言（T-165）：lzh-tools 是只读切片，判据是
#      「启用集合 ⊆ 只读档允许集（dsh_bridge.ACCESS_MODE_ALLOWS）」+ 我们的工具面插件在册，
#      不再是「一个原生提供方都不许开」（那是功能删除，不是权限）
#   ③ 起确定性模型桩（backend/scripts/lzh_llm_stub.py）——只有"模型"是脚本化的，
#      内核/插件/门禁/数据库/审计全是真的
#   ④ 真内核进程（node apps/cli/lib/bin.js）在"列出我的作品"任务里调用梨侧 novels.list
#   ⑤ 查梨侧审计行（/api/settings/audit-logs）
#   ⑥ 写拒绝用例（D-26 写边界）：孵化档写别的作品 → 内核侧工具调用失败 + 零数据访问
#   ⑥b D-26 写围栏原文 + handler 零调用 + 梨侧拒绝审计（真引擎 execute_and_audit）
#   ⑥c 读放行用例（D-26 前半句）：孵化档读别的作品 → 放行 + 真数据
#   ⑦ 门禁探针：写工具在孵化档/全局档都被拒，只读工具放行
#   ⑧ 无旁路 grep：插件里没有 shell/fs，写面写死 2 个且逐个在梨侧在册写表里
#      （依据 T-142：写面由确认门把关，允许 save_chapter_content / outline.update）
#
# ================================ 口径：D-26（这一段先读，不然看不出 ⑥ 为什么这么改）
# 旧口径（本脚本 ⑥ 在这轮之前钉的）：孵化档**连"读"都只许读当前项目**。
#   用例形态 = 只读工具 chapters.list + novel_id=999999 对"别的作品"发起调用；
#   断言 = 内核侧"未执行：…" + 插件 DENY 留痕 + 审计拒绝行 + 零数据访问。
# 新口径（D-26，用户裁定，2026-10-27）：用户原话「孵化 AI 只能改孵化项目内容，
#   孵化项目以外的只能查看」 ⇒ **读跨项目放行、写跨项目拒绝**。
#   · 旧断言走的是"读"那一条路：按新口径它**必然红**，而且红得对 —— 放行才是正确行为
#     （这正是本轮 3 项"失败"的根因），不是功能回归；
#   · 于是 ⑥ 把"拒绝用例"从**读**改成**写**：孵化档真实登记的写工具 world_setting.create
#     （agent_tier 的孵化键上限，不是猜的）对别的作品发起调用，走**真内核 + 真门禁**；
#   · ⑥b 用真引擎的唯一执行入口 execute_and_audit 钉 D-26 写围栏原文 + handler 零调用
#     + 梨侧审计拒绝行；⑥c **新增**「读放行」用例（真内核 + 真插件读别的作品，真数据）。
# 改动纪律：每处改动都带注释「依据 D-26（用户裁定：孵化 AI 项目外只读）」；
#   没有删断言、没有 skip、没有把判据放宽成"任何结果都算过"。
#
# 退出码：0 = 全部断言通过；1 = 有断言失败。
# 用法：sh dsh/lzh-plugin/verify-tools.sh
# 可覆盖：DSH_SRC / DSH_HOME / LZH_KERNEL_PROFILE / T115_OUT / NODE / STUB_PORT / API
set -u
unset http_proxy https_proxy all_proxy

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
DSH_SRC="${DSH_SRC:-G:/梨最好食/.dsh-probe/deepseek-harness-dsh-v0.2.1-rc.3}"
DSH_HOME="${DSH_HOME:-G:/梨最好食/.dsh-probe/dsh-home}"
OUT="${T115_OUT:-G:/梨最好食/.dsh-probe/t115}"
PROFILE="${LZH_KERNEL_PROFILE:-lzh-tools}"
API="${API:-http://127.0.0.1:8000}"
STUB_PORT="${STUB_PORT:-8731}"

if [ -z "${NODE:-}" ]; then
  if command -v node >/dev/null 2>&1; then NODE=$(command -v node); else NODE="/c/Program Files/nodejs/node.exe"; fi
fi

mkdir -p "$OUT"
RUN_STAMP=$(date +%H%M%S)
# python 的 stdout 默认走控制台编码（GBK），日志里会变成乱码 → 全文统一 UTF-8
export PYTHONIOENCODING=utf-8
STUB_PID=""
BPID=""
FAILS=0

say() { echo ""; echo "== $* =="; }
ok() { echo "  [PASS] $*"; }
bad() { echo "  [FAIL] $*"; FAILS=$((FAILS + 1)); }

# MSYS 里可能没有 cygpath：自己转（mklink 只认反斜杠绝对路径）
fspath() { printf '%s' "$1" | sed 's#^/\([a-zA-Z]\)/#\1:/#'; }
winpath() { printf '%s' "$1" | sed 's#^/\([a-zA-Z]\)/#\1:/#' | tr '/' '\\'; }

cleanup() {
  if [ -n "$STUB_PID" ]; then cmd //c taskkill //F //T //PID "$STUB_PID" >/dev/null 2>&1; fi
  if [ -n "$BPID" ]; then
    cmd //c taskkill //F //T //PID "$BPID" >/dev/null 2>&1
    pids=$(netstat -ano | grep -i LISTENING | grep -E "[:.]8000[[:space:]]" | awk '{print $NF}' | sort -u)
    for pid in $pids; do case "$pid" in ''|*[!0-9]*) continue ;; esac; cmd //c taskkill //F //PID "$pid" >/dev/null 2>&1; done
  fi
}
trap cleanup EXIT INT TERM

# ---------------------------------------------------------------- ① 落 profile
say "① 落 profile：$DSH_HOME/profiles/$PROFILE"
PROFILE_DIR="$DSH_HOME/profiles/$PROFILE"
mkdir -p "$PROFILE_DIR"
sed "s#__REPO__#$(fspath "$REPO")#g" "$HERE/profile-kernel/package.json" > "$PROFILE_DIR/package.json"
cp "$HERE/profile-kernel/cordis.yml" "$PROFILE_DIR/cordis.yml"
cp "$HERE/profile-kernel/cordis.patch.yml" "$PROFILE_DIR/cordis.patch.yml"

remove_link() {
  dst="$1"; [ -e "$dst" ] || return 0
  cmd //c rmdir "$(winpath "$dst")" >/dev/null 2>&1
  if [ -e "$dst" ]; then rm -rf "$dst"; fi
  return 0
}
LINK="$PROFILE_DIR/node_modules/@lzh/lzh-plugin"
mkdir -p "$(dirname "$LINK")"
remove_link "$LINK"
cmd //c mklink //J "$(winpath "$LINK")" "$(winpath "$REPO/dsh/lzh-plugin")" >/dev/null 2>&1
if [ -e "$LINK" ]; then ok "插件已接到 profile（junction）"; else cp -r "$REPO/dsh/lzh-plugin" "$LINK"; ok "插件已复制到 profile（junction 不可用）"; fi

# 路由段由 dsh_profile 按「用户选中的模型」生成（受管 profile 的约定，不要手写）
( cd "$REPO/backend" && python -c "
import sys
from app.core.dsh_profile import ensure_profile_routes
ok, why = ensure_profile_routes('$PROFILE')
print('  ensure_profile_routes:', ('ok' if ok else 'FAILED'), why)
sys.exit(0 if ok else 1)
" ) || bad "路由段生成失败（模型配置可能不完整）"

# --------------------------------------------------- ② --dump-config 工具面证据
say "② --dump-config（工具面来自我们 + 原生提供方在只读档允许集内）"
DUMP="$OUT/dump-config.yml"
( cd "$DSH_SRC" && DSH_HOME="$DSH_HOME" DSH_CLIENT_COMMIT_HASH=0000000 "$NODE" apps/cli/lib/bin.js --profile "$PROFILE" --dump-config > "$DUMP" 2> "$OUT/dump-config.err" )
if [ $? -ne 0 ]; then bad "--dump-config 失败"; tail -5 "$OUT/dump-config.err"; fi
( cd "$REPO/backend" && DUMP_PATH="$(fspath "$DUMP")" python - <<'PYEOF'
import os, re, sys
sys.path.insert(0, ".")
from app.core import dsh_bridge

path = os.environ["DUMP_PATH"]
entries, cur = [], None
for line in open(path, encoding="utf-8").read().splitlines():
    m = re.match(r"^- id: (.+)$", line)
    if m:
        cur = {"id": m.group(1).strip(), "name": "", "disabled": False}
        entries.append(cur)
        continue
    if cur is None:
        continue
    if line.startswith("  name: "):
        cur["name"] = line[len("  name: "):].strip().strip("'\"")
    if line.startswith("  disabled: ") and "true" in line:
        cur["disabled"] = True

# 这两个包的名字里带 tool-，但它们是 tools/execute 的策略包装器、**不注册任何模型侧工具**
# （证据：compaction-tool-result-pruner 只做结果裁剪；tool-call-timeout-policy 只加超时预算）。
POLICY_ONLY = ("timeout-policy", "result-pruner")
providers = [e for e in entries
             if (e["name"].startswith("@deepseek-ai/dsh-tool-") or e["name"] in (
                 "@deepseek-ai/dsh-plan-mode", "@deepseek-ai/dsh-mcp-resources"))
             and not any(tag in e["name"] for tag in POLICY_ONLY)]
enabled = [e for e in providers if not e["disabled"]]
our = [e for e in entries if e["name"] == "@lzh/lzh-plugin"]

# T-165：lzh-tools 是**只读切片**（read_only 档）。判据不再是「一个都不许开」，
# 而是「启用集合 ⊆ 只读档允许集」，允许集来自 dsh_bridge.ACCESS_MODE_ALLOWS（唯一真源）。
ALLOW_RO = set(dsh_bridge.ACCESS_MODE_ALLOWS["read_only"])
by_id = {e["id"]: e for e in entries}
out_of_scope = sorted(e["id"] for e in enabled if e["id"] not in ALLOW_RO)
shell_or_fs = sorted(e["id"] for e in enabled if e["id"] in ("tool-bash", "tool-pwsh", "tool-fs"))
print("  原生工具提供方条目 %d 个，仍 enabled 的：%s" % (len(providers), [e["id"] for e in enabled] or "（无）"))
print("  只读档允许集：%s" % sorted(ALLOW_RO))
print("  越出只读档允许集的：%s" % (out_of_scope or "（无）"))
print("  我们的工具面插件：%s" % (our or "（缺失）"))
for pid in ("tool-bash", "tool-pwsh", "tool-fs", "tool-web", "mcp-resources", "plan-mode"):
    entry = by_id.get(pid)
    print("    %-16s disabled=%s allowed_in_read_only=%s" % (
        pid, entry["disabled"] if entry else "（条目不存在）", pid in ALLOW_RO))
ok = bool(providers) and not out_of_scope and not shell_or_fs and bool(our)
sys.exit(0 if ok else 1)
PYEOF
)
if [ $? -eq 0 ]; then ok "只读切片：启用集合 ⊆ 只读档允许集；我们的工具面插件在册"; else bad "--dump-config 里有越出只读档的提供方或缺少我们的插件"; fi

# --------------------------------------------------------- ③ 后端（门禁）就绪
say "③ 梨侧后端（门禁 + 领域端点 + 审计）"
api_ok() {
  python - "$API" <<'PY'
import json, sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1] + '/api/novel/list', timeout=10) as r:
        sys.exit(0 if json.loads(r.read().decode('utf-8')).get('code') == 0 else 1)
except Exception:
    sys.exit(1)
PY
}
if api_ok; then
  ok "复用已在运行的后端（$API）"
else
  echo "  没有后端，本次临时启动（退出时收掉）"
  ( cd "$REPO/backend" && python -m uvicorn app.main:app --port 8000 --loop asyncio > "$OUT/backend.log" 2>&1 ) &
  BPID=$!
  READY=0
  for i in $(seq 1 60); do sleep 2; if api_ok; then READY=1; break; fi; done
  if [ "$READY" = "1" ]; then ok "后端就绪"; else bad "后端起不来"; tail -10 "$OUT/backend.log"; exit 1; fi
fi

# ------------------------------------------------------ ④ 起确定性模型桩
say "④ 确定性模型桩（只有"模型"是脚本化的）"
start_stub() {  # $1=tool $2=args $3=prefix $4=log
  free_port "$STUB_PORT"
  ( cd "$REPO/backend" && python scripts/lzh_llm_stub.py --port "$STUB_PORT" --tool "$1" --args "$2" --prefix "$3" > "$4" 2>&1 ) &
  STUB_PID=$!
  for i in $(seq 1 30); do
    sleep 1
    port_up "$STUB_PORT" || continue
    # 端口通了还不够：必须是**这一次**的剧本（防止旧桩占着端口冒充）
    if grep -q "tool=$1" "$4" 2>/dev/null; then return 0; fi
  done
  return 1
}
# 按端口收，而不是按作业 PID：子 shell 的 PID 收掉后 python 可能变成孤儿继续占着端口，
# 于是下一段"换了剧本"的桩其实没起来、旧桩继续用旧剧本回答（T-115 复验踩过，
# 表现为"被拒用例里居然读到了数据"）。端口是唯一可靠的锚。
free_port() {
  port="$1"
  pids=$(netstat -ano | grep -i LISTENING | grep -E "[:.]$port[[:space:]]" | awk '{print $NF}' | sort -u)
  for pid in $pids; do
    case "$pid" in ''|*[!0-9]*) continue ;; esac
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
stop_stub() {
  free_port "$STUB_PORT"
  for i in $(seq 1 20); do port_up "$STUB_PORT" || break; sleep 1; done
  STUB_PID=""
}

OVERLAY="$REPO/dsh/lzh-plugin/profile-kernel/overlay-llm-stub.yml"
run_kernel() {  # $1=gate profile $2=session id $3=out prefix $4=prompt [$5=patch 文件] [$6=LZH_NOVEL_ID]
  # T-130：门禁地址必须显式给出 —— 插件里已经没有「默认打 8000」的兜底，
  # 缺了它工具调用会明确失败（fail-closed）并留 stderr，而不是悄悄打到猜的端口。
  # 依据 D-26（用户裁定：孵化 AI 项目外只读）：$6 是"当前项目"这个锚点，
  # 只用来证明"读的是别的作品"（写围栏靠它、读不靠它）。
  PATCH_FILE=""
  if [ "$#" -ge 5 ]; then PATCH_FILE="$5"; fi
  if [ -z "$PATCH_FILE" ]; then PATCH_FILE="$OVERLAY"; fi
  ANCHOR_NOVEL=""
  if [ "$#" -ge 6 ]; then ANCHOR_NOVEL="$6"; fi
  ( cd "$DSH_SRC" && DSH_HOME="$DSH_HOME" DSH_CLIENT_COMMIT_HASH=0000000 \
      LZH_PROFILE="$1" LZH_SESSION_ID="$2" LZH_SLICE_KEY=stub-key \
      LZH_NOVEL_ID="$ANCHOR_NOVEL" \
      LZH_GATE_URL="$API/api/agent/authorize" \
      "$NODE" apps/cli/lib/bin.js --profile "$PROFILE" --patch "$PATCH_FILE" "$4" \
      > "$OUT/$3.out" 2> "$OUT/$3.err" )
  return $?
}

start_stub lzh_query_novels '{}' "内核工具面联调" "$OUT/stub-allow.log" || bad "模型桩起不来"
ok "模型桩就绪 :$STUB_PORT"

# ------------------------------------------- ⑤ 真内核进程 → 梨侧 novels.list
say "⑤ 端到端：真内核进程调用梨侧 novels.list（全局档）"
SID_ALLOW="t115-e2e-$RUN_STAMP"
SID_DENY="t115-deny-$RUN_STAMP"
run_kernel lzh-assistant "$SID_ALLOW" e2e-allow "请列出我的作品"
if [ $? -eq 0 ]; then ok "内核退出码 0"; else bad "内核非零退出"; tail -10 "$OUT/e2e-allow.err"; fi
# 依据 T-142：写面由确认门把关，允许 2 个写工具（save_chapter_content / outline.update）。
# 判据因此不是"仍然是 5 个"，而是"读的 5 个一个不少 + 写的恰好是写死的那两个"。
FACE_LINE='tool face = 7 tools (5 read / 2 write): lzh_query_novels, lzh_list_chapters, lzh_read_chapter, lzh_read_outline, lzh_list_characters, lzh_save_chapter_content, lzh_update_outline'
if grep -qF "$FACE_LINE" "$OUT/e2e-allow.err"; then
  ok "内核侧工具面 = 5 只读 + 2 写（读的 5 个一个不少，写的正是在册那两个；依据 T-142）"
else
  bad "内核侧工具面日志不符"; grep "lzh-plugin" "$OUT/e2e-allow.err" | head -5
fi
if grep -q '"tool": "novels.list"' "$OUT/e2e-allow.out" && grep -q '"count": 4' "$OUT/e2e-allow.out"; then
  ok "stdout 里带回了梨侧真数据（novels.list + 作品标题）"
else
  bad "stdout 里没有 novels.list 的真结果"; head -5 "$OUT/e2e-allow.out"
fi
if grep -q 'OK novels.list profile=lzh-assistant' "$OUT/e2e-allow.err"; then ok "插件侧留痕：OK novels.list"; else bad "插件没有 OK 留痕"; fi
# 依据 T-142：模型侧现在应恰好看到 5 只读 + 2 写（多一个或少一个都红）。
OFFERED=$(grep -o 'offered_tools=[^ ]*' "$OUT/stub-allow.log" | head -1 | cut -d= -f2-)
OFFERED="$OFFERED" python - <<'PY'
import os, sys
want = {"lzh_query_novels", "lzh_list_chapters", "lzh_read_chapter", "lzh_read_outline",
        "lzh_list_characters", "lzh_save_chapter_content", "lzh_update_outline"}
got = {t for t in (os.environ.get("OFFERED") or "").split(",") if t}
print("  模型侧 tools = %d 个：%s" % (len(got), ",".join(sorted(got))))
print("  多出来的：%s；缺的：%s" % (sorted(got - want), sorted(want - got)))
sys.exit(0 if got == want else 1)
PY
if [ $? -eq 0 ]; then
  ok "模型实际看到的 tools = 5 只读 + 2 写（恰好这 7 个，依据 T-142）"
else
  bad "模型看到的 tools 不是【我们的 5 只读 + 2 写】"; head -6 "$OUT/stub-allow.log"
fi

# 梨侧审计行
AUDIT_PATH="$(fspath "$OUT/audit-allow.json")" SID="$SID_ALLOW" python - <<'PY'
import json, os, sys, urllib.request
url = 'http://127.0.0.1:8000/api/settings/audit-logs?limit=5&session_id=' + os.environ['SID']
try:
    with urllib.request.urlopen(url, timeout=15) as r:
        rows = json.loads(r.read().decode('utf-8')).get('data') or []
except Exception as exc:
    print('  审计查询失败：%s' % exc); sys.exit(1)
open(os.environ['AUDIT_PATH'], 'w', encoding='utf-8').write(json.dumps(rows, ensure_ascii=False, indent=1))
hit = [r for r in rows if r.get('tool_name') == 'novels.list' and r.get('success')]
print('  审计行（session_id=%s）：%s' % (os.environ['SID'],
                                        json.dumps(hit[:1], ensure_ascii=False)[:300] or '（无）'))
sys.exit(0 if hit else 1)
PY
if [ $? -eq 0 ]; then ok "梨侧审计里有这次调用（工具名/参数/结果状态）"; else bad "梨侧审计里查不到这次调用"; fi

# ============================ ⑥ 写拒绝用例（D-26 写边界）：真内核 + 真门禁
# 依据 D-26（用户裁定：孵化 AI 项目外只读）：读可跨项目、写只能落在当前项目。
# 本段原来用「只读工具 chapters.list + novel_id=999999」触发拒绝；按 D-26 读别的作品
# 已放行，那个触发前提就不成立了。现在改成**写**：用孵化档真实登记的写工具
# world_setting.create（agent_tier 的孵化键上限，不是猜的）对**别的作品**发起调用。
say "⑥ 写拒绝：孵化档写别的作品（world_setting.create）"

# D-26 的用例需要两部**真实**作品：A = 当前孵化项目，B = 别的作品（取自梨侧真接口）。
pick_novels() {
  API="$API" python - <<'PY'
import json, os, sys, urllib.request
with urllib.request.urlopen(os.environ["API"] + "/api/novel/list", timeout=20) as r:
    novels = (json.loads(r.read().decode("utf-8")).get("data") or {}).get("novels") or []
if len(novels) < 2:
    print("  梨侧作品不足 2 部（%d）：D-26 用例要 A=当前项目 / B=别的作品" % len(novels))
    sys.exit(1)
print(novels[0]["id"])
print(novels[1]["id"])
PY
}
NOVELS=$(pick_novels) || bad "取不到两部真实作品（D-26 的读放行 / 写拒绝都要真数据）"
NOVEL_A=$(printf '%s\n' "$NOVELS" | sed -n 1p)
NOVEL_B=$(printf '%s\n' "$NOVELS" | sed -n 2p)
echo "  当前孵化项目 A=$NOVEL_A　别的作品 B=$NOVEL_B（取自 /api/novel/list 真数据）"

# 为什么这一格仍要夹具：产品插件的写面**已被 T-142 打开**，但只放开两个在册写工具
# （save_chapter_content / outline.update，见 tool-face.json 与下面 ⑧）；本格要试的是
# 孵化档的 world_setting.create —— 它不在写面里，模型在内核里发不出这个 tool_call。
# 夹具插件只补这一个写工具名，转发协议与 lib/index.js 的 gate() 同一套 ⇒ 门禁裁决 /
# 档位映射 / 审计全是真的，只有"工具是谁声明的"这一项是夹具。
WRITE_OVERLAY="$OUT/overlay-write-probe.yml"
sed "s/__STUB_PORT__/$STUB_PORT/" "$REPO/dsh/lzh-plugin/fixture/overlay-write-probe.yml" > "$WRITE_OVERLAY"
stop_stub
start_stub lzh_create_world_setting "{\"novel_id\":\"$NOVEL_B\",\"name\":\"越界设定\"}" "内核写拒绝联调" "$OUT/stub-write.log" || bad "模型桩起不来（写拒绝用例）"
run_kernel lzh-incubate "$SID_DENY" e2e-write-deny "把世界观设定加到别的作品里" "$WRITE_OVERLAY" "$NOVEL_A"
if grep -q '未执行：' "$OUT/e2e-write-deny.out"; then ok "内核侧写调用被拒，并把人话原因回给了模型/用户"; else bad "内核侧没有写拒绝原因"; head -3 "$OUT/e2e-write-deny.out"; fi
if grep -q 'DENY(gate) world_setting.create profile=lzh-incubate' "$OUT/e2e-write-deny.err"; then ok "插件侧留痕：DENY(gate) 写工具 @ incubation"; else bad "插件没有写工具的 DENY 留痕"; tail -3 "$OUT/e2e-write-deny.err"; fi
python - "$OUT/e2e-write-deny.out" <<'PY'
import json, os, sys
text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
LEAKS = ("/api/", "http://", "https://", "Traceback", "Exception", "ENOENT", "TypeError")
msg = text.split("未执行：", 1)[-1].strip() if "未执行：" in text else ""
ok = bool(msg) and ("该调用需要确认" in msg or "无权调用" in msg or "只能修改当前项目" in msg) \
     and not any(t in msg for t in LEAKS)
print("  拒绝理由原文：%s" % (msg or "（空）"))
sys.exit(0 if ok else 1)
PY
if [ $? -eq 0 ]; then ok "拒绝理由是中文人话（不含端点名 / URL / 异常名）"; else bad "拒绝理由不是人话"; fi

say "⑥a 写面的结构性零数据访问（写工具在领域端点上没有入口）"
API="$API" NOVEL_B="$NOVEL_B" python - <<'PY'
import json, os, sys, urllib.error, urllib.request
req = urllib.request.Request(
    os.environ["API"] + "/api/agent/tools/world_setting.create",
    data=json.dumps({"profile": "lzh-incubate", "novel_id": os.environ["NOVEL_B"],
                     "name": "越界设定"}).encode("utf-8"),
    headers={"content-type": "application/json"}, method="POST")
code, body = 0, {}
try:
    with urllib.request.urlopen(req, timeout=20) as r:
        code, body = r.status, json.loads(r.read().decode("utf-8"))
except urllib.error.HTTPError as exc:
    code = exc.code
    try:
        body = json.loads(exc.read().decode("utf-8"))
    except Exception:
        body = {}
except Exception as exc:
    print("  写端点探测失败：%s" % exc)
    sys.exit(1)
ok = code == 404 and body.get("allowed") is not True
print("  POST /api/agent/tools/world_setting.create -> http=%s allowed=%s message=%s"
      % (code, body.get("allowed"), str(body.get("message"))[:120]))
sys.exit(0 if ok else 1)
PY
if [ $? -eq 0 ]; then ok "领域端点只挂只读工具：写工具没有执行入口（结构性零数据访问）"; else bad "写工具竟然有执行端点（写面被打开了）"; fi

# 依据 D-26（用户裁定：孵化 AI 项目外只读）：D-26 写这一半的唯一判定在
# agent_runtime.execute_and_audit 的围栏里（真引擎的唯一执行入口）。
say "⑥b D-26 写围栏原文 + handler 零调用（真引擎 execute_and_audit）"
SID_FENCE="t178-fence-$RUN_STAMP"
( cd "$REPO/backend" && PYTHONIOENCODING=utf-8 python "$REPO/dsh/lzh-plugin/fixture/write_fence_probe.py" \
    --scope "$NOVEL_A" --target "$NOVEL_B" --session "$SID_FENCE" \
    > "$OUT/e2e-write-fence.json" 2> "$OUT/e2e-write-fence.err" )
FENCE_PATH="$(fspath "$OUT/e2e-write-fence.json")" python - <<'PY'
import json, os, sys
d = json.load(open(os.environ["FENCE_PATH"], encoding="utf-8"))
reason = d.get("denial_reason") or d.get("error") or ""
checks = [
    ("写别的作品被围栏拒绝（success=False）", d.get("success") is False),
    ("拒绝原因是 D-26 的人话原话「只能修改当前项目的内容」", "只能修改当前项目的内容" in reason),
    ("拒绝原因点名了两部作品（当前项目 / 被改的作品）",
     str(d.get("scope")) in reason and str(d.get("target")) in reason),
    ("拒绝理由不含端点名 / URL / 异常名",
     not any(t in reason for t in ("/api/", "http://", "Traceback", "Exception"))),
    ("handler 零调用（零数据访问、零副作用）", d.get("handler_calls") == 0),
]
bad = 0
for label, cond in checks:
    print("  [%s] %s" % ("PASS" if cond else "FAIL", label))
    if not cond:
        bad += 1
print("  拒绝理由原文：%s" % reason)
sys.exit(0 if bad == 0 else 1)
PY
if [ $? -eq 0 ]; then ok "D-26 写围栏：别的作品被拒、理由是人话原话、handler 一次没被调用"; else bad "D-26 写围栏不符"; fi

say "⑥b2 写拒绝的梨侧审计（session_id=$SID_FENCE）"
DENY_PATH="$(fspath "$OUT/audit-write-fence.json")" SID="$SID_FENCE" API="$API" python - <<'PY'
import json, os, sys, urllib.request
url = os.environ["API"] + "/api/settings/audit-logs?limit=10&session_id=" + os.environ["SID"]
try:
    with urllib.request.urlopen(url, timeout=15) as r:
        rows = json.loads(r.read().decode("utf-8")).get("data") or []
except Exception as exc:
    print("  审计查询失败：%s" % exc)
    sys.exit(1)
open(os.environ["DENY_PATH"], "w", encoding="utf-8").write(json.dumps(rows, ensure_ascii=False, indent=1))
denied = [r for r in rows if r.get("tool_name") == "world_setting.create" and not r.get("success")]
leaked = [r for r in rows if r.get("tool_name") == "world_setting.create" and r.get("success")]
print("  被拒审计行：%s" % (json.dumps(denied[:1], ensure_ascii=False)[:400] or "（无）"))
print("  同会话成功写入 world_setting.create 的行数：%d（零数据访问）" % len(leaked))
ok = bool(denied) and "只能修改当前项目的内容" in str(denied[0].get("error") or "") and not leaked
sys.exit(0 if ok else 1)
PY
if [ $? -eq 0 ]; then ok "梨侧审计记下这次写拒绝（原因原文），且该会话零成功写入"; else bad "拒绝审计不符（可能真的写到了数据）"; fi

# ==================== ⑥c 读放行（D-26 前半句）：孵化档读别的作品返回真数据
# 依据 D-26（用户裁定：孵化 AI 项目外只读）：「孵化项目以外的**只能查看**」。
say "⑥c 读放行：孵化档读别的作品（chapters.list，A=$NOVEL_A 读 B=$NOVEL_B）"
SID_READALLOW="t178-readallow-$RUN_STAMP"
stop_stub
start_stub lzh_list_chapters "{\"novel_id\":\"$NOVEL_B\"}" "内核读放行联调" "$OUT/stub-readallow.log" || bad "模型桩起不来（读放行用例）"
run_kernel lzh-incubate "$SID_READALLOW" e2e-readallow "列出别的作品的章节" "" "$NOVEL_A"
if grep -q '未执行：' "$OUT/e2e-readallow.out"; then bad "读别的作品竟然被拒（D-26 应放行）"; head -3 "$OUT/e2e-readallow.out"; else ok "内核侧没有被拒（读别的作品按 D-26 放行）"; fi
if grep -q 'OK chapters.list profile=lzh-incubate' "$OUT/e2e-readallow.err"; then ok "插件侧留痕：OK chapters.list @ incubation"; else bad "插件没有 OK 留痕"; tail -3 "$OUT/e2e-readallow.err"; fi
python - "$OUT/e2e-readallow.out" "$NOVEL_B" <<'PY'
import sys
text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
target = sys.argv[2]
bad = 0
def check(label, cond):
    global bad
    print("  [%s] %s" % ("PASS" if cond else "FAIL", label))
    if not cond:
        bad += 1
check("工具结果里是别的作品的真数据（novel_id = 目标作品）",
      ('"novel_id": "' + target + '"') in text or ('"novel_id":"' + target + '"') in text)
check("带回了真实章节条目（items + id）", '"items"' in text and '"id"' in text)
print("  读放行证据（内核 stdout）：%s" % text[:500])
sys.exit(0 if bad == 0 else 1)
PY
if [ $? -eq 0 ]; then ok "读放行：真内核 + 真插件读别的作品，返回了那部作品的真实章节"; else bad "读放行用例不符（D-26 前半句没落地）"; fi
API="$API" NOVEL_A="$NOVEL_A" NOVEL_B="$NOVEL_B" python - <<'PY'
import json, os, sys, urllib.request
a, b = os.environ["NOVEL_A"], os.environ["NOVEL_B"]
req = urllib.request.Request(
    os.environ["API"] + "/api/agent/tools/chapters.list",
    data=json.dumps({"profile": "lzh-incubate", "scope_novel_id": a, "novel_id": b,
                     "limit": 5}).encode("utf-8"),
    headers={"content-type": "application/json"}, method="POST")
with urllib.request.urlopen(req, timeout=30) as r:
    body = json.loads(r.read().decode("utf-8"))
data = body.get("data") or {}
items = data.get("items") or []
print("  当前项目（scope_novel_id）= %s；实际读的作品 = %s；allowed=%s tier=%s"
      % (a, data.get("novel_id"), body.get("allowed"), data.get("tier")))
print("  返回 %d 条章节：" % len(items))
for it in items[:3]:
    print("    id=%s 标题=%s 字数=%s" % (it.get("id"), it.get("title"), it.get("word_count")))
ok = body.get("allowed") is True and str(data.get("novel_id")) == b and len(items) > 0
sys.exit(0 if ok else 1)
PY
if [ $? -eq 0 ]; then ok "读放行证据：声明当前项目 A，读到 B 的真实章节（D-26「项目外只能查看」）"; else bad "端点读放行不符"; fi
SID="$SID_READALLOW" API="$API" python - <<'PY'
import json, os, sys, urllib.request
url = os.environ["API"] + "/api/settings/audit-logs?limit=10&session_id=" + os.environ["SID"]
with urllib.request.urlopen(url, timeout=15) as r:
    rows = json.loads(r.read().decode("utf-8")).get("data") or []
hit = [r for r in rows if r.get("tool_name") == "chapters.list" and r.get("success")]
print("  放行审计行：%s" % (json.dumps(hit[:1], ensure_ascii=False)[:320] or "（无）"))
sys.exit(0 if hit else 1)
PY
if [ $? -eq 0 ]; then ok "读放行也落了审计（工具名/参数/结果状态齐全）"; else bad "读放行没有审计行"; fi

# ------------------------------------------------------ ⑦ 门禁探针（三档生效）
say "⑦ 门禁探针：三档边界"
python - <<'PY'
import json, sys, urllib.request

def gate(tool, profile):
    req = urllib.request.Request('http://127.0.0.1:8000/api/agent/authorize',
                                data=json.dumps({'tool': tool, 'profile': profile}).encode('utf-8'),
                                headers={'content-type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode('utf-8'))

cases = [
    ('写工具 @ 孵化档', 'save_chapter_content', 'lzh-incubate', False),
    ('写工具 @ 全局档（需确认，DSH 侧不能确认）', 'save_chapter_content', 'lzh-assistant', False),
    ('只读工具 @ 孵化档', 'novels.list', 'lzh-incubate', True),
    ('只读工具 @ 全局档', 'chapters.list', 'lzh-assistant', True),
]
bad = 0
for label, tool, profile, want in cases:
    body = gate(tool, profile)
    got = body.get('allowed') is True
    mark = 'PASS' if got == want else 'FAIL'
    if got != want: bad += 1
    print('  [%s] %s -> allowed=%s（期望 %s）%s' % (mark, label, got, want, '' if got == want else '：' + str(body.get('message'))[:160]))
sys.exit(0 if bad == 0 else 1)
PY
if [ $? -eq 0 ]; then ok "三档边界逐条符合（写工具两档都被拒，只读工具放行）"; else bad "档位边界不符"; fi

# ------------------------------------------------------------- ⑧ 无旁路证明
say "⑧ 无旁路：插件里没有 shell/fs；写面写死 2 个且逐个在册"
if grep -nE "child_process|require\('fs'\)|from 'node:fs'|\bexecSync\b|\bspawn\(" "$REPO/dsh/lzh-plugin/lib/index.js" >/dev/null; then
  bad "插件里出现了 shell/fs 能力"
else
  ok "插件里没有 child_process / fs / spawn（只有 fetch 回梨侧）"
fi
# 依据 T-142：写面由确认门把关，允许 2 个写工具（save_chapter_content / outline.update）。
# 判据不是"插件里不许出现任何写工具名"（写面一打开就红、红得没信息），而是：
#   ① 除这两个领域名之外，插件里不许出现别的写工具（新建/删除/终端/装插件…）；
#   ② 这两个必须在梨侧在册写表 DOMAIN_WRITE_TOOLS 里，且契约 write_tools 与工具面
#      mode=write 的条目逐条相等 —— "放开面"不等于"放开闸"，多一个写工具这里就红。
if grep -nE "novel\.create|novel\.delete|file_write|terminal|world_setting|plugin_install|plugin_enable|plugin_create" "$REPO/dsh/lzh-plugin/lib/index.js" >/dev/null; then
  bad "插件里出现了写面清单之外的写工具"
else
  ok "插件里除 save_chapter_content / outline.update 之外没有任何写工具"
fi
( cd "$REPO/backend" && FACE_PATH="$(fspath "$REPO/dsh/lzh-plugin/tool-face.json")" python - <<'PY'
import json, os, sys

from app.api.agent import DOMAIN_READ_TOOLS, DOMAIN_WRITE_TOOLS

face = json.load(open(os.environ['FACE_PATH'], encoding='utf-8'))
items = face.get('tools') or []
read = [t['domain'] for t in items if t.get('mode') != 'write']
write = [t['domain'] for t in items if t.get('mode') == 'write']
print('  契约声明的工具面：%d 只读 + %d 写；write_tools=%s'
      % (len(read), len(write), face.get('write_tools')))
read_ok = all(d in DOMAIN_READ_TOOLS for d in read)
write_ok = all(d in DOMAIN_WRITE_TOOLS for d in write)
print('  只读逐个在册：%s；写面逐个在册：%s' % (read_ok, write_ok))
ok = (len(read) == 5
      and write == ['save_chapter_content', 'outline.update']
      and face.get('write_tools') == write
      and read_ok and write_ok)
sys.exit(0 if ok else 1)
PY
)
if [ $? -eq 0 ]; then ok "工具面契约 = 5 只读（全在册）+ 2 写（写死且在册），write_tools 与 mode=write 一致"; else bad "工具面契约不符"; fi
DUMP_SPOT="$(fspath "$OUT/dump-config.yml")" python - <<'PY'
import os, re
entries, cur = {}, None
for line in open(os.environ['DUMP_SPOT'], encoding='utf-8').read().splitlines():
    m = re.match(r'^- id: (.+)$', line)
    if m:
        cur = m.group(1).strip(); entries[cur] = False; continue
    if cur and line.startswith('  disabled: ') and 'true' in line:
        entries[cur] = True
spot = ('tool-bash', 'tool-pwsh', 'tool-fs', 'tool-fs-search', 'tool-web',
        'tool-subagent', 'tool-workflow', 'plan-mode', 'mcp-resources')
print('  无旁路快照（--dump-config 里的最终状态）：')
for pid in spot:
    print('    %-22s disabled=%s' % (pid, entries.get(pid, '（条目不存在）')))
PY

say "汇总"
if [ "$FAILS" -eq 0 ]; then echo "  全部断言通过（0 失败）"; echo "  证据目录：$OUT"; exit 0; fi
echo "  $FAILS 项失败；证据目录：$OUT"; exit 1
