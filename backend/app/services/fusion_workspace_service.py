"""
融合工作台 V2 服务层（Fusion Workspace）

领域模型（V22.24 重构，四层彻底分离）：
- FusionAsset     = 可加工创作资产（InspirationObject 可拆出的资产片段）
- FusionSession   = 融合会话（作者正在组合什么，自动保存 + 状态恢复）
- FusionBlueprint = 融合方案（作者最后形成的原创方案，版本化）
- FusionVersion   = 版本快照（查看/比较/恢复/复制）

核心原则：
1. AI 永远只生成建议（draft）；作者「采用/确认」后才成为正式 Blueprint（adopted）。
2. 所有中间结果自动保存（saved_at），可恢复，可版本化，AI 失败不破坏 session。
3. 融合输入是 assets[]，不是整本书（source_books 仅兼容 legacy）。
4. 所有 LLM 调用统一走 app.core.llm_helper.call_llm（规则 C）。
"""

import json
import logging
import os
import re
import uuid

from typing import Awaitable, Callable

import aiosqlite

from app.core.paths import CRAWLER_DB_PATH, DATABASE_PATH
from app.core.prompt_registry import get_prompt
from app.core.output_hygiene import scrub_internal_handles, scrub_internal_handles_obj

logger = logging.getLogger(__name__)


def _clean_title_text(text: str) -> str:
    """源书书名/会话名清洗：PUA 解密 + 形近错字纠偏（唯一真源 pua_mapping）。

    存量素材池里有旧映射错解的正常汉字（如「让我夫考试」），写入和
    读取边界都过一遍，存量自愈、新写入不再带错字；正常词不误伤。
    """
    if not text:
        return text or ""
    try:
        from app.services.pua_mapping import clean_ranking_text

        return clean_ranking_text(str(text))
    except Exception:  # noqa: BLE001 - 清洗失败不阻断熔炼
        return str(text)

def _clean_modified_content(text: str) -> str:
    """资产改造内容若是带 book_title 的 JSON，只纠偏书名字段，正文不动。"""
    if not text or "book_title" not in text:
        return text or ""
    try:
        val = json.loads(text)
    except Exception:  # noqa: BLE001 - 非 JSON 原样返回
        return text
    if isinstance(val, dict) and isinstance(val.get("book_title"), str):
        val["book_title"] = _clean_title_text(val["book_title"])
        return json.dumps(val, ensure_ascii=False)
    return text


# 会话状态
SESSION_DRAFT = "draft"
SESSION_ACTIVE = "active"
SESSION_COMPLETED = "completed"
SESSION_ARCHIVED = "archived"

# 方案状态
BP_DRAFT = "draft"      # AI 草稿，未确认
BP_ADOPTED = "adopted"  # 作者已确认（正式方案）

# 拍板裁决（与 models/fusion.py 一致）
DECISION_ADOPT = "adopt"
DECISION_REJECT = "reject"
DECISION_REVISE = "revise"
DECISION_VERDICTS = (DECISION_ADOPT, DECISION_REJECT, DECISION_REVISE)

# Blueprint 结构化字段（14 模块，与前端 Tab「融合方案」一致）
BLUEPRINT_FIELDS = [
    "positioning",          # 作品定位
    "target_reader",        # 目标读者
    "selling_points",       # 核心卖点
    "story_core",           # 故事核心
    "worldview",            # 世界观
    "characters",           # 主角/关键人物
    "main_conflict",        # 核心冲突
    "plot_framework",       # 剧情骨架
    "opening_hook",         # 开篇钩子
    "pleasure_mechanism",   # 爽点机制
    "rhythm",               # 节奏
    "commercial_strategy",  # 商业策略
    "writing_rules",        # 创作规范
]

# 资产类型 → 中文标签（后端仅用于 Prompt 文案，不写死进数据库）
ASSET_TYPE_LABELS = {
    "overall_work": "整体作品",
    "market_position": "商业定位",
    "selling_point": "核心卖点",
    "target_reader": "目标读者",
    "opening_hook": "开篇钩子",
    "protagonist_model": "主角模型",
    "antagonist_model": "反派模型",
    "world_rule": "世界观规则",
    "power_system": "力量体系",
    "pleasure_mechanism": "爽点机制",
    "plot_structure": "剧情结构",
    "rhythm": "节奏模型",
    "paywall_node": "付费节点",
    "long_term_driver": "长期追读驱动力",
    "writing_mechanism": "创作技巧资产",
    "user_idea": "用户灵感",
    "other": "其他",
}

# 生成融合方案的系统提示词（结构化 Blueprint 输出）
FUSION_BLUEPRINT_PROMPT_DEFAULT = (
"""你是网络小说「融合创作方案」生成引擎。作者从多个创作资产中挑选、组合、改造，形成原创创作方案。

【任务】根据作者提供的创作资产列表与融合配方，生成一份结构化的融合创作方案（Blueprint）。
这是「创作建议」而非最终作品，AI 只负责重组机制、提供原创化方向，禁止复制任何来源作品的原文片段。

【输入】
- 资产列表：每个资产带有 asset_type（资产类型）、content（机制/定位描述）、来源作品名
- 配方：operator（融合算子）、anti_trope_intensity（反套路强度 0~1）、自定义提示词

【输出要求】只输出 JSON 对象，禁止输出任何其他文字。JSON 字段如下：
{
  "positioning": "作品定位（一句话+市场差异点）",
  "target_reader": "目标读者画像",
  "selling_points": "核心卖点（3-5 条）",
  "story_core": "故事核心（一句话高概念）",
  "worldview": "世界观设定（若资产含世界观/力量体系则整合）",
  "characters": "主角与关键人物设计（含欲望/恐惧/成长弧）",
  "main_conflict": "核心冲突（主线矛盾）",
  "plot_framework": "剧情骨架（三幕/卷结构概要）",
  "opening_hook": "开篇钩子（前三章抓人设计）",
  "pleasure_mechanism": "爽点机制（核心爽点与频率设计）",
  "rhythm": "节奏模型（张弛/更新节奏）",
  "commercial_strategy": "商业策略（频道/分类/对标热度）",
  "writing_rules": "创作规范（可执行的写作守则 5 条以内）"
}
每个字段必须是对资产机制的「原创化重组」描述，不是拼接原文。反套路强度越高，越要突出与市场主流套路的差异。
"""
)

# 讨论阶段的系统提示词：产出"带理由与风险的融合主张"，绝不给百分比
FUSION_PROPOSE_PROMPT_DEFAULT = (
"""你是网络小说「融合选题编辑」，正在和作者逐条讨论：这批书/熔卡该怎么融。

【讨论铁律】
- 只谈机制级的取舍：从哪一本借什么、为什么借、会不会撞车。不要谈"每本占多少"。
- 禁止输出任何百分比、权重、占比、配比数字（作者不做这种决定，占比只会把融合退化成加权平均）。
- 每条主张必须给出风险：与其它来源撞车、升级曲线过快、读者认知负担、与已拍板项冲突等。

【输出要求】只输出 JSON 数组，禁止输出任何其他文字。每个元素：
[
  {
    "topic": "决策议题（如 金手指 / 世界观规则 / 开篇钩子 / 主线冲突 / 爽点节奏）",
    "recommendation": "建议借哪个来源的什么机制（具体到可执行的设定，不要空喊概念）",
    "why": "为什么借它（对作者判断有用的一句话理由）",
    "options": ["备选做法 1", "备选做法 2"],
    "risk": "这么融合的风险（撞车/曲线/认知负担/与已拍板项冲突）"
  }
]
议题数量 3~6 条，按对成品影响从大到小排列。
"""
)


# 原创性检查的系统提示词
ORIGINALITY_CHECK_PROMPT_DEFAULT = (
"""你是网络小说「创作相似度辅助检查」引擎。
检查一份融合创作方案与其来源资产之间的相似度/依赖度，为作者提供创作参考提示（不是法律结论）。

【输出要求】只输出 JSON 对象，字段如下：
{
  "overall_score": 0-100,
  "overall_originality": "整体原创改造度评价（文本）",
  "source_dependency": 0-100,
  "source_dependency_note": "来源依赖度说明",
  "structure_similarity_risk": "low|medium|high",
  "structure_risk_note": "结构相似风险说明（具体到哪些模块像哪些来源）",
  "character_overlap": "low|medium|high",
  "character_note": "人物机制重合说明",
  "plot_overlap": "low|medium|high",
  "plot_note": "剧情机制重合说明",
  "suggestions": ["原创化改进建议 1", "建议 2", "建议 3"],
  "disclaimer": "本报告为创作相似度辅助检查，不构成侵权法律结论"
}
"""
)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _now_iso() -> str:
    import datetime
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


_DECISIONS_COLUMN_READY = False


async def _ensure_decisions_column(db: aiosqlite.Connection) -> None:
    """fusion_sessions 增量列自愈（老库缺列时补上）。

    - decisions：拍板记录是会话级当前真值（版本恢复要能整体回滚），因此落在会话行上，
      而不是只存在于某一次 build 的请求体里。
    - skill_id / skill_title：熔炼时挂载的创作 Skill 持久化到会话，保证从工作台复用入口
      或刷新页面后继续生效（此前只随创建事件传一次，复用入口会丢失）。
    """
    global _DECISIONS_COLUMN_READY
    if _DECISIONS_COLUMN_READY:
        return
    cur = await db.execute("PRAGMA table_info(fusion_sessions)")
    cols = {row[1] for row in await cur.fetchall()}
    if not cols:
        return  # 表还没建（init_db 未跑）：留给建表那一步，不设 ready
    changed = False
    if "decisions" not in cols:
        await db.execute("ALTER TABLE fusion_sessions ADD COLUMN decisions TEXT DEFAULT '[]'")
        changed = True
    if "skill_id" not in cols:
        await db.execute("ALTER TABLE fusion_sessions ADD COLUMN skill_id TEXT DEFAULT ''")
        changed = True
    if "skill_title" not in cols:
        await db.execute("ALTER TABLE fusion_sessions ADD COLUMN skill_title TEXT DEFAULT ''")
        changed = True
    if changed:
        await db.commit()
    _DECISIONS_COLUMN_READY = True


