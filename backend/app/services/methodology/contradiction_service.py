"""
创作方法论引擎 P1 — 矛盾结构分析服务

对应方法卡：.novel_assistant/skills/method_contradiction_mapping.md
对应数据表：story_contradictions（app.db）

合规红线（两层，务必分清）：
- AI 输出层：本服务的 prompt 禁止主动引入任何政治表述，禁止引用任何原著原文。
  用户明确要求提供引语时可提供，但须先说明网文平台审核风险，不代用户做决定。
- 用户作品层：用户正文、角色台词（包括角色引用的话）属于用户创作，照常分析，
  不因内容而拒绝服务、不做政治审查、不做删改建议。

核心能力：
- analyze_contradiction_text(): 文本 → 结构化矛盾模型（主要/次要矛盾、矛盾主要方面、
  转化条件、五维 delta、空转判定），可选落库
- list_contradictions(): 查询已落库的矛盾记录
- escalation_chain(): 沿 superseded_by 回溯主要矛盾升级链，检测升级停滞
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

# 升级链停滞判定阈值：主要矛盾超过这么多章未升级视为停滞
ESCALATION_STAGNATION_GAP = 30

_DELTA_KEYS = ("power", "relation", "cognition", "information", "conflict_shape")

# ---------- Prompt ----------

_CONTRADICTION_INSTRUCTIONS_DEFAULT = (
"""你是小说结构分析师。请用矛盾结构分析法处理用户提供的剧情文本。

## 硬性约束（违反即作废）
0. 本约束只约束你自己的输出，不约束用户的作品。用户正文、角色台词（包括角色引用的话）
   都属于用户创作，照常分析，不因内容而拒绝服务、不做审查。
1. 禁止主动引入任何政治表述、政治评价、政治人物与派系讨论。这是抽象的叙事分析技术。
2. 禁止主动摘录或引用任何原著原文、名人语录。
3. 每一条结论必须具体、指向可执行的剧情动作；不确定就写"信息不足"，不要泛泛而谈。

## 分析步骤
1. 列出文本中真实存在的全部冲突（不超过 8 条），逐条写成 A方—诉求 VS B方—诉求，
   并写明"为何二者不可共存"。不要把潜在可能性算进去。
2. 判定主要矛盾：唯一标准是"删掉它，这段故事就不成立"。其余都是次要矛盾，必须给出判定理由。
3. 逐条标注次要矛盾与主要矛盾的关系：服务 / 干扰 / 平行支线 / 伏笔预埋。
4. 给出矛盾主要方面：当前哪一方占优，依据必须具体（资源/武力/信息/地位/人心）。
5. 给出转化条件：2-3 条具体的剧情动作（谁做了什么导致什么变化），禁止"变强了""成长了"这类抽象词。
6. 若分析粒度为章节/场景，对比文本开头与结尾，逐项判定五维 delta 是否发生变化：
   power（力量/资源对比）、relation（人物关系）、cognition（人物认知）、
   information（信息差）、conflict_shape（矛盾形态）。
   五项全为 false → verdict 判"空转"，必须给出 3 条最小改法。

