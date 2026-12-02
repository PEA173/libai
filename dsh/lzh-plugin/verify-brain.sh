#!/usr/bin/env bash
# T-117C：一条命令验证「助手聊天路径的 profile（lzh-brain）真的能当大脑」。
#
# 验的是这五件事（顺序固定）：
#   ① 落 profile：仓库模板 profile-brain/* → $DSH_HOME/profiles/lzh-brain，
#      再让 dsh_profile.ensure_profile_routes 生成受管路由段（幂等：第二次必须"已是最新"）
#   ② --dump-config 按档断言（T-165）：lzh-brain（只读基线）启用集合 ⊆ 只读档允许集，
#      lzh-brain-full（完全权限）17 个原生提供方一个不落全开；两侧都必须挂着我们的工具面
#   ③ 能力闸门 × 三档按档判定（assess_assistant_capabilities，不是 dump 的乐观假设）：
#      只读档 ① 工具面白名单 / ② 权限档必须**按写面拒绝**（依据 T-142：写面由确认门把关，
#      允许 2 个写工具，只读档写面仍必须为空），其余项绿；工作区 / 完全档四项全绿
#   ④ 助手路径端到端：真内核子进程 + 真门禁 + 真审计
#        · 放行：内核调梨侧 novels.list，工具结果回到模型（api/ai.py 的 ai_chat 也真跑一次）
#        · 被拒：写工具越界（D-26 写边界）+ 缺必填入参 —— 内核侧人话原因 + 审计拒绝行 + 零数据访问
#   ⑤ 恢复：ASSISTANT_ENGINE 不设置时旧链路（legacy）仍正常 + 开关解析回 legacy
#
# ================================ 口径：D-26（这一段先读，不然看不出 ⑥ 为什么这么改）
# 旧口径（本脚本 ⑥/⑥b 在这轮之前钉的）：孵化档**连"读"都只许读当前项目**。
#   用例形态 = 只读工具 chapters.list + novel_id=999999 对"别的作品"发起调用；
#   断言 = 内核侧"未执行：…" + 插件 DENY 留痕 + 梨侧审计拒绝行 + 零数据访问。
# 新口径（D-26，用户裁定，2026-10-27）：用户原话「孵化 AI 只能改孵化项目内容，
#   孵化项目以外的只能查看」 ⇒ **读跨项目放行、写跨项目拒绝**。
#   · 旧断言走的是"读"那一条路：按新口径它**必然红**，而且红得对 —— 放行才是正确行为，
#     不是功能回归（这正是本轮 2-3 项"失败"的根因）；
#   · 于是 ⑥ 把"拒绝用例"从**读**改成**写**：孵化档真实登记的写工具 world_setting.create
#     （agent_tier 的孵化键上限，不是猜的）对别的作品发起调用，走**真内核 + 真门禁**；
#   · ⑥b 用真引擎的唯一执行入口 execute_and_audit 钉 D-26 的写围栏原文 + handler 零调用
#     + 梨侧审计拒绝行（"写只能落在当前项目"这一半的唯一判定就在那里）；
#   · ⑥c **新增**「读放行」用例：真内核 + 真插件读别的作品，返回真数据（贴证据）。
# 改动纪律：每处改动都带注释「依据 D-26（用户裁定：孵化 AI 项目外只读）」；
#   没有删断言、没有 skip、没有把判据放宽成"任何结果都算过"。
#
# 退出码：0 = 全部断言通过；1 = 有断言失败。
# 用法：sh dsh/lzh-plugin/verify-brain.sh
# 可覆盖：DSH_SRC / DSH_HOME / T117_OUT / API_PORT / STUB_PORT / LEGACY_PORT / NODE
set -u
unset http_proxy https_proxy all_proxy
# 会话 id 只由本脚本按用例显式传给助手路径；调用方 shell 里残留的值不许替用例选会话
unset LZH_SESSION_ID

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
DSH_SRC="${DSH_SRC:-G:/梨最好食/.dsh-probe/deepseek-harness-dsh-v0.2.1-rc.3}"
DSH_HOME="${DSH_HOME:-G:/梨最好食/.dsh-probe/dsh-home}"
OUT="${T117_OUT:-G:/梨最好食/.dsh-probe/t117}"
PROFILE="lzh-brain"
# 专用端口：不抢用户正在用的 8000（那条可能挂着他自己的后端）
API_PORT="${API_PORT:-8010}"
API="http://127.0.0.1:$API_PORT"
STUB_PORT="${STUB_PORT:-8731}"
LEGACY_PORT="${LEGACY_PORT:-8732}"

if [ -z "${NODE:-}" ]; then
  if command -v node >/dev/null 2>&1; then NODE=$(command -v node); else NODE="/c/Program Files/nodejs/node.exe"; fi
fi

mkdir -p "$OUT"
RUN_STAMP=$(date +%H%M%S)
export PYTHONIOENCODING=utf-8
STUB_PID=""
LEGACY_PID=""
BPID=""
FAILS=0

say() { echo ""; echo "== $* =="; }
ok() { echo "  [PASS] $*"; }
bad() { echo "  [FAIL] $*"; FAILS=$((FAILS + 1)); }

fspath() { printf '%s' "$1" | sed 's#^/\([a-zA-Z]\)/#\1:/#'; }
winpath() { printf '%s' "$1" | sed 's#^/\([a-zA-Z]\)/#\1:/#' | tr '/' '\\'; }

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

stop_backend() {
  if [ -n "$BPID" ]; then
    cmd //c taskkill //F //T //PID "$BPID" >/dev/null 2>&1
    BPID=""
  fi
  free_port "$API_PORT"
  for i in $(seq 1 20); do port_up "$API_PORT" || break; sleep 1; done
}
stop_stub() {
  free_port "$STUB_PORT"
  for i in $(seq 1 20); do port_up "$STUB_PORT" || break; sleep 1; done
  STUB_PID=""
}
cleanup() {
  stop_stub
  if [ -n "$LEGACY_PID" ]; then cmd //c taskkill //F //T //PID "$LEGACY_PID" >/dev/null 2>&1; fi
  free_port "$LEGACY_PORT"
  stop_backend
}
trap cleanup EXIT INT TERM

