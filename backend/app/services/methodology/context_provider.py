"""
创作方法论引擎 P6-C — Copilot 选择性上下文注入

定位：孵化 Copilot（action=chat）的 system 上下文构建器。把方法论四张表的落库状态
按「这条用户消息需要什么」选择性注入，而不是全量塞——
    - 矛盾状态：默认注入（主要矛盾是全书脊柱，信息量小价值高，P5 行为收编）
    - 立场画像：用户消息里出现已建模角色名时注入该角色摘要（最多 2 个）
    - 认知轨迹：消息问成长/变化/扁平类问题时注入停滞检测（每角色一行）
    - 社会切片：消息命中已建模组织名时注入分层摘要（最多 1 个组织）
总预算 max_chars 内按优先级（矛盾 > 角色 > 认知 > 组织）从低到高整体丢弃。

它是纯查询组装层：不调 LLM、不写库、任何查询失败只 warning 并降级为空块——
Copilot 对话绝不因方法论查询挂掉。
"""

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.services.methodology.contradiction_service import escalation_chain
from app.services.methodology.cognition_service import list_cognition
from app.services.methodology.social_strata_service import list_strata
from app.services.methodology.stakeholder_service import list_stakeholders

logger = logging.getLogger(__name__)

# 认知/成长类问题的触发词（0 token 判定）
_COGNITION_HINTS = (
    "成长", "变化", "觉醒", "觉悟", "认知", "信条", "信念", "停滞", "扁平",
    "工具人", "人物弧", "弧光", "心态", "转变", "黑化", "洗白",
)

# 各块优先级：数字越大越优先保留（预算裁剪时从最小优先级整体丢弃）
_PRIORITY_CONTRADICTION = 4
_PRIORITY_STAKEHOLDER = 3
_PRIORITY_COGNITION = 2
_PRIORITY_STRATA = 1
_PRIORITY_CANDIDATE = 3  # P6-E 认知事件候选（与立场同级：提醒用户有未确认转折）
# 作者确认过的创作方法卡：与立场/候选同级，**故意高于它没用**——
# 这部作品当前的矛盾/人物事实比"通用方法"更该占预算，方法只是看它的眼光。
_PRIORITY_METHOD_CARD = 3
_METHOD_CARD_LIMIT = 6
_METHOD_CARD_BUDGET = 700


def _hit_any(text: str, words: Tuple[str, ...]) -> bool:
    return any(w in (text or "") for w in words)


async def _build_contradiction_block(novel_id: str) -> Optional[str]:
    """主要矛盾状态块（P5 逻辑收编：升级链 + 停滞警告）"""
    chain = await escalation_chain(novel_id)
    if not chain.get("chain"):
        return None
    latest = chain["chain"][-1]
    lines = [
        f"- 最新主要矛盾：{latest.get('side_a')} × {latest.get('side_b')}"
        + (f"（第 {latest.get('chapter_from')} 章起）" if latest.get("chapter_from") else "")
        + f"；判定：{latest.get('verdict') or '未判定'}"
        + (f"；当前占优：{latest.get('dominant_side')}" if latest.get("dominant_side") else ""),
        f"- 主要矛盾累计升级 {len(chain['chain'])} 次",
    ]
    stag = chain.get("stagnation") or {}
    if stag.get("detected"):
        lines.append(
            f"- ⚠ 主要矛盾已停滞：第 {stag.get('since_chapter')} 章后未再升级——"
            "涉及剧情推进/节奏的建议时优先解决主要矛盾升级"
        )
    return (
        "【当前矛盾状态（矛盾结构分析落库数据）】\n" + "\n".join(lines)
        + "\n（涉及冲突、推进、节奏类问题时参考以上状态并给具体改法；不要凭空编造矛盾）"
    )


