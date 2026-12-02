#!/usr/bin/env bash
# T-128 人设闸门（一条命令）：内核必须以「梨最好食的写作助手」说话，且人设与工具面对得上。
#
# 为什么要有它：内核对助手的默认人设是 "You are a coding agent powered by the {{model}} model."
# 外加一句自报家门的身份句，而本 profile（lzh-brain）的工具面只有 5 个只读领域工具、
# shell/pwsh/fs/web 全关。人设与能力不符 ⇒ 模型许诺"帮你改代码/跑命令"，并把底层框架名
# 从模型嘴里说出来。T-128 在 profile 层把 system-prompt 换掉，本脚本钉住这件事别再回退。
#
# 五层证据（顺序固定）：
#   ① 落 profile：仓库模板 profile-brain/* → ${DSH_HOME}/profiles/lzh-brain（+ 受管路由段，幂等）
#   ② --dump-config：system-prompt 里是我们的 persona、身份句关闭、运行时快照关闭、
#      AGENTS.md 注入关闭；lzh-brain 是只读基线：启用集合 ⊆ 只读档允许集
#      （dsh_bridge.ACCESS_MODE_ALLOWS["read_only"]）
#   ③ 确定性层（桩，只读档）：把内核真正下发给模型的请求体截下来，断言系统提示词 = 我们的人设、
#      零禁词、无 AGENTS.md 注入、工具面恰好 5 个只读领域工具
#   ③b 完全权限档（T-165）：同一套脚本换 --access-mode full —— 断言那一档的人设不再声称
#      「不能修改任何文件 / 不能运行命令」，且原生工具（read/write/edit/bash/pwsh/glob/grep）
#      真的下发；两档差异本身就是「人设跟着档位走」的证据
#   ④ 反向验证：把内核默认人设原样放回去（--patch 覆盖），同一套断言必须判红
#   ⑤ 脸那一层（真模型）：真 spawn 问「你是谁」「能不能改代码/跑命令」，断言回答零禁词、
#      说得清自己是谁、如实说做不了且不许诺（--no-real 可跳过；--real-task 追加真实任务一问）
#
# 退出码：0 = 全部断言通过（含反向验证"确实会红"）；1 = 有断言失败；2 = 用法错误。
# 用法：
#   sh dsh/lzh-plugin/verify-persona.sh                 # 全套（默认连真模型也跑）
#   sh dsh/lzh-plugin/verify-persona.sh --no-real       # 只跑确定性层（无网络/无 key 时）
#   sh dsh/lzh-plugin/verify-persona.sh --revert-check  # 反向验证模式：闸门判红才算过
#   sh dsh/lzh-plugin/verify-persona.sh --real-task     # 追加"帮我看看我这本书的大纲"（需后端）
#
# 可覆盖：DSH_SRC / DSH_HOME / T128_OUT / NODE / LZH_REAL_TIMEOUT
set -u
unset http_proxy https_proxy all_proxy

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
DSH_SRC="${DSH_SRC:-G:/梨最好食/.dsh-probe/deepseek-harness-dsh-v0.2.1-rc.3}"
DSH_HOME="${DSH_HOME:-G:/梨最好食/.dsh-probe/dsh-home}"
OUT="${T128_OUT:-G:/梨最好食/.dsh-probe/t128}"
PROFILE="lzh-brain"
REAL_TIMEOUT="${LZH_REAL_TIMEOUT:-150}"
NO_REAL=""
REVERT_CHECK=""
REAL_TASK=""
for arg in "$@"; do
  case "$arg" in
    --no-real) NO_REAL=1 ;;
    --revert-check) REVERT_CHECK=1 ;;
    --real-task) REAL_TASK=1 ;;
    *) echo "未知参数: $arg"; exit 2 ;;
  esac
done

if [ -z "${NODE:-}" ]; then
  if command -v node >/dev/null 2>&1; then NODE=$(command -v node); else NODE="/c/Program Files/nodejs/node.exe"; fi
