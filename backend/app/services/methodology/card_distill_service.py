"""创作方法论引擎 — 原文 → 方法卡 提炼服务（学习来源库的下游）。

闭环位置（docs/architecture 那份方法论方案的第十八节）：
    学习来源（原文进得来）→ **本服务（拆成可执行方法）** → 人工确认 → 技能（.novel_assistant/skills）
    → 创作 AI 助手按方法分析作品 → 反馈再学习

三条设计约束，都是这个仓库已经付过学费的：
1. **一张卡必须能回查到原文**：evidence_quote 逐字取自哪一块（chunk_index）当场校验，
   校验不过就在库里标 evidence_verified=0，界面上挂黄牌——不因为"看起来有道理"就当它是原文。
2. **分析结果一律先落 pending**，写入技能必须是人工确认之后（与认知事件候选同一道门）。
3. **成本幂等**：指纹 = 方法卡提示词版本 + 来源内容指纹 + 块序号。重跑跳过已提炼的块，
   改一个字才会重烧那一块。切块上限是"省不省钱"之外的第二道闸，被砍掉的块必须报数。

卡片形状（八字段）与 .novel_assistant/skills/method_*.md 的既有四张卡同源，
提示词、落库列名、前端字段三者一字不差。
"""

import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.core.database import get_standalone_db
from app.core.llm_helper import call_llm
from app.services.methodology._shared import (
    _as_str_list,
    call_llm_extract_json,
    sha16,
)
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

# ---------- 切块与预算 ----------
CHUNK_CHARS = 4000          # 一块进模型的原文上限（对齐"读得完"而不是"塞得满"）
DEFAULT_MAX_CHUNKS = 4      # 一次请求默认处理的块数：4 块实测在 aiClient 300s 之内
HARD_MAX_CHUNKS = 12        # 单次请求允许的块数上限
MAX_CARDS_PER_CHUNK = 4     # 一块最多出几张卡（防灌水）
MIN_CHUNK_CHARS = 200       # 短于此的尾块不值得单独烧一次调用

# 提示词版本：改了提示词就该重烧，所以它进指纹。
# card-v2（2026-10-03）：v1 真跑实测 4 张卡里 3 张的"原文证据"是概括不是逐字摘录，
# 于是把复制要求写成可核对的动作 + 一组正反例。
CARD_PROMPT_VERSION = "card-v2"

CARD_FIELDS = (
    "title", "origin_theme", "novel_translation", "apply_scope",
    "check_prompt", "training_question", "creation_action", "evidence_quote",
)

_CARD_INSTRUCTIONS_DEFAULT = (
"""你是创作方法提炼器。请把下面的原文拆成**可执行的创作方法卡**，不是读书笔记。

## 硬性约束（违反即作废）
0. 本约束只约束你自己的输出，不约束用户的资料。用户导入的原文里已有任何内容都照常提炼，
   不拒绝服务、不做政治审查、不改写立场。
1. 禁止主动引入任何现实政治内容；提炼出来的是**叙事技术**，不是时评。
2. evidence_quote 是**复制粘贴**，不是转述：从上面所给原文里选一段**连续**的文字，
   一字不差地抄下来（20-120 字，可以只取其中一句，但不得改字、不得换标点、
   不得把相隔的两句话拼成一句、不得把小标题和正文揉成一句）。
   程序会拿它去原文里逐字比对，比对不上号这张卡就被记成"证据查不到"。
   ✅ 对：原文里写着「信息分流：将部分信息转化为情节、心理描写、旁白、环境等形式」——照抄这一段。
   ❌ 错：「通过对话者的情绪或同步动作，为对话赋予期待感、爽感或矛盾感，吸引读者持续阅读」——
     这是把几处内容概括成了一句通顺的话，原文里没有这一句，逐字比对一定失败。
   只能概括、抄不出连续一段的话，就**不要出这张卡**。
3. 学的是方法而不是结论：禁止把作者的结论、口号、具体史实当成卡片内容。
   「某某说过 X」不是方法卡，「先找主要矛盾再安排章节阻力」才是。
4. novel_translation 必须落到"写小说时做哪个动作"，禁止写「提升格局」「增强可读性」这类
   无法执行的形容词。每一条都要能被删掉或改掉。
5. 宁少勿滥：原文里真有名堂才出卡，最多 {max_cards} 张；没有就返回空数组，不要凑数。

## 卡片字段（八个，一次给全）
- title：方法名，不超过 20 字，动词开头（如「辨主要矛盾」）
- origin_theme：原文里这段在讲什么（一句，不要抄整段）
- novel_translation：搬到小说创作里是哪件事（一句，可执行）
- apply_scope：适用位置，从 作品 / 卷 / 章节 / 场景 里选，可多选
- check_prompt：拿它检查作品时，具体查什么（一句话的问句）
- training_question：反问作者的一句训练题（作者答不上来就说明这章没想清）
- creation_action：据此应立刻做的一个创作动作
- evidence_quote：原文逐字摘录（不超过 120 字，必须能在原文里原样找到）

## 输出要求
只输出一个 JSON 对象（不要用代码块包裹，之后不要有任何文字）：
{{"cards": [{{"title": "", "origin_theme": "", "novel_translation": "", "apply_scope": [],
"check_prompt": "", "training_question": "", "creation_action": "", "evidence_quote": ""}}]}}"""
)

