"""
创作方法论引擎 P6-E — 章末认知事件候选检测（GPT 校准 7.1 正式阶段）

定位：补上「信条 → 行动 → 现实反馈 → ❌未形成认知事件」的闭环缺口。

核心约束（GPT 校准意见，违反即偏离设计）：
1. 只产**候选**不自动写轨迹——「主角被打败」≠「主角认知发生变化」；
   写入 cognition_nodes 必须经用户确认，防止污染已建立的认知轨迹。
2. 必须判断「事件结果是否真的改变了角色对世界/自己/他人的认识」，
   证据链四要素齐备才产候选：belief_before + action + consequence + belief_change_evidence。
3. 输出措辞是建议（「检测到可能的认知转折……建议确认」），不是结论。
4. 预算互斥：与 P6-B 维度路由共用「每次保存事件至多 1 次 LLM」——路由已烧 LLM
   （method="cognition" 等命巾）时候选检测不跑；未烧且 0 token 预检命中才跑。

合规红线与 P1-P6 相同：AI 输出禁止主动引入现实政治内容；用户作品照常分析。
"""

import logging
from typing import Any, Dict, List, Optional

from app.core.database import get_standalone_db
from app.core.llm_helper import call_llm
from app.services.methodology._shared import (
    ANALYZE_MIN_CONTENT,
    _as_str_list,
    _safe_json_field,
    call_llm_extract_json,
    clip_text,
    compute_analysis_fingerprint,
    methodology_trace,
    sha16,
)
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

_DETECTION_INSTRUCTIONS_DEFAULT = (
"""你是人物认知事件检测器。请依据「角色当前信条」检查本章正文，
判断是否发生了**可能的认知转折**（角色的现实经历打碎或重塑了其对世界/自己/他人的认识）。

## 硬性约束（违反即作废）
0. 本约束只约束你自己的输出，不约束用户的作品。用户正文中已有的内容如实分析，不拒绝服务。
1. 禁止主动引入任何现实政治内容。
2. 「角色遭遇坏事/被打败/受挫」本身**不等于**认知变化——必须看到角色对判断方式的
   修正迹象（心理活动、自省、明确的观念转变、对旧信条的质疑或重述）。
3. 每条候选必须四要素齐备，缺一不可：
   belief_before（角色此前信条，须来自下方「角色当前信条」清单或文本中明示的旧观念）
   action（角色据此信条采取的行动）
   consequence（现实结果，必须与预期有落差）
   belief_change_evidence（正文中支持「认识被修正」的具体证据：引文/心理描写/行为转向）
4. 证据不足就输出空数组，宁缺毋滥——宁可漏报不可污染认知轨迹。
5. 对未出现在信条清单中的角色不做检测（无 baseline 无法判断转变）。

## 输出要求
最后必须以一个 JSON 对象结尾（不要用代码块包裹，JSON 之后不要输出任何文字）：
{"candidates": [{"character": "", "belief_before": "", "action": "", "consequence": "",
"belief_change_evidence": "", "suggested_new_belief": "", "confidence": "low|mid|high"}]}
无候选时输出 {"candidates": []}"""
)

async def _load_beliefs_for_detection(novel_id: str) -> List[Dict[str, Any]]:
    """
    0 token 预检数据源：已建模角色 + 当前信条（meta.current_belief 优先，节点行兜底）。
    返回 [{"character", "belief", "latest_chapter"}]；无数据返回空。
    """
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        nodes: List[Dict[str, Any]] = []
        try:
            cur = await db.execute(
                "SELECT character_name, MAX(chapter) AS latest_ch, new_belief "
                "FROM character_cognition_nodes WHERE novel_id = ? "
                "GROUP BY character_name",
                (str(novel_id),),
            )
            nodes = [dict(r) for r in await cur.fetchall()]
        except Exception:  # noqa: BLE001 — 老库无表降级
            nodes = []
        meta: Dict[str, str] = {}
        try:
            cur = await db.execute(
                "SELECT character_name, current_belief FROM character_cognition_meta "
                "WHERE novel_id = ?",
                (str(novel_id),),
            )
            for r in await cur.fetchall():
                meta[str(r[0] or "").strip()] = str(r[1] or "").strip()
        except Exception:  # noqa: BLE001
            meta = {}
    finally:
        await db.close()

    out: List[Dict[str, Any]] = []
    for n in nodes:
        name = str(n.get("character_name") or "").strip()
        if not name:
            continue
        belief = meta.get(name) or str(n.get("new_belief") or "").strip()
        if belief:
            out.append({
                "character": name,
                "belief": belief,
                "latest_chapter": n.get("latest_ch"),
            })
    return out