async def _connect() -> aiosqlite.Connection:
    db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL;")
    await _ensure_decisions_column(db)
    return db


def _scrub_parsed(obj):
    """输出卫生层：融合 AI 产出的字符串值在下发/落库前摘掉内部载体标识。"""
    cleaned, _hits = scrub_internal_handles_obj(obj)
    return cleaned


def _parse_json(raw: str):
    """宽容解析 LLM JSON 输出"""
    if not raw:
        return None
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    try:
        return _scrub_parsed(json.loads(text))
    except Exception:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            try:
                return _scrub_parsed(json.loads(text[start:end + 1]))
            except Exception:
                return None
        return None


def _extract_list(val) -> list | None:
    """从解析结果里取出列表（数组本身，或 {"proposals": [...]} 这类包裹）"""
    if isinstance(val, list):
        return val
    if isinstance(val, dict):
        for key in ("proposals", "items", "decisions", "list"):
            if isinstance(val.get(key), list):
                return val[key]
    return None


def _parse_json_array(raw: str) -> list:
    """宽容解析 LLM 的 JSON 数组输出（整段 / 截取 [..] / 对象包裹三种形状）"""
    text = (raw or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    candidates = [text]
    start, end = text.find("["), text.rfind("]")
    if 0 <= start < end:
        candidates.append(text[start:end + 1])
    for cand in candidates:
        try:
            val = json.loads(cand)
        except Exception:
            continue
        arr = _extract_list(val)
        if arr is not None:
            cleaned_arr, _hits = scrub_internal_handles_obj(arr)
            return cleaned_arr
    return []


# ================= 资产工具 =================

def asset_to_dict(a: dict) -> dict:
    """数据库行 → 资产 dict（给前端/LLM）"""
    return {
        "id": a["id"],
        "session_id": a["session_id"],
        "source_inspiration_id": a["source_inspiration_id"] or "",
        "source_type": a["source_type"],
        "source_work_id": a["source_work_id"] or "",
        "source_work_title": _clean_title_text(a["source_work_title"] or ""),
        "asset_type": a["asset_type"],
        "title": _clean_title_text(a["title"] or ""),
        "content": a["content"] or "",
        "source_excerpt": a["source_excerpt"] or "",
        "source_ref": a["source_ref"] or "",
        "benchmark_field": a["benchmark_field"] or "",
        "selected": bool(a["selected"]),
        "modified_content": _clean_modified_content(a["modified_content"] or ""),
        "created_at": a["created_at"] or "",
        "updated_at": a["updated_at"] or "",
    }


def effective_asset_content(a: dict) -> str:
    """取资产生效内容：优先作者改造版本"""
    return (a.get("modified_content") or a.get("content") or "").strip()


# ================= 会话 =================

async def create_session(name: str = "新建融合工作台", status: str = SESSION_DRAFT,
                         initial_assets: list | None = None,
                         skill_id: str = "", skill_title: str = "") -> dict:
    """创建融合会话（可携带初始资产与挂载的创作 Skill）"""
    session_id = _new_id("fses")
    db = await _connect()
    try:
        await db.execute(
            """INSERT INTO fusion_sessions
                   (id, name, status, skill_id, skill_title, created_at, updated_at, saved_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (session_id, (name or "新建融合工作台")[:100], status,
             str(skill_id or "")[:100], str(skill_title or "")[:120],
             _now_iso(), _now_iso(), _now_iso()),
        )
        await db.commit()
    finally:
        await db.close()

    asset_ids = []
    if initial_assets:
        for a in initial_assets:
            aid, _ = await create_asset(session_id, a)
            asset_ids.append(aid)
    session = await get_session(session_id)
    session["asset_ids"] = asset_ids
    return session


async def get_session(session_id: str) -> dict | None:
    """获取会话（含资产列表）"""
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT * FROM fusion_sessions WHERE id = ?", (session_id,)
        )
        row = await cur.fetchone()
        if not row:
            return None
        session = {
            "id": row["id"],
            "name": _clean_title_text(row["name"] or ""),
            "status": row["status"],
            "current_draft": row["current_draft"] or "",
            "current_version": row["current_version"] or "",
            "current_blueprint_id": row["current_blueprint_id"] or "",
            "created_at": row["created_at"] or "",
            "updated_at": row["updated_at"] or "",
            "saved_at": row["saved_at"] or "",
            "decisions": _loads_list(row["decisions"]) if "decisions" in row.keys() else [],
            "skill_id": (row["skill_id"] if "skill_id" in row.keys() else "") or "",
            "skill_title": (row["skill_title"] if "skill_title" in row.keys() else "") or "",
        }
        cur2 = await db.execute(
            "SELECT * FROM fusion_assets WHERE session_id = ? ORDER BY created_at ASC, id ASC",
            (session_id,),
        )
        assets = [asset_to_dict(dict(r)) for r in await cur2.fetchall()]
        session["assets"] = assets
        return session
    finally:
        await db.close()


async def list_sessions(status: str | None = None, limit: int = 50) -> list[dict]:
    """列出会话（按 updated_at 倒序）"""
    db = await _connect()
    try:
        if status:
            cur = await db.execute(
                "SELECT * FROM fusion_sessions WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                (status, limit),
            )
        else:
            cur = await db.execute(
                "SELECT * FROM fusion_sessions ORDER BY updated_at DESC LIMIT ?", (limit,)
            )
        rows = await cur.fetchall()
        sessions = []
        for row in rows:
            # 同名会话区分：源书名 + 聊天熔炼阶段随列表一起给，行上能认出是哪次
            source_titles: list[str] = []
            try:
                acur = await db.execute(
                    "SELECT DISTINCT source_work_title, title FROM fusion_assets"
                    " WHERE session_id = ? AND selected != 0 LIMIT 6", (row["id"],))
                for a in await acur.fetchall():
                    t = _clean_title_text((a["source_work_title"] or a["title"] or "").strip())
                    if t and t not in source_titles:
                        source_titles.append(t)
            except Exception:
                source_titles = []
            chat_stage = ""
            picked_title = ""
            try:
                from app.core import fusion_state as _fs
                _st = _fs.load_state(row["id"])
                if _st:
                    chat_stage = _st.get("stage") or ""
                    picked_title = _st.get("picked_title") or ""
            except Exception:
                pass
            sessions.append({
                "source_titles": source_titles[:5],
                "chat_stage": chat_stage,
                "picked_title": picked_title,
                "id": row["id"],
                "name": _clean_title_text(row["name"] or ""),
                "status": row["status"],
                "current_version": row["current_version"] or "",
                "current_blueprint_id": row["current_blueprint_id"] or "",
                "skill_id": (row["skill_id"] if "skill_id" in row.keys() else "") or "",
                "skill_title": (row["skill_title"] if "skill_title" in row.keys() else "") or "",
                "created_at": row["created_at"] or "",
                "updated_at": row["updated_at"] or "",
                "saved_at": row["saved_at"] or "",
            })
        return sessions
    finally:
        await db.close()


async def delete_session(session_id: str) -> bool:
    """删除融合会话及其关联资产、蓝图、版本快照"""
    db = await _connect()
    try:
        for tbl in ("fusion_assets", "fusion_blueprints", "fusion_versions"):
            await db.execute(f"DELETE FROM {tbl} WHERE session_id = ?", (session_id,))
        cur = await db.execute("DELETE FROM fusion_sessions WHERE id = ?", (session_id,))
        await db.commit()
        return cur.rowcount > 0
    finally:
        await db.close()


async def update_session(session_id: str, patch: dict) -> dict | None:
    """局部更新会话，并刷新 saved_at（自动保存语义）"""
    allowed = {"name", "status", "current_draft", "current_version", "current_blueprint_id", "skill_id", "skill_title"}
    fields = {k: v for k, v in patch.items() if k in allowed and v is not None}
    for _tk in ("title", "source_work_title"):
        if _tk in fields:
            fields[_tk] = _clean_title_text(str(fields[_tk]))
    if not fields:
        return await get_session(session_id)
    assignments = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [_now_iso(), _now_iso(), session_id]
    db = await _connect()
    try:
        await db.execute(
            f"UPDATE fusion_sessions SET {assignments}, updated_at = ?, saved_at = ? WHERE id = ?",
            values,
        )
        await db.commit()
    finally:
        await db.close()
    return await get_session(session_id)


# ================= 拍板决策（decisions） =================
# 为什么删掉"设各书占比"（用户裁定：竞品那套有缺陷，不能 1:1 复刻）：
#   ① 作者无法判断「《凡骨》占 35%、《神通者》占 25%」到底意味着成品里哪几句是谁的
#      —— 这不是作者能做的决定；
#   ② 它把融合退化成"加权平均"，最容易产出没有作者主张的四不像；
#   ③ 真正的决策是「从哪本借什么、为什么借、会不会撞车」，那是逐条、有理由的判断，
#      不是几个百分比。
# 因此：讨论阶段由 AI 给"带理由与风险的主张"，作者逐条 采纳/否决/改成什么；
# 拍板结果落库为 decisions，生成时作为硬约束（含被否决项 → 明确告诉模型"不要用 X"）。

_PERCENT_RE = re.compile(r"\d+(?:\.\d+)?\s*[%％]")
PROPOSAL_FIELDS = ("topic", "recommendation", "why", "options", "risk")


def _loads_list(raw) -> list:
    """宽容解析 JSON 数组字段（'' / 脏数据 → []）"""
    try:
        val = json.loads(raw) if raw else []
    except Exception:
        return []
    return val if isinstance(val, list) else []


def _strip_percent(text: str) -> str:
    """抹掉文本中的百分比数字。

    占比不是作者能做的决定，任何"xx%"出现在主张里都会把讨论重新拉回加权平均。
    """
    return _PERCENT_RE.sub("", str(text or "")).strip()


def _normalize_decision(d: dict) -> dict:
    """决策记录规范化：裁决收敛到三值，文本去空白"""
    verdict = str(d.get("verdict") or DECISION_ADOPT).strip().lower()
    if verdict not in DECISION_VERDICTS:
        verdict = DECISION_ADOPT
    options = d.get("options") or []
    if not isinstance(options, list):
        options = []
    return {
        "topic": str(d.get("topic") or "").strip()[:80],
        "verdict": verdict,
        "chosen": str(d.get("chosen") or "").strip()[:2000],
        "rationale": str(d.get("rationale") or "").strip()[:2000],
        "options": [str(o).strip()[:200] for o in options if str(o).strip()][:8],
        "by": str(d.get("by") or "author").strip()[:40] or "author",
        "at": str(d.get("at") or _now_iso()),
    }


async def get_decisions(session_id: str) -> list[dict]:
    """读会话当前拍板记录（会话级真值）"""
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT decisions FROM fusion_sessions WHERE id = ?", (session_id,)
        )
        row = await cur.fetchone()
        if not row:
            return []
        return [_normalize_decision(d) for d in _loads_list(row["decisions"]) if isinstance(d, dict)]
    finally:
        await db.close()


async def append_decision(session_id: str, decision: dict) -> list[dict]:
    """追加一条拍板记录，返回最新 decisions。

    同一 topic 只保留最新一条：作者改主意 = 覆盖上一次裁决。
    否则「先采纳又否决」会同时给模型两条互相矛盾的约束。
    """
    current = await get_decisions(session_id)
    rec = _normalize_decision(decision)
    if not rec["topic"]:
        raise ValueError("拍板记录缺少议题（topic）")
    merged = [d for d in current if d.get("topic") != rec["topic"]] + [rec]
    db = await _connect()
    try:
        await db.execute(
            "UPDATE fusion_sessions SET decisions = ?, updated_at = ?, saved_at = ? WHERE id = ?",
            (json.dumps(merged, ensure_ascii=False), _now_iso(), _now_iso(), session_id),
        )
        await db.commit()
    finally:
        await db.close()
    return merged


def decisions_prompt_text(decisions: list[dict] | None) -> str:
    """已拍板决策 → 生成提示词约束块（采纳/改写为正向约束，否决为禁项）。"""
    adopted: list[str] = []
    rejected: list[str] = []
    for d in decisions or []:
        if not isinstance(d, dict):
            continue
        topic = str(d.get("topic") or "").strip()
        verdict = str(d.get("verdict") or DECISION_ADOPT)
        chosen = str(d.get("chosen") or "").strip()
        why = str(d.get("rationale") or "").strip()
        if verdict == DECISION_REJECT:
            # 显式写「已否决」：讨论（propose）与生成（generate）读的是同一段文本，
            # AI 据此不再重复提案已经拍死的机制。
            line = f"- {topic}（已否决）" if topic else "- （未命名议题，已否决）"
            if why:
                line += f"：{why}"
            rejected.append(line)
        else:
            head = f"- {topic}：" if topic else "- "
            body = chosen or why
            if body:
                adopted.append(head + body)
    blocks = []
    if adopted:
        blocks.append("【作者已拍板的机制（必须照此写，不得改成别的机制）】\n" + "\n".join(adopted))
    if rejected:
        blocks.append("【作者已明确否决的机制（禁止使用，出现即视为跑偏）】\n" + "\n".join(rejected))
    return "\n\n".join(blocks)


# ================= 资产 =================

async def create_asset(session_id: str, a: dict) -> tuple[str, bool]:
    """在会话中创建资产，返回 (资产 id, 是否新建)。

    幂等规则：同一 session + 同一 source_inspiration_id（非空）+ 同一 benchmark_field
    + 同一 asset_type 已存在时不再插入，返回已有资产 id 与 created=False——
    防止作者反复「加入融合工作台」同一批资产导致素材池重复污染。
    手动录入（source_inspiration_id 为空）不参与幂等，允许重复添加。
    """
    dup = None
    if a.get("source_inspiration_id"):
        db0 = await _connect()
        try:
            row = await (await db0.execute(
                """SELECT id FROM fusion_assets
                   WHERE session_id = ? AND source_inspiration_id = ?
                     AND COALESCE(benchmark_field, '') = COALESCE(?, '')
                     AND asset_type = ?""",
                (session_id, a.get("source_inspiration_id"),
                 a.get("benchmark_field") or "", a.get("asset_type") or "other"),
            )).fetchone()
            dup = row["id"] if row else None
        finally:
            await db0.close()
    if dup:
        return dup, False
    asset_id = _new_id("faset")
    now = _now_iso()
    db = await _connect()
    try:
        await db.execute(
            """INSERT INTO fusion_assets
               (id, session_id, source_inspiration_id, source_type, source_work_id, source_work_title,
                asset_type, title, content, source_excerpt, source_ref, benchmark_field,
                selected, modified_content, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                asset_id, session_id,
                (a.get("source_inspiration_id") or ""),
                (a.get("source_type") or "manual"),
                (a.get("source_work_id") or ""),
                (_clean_title_text(a.get("source_work_title") or "")),
                (a.get("asset_type") or "other"),
                (_clean_title_text(a.get("title") or ""))[:200],
                (a.get("content") or ""),
                (a.get("source_excerpt") or ""),
                (a.get("source_ref") or ""),
                (a.get("benchmark_field") or ""),
                1 if a.get("selected", True) else 0,
                (a.get("modified_content") or ""),
                now, now,
            ),
        )
        await db.execute(
            "UPDATE fusion_sessions SET updated_at = ?, saved_at = ? WHERE id = ?",
            (_now_iso(), _now_iso(), session_id),
        )
        await db.commit()
    finally:
        await db.close()
    return asset_id, True


async def update_asset(session_id: str, asset_id: str, patch: dict) -> dict | None:
    """局部更新资产（标题/内容/选中/改造版本等）"""
    allowed = {"title", "content", "source_excerpt", "source_ref", "benchmark_field",
               "selected", "modified_content", "asset_type", "source_work_title"}
    fields = {k: v for k, v in patch.items() if k in allowed and v is not None}
    for _tk in ("title", "source_work_title"):
        if _tk in fields:
            fields[_tk] = _clean_title_text(str(fields[_tk]))
    if not fields:
        return await get_asset(session_id, asset_id)
    assignments = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [_now_iso(), session_id, asset_id]
    db = await _connect()
    try:
        await db.execute(
            f"UPDATE fusion_assets SET {assignments}, updated_at = ? WHERE session_id = ? AND id = ?",
            values,
        )
        await db.execute(
            "UPDATE fusion_sessions SET updated_at = ?, saved_at = ? WHERE id = ?",
            (_now_iso(), _now_iso(), session_id),
        )
        await db.commit()
    finally:
        await db.close()
    return await get_asset(session_id, asset_id)


async def get_asset(session_id: str, asset_id: str) -> dict | None:
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT * FROM fusion_assets WHERE session_id = ? AND id = ?",
            (session_id, asset_id),
        )
        row = await cur.fetchone()
        if not row:
            return None
        return asset_to_dict(dict(row))
    finally:
        await db.close()