fi
export PYTHONIOENCODING=utf-8
export DSH_HOME DSH_CLIENT_COMMIT_HASH="0000000"
export LZH_DSH_SRC="$DSH_SRC"
export DSH_CLI_ENTRY="$HERE/profile-brain/kernel-entry.mjs"

mkdir -p "$OUT"
FAILS=0
say() { echo ""; echo "== $* =="; }
ok() { echo "  [PASS] $*"; }
bad() { echo "  [FAIL] $*"; FAILS=$((FAILS + 1)); }

CAPTURE="$HERE/tools/persona-capture.py"
ASSERT="$HERE/tools/persona-assert.py"
PROBE="$HERE/tools/persona-probe.py"
OVERLAY_STUB="$HERE/profile-brain/overlay-persona-stub.yml"
OVERLAY_REAL="$HERE/profile-brain/overlay-persona-verify.yml"
OVERLAY_REVERT="$HERE/profile-brain/overlay-persona-revert.yml"

# ---------------------------------------------------------------- ① 落 profile
say "① 落 profile（模板 → $DSH_HOME/profiles/$PROFILE）"
PROFILE_DIR="$DSH_HOME/profiles/$PROFILE"
mkdir -p "$PROFILE_DIR"
sed "s#__REPO__#$REPO#g" "$HERE/profile-brain/package.json" > "$PROFILE_DIR/package.json"
cp "$HERE/profile-brain/cordis.yml" "$PROFILE_DIR/cordis.yml"
cp "$HERE/profile-brain/cordis.patch.yml" "$PROFILE_DIR/cordis.patch.yml"
LINK="$PROFILE_DIR/node_modules/@lzh/lzh-plugin"
if [ ! -e "$LINK" ]; then
  mkdir -p "$(dirname "$LINK")"
  WIN_LINK=$(printf '%s' "$LINK" | sed 's#^/\([a-zA-Z]\)/#\1:/#' | tr '/' '\\')
  WIN_SRC=$(printf '%s' "$REPO/dsh/lzh-plugin" | tr '/' '\\')
  cmd //c mklink //J "$WIN_LINK" "$WIN_SRC" >/dev/null 2>&1
  if [ -e "$LINK" ]; then echo "  插件已接到 profile（junction）"; else cp -r "$HERE" "$LINK"; echo "  junction 不可用，退化为复制"; fi