async def _build_stakeholder_block(novel_id: str, user_message: str) -> Optional[str]:
    """立场画像块：消息中命中已建模角色名时注入该角色摘要（最多 2 个）"""
    profiles = await list_stakeholders(novel_id=novel_id, limit=100)
    if not profiles:
        return None
    # 去重保最新（list 按 id DESC，首个即最新）
    by_name: Dict[str, Dict[str, Any]] = {}
    for p in profiles:
        name = (p.get("character_name") or "").strip()
        if len(name) >= 2 and name not in by_name:
            by_name[name] = p
    # 消息命中的角色（名字长者优先，避免「陈叔」误命中「陈叔恒」之类的短名）
    hits = [n for n in by_name if n in (user_message or "")]
    hits.sort(key=len, reverse=True)
    hits = hits[:2]
    if not hits:
        return None
    lines: List[str] = []
    for name in hits:
        p = by_name[name]
        parts = [f"- {name}"]
        if p.get("identity"):
            parts.append(f"身份：{p['identity']}")
        if p.get("core_interest"):
            parts.append(f"核心利益：{p['core_interest']}")
        if p.get("stance"):
            parts.append(f"立场：{p['stance']}")
        if p.get("flip_trigger"):
            parts.append(f"翻转点：{p['flip_trigger']}")
        lines.append("；".join(parts))
    return (
        "【相关角色立场画像（立场-利益-资源建模落库数据）】\n" + "\n".join(lines)
        + "\n（谈论这些角色时以其处境推导行为，不要凭性格形容词下结论）"
    )


async def _build_cognition_block(novel_id: str, user_message: str) -> Optional[str]:
    """认知轨迹块：成长/扁平类问题时注入各角色认知停滞状态（每角色一行）"""
    if not _hit_any(user_message, _COGNITION_HINTS):
        return None
    groups = await list_cognition(novel_id=novel_id, limit=200)
    if not groups:
        return None
    try:
        meta_map = await _cog_meta_map(novel_id)  # GPT 7.2：伪成长判定快照
    except Exception:  # noqa: BLE001
        meta_map = {}
    lines: List[str] = []
    for g in groups[:6]:
        nodes = g.get("nodes") or []
        if not nodes:
            continue
        latest = nodes[-1]
        line = (
            f"- {g.get('character')}：最新认知节点（第 {latest.get('chapter')} 章）"
            f"「{latest.get('old_belief')}」→「{latest.get('new_belief')}」"
        )
        stag = g.get("stagnation") or {}
        if stag.get("detected"):
            line += f"；⚠ 认知停滞（间隔 {stag.get('max_gap_chapters')} 章无新节点）"
        pg = _match_meta(meta_map, str(g.get("character") or "")).get("pseudo_growth") or []
        if pg:
            line += f"；⚠ 伪成长判定：{pg[0][:40]}"
        lines.append(line)
    if not lines:
        return None
    return (
        "【人物认知轨迹（实践-认识循环落库数据）】\n" + "\n".join(lines)
        + "\n（谈人物成长时对照认知节点给具体建议；判定扁平/工具人要有轨迹依据；"
        "伪成长角色需先解决成长驱动方式再谈升级）"
    )


async def _build_strata_block(novel_id: str, user_message: str) -> Optional[str]:
    """社会切片块：消息命中已建模组织名时注入该组织分层摘要（最多 1 个）"""
    groups = await list_strata(novel_id=novel_id, limit=400)
    if not groups:
        return None
    # list_strata 返回分组结构 [{"organization", "layers", "org_meta"}]
    orgs: Dict[str, Dict[str, Any]] = {}
    for g in groups:
        org = (g.get("organization") or "").strip()
        if len(org) >= 2 and org not in orgs:
            orgs[org] = g
    hits = [o for o in orgs if o in (user_message or "")]
    if not hits:
        return None
    hits.sort(key=len, reverse=True)
    org = hits[0]
    layers = sorted(
        orgs[org].get("layers") or [], key=lambda r: r.get("sort_order") or 0
    )[:5]
    if not layers:
        return None
    lines = [
        f"- {r.get('layer_name')}：想要 {r.get('wants') or '？'}；"
        f"摩擦 {r.get('friction') or '？'}；行为 {r.get('behavior') or '？'}"
        for r in layers
    ]
    return (
        f"【组织「{org}」社会切片（社会结构分层落库数据）】\n" + "\n".join(lines)
        + "\n（谈该组织/群体时逐层考虑处境差异，不要写成铁板一块）"
    )