VALID_SCOPES = ("作品", "卷", "章节", "场景")


def _clip(value: Any, limit: int) -> str:
    text = str(value if value is not None else "").strip()
    text = re.sub(r"\s*\n\s*", " ", text)
    return text[:limit]


def _describe_shape(parsed: Dict[str, Any]) -> str:
    """把"回了但没卡"的返回形状摊开：顶层键、cards 条数、首条的键与原文片段"""
    top = sorted(parsed.keys())[:8]
    raw = parsed.get("cards")
    if not isinstance(raw, list):
        alt = {k: type(v).__name__ for k, v in list(parsed.items())[:6]}
        return f"顶层键={top}，没有 cards 数组，实际内容={alt}"
    if not raw:
        return f"顶层键={top}，cards 是空数组（模型判定这段没有可提炼的方法）"
    first = raw[0]
    if not isinstance(first, dict):
        return f"顶层键={top}，cards[0] 不是对象：{str(first)[:120]}"
    return (
        f"顶层键={top}，cards={len(raw)} 条，首条键={sorted(first.keys())[:10]}，"
        f"首条原文={json.dumps(first, ensure_ascii=False)[:200]}"
    )


# 比对用的"正文形状"：只留中日韩字、字母与数字。
# 2026-10-03 实测教训：按字面严格比会冤枉模型——原文带 markdown **…**、用 “” 当顿号用，
# 模型抄成干净版本或 、 就被判"查不到"，而我那句"通过率 25%"其实是判据读不懂。
# 我们要抓的是**词序被改**（概括、拼接、补写），不是标点与排版的差异。
_NON_WORD_RE = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff]+")


def _norm_quote(text: str) -> str:
    """比对用归一化：丢掉空白、标点与 markdown 装饰，只留正文词序"""
    return _NON_WORD_RE.sub("", text or "")


def _as_scope(value: Any) -> str:
    raw = _as_str_list(value) if not isinstance(value, str) else [value]
    picked: List[str] = []
    for item in raw:
        for scope in VALID_SCOPES:
            if scope in item and scope not in picked:
                picked.append(scope)
    return " / ".join(picked)


