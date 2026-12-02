# -*- coding: utf-8 -*-
"""incubation_seed - 孵化成果 → world_model.db 实体化同步器（三中心血缘 P0）

背景断链：
- from-incubation 把孵化成果写入 legacy app.db（world_settings/characters/outlines）
- 章节生成 AI 的 Layer 2 上下文只读 per-novel world_model.db
  （ContextHashFreezer → context_builder.build_context → build_graph /
   compile_narrative_facts 读 entities_index + relationships；timeline_builder 读 events_index）
- 原实现只 init_world_model_db 建骨架 → 孵化确认的世界观/人物/剧情规划不会进入 AI 上下文

本模块在 from-incubation 事务提交后调用，把孵化成果实体化写入 world_model.db：
- 角色（主角/配角/反派）→ entities_index（entity_type=character）+ entity_versions v1
  （snapshot.attributes['summary'] 是叙事事实编译器的实体摘要来源）
- 金手指 → entity_type=item
- 世界观九项 → events_index（event_type=world_setting，供时间线/上下文读取）
- 大纲八项 → events_index（event_type=plot_arc，主线骨架）

幂等：source_chapters 以 'incubation_seed' 标记本模块写入的实体/事件，
重复同步先清理再写入，避免重复调用产生孤儿实体（同一小说重复落地场景）。

同步失败不抛出：孵化创建小说主流程不受影响（降级为仅 legacy 表），
由日志记录，供后续手工补同步（世界模型 UI 仍可手动维护）。
"""
import json
import logging
import sqlite3
import uuid

logger = logging.getLogger(__name__)

# 本模块写入标记：写入 entities_index.source_chapters / events_index.source_chapters
SEED_TAG = "incubation_seed"