async def delete_asset(session_id: str, asset_id: str) -> bool:
    db = await _connect()
    try:
        cur = await db.execute(
            "DELETE FROM fusion_assets WHERE session_id = ? AND id = ?",
            (session_id, asset_id),
        )
        await db.execute(
            "UPDATE fusion_sessions SET updated_at = ?, saved_at = ? WHERE id = ?",
            (_now_iso(), _now_iso(), session_id),
        )
        await db.commit()
        return cur.rowcount > 0
    finally:
        await db.close()


# ================= Blueprint（融合方案生成） =================

def _build_assets_prompt_text(assets: list[dict]) -> str:
    """资产列表 → Prompt 文本（按来源分组，标注资产类型）。

    不再输出"每本书占多少"：占比由作者逐条拍板的 decisions 取代（见本文件 decisions 小节）。
    """
    groups: dict[str, list[str]] = {}
    for a in assets:
        source = a.get("source_work_title") or "未命名来源"
        items = groups.setdefault(source, [])
        asset_label = ASSET_TYPE_LABELS.get(a.get("asset_type", ""), a.get("asset_type", "其他"))
        content = effective_asset_content(a)
        if not content:
            continue
        title = a.get("title") or asset_label
        excerpt = a.get("source_excerpt") or ""
        line = f"- [{asset_label}] {title}: {content}"
        if excerpt:
            line += f"\n  （来源摘录：{excerpt[:120]}）"
        items.append(line)
    lines = []
    for source, items in groups.items():
        if not items:
            continue
        lines.append(f"《{source}》：")
        lines.extend(items)
    return "\n".join(lines) if lines else "（无有效资产内容）"