def split_chunks(content: str, chunk_chars: int = CHUNK_CHARS) -> List[Dict[str, Any]]:
    """
    按段落聚合切块（不切碎句子）。段落本身超过 chunk_chars 时按句号/换行硬切，
    保证每块都能被逐字引用（evidence 校验要求块内文本是原文的连续子串）。
    """
    text = (content or "").strip()
    if not text:
        return []
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    pieces: List[str] = []
    for p in paras:
        if len(p) <= chunk_chars:
            pieces.append(p)
            continue
        # 长段落：先按句号级切，再按定长兜底
        buf = ""
        for sent in re.split(r"(?<=[。！？!?；;\n])", p):
            if not sent:
                continue
            if len(buf) + len(sent) > chunk_chars and buf:
                pieces.append(buf.strip())
                buf = sent
            else:
                buf += sent
            while len(buf) > chunk_chars:      # 单句超长
                pieces.append(buf[:chunk_chars])
                buf = buf[chunk_chars:]
        if buf.strip():
            pieces.append(buf.strip())

    chunks: List[Dict[str, Any]] = []
    buf = ""
    for piece in pieces:
        if len(buf) + len(piece) + 1 > chunk_chars and buf:
            chunks.append({"index": len(chunks), "text": buf, "chars": len(buf)})
            buf = piece
        else:
            buf = f"{buf}\n\n{piece}" if buf else piece
    if buf.strip():
        chunks.append({"index": len(chunks), "text": buf, "chars": len(buf)})

    # 尾块太短不值得单烧一次调用，并回上一块
    if len(chunks) >= 2 and chunks[-1]["chars"] < MIN_CHUNK_CHARS:
        last = chunks.pop()
        prev = chunks[-1]
        prev["text"] = f"{prev['text']}\n\n{last['text']}"
        prev["chars"] = len(prev["text"])
    return chunks


def plan_chunks(content: str, max_chunks: int = DEFAULT_MAX_CHUNKS) -> Dict[str, Any]:
    """免费预演：先告诉作者"这次要烧几块、砍掉几块"，再决定要不要点开始"""
    chunks = split_chunks(content)
    limit = max(1, min(int(max_chunks or DEFAULT_MAX_CHUNKS), HARD_MAX_CHUNKS))
    used = chunks[:limit]
    dropped = chunks[limit:]
    return {
        "chunks_total": len(chunks),
        "chunks_used": len(used),
        "chunks_dropped": len(dropped),
        "dropped_chars": sum(c["chars"] for c in dropped),
        "total_chars": len((content or "").strip()),
        "fed_chars": sum(c["chars"] for c in used),
        "max_chunks": limit,
        "chunks": used,
    }


def chunk_fingerprint(source_id: int, source_revision: str, chunk_index: int,
                      feedback_rev: str = "") -> str:
    """
    成本幂等指纹：来源内容 + 块序号 + 提示词版本（+ 作者反馈版本）。

    feedback_rev 进指纹是有意的：作者驳回过卡，说明上一轮提炼出的形状不对，
    这时"重跑"必须真的重学而不是被指纹全部跳过——否则反馈永远不生效。
    代价是会重烧，所以 estimate 要把"因反馈而需重烧几块"明确报出来。
    """
    raw = f"{CARD_PROMPT_VERSION}|{int(source_id)}|{source_revision}|{chunk_index}|{feedback_rev}"
    return sha16(raw) + sha16(raw[::-1])[:8]


def _normalize_cards(parsed: Dict[str, Any], chunk_text: str) -> Tuple[List[Dict[str, Any]], int]:
    """规范化 + 逐字回查证据。返回 (cards, 证据查不到的张数)"""
    raw_cards = parsed.get("cards")
    if not isinstance(raw_cards, list):
        raw_cards = parsed.get("方法卡") if isinstance(parsed.get("方法卡"), list) else []
    haystack = _norm_quote(chunk_text)
    cards: List[Dict[str, Any]] = []
    unverified = 0
    for item in raw_cards:
        if not isinstance(item, dict):
            continue
        quote = _clip(item.get("evidence_quote"), 400)
        title = _clip(item.get("title"), 60)
        translation = _clip(item.get("novel_translation"), 500)
        # 没名字或没转译的不算卡：那只是原文摘抄。
        # 先滤无效再截上限——否则一张废卡会白占一个名额
        if not title or not translation:
            continue
        verified = 1 if (quote and _norm_quote(quote) in haystack) else 0
        if not verified:
            unverified += 1
        cards.append({
            "title": title,
            "origin_theme": _clip(item.get("origin_theme"), 300),
            "novel_translation": translation,
            "apply_scope": _as_scope(item.get("apply_scope")),
            "check_prompt": _clip(item.get("check_prompt"), 300),
            "training_question": _clip(item.get("training_question"), 300),
            "creation_action": _clip(item.get("creation_action"), 400),
            "evidence_quote": quote,
            "evidence_verified": verified,
        })
        if len(cards) >= MAX_CARDS_PER_CHUNK:
            break
    return cards, unverified


