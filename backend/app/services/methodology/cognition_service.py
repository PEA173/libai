"""
创作方法论引擎 P2 — 实践-认识循环（人物认知轨迹）服务

对应方法卡：.novel_assistant/skills/method_cognition_cycle.md
对应数据表：character_cognition_nodes（app.db）

核心命题：事件再多也不会让人物变化——只有认识被现实打碎并重建时，人物才真正前进。
解决「主角打了一百场，第 1 章和第 100 章是同一个人」的长篇通病。

合规红线与 P1 相同（两层）：AI 输出禁止主动引入现实政治内容；
用户作品照常分析，不审查不拒绝。
"""

import json
import logging
from typing import Any, Dict, List, Optional

from app.core.database import get_standalone_db
from app.core.llm_helper import call_llm
from app.services.methodology._shared import (
    ANALYZE_MIN_CONTENT,
    _as_str_list,
    _extract_json,
    _safe_json_field,
    call_llm_extract_json,
    clip_text,
    compute_analysis_fingerprint,
    methodology_trace,
    sha16,
)
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

# 成长停滞判定阈值：相邻认知节点间隔超过这么多章视为停滞
COGNITION_STAGNATION_GAP = 15

_COGNITION_INSTRUCTIONS_DEFAULT = (
"""你是人物弧线分析师。请为指定角色建立实践-认识循环轨迹。

## 硬性约束（违反即作废）
0. 本约束只约束你自己的输出，不约束用户的作品。用户正文中已有的内容（包括角色信念、
   台词、引以为据的话）都属于用户创作，如实作为认知节点分析，不因内容而拒绝服务。
1. 禁止主动引入任何现实政治内容。
2. 禁止把「变强了」「成熟了」当作认知变化——必须具体到「他对某件事的判断改成了什么」。
3. 每个认知节点必须绑定文本中真实发生的具体事件，不能凭空出现；信息不足就写「待补」。

## 认知循环结构（每个节点）
遭遇事件 → 原有认识 → 据此作出的判断 → 采取的行动 → 现实结果（必须与预期有落差）→
原判断暴露的问题 → 修正后的新认识 → 新的行动方式

## 执行要求
1. 从初始信条开始按时间顺序列出所有认知转折点（一般 3-8 个，文本只覆盖一段剧情时可以只有 1-2 个）。
2. 每个节点标注认知层级 level（1 起，阶梯递增）；同层级内反复改判不算升级。
3. 伪成长检测（发现必标 pseudo_growth）：只有能力提升判断方式没变 / 认识变了行为没跟 /
   变化靠说教点醒而非现实结果 / 同层级反复横跳。
4. 对文本未覆盖的未来区间，不要编造节点。

## 输出要求
最后必须以一个 JSON 对象结尾（不要用代码块包裹，JSON 之后不要输出任何文字）：
{"character": "", "initial_belief": "", "nodes": [{"chapter": 0, "event": "", "old_belief": "", "new_belief": "", "behavior_change": "", "level": 1}], "current_belief": "", "pseudo_growth": [""]}"""
)


def _normalize_analysis(parsed: Dict[str, Any], fallback_name: str) -> Dict[str, Any]:
    raw_nodes = parsed.get("nodes")
    nodes: List[Dict[str, Any]] = []
    if isinstance(raw_nodes, list):
        for i, n in enumerate(raw_nodes[:12]):
            if not isinstance(n, dict):
                continue
            chapter = n.get("chapter")
            level = n.get("level")
            nodes.append({
                "chapter": chapter if isinstance(chapter, int) else None,
                "event": str(n.get("event") or "").strip(),
                "old_belief": str(n.get("old_belief") or "").strip(),
                "new_belief": str(n.get("new_belief") or "").strip(),
                "behavior_change": str(n.get("behavior_change") or "").strip(),
                "level": level if isinstance(level, int) and level > 0 else i + 1,
            })
    nodes = [n for n in nodes if n["event"] or n["new_belief"]]
    return {
        "character": str(parsed.get("character") or fallback_name or "").strip() or "未命名角色",
        "initial_belief": str(parsed.get("initial_belief") or "").strip(),
        "nodes": nodes,
        "current_belief": str(parsed.get("current_belief") or "").strip(),
        "pseudo_growth": _as_str_list(parsed.get("pseudo_growth"))[:6],
    }


