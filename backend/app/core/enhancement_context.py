# -*- coding: utf-8 -*-
"""
P0-4 AI 增强策略系统：ContextBuilder（上下文按需装配，V2 扩展）。

按策略勾选的「上下文源」按需装配增强请求的上下文，而不是只拿当前选中文字：
当前章节 / 前后章节 / 人物信息 / 人物关系 / 人物当前状态 / 世界观 / 地点 / 势力 /
物品 / 规则设定 / 故事线 / 创作目标（大纲）/ 本书文风样本 / 作者锁定内容。
复用 ai.py `_build_write_context` 的取数逻辑（canonical 人物/关系/世界实体/设定/时间线/
冲突、大纲、上章结尾、段落风格画像），任一来源失败只跳过该来源（可用性优先）。

V2 §16：不新建平行 Context——数据源全部复用现有 canonical/ai 取数链路；
V2 §6：locations/factions/items 由 world_entities 按 entity_type 分桶，rules 由
world_settings.rules 非空行组成，author_style 取本书最近完整章节开头样本。

锁定内容（locked_text）为 P0 原文保护，恒注入、不可关闭。
"""
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


async def _load_chapter_meta(novel_id: str, chapter_number: int) -> Dict[str, Any]:
    """章节元信息：作品标题/卖点 + 上章结尾（衔接点）。"""
    out: Dict[str, Any] = {"novel_title": "", "selling_point": "", "prev_tail": ""}
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db()
        try:
            cursor = await db.execute(
                "SELECT title, selling_point, description FROM novels WHERE id = ?", (novel_id,))
            row = await cursor.fetchone()
            if row:
                out["novel_title"] = str(row[0] or "")
                out["selling_point"] = str(row[1] or row[2] or "")
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[EnhanceCtx] 作品信息获取失败: {e}")

    if chapter_number > 1:
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db()
            try:
                cursor = await db.execute(
                    "SELECT content FROM chapters WHERE novel_id = ? AND chapter_number = ? LIMIT 1",
                    (novel_id, chapter_number - 1))
                row = await cursor.fetchone()
                if row and row[0]:
                    out["prev_tail"] = str(row[0])[-1200:]
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[EnhanceCtx] 上一章获取失败: {e}")
    return out


async def _load_canonical_blocks(novel_id: str, chapter_number: int) -> Dict[str, str]:
    """canonical 上下文块：人物/关系/世界观/地点/势力/物品/规则/时间线/冲突（与 ai._build_write_context 同源）。

    V2 §6：世界实体按 entity_type 分桶为 locations/factions/items；
    rules 取 world_settings.rules 非空条目（规则/设定说明）；
    关系块独立产出（不再由 characters 源隐式带出）。
    """
    blocks: Dict[str, str] = {}
    try:
        from app.api.canonical import (
            _get_characters, _get_relationships, _get_world_settings,
            _get_world_entities, _get_timeline, _get_conflicts,
        )
        chars = await _get_characters(novel_id)
        rels = await _get_relationships(novel_id)
        worlds = await _get_world_settings(novel_id)
        entities = await _get_world_entities(novel_id)
        timeline = await _get_timeline(novel_id, chapter_number or None)
        conflicts = await _get_conflicts(novel_id)

        chars_text = "\n".join(
            f"{c.get('name')}{('（' + c.get('alias') + '）') if c.get('alias') else ''}"
            f"{'｜' + c.get('cognitive_state') if c.get('cognitive_state') else ''}"
            f"{'｜' + c.get('status') if c.get('status') else ''}"
            f"{'：' + str(c.get('description'))[:60] if c.get('description') else ''}"
            for c in chars[:12]
        )
        if chars_text:
            blocks["characters"] = chars_text
            blocks["current_character_state"] = "\n".join(
                f"{c.get('name')}：{c.get('cognitive_state') or c.get('status') or '状态未知'}"
                for c in chars[:12] if c.get('cognitive_state') or c.get('status')
            )
        rels_text = "\n".join(
            f"{r.get('source_name')} → {r.get('target_name')}（{r.get('relation_type')}）"
            for r in rels[:8] if r.get('source_name') and r.get('target_name')
        )
        if rels_text:
            blocks["relationships"] = rels_text

        # 世界观：world_settings + 实体总览（保持 P0-4 语义不变）
        world_text = "\n".join(
            f"{w.get('category')}/{w.get('name')}：{str(w.get('rules') or w.get('description') or '')[:80]}"
            for w in worlds[:10]
        )
        if entities:
            world_text += "\n" + "\n".join(
                f"实体：{e.get('name')}{'（' + str(e.get('description'))[:60] + '）' if e.get('description') else ''}"
                for e in entities[:5]
            )
        if world_text:
            blocks["world"] = world_text

        # V2 §6 分桶：势力 / 地点 / 物品（world_entities.entity_type）
        entity_type_map = {
            "factions": "faction",
            "locations": "location",
            "items": "artifact",
        }

        def _bucket_text(entity_type: str) -> str:
            lines = []
            for e in entities:
                if (e.get("entity_type") or "").lower() != entity_type:
                    continue
                name = e.get("name") or e.get("canonical_name")
                if not name:
                    continue
                desc = str(e.get("summary") or e.get("description") or "")[:60]
                lines.append(f"{name}{'：' + desc if desc else ''}")
            return "\n".join(lines[:10])

        for key, etype in entity_type_map.items():
            text = _bucket_text(etype)
            if text:
                blocks[key] = text

        # V2 §6：规则/设定条目（world_settings.rules 非空行）
        rules_lines = []
        for w in worlds:
            rule = str(w.get("rules") or "").strip()
            if rule:
                rules_lines.append(f"{w.get('name')}：{rule[:100]}")
        if rules_lines:
            blocks["rules"] = "\n".join(rules_lines[:10])

        timeline_text = "\n".join(
            f"{t.get('chapter') or '?'}章：{str(t.get('title') or t.get('description') or '')[:60]}"
            for t in timeline[:6]
        )
        if timeline_text:
            blocks["timeline"] = timeline_text
        conflict_text = "\n".join(
            f"{str(c.get('description') or c.get('summary') or c.get('conflict') or '')[:100]}"
            for c in conflicts[:4]
        )
        if conflict_text:
            blocks["conflicts"] = conflict_text
    except Exception as e:
        logger.warning(f"[EnhanceCtx] canonical 上下文获取失败: {e}")
    return blocks


