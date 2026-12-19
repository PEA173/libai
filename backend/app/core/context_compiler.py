# -*- coding: utf-8 -*-
"""Aris P0 · Context Compiler（上下文组装器）。

每轮统一组装顺序（方案 §3/§11.3）：
系统宪法 → Aris 人设摘要 → 作者全局胶囊 → 当前项目/作品胶囊 →
任务状态 → 相关记忆与证据 → 页面/选区/显式引用 → 当前指令。

P0 落地口径（与现有链路共存、不回退）：
- 系统宪法仍由 contracts 层承担（identity 恒加载），编译器只登记清单；
- 熔炼轮的裁剪合同路径不回退：fusion 归属不注入胶囊/人设摘要；
- 章节正文不自动进模型：编译器只组装调用方已显式给的引用块，
  自己绝不去读正文；
- 每段产出清单条目（用了什么、来自哪、为什么用），进 context_manifest；
- 段间去重（整段重复只留先出现的一份）、逐段预算裁剪，裁剪如实标注。
关 LZH_ARIS_P0=0 时调用方回退旧拼接，编译器不参与。
"""
from __future__ import annotations

import logging
import os
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Aris 人设摘要（P0 静态版；P1 六边形 PersonaProfile 落地后由 Persona
# Compiler 生成，数值与版本存梨白本地、换模型不换人格）。
ARIS_PERSONA_SUMMARY = (
    "【Aris 人设摘要】你是梨白的创作助手 Aris。直接、具体、带依据说话；"
    "先查数据再下结论，未验证明说未验证；长任务主动汇报进度与结果；"
    "改动先报体量等作者点头；失败如实上报并给下一步，不静默消化。"
)

SECTION_BUDGETS = {
    "constitution": 4000,
    "persona": 1800,
    "author_profile": 1500,
    "global_capsule": 1500,
    "scope_capsule": 2000,
    "task_state": 1200,
    "memory_evidence": 8000,
    "explicit_refs": 12000,
}

_SECTION_META = {
    "constitution": ("系统宪法", "always", "产品底层边界，恒加载不可关"),
    "persona": ("Aris 人设摘要", "always", "表达与协作纪律，换模型不换人格"),
    "author_profile": ("作者档案", "auto", "称呼/平台/偏好/禁忌，逐项标来源"),
    "global_capsule": ("作者全局胶囊", "auto", "作者偏好/禁忌/工作方式，新对话接得上"),
    "scope_capsule": ("项目/作品胶囊", "auto", "当前目标/已拍板/未决/下一步，只看本归属"),
    "task_state": ("任务状态", "auto", "未完成任务摘要，跨轮不丢待办"),
    "memory_evidence": ("相关记忆与证据", "auto", "按本轮问题召回的情节/策展/偏好条目"),
    "explicit_refs": ("页面/选区/显式引用", "explicit", "作者显式引用才进，正文不自动进模型"),
}

_ORDER = (
    "constitution", "persona", "author_profile", "global_capsule", "scope_capsule",
    "task_state", "memory_evidence", "explicit_refs",
)


def aris_enabled() -> bool:
    return os.environ.get("LZH_ARIS_P0", "1") != "0"


def compile_sections(
    sections: dict[str, str],
    *,
    sources: Optional[dict[str, str]] = None,
) -> tuple[str, list[dict[str, Any]]]:
    """按固定顺序组装各段。返回 (组装块, 清单条目)。

    sections: 段名 -> 文本（空段跳过）；sources: 段名 -> 来源说明（可选）。
    整段去重：与已组装段落完全相同的段只登记清单、不重复注入。
    超预算段裁剪到预算并在清单 detail 标注。
    """
    sources = sources or {}
    blocks: list[str] = []
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for name in _ORDER:
        raw = str(sections.get(name) or "").strip()
        if not raw:
            continue
        label, kind, why = _SECTION_META[name]
        budget = SECTION_BUDGETS.get(name, 4000)
        clipped = len(raw) > budget
        text = raw[:budget] if clipped else raw
        duplicate = text in seen
        if not duplicate:
            seen.add(text)
            blocks.append(text)
        items.append({
            "id": name,
            "label": label,
            "kind": kind,
            "chars": 0 if duplicate else len(text),
            "source": str(sources.get(name) or ""),
            "why": why,
            # removable 只认前端真有开关的记忆组（批2清单真实化）
            "removable": name in ("global_capsule", "scope_capsule",
                                  "task_state", "memory_evidence"),
            "detail": ("与前段重复，已去重" if duplicate
                       else f"超预算裁剪至 {budget} 字" if clipped else ""),
            "preview": text[:160],
        })
    return "\n\n".join(blocks), items