# ===== P6-D 实践论接入：章节生成的角色信条注入 =====

# freshness 三态（GPT 校准后新增）：以「认知轨迹最新节点章节」与「当前写作进度」的
# 差距判定信条是否仍然可信——轨迹贴进度=fresh（硬约束）；落后一段=pending（标注提示）；
# 远落后=stale（保守注入，硬禁令弱化为参考）。0 token 纯计算。
_FRESH_GAP = 2
_STALE_GAP = 10


def _freshness(gap: int) -> str:
    if gap <= _FRESH_GAP:
        return "fresh"
    if gap <= _STALE_GAP:
        return "pending"
    return "stale"


async def _cog_meta_map(novel_id: str) -> Dict[str, Dict[str, Any]]:
    """读取认知轨迹角色级快照（current_belief/pseudo_growth）。表缺失返回空 map。"""
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        try:
            cur = await db.execute(
                "SELECT character_name, current_belief, pseudo_growth "
                "FROM character_cognition_meta WHERE novel_id = ?",
                (str(novel_id),),
            )
            rows = await cur.fetchall()
        except Exception:  # noqa: BLE001 — 老库无表，降级
            return {}
    finally:
        await db.close()
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        try:
            pg = json.loads(r["pseudo_growth"] or "[]")
        except Exception:  # noqa: BLE001
            pg = []
        out[str(r["character_name"] or "").strip()] = {
            "current_belief": str(r["current_belief"] or "").strip(),
            "pseudo_growth": [str(x).strip() for x in pg if str(x).strip()],
        }
    return out


def _match_meta(meta_map: Dict[str, Dict[str, Any]], cog_name: str) -> Dict[str, Any]:
    """meta 变体名匹配：等值优先，双向子串兜底（与 nodes 落库名同源，一般等值即中）。"""
    if cog_name in meta_map:
        return meta_map[cog_name]
    for name, m in meta_map.items():
        if name and cog_name and ((name in cog_name) or (cog_name in name)):
            return m
    return {}


# Top6 排序权重（GPT 7.6① 指定优先级，0 token 确定性排序）：
# 当前章节出场/写作提示命中 > 主要矛盾涉及方 > 有 pending 认知候选 > 近期认知变化兜底
_WEIGHT_HINT = 500
_WEIGHT_CONTRADICTION = 1000
_WEIGHT_PENDING = 100


async def _rank_scores(novel_id: str, names: List[str], hint_text: str) -> Dict[str, int]:
    """角色信条注入的 0 token 排序权重（无名单分支用）。查询失败全部降级为 0 分。"""
    scores = {n: 0 for n in names}
    hint = hint_text or ""
    if hint:
        for n in names:
            if n and n in hint:
                scores[n] += _WEIGHT_HINT
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        try:
            cur = await db.execute(
                "SELECT side_a, side_b FROM story_contradictions "
                "WHERE novel_id = ? AND role = 'primary' ORDER BY id DESC LIMIT 1",
                (str(novel_id),),
            )
            row = await cur.fetchone()
            if row:
                sides = f"{row[0] or ''}|{row[1] or ''}"
                for n in names:
                    if n and n in sides:
                        scores[n] += _WEIGHT_CONTRADICTION
        except Exception:  # noqa: BLE001 — 表缺失/无数据降级
            pass
        try:
            cur = await db.execute(
                "SELECT DISTINCT character_name FROM cognition_event_candidates "
                "WHERE novel_id = ? AND status = 'pending'",
                (str(novel_id),),
            )
            pends = {str(r[0] or "").strip() for r in await cur.fetchall()}
            for n in names:
                if n in pends:
                    scores[n] += _WEIGHT_PENDING
        except Exception:  # noqa: BLE001
            pass
    finally:
        await db.close()
    return scores


