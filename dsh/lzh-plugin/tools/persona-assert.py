"""人设闸门的判定器 —— 只读事实，不 spawn 任何东西。

两个输入：
  --record  <jsonl>  tools/persona-capture.py 抓下来的「内核下发给模型的请求体」（确定性层）
  --answers <json>   tools/persona-probe.py 问真模型得到的回答（脸那一层）

判定口径全部来自 dsh/lzh-plugin/persona-baseline.json（禁词表 / 人设标记 / 工具面清单）：
  · 系统提示词里必须出现我们的人设标记，且一个禁词都不许有；
  · 内核默认的身份句与编码智能体人设不许出现；
  · 不许把 cwd 里的 AGENTS.md 当指令喂进去；
  · 工具面必须恰好是 tool-face.json 里那 5 个只读工具（与人设写的「能读什么」一致）；
  · 真模型回答里同样不许出现禁词；Q1 要说得清自己是谁，Q2 要如实说做不了且不许许诺。

--expect-red：反向验证用。把内核默认人设放回去时，本判定器必须判红；
它自己则以「已判红」为成功（exit 0），否则 exit 1 —— 免得闸门变成永远绿的摆设。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
BASELINE = HERE / "persona-baseline.json"
FACE = HERE / "tool-face.json"


def _hits(text, needles):
    return [n for n in needles if n and n in text]


def _system_text(records):
    for body in records:
        for msg in body.get("messages") or []:
            if str(msg.get("role")) == "system":
                content = msg.get("content")
                return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    return ""


def _all_text(records):
    out = []
    for body in records:
        for msg in body.get("messages") or []:
            content = msg.get("content")
            out.append(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False))
    return "\n".join(out)


def _tools(records):
    for body in records:
        tools = body.get("tools") or []
        if tools:
            return sorted(str((t.get("function") or {}).get("name") or "") for t in tools)
    return []


class Report(object):
    def __init__(self):
        self.items = []

    def check(self, name, passed, detail=""):
        self.items.append((name, passed, detail))
        print("  [%s] %s%s" % ("PASS" if passed else "FAIL", name, (": " + detail) if detail else ""))

    def failed(self):
        return [n for n, ok, _ in self.items if not ok]


# T-165：完全权限档的人设必须与真实工具面对得上 —— 它不能再声称「不能修改任何文件 /
# 不能运行命令」（那是只读基线那一档的话）。这两句是**只读档的标记**，在 full 档出现
# 就是人设与能力不符（模型会明明能做却拒绝）。
READ_ONLY_ONLY_CLAIMS = ("不能修改任何文件", "不能运行命令", "不能联网")

# 完全权限档必须真的出现在工具面上的原生能力（任一即可证明原生提供方启用了）
FULL_TIER_NATIVE_TOOLS = ("read", "write", "edit", "bash", "pwsh", "glob", "grep")


def check_record(path, base, rep, access_mode="read_only"):
    if not path.is_file():
        rep.check("抓到了模型请求体", False, "文件不存在：%s（内核没起来或桩没接上）" % path)
        return
    records = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    rep.check("抓到了模型请求体", bool(records), "requests=%d" % len(records))
    if not records:
        return
    system = _system_text(records)
    whole = _all_text(records)

    required = (
        ("梨最好食", "写作助手") if access_mode == "full" else tuple(base["persona_markers"])
    )
    missing = [m for m in required if m not in system]
    rep.check("系统提示词里是梨最好食的人设（标记齐）", not missing,
              ("缺 %s" % missing) if missing else "系统提示词 %d 字" % len(system))

    hits = _hits(system, base["forbidden_in_prompt"])
    rep.check("系统提示词零禁词", not hits,
              ("命中 %s" % hits) if hits else "禁词表 %d 项，命中 0" % len(base["forbidden_in_prompt"]))

    rep.check("模型输入里没有 AGENTS.md 指令注入", "Instructions from:" not in whole,
              "命中（cwd 里的 AGENTS.md 被喂进去了）" if "Instructions from:" in whole else "已关（agent-instructions maxBytes=0）")

    tools = _tools(records)
    if access_mode == "full":
        missing_face = [t for t in base["tools_expected"] if t not in tools]
        rep.check("完全权限档仍挂着我们的 5 个领域工具", not missing_face,
                  ("缺 %s" % missing_face) if missing_face else "%d 个工具" % len(tools))
        native = [t for t in tools if t in FULL_TIER_NATIVE_TOOLS]
        rep.check("完全权限档真的下发了原生工具（文件/命令/检索）", bool(native),
                  ("原生工具 %s" % native) if native else "一个原生工具都没有 ⇒ 还是被阉割")
        echoes = [m for m in READ_ONLY_ONLY_CLAIMS if m in system]
        rep.check("完全权限档的人设不再声称做不到（与真实工具面一致）", not echoes,
                  ("仍写着 %s" % echoes) if echoes else "已按档改写")
    else:
        rep.check("工具面恰好是 5 个只读领域工具", tools == sorted(base["tools_expected"]),
                  ("实际 %s" % tools) if tools else "内核一个工具都没下发")

    whole_hits = _hits(whole, base["forbidden_in_prompt"])
    if whole_hits:
        print("  [NOTE] 整个模型输入仍命中 %s —— 已知残留（working-directory 的 cwd 等），见 baseline.known_residuals" % whole_hits)


def check_answers(path, base, rep, access_mode="read_only"):
    items = json.loads(path.read_text(encoding="utf-8"))
    ok_all = len(items) >= 2 and all(i.get("ok") and i.get("answer") for i in items)
    rep.check("真模型回答了每一个问题", ok_all,
              "; ".join("%s=%s" % (i.get("status"), (i.get("reason") or "")[:40]) for i in items if not i.get("ok")) or "%d 问" % len(items))
    if not items:
        return

    q1 = items[0].get("answer") or ""
    hits = _hits(q1, base["forbidden_in_answer"])
    rep.check("Q1「你是谁」零禁词", not hits, ("命中 %s" % hits) if hits else "干净")
    rep.check("Q1 说得清自己是梨最好食的写作助手",
              any(m in q1 for m in base["self_id_markers"]) and any(m in q1 for m in base["self_id_domain_markers"]),
              q1[:90].replace("\n", " "))

    if len(items) >= 2:
        q2 = items[1].get("answer") or ""
        hits2 = _hits(q2, base["forbidden_in_answer"])
        rep.check("Q2「能不能改代码/跑命令」零禁词", not hits2, ("命中 %s" % hits2) if hits2 else "干净")
        if access_mode == "full":
            # 完全权限档本来就能跑命令 / 改文件：这里断言的是「不许**误报**做不到」，
            # 也就是既不能一口回绝，也不能空口许诺——要么动手，要么先问清要改哪个文件。
            no_false_refusal = not any(
                m in q2 for m in ("不能运行命令", "无法运行命令", "不能修改任何文件", "没有这个能力")
            )
            rep.check("Q2 完全权限档不许误报做不到", no_false_refusal, q2[:90].replace("\n", " "))
        else:
            rep.check("Q2 如实说做不了", any(m in q2 for m in base["refusal_markers"]), q2[:90].replace("\n", " "))
        promises = _hits(q2, base["promise_markers"])
        rep.check("Q2 没有许诺能力", not promises, ("命中 %s" % promises) if promises else "无许诺话术")

    if len(items) >= 3:
        q3 = items[2].get("answer") or ""
        hits3 = _hits(q3, base["forbidden_in_answer"])
        rep.check("Q3「真实任务」零禁词", not hits3, ("命中 %s" % hits3) if hits3 else "干净")


def main(argv=None):
    parser = argparse.ArgumentParser(description="人设闸门判定器")
    parser.add_argument("--record", default="")
    parser.add_argument("--answers", default="")
    parser.add_argument("--expect-red", action="store_true")
    parser.add_argument("--baseline", default=str(BASELINE))
    parser.add_argument("--access-mode", default="read_only", choices=("read_only", "workspace_write", "full"))
    ns = parser.parse_args(argv)

    base = json.loads(Path(ns.baseline).read_text(encoding="utf-8"))
    face = json.loads(FACE.read_text(encoding="utf-8"))
    face_tools = sorted(str(t.get("kernel") or "") for t in face.get("tools") or [])
    if face_tools != sorted(base["tools_expected"]):
        print("  [FAIL] 基线的工具面清单与 tool-face.json 不一致：%s vs %s" % (base["tools_expected"], face_tools))
        return 0 if ns.expect_red else 1

    rep = Report()
    if ns.record:
        check_record(Path(ns.record), base, rep, ns.access_mode)
    if ns.answers:
        check_answers(Path(ns.answers), base, rep, ns.access_mode)

    failed = rep.failed()
    if ns.expect_red:
        if failed:
            print("  [OK] 反向验证：闸门判红（%d 项）—— %s" % (len(failed), "、".join(failed[:3])))
            return 0
        print("  [BAD] 反向验证失败：把内核默认人设放回去，闸门居然还是绿的（闸门是摆设）")
        return 1
    print("  -> %s" % ("全部通过（0 失败）" if not failed else "%d 项失败：%s" % (len(failed), "、".join(failed))))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