def _detect_stagnation(nodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """实时停滞检测：相邻节点章节间隔 > COGNITION_STAGNATION_GAP 即报警"""
    chs = [n["chapter"] for n in nodes if isinstance(n["chapter"], int)]
    gaps: List[int] = []
    for a, b in zip(chs, chs[1:]):
        gaps.append(b - a)
    max_gap = max(gaps) if gaps else 0
    detected = max_gap > COGNITION_STAGNATION_GAP or (len(chs) == 1)
    return {"detected": detected, "max_gap_chapters": max_gap, "threshold": COGNITION_STAGNATION_GAP}


async def _persist(analysis: Dict[str, Any], novel_id: str, project_id: str,
                   fingerprint: str = "", origin: str = "user_manual",
                   source_revision: str = "") -> List[int]:
    db = await get_standalone_db("app")
    try:
        ids: List[int] = []
        # 幂等：认知轨迹跨章累积（历史章节不动），但本次分析涉及的章节重新分析时应
        # 替换该章旧节点——否则同一段剧情反复分析会堆出重复的"认知转折点"，
        # 停滞检测（按 chapter 排序取 gap）随之失真
        chs = sorted({n.get("chapter") for n in analysis["nodes"] if n.get("chapter") is not None})
        has_null_ch = any(n.get("chapter") is None for n in analysis["nodes"])
        conds: List[str] = []
        params: List[Any] = [str(novel_id or ""), str(project_id or ""), analysis["character"]]
        if chs:
            conds.append(f"chapter IN ({','.join('?' * len(chs))})")
            params.extend(chs)
        if has_null_ch:
            conds.append("chapter IS NULL")
        if conds:
            await db.execute(
                "DELETE FROM character_cognition_nodes WHERE novel_id=? AND project_id=? "
                f"AND character_name=? AND ({' OR '.join(conds)})",
                params,
            )
        for n in analysis["nodes"]:
            cursor = await db.execute(
                "INSERT INTO character_cognition_nodes(novel_id, project_id, character_name, "
                "chapter, event, old_belief, new_belief, behavior_change, level, "
                "input_fingerprint, analysis_origin, source_revision) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(novel_id or ""), str(project_id or ""), analysis["character"],
                    n["chapter"], n["event"], n["old_belief"], n["new_belief"],
                    n["behavior_change"], n["level"],
                    fingerprint, origin, source_revision,
                ),
            )
            ids.append(cursor.lastrowid)
        # 角色级快照（GPT 校准 7.2）：pseudo_growth / current_belief / initial_belief
        # 持久化——原先只在返回值里，随响应丢弃，生成侧注入无从取用。
        # 每角色一行 REPLACE 幂等覆盖（唯一索引 idx_cogmeta_uniq 兜底）。
        # 老库无此表时静默跳过（建表在 app 启动初始化，分析不应因建表时序挂掉）。
        try:
            await db.execute(
                "INSERT OR REPLACE INTO character_cognition_meta("
                "novel_id, project_id, character_name, initial_belief, current_belief, "
                "pseudo_growth, input_fingerprint, analysis_origin, source_revision) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    str(novel_id or ""), str(project_id or ""), analysis["character"],
                    analysis.get("initial_belief", ""), analysis.get("current_belief", ""),
                    json.dumps(analysis.get("pseudo_growth") or [], ensure_ascii=False),
                    fingerprint, origin, source_revision,
                ),
            )
        except Exception as e:  # noqa: BLE001 — 表缺失/锁冲突不阻断节点落库
            logger.warning(f"[Methodology] 认知 meta 快照落库跳过: {e}")
        await db.commit()
        return ids
    finally:
        await db.close()