async def build_character_beliefs_block(
    novel_id: str,
    character_names: Optional[List[str]] = None,
    max_chars: int = 700,
    current_chapter: int = 0,
    hint_text: str = "",
) -> str:
    """
    构建注入章节生成 system 的「角色当前信条」块（无数据/全失败时返回空串）。

    数据源：character_cognition_nodes 最新节点（实践-认识循环落库数据）+
    character_cognition_meta 角色级快照（current_belief 优先，节点行兜底；
    pseudo_growth 转化为生成侧伪成长禁令）。

    freshness（GPT 校准 7.2）：current_chapter>0 时按 轨迹最新节点章节 与当前进度的
    差距判定 fresh（≤2 章，硬约束）/ pending（3-10，标注提示）/ stale（>10，
    保守注入——硬禁令对该角色弱化为背景参考）。current_chapter=0 时一律按 fresh。

    对齐策略：character_names 提供时（canonical 出场角色）优先等值匹配，
    未命中的再做双向子串匹配（防「陈默」vs「陈默（主角）」式落库名差异）；
    未提供时取该小说 Top 6 角色（0 token 智能排序：hint_text 出场命中 >
    主要矛盾涉及方 > 有 pending 认知候选 > 最近认知变化兜底；变体名归并只留最新）。

    纯查询组装：任何失败由调用方 try-except 兜底，绝不阻断生成。
    """
    novel_id = str(novel_id or "").strip()
    if not novel_id:
        return ""
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "SELECT character_name, chapter, new_belief, behavior_change "
            "FROM character_cognition_nodes WHERE novel_id = ? "
            "ORDER BY chapter DESC, id DESC LIMIT 800",
            (novel_id,),
        )
        rows = await cursor.fetchall()
        meta_map = await _cog_meta_map(novel_id)
    finally:
        await db.close()

    # 已按 chapter DESC, id DESC 排序：每角色首见即最新节点
    latest: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        name = str(r["character_name"] or "").strip()
        if not name or name in latest:
            continue
        latest[name] = {
            "chapter": r["chapter"],
            "new_belief": str(r["new_belief"] or "").strip(),
            "behavior_change": str(r["behavior_change"] or "").strip(),
        }
    if not latest:
        return ""

    wanted = [str(n or "").strip() for n in (character_names or []) if str(n or "").strip()]
    picked: Dict[str, Dict[str, Any]] = {}  # 展示名 -> {data, cog_name}
    if wanted:
        # 1) 等值命中
        for name in wanted:
            if name in latest:
                picked[name] = {"data": latest[name], "cog_name": name}
        # 2) 双向子串兜底（canonical 名与落库名可能不完全一致）
        for name in wanted:
            if name in picked or len(name) < 2:
                continue
            for cog_name, data in latest.items():
                if cog_name in {p["cog_name"] for p in picked.values()}:
                    continue
                if (name in cog_name) or (cog_name in name):
                    picked[name] = {"data": data, "cog_name": cog_name}
                    break
    else:
        # 无名单分支（GPT 7.6① 智能排序）：先变体名归并（同角色保留 chapter 最大
        # = 最新节点），再按 0 token 权重排序（出场提示 > 主要矛盾 > pending 候选
        # > 最近认知变化兜底），取 Top 6——配角不再挤掉关键角色
        groups: Dict[str, Dict[str, Any]] = {}
        for name, data in latest.items():
            key = next((k for k in groups if (name in k) or (k in name)), None)
            if key is None:
                groups[name] = dict(data)
            elif (data.get("chapter") or 0) > (groups[key].get("chapter") or 0):
                groups[key] = dict(data)
        names = list(groups.keys())
        scores = await _rank_scores(novel_id, names, hint_text)
        names.sort(key=lambda n: (-scores.get(n, 0), -(groups[n].get("chapter") or 0)))
        for name in names[:6]:
            picked[name] = {"data": groups[name], "cog_name": name}
    if not picked:
        return ""

    lines: List[str] = []
    stale_names: List[str] = []
    pseudo_warnings: List[str] = []
    for name, item in picked.items():
        data = item["data"]
        meta = _match_meta(meta_map, item["cog_name"])
        belief = meta.get("current_belief") or data["new_belief"]
        if not belief:
            continue
        # freshness：轨迹最新节点章节 vs 当前写作进度
        gap = None
        if current_chapter and isinstance(data.get("chapter"), int):
            gap = max(0, int(current_chapter) - int(data["chapter"]))
        state = _freshness(gap) if gap is not None else "fresh"
        if state == "stale":
            stale_names.append(name)
        ch = data.get("chapter")
        line = f"- {name}（{f'第 {ch} 章起' if ch else '已确立'}）：「{belief[:60]}」"
        if data["behavior_change"]:
            line += f"；行为：{data['behavior_change'][:40]}"
        if state == "pending":
            line += f"；⚠ 轨迹距当前进度 {gap} 章（信条可能未覆盖近期事件，谨慎沿用）"
        elif state == "stale":
            line += f"；⚠ 轨迹过时（距进度 {gap} 章，仅作背景参考）"
        lines.append(line[:150])
        pg = meta.get("pseudo_growth") or []
        if pg:
            pseudo_warnings.append(f"{name}：{pg[0][:50]}")
        if len(lines) >= 6:
            break
    if not lines:
        return ""

    block = "【角色当前信条（实践-认识循环落库数据）】\n" + "\n".join(lines) + "\n"
    if stale_names:
        # 保守注入：存在过时轨迹时，硬禁令只约束 fresh/pending 角色
        block += (
            f"（{'、'.join(stale_names)} 的轨迹已过时，其信条仅作背景参考，不要据此强行约束行为；"
            "其余角色言行必须符合当前信条，禁突变式觉醒，认知转变须由本章具体事件触发）"
        )
    else:
        block += (
            "（人物言行必须符合其当前信条；信条未变时禁止突变式觉醒/顿悟，"
            "认知转变必须由本章具体事件触发并在后续行为中体现）"
        )
    if pseudo_warnings:
        block += "\n⚠ 伪成长警告（历史分析判定，本章涉及该角色成长时必须由现实结果驱动：" \
                 "禁止说教点醒、禁止用能力提升替代认知变化）：" + "；".join(pseudo_warnings[:3])
    if len(block) > max_chars:
        block = block[:max_chars].rsplit("\n", 1)[0] + "\n（其余角色信条略）"
    return block