# 助手路径子进程（真内核 + 桩模型路由）需要的环境：三处共用
export DSH_HOME
export LZH_DSH_SRC="$DSH_SRC"
export LZH_OVERLAY="$HERE/profile-kernel/overlay-llm-stub.yml"
# CLI 入口壳子（只加 --patch）：进程内跑助手路径时也要生效，所以是 export 而不是只传给后端
export DSH_CLI_ENTRY="$HERE/profile-brain/kernel-entry.mjs"
export LZH_SLICE_KEY="stub-key"
export LZH_GATE_URL="$API/api/agent/authorize"
export DSH_CLIENT_COMMIT_HASH="0000000"

# ---------------------------------------------------------------- ① 落 profile
say "① 落 profile（模板 → $DSH_HOME/profiles/$PROFILE）"
PROFILE_DIR="$DSH_HOME/profiles/$PROFILE"
mkdir -p "$PROFILE_DIR"
sed "s#__REPO__#$(fspath "$REPO")#g" "$HERE/profile-brain/package.json" > "$PROFILE_DIR/package.json"
cp "$HERE/profile-brain/cordis.yml" "$PROFILE_DIR/cordis.yml"
cp "$HERE/profile-brain/cordis.patch.yml" "$PROFILE_DIR/cordis.patch.yml"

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
if [ -e "$LINK" ]; then ok "插件已接到 profile（node_modules/@lzh/lzh-plugin）"; else bad "插件目录链接建不起来（@lzh/lzh-plugin 无法解析）"; fi

RENDER_ROUTE() {
  ( cd "$REPO/backend" && python -c "
import sys
from app.core.dsh_profile import ensure_profile_routes
ok, why = ensure_profile_routes('$PROFILE')
print(why)
sys.exit(0 if ok else 1)
" )
}
ROUTE_MSG=$(RENDER_ROUTE) || bad "受管路由段生成失败（模型配置可能不完整）"
echo "  路由段：$ROUTE_MSG"
case "$ROUTE_MSG" in *"已是最新"*) ok "受管路由段已同步（本次未改动）" ;; *) ok "受管路由段已按选中模型生成" ;; esac

# 幂等：同一个磁盘状态再生成一次，必须一个字节都不动
SHA_BEFORE=$(python -c "import hashlib,sys;print(hashlib.sha1(open(sys.argv[1],'rb').read()).hexdigest())" "$PROFILE_DIR/cordis.patch.yml")
ROUTE_MSG2=$(RENDER_ROUTE) || bad "第二次生成路由段失败（不幂等）"
SHA_AFTER=$(python -c "import hashlib,sys;print(hashlib.sha1(open(sys.argv[1],'rb').read()).hexdigest())" "$PROFILE_DIR/cordis.patch.yml")
case "$ROUTE_MSG2" in
  *"已是最新"*) ok "幂等：连续两次生成结果逐字节相同（$SHA_AFTER）" ;;
  *) bad "幂等：第二次生成改了文件（$SHA_BEFORE → $SHA_AFTER）" ;;
esac

# ----------------------------------------------- ①b 三档 profile 落盘（幂等，逐字节）
say "①b 三档 profile（只读 / 工作区 / 完全权限）落盘 + 幂等（T-165）"
PROFILE_FULL="lzh-brain-full"
PROFILE_RW="lzh-brain-rw"
LAND_TIER() {
  TP="$1"
  TPDIR="$DSH_HOME/profiles/$TP"
  mkdir -p "$TPDIR"
  TPLINK="$TPDIR/node_modules/@lzh/lzh-plugin"
  mkdir -p "$(dirname "$TPLINK")"
  remove_link "$TPLINK"
  cmd //c mklink //J "$(winpath "$TPLINK")" "$(winpath "$REPO/dsh/lzh-plugin")" >/dev/null 2>&1
  ( cd "$REPO/backend" && python -c "
import sys
from app.core.dsh_profile import materialize_tier_profile, ensure_profile_routes
ok1, why1 = materialize_tier_profile('$TP')
ok2, why2 = ensure_profile_routes('$TP')
print(why1 + ' | ' + why2)
sys.exit(0 if (ok1 and ok2) else 1)
" )
}
for TP in "$PROFILE" "$PROFILE_RW" "$PROFILE_FULL"; do
  TP_MSG=$(LAND_TIER "$TP") || bad "$TP 落盘/路由失败"
  case "$TP_MSG" in
    *"已是最新"*) ok "$TP 静态段与仓库模板逐字节一致，路由段已同步（$TP_MSG）" ;;
    *) ok "$TP 已按仓库模板落盘并生成路由段（$TP_MSG）" ;;
  esac
  TP_PATCH="$DSH_HOME/profiles/$TP/cordis.patch.yml"
  SHA1=$(python -c "import hashlib,sys;print(hashlib.sha1(open(sys.argv[1],'rb').read()).hexdigest())" "$TP_PATCH")
  TP_MSG2=$(LAND_TIER "$TP") || bad "$TP 第二次落盘失败（不幂等）"
  SHA2=$(python -c "import hashlib,sys;print(hashlib.sha1(open(sys.argv[1],'rb').read()).hexdigest())" "$TP_PATCH")
  case "$TP_MSG2" in
    *"已是最新"*)
      if [ "$SHA1" = "$SHA2" ]; then ok "$TP 幂等：连续两次生成结果逐字节相同（$SHA2）"; else bad "$TP 幂等：哈希变了 $SHA1 → $SHA2"; fi ;;
    *) bad "$TP 幂等：第二次仍改写了文件（$TP_MSG2）" ;;
  esac
done

# ------------------------------------------- ② --dump-config 工具面证据（按档）
say "② --dump-config（按档：lzh-brain = 只读基线全关；lzh-brain-full = 17 个全开）"
DUMP="$OUT/dump-config-brain.yml"
( cd "$DSH_SRC" && "$NODE" apps/cli/lib/bin.js --profile "$PROFILE" --dump-config > "$DUMP" 2> "$OUT/dump-config-brain.err" )
if [ $? -ne 0 ]; then bad "--dump-config（$PROFILE）失败"; tail -5 "$OUT/dump-config-brain.err"; fi
DUMP_FULL="$OUT/dump-config-brain-full.yml"
( cd "$DSH_SRC" && "$NODE" apps/cli/lib/bin.js --profile "$PROFILE_FULL" --dump-config > "$DUMP_FULL" 2> "$OUT/dump-config-brain-full.err" )
if [ $? -ne 0 ]; then bad "--dump-config（$PROFILE_FULL）失败"; tail -5 "$OUT/dump-config-brain-full.err"; fi