async def _summarize_large_assets(assets: list[dict]) -> list[dict]:
    """全本/超长资产先分段提炼再汇总，避免把整本书塞进一次提示词。

    只对总量超过 45k 字或单资产超过 12k 字的输入启用；普通资产原样返回。
    同一 source_work_title 的分段会全部纳入，每批约 30k 字，最后合成一条汇总资产。
    """
    if not assets:
        return assets
    lengths = [len(effective_asset_content(a)) for a in assets]
    if sum(lengths) <= 45000 and max(lengths or [0]) <= 12000:
        return assets

    from app.core.llm_helper import call_llm, get_default_model_from_config
    import asyncio

    active_provider, active_model, _key, _url = get_default_model_from_config()
    candidates = []
    if active_model and active_provider:
        candidates.append((active_model, active_provider))
    candidates += [
        ("nvidia/nemotron-3.5-lightning-30b-a3b", "nvidia"),
        ("agnes-2.5-flash", "agnes"),
        ("nemotron-3-nano:30b", "custom"),
    ]
    seen = set()
    candidates = [x for x in candidates if not (x in seen or seen.add(x))]

    groups: dict[str, list[dict]] = {}
    for a in assets:
        groups.setdefault(str(a.get("source_work_title") or "未命名来源"), []).append(a)

    async def summarize_batch(text: str, source: str) -> str:
        last_err = ""
        for model_id, provider in candidates:
            try:
                raw = await asyncio.wait_for(
                    call_llm(
                        messages=[
                            {"role": "system", "content": "你是网文拆书编辑。把给定原文提炼成结构化摘要，必须保留：核心设定、主要人物关系、主线剧情阶段、关键爽点/冲突、叙事节奏与文风。不要评价，不要编造，直接输出 500-900 字中文摘要。"},
                            {"role": "user", "content": f"书名/来源：《{source}》\n\n原文片段：\n{text[:30000]}"},
                        ],
                        model=model_id,
                        provider=provider,
                        temperature=0.2,
                        max_tokens=1600,
                        no_fallback=True,
                    ),
                    timeout=90,
                )
                if raw and str(raw).strip():
                    cleaned_summary, _hits = scrub_internal_handles(str(raw))
                    return cleaned_summary.strip()
                last_err = "空返回"
            except Exception as exc:
                last_err = f"{type(exc).__name__}: {exc}"
        logger.warning("[Fusion] 分段提炼失败 %s: %s", source, last_err)
        # 兜底：保留本批前 3000 字，至少不丢失该批的存在与关键开头
        return text[:3000]

    summarized: list[dict] = []
    for source, group in groups.items():
        if len(group) == 1 and len(effective_asset_content(group[0])) <= 12000:
            summarized.append(group[0])
            continue
        chunks: list[str] = []
        buf: list[str] = []
        size = 0
        for a in group:
            content = effective_asset_content(a)
            if not content:
                continue
            if buf and size + len(content) > 30000:
                chunks.append("\n\n".join(buf))
                buf, size = [], 0
            buf.append(content)
            size += len(content)
        if buf:
            chunks.append("\n\n".join(buf))
        if not chunks:
            continue
        parts = []
        for i, chunk in enumerate(chunks):
            parts.append(await summarize_batch(chunk, f"{source} 第{i + 1}批"))
        first = group[0]
        summarized.append({
            **first,
            "title": f"《{source}》全文分段提炼",
            "content": "\n\n".join(parts),
            "source_excerpt": f"已对 {len(chunks)} 个分段批次全部提炼后汇总",
            "asset_type": "overall_work",
        })
    return summarized or assets


def _fusion_model() -> tuple[str | None, str | None]:
    """统一取熔炼模型：env 优先，否则走网关当前默认模型，避免各阶段模型漂移。"""
    m = (os.getenv("FUSION_MODEL") or "").strip()
    p = (os.getenv("FUSION_PROVIDER") or "").strip()
    if m:
        return (p or None), m
    try:
        from app.core.llm_helper import get_default_model_from_config

        prov, model, _key, _url = get_default_model_from_config()
        return (prov or None), (model or None)
    except Exception as exc:
        logger.debug("[Fusion] 读取默认模型失败: %s", exc)
        return None, None


_TAG_RE = re.compile(r"<[^>]+>")
_NON_WORD_RE = re.compile(r"[^\u4e00-\u9fffA-Za-z0-9]+")


def _norm_text(value: str) -> str:
    return _NON_WORD_RE.sub("", _TAG_RE.sub("", str(value or ""))).lower()


def _ngrams(text: str, n: int = 6) -> set[str]:
    s = _norm_text(text)
    if len(s) < n:
        return {s} if s else set()
    return {s[i:i + n] for i in range(len(s) - n + 1)}


def _ngram_overlap(a: str, b: str, n: int = 6) -> float:
    """a 的 n-gram 有多大比例命中 b（0~1）——确定性相似度，不调模型。"""
    ga, gb = _ngrams(a, n), _ngrams(b, n)
    if not ga or not gb:
        return 0.0
    return round(len(ga & gb) / len(ga), 4)


def _title_bigram_sim(a: str, b: str) -> float:
    na, nb = _norm_text(a), _norm_text(b)
    if len(na) < 2 or len(nb) < 2:
        return 0.0
    ga = {na[i:i + 2] for i in range(len(na) - 1)}
    gb = {nb[i:i + 2] for i in range(len(nb) - 1)}
    return round(len(ga & gb) / max(1, len(ga | gb)), 4)


def _assets_full_text(assets: list[dict]) -> str:
    return "\n".join(effective_asset_content(a) for a in assets if effective_asset_content(a))


def _source_titles(assets: list[dict]) -> list[str]:
    return [_clean_title_text(str(a.get("source_work_title") or "").strip("《》 ")) for a in assets if a.get("source_work_title")]


def _input_homogeneity(assets: list[dict]) -> dict:
    """输入同质度：所选源书之间的 6-gram 重合（只看文本，不调模型）。"""
    by_src: dict[str, list[str]] = {}
    for a in assets:
        content = effective_asset_content(a)
        if content:
            by_src.setdefault(str(a.get("source_work_title") or "未命名来源"), []).append(content)
    merged = {k: "\n".join(v) for k, v in by_src.items()}
    names = list(merged)
    pairs: list[dict] = []
    if len(names) >= 2:
        import itertools

        for x, y in itertools.combinations(names, 2):
            sim = max(_ngram_overlap(merged[x], merged[y]), _ngram_overlap(merged[y], merged[x]))
            pairs.append({"a": x, "b": y, "similarity": sim})
    avg = round(sum(p["similarity"] for p in pairs) / len(pairs), 4) if pairs else 0.0
    level = "high" if avg >= 0.35 else ("medium" if avg >= 0.2 else "low")
    warn = ""
    if level == "high":
        warn = f"所选 {len(names)} 本源书文本高度同质（平均重合 {avg:.0%}），熔出来大概率是同类换皮；建议补 1 本跨题材源书"
    elif level == "medium":
        warn = f"所选源书有中度同质（平均重合 {avg:.0%}），注意三个方向必须换故事发动机而非换皮"
    return {"source_count": len(names), "avg_similarity": avg, "level": level, "pairs": pairs, "warning": warn}


def _detect_decision_conflicts(decisions: list[dict] | None) -> list[str]:
    """确定性冲突检测：重复议题 / 已否决议题仍出现在采纳项里。"""
    conflicts: list[str] = []
    items = [d for d in (decisions or []) if isinstance(d, dict)]
    seen: dict[str, str] = {}
    for d in items:
        topic = str(d.get("topic") or "").strip()
        chosen = str(d.get("chosen") or "").strip()
        verdict = str(d.get("verdict") or DECISION_ADOPT)
        if topic and topic in seen and seen[topic] != f"{verdict}:{chosen}":
            conflicts.append(f"议题「{topic}」被反复拍板且内容不一致（后拍覆盖先拍）")
        if topic:
            seen[topic] = f"{verdict}:{chosen}"
    rejected_topics = [str(d.get("topic") or "").strip() for d in items if str(d.get("verdict")) == DECISION_REJECT and str(d.get("topic") or "").strip()]
    adopted_chosen = "\n".join(str(d.get("chosen") or "") for d in items if str(d.get("verdict")) != DECISION_REJECT)
    for rt in rejected_topics:
        if rt and rt in adopted_chosen:
            conflicts.append(f"已否决的议题「{rt}」仍被写进采纳的机制里，请确认取舍")
    return conflicts


def _load_external_clash_books(category_terms: list[str], limit: int = 300) -> list[dict]:
    """从 crawler.db 取同分类在榜书（书名/简介/标签），作为外部撞车比对库。"""
    try:
        import sqlite3

        con = sqlite3.connect(str(CRAWLER_DB_PATH), timeout=8.0)
        con.row_factory = sqlite3.Row
        terms = [x for x in category_terms if x][:6]
        if terms:
            where = " OR ".join(["category LIKE ?"] * len(terms))
            params = [f"%{x}%" for x in terms]
            sql = (
                "SELECT name, category, tags, description FROM ranking_books "
                f"WHERE platform='fanqie' AND name IS NOT NULL AND name<>'' AND ({where}) "
                "ORDER BY CAST(heat AS INTEGER) DESC LIMIT ?"
            )
            rows = con.execute(sql, (*params, limit)).fetchall()
        else:
            rows = con.execute(
                "SELECT name, category, tags, description FROM ranking_books "
                "WHERE platform='fanqie' AND name IS NOT NULL AND name<>'' "
                "ORDER BY CAST(heat AS INTEGER) DESC LIMIT ?",
                (limit,),
            ).fetchall()
        con.close()
        from app.services.pua_mapping import clean_ranking_text as _clean

        return [
            {"name": _clean(str(r["name"] or "")), "category": _clean(str(r["category"] or "")),
             "tags": _clean(str(r["tags"] or "")), "description": _clean(str(r["description"] or ""))}
            for r in rows
        ]
    except Exception as exc:
        logger.debug("[Fusion] 读取外部撞车库失败: %s", exc)
        return []


def _deterministic_originality(
    blueprint_text: str, assets: list[dict], category_terms: list[str],
) -> dict:
    """确定性原创度：来源 n-gram 重合率 + 榜单同分类书名/简介撞车（不再只靠模型自评）。"""
    source_text = _assets_full_text(assets)
    source_overlap = _ngram_overlap(blueprint_text, source_text, 8)
    # 书名：从蓝图开头/定位里抓《...》或取故事核心前 12 字做比对
    titles = re.findall(r"《([^》]{2,30})》", blueprint_text)[:6]
    ext_books = _load_external_clash_books(category_terms)
    ext_hits: list[dict] = []
    if ext_books:
        for bk in ext_books:
            t_sim = max((_title_bigram_sim(t, bk["name"]) for t in titles), default=0.0)
            d_overlap = _ngram_overlap(blueprint_text, f"{bk['name']}{bk['description']}", 8)
            if t_sim >= 0.45 or d_overlap >= 0.06:
                ext_hits.append({
                    "book": bk["name"], "category": bk["category"],
                    "title_similarity": t_sim, "content_overlap": d_overlap,
                })
        ext_hits.sort(key=lambda x: (-(x["title_similarity"] * 2 + x["content_overlap"]), x["book"]))
    top_ext = ext_hits[:3]
    risk_score = 0.0
    if source_overlap >= 0.12:
        risk_score += 45
    elif source_overlap >= 0.06:
        risk_score += 20
    if top_ext:
        risk_score += 50 if top_ext[0]["title_similarity"] >= 0.45 else 25
        if any(h["content_overlap"] >= 0.2 for h in top_ext):
            risk_score += 25
    deterministic_score = int(max(0, min(100, round(100 - risk_score))))
    level = "high" if risk_score >= 50 else ("medium" if risk_score >= 20 else "low")
    return {
        "source_ngram_overlap": source_overlap,
        "external_clash_hits": top_ext,
        "clash_lookup_size": len(ext_books),
        "deterministic_score": deterministic_score,
        "risk_level": level,
        "basis": "8-gram 重合率 + crawler.db 同分类在榜书书名 bigram / 简介重合（确定性，不调模型）",
    }