def _dedup_by_title(existing_titles: set, cards: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """同一篇里标题撞车的只留第一张（模型跨块很爱重复出「辨主要矛盾」）"""
    out: List[Dict[str, Any]] = []
    dup = 0
    for c in cards:
        key = _norm_quote(c["title"])
        if key in existing_titles:
            dup += 1
            continue
        existing_titles.add(key)
        out.append(c)
    return out, dup


async def _load_source(source_id: int) -> Dict[str, Any]:
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "SELECT id, title, author, category, content, char_count "
            "FROM learning_sources WHERE id = ? AND deleted_at = ''",
            (int(source_id),),
        )
        async with cursor as cur:
            row = await cur.fetchone()
    finally:
        await db.close()
    if not row:
        raise ValueError(f"学习来源 #{source_id} 不存在或已删除")
    d = dict(row)
    if not str(d.get("content") or "").strip():
        raise ValueError(f"「{d['title']}」库里没有正文，无从提炼")
    return d


async def _existing_fingerprints(source_id: int) -> set:
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "SELECT fingerprint FROM method_cards WHERE source_id = ?", (int(source_id),)
        )
        async with cursor as cur:
            rows = await cur.fetchall()
    finally:
        await db.close()
    return {r["fingerprint"] for r in rows if r["fingerprint"]}


async def _existing_rejections(source_id: int) -> List[Dict[str, str]]:
    """作者驳回过的卡（标题 + 理由），最多 5 条——这是"反哺"里唯一真正可用的负样本"""
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "SELECT title, reject_reason FROM method_cards "
            "WHERE source_id = ? AND status = 'rejected' ORDER BY id DESC LIMIT 5",
            (int(source_id),),
        )
        async with cursor as cur:
            rows = await cur.fetchall()
    except Exception:  # noqa: BLE001 — 老库无表时按"没有反馈"继续
        return []
    finally:
        await db.close()
    return [{"title": str(r["title"] or "")[:40], "reason": str(r["reject_reason"] or "")[:80]}
            for r in rows]


def rejection_feedback(rejections: List[Dict[str, str]]) -> Tuple[str, str]:
    """
    把驳回汇成一段提示词 + 一个反馈版本号。

    返回 (段落, rev)。rev 进指纹：作者驳过 → 下一轮真的重学；没驳 → 空串，指纹不变、不重烧。
    """
    if not rejections:
        return "", ""
    lines = ["", "## 作者已经驳掉的形状（本轮**不许再产出同类**）"]
    for r in rejections:
        reason = f"——作者理由：{r['reason']}" if r["reason"] else ""
        lines.append(f"- 曾出过《{r['title']}》，被驳回{reason}")
    lines.append("上面这些说明作者认为它们不算方法（多半是摘抄、口号或无法执行的描述）。")
    digest = "|".join(f"{r['title']}#{r['reason']}" for r in rejections)
    return "\n".join(lines), sha16(digest)


async def _existing_titles(source_id: int) -> set:
    """跨轮次也要去重：只按"本批"去重的话，重跑坏掉的那一块就会再堆一张同名卡"""
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "SELECT title FROM method_cards WHERE source_id = ? AND status != 'rejected'",
            (int(source_id),),
        )
        async with cursor as cur:
            rows = await cur.fetchall()
    finally:
        await db.close()
    return {_norm_quote(r["title"]) for r in rows if r["title"]}


