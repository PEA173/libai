"""
创作方法论引擎 P2 — 社会结构切片服务

对应方法卡：.novel_assistant/skills/method_social_stratigraphy.md
对应数据表：social_strata（app.db，org_meta 冗余存组织级结论）

核心命题：不要凭空生成世界，先把社会切成层、逐层分析处境，再自下而上归纳运行逻辑；
大事件必须落到具体的人的生活上（粮价、口粮、停课、担心的那件具体的事）。

合规红线与 P1 相同（两层）：AI 输出禁止映射/影射/评价任何现实组织、制度、群体；
用户设定照常分析，不审查不拒绝。
"""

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

_STRATA_INSTRUCTIONS_DEFAULT = (
"""你是世界观结构分析师。请对用户指定的组织或社会场景做结构切片。

## 硬性约束（违反即作废）
0. 本约束只约束你自己的输出，不约束用户的作品。用户设定的世界、角色台词、
   角色引用的话都属于用户创作，照常分析，不因内容而拒绝服务。
1. 只处理虚构设定。禁止主动把用户的虚构设定映射、影射或评价为任何现实组织、
   现实制度、现实群体。
2. 禁止直接给「这个社会是什么样的」这种概括性结论——必须自下而上，从具体层级归纳。
3. 禁止出现「全国震动」「民不聊生」这类无具体承载的宏观描述。

## 第一步：切层
按处境差异切成 5-9 层（不是按职级名称；同一职级里处境不同的人要分开）。

## 第二步：逐层填 7 项（缺一项写「待补」）
resources（掌握什么资源）、wants（想要什么）、fears（害怕失去什么）、
constraints（受什么约束）、info（掌握什么信息）、friction（与上下层的摩擦点）、
behavior（会怎么行动）。

## 第三步：归纳运行逻辑（基于上表，不是凭空）
organization（组织名）、operating_logic（为什么会这样运转）、
tightest_friction（哪两层的摩擦当前最紧张）、failure_condition（什么情况下失灵）、
protagonist_ascension_resistance（主角从底层往上走，每层的具体阻力，逐条）。

## 第四步：大事件落地（若用户描述了大事件）
每层写出具体生活层面的改变（收入/口粮/今天要做的事/最担心的具体一件小事/
因此会做出什么平时不会做的选择），每层至少 2 条，必须可感知、可写成场景。
event_impact 按层组织：[{"layer": "层名", "changes": ["", ""]}]。

## 输出要求
最后必须以一个 JSON 对象结尾（不要用代码块包裹，JSON 之后不要输出任何文字）：
{"organization": "", "layers": [{"name": "", "resources": [], "wants": "", "fears": "", "constraints": "", "info": "", "friction": "", "behavior": ""}], "operating_logic": "", "tightest_friction": "", "failure_condition": "", "protagonist_ascension_resistance": [""], "event_impact": [{"layer": "", "changes": ["", ""]}]}"""
)


def _normalize_analysis(parsed: Dict[str, Any]) -> Dict[str, Any]:
    raw_layers = parsed.get("layers")
    layers: List[Dict[str, Any]] = []
    if isinstance(raw_layers, list):
        for i, ln in enumerate(raw_layers[:9]):
            if not isinstance(ln, dict):
                continue
            name = str(ln.get("name") or "").strip()
            if not name:
                continue
            layers.append({
                "name": name,
                "resources": _as_str_list(ln.get("resources"))[:8],
                "wants": str(ln.get("wants") or "").strip(),
                "fears": str(ln.get("fears") or "").strip(),
                "constraints": str(ln.get("constraints") or "").strip(),
                "info": str(ln.get("info") or "").strip(),
                "friction": str(ln.get("friction") or "").strip(),
                "behavior": str(ln.get("behavior") or "").strip(),
            })

    impacts: List[Dict[str, Any]] = []
    raw_impact = parsed.get("event_impact")
    if isinstance(raw_impact, list):
        for item in raw_impact[:9]:
            if isinstance(item, dict) and str(item.get("layer") or "").strip():
                impacts.append({
                    "layer": str(item.get("layer")).strip(),
                    "changes": _as_str_list(item.get("changes"))[:6],
                })

    org_meta = {
        "operating_logic": str(parsed.get("operating_logic") or "").strip(),
        "tightest_friction": str(parsed.get("tightest_friction") or "").strip(),
        "failure_condition": str(parsed.get("failure_condition") or "").strip(),
        "protagonist_ascension_resistance": _as_str_list(
            parsed.get("protagonist_ascension_resistance"))[:9],
    }
    return {
        "organization": str(parsed.get("organization") or "").strip(),
        "layers": layers,
        "org_meta": org_meta,
        "event_impact": impacts,
    }


async def _persist(analysis: Dict[str, Any], org_name: str,
                   novel_id: str, project_id: str,
                   fingerprint: str = "", origin: str = "user_manual",
                   source_revision: str = "") -> List[int]:
    import json as _json

    db = await get_standalone_db("app")
    try:
        # 幂等：同一组织切片（novel_id+project_id+org_name）重新分析即替换旧快照，
        # 切片语义是"该组织的最新分层模型"，重复分析堆积旧版本会让图/列表充满过期分层
        await db.execute(
            "DELETE FROM social_strata WHERE novel_id=? AND project_id=? AND org_name=?",
            (str(novel_id or ""), str(project_id or ""), org_name),
        )
        impact_by_layer = {i["layer"]: i["changes"] for i in analysis["event_impact"]}
        org_meta_json = _json.dumps(analysis["org_meta"], ensure_ascii=False)
        ids: List[int] = []
        for i, layer in enumerate(analysis["layers"]):
            cursor = await db.execute(
                "INSERT INTO social_strata(novel_id, project_id, org_name, layer_name, sort_order, "
                "resources, wants, fears, constraints, info, friction, behavior, event_impact, org_meta, "
                "input_fingerprint, analysis_origin, source_revision) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(novel_id or ""), str(project_id or ""), org_name, layer["name"], i + 1,
                    _json.dumps(layer["resources"], ensure_ascii=False),
                    layer["wants"], layer["fears"], layer["constraints"], layer["info"],
                    layer["friction"], layer["behavior"],
                    _json.dumps(impact_by_layer.get(layer["name"], []), ensure_ascii=False),
                    org_meta_json,
                    fingerprint, origin, source_revision,
                ),
            )
            ids.append(cursor.lastrowid)
        await db.commit()
        return ids
    finally:
        await db.close()