def compile_memory_context(
    *,
    scope_key: str,
    memory_block: str = "",
    page_path: str = "",
    task_summary: str = "",
    db_path: Optional[str] = None,
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """记忆侧组装：人设摘要 + 全局胶囊 + 本归属胶囊 + 任务状态 + 记忆证据。

    系统宪法（contracts）与显式引用由调用方原路径承担，清单在调用方合并；
    本函数只收敛此前零散拼接的记忆侧。fusion 归属直接回退旧块
    （熔炼裁剪合同路径不回退，胶囊不进熔炼轮）。
    返回 (组装块, 清单条目, 胶囊账本)。
    """
    from app.core.memory_scope import normalize_scope

    scope = normalize_scope(scope_key)
    ledger: dict[str, Any] = {"scope_key": scope, "capsules": []}
    if not aris_enabled() or scope.startswith("fusion:"):
        return memory_block or "", [], ledger
    sections: dict[str, str] = {"persona": ARIS_PERSONA_SUMMARY}
    sources: dict[str, str] = {"persona": "context_compiler.ARIS_PERSONA_SUMMARY"}
    try:
        # Aris P1：六边形 Persona Compiler 动态编译，失败回退静态摘要
        from app.core.persona_compiler import compile_for_scene

        from app.core.persona_hexagon import resolve_scene

        scene = resolve_scene(scope, page_path)
        compiled = compile_for_scene(scene, db_path=db_path)
        if compiled.get("text"):
            sections["persona"] = compiled["text"]
            sources["persona"] = f"persona_compiler[{scene}] v{compiled.get('version')}"
    except Exception:
        pass
    try:  # 作者档案真注入（此前只有设置页预览，模型看不到）
        from app.core import author_profile as _ap
        _prof_md = _ap.export_markdown(only_nonempty=True, db_path=db_path)
        if _prof_md:
            sections["author_profile"] = _prof_md
            sources["author_profile"] = "author_profile（标来源）"
    except Exception as exc:  # noqa: BLE001
        logger.debug("[context_compiler] 作者档案组装跳过: %s", exc)
    try:
        from app.core import memory_capsule as cap

        global_block, global_meta = cap.capsule_block("global", db_path=db_path)
        if global_block:
            sections["global_capsule"] = global_block
            sources["global_capsule"] = (
                f"memory_capsules[global] v{global_meta['version']}"
                + ("·人工锁定" if global_meta["locked"] else "·派生")
            )
            ledger["capsules"].append(global_meta)
        if scope != "global":
            scope_block, scope_meta = cap.capsule_block(scope, db_path=db_path)
            if scope_block:
                sections["scope_capsule"] = scope_block
                sources["scope_capsule"] = (
                    f"memory_capsules[{scope}] v{scope_meta['version']}"
                    + ("·人工锁定" if scope_meta["locked"] else "·派生")
                )
                ledger["capsules"].append(scope_meta)
    except Exception as exc:  # noqa: BLE001 - 胶囊是旁路，失败回退旧块
        logger.debug("[context_compiler] 胶囊组装跳过: %s", exc)
        return memory_block or "", [], ledger
    if task_summary:
        sections["task_state"] = task_summary
        sources["task_state"] = "agent_tasks.build_summary"
    if memory_block:
        sections["memory_evidence"] = memory_block
        sources["memory_evidence"] = "情节/策展/偏好召回"
    block, items = compile_sections(sections, sources=sources)
    ledger["items"] = [i["id"] for i in items]
    ledger["chars"] = len(block)
    return block, items, ledger