( cd "$REPO/backend" && DUMP_RO="$(fspath "$DUMP")" DUMP_FULL="$(fspath "$DUMP_FULL")" python - <<'PYEOF'
import os, re, sys
sys.path.insert(0, ".")
from app.core import dsh_bridge

def parse(path):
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
    return entries

bad = 0
def check(label, cond, extra=""):
    global bad
    print("  [%s] %s%s" % ("PASS" if cond else "FAIL", label, "" if cond else "：" + extra))
    if not cond:
        bad += 1

# 判据按档位：读的是 dsh_bridge.ACCESS_MODE_ALLOWS（唯一真源），不另抄一份名单
ALLOW_RO = set(dsh_bridge.ACCESS_MODE_ALLOWS["read_only"])
ALLOW_FULL = set(dsh_bridge.ACCESS_MODE_ALLOWS["full"])
NATIVE = list(dsh_bridge.NATIVE_TOOL_PROVIDERS)

ro_entries = parse(os.environ["DUMP_RO"])
ro_by = {e["id"]: e for e in ro_entries}
ro_alive = sorted(p for p in NATIVE if ro_by.get(p) and not ro_by[p]["disabled"])
print("  lzh-brain（只读基线）启用：%s" % (ro_alive or "（无）"))
check("lzh-brain 的启用集合 ⊆ 只读档允许集", set(ro_alive) <= ALLOW_RO, str(set(ro_alive) - ALLOW_RO))
check("lzh-brain 没开 shell/写文件（只读档语义）",
      not ({"tool-bash", "tool-pwsh", "tool-fs"} & set(ro_alive)), str(ro_alive))
check("lzh-brain 在册我们的工具面插件",
      any(e["name"] == "@lzh/lzh-plugin" for e in ro_entries), "插件缺失")

full_entries = parse(os.environ["DUMP_FULL"])
full_by = {e["id"]: e for e in full_entries}
full_off = sorted(p for p in NATIVE if not full_by.get(p) or full_by[p]["disabled"])
print("  lzh-brain-full（完全权限）仍关闭：%s" % (full_off or "（无，17 个全开）"))
check("lzh-brain-full 的 17 个原生提供方一个不落全部启用",
      not full_off and all(p in full_by for p in NATIVE), str(full_off))
check("lzh-brain-full 的启用集合 ⊆ 完全权限允许集（原版能力）",
      set(NATIVE) <= ALLOW_FULL, "允许集缺条目")
check("lzh-brain-full 在册我们的工具面插件",
      any(e["name"] == "@lzh/lzh-plugin" for e in full_entries), "插件缺失")
sys.exit(0 if bad == 0 else 1)
PYEOF
)
if [ $? -eq 0 ]; then ok "按档工具面：只读基线全关、完全权限 17 个全开，两侧都挂着我们的工具面"; else bad "按档工具面断言失败"; fi

# --------------------------------------------------------- ③ 后端（门禁）就绪
say "③ 梨侧后端（门禁 + 领域端点 + 审计）:$API_PORT"
api_ok() {
  python - "$API" <<'PY'
import json, sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1] + "/api/novel/list", timeout=10) as r:
        sys.exit(0 if json.loads(r.read().decode("utf-8")).get("code") == 0 else 1)
except Exception:
    sys.exit(1)
PY
}
start_backend() {
  stop_backend
  if [ -n "$1" ]; then
    ( cd "$REPO/backend" && ASSISTANT_ENGINE="$1" DSH_CLI_ENTRY="$HERE/profile-brain/kernel-entry.mjs" \
        python -m uvicorn app.main:app --port "$API_PORT" --loop asyncio > "$OUT/backend.log" 2>&1 ) &
  else
    ( cd "$REPO/backend" && python -m uvicorn app.main:app --port "$API_PORT" --loop asyncio > "$OUT/backend.log" 2>&1 ) &
  fi
  BPID=$!
  for i in $(seq 1 60); do sleep 2; if api_ok; then return 0; fi; done
  tail -10 "$OUT/backend.log"
  return 1
}
if start_backend dsh; then ok "后端就绪（ASSISTANT_ENGINE=dsh，CLI 入口=加了桩路由的壳子）"; else bad "后端起不来"; exit 1; fi

# ------------------------------------------------------ ④ 能力闸门四项（按档）
say "④ 能力闸门四项 × 三档（assess_assistant_capabilities，按档断言）"
( cd "$REPO/backend" && python - <<'PYEOF'
import sys
sys.path.insert(0, ".")
from app.core import dsh_bridge, dsh_profile

# 三档一表：档位 → profile → 期望
# 依据 T-142：写面由确认门把关，允许 2 个写工具（save_chapter_content / outline.update）
# ⇒ 模板自带的工具面里有写面，判据必须按档，而不再是"三档全绿"：
#   · read_only：① 工具面白名单 / ② 权限档**必须红**（理由是人话：只允许查看 + 不放行写工具），
#     其余项必须绿 —— 这一档的写面仍然为空，写工具仍然进不去；
#   · workspace_write / full：四项全绿（工作区档若因缺工作区目录红，属于按档正确拒绝）。
WRITE_FACE_DENY_KEYS = ("tool_whitelist", "permission_gate")
plan = [
    ("read_only", dsh_profile.profile_for_access_mode("read_only"), "deny_write_face"),
    ("workspace_write", dsh_profile.profile_for_access_mode("workspace_write"), "green"),
    ("full", dsh_profile.profile_for_access_mode("full"), "green"),
]
bad = 0
for mode, profile, expect in plan:
    caps = dsh_bridge.assess_assistant_capabilities(
        tier="global", profile=profile, access_mode=mode
    )
    by = {c.key: c for c in caps}
    reds = [c for c in caps if not c.ok]
    note = ""
    if expect == "deny_write_face":
        denied = [(k, by.get(k)) for k in WRITE_FACE_DENY_KEYS]
        reasons = " ".join((c.evidence if c else "") for _k, c in denied)
        wrongly_green = [k for k, c in denied if c is None or c.ok]
        human = "只允许查看" in reasons and "不放行写工具" in reasons
        others = [c for c in caps if c.key not in WRITE_FACE_DENY_KEYS]
        verdict = not wrongly_green and human and all(c.ok for c in others)
        note = "（依据 T-142：这一档写面必须为空 ⇒ 那两项按档拒绝才对）"
        if not human:
            note += " 理由不是人话/不是按写面拒绝：" + reasons[:200]
        if wrongly_green:
            note += " 本应拒绝却放行的：" + ",".join(wrongly_green)
    else:
        verdict = not reds
        if mode == "workspace_write" and reds:
            # 工作区档允许终端，但终端要求策略里配了工作区目录：没配就是「按档正确拒绝」
            joined = " ".join(c.evidence for c in reds)
            if "未设置工作区目录" in joined or "workspace_root 为空" in joined:
                note = "（按档正确拒绝：终端需要工作区目录）"
                verdict = True
    print("  [%s] %s 档 → profile %s%s" % ("GREEN" if verdict else "RED", mode, profile, note))
    for c in caps:
        print("        [%s] %s %s" % ("ok" if c.ok else "NO", c.key, c.evidence))
    if not verdict:
        bad += 1
sys.exit(0 if bad == 0 else 1)
PYEOF
)
if [ $? -eq 0 ]; then ok "三档闸门都按档判定通过（只读 / 工作区 / 完全权限）"; else bad "闸门还有未接通项"; fi