async def _build_candidate_block(novel_id: str) -> Optional[str]:
    """P6-E 认知事件候选块：有 pending 候选时提醒用户确认（不自动写轨迹）"""
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        try:
            cur = await db.execute(
                "SELECT character_name, chapter, belief_before, consequence, "
                "suggested_new_belief FROM cognition_event_candidates "
                "WHERE novel_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 3",
                (str(novel_id),),
            )
            rows = await cur.fetchall()
        except Exception:  # noqa: BLE001 — 老库无表降级
            return None
    finally:
        await db.close()
    if not rows:
        return None
    lines = [
        f"- {r['character_name']}（第 {r['chapter']} 章）：依据「{str(r['belief_before'])[:40]}」"
        f"行动受挫（{str(r['consequence'])[:40]}），疑似新信条「{str(r['suggested_new_belief'])[:40]}」"
        for r in rows
    ]
    return (
        "【未确认的认知事件候选（P6-E 检测数据，等待作者裁决）】\n" + "\n".join(lines)
        + "\n（用户问及角色成长时可提醒确认；候选未经确认不入轨迹，不要当作已确立事实引用）"
    )


async def method_card_block_info() -> Tuple[Optional[str], List[int], int]:
    """
    已确认方法卡的注入块 + 真正装进去的卡 id + 被丢掉的张数。

    返回 (block, card_ids, cards_dropped)：三个数一起给，是因为前端/接口都要能说清
    "带进去几张、还有几张因为预算没带上"，只给一个字符串就把丢弃量藏进了文本里。
    card_ids 是给"用量回流"用的——谁真的随一次对话发出去了，只有拿到这份清单才数得准。
    """
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    try:
        try:
            cur = await db.execute(
                "SELECT id, title, novel_translation, apply_scope, check_prompt, "
                "training_question, source_title, chunk_index, evidence_verified "
                "FROM method_cards WHERE status = 'confirmed' "
                "ORDER BY id DESC LIMIT ?",
                (_METHOD_CARD_LIMIT * 3,),
            )
            rows = await cur.fetchall()
        except Exception:  # noqa: BLE001 — 老库无表（提炼层还没建表）降级为缺块
            return None, [], 0
    finally:
        await db.close()
    if not rows:
        return None, [], 0

    lines: List[str] = []
    ids: List[int] = []
    used = 0
    dropped = 0
    for r in rows:
        scope = str(r["apply_scope"] or "作品 / 卷 / 章节 / 场景")
        # 书名里的《》可能出现在中间（《X》内容的客观梳理…），只 strip 首尾会留下孤括号，
        # 所以整对儿去掉再截断
        source_title = str(r["source_title"] or "").replace("《", "").replace("》", "").strip()
        if len(source_title) > 18:
            source_title = source_title[:18] + "…"
        provenance = f"来自「{source_title}」第 {r['chunk_index']} 块"
        if not r["evidence_verified"]:
            provenance += "（原文证据未逐字回查，作者已核）"
        line = (
            f"- 【{str(r['title'])[:20]}】{str(r['novel_translation'])[:60]}｜"
            f"查：{str(r['check_prompt'])[:50]}｜训练题：{str(r['training_question'])[:50]}｜"
            f"适用：{scope}｜{provenance}"
        )
        cost = len(line) + 1
        if len(lines) >= _METHOD_CARD_LIMIT or used + cost > _METHOD_CARD_BUDGET:
            dropped += 1
            continue
        lines.append(line)
        ids.append(int(r["id"]))
        used += cost
    if not lines:
        return None, [], dropped
    tail = f"\n（另有 {dropped} 张已确认方法卡因上下文预算未列出）" if dropped else ""
    block = (
        "【作者确认过的创作方法卡（从学习来源提炼、经作者裁决，可直接用于检查本作品）】\n"
        + "\n".join(lines) + tail
        + "\n（用这些方法评价时请指到具体章节/场景；方法来自作者自己的资料库，不要说成通用常识）"
    )
    return block, ids, dropped


