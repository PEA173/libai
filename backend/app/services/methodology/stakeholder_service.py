"""
创作方法论引擎 P2 — 立场-利益-资源人物建模服务

对应方法卡：.novel_assistant/skills/method_stakeholder_profiling.md
对应数据表：character_stake_profiles（app.db）

核心命题：行为由处境推导，而不是由性格形容词推导。
「因为他冷酷」是无效答案——必须继续追问处境。

合规红线与 P1 相同（两层）：AI 输出禁止主动引入现实政治立场评判；
用户作品照常分析，不审查不拒绝。
"""

import logging
from typing import Any, Dict, List, Optional

from app.core.database import get_standalone_db
from app.core.llm_helper import call_llm
from app.services.methodology._shared import (
    ANALYZE_MIN_CONTENT,
    _as_constraint_list,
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

_STAKE_INSTRUCTIONS_DEFAULT = (
"""你是人物建模师。请为用户指定（或文本中最核心）的角色建立立场-利益-资源模型。

## 硬性约束（违反即作废）
0. 本约束只约束你自己的输出，不约束用户的作品。用户正文、角色台词（包括角色引用的话）
   都属于用户创作，照常建模分析，不因内容而拒绝服务。
1. 禁止主动引入现实政治、现实组织、现实人物的立场评判。
2. 禁止用性格形容词代替处境分析。「因为他冷酷」是无效答案，必须继续追问处境。
3. 每个字段必须是具体事实，不能是抽象描述；信息不足就写「待补」，不要编造。

## 必填字段
identity（结构中的位置，不是职业名称）、resources（可动用的具体东西：人/钱/武力/情报/名分/把柄）、
dependencies（他离不开谁/什么——这是软肋）、core_interest（真正在保护的唯一核心）、
fear_losing（具体到会失去哪个东西）、desire（具体到哪个东西）、
info_knows（他知道而对手不知道的）、info_unknown（对手知道而他不知道的——反转来源）、
constraints（[{cannot, reason}]，不能够做的事及原因）、stance（当前立场）。

## 推导链与三问（必须显式完成）
推导链：身份 → 资源 → 依赖 → 利益 → 恐惧 → 约束 → 立场 → 此刻的行动选择（一句话串起来）
三问：1) 当前处境下他为什么只能这么做（不能用性格解释）？
2) 什么条件变化会让他改变立场（具体触发事件 = 立场翻转点）？
3) 他和主角的根本分歧点在哪（利益层面的真实对立，不是误会）？

## 反模式检查（发现必标）
- 行为动机只能靠性格形容词解释
- 恐惧与渴望没有和任何具体资源绑定
- 没有任何约束（想干嘛就干嘛 = 没有戏剧性）
- 与主角的冲突只是误会，解除误会就能和解（这不是矛盾，是拖延）

## 输出要求
最后必须以一个 JSON 对象结尾（不要用代码块包裹，JSON 之后不要输出任何文字）：
{"character": "", "identity": "", "resources": [], "dependencies": [], "core_interest": "", "fear_losing": "", "desire": "", "info_knows": [], "info_unknown": [], "constraints": [{"cannot": "", "reason": ""}], "stance": "", "derivation_chain": "", "flip_trigger": "", "conflict_with_protagonist": "", "anti_patterns": [""]}"""
)


def _normalize_profile(parsed: Dict[str, Any], fallback_name: str) -> Dict[str, Any]:
    info = parsed.get("info_asymmetry") if isinstance(parsed.get("info_asymmetry"), dict) else {}
    return {
        "character": str(parsed.get("character") or fallback_name or "").strip() or "未命名角色",
        "identity": str(parsed.get("identity") or "").strip(),
        "resources": _as_str_list(parsed.get("resources"))[:10],
        "dependencies": _as_str_list(parsed.get("dependencies"))[:10],
        "core_interest": str(parsed.get("core_interest") or "").strip(),
        "fear_losing": str(parsed.get("fear_losing") or "").strip(),
        "desire": str(parsed.get("desire") or "").strip(),
        "info_knows": _as_str_list(parsed.get("info_knows") or info.get("knows"))[:10],
        "info_unknown": _as_str_list(parsed.get("info_unknown") or info.get("unknown"))[:10],
        "constraints": _as_constraint_list(parsed.get("constraints")),
        "stance": str(parsed.get("stance") or "").strip(),
        "derivation_chain": str(parsed.get("derivation_chain") or "").strip(),
        "flip_trigger": str(parsed.get("flip_trigger") or "").strip(),
        "conflict_with_protagonist": str(parsed.get("conflict_with_protagonist") or "").strip(),
        "anti_patterns": _as_str_list(parsed.get("anti_patterns"))[:6],
    }


async def _persist(profile: Dict[str, Any], novel_id: str, project_id: str,
                   updated_chapter: Optional[int],
                   fingerprint: str = "", origin: str = "user_manual",
                   source_revision: str = "") -> Optional[int]:
    db = await get_standalone_db("app")
    try:
        # 幂等：同一角色画像（novel_id+project_id+character_name）重新分析即替换旧快照，
        # 画像语义是"该角色的最新处境模型"，堆叠旧快照只会让列表与查询充满过期版本
        await db.execute(
            "DELETE FROM character_stake_profiles WHERE novel_id=? AND project_id=? AND character_name=?",
            (str(novel_id or ""), str(project_id or ""), profile["character"]),
        )
        cursor = await db.execute(
            "INSERT INTO character_stake_profiles(novel_id, project_id, character_name, identity, "
            "resources, dependencies, core_interest, fear_losing, desire, info_knows, info_unknown, "
            "constraints, stance, derivation_chain, flip_trigger, conflict_with_protagonist, "
            "anti_patterns, updated_chapter, input_fingerprint, analysis_origin, source_revision) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                str(novel_id or ""), str(project_id or ""), profile["character"], profile["identity"],
                _dumps(profile["resources"]), _dumps(profile["dependencies"]),
                profile["core_interest"], profile["fear_losing"], profile["desire"],
                _dumps(profile["info_knows"]), _dumps(profile["info_unknown"]),
                _dumps(profile["constraints"]), profile["stance"], profile["derivation_chain"],
                profile["flip_trigger"], profile["conflict_with_protagonist"],
                _dumps(profile["anti_patterns"]), updated_chapter,
                fingerprint, origin, source_revision,
            ),
        )
        await db.commit()
        return cursor.lastrowid
    finally:
        await db.close()