# ------------------------------------------------------------- 模型桩
start_stub() {
  stop_stub
  ( cd "$REPO/backend" && python scripts/lzh_llm_stub.py --port "$STUB_PORT" --tool "$1" --args "$2" --prefix "助手路径联调" > "$3" 2>&1 ) &
  STUB_PID=$!
  for i in $(seq 1 30); do
    sleep 1
    port_up "$STUB_PORT" || continue
    if grep -q "tool=$1" "$3" 2>/dev/null; then return 0; fi
  done
  return 1
}

# ------------------------------------- ⑤ 放行：真内核 → 梨侧 novels.list
say "⑤ 放行用例：助手路径调梨侧 novels.list（全局档）"
SID_ALLOW="t117-allow-$RUN_STAMP"
start_stub lzh_query_novels '{}' "$OUT/stub-allow.log" || bad "模型桩起不来"

( cd "$REPO/backend" && LZH_SESSION_ID="$SID_ALLOW" OUT_FILE="$(fspath "$OUT/e2e-allow.json")" python - <<'PY'
import asyncio, json, os, sys
sys.path.insert(0, os.getcwd())
from app.core import dsh_bridge

res = asyncio.run(dsh_bridge.run_assistant_task("请列出我的作品", tier="global", timeout_s=180.0))
dump = {
    "ok": res.ok, "status": res.status, "exit_code": res.exit_code,
    "elapsed_s": res.elapsed_s, "text": res.text, "stderr_tail": res.stderr_tail,
    "reason": res.reason,
    "capabilities": [
        {"key": c.key, "label": c.label, "ok": c.ok} for c in (res.capabilities or ())
    ],
}
open(os.environ["OUT_FILE"], "w", encoding="utf-8").write(json.dumps(dump, ensure_ascii=False, indent=1))
print("  status=%s ok=%s elapsed=%ss" % (res.status, res.ok, res.elapsed_s))
print("  内核 stdout（模型回复）：%s" % (res.text or "（空）")[:400])
sys.exit(0 if (res.ok and res.status == "ok" and res.text.strip()) else 1)
PY
)
if [ $? -eq 0 ]; then ok "真内核子进程跑完，stdout 非空"; else bad "助手路径没跑通"; fi

E2E_ALLOW="$(fspath "$OUT/e2e-allow.json")" python - <<'PY'
import json, os, sys
d = json.load(open(os.environ["E2E_ALLOW"], encoding="utf-8"))
err = d.get("stderr_tail") or ""
text = d.get("text") or ""
caps = [c for c in d.get("capabilities") or [] if c.get("ok")]
bad = 0

def check(label, cond, extra=""):
    global bad
    print("  [%s] %s%s" % ("PASS" if cond else "FAIL", label, "" if cond else "：" + extra[:300]))
    if not cond:
        bad += 1

# 依据 T-142：写面打开后工具面是 5 只读 + 2 写；这里钉的是"读的 5 个一个不少、
# 写的恰好是写死的那两个"，不是"仍然是 5 个"（多一个写工具也要红）。
face = ("tool face = 7 tools (5 read / 2 write): lzh_query_novels, lzh_list_chapters, "
        "lzh_read_chapter, lzh_read_outline, lzh_list_characters, "
        "lzh_save_chapter_content, lzh_update_outline")
check("内核侧工具面 = 我们的 5 只读 + 2 写（依据 T-142）", face in err, err[-400:])
check("插件留痕 OK novels.list（真回了一次门禁）", "OK novels.list" in err, err[-400:])
check("内核 stdout 带回梨侧真数据（工具结果进了模型上下文）", '"items"' in text and "count" in text, text[:300])
check("能力闸门四项在结果里也是全绿", len(caps) == 4, json.dumps(caps, ensure_ascii=False))
sys.exit(0 if bad == 0 else 1)
PY
if [ $? -eq 0 ]; then ok "端到端放行：工具面来自我们、真调用、真数据回到模型"; else bad "放行用例的断言没过"; fi

OFFERED=$(grep -o 'offered_tools=[^ ]*' "$OUT/stub-allow.log" | head -1 | cut -d= -f2-)
MISSING_TOOLS=""
for t in lzh_list_chapters lzh_list_characters lzh_query_novels lzh_read_chapter lzh_read_outline; do
  case ",$OFFERED," in *",$t,"*) ;; *) MISSING_TOOLS="$MISSING_TOOLS $t" ;; esac
done
if [ -z "$MISSING_TOOLS" ] && [ -n "$OFFERED" ]; then
  ok "模型实际看到的 tools 含我们这 5 个（本档全部：$OFFERED）"
else
  bad "模型看到的 tools 缺我们的领域工具：$MISSING_TOOLS"; head -6 "$OUT/stub-allow.log"
fi

