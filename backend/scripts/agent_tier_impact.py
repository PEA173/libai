"""启用前影响清单 —— 把 AGENT_TIER_ENFORCEMENT 打开后，每档会被拒绝的工具名。

用法（在 backend 目录下执行）：
    python scripts/agent_tier_impact.py              # 人读清单（after = 当前代码）
    python scripts/agent_tier_impact.py --json       # 机器可读（供报告/前端引用）
    python scripts/agent_tier_impact.py --before-git HEAD
                                                     # 附带 before（git 里的旧版 agent_tier）对比

口径（不发明第二套规则）：
  1. 工具面 = 真实注册表（AgentToolRegistry + main.py startup 内联注册 + Agent-Reach），
     由 agent_tier.registry_tool_index() 枚举，不手抄清单（T-013e）。
  2. 档位判定只用 agent_tier.is_key_allowed / ceiling_for；键名归一与
     agent_runtime.tier_denied_error 同一套（下划线 / 点号互转）。
  3. gate 语义：authorize_tool 对 global **早退放行**（全量上限）→ global 恒 0 拒绝；
     决策核心在 incubation / creative。
  4. 词汇覆盖度单独成节：ceiling 里查不到注册工具的键（ghost）、注册表里有但没进
     任何档位的工具（uncovered），两者都必须为 0（T-013e 起由棘轮测试钉住）。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core import agent_tier  # noqa: E402
from app.core.agent_tier import AgentTier, ENTRY_TIERS  # noqa: E402


def variants(name: str) -> set:
    return {name, name.replace("_", "."), name.replace(".", "_")}


def allowed(module, tier: AgentTier, name: str) -> bool:
    return any(module.is_key_allowed(tier, v) for v in variants(name))


def registry_face() -> List[str]:
    """真实工具面（注册表 ∪ main.py 内联注册 ∪ Agent-Reach）。"""
    return sorted(agent_tier.registry_tool_index())


def assistant_face(names: List[str]) -> List[str]:
    from app.core import assistant_tool_loop as atl

    wanted = {
        n.replace(".", "_")
        for n in (*atl.ASSISTANT_TOOL_NAMES, *atl.ASSISTANT_WRITE_TOOL_NAMES)
    }
    return [n for n in names if n.replace(".", "_") in wanted]


def denied_at_gate(module, tier: AgentTier, names: List[str]) -> List[str]:
    """gate 语义下的拒绝清单：global 早退放行 → 恒空；低档按键上限逐项比对。"""
    if tier is AgentTier.GLOBAL:
        return []
    return [n for n in names if not allowed(module, tier, n)]


def vocabulary(module, tier: AgentTier, names: List[str]) -> dict:
    """chak: 本档 ceiling 的 ghost 键 + 注册表里没进任何档位的工具。"""
    ceiling = set(module.ceiling_for(tier).tools)
    if hasattr(module, "resolve_ceiling_key"):
        ghost = sorted(k for k in ceiling if module.resolve_ceiling_key(k) is None)
    else:  # 旧版 agent_tier 没有 resolve_ceiling_key：按名字归一比对
        ghost = sorted(k for k in ceiling if not (variants(k) & {v for n in names for v in variants(n)}))
    return {
        "ceiling_key_count": len(ceiling),
        "ghost_keys": ghost,
        "ghost_count": len(ghost),
    }


def tier_block(module, names: List[str], label: str) -> Dict[str, dict]:
    result: Dict[str, dict] = {}
    for tier in AgentTier:
        denied = denied_at_gate(module, tier, names)
        result[tier.value] = {
            "ceiling_key_count": len(module.ceiling_for(tier).tools),
            "denied_count": len(denied),
            "denied": denied,
            "vocabulary": vocabulary(module, tier, names),
        }
    return result


# 两域的标志性工具：本域必须能用到（出现在本档拒绝清单里 = 分域方向错了）。
INCUBATION_DOMAIN_PROBES: Tuple[str, ...] = (
    "get_incubation_progress", "generate_trend_report", "brainstorm",
    "query_methodology", "query_learning_method_cards", "narrative.yagni_check",
    "web_search", "reach_web_read", "query_novels", "add_outline",
)
CREATIVE_DOMAIN_PROBES: Tuple[str, ...] = (
    "read_chapter_content", "save_chapter_content", "query_chapters",
    "review_chapter", "run_guards", "story.arc_check",
    "revision.plan", "narrative.refactor_plan",
    "query_foreshadows", "query_causality",
    "character.create", "update_character",
)


# T-013h：四类能力面的放行口径（组名, 口径说明, 工具名）。期望只用来说明与打印，
# 判定仍走 is_key_allowed —— 本清单不制造第二套规则。
CAPABILITY_FACE_GROUPS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("browser_read", "浏览器只读 4 个：口径 = 两子档共有",
     ("browser.open_url", "browser.read_page", "browser.snapshot", "browser.list_tabs")),
    ("browser_action", "浏览器动作 2 个：口径 = 仅 global",
     ("browser.interact", "browser.assert")),
    ("ui_nav_read", "UI 导航/只读 3 个：口径 = 两子档共有",
     ("navigate_to_page", "open_chapter_in_editor", "read_page_state")),
    ("ui_write", "UI 写界面 4 个：口径 = 仅 global",
     ("insert_text", "fill_form", "execute_page_action", "push_notification")),
    ("sub_agent", "子 Agent 派生与生命周期 5 个：口径 = 两子档共有（派生不出任意工具）",
     ("agent_spawn", "agent_spawn_and_wait", "agent_cancel", "agent_pause_all", "agent_resume_all")),
    ("background_job", "后台作业/工作流 6 个：口径 = 仅 global（内部 execute_tool 不过门禁）",
     ("job_start", "job_run_queued", "job_cancel", "job_list", "job_status", "workflow_run")),
    ("danger", "危险工具 5 个：口径 = 两档都拒",
     ("terminal", "plugin_install", "delete_novel", "cleanup_test_novels",
      "mcp_call_tool")),
)


def capability_face_report(module, names: List[str]) -> Dict[str, dict]:
    """四类能力面在两子档下的放行情况（granted / denied 逐名，供报告直接引用）。"""
    face = set(names)
    result: Dict[str, dict] = {}
    for label, note, probes in CAPABILITY_FACE_GROUPS:
        present = [n for n in probes if n in face]
        tiers: Dict[str, dict] = {}
        for tier in (AgentTier.INCUBATION, AgentTier.CREATIVE):
            granted = [n for n in present if allowed(module, tier, n)]
            tiers[tier.value] = {
                "granted": granted,
                "granted_count": len(granted),
                "denied": [n for n in present if n not in granted],
            }
        result[label] = {"note": note, "probe_count": len(present), "tiers": tiers}
    return result


def domain_split(module) -> Dict[str, List[str]]:
    """两档的域差异：仅孵化 / 仅创作 / 共有（新版走 domain_tool_split，旧版按 ceiling 差集）。"""
    if hasattr(module, "domain_tool_split"):
        split = module.domain_tool_split()
        return {name: sorted(keys) for name, keys in split.items()}
    incubation = set(module.ceiling_for(AgentTier.INCUBATION).tools)
    creative = set(module.ceiling_for(AgentTier.CREATIVE).tools)
    return {
        "incubation_only": sorted(incubation - creative),
        "creative_only": sorted(creative - incubation),
        "shared": sorted(incubation & creative),
    }


def domain_probe_report(module) -> Dict[str, dict]:
    """域探针：本域标志性工具被本档拒了几个（0 个 = 本域确实可用）。"""
    face = set(registry_face())
    result: Dict[str, dict] = {}
    for label, tier, probes in (
        ("incubation", AgentTier.INCUBATION, INCUBATION_DOMAIN_PROBES),
        ("creative", AgentTier.CREATIVE, CREATIVE_DOMAIN_PROBES),
    ):
        names = [n for n in probes if n in face]
        denied = denied_at_gate(module, tier, names)
        result[label] = {
            "probe_count": len(names),
            "usable_count": len(names) - len(denied),
            "denied": denied,
            "ok": not denied,
        }
    return result


def uncovered_by_all_tiers(module, names: List[str]) -> List[str]:
    covered = set()
    for tier in AgentTier:
        covered |= set(module.ceiling_for(tier).tools)
    return [n for n in names if not (variants(n) & covered)]


def build_report() -> dict:
    names = registry_face()
    tiers = tier_block(agent_tier, names, "after")

    entries = {}
    face_assistant = assistant_face(names)
    for entry, tier in ENTRY_TIERS.items():
        use_assistant = entry in ("ai_chat_stream", "incubate_assistant")
        face = face_assistant if use_assistant else names
        denied_face = denied_at_gate(agent_tier, tier, face)
        entries[entry] = {
            "tier": tier.value,
            "face": "assistant_loop" if use_assistant else "registry",
            "face_tool_count": len(face),
            "denied_count": len(denied_face),
            "denied": denied_face,
        }

    creative_denied = set(tiers["creative"]["denied"])
    creative_core = ["add_outline", "save_chapter_content", "update_character"]
    danger = sorted(agent_tier.SUBTIER_DENY_TOOLS)
    return {
        "switch_env": agent_tier.TIER_ENFORCEMENT_ENV,
        "switch_default_enabled": agent_tier.tier_enforcement_enabled({}),
        "registry_tool_count": len(names),
        "registry_bootstrap_failures": agent_tier.bootstrap_registry(),
        "registry_uncovered_by_any_tier": uncovered_by_all_tiers(agent_tier, names),
        "creative_core_write_tools": {name: name not in creative_denied for name in creative_core},
        "danger_tools_still_denied_at_creative": {
            name: name in creative_denied for name in danger
        },
        "tier_domain_diff": domain_split(agent_tier),
        "domain_probes": domain_probe_report(agent_tier),
        "capability_faces": capability_face_report(agent_tier, names),
        "danger_tools_denied_in_both_low_tiers": {
            name: all(name in tiers[t]["denied"] for t in ("incubation", "creative"))
            for name in danger
        },
        "tiers": tiers,
        "entries": entries,
        "legacy_aliases": dict(agent_tier.LEGACY_TOOL_ALIASES),
    }


def _load_before_module(rev: str):
    """从 git 取旧版 agent_tier.py 当独立模块加载，用同一 gate 口径复算 before。"""
    rel = "backend/app/core/agent_tier.py"
    source = subprocess.run(
        ["git", "show", "%s:%s" % (rev, rel)],
        cwd=str(REPO_DIR), capture_output=True, text=True, encoding="utf-8",
    )
    if source.returncode != 0:
        raise SystemExit("取不到 %s 的旧版 %s：%s" % (rev, rel, source.stderr.strip()[:200]))
    tmp = Path(tempfile.mkdtemp(prefix="agent_tier_before_")) / "agent_tier_before.py"
    tmp.write_text(source.stdout, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("agent_tier_before", tmp)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fmt(items: List[str], limit: int = 8) -> str:
    if not items:
        return "（无）"
    head = "、".join(items[:limit])
    return head + (" …" if len(items) > limit else "")


def main() -> int:
    parser = argparse.ArgumentParser(description="Agent 三档 ceiling 启用前影响清单")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--limit", type=int, default=8, help="文本模式每行最多列举几个工具名")
    parser.add_argument("--before-git", metavar="REV", default="",
                        help="附带 before 对比：从 git 的 REV 取旧版 agent_tier.py 复算（如 HEAD）")
    args = parser.parse_args()

    report = build_report()
    if args.json:
        if args.before_git:
            before = _load_before_module(args.before_git)
            report["before"] = tier_block(before, registry_face(), "before")
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    limit = max(1, args.limit)
    hr = "=" * 78
    print(hr)
    print("Agent 三档 ceiling 启用前影响清单（把 %s=1 打开后，各档会被拒绝的工具名）"
          % report["switch_env"])
    print("真实注册表工具总数：%d；开关默认值：%s；注册表引导失败项：%s"
          % (report["registry_tool_count"],
             "开启" if report["switch_default_enabled"] else "关闭（0）",
             report["registry_bootstrap_failures"] or "无"))
    print(hr)

    before = _load_before_module(args.before_git) if args.before_git else None
    if before is not None:
        before_tiers = tier_block(before, registry_face(), "before")
        print("\n[before ← git %s]" % args.before_git)
        for tier_name in ("global", "incubation", "creative"):
            info = before_tiers[tier_name]
            print("  %-11s ceiling %3d 键 → 拒绝 %3d 个"
                  % (tier_name, info["ceiling_key_count"], info["denied_count"]))
        before_creative = set(before_tiers["creative"]["denied"])
        print("  before creative 是否拒 add_outline / save_chapter_content / update_character：%s / %s / %s"
              % tuple("拒" if n in before_creative else "放行"
                      for n in ("add_outline", "save_chapter_content", "update_character")))
        before_faces = capability_face_report(before, registry_face())
        print("  before creative 四类能力面放行：%s"
              % "；".join("%s %d/%d" % (label, info["tiers"]["creative"]["granted_count"],
                                       info["probe_count"])
                         for label, info in before_faces.items()))
        before_diff = domain_split(before)
        before_biempty = bool(before_diff["incubation_only"]) and bool(before_diff["creative_only"])
        print("  before 域差异：仅孵化 %d / 仅创作 %d（双向差集%s）"
              % (len(before_diff["incubation_only"]), len(before_diff["creative_only"]),
                 "非空" if before_biempty else "为空 → 两档是同一集"))
        if before_diff["incubation_only"] or before_diff["creative_only"]:
            print("    before 仅孵化：%s" % _fmt(before_diff["incubation_only"], limit))
            print("    before 仅创作：%s" % _fmt(before_diff["creative_only"], limit))

    for tier_name in ("global", "incubation", "creative"):
        info = report["tiers"][tier_name]
        print("\n[after → 档位 %s] ceiling %d 键 / 注册表 %d 工具 → 会被拒 %d 个"
              % (tier_name, info["ceiling_key_count"], report["registry_tool_count"],
                 info["denied_count"]))
        print("  被拒清单：%s" % _fmt(info["denied"], limit))

    diff = report["tier_domain_diff"]
    biempty = bool(diff["incubation_only"]) and bool(diff["creative_only"])
    print("\n" + "-" * 78)
    print("两档域差异（T-013f：孵化 / 创作 同级不同集）")
    print("-" * 78)
    print("  孵化档 %d 键 / 创作档 %d 键 / 注册表 %d 键"
          % (report["tiers"]["incubation"]["ceiling_key_count"],
             report["tiers"]["creative"]["ceiling_key_count"],
             report["registry_tool_count"]))
    print("  仅孵化 %d 个：%s" % (len(diff["incubation_only"]), _fmt(diff["incubation_only"], limit)))
    print("  仅创作 %d 个：%s" % (len(diff["creative_only"]), _fmt(diff["creative_only"], limit)))
    print("  两档共有 %d 个（只读检索面为主）" % len(diff["shared"]))
    print("  双向差集都非空：%s" % ("是 [OK]" if biempty else "否 [FAIL]"))
    for label, probes in report["domain_probes"].items():
        domain = "孵化域（立项/来源/方法论）" if label == "incubation" else "创作域（章节/守卫/审读/改写）"
        print("  %s 探针 %d 个 → 本档可用 %d 个%s"
              % (domain, probes["probe_count"], probes["usable_count"],
                 " [OK]" if probes["ok"] else "；[FAIL] 被本档拒：%s" % _fmt(probes["denied"], limit)))
    danger_both = report["danger_tools_denied_in_both_low_tiers"]
    leaked_both = [n for n, denied in danger_both.items() if not denied]
    print("  危险工具两档都拒：%d/%d 个%s"
          % (len(danger_both) - len(leaked_both), len(danger_both),
             "" if not leaked_both else "；[FAIL] 漏进低档：%s" % _fmt(sorted(leaked_both), limit)))

    print("\n" + "-" * 78)
    print("四类能力面放行情况（T-013h：浏览器只读/动作、UI 导航/写、子 Agent、后台作业）")
    print("-" * 78)
    for label, info in report["capability_faces"].items():
        print("  %s —— %s" % (label, info["note"]))
        for tier_name in ("incubation", "creative"):
            row = info["tiers"][tier_name]
            print("    %-11s 放行 %d/%d%s"
                  % (tier_name, row["granted_count"], info["probe_count"],
                     "" if not row["denied"] else "；被拒：%s" % _fmt(row["denied"], limit)))

    print("\n" + "-" * 78)
    print("词汇覆盖度（ceiling 键表 <-> 注册表是否同源）")
    print("-" * 78)
    for tier_name in ("global", "incubation", "creative"):
        v = report["tiers"][tier_name]["vocabulary"]
        print("  · %-11s ceiling %d 键，ghost %d 个%s"
              % (tier_name, v["ceiling_key_count"], v["ghost_count"],
                 "" if not v["ghost_keys"] else "：" + _fmt(v["ghost_keys"], limit)))
    uncovered = report["registry_uncovered_by_any_tier"]
    print("  注册表 %d 个工具里，没有任何档位登记的有 %d 个：%s"
          % (report["registry_tool_count"], len(uncovered), _fmt(uncovered, limit)))
    print("  旧名→现名 别名映射：%s"
          % ("、".join("%s→%s" % kv for kv in report["legacy_aliases"].items()) or "（空，无需迁移）"))

    print("\n" + "-" * 78)
    print("创作核心写工具 / 危险工具 双向复核")
    print("-" * 78)
    for name, ok in report["creative_core_write_tools"].items():
        print("  创作核心 %-22s creative %s" % (name, "放行 [OK]" if ok else "被拒 [DENY]"))
    still_denied = [n for n, d in report["danger_tools_still_denied_at_creative"].items() if d]
    leaked = [n for n, d in report["danger_tools_still_denied_at_creative"].items() if not d]
    print("  危险工具在 creative 仍被拒：%d/%d 个"
          % (len(still_denied), len(report["danger_tools_still_denied_at_creative"])))
    if leaked:
        print("  [WARN] 危险工具漏进 creative：%s" % _fmt(leaked, limit))

    print("\n" + "-" * 78)
    print("按入口看（开关开启时的实际档位 + 该入口工具面内的被拒清单）")
    print("-" * 78)
    for entry, info in report["entries"].items():
        print("\n入口 %s → 档位 %s（工具面 %s，%d 个工具）→ 会被拒 %d 个"
              % (entry, info["tier"], info["face"], info["face_tool_count"],
                 info["denied_count"]))
        print("  被拒清单：%s" % _fmt(info["denied"], limit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