def _structure_score_candidate(cand: dict, assets: list[dict], other_titles: list[str]) -> tuple[int, list[str]]:
    """候选方向结构分（确定性 0~99）：完备度 + 可执行度 − 与来源重合 − 书名撞车。
    铁律：不设 60 分地板——空候选就是低分，不冒充及格。"""
    notes: list[str] = []
    score = 0.0
    fields = ["title", "tagline", "genre_tags", "core_hook", "fusion_rationale", "opening_10_chapters_preview"]
    filled = sum(1 for f in fields if (cand.get(f) if not isinstance(cand.get(f), list) else cand.get(f)))
    score += filled * 10
    if len(str(cand.get("core_hook") or "")) >= 40:
        score += 4
    else:
        notes.append("核心机制过短")
    if len(str(cand.get("opening_10_chapters_preview") or "")) >= 60:
        score += 4
    else:
        notes.append("前十章预览过短")
    blob = " ".join(str(cand.get(f) or "") for f in fields)
    if re.search(r"(条件|代价|限制|触发|规则|机制)", blob):
        score += 3
    if re.search(r"第\s*[1一][-~到至]?\s*[3三]?\s*章", blob):
        score += 2
    overlap = _ngram_overlap(blob, _assets_full_text(assets), 6)
    if overlap >= 0.25:
        score -= 12
        notes.append(f"与来源文本重合 {overlap:.0%}")
    elif overlap >= 0.12:
        score -= 5
    for st in _source_titles(assets) + other_titles:
        if _title_bigram_sim(cand.get("title") or "", st) >= 0.55:
            score -= 10
            notes.append(f"书名与《{st}》撞车")
            break
    final = int(max(0, min(99, round(score))))
    return final, notes


# 融合方式/拆法：内部英文枚举绝不原样拼进 prompt（批2C），给模型人话说明
OPERATOR_PROMPT_TEXT = {
    "skin_swap": "骨肉替换：保留一本的剧情骨架，换上另一本的世界观与人物外皮（换皮不换骨）",
    "collision": "冲突对撞：让两本的核心机制互相冲突，从对撞里长出新冲突",
    "inversion": "合成反转：把常见套路反过来做，用反转当卖点",
    "cross_grafting": "交叉嫁接：把一本的体系嫁接到另一本的题材上（如修仙体系嫁进都市）",
}
TEMPLATE_PROMPT_TEXT = {
    "double_deep": "双书深拆：两本源书都拆深，再融合",
    "triple_puzzle": "三线拼图：三条线各取一块拼成新书",
    "one_deep_one_skin": "一本深拆、一本换皮：一本拆骨架，另一本只借外皮",
}


def operator_prompt_text(operator: str) -> str:
    """英文枚举→人话；未知值不原样透传英文码，退回通用说法。"""
    return OPERATOR_PROMPT_TEXT.get((operator or "").strip(), "由你按素材特点选择合适的融合方式")


def template_prompt_text(template: str) -> str:
    return TEMPLATE_PROMPT_TEXT.get((template or "").strip(), "按素材数量选择合适的拆法")


async def propose_decisions(session_id: str, assets: list[dict], need: str = "",
                          operator: str = "") -> dict:
    """AI 给出融合主张（讨论第一步）：逐条 topic + 建议 + 理由 + 备选 + 风险。

    绝不生成百分比：讨论的是「从哪本借什么、为什么借、会不会撞车」。
    失败不写库、不破坏会话，返回空主张 + ai_available=False。
    返回：{"proposals": [...], "ai_available": bool, "error": str}
    """
    from app.core.llm_helper import call_llm

    assets = await _summarize_large_assets(assets)
    assets_text = _build_assets_prompt_text(assets)
    decided_text = decisions_prompt_text(await get_decisions(session_id))

    parts = ["【已选书 / 熔卡（机制素材）】", assets_text]
    if (operator or "").strip():
        parts += ["", f"【融合方式】{operator_prompt_text(operator)}"]
    if decided_text:
        parts += ["", "【作者此前已拍板的决策（新主张不得与之矛盾）】", decided_text]
    if (need or "").strip():
        parts += ["", "【作者这次想要什么】", need.strip()[:2000]]
    parts += ["", "请给出 3~6 条融合主张，只输出 JSON 数组。"]
    user_prompt = "\n".join(parts)

    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": get_prompt(
                    "fusion_propose", FUSION_PROPOSE_PROMPT_DEFAULT,
                )},
                {"role": "user", "content": user_prompt},
            ],
            model=_fusion_model()[1],
            provider=_fusion_model()[0],
            temperature=0.8,
            max_tokens=2400,
            feature_domain="fusion_workspace",
        )
        items = _parse_json_array(raw)
        if not items:
            raise ValueError("主张生成结果不是 JSON 数组")
    except Exception as e:
        logger.error("[融合工作台] 融合主张生成失败（不写库、不破坏会话）: %s", e)
        return {"proposals": [], "ai_available": False, "error": str(e)}

    proposals: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        topic = _strip_percent(it.get("topic"))
        recommendation = _strip_percent(it.get("recommendation"))
        if not topic or not recommendation:
            continue
        raw_options = it.get("options") or []
        if not isinstance(raw_options, list):
            raw_options = []
        proposals.append({
            "topic": topic[:80],
            "recommendation": recommendation[:1200],
            "why": _strip_percent(it.get("why"))[:1200],
            "options": [o[:200] for o in (_strip_percent(x) for x in raw_options) if o][:4],
            "risk": _strip_percent(it.get("risk"))[:800],
        })
    if not proposals:
        return {"proposals": [], "ai_available": False, "error": "模型未给出可用主张"}
    return {"proposals": proposals, "ai_available": True, "error": ""}


FUSION_CANDIDATES_PROMPT_DEFAULT = """你是一位顶级网文总编与原创架构师。
用户已选定若干本对标参考作品，请你完成两项工作：
1. **自动拆书提纯**：针对每本源书，强制剥离「可借鉴的通用叙事/节奏/情绪技巧」与「必须舍弃的不可复制独有设定/人名/桥段」（严禁抄袭融梗）。
2. **孵化 3 套差异化原创融合方向**：每套给出独立原创书名、一句话钩子、综合商业潜力评分（70-98整数）、题材标签、核心机制重构、融合逻辑说明，以及前 10 章主线推进与三章钩子预览。

必须严格输出单个合法 JSON 对象（不要输出 Markdown 代码块以外的任何说明），格式如下：
{
  "deconstruction": [
    {
      "source": "源书名",
      "reusable_techniques": ["通用技巧1", "通用技巧2"],
      "avoid_elements": ["必须剥离的独有设定1", "必须剥离的桥段2"]
    }
  ],
  "candidates": [
    {
      "id": "cand-1",
      "title": "原创书名",
      "tagline": "一句话核心卖点",
      "score": 89,
      "genre_tags": ["男频", "东方玄幻", "智斗"],
      "core_hook": "重构后的核心金手指/世界规则与冲突命题",
      "fusion_rationale": "如何融合源书技巧并彻底去同质化",
      "opening_10_chapters_preview": "第1-3章黄金开篇钩子 + 第4-10章推进与首个小高潮概览"
    }
  ]
}"""


async def generate_candidates(
    session_id: str,
    assets: list[dict],
    need: str = "",
    operator: str = "",
) -> dict:
    """第一阶段：自动拆书提纯（通用技巧 vs 不可复制设定）+ 生成 3 套带评分原创融合方向。"""
    from app.core.llm_helper import call_llm

    harmony_assets = assets
    assets = await _summarize_large_assets(assets)
    assets_text = _build_assets_prompt_text(assets)
    decided_text = decisions_prompt_text(await get_decisions(session_id))
    homogeneity = _input_homogeneity(harmony_assets)
    decision_conflicts = _detect_decision_conflicts(await get_decisions(session_id))

    parts = ["【已选对标源作品 / 创作素材】", assets_text]
    if (operator or "").strip():
        parts += ["", f"【融合方式倾向】{operator_prompt_text(operator)}"]
    if decided_text:
        parts += ["", "【作者已拍板约束】", decided_text]
    if decision_conflicts:
        parts += ["", "【编辑冲突提醒（生成时必须避免把冲突项同时写进方案）】", "\n".join(f"- {c}" for c in decision_conflicts)]
    if homogeneity.get("warning"):
        parts += ["", f"【输入同质度提醒】{homogeneity['warning']}"]
    if (need or "").strip():
        parts += ["", "【作者补充诉求】", need.strip()[:2000]]
    parts += ["", "请完成源书自动拆解提纯，并给出 3 套高区分度、带商业潜力评分的原创融合方向 JSON。"]
    user_prompt = "\n".join(parts)

    gen_provider, gen_model = _fusion_model()
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": get_prompt("fusion_candidates", FUSION_CANDIDATES_PROMPT_DEFAULT)},
                {"role": "user", "content": user_prompt},
            ],
            model=gen_model,
            provider=gen_provider,
            temperature=0.85,
            max_tokens=3200,
            feature_domain="fusion_workspace",
        )
        parsed = _parse_json(raw)
        if not isinstance(parsed, dict):
            raise ValueError("候选方向生成结果不是 JSON 对象")
    except Exception as e:
        logger.error("[融合工作台] 自动拆解与候选方向生成失败: %s", e)
        return {
            "deconstruction": [], "candidates": [], "ai_available": False, "error": str(e),
            "input_homogeneity": homogeneity, "decision_conflicts": decision_conflicts,
        }

    raw_decon = parsed.get("deconstruction") or []
    deconstruction: list[dict] = []
    if isinstance(raw_decon, list):
        for item in raw_decon:
            if not isinstance(item, dict):
                continue
            src = str(item.get("source") or "").strip()
            if not src:
                continue
            reusable = [str(x).strip()[:160] for x in (item.get("reusable_techniques") or []) if str(x).strip()][:6]
            avoid = [str(x).strip()[:160] for x in (item.get("avoid_elements") or []) if str(x).strip()][:6]
            deconstruction.append({
                "source": src[:80],
                "reusable_techniques": reusable,
                "avoid_elements": avoid,
            })

    raw_cands = parsed.get("candidates") or []
    candidates: list[dict] = []
    if isinstance(raw_cands, list):
        for idx, item in enumerate(raw_cands[:5]):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            try:
                model_self_score = max(0, min(100, int(item.get("score") or 0)))
            except (TypeError, ValueError):
                model_self_score = 0
            tags = [str(t).strip()[:20] for t in (item.get("genre_tags") or []) if str(t).strip()][:6]
            candidates.append({
                "id": str(item.get("id") or f"cand-{idx + 1}"),
                "title": title[:60],
                "tagline": str(item.get("tagline") or "").strip()[:200],
                "score": 0,
                "model_self_score": model_self_score,
                "score_notes": [],
                "genre_tags": tags,
                "core_hook": str(item.get("core_hook") or "").strip()[:600],
                "fusion_rationale": str(item.get("fusion_rationale") or "").strip()[:600],
                "opening_10_chapters_preview": str(item.get("opening_10_chapters_preview") or "").strip()[:800],
            })

    if not candidates:
        return {
            "deconstruction": deconstruction, "candidates": [], "ai_available": False,
            "error": "模型未生成有效候选方向",
            "input_homogeneity": homogeneity, "decision_conflicts": decision_conflicts,
        }

    # 结构分（确定性）排序：不再信模型自报的 60~99
    titles = [c["title"] for c in candidates]
    for idx, c in enumerate(candidates):
        others = [x for j, x in enumerate(titles) if j != idx]
        sc, notes = _structure_score_candidate(c, assets, others)
        c["score"] = sc
        c["score_notes"] = notes
        c["score_basis"] = "structure_score=完备度+可执行度−来源重合−书名撞车（确定性）；model_self_score 仅供参考"
    candidates.sort(key=lambda c: (c["score"], c.get("model_self_score") or 0), reverse=True)
    return {
        "deconstruction": deconstruction,
        "candidates": candidates,
        "ai_available": True,
        "error": "",
        "input_homogeneity": homogeneity,
        "decision_conflicts": decision_conflicts,
        "generation_model": gen_model or "",
    }