@methodology_trace("社会切片")
async def analyze_strata(
    context_text: str,
    org_name: str = "",
    novel_id: str = "",
    project_id: str = "",
    persist: bool = True,
    focus: str = "",
    origin: str = "user_manual",
    scope_ref: str = "",
) -> Dict[str, Any]:
    """
    对组织/社会场景做结构切片（分层处境 + 运行逻辑 + 大事件落地）。

    P6 成本幂等：origin=system_auto 且同 novel+project+fingerprint 已存在时，
    在 call_llm 之前直接 SKIP；手动分析不拦（用户主动重跑是明确意图）。

    Returns:
        {"analysis": 规范化结果, "layer_ids": 落库行id列表, "persisted": bool,
         "skipped": bool, "fingerprint": str, "origin": str}
    """
    text = clip_text(context_text)
    if len(text) < ANALYZE_MIN_CONTENT:
        raise ValueError(f"文本过短（{len(text)} 字），至少需要 {ANALYZE_MIN_CONTENT} 字")

    source_revision = sha16(text)
    fingerprint = compute_analysis_fingerprint("strata", "chapter", scope_ref, source_revision)
    if persist and origin == "system_auto":
        db0 = await get_standalone_db("app")
        try:
            cur0 = await db0.execute(
                "SELECT COUNT(*) FROM social_strata WHERE novel_id=? AND project_id=? "
                "AND input_fingerprint=?",
                (str(novel_id or ""), str(project_id or ""), fingerprint),
            )
            (cnt0,) = await cur0.fetchone()
        finally:
            await db0.close()
        if cnt0:
            logger.info(
                f"[Methodology] 社会切片 SKIP（system_auto 指纹命中）: fingerprint={fingerprint}"
            )
            return {
                "analysis": None, "layer_ids": [], "persisted": False,
                "skipped": True, "fingerprint": fingerprint, "origin": origin,
            }

    user_parts = []
    if org_name:
        user_parts.append(f"目标组织/场景：{org_name}")
    if focus:
        user_parts.append(f"作者关注点（优先回应）：{focus}")
    user_parts.append("设定/剧情文本：")
    user_parts.append(text)

    messages = [
        {"role": "system", "content": get_prompt("strata_instructions", _STRATA_INSTRUCTIONS_DEFAULT)},
        {"role": "user", "content": "\n".join(user_parts)},
    ]
    parsed = await call_llm_extract_json(
        call_llm, messages, temperature=0.4, max_tokens=8000, feature="strata"
    )
    analysis = _normalize_analysis(parsed)
    if not analysis["layers"]:
        raise ValueError("模型未能从文本中切出有效社会层级，请确认文本包含组织或群体结构描述")
    if not analysis["organization"]:
        analysis["organization"] = org_name or "未命名组织"

    layer_ids: List[int] = []
    if persist:
        layer_ids = await _persist(
            analysis, analysis["organization"], novel_id, project_id,
            fingerprint=fingerprint, origin=origin, source_revision=source_revision,
        )
    logger.info(
        f"[Methodology] 社会切片完成: {analysis['organization']} layers={len(analysis['layers'])} "
        f"persisted={persist} origin={origin}"
    )
    return {
        "analysis": analysis, "layer_ids": layer_ids, "persisted": persist,
        "skipped": False, "fingerprint": fingerprint, "origin": origin,
    }


def _row_to_dict(row) -> Dict[str, Any]:
    d = dict(row)
    d["resources"] = _safe_json_field(d.get("resources"), [])
    d["event_impact"] = _safe_json_field(d.get("event_impact"), [])
    d["org_meta"] = _safe_json_field(d.get("org_meta"), {})
    return d


async def list_strata(
    novel_id: str = "", project_id: str = "", org_name: str = "", limit: int = 200
) -> List[Dict[str, Any]]:
    """查询社会切片（按组织分组、层级正序），org_meta 取每组首行"""
    sql = (
        "SELECT id, novel_id, project_id, org_name, layer_name, sort_order, resources, wants, "
        "fears, constraints, info, friction, behavior, event_impact, org_meta, created_at "
        "FROM social_strata WHERE 1=1"
    )
    params: List[Any] = []
    if novel_id:
        sql += " AND novel_id = ?"
        params.append(str(novel_id))
    if project_id:
        sql += " AND project_id = ?"
        params.append(str(project_id))
    if org_name:
        sql += " AND org_name = ?"
        params.append(str(org_name))
    sql += " ORDER BY org_name ASC, sort_order ASC, id ASC LIMIT ?"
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
        grouped.setdefault(d["org_name"], []).append(d)

    return [
        {
            "organization": org,
            "layers": layers,
            "org_meta": layers[0].get("org_meta") or {} if layers else {},
        }
        for org, layers in grouped.items()
    ]