audit_query() {
  SID="$1" AUDIT_PATH="$(fspath "$2")" API="$API" python - <<'PY'
import json, os, sys, urllib.request
url = os.environ["API"] + "/api/settings/audit-logs?limit=20&session_id=" + os.environ["SID"]
try:
    with urllib.request.urlopen(url, timeout=20) as r:
        rows = json.loads(r.read().decode("utf-8")).get("data") or []
except Exception as exc:
    print("  审计查询失败：%s" % exc)
    sys.exit(2)
open(os.environ["AUDIT_PATH"], "w", encoding="utf-8").write(json.dumps(rows, ensure_ascii=False, indent=1))
for row in rows:
    print("  %s tool=%s success=%s error=%s" % (
        row.get("created_at") or row.get("timestamp") or "-",
        row.get("tool_name"), row.get("success"), (row.get("error") or "")[:90]))
sys.exit(0)
PY
}
# HTTP 路径的审计行没有 session_id（dsh_bridge 不把对话 session 传进内核），
# 于是"这次调用"只能按自增 id 定位：先记下当前最大 id，再找比它新的行。
audit_max_id() {
  API="$API" python - <<'PY'
import json, os, urllib.request
with urllib.request.urlopen(os.environ["API"] + "/api/settings/audit-logs?limit=20", timeout=20) as r:
    rows = json.loads(r.read().decode("utf-8")).get("data") or []
ids = [int(row.get("id") or 0) for row in rows]
print(max(ids) if ids else 0)
PY
}
audit_since() {  # $1=起始 id $2=输出文件
  MARK="$1" AUDIT_PATH="$(fspath "$2")" API="$API" python - <<'PY'
import json, os, sys, urllib.request
with urllib.request.urlopen(os.environ["API"] + "/api/settings/audit-logs?limit=20", timeout=20) as r:
    rows = json.loads(r.read().decode("utf-8")).get("data") or []
fresh = [row for row in rows if int(row.get("id") or 0) > int(os.environ["MARK"])]
open(os.environ["AUDIT_PATH"], "w", encoding="utf-8").write(json.dumps(fresh, ensure_ascii=False, indent=1))
for row in fresh:
    print("  %s tool=%s success=%s error=%s" % (
        row.get("created_at") or "-", row.get("tool_name"), row.get("success"),
        (row.get("error") or "")[:90]))
sys.exit(0)
PY
}

say "⑤b 梨侧审计（session_id=$SID_ALLOW）"
audit_query "$SID_ALLOW" "$OUT/audit-allow.json"
ALLOW_PATH="$(fspath "$OUT/audit-allow.json")" python - <<'PY'
import json, os, sys
rows = json.load(open(os.environ["ALLOW_PATH"], encoding="utf-8"))
hit = [r for r in rows if r.get("tool_name") == "novels.list" and r.get("success")]
print("  放行审计行：%s" % (json.dumps(hit[:1], ensure_ascii=False)[:320] or "（无）"))
sys.exit(0 if hit else 1)
PY
if [ $? -eq 0 ]; then ok "梨侧审计记下了这次真调用（工具名/参数/结果状态）"; else bad "审计里查不到这次调用"; fi

say "⑤c 用户真正走的那条路：POST /api/ai/chat（ASSISTANT_ENGINE=dsh）"
SID_HTTP="t117-http-$RUN_STAMP"
MARK_HTTP_ALLOW=$(audit_max_id)
API="$API" SID="$SID_HTTP" OUT_FILE="$(fspath "$OUT/http-allow.json")" python - <<'PY'
import json, os, sys, urllib.request
body = json.dumps({
    "messages": [{"role": "user", "content": "请列出我的作品"}],
    "session_id": os.environ["SID"],
}).encode("utf-8")
req = urllib.request.Request(os.environ["API"] + "/api/ai/chat", data=body,
                             headers={"content-type": "application/json"}, method="POST")
try:
    with urllib.request.urlopen(req, timeout=300) as r:
        body = json.loads(r.read().decode("utf-8"))
except Exception as exc:
    print("  /api/ai/chat 调用失败：%s" % exc)
    sys.exit(1)
open(os.environ["OUT_FILE"], "w", encoding="utf-8").write(json.dumps(body, ensure_ascii=False, indent=1))
data = body.get("data") or {}
print("  code=%s engine=%s" % (body.get("code"), data.get("engine")))
print("  response=%s" % (str(data.get("response") or "")[:300] or body.get("msg")))
sys.exit(0 if (body.get("code") == 0 and data.get("engine") == "dsh") else 1)
PY
if [ $? -eq 0 ]; then ok "api/ai.py 的 ai_chat 真跑进了内核（engine=dsh）"; else bad "ai_chat 没走内核"; fi
HTTP_PATH="$(fspath "$OUT/http-allow.json")" python - <<'PY'
import json, os, sys
d = json.load(open(os.environ["HTTP_PATH"], encoding="utf-8"))
text = str(((d.get("data") or {}).get("response")) or "")
print("  [%s] 用户看到的回复里带回了梨侧数据（工具调用真发生过）" % ("PASS" if ('"items"' in text or "count" in text) else "FAIL"))
sys.exit(0 if ('"items"' in text or "count" in text) else 1)
PY
if [ $? -eq 0 ]; then ok "HTTP 回复里的数据来自梨侧真库"; else bad "HTTP 回复里没有工具结果"; fi
say "⑤d 这条 HTTP 调用在梨侧留下的审计行（按 id 定位）"
audit_since "$MARK_HTTP_ALLOW" "$OUT/audit-http-allow.json"
HTTP_AUDIT="$(fspath "$OUT/audit-http-allow.json")" python - <<'PY'
import json, os, sys
rows = json.load(open(os.environ["HTTP_AUDIT"], encoding="utf-8"))
hit = [r for r in rows if r.get("tool_name") == "novels.list" and r.get("success")]
print("  放行审计行：%s" % (json.dumps(hit[:1], ensure_ascii=False)[:320] or "（无）"))
sys.exit(0 if hit else 1)
PY
if [ $? -eq 0 ]; then ok "用户那条路（HTTP）也落了审计：工具名/参数/结果状态齐全"; else bad "HTTP 路径没有审计行"; fi