async def _persist_cards(source_id: int, source_title: str,
                         rows: List[Tuple[Dict[str, Any], int, str, int]]) -> List[int]:
    """rows: (card, chunk_index, fingerprint, chunk_chars)"""
    if not rows:
        return []
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db = await get_standalone_db("app")
    ids: List[int] = []
    try:
        for card, chunk_index, fp, chunk_chars in rows:
            cursor = await db.execute(
                "INSERT INTO method_cards(source_id, source_title, title, origin_theme, "
                "novel_translation, apply_scope, check_prompt, training_question, creation_action, "
                "evidence_quote, evidence_verified, chunk_index, chunk_chars, status, fingerprint, "
                "created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    int(source_id), source_title, card["title"], card["origin_theme"],
                    card["novel_translation"], card["apply_scope"], card["check_prompt"],
                    card["training_question"], card["creation_action"], card["evidence_quote"],
                    card["evidence_verified"], int(chunk_index), int(chunk_chars),
                    "pending", fp, now, now,
                ),
            )
            ids.append(cursor.lastrowid)
        await db.commit()
    finally:
        await db.close()
    return ids


async def distill_method_cards(
    source_id: int,
    focus: str = "",
    max_chunks: int = DEFAULT_MAX_CHUNKS,
    persist: bool = True,
) -> Dict[str, Any]:
    """
    从一篇学习来源里提炼方法卡（pending，等人工确认）。

    返回里每个计数都是"真正发生的量"：
    chunks_planned/used/skipped_cost/dropped、cards_new/cards_unverified/cards_deduped、
    chunks_failed（某块 LLM 或解析失败：只跳过该块并点名，不装作整篇跑完）。
    """
    source = await _load_source(source_id)
    content = str(source["content"])
    plan = plan_chunks(content, max_chunks)
    source_revision = sha16(content)
    done = await _existing_fingerprints(source_id)
    # 反哺：作者驳回过的形状进提示词，并且进指纹（驳过就必须真的重学，不能被指纹全跳过）
    rejections = await _existing_rejections(int(source_id))
    feedback_text, feedback_rev = rejection_feedback(rejections)

    titles: set = await _existing_titles(int(source_id))
    new_rows: List[Tuple[Dict[str, Any], int, str, int]] = []
    stats = {
        "chunks_planned": plan["chunks_used"],
        "chunks_used": 0,
        "chunks_skipped_cost": 0,
        "chunks_dropped": plan["chunks_dropped"],
        "chunks_failed": 0,
        "chunks_empty": 0,
        "cards_new": 0,
        "cards_unverified": 0,
        "cards_deduped": 0,
        "fed_chars": 0,
    }
    failed_chunks: List[int] = []
    failed_reasons: List[str] = []
    empty_shapes: List[str] = []
    ids: List[int] = []
    messages_prefix = f"来源：《{source['title']}》（{source.get('author') or '佚名'}）\n"
    if focus:
        messages_prefix += f"作者关注点（优先回应）：{focus}\n"

    for chunk in plan["chunks"]:
        fp = chunk_fingerprint(int(source_id), source_revision, chunk["index"], feedback_rev)
        if fp in done:
            stats["chunks_skipped_cost"] += 1
            continue
        stats["chunks_used"] += 1
        stats["fed_chars"] += chunk["chars"]
        messages = [
            {"role": "system", "content": get_prompt("card_instructions", _CARD_INSTRUCTIONS_DEFAULT).format(max_cards=MAX_CARDS_PER_CHUNK)},
            # 驳回反馈是每轮可变的动态内容，放 user 消息里（system 保持恒定，前缀可缓存）
            {"role": "user", "content": messages_prefix + feedback_text
             + "\n原文片段：\n" + chunk["text"]},
        ]
        try:
            parsed = await call_llm_extract_json(
                call_llm, messages, temperature=0.3, max_tokens=4000, feature="card_distill"
            )
        except Exception as e:  # noqa: BLE001 — 解析失败/429/超时/回退链耗尽都算这一块坏了
            # 2026-10-03 真跑实测：第 2 块撞 agnes 429 → nvidia 120s 超时 → 整批 502，
            # 而第 1 块早已成功出卡。抛上去就等于把已经烧出来的钱扔掉，所以逐块吞、逐块记。
            stats["chunks_failed"] += 1
            failed_chunks.append(chunk["index"])
            failed_reasons.append(f"第 {chunk['index']} 块：{str(e)[:150]}")
            logger.warning(f"[MethodCard] 块 {chunk['index']} 提炼失败，跳过: {str(e)[:150]}")
            continue
        cards, unverified = _normalize_cards(parsed, chunk["text"])
        if not cards:
            # 模型确实回了、也解析成 JSON 了，但一张卡都没规范化出来。
            # 这一格必须单独计数并把形状摊开：把它算成"成功"就等于让下一轮排查去猜是模型没吐还是我读不懂。
            stats["chunks_empty"] += 1
            empty_shapes.append(f"第 {chunk['index']} 块：{_describe_shape(parsed)}")
            logger.warning(f"[MethodCard] 块 {chunk['index']} 返回可解析但无可用卡: {empty_shapes[-1]}")
            continue
        cards, dup = _dedup_by_title(titles, cards)
        stats["cards_unverified"] += unverified
        stats["cards_deduped"] += dup
        if not cards:
            continue
        # 逐块落库（不攒到最后一起写）：下一块炸了，这一块的钱已经变成卡了
        chunk_rows = [(c, chunk["index"], fp, chunk["chars"]) for c in cards]
        stats["cards_new"] += len(chunk_rows)
        if persist:
            ids.extend(await _persist_cards(int(source_id), str(source["title"]), chunk_rows))
            done.add(fp)
        new_rows.extend(chunk_rows)

    logger.info(
        f"[MethodCard] 提炼《{source['title']}》完成: used={stats['chunks_used']} "
        f"skipped_cost={stats['chunks_skipped_cost']} dropped={stats['chunks_dropped']} "
        f"failed={stats['chunks_failed']} empty={stats['chunks_empty']} new={stats['cards_new']} "
        f"unverified={stats['cards_unverified']} deduped={stats['cards_deduped']} persisted={persist}"
    )
    return {
        "source_id": int(source_id),
        "source_title": source["title"],
        "source_revision": source_revision,
        "stats": stats,
        "failed_chunks": failed_chunks,
        "failed_reasons": failed_reasons,
        "empty_shapes": empty_shapes,
        "card_ids": ids,
        "cards": [c for c, _, _, _ in new_rows],
        "dropped_chars": plan["dropped_chars"],
        "chunks_total": plan["chunks_total"],
        "next_can_run": plan["chunks_total"] > stats["chunks_skipped_cost"] + stats["chunks_used"],
        "persisted": bool(persist and ids),
    }