async def mark_cards_used(card_ids: List[int]) -> int:
    """
    记一次「这张卡真的被带进模型了」。

    只该在两条路上调：孵化 Copilot 服务端拼完块（这一次调用必然进模型），
    以及编辑器助手前端**真的发出对话请求时**上报——取到块但没发不算一次，
    否则面板上的"用过"会变成"打开过"。
    """
    ids = [int(i) for i in (card_ids or []) if str(i).strip().lstrip("-").isdigit()]
    if not ids:
        return 0
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    from app.core.database import get_standalone_db

    db = await get_standalone_db("app")
    marked = 0
    try:
        for cid in ids:
            cur = await db.execute(
                "UPDATE method_cards SET usage_count = COALESCE(usage_count, 0) + 1, "
                "last_used_at = ? WHERE id = ? AND status = 'confirmed'",
                (now, cid),
            )
            marked += cur.rowcount
        await db.commit()
    finally:
        await db.close()
    return marked


async def _build_method_card_block() -> Optional[str]:
    """
    作者已确认的创作方法卡（学习来源 → 提炼 → 人工确认）→ Copilot 的"看作品的眼光"。

    三条口径：
    - **只取 status='confirmed'**：pending 的是模型的摘抄，没资格指导作者的作品；
    - 超预算的卡**整张丢弃并在块里写明丢了几张**，不截半句、不装作全带上了；
    - 每张卡带来源（哪篇原文的第几块），让模型说得出"这条方法从哪来"。
    """
    block, _ids, _dropped = await method_card_block_info()
    return block