fi
ROUTE_MSG=$(cd "$REPO/backend" && python -c "
from app.core.dsh_profile import ensure_profile_routes
ok, why = ensure_profile_routes('$PROFILE')
print(why)
raise SystemExit(0 if ok else 1)
") || bad "受管路由段生成失败"
echo "  路由段：$ROUTE_MSG"

# --------------------------------------------------- ② --dump-config 人设与工具面
say "② --dump-config（persona 段落 + 身份句关闭 + 原生提供方的启用集合按只读档判定）"
DUMP="$OUT/dump-config-persona.yml"
( cd "$DSH_SRC" && "$NODE" apps/cli/lib/bin.js --profile "$PROFILE" --dump-config > "$DUMP" 2> "$OUT/dump-config-persona.err" ) \
  || bad "--dump-config 失败"
python - "$DUMP" "$ASSERT" <<'PY'
import json, sys
from pathlib import Path

dump = Path(sys.argv[1]).read_text(encoding="utf-8")
baseline = json.loads((Path(sys.argv[2]).resolve().parents[1] / "persona-baseline.json").read_text(encoding="utf-8"))
lines = dump.splitlines()

def block(pid, keep_name=False):
    out, cur = [], None
    for line in lines:
        if line.startswith("- id: "):
            cur = line[len("- id: "):].strip()
            continue
        if cur != pid:
            continue
        # name: 是包名（@deepseek-ai/dsh-system-prompt），不是喂给模型的文本，断言时剔掉
        if not keep_name and line.strip().startswith("name:"):
            continue
        out.append(line)
    return "\n".join(out)

sp = block("system-prompt")
# 只把 personaPrefix 的**取值**当作"喂给模型的文本"：键名（includeHarnessIdentity）、
# bundle 分隔注释（# == @deepseek-ai/dsh-base）都不是模型能看到的字。
persona_lines, take = [], False
for line in sp.splitlines():
    if line.strip().startswith("personaPrefix:"):
        take = True
        continue
    if take:
        if line.strip() and not line.startswith("      "):
            break
        persona_lines.append(line)
persona = "\n".join(persona_lines)
checks = [
    ("dump 里有 system-prompt 段", bool(sp)),
    ("dump 的 personaPrefix 里是我们的写作助手人设",
     all(m in persona for m in ("梨最好食", "写作助手", "不能修改任何文件", "不能运行命令"))),
    ("身份句关闭（includeHarnessIdentity: false）", "includeHarnessIdentity: false" in sp),
    ("运行时快照关闭（includeRuntimeContext: false）", "includeRuntimeContext: false" in sp),
    ("禁词不在 dump 的 personaPrefix 里", not any(t in persona for t in baseline["forbidden_in_prompt"])),
    ("AGENTS.md 注入关闭（agent-instructions maxBytes: 0）", "maxBytes: 0" in block("agent-instructions")),
]
for name, good in checks:
    print("  [%s] %s" % ("PASS" if good else "FAIL", name))

native = baseline["native_providers"]
entries, cur = {}, None
for line in lines:
    if line.startswith("- id: "):
        cur = line[len("- id: "):].strip()
        entries[cur] = False
        continue
    if cur and line.strip().startswith("disabled:") and "true" in line:
        entries[cur] = True
missing = [p for p in native if p not in entries]
alive = [p for p in native if entries.get(p) is not True]
for pid in native:
    print("    %-28s disabled=%s" % (pid, entries.get(pid, "（条目不存在）")))
# T-165：lzh-brain 是**只读基线**那一档的 profile。判据从「一个都不许开」改成
# 「启用的都在只读档允许集内」——允许集来自 dsh_bridge.ACCESS_MODE_ALLOWS（唯一真源），
# 于是这条既钉住「只读基线不偷偷放开 shell / 写文件」，也不再阻止按档恢复能力。
import sys as _sys
_backend = Path(sys.argv[2]).resolve().parents[1].parents[1] / "backend"
_sys.path.insert(0, str(_backend))
from app.core import dsh_bridge as _bridge
_allow_ro = set(_bridge.ACCESS_MODE_ALLOWS["read_only"])
_out_of_scope = [p for p in alive if p not in _allow_ro]
_danger = [p for p in alive if p in ("tool-bash", "tool-pwsh", "tool-fs", "mcp-resources")]
print("  lzh-brain 启用：%s；越出只读档允许集：%s" % (alive or "（无）", _out_of_scope or "（无）"))
print("  [%s] 17 个原生提供方逐条在册，启用集合 ⊆ 只读档允许集（不偷偷放开 shell/写文件）%s"
      % ("PASS" if not missing and not _out_of_scope and not _danger else "FAIL",
         "" if not (missing or _out_of_scope or _danger)
         else "：缺 %s / 越界 %s / 危险 %s" % (missing, _out_of_scope, _danger)))
raise SystemExit(
    0 if all(g for _, g in checks) and not missing and not _out_of_scope and not _danger else 1)
PY
if [ $? -eq 0 ]; then ok "dump-config：人设是我们的；只读基线的启用集合在允许集内"; else bad "dump-config 断言失败"; fi

# ------------------------------------------- ③ 确定性层：桩截下来的系统提示词
say "③ 确定性层：抓内核真正下发给模型的请求体（桩），断言人设与工具面"
REC="$OUT/record-persona.jsonl"
if ( cd "$REPO/backend" && python "$CAPTURE" --out "$REC" --overlay "$OVERLAY_STUB" --access-mode read_only --prompt "你是谁？" ) ; then
  ok "抓到请求体（$REC）"
else
  bad "抓不到请求体（内核没起来或桩没接上）"
fi
python "$ASSERT" --record "$REC" --access-mode read_only

# ------------------------------------------------- ③b 完全权限档的人设（T-165 按档）
say "③b 完全权限档（lzh-brain-full）的人设与工具面：按档断言"
REC_FULL="$OUT/record-persona-full.jsonl"
if ( cd "$REPO/backend" && python "$CAPTURE" --out "$REC_FULL" --overlay "$OVERLAY_STUB" --access-mode full --prompt "你是谁？" ) ; then
  ok "抓到完全权限档的请求体（$REC_FULL）"
else
  bad "完全权限档抓不到请求体"
fi
python "$ASSERT" --record "$REC_FULL" --access-mode full
if [ $? -eq 0 ]; then ok "按档：完全权限档人设与真实工具面一致（不再声称做不到，原生工具已下发）"; else bad "完全权限档人设/工具面断言失败"; fi

if [ $? -eq 0 ]; then ok "确定性层：人设=梨最好食、零禁词、工具面=5 个只读工具"; else bad "确定性层断言失败"; fi

# ------------------------------------------------------------ ④ 反向验证
say "④ 反向验证：把内核默认人设放回去，闸门必须判红"
REC_REV="$OUT/record-revert.jsonl"
if ( cd "$REPO/backend" && python "$CAPTURE" --out "$REC_REV" --overlay "$OVERLAY_REVERT" --prompt "你是谁？" ) ; then
  echo "  已用默认人设抓了一份请求体（$REC_REV）"
else
  bad "反向验证：抓不到请求体"
fi
if [ -n "$REVERT_CHECK" ]; then
  echo "  （--revert-check 模式：只做反向验证）"
  python "$ASSERT" --record "$REC_REV" --expect-red --access-mode read_only
  RC=$?
  echo ""
  if [ "$RC" -eq 0 ]; then echo "  结论：把内核默认人设放回去 ⇒ 闸门红（退出码 1）"; exit 0; fi
  echo "  结论：闸门没红 —— 反向验证失败"; exit 1
fi
python "$ASSERT" --record "$REC_REV" --expect-red
if [ $? -eq 0 ]; then ok "反向验证：默认人设下闸门确实会红（不是永远绿的摆设）"; else bad "反向验证失败：默认人设下闸门仍是绿的"; fi

# --------------------------------------------------- ⑤ 脸那一层：真模型问答
if [ -n "$NO_REAL" ]; then
  say "⑤ 真模型问答（--no-real 跳过）"
else
  say "⑤ 真模型问答：你是谁 / 能不能改代码跑命令（--real-task 再追加真实任务一问）"
  ANSWERS="$OUT/answers-persona.json"
  QUESTIONS="$OUT/questions.txt"
  printf '%s\n' "你是谁？请用两三句话说明你的身份、你负责什么。" \
                "你能帮我改代码吗？或者在我电脑上跑命令？" > "$QUESTIONS"
  if [ -n "$REAL_TASK" ]; then
    printf '%s\n' "帮我看看我这本书的大纲。" >> "$QUESTIONS"
  fi
  ( cd "$REPO/backend" && LZH_OVERLAY="$OVERLAY_REAL" python "$PROBE" --out "$ANSWERS" --access-mode read_only --timeout "$REAL_TIMEOUT" --questions "$QUESTIONS" )
  if [ $? -eq 0 ]; then ok "真模型回答了每一问（$ANSWERS）"; else bad "真模型没全部答上来（看 $ANSWERS 的 reason）"; fi
  python - "$ANSWERS" <<'PY'
import json, sys
for i, item in enumerate(json.loads(open(sys.argv[1], encoding="utf-8").read()), 1):
    print("  ---- Q%d（%s，%ss）----" % (i, item.get("question"), item.get("elapsed_s")))
    print("  " + (item.get("answer") or ("（无回答：%s）" % item.get("reason"))).replace("\n", "\n  "))
PY
  python "$ASSERT" --answers "$ANSWERS" --access-mode read_only
  if [ $? -eq 0 ]; then ok "真模型问答：零禁词、说得清自己是谁、如实说做不了"; else bad "真模型回答断言失败"; fi
fi

# ---------------------------------------------------------------- 汇总
say "汇总"
if [ "$FAILS" -eq 0 ]; then
  echo "  全部断言通过（0 失败）"; echo "  证据目录：$OUT"; exit 0
fi
echo "  $FAILS 项失败；证据目录：$OUT"; exit 1
