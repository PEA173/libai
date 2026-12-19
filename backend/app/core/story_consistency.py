# -*- coding: utf-8 -*-
"""Aris P2 · 故事账一致性：写前查约束 / 写后审变更。

写前：输入拟写场景（章节/地点/参与者与动作），对照账本时点状态返回
违规清单——死人无解释出场、位置瞬移、境界跳级、物品不在手、知情
越界（说出自己不该知道的秘密）、伏笔到期未回收。
写后：输入从新章提取的变化列表与旧账比对——低风险自动入账，高风险
（死亡/身份/境界跳级/物品易主/秘密扩散/与作者锁定或已确认事实冲突）
生成待确认变更、不入账；矛盾指出冲突章节与来源。

本模块只处理结构化变更，不读正文、不把正文进模型；提取变化由上层
（作者确认或模型结构化输出）负责。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from app.core import story_ledger as ledger

# 境界序（粗粒度，跨体系只比同表内名次；表外境界只做相等检查）
REALM_ORDER = ["炼气", "筑基", "金丹", "元婴", "化神", "炼虚", "合体",
               "大乘", "渡劫", "真仙", "金仙", "太乙", "大罗"]
HIGH_RISK_ATTRIBUTES = {"alive", "status", "identity", "realm", "owner",
                        "faction", "bloodline", "secret_holder"}
DEAD_VALUES = {False, "dead", "死亡", "已死"}


def _resolve(scope: str, ref: Any, chapter: int,
             db_path: Optional[str | Path]) -> Optional[dict[str, Any]]:
    """参与者引用可以是实体 id，也可以是正式名/别名/称号。"""
    text = str(ref or "").strip()
    if not text:
        return None
    ent = ledger.get_entity(text, db_path=db_path)
    if ent and ent["scope_key"] == ledger.normalize_novel_scope(scope):
        return ent
    return ledger.resolve_alias(scope, text, chapter=chapter, db_path=db_path)


def _is_dead(attrs: dict[str, Any]) -> bool:
    return attrs.get("alive") in DEAD_VALUES or attrs.get("status") in DEAD_VALUES


def _realm_rank(value: Any) -> Optional[int]:
    text = str(value or "")
    for i, name in enumerate(REALM_ORDER):
        if name in text:
            return i
    return None


def check_before_write(scope_key: str, *, chapter: int,
                       participants: list[dict[str, Any]],
                       scene_location: str = "",
                       db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """写前约束检查。participants 每项：
    {entity, action?, flashback?, location?, realm_claim?,
     uses_item?, reveals_topic?/says_topic?}
    返回 {ok, violations:[{kind, entity, detail, source}]}；伏笔到期为
    warning 级（kind=foreshadow_overdue），不阻断但必须提醒。"""
    scope = ledger.normalize_novel_scope(scope_key)
    violations: list[dict[str, Any]] = []

    def add(kind: str, entity: str, detail: str, source: Any = "",
            severity: str = "error") -> None:
        violations.append({"kind": kind, "entity": entity, "detail": detail,
                           "source": source, "severity": severity})

    for p in participants or []:
        ref = p.get("entity") or p.get("entity_id") or p.get("name") or ""
        ent = _resolve(scope, ref, chapter, db_path)
        if ent is None:
            add("unknown_entity", str(ref),
                f"参与者「{ref}」不在实体库（正式名/别名均未解析），先建实体或确认称呼")
            continue
        state = ledger.state_at(scope, ent["id"], chapter, db_path=db_path)
        attrs = state["attributes"]

        if _is_dead(attrs) and not p.get("flashback"):
            death = next((f for f in state["facts"]
                           if f["attribute"] in ("alive", "status")
                           and f["value"] in DEAD_VALUES), {})
            add("dead_appearance", ent["name"],
                f"{ent['name']}已于第{death.get('valid_from', '?')}章死亡，"
                f"第{chapter}章无解释出场（回忆/幻象请标 flashback）",
                death.get("source_ref", ""))

        want_loc = str(p.get("location") or scene_location or "")
        cur_loc = str(attrs.get("location") or "")
        if want_loc and cur_loc and want_loc != cur_loc and not p.get("travel"):
            loc_fact = next((f for f in state["facts"]
                             if f["attribute"] == "location"), {})
            add("location_jump", ent["name"],
                f"{ent['name']}账上位于「{cur_loc}」（第{loc_fact.get('valid_from', '?')}章起），"
                f"拟写场景在「{want_loc}」且未交代移动",
                loc_fact.get("source_ref", ""))

        claim = p.get("realm_claim")
        if claim:
            cur_rank, claim_rank = _realm_rank(attrs.get("realm")), _realm_rank(claim)
            if cur_rank is not None and claim_rank is not None and claim_rank > cur_rank:
                add("realm_jump", ent["name"],
                    f"{ent['name']}账上境界「{attrs.get('realm')}」，拟写为「{claim}」，"
                    "跳级须先有突破事件入账")
            elif attrs.get("realm") and str(claim) != str(attrs["realm"]) \
                    and (cur_rank is None or claim_rank is None):
                add("realm_mismatch", ent["name"],
                    f"{ent['name']}账上境界「{attrs['realm']}」与拟写「{claim}」不一致")

        if p.get("uses_item"):
            item = _resolve(scope, p["uses_item"], chapter, db_path)
            if item is None:
                add("unknown_item", str(p["uses_item"]),
                    f"物品「{p['uses_item']}」不在实体库")
            else:
                item_state = ledger.state_at(scope, item["id"], chapter,
                                             db_path=db_path)
                owner = item_state["attributes"].get("owner")
                if owner and owner not in (ent["id"], ent["name"]):
                    owner_fact = next((f for f in item_state["facts"]
                                       if f["attribute"] == "owner"), {})
                    add("item_not_owned", ent["name"],
                        f"「{item['name']}」账上归属为 {owner}（第{owner_fact.get('valid_from', '?')}章起），"
                        f"{ent['name']}不能直接使用",
                        owner_fact.get("source_ref", ""))

        topic = p.get("reveals_topic") or p.get("says_topic")
        if topic:
            known = {k["topic"] for k in ledger.knowledge_for(
                scope, ent["id"], chapter, db_path=db_path)}
            if str(topic) not in known:
                add("knowledge_leak", ent["name"],
                    f"{ent['name']}在第{chapter}章尚不知情「{topic}」，"
                    "不能说出/用出该信息（先安排获知事件入知情账）")

    for fore in ledger.foreshadow_ledger(scope, chapter, db_path=db_path):
        if fore["overdue"]:
            add("foreshadow_overdue", fore["title"],
                f"伏笔「{fore['title']}」第{fore['planted_chapter']}章埋设，"
                f"回收窗口至第{fore['payoff_to']}章，已逾期未回收"
                f"（最近触碰第{fore['last_touched']}章）",
                fore["source_ref"], severity="warning")
        elif fore["due_soon"]:
            add("foreshadow_due_soon", fore["title"],
                f"伏笔「{fore['title']}」回收窗口至第{fore['payoff_to']}章，临近到期",
                fore["source_ref"], severity="warning")

    errors = [v for v in violations if v["severity"] == "error"]
    return {"ok": not errors, "chapter": chapter, "violations": violations,
            "error_count": len(errors),
            "warning_count": len(violations) - len(errors)}


def classify_change(scope_key: str, chapter: int, change: dict[str, Any],
                    *, db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """单条变更风险判定。返回 {risk, reason, conflict}；conflict 带冲突
    章节与来源，供待确认卡直接展示。"""
    scope = ledger.normalize_novel_scope(scope_key)
    ent = _resolve(scope, change.get("entity_id") or change.get("entity"),
                   chapter, db_path)
    if ent is None:
        return {"risk": "high", "reason": "变更主体不在实体库，需作者确认建实体",
                "conflict": {}}
    change["entity_id"] = ent["id"]
    attribute = str(change.get("attribute") or "")
    value = change.get("value")
    state = ledger.state_at(scope, ent["id"], chapter, db_path=db_path)
    current = state["attributes"].get(attribute)
    cur_fact = next((f for f in state["facts"] if f["attribute"] == attribute), None)
    conflict = {}
    if cur_fact and current != value:
        conflict = {"entity": ent["name"], "attribute": attribute,
                    "current_value": current,
                    "current_from_chapter": cur_fact["valid_from"],
                    "current_source": cur_fact["source_ref"] or cur_fact["scene_ref"],
                    "source_kind": cur_fact["source_kind"],
                    "author_locked": cur_fact["author_locked"]}

    if attribute in ("alive", "status") and value in DEAD_VALUES:
        return {"risk": "high", "reason": f"{ent['name']}死亡/状态终结属高风险变更",
                "conflict": conflict}
    if attribute == "alive" and current in DEAD_VALUES and value not in DEAD_VALUES:
        return {"risk": "high", "reason": f"{ent['name']}死而复生属高风险变更",
                "conflict": conflict}
    if attribute == "realm":
        cur_rank, new_rank = _realm_rank(current), _realm_rank(value)
        if cur_rank is not None and new_rank is not None and new_rank - cur_rank > 1:
            return {"risk": "high",
                    "reason": f"{ent['name']}境界由「{current}」跳至「{value}」，跨级突破需确认",
                    "conflict": conflict}
    if attribute in HIGH_RISK_ATTRIBUTES and current is not None and current != value:
        return {"risk": "high",
                "reason": f"{ent['name']}的「{attribute}」由 {current} 改为 {value}，属高风险属性",
                "conflict": conflict}
    if conflict and (conflict["author_locked"]
                     or conflict["source_kind"] in ("author_locked", "confirmed_text")):
        return {"risk": "high",
                "reason": f"与第{conflict['current_from_chapter']}章已确认/锁定事实冲突",
                "conflict": conflict}
    return {"risk": "low", "reason": "与旧账无高风险冲突", "conflict": conflict}


def review_changes(scope_key: str, *, chapter: int,
                   changes: list[dict[str, Any]],
                   db_path: Optional[str | Path] = None) -> dict[str, Any]:
    """写后审变更：低风险自动入账，高风险生成待确认、不入账。
    changes 每项 {entity/entity_id, attribute, value, source_ref?, scene_ref?,
    knowers?, depends_on?}。"""
    scope = ledger.normalize_novel_scope(scope_key)
    applied, pending = [], []
    for raw in changes or []:
        change = dict(raw)
        verdict = classify_change(scope, chapter, change, db_path=db_path)
        if verdict["risk"] == "low":
            fact_id = ledger.add_fact(
                scope, change["entity_id"], str(change["attribute"]),
                change.get("value"),
                valid_from=int(change.get("valid_from") or chapter),
                source_kind=str(change.get("source_kind") or "confirmed_event"),
                source_ref=str(change.get("source_ref") or f"chapter:{chapter}"),
                scene_ref=str(change.get("scene_ref") or ""),
                knowers=change.get("knowers"),
                depends_on=change.get("depends_on"), db_path=db_path)
            applied.append({"change": change, "fact_id": fact_id,
                            "reason": verdict["reason"]})
        else:
            pid = ledger.add_pending_change(
                scope, chapter, change, risk="high", reason=verdict["reason"],
                conflict=verdict["conflict"], db_path=db_path)
            pending.append({"change": change, "pending_id": pid,
                            "reason": verdict["reason"],
                            "conflict": verdict["conflict"]})
    return {"chapter": chapter, "applied": applied, "pending": pending,
            "applied_count": len(applied), "pending_count": len(pending)}