async def generate_blueprint(session_id: str, assets: list[dict], recipe: dict,
                           should_abort: Callable[[], Awaitable[bool]] | None = None) -> dict:
    """生成融合方案（Blueprint 草稿）。

    输入：assets（选中资产）+ recipe{operator, prompt, template, decisions}
    LLM 失败：返回 fallback 草稿（字段留空或极简占位），绝不破坏 session / 资产 / 作者内容。
    should_abort：客户端断开探针（流式路由传 request.is_disconnected）。为真时**不调用模型、
    不写库**，返回 {aborted: True}——断开的请求不能留下半成品方案。
    返回：{blueprint: {...}, ai_available: bool, error: str, aborted: bool}
    """
    from app.core.llm_helper import call_llm

    async def _aborted() -> bool:
        return bool(should_abort is not None and await should_abort())

    if await _aborted():
        return {"blueprint": None, "ai_available": True, "error": "", "aborted": True}

    operator = recipe.get("operator") or "skin_swap"
    custom_prompt = (recipe.get("prompt") or "").strip()
    template = (recipe.get("template") or "double_deep").strip()
    # 拍板记录是生成硬约束：请求体优先（作者刚拍的），否则取会话当前真值。
    decisions = recipe.get("decisions") or await get_decisions(session_id)
    decisions_text = decisions_prompt_text(decisions)

    raw_assets = list(assets)
    assets = await _summarize_large_assets(assets)
    summarized_mode = [a.get("id") for a in assets] != [a.get("id") for a in raw_assets]
    full_chars = sum(len(effective_asset_content(a)) for a in raw_assets)
    assets_text = _build_assets_prompt_text(assets)
    homogeneity = _input_homogeneity(raw_assets)
    decision_conflicts = _detect_decision_conflicts(decisions)
    recipe_text = f"融合方式：{operator_prompt_text(operator)}\n拆法：{template_prompt_text(template)}"
    if custom_prompt:
        recipe_text += f"\n作者诉求：{custom_prompt}"

    user_prompt = (
        "【创作素材】\n"
        f"{assets_text}\n\n"
        "【融合配方】\n"
        f"{recipe_text}\n\n"
    )
    if decisions_text:
        user_prompt += (
            "【作者逐条拍板的融合决策（这是本次生成的硬约束，优先于任何通用套路）】\n"
            f"{decisions_text}\n\n"
        )
    if decision_conflicts:
        user_prompt += (
            "【编辑冲突提醒（必须在 writing_rules 点明取舍，不得把冲突项同时写死）】\n"
            + "\n".join(f"- {c}" for c in decision_conflicts) + "\n\n"
        )
    if homogeneity.get("warning"):
        user_prompt += f"【输入同质度提醒】{homogeneity['warning']}\n\n"
    user_prompt += "请基于以上资产机制与作者决策，生成融合创作方案 JSON。"

    ai_available = True
    error = ""
    model = _fusion_model()[1] or ""
    provider = _fusion_model()[0] or ""
    system_prompt = get_prompt(
        "fusion_write",
        get_prompt("fusion_blueprint", FUSION_BLUEPRINT_PROMPT_DEFAULT),
    )
    parsed = None
    raw = ""
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            model=model or None,
            provider=provider or None,
            temperature=0.85,
            max_tokens=6000,
            feature_domain="fusion_workspace",
        )
        parsed = _parse_json(raw)
        if not isinstance(parsed, dict):
            raise ValueError("生成结果不是 JSON 对象")
    except Exception as e:
        logger.warning("[融合工作台] Blueprint 首次生成/解析失败，尝试低温 JSON 修复: %s", e)
        error = str(e)
        parsed = None

    # 解析失败时的唯一一次兜底：低温把已有草稿整理为合法 JSON（不重新创作）
    if parsed is None and (raw or "").strip():
        try:
            repaired_raw = await call_llm(
                messages=[
                    {"role": "system", "content": (
                        "你是严格 JSON 结构整理器。把用户给出的融合方案草稿无损整理为合法 JSON 对象，"
                        "字段为：positioning/target_reader/selling_points/story_core/worldview/characters/"
                        "main_conflict/plot_framework/opening_hook/pleasure_mechanism/rhythm/"
                        "commercial_strategy/writing_rules/brainhole_20（20 项字符串数组）。"
                        "保留原有内容不删改，只输出纯 JSON。"
                    )},
                    {"role": "user", "content": str(raw)[:12000]},
                ],
                model=model or None,
                provider=provider or None,
                temperature=0.2,
                max_tokens=6000,
                feature_domain="fusion_workspace",
            )
            parsed = _parse_json(repaired_raw)
        except Exception as repair_exc:
            logger.warning("[融合工作台] Blueprint JSON 修复也失败: %s", repair_exc)

    if not isinstance(parsed, dict):
        ai_available = False
        parsed = None
    else:
        # 关键字段校验：空方案/占位方案不落库（以前会把 13 个空字段的蓝图写进 DB）
        key_filled = sum(1 for f in ("positioning", "story_core", "worldview", "characters", "plot_framework", "opening_hook") if str(parsed.get(f) or "").strip())
        if key_filled < 3 or not str(parsed.get("story_core") or "").strip():
            logger.warning("[融合工作台] Blueprint 关键字段缺失（%d/6），不落库", key_filled)
            ai_available = False
            error = error or "模型返回的方案缺少关键字段（空方案不落库）"
            parsed = None

    if parsed is None:
        return {"blueprint": None, "ai_available": ai_available, "error": error, "aborted": False}

    # 组装 Blueprint（AI 字段或空串 fallback；严禁 str(list) 泄漏 ['...'] 原始 Python 语法）
    def _format_blueprint_field(val) -> str:
        if val is None:
            return ""
        if isinstance(val, str):
            return val.strip()
        if isinstance(val, list):
            lines: list[str] = []
            for item in val:
                if isinstance(item, dict):
                    parts = [f"{k}：{v}" for k, v in item.items() if v not in (None, "")]
                    if parts:
                        lines.append("· " + "；".join(parts))
                else:
                    s = str(item).strip()
                    if s:
                        lines.append(s if s.startswith(("·", "-", "•", "1.", "2.", "3.")) else f"· {s}")
            return "\n".join(lines)
        if isinstance(val, dict):
            return "\n".join(f"{k}：{v}" for k, v in val.items() if v not in (None, ""))
        return str(val).strip()

    blueprint_fields = {}
    for f in BLUEPRINT_FIELDS:
        blueprint_fields[f] = _format_blueprint_field(parsed.get(f))
    brainhole_20 = parsed.get("brainhole_20") if isinstance(parsed.get("brainhole_20"), list) else []
    brainhole_20 = [str(x).strip()[:600] for x in brainhole_20 if str(x).strip()][:20]

    # 来源血缘：记录每个资产参与情况（即使 AI 失败也保留资产快照）
    source_assets = []
    trace_sources = []
    for a in raw_assets:
        eff = effective_asset_content(a)
        if not eff:
            continue
        src_title = a.get("source_work_title") or ""
        source_assets.append({
            "asset_id": a.get("id") or "",
            "asset_type": a.get("asset_type", "other"),
            "asset_type_label": ASSET_TYPE_LABELS.get(a.get("asset_type", ""), "其他"),
            "title": a.get("title") or "",
            "content": eff[:2000],
            "source_work_title": src_title,
            "source_type": a.get("source_type") or "",
        })
        src_label = a.get("source_work_title") or "手动"
        trace_sources.append(src_label)
    traceability = {
        "source_assets_count": len(source_assets),
        "sources": sorted(set(trace_sources)),
        "template": template,
        # 血缘里记下"这次是照哪些拍板决策写的"：版本快照据此把 decisions 一并回滚
        "decisions": decisions,
        "decision_conflicts": decision_conflicts,
        "input_homogeneity": {k: v for k, v in homogeneity.items() if k != "pairs"},
        "read_mode": {
            "summarized": bool(summarized_mode),
            "source_full_chars": full_chars,
            "note": "summarized=true 表示原文超预算后被 LLM 摘要（有损），细节结论需回原文核对",
        },
        "generation": {"model": model, "provider": provider, "temperature": 0.85},
        "brainhole_20": brainhole_20,
        "brainhole_20_count": len(brainhole_20),
        "generated_at": _now_iso(),
        "note": "本方案为资产机制的原创化重组建议；机制选择来自作者逐条拍板的决策。",
    }

    # 长调用（可能 1~5 分钟）期间客户端可能已经断开：落库前再探一次，
    # 断开就返回 aborted，绝不写半成品方案。
    if await _aborted():
        logger.info("[融合工作台] 客户端已断开，跳过方案落库（session=%s）", session_id)
        return {"blueprint": None, "ai_available": ai_available, "error": error, "aborted": True}

    # 写入 fusion_blueprints
    blueprint_id = _new_id("fbp")
    now = _now_iso()
    db = await _connect()
    try:
        await db.execute(
            """INSERT INTO fusion_blueprints
               (id, session_id, version, status, positioning, target_reader, selling_points, story_core,
                worldview, characters, main_conflict, plot_framework, opening_hook, pleasure_mechanism,
                rhythm, commercial_strategy, writing_rules, source_assets, traceability, legacy_seed_json,
                created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                blueprint_id, session_id, "", BP_DRAFT,
                blueprint_fields["positioning"], blueprint_fields["target_reader"],
                blueprint_fields["selling_points"], blueprint_fields["story_core"],
                blueprint_fields["worldview"], blueprint_fields["characters"],
                blueprint_fields["main_conflict"], blueprint_fields["plot_framework"],
                blueprint_fields["opening_hook"], blueprint_fields["pleasure_mechanism"],
                blueprint_fields["rhythm"], blueprint_fields["commercial_strategy"],
                blueprint_fields["writing_rules"],
                json.dumps(source_assets, ensure_ascii=False),
                json.dumps(traceability, ensure_ascii=False),
                json.dumps({}, ensure_ascii=False),
                now, now,
            ),
        )
        await db.commit()
    finally:
        await db.close()

    return {
        "blueprint": await get_blueprint(session_id, blueprint_id),
        "ai_available": ai_available,
        "error": error,
        "aborted": False,
    }


async def get_blueprint(session_id: str, blueprint_id: str) -> dict | None:
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT * FROM fusion_blueprints WHERE session_id = ? AND id = ?",
            (session_id, blueprint_id),
        )
        row = await cur.fetchone()
        if not row:
            return None
        return _blueprint_row_to_dict(row)
    finally:
        await db.close()


def _blueprint_row_to_dict(row) -> dict:
    def _j(s: str):
        try:
            return json.loads(s) if s else {}
        except Exception:
            return {}
    return {
        "id": row["id"],
        "session_id": row["session_id"],
        "version": row["version"] or "",
        "status": row["status"] or BP_DRAFT,
        "positioning": row["positioning"] or "",
        "target_reader": row["target_reader"] or "",
        "selling_points": row["selling_points"] or "",
        "story_core": row["story_core"] or "",
        "worldview": row["worldview"] or "",
        "characters": row["characters"] or "",
        "main_conflict": row["main_conflict"] or "",
        "plot_framework": row["plot_framework"] or "",
        "opening_hook": row["opening_hook"] or "",
        "pleasure_mechanism": row["pleasure_mechanism"] or "",
        "rhythm": row["rhythm"] or "",
        "commercial_strategy": row["commercial_strategy"] or "",
        "writing_rules": row["writing_rules"] or "",
        "source_assets": _j(row["source_assets"]),
        "traceability": _j(row["traceability"]),
        "originality_report": _j(row["originality_report"]),
        "legacy_seed_json": _j(row["legacy_seed_json"]),
        "created_at": row["created_at"] or "",
        "updated_at": row["updated_at"] or "",
    }


async def list_blueprints(session_id: str) -> list[dict]:
    """列出会话全部方案（版本升序）"""
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT * FROM fusion_blueprints WHERE session_id = ? ORDER BY created_at ASC, id ASC",
            (session_id,),
        )
        rows = await cur.fetchall()
        return [_blueprint_row_to_dict(r) for r in rows]
    finally:
        await db.close()


def confirmed_modules_of(bp: dict) -> list[str]:
    trace = bp.get("traceability") or {}
    raw = trace.get("confirmed_modules") or []
    return [str(x) for x in raw if str(x) in BLUEPRINT_FIELDS]


def unconfirmed_modules(bp: dict) -> list[str]:
    """有内容但作者还没逐模块采用的模块（整体确认采用的门禁判据）。"""
    confirmed = set(confirmed_modules_of(bp))
    return [f for f in BLUEPRINT_FIELDS
            if str(bp.get(f) or "").strip() and f not in confirmed]


async def update_blueprint(session_id: str, blueprint_id: str, patch: dict) -> dict | None:
    """作者手动编辑方案字段 / 确认采用（status → adopted）。

    confirmed_modules（逐模块采用清单）落 traceability JSON，不新增列；
    编辑/丢弃某模块时前端同步把它移出清单，确认态不冒充新内容。
    """
    allowed = set(BLUEPRINT_FIELDS) | {"status"}
    fields = {k: v for k, v in patch.items() if k in allowed and v is not None}
    for _tk in ("title", "source_work_title"):
        if _tk in fields:
            fields[_tk] = _clean_title_text(str(fields[_tk]))
    if patch.get("confirmed_modules") is not None:
        bp = await get_blueprint(session_id, blueprint_id)
        if not bp:
            return None
        trace = dict(bp.get("traceability") or {})
        trace["confirmed_modules"] = [
            str(x) for x in patch["confirmed_modules"] if str(x) in BLUEPRINT_FIELDS
        ]
        fields["traceability"] = json.dumps(trace, ensure_ascii=False)
    if not fields:
        return await get_blueprint(session_id, blueprint_id)
    assignments = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [_now_iso(), session_id, blueprint_id]
    db = await _connect()
    try:
        await db.execute(
            f"UPDATE fusion_blueprints SET {assignments}, updated_at = ? WHERE session_id = ? AND id = ?",
            values,
        )
        await db.execute(
            "UPDATE fusion_sessions SET updated_at = ?, saved_at = ? WHERE id = ?",
            (_now_iso(), _now_iso(), session_id),
        )
        await db.commit()
    finally:
        await db.close()
    return await get_blueprint(session_id, blueprint_id)


# ================= 版本 =================

async def create_version(session_id: str, blueprint_id: str, version: str = "", recipe: dict | None = None) -> dict:
    """固化当前方案为版本快照（版本号自动递增：按已有版本数 + 1）"""
    bp = await get_blueprint(session_id, blueprint_id)
    if not bp:
        raise ValueError(f"方案不存在: {blueprint_id}")

    if not version:
        existing = await list_versions(session_id)
        version = f"V{len(existing) + 1}"

    # 版本快照必须能回溯"模板 + 作者逐条拍板的决策"（拍板记录是生成时的硬约束，
    # 不随版本固化就没法回滚）。adopt 路由没有 recipe 参数时从 blueprint.traceability
    # / 会话当前 decisions 反推，避免 fusion_versions.recipe 恒为空。
    recipe = dict(recipe or {})
    if not recipe.get("decisions"):
        trace = bp.get("traceability") or {}
        recipe["decisions"] = trace.get("decisions") or await get_decisions(session_id)
    if not recipe.get("template"):
        recipe["template"] = (bp.get("traceability") or {}).get("template") or ""

    version_id = _new_id("fver")
    now = _now_iso()
    db = await _connect()
    try:
        await db.execute(
            """INSERT INTO fusion_versions
               (id, session_id, version, blueprint_id, assets_snapshot, blueprint_snapshot, recipe,
                originality_report, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                version_id, session_id, version, blueprint_id,
                json.dumps(bp.get("source_assets", []), ensure_ascii=False),
                json.dumps({k: v for k, v in bp.items() if k != "source_assets"}, ensure_ascii=False),
                json.dumps(recipe or {}, ensure_ascii=False),
                json.dumps(bp.get("originality_report", {}), ensure_ascii=False),
                now,
            ),
        )
        # 回填方案版本号 + 会话当前版本
        await db.execute(
            "UPDATE fusion_blueprints SET version = ?, updated_at = ? WHERE id = ?",
            (version, _now_iso(), blueprint_id),
        )
        await db.execute(
            "UPDATE fusion_sessions SET current_version = ?, current_blueprint_id = ?, updated_at = ?, saved_at = ? WHERE id = ?",
            (version, blueprint_id, _now_iso(), _now_iso(), session_id),
        )
        await db.commit()
    finally:
        await db.close()
    return await get_version(session_id, version_id)