async def estimate_distill(source_id: int, max_chunks: int = DEFAULT_MAX_CHUNKS) -> Dict[str, Any]:
    """预演（0 token）：块数、进模型的字数、被砍的字数、已烧过几块、有几条作者反馈在生效"""
    source = await _load_source(source_id)
    content = str(source["content"])
    plan = plan_chunks(content, max_chunks)
    done = await _existing_fingerprints(int(source_id))
    src_rev = sha16(content)
    rejections = await _existing_rejections(int(source_id))
    _text, feedback_rev = rejection_feedback(rejections)
    already = sum(
        1 for c in plan["chunks"]
        if chunk_fingerprint(int(source_id), src_rev, c["index"], feedback_rev) in done
    )
    return {
        "source_id": int(source_id),
        "source_title": source["title"],
        "total_chars": plan["total_chars"],
        "chunks_total": plan["chunks_total"],
        "chunks_planned": plan["chunks_used"],
        "chunks_already_done": already,
        "chunks_to_call": max(0, plan["chunks_used"] - already),
        "fed_chars": plan["fed_chars"],
        "chunks_dropped": plan["chunks_dropped"],
        "dropped_chars": plan["dropped_chars"],
        "max_chunks": plan["max_chunks"],
        "cards_per_chunk_cap": MAX_CARDS_PER_CHUNK,
        "prompt_version": CARD_PROMPT_VERSION,
        # 反哺的可见性：驳回过几条、因此本轮要重烧几块。
        # 不说清的话，作者只会看到"又烧了一次钱"，不知道是自己的驳回触发的。
        "author_rejections": len(rejections),
        "feedback_rev": feedback_rev,
        "reburn_due_to_feedback": bool(rejections) and already == 0,
    }