## 输出要求
最后必须以一个 JSON 对象结尾（不要用代码块包裹，JSON 之后不要再输出任何文字）：
{"conflicts": [{"side_a": "", "side_b": "", "incompatible_reason": "", "role": "primary|secondary", "relation": "服务|干扰|平行支线|伏笔预埋"}], "primary_conflict_index": 0, "dominant_side": "", "dominant_evidence": "", "transformation_conditions": ["", ""], "delta": {"power": false, "relation": false, "cognition": false, "information": false, "conflict_shape": false}, "verdict": "推进|弱推进|空转", "minimal_fixes": ["", "", ""]}"""
)

def _build_user_prompt(context_text: str, scope: str, scope_ref: str, focus: str) -> str:
    parts = [f"分析粒度：{scope}"]
    if scope_ref:
        parts.append(f"粒度标识：{scope_ref}")
    if focus:
        parts.append(f"作者关注点（优先回应）：{focus}")
    parts.append("剧情文本：")
    parts.append(context_text)
    return "\n".join(parts)


# ---------- 输出清洗 ----------


def _normalize_delta(delta: Any) -> Dict[str, bool]:
    out = {k: False for k in _DELTA_KEYS}
    if isinstance(delta, dict):
        for k in _DELTA_KEYS:
            out[k] = bool(delta.get(k))
    return out


def _normalize_analysis(parsed: Dict[str, Any]) -> Dict[str, Any]:
    """清洗模型输出，保证字段结构稳定（供落库与前端消费）"""
    raw_conflicts = parsed.get("conflicts")
    conflicts: List[Dict[str, Any]] = []
    if isinstance(raw_conflicts, list):
        for c in raw_conflicts[:8]:
            if not isinstance(c, dict):
                continue
            conflicts.append({
                "side_a": str(c.get("side_a") or "").strip(),
                "side_b": str(c.get("side_b") or "").strip(),
                "incompatible_reason": str(c.get("incompatible_reason") or "").strip(),
                "role": "primary" if c.get("role") == "primary" else "secondary",
                "relation": str(c.get("relation") or "").strip(),
            })
    conflicts = [c for c in conflicts if c["side_a"] or c["side_b"]]

    primary_idx = parsed.get("primary_conflict_index")
    primary_idx = primary_idx if isinstance(primary_idx, int) and 0 <= primary_idx < len(conflicts) else (
        next((i for i, c in enumerate(conflicts) if c["role"] == "primary"), 0 if conflicts else -1)
    )
    if 0 <= primary_idx < len(conflicts):
        conflicts[primary_idx]["role"] = "primary"

    verdict = str(parsed.get("verdict") or "").strip()
    if verdict not in ("推进", "弱推进", "空转"):
        delta = _normalize_delta(parsed.get("delta"))
        n = sum(1 for v in delta.values() if v)
        verdict = "空转" if n == 0 else ("弱推进" if n == 1 else "推进")

    return {
        "conflicts": conflicts,
        "primary_conflict_index": primary_idx,
        "dominant_side": str(parsed.get("dominant_side") or "").strip(),
        "dominant_evidence": str(parsed.get("dominant_evidence") or "").strip(),
        "transformation_conditions": _as_str_list(parsed.get("transformation_conditions"))[:5],
        "delta": _normalize_delta(parsed.get("delta")),
        "verdict": verdict,
        "minimal_fixes": _as_str_list(parsed.get("minimal_fixes"))[:5],
    }


# ---------- 落库 ----------

_INSERT_SQL = (
    "INSERT INTO story_contradictions(novel_id, project_id, scope, scope_ref, side_a, side_b, "
    "incompatible_reason, role, relation, dominant_side, dominant_evidence, transform_conditions, "
    "delta_json, verdict, minimal_fixes, chapter_from, chapter_to, "
    "input_fingerprint, analysis_origin, source_revision) "
    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
)


async def _persist(
    analysis: Dict[str, Any],
    novel_id: str,
    project_id: str,
    scope: str,
    scope_ref: str,
    chapter_from: Optional[int],
    chapter_to: Optional[int],
    fingerprint: str = "",
    origin: str = "user_manual",
    source_revision: str = "",
) -> Optional[int]:
    """落库；返回主要矛盾行 id（无冲突时返回 None）"""
    db = await get_standalone_db("app")
    try:
        # 幂等：同一分析对象（novel_id+project_id+scope+scope_ref）重新分析即替换旧判定。
        # 否则重复分析堆积多条 primary 行，虚增升级链"升级次数"、误导停滞检测与 Copilot 注入。
        # 注：superseded_by 目前无写入路径（恒 NULL），删除不影响升级链；未来实现自动升级
        # 语义时应改为"新行写 superseded_by 指向旧行"而非整段替换。
        await db.execute(
            "DELETE FROM story_contradictions WHERE novel_id=? AND project_id=? AND scope=? AND scope_ref=?",
            (str(novel_id or ""), str(project_id or ""), scope, str(scope_ref or "")),
        )
        primary_id: Optional[int] = None
        for i, c in enumerate(analysis["conflicts"]):
            is_primary = i == analysis["primary_conflict_index"]
            cursor = await db.execute(_INSERT_SQL, (
                str(novel_id or ""), str(project_id or ""), scope, str(scope_ref or ""),
                c["side_a"], c["side_b"], c["incompatible_reason"],
                "primary" if is_primary else "secondary", c["relation"],
                analysis["dominant_side"] if is_primary else "",
                analysis["dominant_evidence"] if is_primary else "",
                json.dumps(analysis["transformation_conditions"], ensure_ascii=False) if is_primary else "[]",
                json.dumps(analysis["delta"], ensure_ascii=False) if is_primary else "{}",
                analysis["verdict"] if is_primary else "",
                json.dumps(analysis["minimal_fixes"], ensure_ascii=False) if is_primary else "[]",
                chapter_from, chapter_to,
                fingerprint, origin, source_revision,
            ))
            if is_primary:
                primary_id = cursor.lastrowid
        await db.commit()
        return primary_id
    finally:
        await db.close()


# ---------- 公开 API ----------

@methodology_trace("矛盾结构分析")
async def analyze_contradiction_text(
    context_text: str,
    scope: str = "chapter",
    scope_ref: str = "",
    novel_id: str = "",
    project_id: str = "",
    chapter_from: Optional[int] = None,
    chapter_to: Optional[int] = None,
    persist: bool = True,
    focus: str = "",
    origin: str = "user_manual",
) -> Dict[str, Any]:
    """
    对一段剧情文本执行矛盾结构分析。

    Args:
        context_text: 剧情文本（章节正文 / 大纲 / 蓝图摘要均可）
        scope: 分析粒度 work|volume|chapter|scene
        scope_ref: 粒度标识（卷号 / 章节号等）
        novel_id / project_id: 归属（至少填一个，便于追溯）
        chapter_from / chapter_to: 分析文本覆盖的章节范围
        persist: 是否落库
        focus: 作者关注点
        origin: 分析来源——user_manual（用户/Agent 主动）| system_auto（创作事件自动触发）。
                system_auto 命中成本幂等指纹时直接 SKIP，不重复消耗 LLM

    Returns:
        {"analysis": 规范化分析结果|null, "primary_id": 主要矛盾行id|null, "persisted": bool,
         "skipped": bool, "fingerprint": str, "origin": str}
    """
    text = clip_text(context_text)
    if len(text) < ANALYZE_MIN_CONTENT:
        raise ValueError(f"文本过短（{len(text)} 字），至少需要 {ANALYZE_MIN_CONTENT} 字才能构成有效分析")
    if scope not in ("work", "volume", "chapter", "scene"):
        scope = "chapter"

    source_revision = sha16(text)
    fingerprint = compute_analysis_fingerprint("contradiction", scope, scope_ref, source_revision)

    # P6 成本幂等：系统自动分析命中同指纹（同一创作状态）直接 SKIP，不重复消耗 LLM。
    # 手动分析不拦——用户主动重跑是明确意图，结果幂等由 _persist 的替换策略保证。
    if persist and origin == "system_auto":
        db0 = await get_standalone_db("app")
        try:
            cur0 = await db0.execute(
                "SELECT COUNT(*) FROM story_contradictions WHERE novel_id=? AND project_id=? "
                "AND input_fingerprint=?",
                (str(novel_id or ""), str(project_id or ""), fingerprint),
            )
            (cnt0,) = await cur0.fetchone()
        finally:
            await db0.close()
        if cnt0:
            logger.info(
                f"[Methodology] 矛盾分析 SKIP（system_auto 指纹命中）: fingerprint={fingerprint}"
            )
            return {
                "analysis": None,
                "primary_id": None,
                "persisted": False,
                "skipped": True,
                "fingerprint": fingerprint,
                "origin": origin,
            }

    messages = [
        {"role": "system", "content": get_prompt("contradiction_instructions", _CONTRADICTION_INSTRUCTIONS_DEFAULT)},
        {"role": "user", "content": _build_user_prompt(text, scope, scope_ref, focus)},
    ]
    parsed = await call_llm_extract_json(call_llm, messages, temperature=0.3, max_tokens=8000, feature="contradiction")
    analysis = _normalize_analysis(parsed)
    if not analysis["conflicts"]:
        raise ValueError("模型未识别出任何冲突，请确认文本包含剧情内容（而非纯设定描述）")

    primary_id: Optional[int] = None
    if persist:
        primary_id = await _persist(
            analysis, novel_id, project_id, scope, scope_ref, chapter_from, chapter_to,
            fingerprint=fingerprint, origin=origin, source_revision=source_revision,
        )
    logger.info(
        f"[Methodology] 矛盾分析完成: scope={scope} verdict={analysis['verdict']} "
        f"conflicts={len(analysis['conflicts'])} persisted={persist} origin={origin}"
    )
    return {
        "analysis": analysis,
        "primary_id": primary_id,
        "persisted": persist,
        "skipped": False,
        "fingerprint": fingerprint,
        "origin": origin,
    }


def _row_to_dict(row) -> Dict[str, Any]:
    d = dict(row)
    d["transform_conditions"] = _safe_json_field(d.get("transform_conditions"), [])
    d["minimal_fixes"] = _safe_json_field(d.get("minimal_fixes"), [])
    d["delta"] = _safe_json_field(d.pop("delta_json", None), {})
    return d


async def list_contradictions(
    novel_id: str = "",
    project_id: str = "",
    scope: str = "",
    scope_ref: str = "",
    limit: int = 100,
) -> List[Dict[str, Any]]:
    """查询已落库的矛盾记录（按创建时间倒序）"""
    sql = (
        "SELECT id, novel_id, project_id, scope, scope_ref, side_a, side_b, incompatible_reason, "
        "role, relation, dominant_side, dominant_evidence, transform_conditions, delta_json, "
        "verdict, minimal_fixes, chapter_from, chapter_to, superseded_by, created_at "
        "FROM story_contradictions WHERE 1=1"
    )
    params: List[Any] = []
    if novel_id:
        sql += " AND novel_id = ?"
        params.append(str(novel_id))
    if project_id:
        sql += " AND project_id = ?"
        params.append(str(project_id))
    if scope:
        sql += " AND scope = ?"
        params.append(scope)
    if scope_ref:
        sql += " AND scope_ref = ?"
        params.append(str(scope_ref))
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(int(limit or 100), 500)))

    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(sql, tuple(params))
        rows = await cursor.fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        await db.close()


async def escalation_chain(novel_id: str) -> Dict[str, Any]:
    """
    沿 superseded_by 回溯主要矛盾升级链。

    主要矛盾每次升级时，新记录的 superseded_by 指向被替代的旧记录。
    链条即"主要矛盾演化史"；链条尾部长期未延伸 = 主要矛盾停止升级（长篇发散的病根）。

    Returns:
        {"chain": [...按时间正序的主要矛盾记录...],
         "gaps": [相邻两次升级间隔章数],
         "stagnation": {"detected": bool, "since_chapter": int|null, "gap": int|null}}
    """
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "SELECT id, novel_id, scope, scope_ref, side_a, side_b, incompatible_reason, "
            "dominant_side, dominant_evidence, transform_conditions, verdict, "
            "chapter_from, chapter_to, superseded_by, created_at "
            "FROM story_contradictions WHERE novel_id = ? AND role = 'primary' ORDER BY id ASC",
            (str(novel_id or ""),),
        )
        rows = await cursor.fetchall()
    finally:
        await db.close()

    primaries = [_row_to_dict(r) for r in rows]
    if not primaries:
        return {"chain": [], "gaps": [], "stagnation": {"detected": False, "since_chapter": None, "gap": None}}

    # 按升级链排序：无 superseded_by 的最早记录在前，每条指向它的下一条
    by_prev = {p.get("superseded_by"): p for p in primaries if p.get("superseded_by")}
    head = next((p for p in primaries if not p.get("superseded_by")), primaries[0])
    chain = [head]
    while chain[-1]["id"] in by_prev and len(chain) < len(primaries):
        chain.append(by_prev[chain[-1]["id"]])
    # 断链兜底：未上链的按 id 补到尾部
    chained_ids = {p["id"] for p in chain}
    chain.extend([p for p in primaries if p["id"] not in chained_ids])

    gaps: List[int] = []
    for a, b in zip(chain, chain[1:]):
        ta, tb = a.get("chapter_to"), b.get("chapter_to")
        if isinstance(ta, int) and isinstance(tb, int):
            gaps.append(tb - ta)

    stagnation = {"detected": False, "since_chapter": None, "gap": None}
    if chain:
        last = chain[-1]
        last_ch = last.get("chapter_to")
        if isinstance(last_ch, int) and gaps and gaps[-1] > ESCALATION_STAGNATION_GAP:
            stagnation = {"detected": True, "since_chapter": last_ch, "gap": gaps[-1]}
        elif isinstance(last_ch, int) and len(chain) == 1:
            stagnation = {"detected": False, "since_chapter": last_ch, "gap": None}

    return {"chain": chain, "gaps": gaps, "stagnation": stagnation}


async def build_contradiction_graph(novel_id: str) -> Dict[str, Any]:
    """
    矛盾关系图数据（规则 E 格式 {nodes, links}，前端须同时兼容旧格式）。

    - 节点：矛盾双方实体（去重），type=entity
    - 边：每条矛盾记录一条，power_balance ∈ [-100, 100]
      （+100=side_a 完全占优，-100=side_b 完全占优，由 dominant_side 匹配判定）
    """
    records = await list_contradictions(novel_id=novel_id, limit=500)
    if not records:
        return {"nodes": [], "links": [], "count": 0}

    nodes: Dict[str, Dict[str, Any]] = {}

    def _touch(name: str):
        name = (name or "").strip()
        if name and name not in nodes:
            nodes[name] = {"id": name, "name": name, "type": "entity", "contradiction_count": 0}

    links: List[Dict[str, Any]] = []
    for r in records:
        a, b = (r.get("side_a") or "").strip(), (r.get("side_b") or "").strip()
        if not a or not b:
            continue
        _touch(a)
        _touch(b)
        nodes[a]["contradiction_count"] += 1
        nodes[b]["contradiction_count"] += 1

        dominant = (r.get("dominant_side") or "").strip()
        if r.get("role") != "primary" or not dominant:
            power = 0
        elif dominant == a:
            power = 50
        elif dominant == b:
            power = -50
        else:
            power = 0

        links.append({
            "source": a,
            "target": b,
            "relation_type": "主要矛盾" if r.get("role") == "primary" else "次要矛盾",
            "all_types": [r.get("relation") or ""],
            "weight": 1 if r.get("role") != "primary" else 3,
            "category": "methodology",
            "contradiction_role": r.get("role"),
            "incompatible_reason": r.get("incompatible_reason") or "",
            "dominant_side": dominant,
            "dominant_evidence": r.get("dominant_evidence") or "",
            "transform_conditions": r.get("transform_conditions") or [],
            "verdict": r.get("verdict") or "",
            "power_balance": power,
            "chapters": [c for c in (r.get("chapter_from"), r.get("chapter_to")) if c is not None],
            "record_id": r.get("id"),
        })

    return {
        "nodes": list(nodes.values()),
        "links": links,
        "count": len(links),
    }