async def get_version(session_id: str, version_id: str) -> dict | None:
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT * FROM fusion_versions WHERE session_id = ? AND id = ?",
            (session_id, version_id),
        )
        row = await cur.fetchone()
        if not row:
            return None
        return _version_row_to_dict(row)
    finally:
        await db.close()


def _version_row_to_dict(row) -> dict:
    def _j(s):
        try:
            return json.loads(s) if s else ([] if isinstance(s, str) and s.startswith("[") else {})
        except Exception:
            return [] if str(row["assets_snapshot"]).startswith("[") else {}
    return {
        "id": row["id"],
        "session_id": row["session_id"],
        "version": row["version"] or "",
        "blueprint_id": row["blueprint_id"] or "",
        "assets_snapshot": _j(row["assets_snapshot"]),
        "blueprint_snapshot": _j(row["blueprint_snapshot"]),
        "recipe": _j(row["recipe"]),
        "originality_report": _j(row["originality_report"]),
        "created_at": row["created_at"] or "",
    }


async def list_versions(session_id: str) -> list[dict]:
    db = await _connect()
    try:
        cur = await db.execute(
            "SELECT * FROM fusion_versions WHERE session_id = ? ORDER BY created_at ASC, id ASC",
            (session_id,),
        )
        rows = await cur.fetchall()
        return [_version_row_to_dict(r) for r in rows]
    finally:
        await db.close()