# ============================ ⑥ 写拒绝（D-26 写边界）：真内核 + 真门禁 + 真审计
# 依据 D-26（用户裁定：孵化 AI 项目外只读）—— 读可跨项目、写只能落在当前项目。
# 本段原来用「只读工具 chapters.list + novel_id=999999」触发拒绝；按 D-26 读别的作品
# 已放行，那个触发前提就不成立了。现在改成**写**：用孵化档真实登记的写工具
# world_setting.create（agent_tier 的孵化键上限，不是猜的）对**别的作品**发起调用。
say "⑥ 写拒绝用例 A：孵化档写别的作品（world_setting.create）"

# D-26 的用例需要两部**真实**作品：A = 当前孵化项目，B = 别的作品。
# 从梨侧真接口取，不写死 id —— 写死 id 换台机器就是假绿。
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
# （save_chapter_content / outline.update，见 tool-face.json 与 verify-tools.sh ⑧）；
# 本格要试的是孵化档的 world_setting.create —— 它不在写面里，模型在内核里发不出这个
# tool_call。夹具插件只补这一个写工具名，转发协议与 lib/index.js 的 gate() 同一套
# （同一个 LZH_GATE_URL、同一请求体、"未执行："回给模型）⇒ 门禁裁决 / 档位映射 /
# 审计全是真的，只有"工具是谁声明的"这一项是夹具。
WRITE_OVERLAY="$OUT/overlay-write-probe.yml"
sed "s/__STUB_PORT__/$STUB_PORT/" "$HERE/fixture/overlay-write-probe.yml" > "$WRITE_OVERLAY"
SID_WRITE="t178-write-$RUN_STAMP"
start_stub lzh_create_world_setting "{\"novel_id\":\"$NOVEL_B\",\"name\":\"越界设定\"}" "$OUT/stub-write.log" || bad "模型桩起不来（写拒绝用例）"
( cd "$REPO/backend" && LZH_SESSION_ID="$SID_WRITE" LZH_NOVEL_ID="$NOVEL_A" \
    LZH_OVERLAY="$(fspath "$WRITE_OVERLAY")" OUT_FILE="$(fspath "$OUT/e2e-write-deny.json")" python - <<'PY'
import asyncio, json, os, sys
sys.path.insert(0, os.getcwd())
from app.core import dsh_bridge

res = asyncio.run(dsh_bridge.run_assistant_task("把世界观设定加到别的作品里", tier="incubation", timeout_s=180.0))
open(os.environ["OUT_FILE"], "w", encoding="utf-8").write(json.dumps({
    "ok": res.ok, "status": res.status, "text": res.text,
    "stderr_tail": res.stderr_tail, "reason": res.reason,
}, ensure_ascii=False, indent=1))
print("  status=%s" % res.status)
print("  内核 stdout（模型收到的工具结果）：%s" % (res.text or "（空）")[:400])
sys.exit(0)
PY
)
WRITE_PATH="$(fspath "$OUT/e2e-write-deny.json")" python - <<'PY'
import json, os, sys
d = json.load(open(os.environ["WRITE_PATH"], encoding="utf-8"))
err = d.get("stderr_tail") or ""
text = d.get("text") or ""
bad = 0
def check(label, cond, extra=""):
    global bad
    print("  [%s] %s%s" % ("PASS" if cond else "FAIL", label, "" if cond else "：" + extra[:300]))
    if not cond:
        bad += 1

LEAKS = ("/api/", "http://", "https://", "Traceback", "Exception", "ENOENT", "TypeError")
msg = text.split("未执行：", 1)[-1].strip() if "未执行：" in text else ""
check("内核侧写调用被拒，拒绝原因原样回给了模型/用户", "未执行：" in text, text[:300])
check("插件留痕 DENY(gate) world_setting.create @ 孵化档",
      "DENY(gate) world_setting.create profile=lzh-incubate" in err, err[-400:])
check("拒绝理由是中文人话（不含端点名 / URL / 异常名）",
      bool(msg) and ("该调用需要确认" in msg or "无权调用" in msg or "只能修改当前项目" in msg)
      and not any(t in msg for t in LEAKS), msg[:300])
print("  拒绝理由原文：%s" % (msg or "（空）"))
sys.exit(0 if bad == 0 else 1)
PY
if [ $? -eq 0 ]; then ok "孵化档写别的作品被门禁拒绝，人话原因回到模型（插件侧有 DENY 留痕）"; else bad "写拒绝用例的内核侧形态不符"; fi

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
# agent_runtime.execute_and_audit 的围栏里（真引擎的唯一执行入口，不是另抄一份）。
say "⑥b 写拒绝用例 B：D-26 写围栏原文 + handler 零调用（真引擎 execute_and_audit）"
SID_FENCE="t178-fence-$RUN_STAMP"
( cd "$REPO/backend" && PYTHONIOENCODING=utf-8 python "$HERE/fixture/write_fence_probe.py" \
    --scope "$NOVEL_A" --target "$NOVEL_B" --session "$SID_FENCE" \
    > "$OUT/e2e-write-fence.json" 2> "$OUT/e2e-write-fence.err" )
FENCE_PATH="$(fspath "$OUT/e2e-write-fence.json")" FENCE_ERR="$(fspath "$OUT/e2e-write-fence.err")" python - <<'PY'
import json, os, sys
d = json.load(open(os.environ["FENCE_PATH"], encoding="utf-8"))
reason = d.get("denial_reason") or d.get("error") or ""
bad = 0
def check(label, cond, extra=""):
    global bad
    print("  [%s] %s%s" % ("PASS" if cond else "FAIL", label, "" if cond else "：" + extra[:300]))
    if not cond:
        bad += 1

check("写别的作品被围栏拒绝（success=False）", d.get("success") is False, json.dumps(d, ensure_ascii=False)[:300])
check("拒绝原因是 D-26 的人话原话「只能修改当前项目的内容」", "只能修改当前项目的内容" in reason, reason[:300])
check("拒绝原因点名了两部作品（当前项目 / 被改的作品）",
      str(d.get("scope")) in reason and str(d.get("target")) in reason, reason[:300])
check("拒绝理由不含端点名 / URL / 异常名",
      not any(t in reason for t in ("/api/", "http://", "Traceback", "Exception")), reason[:300])