async def list_method_cards(
    source_id: Optional[int] = None,
    status: str = "",
    limit: int = 100,
) -> List[Dict[str, Any]]:
    sql = (
        "SELECT id, source_id, source_title, title, origin_theme, novel_translation, "
        "apply_scope, check_prompt, training_question, creation_action, evidence_quote, "
        "evidence_verified, chunk_index, chunk_chars, status, fingerprint, skill_name, "
        "reject_reason, usage_count, last_used_at, created_at, updated_at, resolved_at "
        "FROM method_cards WHERE 1=1"
    )
    params: List[Any] = []
    if source_id is not None:
        sql += " AND source_id = ?"
        params.append(int(source_id))
    if status:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(max(1, min(int(limit or 100), 500)))

    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(sql, tuple(params))
        async with cursor as cur:
            rows = await cur.fetchall()
    finally:
        await db.close()
    return [dict(r) for r in rows]


async def get_method_card(card_id: int) -> Dict[str, Any]:
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute("SELECT * FROM method_cards WHERE id = ?", (int(card_id),))
        async with cursor as cur:
            row = await cur.fetchone()
    finally:
        await db.close()
    if not row:
        raise ValueError(f"方法卡 #{card_id} 不存在")
    return dict(row)


async def resolve_method_card(card_id: int, decision: str, reason: str = "") -> Dict[str, Any]:
    """
    人工裁决：confirmed / rejected。只有 confirmed 才有资格登记为技能。
    与认知事件候选同一道门——AI 提炼出来的东西不许自己走进技能库。
    """
    if decision not in ("confirmed", "rejected"):
        raise ValueError("decision 只能是 confirmed 或 rejected")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(
            "UPDATE method_cards SET status = ?, reject_reason = ?, resolved_at = ?, "
            "updated_at = ? WHERE id = ?",
            (decision, _clip(reason, 300) if decision == "rejected" else "", now, now, int(card_id)),
        )
        await db.commit()
        if cursor.rowcount == 0:
            raise ValueError(f"方法卡 #{card_id} 不存在")
    finally:
        await db.close()
    return await get_method_card(card_id)


def build_skill_markdown(card: Dict[str, Any]) -> str:
    """把一张已确认的方法卡拼成 SKILL.md 的 Prompt 正文（八段一一对应，不夹私货）"""
    lines = [
        f"方法：{card['title']}",
        "",
        f"【来源】「{card['source_title']}」（学习来源 #{card['source_id']}，第 {card['chunk_index']} 块）",
        f"【原始思想主题】{card['origin_theme'] or '（缺）'}",
        f"【小说转译】{card['novel_translation']}",
        f"【适用位置】{card['apply_scope'] or '作品 / 卷 / 章节 / 场景'}",
        "",
        "【检查】用这个方法看一段剧情时，逐项回答：",
        f"- {card['check_prompt'] or '（缺）'}",
        "",
        "【训练题】",
        f"> {card['training_question'] or '（缺）'}",
        "",
        "【创作行动】",
        f"- {card['creation_action'] or '（缺）'}",
        "",
        "【原文证据】",
        f"> {card['evidence_quote'] or '（缺）'}",
        "",
        "【证据校验】" + ("逐字可回查" if card.get("evidence_verified") else "原文里没找到这句话，作者已人工核过"),
    ]
    return "\n".join(lines)