async def restore_version(session_id: str, version_id: str) -> dict | None:
    """恢复版本：把版本快照复制为新草稿方案（不覆盖旧方案，作者可继续编辑）。

    恢复 = 方案文本 + 参与资产 一起还原（不是只恢复文本）：
    1) 版本 assets_snapshot 中的资产补充回会话素材池（按 类型+标题+内容 去重，不破坏作者后续资产）；
    2) 新草稿方案写入版本快照字段（source_assets = 版本资产快照）；
    3) 会话 current_blueprint_id 切到恢复的方案（刷新后仍显示该方案）；
    4) 拍板记录随版本回滚（recipe.decisions → 会话 decisions；旧版本无此字段则清空）。
    """
    ver = await get_version(session_id, version_id)
    if not ver:
        raise ValueError(f"版本不存在: {version_id}")
    snapshot = ver.get("blueprint_snapshot") or {}
    ver_recipe = ver.get("recipe") if isinstance(ver.get("recipe"), dict) else {}
    # 旧版本无 decisions（本功能之前固化的快照）→ 兼容为 []，不报错
    ver_decisions = ver_recipe.get("decisions") if isinstance(ver_recipe.get("decisions"), list) else []
    new_id = _new_id("fbp")
    now = _now_iso()
    db = await _connect()
    try:
        # 1) 版本资产快照 → 素材池（去重补充）
        snap_assets = ver.get("assets_snapshot") or []
        if snap_assets:
            cur = await db.execute(
                "SELECT asset_type, title, content FROM fusion_assets WHERE session_id = ?",
                (session_id,),
            )
            existing = {(r[0], r[1], r[2]) for r in await cur.fetchall()}
            for a in snap_assets:
                key = (a.get("asset_type") or "other", a.get("title") or "", a.get("content") or "")
                if key in existing:
                    continue
                await db.execute(
                    """INSERT INTO fusion_assets
                       (id, session_id, source_inspiration_id, source_type, source_work_id, source_work_title,
                        asset_type, title, content, source_excerpt, source_ref, benchmark_field,
                        selected, modified_content, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        _new_id("faset"), session_id,
                        (a.get("source_inspiration_id") or ""),
                        (a.get("source_type") or "manual"),
                        (a.get("source_work_id") or ""),
                        (_clean_title_text(a.get("source_work_title") or "")),
                        key[0], (_clean_title_text(a.get("title") or ""))[:200], key[2],
                        (a.get("source_excerpt") or ""),
                        (a.get("source_ref") or ""),
                        (a.get("benchmark_field") or ""),
                        1 if a.get("selected", True) else 0,
                        (a.get("modified_content") or ""),
                        now, now,
                    ),
                )
                existing.add(key)
        # 2) 复制版本快照为新草稿方案
        await db.execute(
            """INSERT INTO fusion_blueprints
               (id, session_id, version, status, positioning, target_reader, selling_points, story_core,
                worldview, characters, main_conflict, plot_framework, opening_hook, pleasure_mechanism,
                rhythm, commercial_strategy, writing_rules, source_assets, traceability, originality_report,
                legacy_seed_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                new_id, session_id, ver.get("version", ""), BP_DRAFT,
                snapshot.get("positioning", ""), snapshot.get("target_reader", ""),
                snapshot.get("selling_points", ""), snapshot.get("story_core", ""),
                snapshot.get("worldview", ""), snapshot.get("characters", ""),
                snapshot.get("main_conflict", ""), snapshot.get("plot_framework", ""),
                snapshot.get("opening_hook", ""), snapshot.get("pleasure_mechanism", ""),
                snapshot.get("rhythm", ""), snapshot.get("commercial_strategy", ""),
                snapshot.get("writing_rules", ""),
                json.dumps(ver.get("assets_snapshot", []), ensure_ascii=False),
                json.dumps(snapshot.get("traceability", {}), ensure_ascii=False),
                json.dumps(ver.get("originality_report", {}), ensure_ascii=False),
                json.dumps(snapshot.get("legacy_seed_json", {}), ensure_ascii=False),
                now, now,
            ),
        )
        # 3) 会话切到恢复的方案，并回滚拍板记录（版本里有哪几条决策，恢复后就是哪几条）
        await db.execute(
            "UPDATE fusion_sessions SET current_blueprint_id = ?, decisions = ?, updated_at = ?, saved_at = ? WHERE id = ?",
            (new_id, json.dumps(ver_decisions, ensure_ascii=False), now, now, session_id),
        )
        await db.commit()
    finally:
        await db.close()
    return await get_blueprint(session_id, new_id)


# ================= 原创性检查 =================

async def run_originality_check(session_id: str, blueprint_id: str, source_assets: list | None = None) -> dict:
    """原创性检查（创作相似度辅助检查，非法律结论）。

    无资产时尝试用方案自带 source_assets 快照；两者皆无返回空报告。
    LLM 失败返回降级报告（不破坏方案）。
    """
    from app.core.llm_helper import call_llm

    bp = await get_blueprint(session_id, blueprint_id)
    if not bp:
        raise ValueError(f"方案不存在: {blueprint_id}")

    assets = source_assets if source_assets is not None else bp.get("source_assets", [])
    if not assets:
        return {"overall_score": None, "warning": "无来源资产快照，无法执行相似度检查"}

    blueprint_text = "\n".join(
        f"{f}: {bp.get(f, '')}" for f in BLUEPRINT_FIELDS if bp.get(f)
    )
    assets_text = _build_assets_prompt_text(
        [{"source_work_title": a.get("source_work_title", ""),
          "asset_type": a.get("asset_type", "other"),
          "title": a.get("title", ""),
          "content": a.get("content", "")} for a in assets]
    )
    user_prompt = (
        "【融合方案】\n"
        f"{blueprint_text}\n\n"
        "【来源资产】\n"
        f"{assets_text}\n\n"
        "请执行创作相似度辅助检查，输出 JSON。"
    )

    # 确定性原创度（n-gram 重合 + crawler.db 同分类在榜书撞车）：不依赖模型、不会被模型"自评高"糊弄
    det = _deterministic_originality(blueprint_text, assets, [])
    try:
        raw = await call_llm(
            messages=[
                {"role": "system", "content": get_prompt("originality_check", ORIGINALITY_CHECK_PROMPT_DEFAULT)},
                {"role": "user", "content": user_prompt},
            ],
            model=_fusion_model()[1] or None,
            provider=_fusion_model()[0] or None,
            temperature=0.2,
            max_tokens=2000,
            feature_domain="fusion_workspace",
        )
        parsed = _parse_json(raw)
        if not isinstance(parsed, dict):
            raise ValueError("原创检查输出不是 JSON 对象")
        parsed["_checked_at"] = _now_iso()
    except Exception as e:
        logger.error("[融合工作台] 原创检查失败（降级）: %s", e)
        parsed = {
            "overall_score": None,
            "warning": "AI 暂不可用，原创检查未完成（可稍后重试）",
            "_checked_at": _now_iso(),
            "error": str(e),
        }
    parsed["deterministic"] = det
    if det["risk_level"] == "high":
        parsed["structure_similarity_risk"] = "high"
        try:
            llm_score = int(parsed.get("overall_score")) if parsed.get("overall_score") is not None else 100
        except (TypeError, ValueError):
            llm_score = 100
        parsed["overall_score"] = min(llm_score, det["deterministic_score"])
        parsed["warning"] = (str(parsed.get("warning") or "") + f" 确定性检查判定高风险（来源重合 {det['source_ngram_overlap']:.0%}，外部疑似撞车：{', '.join(h['book'] for h in det['external_clash_hits'][:2]) or '无'}），已下调总分。").strip()

    # 落库到方案
    db = await _connect()
    try:
        await db.execute(
            "UPDATE fusion_blueprints SET originality_report = ?, updated_at = ? WHERE session_id = ? AND id = ?",
            (json.dumps(parsed, ensure_ascii=False), _now_iso(), session_id, blueprint_id),
        )
        await db.execute(
            "UPDATE fusion_sessions SET updated_at = ?, saved_at = ? WHERE id = ?",
            (_now_iso(), _now_iso(), session_id),
        )
        await db.commit()
    finally:
        await db.close()
    return parsed


# ================= 孵化写回 =================

async def mark_incubated(session_id: str, blueprint_id: str, project_id: str) -> dict | None:
    """标记方案已进入孵化（血缘：Blueprint ← IncubationProject）。

    孵化项目容器由前端 IndexedDB 创建（useIncubationStore），
    后端在此记录 project_id 血缘并置方案为 adopted（作者确认）。
    """
    existing = await get_blueprint(session_id, blueprint_id)
    if not existing:
        raise ValueError(f"方案不存在: {blueprint_id}")
    prev_project = str((existing.get("legacy_seed_json") or {}).get("incubation_project_id") or "")
    if prev_project and prev_project != project_id:
        # 已进入过孵化：重复点击不覆盖血缘、不再建第二个项目，
        # 把已有 project_id 回给前端直接打开（此前每次点击都新建项目）
        out = dict(existing)
        out["already_incubated"] = True
        out["incubation_project_id"] = prev_project
        return out
    bp = await update_blueprint(session_id, blueprint_id, {"status": BP_ADOPTED})
    if not bp:
        raise ValueError(f"方案不存在: {blueprint_id}")
    # 血缘写入 legacy_seed_json（避免新增列，兼容既有 schema）
    legacy = dict(bp.get("legacy_seed_json") or {})
    legacy["incubation_project_id"] = project_id
    legacy["incubated_at"] = _now_iso()
    db = await _connect()
    try:
        await db.execute(
            "UPDATE fusion_blueprints SET legacy_seed_json = ?, updated_at = ? WHERE session_id = ? AND id = ?",
            (json.dumps(legacy, ensure_ascii=False), _now_iso(), session_id, blueprint_id),
        )
        await db.execute(
            "UPDATE fusion_sessions SET status = ?, updated_at = ?, saved_at = ? WHERE id = ?",
            (SESSION_COMPLETED, _now_iso(), _now_iso(), session_id),
        )
        await db.commit()
    finally:
        await db.close()
    return await get_blueprint(session_id, blueprint_id)