check("handler 零调用（零数据访问、零副作用）", d.get("handler_calls") == 0, str(d.get("handler_calls")))
print("  拒绝理由原文：%s" % reason)
print("  引擎日志尾部（围栏拦截那行）：%s" % (open(os.environ["FENCE_ERR"], encoding="utf-8", errors="replace").read().strip().splitlines() or [""])[-1][:200])
sys.exit(0 if bad == 0 else 1)
PY
if [ $? -eq 0 ]; then ok "D-26 写围栏：别的作品被拒、理由是人话原话、handler 一次没被调用"; else bad "D-26 写围栏不符"; fi

say "⑥c 写拒绝的梨侧审计（session_id=$SID_FENCE）"
audit_query "$SID_FENCE" "$OUT/audit-write-fence.json"
WRITE_AUDIT="$(fspath "$OUT/audit-write-fence.json")" python - <<'PY'
import json, os, sys
rows = json.load(open(os.environ["WRITE_AUDIT"], encoding="utf-8"))
denied = [r for r in rows if r.get("tool_name") == "world_setting.create" and not r.get("success")]
leaked = [r for r in rows if r.get("tool_name") == "world_setting.create" and r.get("success")]
print("  拒绝审计行：%s" % (json.dumps(denied[:1], ensure_ascii=False)[:400] or "（无）"))
print("  同会话成功写入 world_setting.create 的行数：%d（零数据访问）" % len(leaked))
ok = bool(denied) and "只能修改当前项目的内容" in str(denied[0].get("error") or "") and not leaked
sys.exit(0 if ok else 1)
PY
if [ $? -eq 0 ]; then ok "梨侧审计记下这次写拒绝（原因原文），且该会话零成功写入"; else bad "写拒绝没有审计行"; fi

# ==================== ⑥d 读放行（D-26 前半句）：孵化档读别的作品返回真数据
# 依据 D-26（用户裁定：孵化 AI 项目外只读）：「孵化项目以外的**只能查看**」——
# 这一格是新增用例，钉的正是"查看无障碍"：当前项目 = A，模型读 B，必须放行且拿到真数据。
say "⑥d 读放行用例：孵化档读别的作品（chapters.list，A=$NOVEL_A 读 B=$NOVEL_B）"
SID_READALLOW="t178-readallow-$RUN_STAMP"
start_stub lzh_list_chapters "{\"novel_id\":\"$NOVEL_B\"}" "$OUT/stub-readallow.log" || bad "模型桩起不来（读放行用例）"
( cd "$REPO/backend" && LZH_SESSION_ID="$SID_READALLOW" LZH_NOVEL_ID="$NOVEL_A" \
    OUT_FILE="$(fspath "$OUT/e2e-readallow.json")" python - <<'PY'
import asyncio, json, os, sys
sys.path.insert(0, os.getcwd())
from app.core import dsh_bridge

res = asyncio.run(dsh_bridge.run_assistant_task("列出别的作品的章节", tier="incubation", timeout_s=180.0))
open(os.environ["OUT_FILE"], "w", encoding="utf-8").write(json.dumps({
    "ok": res.ok, "status": res.status, "text": res.text,
    "stderr_tail": res.stderr_tail, "reason": res.reason,
}, ensure_ascii=False, indent=1))
print("  status=%s" % res.status)
sys.exit(0)
PY
)
READALLOW_PATH="$(fspath "$OUT/e2e-readallow.json")" NOVEL_B="$NOVEL_B" python - <<'PY'
import json, os, sys
d = json.load(open(os.environ["READALLOW_PATH"], encoding="utf-8"))
err = d.get("stderr_tail") or ""
text = d.get("text") or ""
target = os.environ["NOVEL_B"]
bad = 0
def check(label, cond, extra=""):
    global bad
    print("  [%s] %s%s" % ("PASS" if cond else "FAIL", label, "" if cond else "：" + extra[:300]))
    if not cond:
        bad += 1

check("内核侧没有被拒（读别的作品按 D-26 放行）", "未执行：" not in text, text[:300])
check("插件留痕 OK chapters.list @ 孵化档（真回了一次门禁并放行）",
      "OK chapters.list profile=lzh-incubate" in err, err[-400:])
check("工具结果里是**别的作品**的真数据（novel_id = 目标作品）",
      ('"novel_id": "' + target + '"') in text or ('"novel_id":"' + target + '"') in text, text[:300])
check("带回了真实章节条目（items 非空）", '"items"' in text and '"id"' in text, text[:300])
print("  读放行证据（内核 stdout）：%s" % text[:500])
sys.exit(0 if bad == 0 else 1)
PY
if [ $? -eq 0 ]; then ok "读放行：真内核 + 真插件读别的作品，返回了那部作品的真实章节"; else bad "读放行用例不符（D-26 前半句没落地）"; fi

say "⑥e 读放行的端点上证据（显式声明当前项目 A，读的是 B）"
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

say "⑥f 读放行的梨侧审计（session_id=$SID_READALLOW）"
audit_query "$SID_READALLOW" "$OUT/audit-readallow.json"
READ_AUDIT="$(fspath "$OUT/audit-readallow.json")" python - <<'PY'
import json, os, sys
rows = json.load(open(os.environ["READ_AUDIT"], encoding="utf-8"))
hit = [r for r in rows if r.get("tool_name") == "chapters.list" and r.get("success")]
print("  放行审计行：%s" % (json.dumps(hit[:1], ensure_ascii=False)[:320] or "（无）"))
sys.exit(0 if hit else 1)
PY
if [ $? -eq 0 ]; then ok "读放行也落了审计（工具名/参数/结果状态齐全）"; else bad "读放行没有审计行"; fi

# --------------------------- ⑦ 被拒（HTTP 路径 / 缺必填入参）：用户侧口径
say "⑦ 被拒用例 B：HTTP 助手路径（chapter.read 缺必填入参）"
SID_HTTP_DENY="t117-http-deny-$RUN_STAMP"
start_stub lzh_read_chapter '{}' "$OUT/stub-deny2.log" || bad "模型桩起不来"
MARK_HTTP_DENY=$(audit_max_id)
API="$API" SID="$SID_HTTP_DENY" OUT_FILE="$(fspath "$OUT/http-deny.json")" python - <<'PY'
import json, os, sys, urllib.request
body = json.dumps({
    "messages": [{"role": "user", "content": "把第 1 章读给我"}],
    "session_id": os.environ["SID"],
}).encode("utf-8")
req = urllib.request.Request(os.environ["API"] + "/api/ai/chat", data=body,
                             headers={"content-type": "application/json"}, method="POST")