def _precheck_hit(text: str, beliefs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """0 token 预检：文本命中至少一个已建模角色名（≥2 字符）才值得跑 LLM"""
    hits = [b for b in beliefs if len(b["character"]) >= 2 and b["character"] in (text or "")]
    return hits


@methodology_trace("认知事件检测")
async def detect_cognition_events(
    context_text: str,
    novel_id: str,
    project_id: str,
    chapter_no: int = 0,
    beliefs: Optional[List[Dict[str, Any]]] = None,
    origin: str = "user_manual",
    scope_ref: str = "",
) -> Dict[str, Any]:
    """
    检测本章可能的认知转折，产出**候选**（pending，不写 cognition_nodes）。

    - beliefs 缺省时自动从库加载（0 token 预检由调用方或本函数内部完成）
    - P6-E 预算：system_auto 同指纹已存在 → SKIP（同一创作状态只检测一次）
    - 同章重分析：DELETE 该章旧 pending 候选再插入（替换语义，不堆积）

    Returns:
        {"candidates": [...落库后的候选...], "candidate_ids": [...],
         "persisted": bool, "skipped": bool, "fingerprint": str, "origin": str,
         "precheck_miss": bool}
    """
    text = clip_text(context_text)
    if len(text) < ANALYZE_MIN_CONTENT:
        return {"candidates": [], "candidate_ids": [], "persisted": False,
                "skipped": False, "precheck_miss": True,
                "fingerprint": "", "origin": origin}

    if beliefs is None:
        beliefs = await _load_beliefs_for_detection(novel_id)
    hits = _precheck_hit(text, beliefs)
    if not hits:
        return {"candidates": [], "candidate_ids": [], "persisted": False,
                "skipped": False, "precheck_miss": True,
                "fingerprint": "", "origin": origin}

    source_revision = sha16(text)
    fingerprint = compute_analysis_fingerprint("cog_event", "chapter", scope_ref, source_revision)
    if origin == "system_auto":
        db0 = await get_standalone_db("app")
        try:
            cur0 = await db0.execute(
                "SELECT COUNT(*) FROM cognition_event_candidates WHERE novel_id=? "
                "AND input_fingerprint=?",
                (str(novel_id or ""), fingerprint),
            )
            (cnt0,) = await cur0.fetchone()
        except Exception:  # noqa: BLE001 — 表缺失按未命中处理
            cnt0 = 0
        finally:
            await db0.close()
        if cnt0:
            logger.info(
                f"[Methodology] 认知事件检测 SKIP（system_auto 指纹命中）: {fingerprint}"
            )
            return {"candidates": [], "candidate_ids": [], "persisted": False,
                    "skipped": True, "fingerprint": fingerprint, "origin": origin}

    beliefs_block = "\n".join(
        f"- {b['character']}（第 {b.get('latest_chapter')} 章起）：「{b['belief'][:60]}」"
        for b in hits
    )
    messages = [
        {"role": "system", "content": get_prompt("detection_instructions", _DETECTION_INSTRUCTIONS_DEFAULT)},
        {"role": "user", "content": f"角色当前信条：\n{beliefs_block}\n\n本章正文（第 {chapter_no or '?'} 章）：\n{text}"},
    ]
    parsed = await call_llm_extract_json(call_llm, messages, temperature=0.3, max_tokens=4000, feature="cognition_event")

    raw = parsed.get("candidates")
    candidates: List[Dict[str, Any]] = []
    if isinstance(raw, list):
        for c in raw[:6]:
            if not isinstance(c, dict):
                continue
            character = str(c.get("character") or "").strip()
            if not character or not any(
                character in b["character"] or b["character"] in character for b in hits
            ):
                continue  # 只接受预检命中的角色，防模型编造
            item = {
                "character": character,
                "belief_before": str(c.get("belief_before") or "").strip(),
                "action": str(c.get("action") or "").strip(),
                "consequence": str(c.get("consequence") or "").strip(),
                "belief_change_evidence": str(c.get("belief_change_evidence") or "").strip(),
                "suggested_new_belief": str(c.get("suggested_new_belief") or "").strip(),
                "confidence": str(c.get("confidence") or "low").strip().lower(),
            }
            # 四要素门：任一缺失即丢弃（GPT 硬性约束 3）
            if not all(item[k] for k in
                       ("belief_before", "action", "consequence", "belief_change_evidence")):
                continue
            if item["confidence"] not in ("low", "mid", "high"):
                item["confidence"] = "low"
            candidates.append(item)

    ids: List[int] = []
    if candidates:
        ids = await _persist_candidates(
            candidates, novel_id, project_id, chapter_no,
            fingerprint=fingerprint, origin=origin, source_revision=source_revision,
        )
    logger.info(
        f"[Methodology] 认知事件检测完成: candidates={len(candidates)} persisted={bool(candidates)} "
        f"chapter={chapter_no} origin={origin}"
    )
    return {"candidates": candidates, "candidate_ids": ids, "persisted": bool(candidates),
            "skipped": False, "precheck_miss": False,
            "fingerprint": fingerprint, "origin": origin}


async def _persist_candidates(
    candidates: List[Dict[str, Any]], novel_id: str, project_id: str, chapter_no: int,
    fingerprint: str = "", origin: str = "user_manual", source_revision: str = "",
) -> List[int]:
    db = await get_standalone_db("app")
    try:
        # 同章重分析替换：清掉该章旧 pending（confirmed/rejected 历史不动）
        await db.execute(
            "DELETE FROM cognition_event_candidates WHERE novel_id=? AND chapter=? "
            "AND status='pending'",
            (str(novel_id or ""), int(chapter_no or 0)),
        )
        ids: List[int] = []
        for c in candidates:
            cursor = await db.execute(
                "INSERT INTO cognition_event_candidates("
                "novel_id, project_id, character_name, chapter, belief_before, action, "
                "consequence, belief_change_evidence, suggested_new_belief, confidence, "
                "status, input_fingerprint, analysis_origin, source_revision) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?,?)",
                (
                    str(novel_id or ""), str(project_id or ""), c["character"],
                    int(chapter_no or 0) or None,
                    c["belief_before"], c["action"], c["consequence"],
                    c["belief_change_evidence"], c["suggested_new_belief"], c["confidence"],
                    fingerprint, origin, source_revision,
                ),
            )
            ids.append(cursor.lastrowid)
        await db.commit()
        return ids
    finally:
        await db.close()


async def list_candidates(
    novel_id: str, status: str = "pending", limit: int = 50
) -> List[Dict[str, Any]]:
    """查询候选（默认 pending；status 传 all 返回全部）"""
    db = await get_standalone_db("app")
    try:
        sql = ("SELECT * FROM cognition_event_candidates WHERE novel_id = ?")
        params: List[Any] = [str(novel_id)]
        if status and status != "all":
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(max(1, min(int(limit or 50), 200)))
        cur = await db.execute(sql, tuple(params))
        rows = [dict(r) for r in await cur.fetchall()]
        return rows
    finally:
        await db.close()


async def resolve_candidate(
    candidate_id: int, decision: str, new_belief_override: str = ""
) -> Dict[str, Any]:
    """
    用户裁决候选：
    - confirmed：写入 character_cognition_nodes 一行（level=该角色最后节点+1），
      候选标记 confirmed——**此处才是轨迹写入点**，且 0 LLM（用户确认即授权）
    - rejected：仅标记，不动轨迹
    Returns: {"ok": bool, "node_id": int|None, "status": str, "error": str}
    """
    decision = (decision or "").strip().lower()
    if decision not in ("confirmed", "rejected"):
        return {"ok": False, "node_id": None, "status": "", "error": "decision 必须是 confirmed/rejected"}

    db = await get_standalone_db("app")
    try:
        cur = await db.execute(
            "SELECT * FROM cognition_event_candidates WHERE id = ?", (int(candidate_id),))
        row = await cur.fetchone()
        if row is None:
            return {"ok": False, "node_id": None, "status": "", "error": "候选不存在"}
        c = dict(row)
        if c["status"] != "pending":
            return {"ok": False, "node_id": None, "status": c["status"],
                    "error": f"候选已裁决（{c['status']}），不可重复处理"}

        node_id: Optional[int] = None
        if decision == "confirmed":
            new_belief = (new_belief_override or "").strip() or c["suggested_new_belief"]
            if not new_belief:
                return {"ok": False, "node_id": None, "status": "pending",
                        "error": "缺少 new_belief（候选无建议值且未提供 override）"}
            lcur = await db.execute(
                "SELECT MAX(level) FROM character_cognition_nodes WHERE novel_id=? "
                "AND character_name=?",
                (c["novel_id"], c["character_name"]),
            )
            (max_level,) = await lcur.fetchone()
            event = f"{(c['action'] or '')[:80]}｜结果：{(c['consequence'] or '')[:60]}"
            icur = await db.execute(
                "INSERT INTO character_cognition_nodes(novel_id, project_id, character_name, "
                "chapter, event, old_belief, new_belief, behavior_change, level, "
                "input_fingerprint, analysis_origin, source_revision) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    c["novel_id"], c["project_id"], c["character_name"],
                    c["chapter"], event, c["belief_before"], new_belief,
                    (c["belief_change_evidence"] or "")[:80],
                    (max_level or 0) + 1,
                    c["input_fingerprint"], "user_confirmed", c["source_revision"],
                ),
            )
            node_id = icur.lastrowid

        await db.execute(
            "UPDATE cognition_event_candidates SET status=?, resolved_at=datetime('now') "
            "WHERE id=?",
            (decision, int(candidate_id)),
        )
        await db.commit()
        logger.info(
            f"[Methodology] 认知事件候选裁决: id={candidate_id} decision={decision} "
            f"node_id={node_id} character={c['character_name']}"
        )
        return {"ok": True, "node_id": node_id, "status": decision, "error": ""}
    finally:
        await db.close()