@methodology_trace("认知轨迹")
async def analyze_cognition(
    context_text: str,
    character_name: str = "",
    novel_id: str = "",
    project_id: str = "",
    persist: bool = True,
    focus: str = "",
    origin: str = "user_manual",
    scope_ref: str = "",
) -> Dict[str, Any]:
    """
    为角色建立实践-认识循环轨迹（认知节点可选落库，停滞检测实时计算）。

    P6 成本幂等：origin=system_auto 且同 novel+project+fingerprint 已存在时，
    在 call_llm 之前直接 SKIP（同一创作状态只消耗一次 LLM）；
    手动分析不拦——用户主动重跑是明确意图，结果幂等由 _persist 替换策略保证。

    Returns:
        {"analysis": {nodes, initial_belief, current_belief, stagnation, pseudo_growth},
         "node_ids": 落库行id列表, "persisted": bool,
         "skipped": bool, "fingerprint": str, "origin": str}
    """
    text = clip_text(context_text)
    if len(text) < ANALYZE_MIN_CONTENT:
        raise ValueError(f"文本过短（{len(text)} 字），至少需要 {ANALYZE_MIN_CONTENT} 字")

    source_revision = sha16(text)
    fingerprint = compute_analysis_fingerprint("cognition", "chapter", scope_ref, source_revision)
    if persist and origin == "system_auto":
        db0 = await get_standalone_db("app")
        try:
            cur0 = await db0.execute(
                "SELECT COUNT(*) FROM character_cognition_nodes WHERE novel_id=? AND project_id=? "
                "AND input_fingerprint=?",
                (str(novel_id or ""), str(project_id or ""), fingerprint),
            )
            (cnt0,) = await cur0.fetchone()
        finally:
            await db0.close()
        if cnt0:
            logger.info(
                f"[Methodology] 认知轨迹 SKIP（system_auto 指纹命中）: fingerprint={fingerprint}"
            )
            return {
                "analysis": None, "node_ids": [], "persisted": False,
                "skipped": True, "fingerprint": fingerprint, "origin": origin,
            }

    user_parts = []
    if character_name:
        user_parts.append(f"目标角色：{character_name}")
    if focus:
        user_parts.append(f"作者关注点（优先回应）：{focus}")
    user_parts.append("剧情文本：")
    user_parts.append(text)

    messages = [
        {"role": "system", "content": get_prompt("cognition_instructions", _COGNITION_INSTRUCTIONS_DEFAULT)},
        {"role": "user", "content": "\n".join(user_parts)},
    ]
    parsed = await call_llm_extract_json(
        call_llm, messages, temperature=0.4, max_tokens=6000, feature="cognition"
    )
    analysis = _normalize_analysis(parsed, character_name)
    if not analysis["nodes"]:
        raise ValueError("模型未能从文本中提取认知节点，请确认文本包含该角色的经历与判断变化")

    analysis["stagnation"] = _detect_stagnation(analysis["nodes"])

    node_ids: List[int] = []
    if persist:
        node_ids = await _persist(
            analysis, novel_id, project_id,
            fingerprint=fingerprint, origin=origin, source_revision=source_revision,
        )
    logger.info(
        f"[Methodology] 认知轨迹完成: {analysis['character']} nodes={len(analysis['nodes'])} "
        f"stagnation={analysis['stagnation']['detected']} persisted={persist} origin={origin}"
    )
    return {
        "analysis": analysis, "node_ids": node_ids, "persisted": persist,
        "skipped": False, "fingerprint": fingerprint, "origin": origin,
    }


def _row_to_dict(row) -> Dict[str, Any]:
    return dict(row)


async def list_cognition(
    novel_id: str = "", project_id: str = "", character_name: str = "", limit: int = 200
) -> List[Dict[str, Any]]:
    """查询认知节点（按角色分组、章节正序），并附实时停滞检测"""
    sql = (
        "SELECT id, novel_id, project_id, character_name, chapter, event, old_belief, "
        "new_belief, behavior_change, level, created_at FROM character_cognition_nodes WHERE 1=1"
    )
    params: List[Any] = []
    if novel_id:
        sql += " AND novel_id = ?"
        params.append(str(novel_id))
    if project_id:
        sql += " AND project_id = ?"
        params.append(str(project_id))
    if character_name:
        sql += " AND character_name = ?"
        params.append(str(character_name))
    sql += " ORDER BY character_name ASC, chapter ASC, id ASC LIMIT ?"
    params.append(max(1, min(int(limit or 200), 1000)))

    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(sql, tuple(params))
        rows = await cursor.fetchall()
    finally:
        await db.close()

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        d = _row_to_dict(r)
        grouped.setdefault(d["character_name"], []).append(d)

    return [
        {
            "character": name,
            "nodes": nodes,
            "stagnation": _detect_stagnation(nodes),
        }
        for name, nodes in grouped.items()
    ]