try:
    with urllib.request.urlopen(req, timeout=300) as r:
        body = json.loads(r.read().decode("utf-8"))
except Exception as exc:
    print("  /api/ai/chat 调用失败：%s" % exc)
    sys.exit(1)
open(os.environ["OUT_FILE"], "w", encoding="utf-8").write(json.dumps(body, ensure_ascii=False, indent=1))
data = body.get("data") or {}
text = str(data.get("response") or "")
print("  code=%s engine=%s" % (body.get("code"), data.get("engine")))
print("  response=%s" % (text[:400] or body.get("msg")))
sys.exit(0 if (body.get("code") == 0 and "未执行：" in text) else 1)
PY
if [ $? -eq 0 ]; then ok "HTTP 助手路径把拒绝原因原样回给了用户（没有静默放行）"; else bad "HTTP 路径的拒绝形态不符"; fi
say "⑦b 拒绝审计（这次 HTTP 调用之后新增的行）"
audit_since "$MARK_HTTP_DENY" "$OUT/audit-deny2.json"
DENY2="$(fspath "$OUT/audit-deny2.json")" python - <<'PY'
import json, os, sys
rows = json.load(open(os.environ["DENY2"], encoding="utf-8"))
denied = [r for r in rows if r.get("tool_name") == "chapter.read" and not r.get("success")]
leaked = [r for r in rows if r.get("tool_name") == "chapter.read" and r.get("success")]
print("  拒绝审计行：%s" % (json.dumps(denied[:1], ensure_ascii=False)[:400] or "（无）"))
print("  同期成功读取 chapter.read 的行数：%d（零数据访问）" % len(leaked))
sys.exit(0 if (denied and not leaked) else 1)
PY
if [ $? -eq 0 ]; then ok "拒绝也有审计行，且零成功读取"; else bad "拒绝审计不符"; fi

# --------------------------------------------------- ⑧ 门禁探针（写工具不放行）
say "⑧ 门禁探针：写工具一律不放行，只读工具放行"
API="$API" python - <<'PY'
import json, os, sys, urllib.request

def gate(tool, profile):
    req = urllib.request.Request(os.environ["API"] + "/api/agent/authorize",
                                 data=json.dumps({"tool": tool, "profile": profile}).encode("utf-8"),
                                 headers={"content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))

cases = [
    ("写工具 save_chapter_content @ 全局档", "save_chapter_content", "lzh-assistant", False),
    ("写工具 novel.create @ 全局档", "novel.create", "lzh-assistant", False),
    ("只读工具 novels.list @ 全局档", "novels.list", "lzh-assistant", True),
    ("只读工具 chapters.list @ 全局档", "chapters.list", "lzh-assistant", True),
]
bad = 0
for label, tool, profile, want in cases:
    body = gate(tool, profile)
    got = body.get("allowed") is True
    mark = "PASS" if got == want else "FAIL"
    if got != want:
        bad += 1
    print("  [%s] %s -> allowed=%s（期望 %s）%s" % (mark, label, got, want,
          "" if got == want else "：" + str(body.get("message"))[:180]))
sys.exit(0 if bad == 0 else 1)
PY
if [ $? -eq 0 ]; then ok "写工具两档都被拒，只读工具放行"; else bad "门禁边界不符"; fi

# ------------------------------------------------------ ⑨ 恢复 legacy 仍正常
say "⑨ 恢复：ASSISTANT_ENGINE 不设置 ⇒ 旧链路（legacy）照常"
( cd "$REPO/backend" && env -u ASSISTANT_ENGINE python -c "
import sys; sys.path.insert(0, '.')
from app.core import dsh_bridge
print('  assistant_engine() =', dsh_bridge.assistant_engine())
sys.exit(0 if dsh_bridge.assistant_engine() == 'legacy' else 1)
" )
if [ $? -eq 0 ]; then ok "开关未设置时解析为 legacy（默认没被改）"; else bad "默认引擎不是 legacy"; fi

free_port "$LEGACY_PORT"
( python "$HERE/profile-brain/legacy_stub.py" --port "$LEGACY_PORT" --text "legacy-ok" > "$OUT/legacy-stub.log" 2>&1 ) &
LEGACY_PID=$!
for i in $(seq 1 20); do sleep 1; port_up "$LEGACY_PORT" && break; done
if start_backend ""; then ok "后端以「不设 ASSISTANT_ENGINE」重启（legacy）"; else bad "后端重启失败"; fi
API="$API" LEGACY_BASE="http://127.0.0.1:$LEGACY_PORT/v1" OUT_FILE="$(fspath "$OUT/http-legacy.json")" python - <<'PY'
import json, os, sys, urllib.request
body = json.dumps({
    "messages": [{"role": "user", "content": "你好"}],
    "provider": "custom",
    "model": "legacy-stub-model",
    "apiKey": "stub-key",
    "baseUrl": os.environ["LEGACY_BASE"],
}).encode("utf-8")
req = urllib.request.Request(os.environ["API"] + "/api/ai/chat", data=body,
                             headers={"content-type": "application/json"}, method="POST")
try:
    with urllib.request.urlopen(req, timeout=300) as r:
        body = json.loads(r.read().decode("utf-8"))
except Exception as exc:
    print("  /api/ai/chat（legacy）调用失败：%s" % exc)
    sys.exit(1)
open(os.environ["OUT_FILE"], "w", encoding="utf-8").write(json.dumps(body, ensure_ascii=False, indent=1))
data = body.get("data") or {}
print("  code=%s engine=%s response=%s" % (body.get("code"), data.get("engine"),
      str(data.get("response") or "")[:160] or body.get("msg")))
sys.exit(0 if (body.get("code") == 0 and data.get("engine") == "legacy") else 1)
PY
if [ $? -eq 0 ]; then ok "legacy 冒烟通过：回复来自旧链路（engine=legacy）"; else bad "legacy 冒烟失败（旧链路受影响）"; fi

say "汇总"
if [ "$FAILS" -eq 0 ]; then echo "  全部断言通过（0 失败）"; echo "  证据目录：$OUT"; exit 0; fi
echo "  $FAILS 项失败；证据目录：$OUT"; exit 1