async def _load_outline(novel_id: str) -> str:
    """当前大纲（取第一条未删除）。"""
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db()
        try:
            cursor = await db.execute(
                "SELECT content FROM outlines WHERE novel_id = ? "
                "AND (deleted_at IS NULL OR deleted_at = '') ORDER BY sort_order, created_at LIMIT 1",
                (novel_id,))
            row = await cursor.fetchone()
            if row and row[0]:
                return str(row[0])[:1500]
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[EnhanceCtx] 大纲获取失败: {e}")
    return ""


async def _load_author_style(novel_id: str) -> str:
    """本书文风样本（V2 §6 author_style）：取内容最长的章节正文开头 600 字。

    只做抽样（不整章注入）——性能与上下文长度约束；任一异常降级为空串。
    """
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db()
        try:
            cursor = await db.execute(
                "SELECT content FROM chapters WHERE novel_id = ? AND content != '' "
                "AND length(content) > 200 ORDER BY length(content) DESC LIMIT 1",
                (novel_id,))
            row = await cursor.fetchone()
            if row and row[0]:
                return str(row[0])[:600]
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[EnhanceCtx] 文风样本获取失败: {e}")
    return ""


async def build_enhancement_context(
    novel_id: str,
    chapter_number: int,
    sources: List[str],
    locked_spans: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    按 sources 按需装配增强上下文（V2 15 源）。
    返回 {novel_title, selling_point, prev_tail, chars_text, rels_text, state_text,
          world_text, locations_text, factions_text, items_text, rules_text,
          timeline_text, conflict_text, outline_text, style_sample, para_profile,
          locked_text, context_blocks}
    任一来源失败只跳过该来源；locked_text 恒注入。
    """
    ctx: Dict[str, Any] = {
        "novel_title": "", "selling_point": "", "prev_tail": "",
        "chars_text": "", "rels_text": "", "state_text": "",
        "world_text": "", "locations_text": "", "factions_text": "", "items_text": "",
        "rules_text": "", "timeline_text": "", "conflict_text": "", "outline_text": "",
        "style_sample": "", "para_profile": None, "locked_text": "", "context_blocks": {},
    }

    meta = await _load_chapter_meta(novel_id, chapter_number)
    ctx["novel_title"] = meta["novel_title"]
    ctx["selling_point"] = meta["selling_point"]

    # 1) 前后章节（上章结尾衔接）
    if "prev_chapters" in sources and meta["prev_tail"]:
        ctx["prev_tail"] = meta["prev_tail"]

    # 2) canonical 块（人物/关系/世界观/地点/势力/物品/规则/时间线/冲突）
    canonical = await _load_canonical_blocks(novel_id, chapter_number)
    if "characters" in sources:
        ctx["chars_text"] = canonical.get("characters", "")
    if "relationships" in sources:
        ctx["rels_text"] = canonical.get("relationships", "")
    if "current_character_state" in sources:
        ctx["state_text"] = canonical.get("current_character_state", "")
    if "world" in sources:
        ctx["world_text"] = canonical.get("world", "")
    if "locations" in sources:
        ctx["locations_text"] = canonical.get("locations", "")
    if "factions" in sources:
        ctx["factions_text"] = canonical.get("factions", "")
    if "items" in sources:
        ctx["items_text"] = canonical.get("items", "")
    if "rules" in sources:
        ctx["rules_text"] = canonical.get("rules", "")
    if "storyline" in sources:
        ctx["timeline_text"] = canonical.get("timeline", "")
        ctx["conflict_text"] = canonical.get("conflicts", "")

    # 3) 创作目标（大纲）——chapter_goal 与其同源，仅增强粒度区分
    if "outline_goal" in sources or "chapter_goal" in sources:
        ctx["outline_text"] = await _load_outline(novel_id)

    # 4) 本章段落风格画像（P0-3 第九门禁基线，段落软约束的数据源）
    try:
        from app.core.database import get_standalone_db
        from app.core.paragraph_engine import ParagraphStyleProfile
        db = await get_standalone_db()
        try:
            cursor = await db.execute(
                "SELECT content FROM chapters WHERE novel_id = ? AND content != '' "
                "ORDER BY chapter_number LIMIT 40",
                (novel_id,))
            rows = await cursor.fetchall()
            texts = [str(r[0]) for r in rows if r[0] and len(str(r[0])) > 200]
            profile = ParagraphStyleProfile.learn(texts)
            if profile.get("available"):
                ctx["para_profile"] = profile
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[EnhanceCtx] 段落风格画像学习失败: {e}")

    # 5) 本书文风样本（V2）
    if "author_style" in sources:
        ctx["style_sample"] = await _load_author_style(novel_id)

    # 6) 作者锁定内容（P0 原文保护 —— 恒注入，不可关闭）
    locked_lines: List[str] = []
    for span in (locked_spans or []):
        text = str(span.get("text") or "").strip()
        if text:
            locked_lines.append(text)
    ctx["locked_text"] = "\n".join(locked_lines)

    return ctx