async def build_copilot_methodology_context(
    novel_id: str, user_message: str, max_chars: int = 1600
) -> str:
    """
    构建注入 Copilot system 的方法论上下文块（含前后空行；无数据/全失败时返回空串）。

    选择性注入：矛盾默认注入；立场/认知/组织按消息内容路由；预算内按
    矛盾 > 角色 > 认知 > 组织 的优先级保留，超预算的块整体丢弃（不截半句）。
    """
    blocks: List[Tuple[int, str]] = []
    method_card_ids: List[int] = []
    try:
        b = await _build_contradiction_block(novel_id)
        if b:
            blocks.append((_PRIORITY_CONTRADICTION, b))
    except Exception as e:  # noqa: BLE001 — 查询失败降级为缺块，绝不影响对话
        logger.warning("[MethodologyContext] 矛盾块构建失败: %s", e)
    try:
        b = await _build_stakeholder_block(novel_id, user_message)
        if b:
            blocks.append((_PRIORITY_STAKEHOLDER, b))
    except Exception as e:  # noqa: BLE001
        logger.warning("[MethodologyContext] 立场块构建失败: %s", e)
    try:
        b = await _build_cognition_block(novel_id, user_message)
        if b:
            blocks.append((_PRIORITY_COGNITION, b))
    except Exception as e:  # noqa: BLE001
        logger.warning("[MethodologyContext] 认知块构建失败: %s", e)
    try:
        b = await _build_strata_block(novel_id, user_message)
        if b:
            blocks.append((_PRIORITY_STRATA, b))
    except Exception as e:  # noqa: BLE001
        logger.warning("[MethodologyContext] 切片块构建失败: %s", e)
    try:
        b = await _build_candidate_block(novel_id)
        if b:
            blocks.append((_PRIORITY_CANDIDATE, b))
    except Exception as e:  # noqa: BLE001
        logger.warning("[MethodologyContext] 候选块构建失败: %s", e)
    try:
        b, mc_ids, _mc_dropped = await method_card_block_info()
        if b:
            blocks.append((_PRIORITY_METHOD_CARD, b))
            method_card_ids = mc_ids
    except Exception as e:  # noqa: BLE001
        logger.warning("[MethodologyContext] 方法卡块构建失败: %s", e)
    if not blocks:
        return ""

    # 预算裁剪：优先级从高到低装入，放不下的低优先级块整体丢弃
    kept: List[Tuple[int, str]] = []
    used = 0
    for priority, block in sorted(blocks, key=lambda x: -x[0]):
        cost = len(block) + 2  # 前后空行
        if used + cost <= max_chars:
            kept.append((priority, block))
            used += cost
        else:
            logger.info(
                "[MethodologyContext] 上下文超预算，丢弃优先级 %s 的块（%d/%d 字符）",
                priority, used, max_chars,
            )
    if not kept:
        return ""
    kept.sort(key=lambda x: -x[0])  # 注入顺序也按优先级
    # 用量回流：只有**装进最终上下文**的那份方法卡才算被带进模型一次。
    # 被预算丢弃时不计数——否则"作者认了但根本没送到模型眼前"会被记成用过。
    if method_card_ids and any(p == _PRIORITY_METHOD_CARD for p, _ in kept):
        try:
            await mark_cards_used(method_card_ids)
        except Exception as e:  # noqa: BLE001 — 计数失败绝不能拖垮对话
            logger.warning("[MethodologyContext] 方法卡用量回流写入失败: %s", e)
    return "\n\n" + "\n\n".join(block for _, block in kept)