def _dumps(v: Any) -> str:
    import json
    return json.dumps(v, ensure_ascii=False)


@methodology_trace("立场画像")
async def analyze_stakeholder(
    context_text: str,
    character_name: str = "",
    novel_id: str = "",
    project_id: str = "",
    updated_chapter: Optional[int] = None,
    persist: bool = True,
    focus: str = "",
    origin: str = "user_manual",
    scope_ref: str = "",
) -> Dict[str, Any]:
    """
    对一段剧情文本中的角色建立立场-利益-资源画像。

    P6 成本幂等：origin=system_auto 且同 novel+project+fingerprint 已存在时，
    在 call_llm 之前直接 SKIP；手动分析不拦（用户主动重跑是明确意图）。

    Returns:
        {"profile": 规范化画像, "profile_id": 落库行id|null, "persisted": bool,
         "skipped": bool, "fingerprint": str, "origin": str}
    """
    text = clip_text(context_text)
    if len(text) < ANALYZE_MIN_CONTENT:
        raise ValueError(f"文本过短（{len(text)} 字），至少需要 {ANALYZE_MIN_CONTENT} 字")

    source_revision = sha16(text)
    fingerprint = compute_analysis_fingerprint("stakeholder", "chapter", scope_ref, source_revision)
    if persist and origin == "system_auto":
        db0 = await get_standalone_db("app")
        try:
            cur0 = await db0.execute(
                "SELECT COUNT(*) FROM character_stake_profiles WHERE novel_id=? AND project_id=? "
                "AND input_fingerprint=?",
                (str(novel_id or ""), str(project_id or ""), fingerprint),
            )
            (cnt0,) = await cur0.fetchone()
        finally:
            await db0.close()
        if cnt0:
            logger.info(
                f"[Methodology] 立场画像 SKIP（system_auto 指纹命中）: fingerprint={fingerprint}"
            )
            return {
                "profile": None, "profile_id": None, "persisted": False,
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
        {"role": "system", "content": get_prompt("stake_instructions", _STAKE_INSTRUCTIONS_DEFAULT)},
        {"role": "user", "content": "\n".join(user_parts)},
    ]
    parsed = await call_llm_extract_json(
        call_llm, messages, temperature=0.4, max_tokens=6000, feature="stakeholder"
    )
    profile = _normalize_profile(parsed, character_name)
    if not profile["identity"] and not profile["resources"]:
        raise ValueError("模型未能从文本中建立有效画像，请确认文本包含该角色的具体行为与处境")

    profile_id: Optional[int] = None
    if persist:
        profile_id = await _persist(
            profile, novel_id, project_id, updated_chapter,
            fingerprint=fingerprint, origin=origin, source_revision=source_revision,
        )
    logger.info(f"[Methodology] 立场画像完成: {profile['character']} persisted={persist} origin={origin}")
    return {
        "profile": profile, "profile_id": profile_id, "persisted": persist,
        "skipped": False, "fingerprint": fingerprint, "origin": origin,
    }


def _row_to_dict(row) -> Dict[str, Any]:
    d = dict(row)
    for key in ("resources", "dependencies", "info_knows", "info_unknown", "constraints", "anti_patterns"):
        d[key] = _safe_json_field(d.get(key), [] if key != "constraints" else [])
    return d


async def list_stakeholders(
    novel_id: str = "", project_id: str = "", character_name: str = "", limit: int = 100
) -> List[Dict[str, Any]]:
    sql = (
        "SELECT id, novel_id, project_id, character_name, identity, resources, dependencies, "
        "core_interest, fear_losing, desire, info_knows, info_unknown, constraints, stance, "
        "derivation_chain, flip_trigger, conflict_with_protagonist, anti_patterns, "
        "updated_chapter, created_at FROM character_stake_profiles WHERE 1=1"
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
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(int(limit or 100), 500)))

    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(sql, tuple(params))
        rows = await cursor.fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        await db.close()