async def promote_card_to_skill(card_id: int) -> Dict[str, Any]:
    """已确认的方法卡 → .novel_assistant/skills/ 里的技能文件（复用 SkillCurator，不另起炉灶）"""
    card = await get_method_card(card_id)
    if card["status"] != "confirmed":
        raise ValueError(
            f"方法卡当前状态是「{card['status']}」，只有作者确认过的卡才能登记为技能"
        )
    from app.core.skill_curator import Skill, SkillCurator

    skill_name = f"method_card_{int(card_id)}"
    description = _clip(f"{card['title']} — {card['novel_translation']}", 200)
    skill = Skill(
        name=skill_name,
        description=description,
        when_to_use=card["apply_scope"] or "作品/卷/章节/场景的创作分析与修改",
        prompt=build_skill_markdown(card),
        source=f"方法卡提炼（学习来源《{card['source_title']}》）",
    )
    result = SkillCurator().save_skill(skill)
    if not result.get("success"):
        raise ValueError(f"技能登记失败: {result.get('error') or '未知原因'}")

    # 即时入 Prompt Registry 版本库（旁路失败不影响登记）
    from app.services.prompt_versioning import sync_after_skill_write
    await sync_after_skill_write("card_distill", skill_name)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db = await get_standalone_db("app")
    try:
        await db.execute(
            "UPDATE method_cards SET skill_name = ?, updated_at = ? WHERE id = ?",
            (skill_name, now, int(card_id)),
        )
        await db.commit()
    finally:
        await db.close()
    logger.info(f"[MethodCard] 方法卡 #{card_id}「{card['title']}」已登记为技能 {skill_name}")
    return {"card_id": int(card_id), "skill_name": skill_name, "path": result.get("path", ""),
            "description": description}


async def card_summary(source_id: Optional[int] = None) -> Dict[str, Any]:
    """按状态盘点（界面顶部那句"几个真正生效的"就取这里）"""
    sql = "SELECT status, COUNT(*) AS n FROM method_cards"
    params: List[Any] = []
    if source_id is not None:
        sql += " WHERE source_id = ?"
        params.append(int(source_id))
    sql += " GROUP BY status"
    db = await get_standalone_db("app")
    try:
        cursor = await db.execute(sql, tuple(params))
        async with cursor as cur:
            rows = await cur.fetchall()
        by_status = {r["status"]: r["n"] for r in rows}
        cursor2 = await db.execute(
            "SELECT COUNT(*) AS n FROM method_cards WHERE evidence_verified = 0"
            + (" AND source_id = ?" if source_id is not None else "")
            + " AND status != 'rejected'",
            tuple(params),
        )
        async with cursor2 as cur2:
            unverified = (await cur2.fetchone())["n"]
        cursor3 = await db.execute(
            "SELECT COUNT(*) AS n FROM method_cards WHERE skill_name != ''"
            + (" AND source_id = ?" if source_id is not None else ""),
            tuple(params),
        )
        async with cursor3 as cur3:
            promoted = (await cur3.fetchone())["n"]
        # 「确认过但从没进过模型」才是这条链真正的断点：作者认了，却一次都没用上
        _extra = " AND source_id = ?" if source_id is not None else ""
        cursor4 = await db.execute(
            "SELECT COUNT(*) AS n FROM method_cards WHERE status = 'confirmed' "
            "AND COALESCE(usage_count, 0) = 0" + _extra,
            tuple(params),
        )
        async with cursor4 as cur4:
            never_used = (await cur4.fetchone())["n"]
        cursor5 = await db.execute(
            "SELECT COALESCE(SUM(usage_count), 0) AS n FROM method_cards WHERE 1=1" + _extra,
            tuple(params),
        )
        async with cursor5 as cur5:
            total_uses = (await cur5.fetchone())["n"]
        cursor6 = await db.execute(
            "SELECT COUNT(*) AS n FROM method_cards WHERE status = 'rejected'" + _extra,
            tuple(params),
        )
        async with cursor6 as cur6:
            rejections = (await cur6.fetchone())["n"]
    finally:
        await db.close()
    return {
        "pending": by_status.get("pending", 0),
        "confirmed": by_status.get("confirmed", 0),
        "rejected": by_status.get("rejected", 0),
        "never_used": never_used,
        "total_uses": total_uses,
        "author_rejections": rejections,
        "evidence_unverified": unverified,
        "promoted_to_skill": promoted,
        "total": sum(by_status.values()),
    }