# entity_type 受 models.EntitySnapshot 限定：character / location / event / faction / item
ENTITY_TYPE_CHARACTER = "character"
ENTITY_TYPE_ITEM = "item"


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _connect(db_path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def _clean_previous(conn: sqlite3.Connection) -> None:
    """幂等清理：删除上次本模块写入的实体、版本、关系与事件。"""
    try:
        rows = conn.execute(
            "SELECT id FROM entities_index WHERE source_chapters LIKE ?", (f"%{SEED_TAG}%",)
        ).fetchall()
        entity_ids = [r["id"] for r in rows]
        if entity_ids:
            # source_id/target_id 两个 IN 子句各需一组占位符，参数需各传一份
            marks_src = ",".join("?" for _ in entity_ids)
            marks_tgt = ",".join("?" for _ in entity_ids)
            conn.execute(f"DELETE FROM entity_versions WHERE entity_id IN ({marks_src})", entity_ids)
            conn.execute(
                f"DELETE FROM relationships WHERE source_id IN ({marks_src}) OR target_id IN ({marks_tgt})",
                entity_ids + entity_ids,
            )
            conn.execute(f"DELETE FROM entities_index WHERE id IN ({marks_src})", entity_ids)
        conn.execute("DELETE FROM events_index WHERE source_chapters LIKE ?", (f"%{SEED_TAG}%",))
        # 新 timeline 事件（events 表）：按 metadata 标记清理
        conn.execute(
            "DELETE FROM events WHERE metadata LIKE ?", (f"%{SEED_TAG}%",)
        )
    except sqlite3.Error as e:
        logger.warning(f"[incubation_seed] 幂等清理跳过: {e}")


def _seed_entity(
    conn: sqlite3.Connection,
    entity_type: str,
    name: str,
    summary: str,
    *,
    importance: int = 3,
    aliases: str = "",
) -> str:
    """写 entities_index + entity_versions v1（snapshot.attributes['summary'] 供叙事编译）。

    id 前缀必须匹配 models.EntitySnapshot/EntityVersion 的 _ENTITY_ID_PATTERN
    （char|loc|evt|faction|item|rel|prop|mr|ver|ebr|eim|wsn|rv），否则版本链解析失败
    降级为空 attributes（叙事事实只剩实体名、丢摘要）。
    """
    prefix = {"character": "char", "item": "item"}.get(entity_type, "ent")
    entity_id = _new_id(prefix)
    conn.execute(
        """INSERT INTO entities_index
           (id, entity_type, name, aliases, branch_id, importance, status,
            approval_status, proposed_by, source_chapters, confidence)
           VALUES (?, ?, ?, ?, 'main', ?, 'active', 'approved', 'incubation_seed', ?, 1.0)""",
        (entity_id, entity_type, name, aliases, importance, SEED_TAG),
    )
    snapshot = json.dumps(
        {"name": name, "entity_type": entity_type, "attributes": {"summary": summary}},
        ensure_ascii=False,
    )
    conn.execute(
        """INSERT INTO entity_versions
           (id, entity_id, branch_id, version, snapshot, change_type, created_at)
           VALUES (?, ?, 'main', 1, ?, 'create', datetime('now'))""",
        (_new_id("ver"), entity_id, snapshot),
    )
    return entity_id


def _seed_relationship(
    conn: sqlite3.Connection,
    source_id: str,
    target_id: str,
    relation_type: str,
    strength: float = 3.0,
) -> None:
    conn.execute(
        """INSERT INTO relationships
           (id, source_id, target_id, relation_type, relation_group, classification_status,
            strength, status, branch_id, confidence, approval_status, proposed_by, created_at)
           VALUES (?, ?, ?, ?, ?, 'classified', ?, 'active', 'main', 1.0, 'approved', 'incubation_seed', datetime('now'))""",
        (_new_id("rel"), source_id, target_id, relation_type, relation_type, strength),
    )


def _seed_event(
    conn: sqlite3.Connection,
    novel_id: str,
    name: str,
    event_type: str,
    content: str,
    sort_order: float = 0.0,
    event_sequence: int = 1,
) -> None:
    """双写事件：events_index（旧前端时间线）+ events（新 timeline，AI 上下文消费）。

    timeline_builder.get_events_with_impacts 只读 events 表（按 novel_id/branch_id/
    status='active'/story_position 排序）；若只写 events_index，世界观/大纲事件
    进不了 Layer 2 上下文。metadata 以 incubation_seed 标记，供幂等清理。
    """
    evt_id = _new_id("evt")
    conn.execute(
        """INSERT INTO events_index
           (id, name, event_type, branch_id, time_label, era, sort_order, impact,
            approval_status, proposed_by, source_chapters, confidence)
           VALUES (?, ?, ?, 'main', '孵化确认', '孵化', ?, ?, 'approved', 'incubation_seed', ?, 1.0)""",
        (evt_id, name, event_type, sort_order, content, SEED_TAG),
    )
    conn.execute(
        """INSERT INTO events
           (id, novel_id, branch_id, event_type, story_position, description, status, metadata, event_sequence, created_at)
           VALUES (?, ?, 'main', ?, ?, ?, 'active', ?, ?, datetime('now'))""",
        (
            evt_id,
            novel_id,
            event_type,
            str(sort_order),
            content,
            json.dumps({"source": SEED_TAG}, ensure_ascii=False),
            event_sequence,
        ),
    )


def seed_incubation_world_model(
    db_path,
    *,
    novel_id: str,
    world_settings: list[dict],
    characters: list[dict],
    outline: list[dict],
    positioning: str = "",
    gold_finger: str = "",
) -> None:
    """把孵化确认成果写入 per-novel world_model.db。

    参数（来自 from-incubation 已落库的数据，避免重复传全量）：
    - novel_id: 小说 id（events 表外键归属，AI 上下文按它查询）
    - world_settings: [{"name": 分类名, "description": 内容}]（世界观九项）
    - characters: [{"name": 角色名, "identity": 身份, "summary": 人设内容, "importance": int}]
    - outline: [{"name": 大纲段名, "content": 内容}]（起点/冲突/目标/阶段/节点/终局）
    - positioning: 作品定位文本（卖点/故事核心/一句话/目标读者）
    - gold_finger: 金手指设计文本
    """
    try:
        conn = _connect(db_path)
        try:
            _clean_previous(conn)
            # 1) 角色实体（按列表记录每个角色的 eid 與 role，防止配角/反派文本中首个人名也是主角名时覆盖 char_ids）
            seeded_chars: list[tuple[dict, str]] = []
            for ch in characters:
                raw_name = str(ch.get("name") or "").strip()
                if not raw_name:
                    continue
                role = ch.get("role") or ""
                # 若非主角撞了已注册的角色名，加上身份后缀区分
                existing_names = {c.get("name") for c, _ in seeded_chars}
                if raw_name in existing_names and role != "protagonist":
                    raw_name = f"{raw_name}（{ch.get('identity') or role}）"
                eid = _seed_entity(
                    conn,
                    ENTITY_TYPE_CHARACTER,
                    raw_name,
                    ch.get("summary") or ch.get("identity") or "",
                    importance=int(ch.get("importance", 3)),
                    aliases=ch.get("identity", ""),
                )
                seeded_chars.append(({**ch, "name": raw_name}, eid))
            # 2) 金手指 → item 实体
            if isinstance(gold_finger, str) and gold_finger.strip():
                _seed_entity(
                    conn, ENTITY_TYPE_ITEM, "金手指设计", gold_finger.strip(), importance=8,
                )
            # 3) 角色间关系（主角为锚点；identity 含「对手/配角」标记的关系）
            protagonist_id = None
            for ch, eid in seeded_chars:
                if ch.get("role") == "protagonist":
                    protagonist_id = eid
                    break
            for ch, eid in seeded_chars:
                if eid and eid != protagonist_id and protagonist_id:
                    rel_type = "敌对" if ch.get("role") == "rival" else "关联"
                    _seed_relationship(conn, protagonist_id, eid, rel_type, strength=4.0 if rel_type == "敌对" else 3.0)
            # 4) 作品定位 + 世界观 + 大纲 → events（带递增 event_sequence）
            seq_row = conn.execute(
                "SELECT COALESCE(MAX(event_sequence), 0) FROM events WHERE novel_id = ? AND branch_id = 'main'",
                (novel_id,),
            ).fetchone()
            next_seq = int(seq_row[0] if seq_row and seq_row[0] is not None else 0) + 1
            if isinstance(positioning, str) and positioning.strip():
                _seed_event(
                    conn, novel_id, "作品定位", "world_setting",
                    positioning.strip(), sort_order=900, event_sequence=next_seq,
                )
                next_seq += 1
            for i, ws in enumerate(world_settings):
                if not ws.get("description"):
                    continue
                _seed_event(
                    conn, novel_id, ws.get("name", "世界观设定"), "world_setting",
                    ws["description"], sort_order=1000 + i, event_sequence=next_seq,
                )
                next_seq += 1
            for i, ol in enumerate(outline):
                if not ol.get("content"):
                    continue
                _seed_event(
                    conn, novel_id, ol.get("name", "大纲"), "plot_arc",
                    ol["content"], sort_order=2000 + i, event_sequence=next_seq,
                )
                next_seq += 1
            conn.commit()
            logger.info(
                f"[incubation_seed] novel world_model 同步完成: "
                f"characters={len(seeded_chars)} world_settings={len(world_settings)} outline={len(outline)}"
            )
        except sqlite3.Error as e:
            conn.rollback()
            logger.warning(f"[incubation_seed] 同步失败（不影响孵化创建主流程）: {e}")
        finally:
            conn.close()
    except Exception as e:
        logger.warning(f"[incubation_seed] 连接失败（不影响孵化创建主流程）: {e}")
