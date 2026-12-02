"""
V16.0 创作 CRUD 工具集（Creative CRUD Tools）— 29 个新工具 100% 功能打通

对标 Claude Code / Hermes / OpenClaw 全功能 Agent 设计：
  让 Agent 从"只读查询"升级为"全量读写操作"，打通软件所有核心创作功能。

== 工具清单（29 个） ==

  P0 — 核心创作 CRUD（12 个）:
    character.create / character.update / character.delete
    outline.create   / outline.update   / outline.delete
    foreshadowing.create / foreshadowing.update / foreshadowing.delete
    world_setting.create / world_setting.update / world_setting.delete

  P1 — 扩展创作操作（10 个）:
    timeline.create / timeline.update / timeline.delete
    relationship.create / relationship.update
    story.arc_check
    revision.plan
    meme.suggest / meme.accept / meme.dismiss

  P2 — 叙事工程 / 文风 / 策略（6 个）:
    narrative.yagni_check / narrative.refactor_plan
    style.analyze / style.suggest
    strategy.set_goal / strategy.update_progress

  P3 — 终端命令执行（1 个）:
    terminal

工作原理：
  所有工具直接通过 aiosqlite 操作数据库（与 creative.py API 同构），
  不走 HTTP 中转，确保 Agent 调用零延迟。
  terminal 工具走 asyncio.create_subprocess_shell，受限模式执行系统命令。
"""

import asyncio
import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

# 活跃终端进程注册表与全局引用（支持 SIGINT/终止与控制台状态投影）
_ACTIVE_TERMINAL_PROCESSES: Dict[str, Any] = {}

# 终端会话工作目录注册表（Stateful Session CWD，对标 VS Code / Claude Code）
_TERMINAL_SESSION_CWDS: Dict[str, Any] = {}

def get_terminal_session_cwd(session_id: str, default_dir: Optional[Any] = None) -> Any:
    """获取指定终端会话的当前工作目录 (CWD)"""
    from app.core.paths import REPO_ROOT
    if session_id and session_id in _TERMINAL_SESSION_CWDS:
        return _TERMINAL_SESSION_CWDS[session_id]
    from pathlib import Path
    return (Path(default_dir) if default_dir else REPO_ROOT).resolve()

def set_terminal_session_cwd(session_id: str, new_path: Any) -> None:
    """更新指定终端会话的当前工作目录 (CWD)"""
    if session_id and new_path:
        from pathlib import Path
        _TERMINAL_SESSION_CWDS[session_id] = Path(new_path).resolve()

def get_active_terminal_processes() -> Dict[str, Any]:
    """获取当前所有在后台执行的终端命令及子进程快照"""
    return {
        pid: {
            "process_session_id": pid,
            "command": info.get("command", ""),
            "started_at": info.get("started_at", ""),
            "pid": info.get("pid"),
            "workdir": info.get("workdir", ""),
        }
        for pid, info in _ACTIVE_TERMINAL_PROCESSES.items()
    }

async def terminate_terminal_process(process_session_id: str) -> bool:
    """按会话 ID 强行中止并回收正在执行的终端子进程"""
    info = _ACTIVE_TERMINAL_PROCESSES.get(process_session_id)
    if not info:
        return False
    proc = info.get("proc")
    if proc:
        try:
            import os
            if os.name == 'nt' and getattr(proc, 'pid', None):
                import subprocess
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            else:
                proc.kill()
            await asyncio.wait_for(proc.wait(), timeout=3.0)
        except Exception as e:
            logger.debug(f"[Terminal] 终止进程异常: {e}")
            try:
                proc.kill()
            except Exception as e2:
                logger.debug(f"[Terminal] 强杀兜底异常: {e2}")
    _ACTIVE_TERMINAL_PROCESSES.pop(process_session_id, None)
    return True

# 写作修改工具白名单与删除工具集合（模块级导出供运行时策略校验）
MUTATING_WRITE_TOOLS = [
    "character.create", "character.update",
    "outline.create", "outline.update",
    "foreshadowing.create", "foreshadowing.update",
    "world_setting.create", "world_setting.update",
    "timeline.create", "timeline.update",
    "relationship.create", "relationship.update",
    "meme.accept", "meme.dismiss",
    "strategy.set_goal", "strategy.update_progress",
    "file_write",
]

DELETING_TOOLS = [
    "character.delete", "outline.delete", "foreshadowing.delete",
    "world_setting.delete", "timeline.delete",
]


# ============================================================
# 数据库辅助
# ============================================================

async def _get_db():
    from app.core.database import get_standalone_db
    return await get_standalone_db()


def _now() -> str:
    return datetime.now().isoformat()


# ============================================================
# P0 — 角色 CRUD（3 个）
# ============================================================

async def character_create(
    novel_id: int,
    name: str,
    alias: str = "",
    description: str = "",
    personality: str = "",
    background: str = "",
    cognitive_state: str = "",
    stress_state: int = 50,
    **extra,
) -> dict:
    """创建角色"""
    if not alias and "role" in extra:
        alias = str(extra["role"])
    if not background and "identity" in extra:
        background = str(extra["identity"])
    db = await _get_db()
    try:
        now = _now()
        cursor = await db.execute(
            """INSERT INTO characters
               (novel_id, name, alias, description, personality, background,
                cognitive_state, stress_state, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (novel_id, name, alias, description, personality, background,
             cognitive_state, stress_state, now, now),
        )
        await db.commit()
        return {
            "id": cursor.lastrowid, "novel_id": novel_id,
            "name": name, "alias": alias,
            "description": description, "personality": personality,
            "background": background, "cognitive_state": cognitive_state,
            "stress_state": stress_state, "created_at": now,
        }
    finally:
        await db.close()


async def character_update(
    character_id: int,
    name: Optional[str] = None,
    alias: Optional[str] = None,
    description: Optional[str] = None,
    personality: Optional[str] = None,
    background: Optional[str] = None,
    cognitive_state: Optional[str] = None,
    stress_state: Optional[int] = None,
) -> dict:
    """更新角色（仅更新传入的字段）"""
    db = await _get_db()
    try:
        # V18: 查询 novel_id 和旧名称 用于缓存失效和实体传播
        cursor = await db.execute("SELECT novel_id, name FROM characters WHERE id=?", (character_id,))
        row = await cursor.fetchone()
        novel_id = row[0] if row else None
        old_name = row[1] if row else None

        updates, values = [], []
        for field, value in {
            "name": name, "alias": alias, "description": description,
            "personality": personality, "background": background,
            "cognitive_state": cognitive_state, "stress_state": stress_state,
        }.items():
            if value is not None:
                updates.append(f"{field}=?")
                values.append(value)
        if not updates:
            return {"id": character_id, "updated": False, "reason": "no_fields"}
        updates.append("updated_at=?")
        values.append(_now())
        values.append(character_id)
        await db.execute(f"UPDATE characters SET {', '.join(updates)} WHERE id=?", values)
        await db.commit()

        # 传播名称变更到 canonical 实体字典和世界实体
        new_name = name
        if new_name and old_name and new_name != old_name and novel_id:
            await db.execute(
                text("UPDATE entity_dictionary SET canonical_name = :new_name, updated_at = datetime('now') WHERE novel_id = :novel_id AND (canonical_name = :old_name OR name = :old_name)"),
                {"novel_id": novel_id, "new_name": new_name, "old_name": old_name}
            )
            await db.execute(
                text("UPDATE world_entities SET canonical_name = :new_name WHERE name = :old_name OR canonical_name = :old_name"),
                {"new_name": new_name, "old_name": old_name}
            )
            await db.commit()

        # V18: 失效设定缓存
        if novel_id:
            from app.core.context_hash_freezer import get_context_hash_freezer
            get_context_hash_freezer().invalidate(novel_id)

        return {"id": character_id, "updated": True}
    finally:
        await db.close()


async def character_delete(character_id: int) -> dict:
    """删除角色"""
    db = await _get_db()
    try:
        # V18: 查询 novel_id 和角色名称 用于缓存失效和实体传播
        cursor = await db.execute("SELECT novel_id, name FROM characters WHERE id=?", (character_id,))
        row = await cursor.fetchone()
        novel_id = row[0] if row else None
        character_name = row[1] if row else None

        await db.execute("DELETE FROM characters WHERE id=?", (character_id,))
        await db.commit()

        # 标记 entity_dictionary 中对应实体为已删除
        if character_name and novel_id:
            await db.execute(
                text("UPDATE entity_dictionary SET status = 'deleted', updated_at = datetime('now') WHERE novel_id = :novel_id AND (canonical_name = :name OR name = :name)"),
                {"novel_id": novel_id, "name": character_name}
            )
            await db.commit()

        # V18: 失效设定缓存
        if novel_id:
            from app.core.context_hash_freezer import get_context_hash_freezer
            get_context_hash_freezer().invalidate(novel_id)

        return {"deleted_id": character_id}
    finally:
        await db.close()


# ============================================================
# P0 — 大纲 CRUD（3 个）
# ============================================================

async def outline_create(
    novel_id: int,
    title: str,
    content: str = "",
    chapter_range: str = "",
    sort_order: int = 0,
) -> dict:
    """创建大纲条目"""
    db = await _get_db()
    try:
        now = _now()
        cursor = await db.execute(
            """INSERT INTO outlines
               (novel_id, title, content, chapter_range, sort_order, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (novel_id, title, content, chapter_range, sort_order, now, now),
        )
        await db.commit()
        return {
            "id": cursor.lastrowid, "novel_id": novel_id,
            "title": title, "content": content,
            "chapter_range": chapter_range, "sort_order": sort_order,
            "created_at": now,
        }
    finally:
        await db.close()


async def outline_update(
    outline_id: int,
    title: Optional[str] = None,
    content: Optional[str] = None,
    chapter_range: Optional[str] = None,
    sort_order: Optional[int] = None,
) -> dict:
    """更新大纲条目"""
    db = await _get_db()
    try:
        # V18: 查询 novel_id 用于缓存失效
        cursor = await db.execute("SELECT novel_id FROM outlines WHERE id=?", (outline_id,))
        row = await cursor.fetchone()
        novel_id = row[0] if row else None

        updates, values = [], []
        for field, value in {
            "title": title, "content": content,
            "chapter_range": chapter_range, "sort_order": sort_order,
        }.items():
            if value is not None:
                updates.append(f"{field}=?")
                values.append(value)
        if not updates:
            return {"id": outline_id, "updated": False, "reason": "no_fields"}
        updates.append("updated_at=?")
        values.append(_now())
        values.append(outline_id)
        await db.execute(f"UPDATE outlines SET {', '.join(updates)} WHERE id=?", values)
        await db.commit()

        # V18: 失效设定缓存
        if novel_id:
            from app.core.context_hash_freezer import get_context_hash_freezer
            get_context_hash_freezer().invalidate(novel_id)

        return {"id": outline_id, "updated": True}
    finally:
        await db.close()


async def outline_delete(outline_id: int) -> dict:
    """删除大纲条目"""
    db = await _get_db()
    try:
        # V18: 查询 novel_id 用于缓存失效（删除前查询）
        cursor = await db.execute("SELECT novel_id FROM outlines WHERE id=?", (outline_id,))
        row = await cursor.fetchone()
        novel_id = row[0] if row else None

        await db.execute("DELETE FROM outlines WHERE id=?", (outline_id,))
        await db.commit()

        # V18: 失效设定缓存
        if novel_id:
            from app.core.context_hash_freezer import get_context_hash_freezer
            get_context_hash_freezer().invalidate(novel_id)

        return {"deleted_id": outline_id}
    finally:
        await db.close()


# ============================================================
# P0 — 伏笔 CRUD（3 个）
# ============================================================

async def foreshadowing_create(
    novel_id: int,
    title: str,
    description: str = "",
    category: str = "plot",
    recovery_level: str = "medium",
    plant_chapter: str = "",
    resolve_chapter: str = "",
    status: str = "planted",
    priority: int = 5,
    is_truth_file: int = 0,
    importance: float = 0.5,
    is_revealed: int = 0,
    reveal_chapter: str = "",
) -> dict:
    """创建伏笔"""
    db = await _get_db()
    try:
        now = _now()
        cursor = await db.execute(
            """INSERT INTO foreshadowings
               (novel_id, title, description, category, recovery_level,
                plant_chapter, resolve_chapter, status, priority,
                is_truth_file, importance, is_revealed, reveal_chapter,
                created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (novel_id, title, description, category, recovery_level,
             plant_chapter, resolve_chapter, status, priority,
             is_truth_file, importance, is_revealed, reveal_chapter,
             now, now),
        )
        await db.commit()
        return {
            "id": cursor.lastrowid, "novel_id": novel_id,
            "title": title, "status": status,
            "plant_chapter": plant_chapter, "created_at": now,
        }
    finally:
        await db.close()


async def foreshadowing_update(
    foreshadowing_id: int,
    title: Optional[str] = None,
    description: Optional[str] = None,
    category: Optional[str] = None,
    recovery_level: Optional[str] = None,
    plant_chapter: Optional[str] = None,
    resolve_chapter: Optional[str] = None,
    status: Optional[str] = None,
    priority: Optional[int] = None,
    importance: Optional[float] = None,
    is_revealed: Optional[int] = None,
    reveal_chapter: Optional[str] = None,
) -> dict:
    """更新伏笔"""
    db = await _get_db()
    try:
        updates, values = [], []
        for field, value in {
            "title": title, "description": description, "category": category,
            "recovery_level": recovery_level, "plant_chapter": plant_chapter,
            "resolve_chapter": resolve_chapter, "status": status,
            "priority": priority, "importance": importance,
            "is_revealed": is_revealed, "reveal_chapter": reveal_chapter,
        }.items():
            if value is not None:
                updates.append(f"{field}=?")
                values.append(value)
        if not updates:
            return {"id": foreshadowing_id, "updated": False, "reason": "no_fields"}
        updates.append("updated_at=?")
        values.append(_now())
        values.append(foreshadowing_id)
        await db.execute(f"UPDATE foreshadowings SET {', '.join(updates)} WHERE id=?", values)
        await db.commit()
        return {"id": foreshadowing_id, "updated": True}
    finally:
        await db.close()


async def foreshadowing_delete(foreshadowing_id: int) -> dict:
    """删除伏笔"""
    db = await _get_db()
    try:
        await db.execute("DELETE FROM foreshadowings WHERE id=?", (foreshadowing_id,))
        await db.commit()
        return {"deleted_id": foreshadowing_id}
    finally:
        await db.close()


# ============================================================
# P0 — 世界设定 CRUD（3 个）
# ============================================================

async def world_setting_create(
    novel_id: int,
    name: str,
    category: str = "general",
    description: str = "",
    rules: str = "[]",
) -> dict:
    """创建世界观设定"""
    db = await _get_db()
    try:
        now = _now()
        cursor = await db.execute(
            """INSERT INTO world_settings
               (novel_id, category, name, description, rules, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (novel_id, category, name, description, rules, now, now),
        )
        await db.commit()
        return {
            "id": cursor.lastrowid, "novel_id": novel_id,
            "category": category, "name": name,
            "description": description, "created_at": now,
        }
    finally:
        await db.close()


async def world_setting_update(
    setting_id: int,
    category: Optional[str] = None,
    name: Optional[str] = None,
    description: Optional[str] = None,
    rules: Optional[str] = None,
) -> dict:
    """更新世界观设定"""
    db = await _get_db()
    try:
        # V18: 查询 novel_id 用于缓存失效
        cursor = await db.execute("SELECT novel_id FROM world_settings WHERE id=?", (setting_id,))
        row = await cursor.fetchone()
        novel_id = row[0] if row else None

        updates, values = [], []
        for field, value in {
            "category": category, "name": name,
            "description": description, "rules": rules,
        }.items():
            if value is not None:
                updates.append(f"{field}=?")
                values.append(value)
        if not updates:
            return {"id": setting_id, "updated": False, "reason": "no_fields"}
        updates.append("updated_at=?")
        values.append(_now())
        values.append(setting_id)
        await db.execute(f"UPDATE world_settings SET {', '.join(updates)} WHERE id=?", values)
        await db.commit()

        # V18: 失效设定缓存
        if novel_id:
            from app.core.context_hash_freezer import get_context_hash_freezer
            get_context_hash_freezer().invalidate(novel_id)

        return {"id": setting_id, "updated": True}
    finally:
        await db.close()


async def world_setting_delete(setting_id: int) -> dict:
    """删除世界观设定"""
    db = await _get_db()
    try:
        # V18: 查询 novel_id 用于缓存失效（删除前查询）
        cursor = await db.execute("SELECT novel_id FROM world_settings WHERE id=?", (setting_id,))
        row = await cursor.fetchone()
        novel_id = row[0] if row else None

        await db.execute("DELETE FROM world_settings WHERE id=?", (setting_id,))
        await db.commit()

        # V18: 失效设定缓存
        if novel_id:
            from app.core.context_hash_freezer import get_context_hash_freezer
            get_context_hash_freezer().invalidate(novel_id)

        return {"deleted_id": setting_id}
    finally:
        await db.close()


# ============================================================
# P1 — 时间线 CRUD（3 个）
# ============================================================

async def timeline_create(
    novel_id: int,
    title: str,
    description: str = "",
    time_label: str = "",
    chapter: str = "",
    event_type: str = "plot",
    caused_by: str = "",
    emotion_intensity: int = 5,
    emotion_type: str = "",
    importance: str = "normal",
) -> dict:
    """创建剧情时序事件"""
    db = await _get_db()
    try:
        now = _now()
        cursor = await db.execute(
            """INSERT INTO timeline_events
               (novel_id, title, description, time_label, chapter, event_type,
                caused_by, emotion_intensity, emotion_type, importance, sort_order,
                created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
            (novel_id, title, description, time_label, chapter, event_type,
             caused_by, emotion_intensity, emotion_type, importance, now, now),
        )
        await db.commit()
        return {
            "id": cursor.lastrowid, "novel_id": novel_id,
            "title": title, "event_type": event_type,
            "chapter": chapter, "importance": importance, "created_at": now,
        }
    finally:
        await db.close()


async def timeline_update(
    event_id: int,
    title: Optional[str] = None,
    description: Optional[str] = None,
    time_label: Optional[str] = None,
    chapter: Optional[str] = None,
    event_type: Optional[str] = None,
    sort_order: Optional[int] = None,
    emotion_intensity: Optional[int] = None,
    emotion_type: Optional[str] = None,
    importance: Optional[str] = None,
) -> dict:
    """更新剧情时序事件"""
    db = await _get_db()
    try:
        updates, values = [], []
        for field, value in {
            "title": title, "description": description, "time_label": time_label,
            "chapter": chapter, "event_type": event_type, "sort_order": sort_order,
            "emotion_intensity": emotion_intensity, "emotion_type": emotion_type,
            "importance": importance,
        }.items():
            if value is not None:
                updates.append(f"{field}=?")
                values.append(value)
        if not updates:
            return {"id": event_id, "updated": False, "reason": "no_fields"}
        updates.append("updated_at=?")
        values.append(_now())
        values.append(event_id)
        await db.execute(f"UPDATE timeline_events SET {', '.join(updates)} WHERE id=?", values)
        await db.commit()
        return {"id": event_id, "updated": True}
    finally:
        await db.close()


async def timeline_delete(event_id: int) -> dict:
    """删除剧情时序事件"""
    db = await _get_db()
    try:
        await db.execute("DELETE FROM timeline_events WHERE id=?", (event_id,))
        await db.commit()
        return {"deleted_id": event_id}
    finally:
        await db.close()


# ============================================================
# P1 — 关系管理（2 个）
# ============================================================

async def relationship_create(
    novel_id: int,
    source_character_id: int,
    target_character_id: int,
    relation_type: str,
    affinity_score: float = 0.0,
    description: str = "",
) -> dict:
    """创建角色关系（幂等：同源同目标同类型不重复创建）"""
    db = await _get_db()
    try:
        cursor = await db.execute(
            """SELECT id FROM character_relationships
               WHERE novel_id=? AND source_character_id=? AND target_character_id=?
                     AND relation_type=?""",
            (novel_id, source_character_id, target_character_id, relation_type),
        )
        existing = await cursor.fetchone()
        if existing:
            return {"id": existing[0], "created": False, "reason": "already_exists"}

        now = _now()
        cursor = await db.execute(
            """INSERT INTO character_relationships
               (novel_id, source_character_id, target_character_id,
                relation_type, affinity_score, description, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (novel_id, source_character_id, target_character_id,
             relation_type, affinity_score, description, now, now),
        )
        await db.commit()
        return {"id": cursor.lastrowid, "created": True, "created_at": now}
    finally:
        await db.close()


async def relationship_update(
    relationship_id: int,
    relation_type: Optional[str] = None,
    affinity_score: Optional[float] = None,
    description: Optional[str] = None,
) -> dict:
    """更新角色关系"""
    db = await _get_db()
    try:
        updates, values = [], []
        for field, value in {
            "relation_type": relation_type,
            "affinity_score": affinity_score,
            "description": description,
        }.items():
            if value is not None:
                updates.append(f"{field}=?")
                values.append(value)
        if not updates:
            return {"id": relationship_id, "updated": False, "reason": "no_fields"}
        updates.append("updated_at=?")
        values.append(_now())
        values.append(relationship_id)
        await db.execute(
            f"UPDATE character_relationships SET {', '.join(updates)} WHERE id=?",
            values,
        )
        await db.commit()
        return {"id": relationship_id, "updated": True}
    finally:
        await db.close()


# ============================================================
# P1 — 故事弧线检查（1 个）
# ============================================================

async def story_arc_check(
    novel_id: int,
    min_chapter: int = 1,
    max_chapter: Optional[int] = None,
    check_types: Optional[List[str]] = None,
) -> dict:
    """跨章节弧线一致性检查（物理/情绪/道具/承诺/线索）"""
    from app.core.paths import DATABASE_PATH
    from app.services.proseforge.story.arc_checker import ArcChecker

    db_path = str(DATABASE_PATH)
    checker = ArcChecker(db_path)
    result = await checker.run_full_check(
        novel_id, min_chapter, max_chapter, check_types,
    )
    return result


# ============================================================
# P1 — 修订触发（1 个）
# ============================================================

async def revision_plan(
    novel_id: int,
    chapter_no: int,
    original_text: str = "",
    revision_goal: str = "",
) -> dict:
    """生成章节修订计划（不执行，仅规划）"""
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        try:
            from app.services.proseforge.story.revision_planner import RevisionPlanner
            planner = RevisionPlanner(db)
            plan = await planner.generate_plan(
                novel_id=novel_id,
                chapter_no=chapter_no,
                original_text=original_text,
                revision_goal=revision_goal,
            )
            return plan
        except (ImportError, AttributeError):
            return {
                "novel_id": novel_id,
                "chapter_no": chapter_no,
                "revision_goal": revision_goal,
                "steps": [],
                "status": "planner_unavailable",
            }
    finally:
        await db.close()


# ============================================================
# P1 — 梗库操作（3 个）
# ============================================================

async def meme_suggest(
    genre: str = "",
    chapter_context: str = "",
    limit: int = 10,
) -> dict:
    """智能推荐热梗（基于题材匹配 + 语义相似度 + 时效性排序）"""
    from app.services.meme_recommend import meme_recommend_service

    scored = await meme_recommend_service.get_recommendations(
        genre=genre,
        chapter_context=chapter_context,
        limit=limit,
    )
    return {
        "total": len(scored),
        "memes": [
            {
                "id": m.id, "title": m.title, "heat": m.heat,
                "source": m.source, "genre_tags": m.genre_tags,
                "suitability_score": m.suitability_score,
                "usage_suggestion": m.usage_suggestion,
            }
            for m in scored
        ],
    }


async def meme_accept(meme_id: str, novel_id: str = "", chapter_id: str = "") -> dict:
    """采纳热梗（状态 -> accepted + 记录使用日志）"""
    db = await _get_db()
    try:
        cursor = await db.execute("UPDATE memes SET status='accepted' WHERE id=?", (meme_id,))
        await db.commit()
        if cursor.rowcount == 0:
            return {"success": False, "error": f"meme {meme_id} not found"}
        await db.execute(
            "INSERT INTO meme_usage_log (meme_id, action, novel_id, chapter_id, context) VALUES (?,?,?,?,?)",
            (meme_id, "accept", novel_id, chapter_id, ""),
        )
        await db.commit()
        return {"success": True, "meme_id": meme_id, "status": "accepted"}
    finally:
        await db.close()


async def meme_dismiss(meme_id: str, reason: str = "") -> dict:
    """忽略热梗（状态 -> dismissed + 记录忽略原因）"""
    db = await _get_db()
    try:
        cursor = await db.execute("UPDATE memes SET status='dismissed' WHERE id=?", (meme_id,))
        await db.commit()
        if cursor.rowcount == 0:
            return {"success": False, "error": f"meme {meme_id} not found"}
        await db.execute(
            "INSERT INTO meme_usage_log (meme_id, action, novel_id, chapter_id, context) VALUES (?,?,?,?,?)",
            (meme_id, "dismiss", "", "", reason),
        )
        await db.commit()
        return {"success": True, "meme_id": meme_id, "status": "dismissed"}
    finally:
        await db.close()


# ============================================================
# P2 — 叙事工程（2 个）
# ============================================================

async def narrative_yagni_check(
    novel_id: int,
    setting_name: str,
    setting_category: str = "other",
) -> dict:
    """YAGNI 设定剪枝检查（判断新设定是否冗余或与现有设定重复）"""
    from app.services.narrative_engine import NarrativeEngine
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        engine = NarrativeEngine(db)
        result = await engine.check_worldbuilding_yagni(
            novel_id, setting_name, setting_category,
        )
        return {
            "is_redundant": result.is_redundant,
            "redundancy_score": result.redundancy_score,
            "reason": result.reason,
            "suggestions": result.suggestions,
        }
    finally:
        await db.close()


async def narrative_refactor_plan(
    novel_id: int,
    target_chapter_no: int,
    original_event: str,
    new_event: str,
) -> dict:
    """生成剧情重构计划（分析修改影响范围 + 建议步骤）"""
    from app.services.narrative_engine import NarrativeEngine
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        engine = NarrativeEngine(db)
        try:
            result = await engine.generate_refactor_plan(
                novel_id, target_chapter_no, original_event, new_event,
            )
            return {
                "target_chapter": target_chapter_no,
                "original_event": original_event,
                "new_event": new_event,
                "plan": result,
            }
        except AttributeError:
            return {
                "target_chapter": target_chapter_no,
                "original_event": original_event,
                "new_event": new_event,
                "plan": [],
                "status": "refactor_plan_unavailable",
            }
    finally:
        await db.close()


# ============================================================
# P2 — 文风分析（2 个）
# ============================================================

async def style_analyze(
    novel_id: int,
    chapter_no: Optional[int] = None,
    sample_text: str = "",
) -> dict:
    """分析文风特征（句长、修辞密度、对话占比、节奏模式）"""
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        if not sample_text:
            if chapter_no:
                cursor = await db.execute(
                    "SELECT content FROM chapters WHERE novel_id=? AND chapter_no=? LIMIT 1",
                    (novel_id, chapter_no),
                )
            else:
                cursor = await db.execute(
                    "SELECT content FROM chapters WHERE novel_id=? ORDER BY chapter_no DESC LIMIT 1",
                    (novel_id,),
                )
            row = await cursor.fetchone()
            if not row or not row[0]:
                return {"status": "no_content", "analysis": {}}
            sample_text = row[0]

        total_chars = len(sample_text)
        sentences = [s for s in sample_text.replace("\n", "").split("。") if s.strip()]
        avg_sentence_len = total_chars / max(len(sentences), 1)

        # 对话占比
        in_quote = False
        dialogue_chars = 0
        for ch in sample_text:
            if ch == '\u201c':
                in_quote = True
            elif ch == '\u201d':
                in_quote = False
            elif in_quote:
                dialogue_chars += 1
        dialogue_ratio = dialogue_chars / max(total_chars, 1)

        paragraphs = [p.strip() for p in sample_text.split("\n") if p.strip()]

        return {
            "status": "ok",
            "analysis": {
                "total_chars": total_chars,
                "sentence_count": len(sentences),
                "avg_sentence_length": round(avg_sentence_len, 1),
                "paragraph_count": len(paragraphs),
                "dialogue_ratio": round(dialogue_ratio, 3),
            },
        }
    finally:
        await db.close()


async def style_suggest(
    novel_id: int,
    target_style: str = "",
    chapter_no: Optional[int] = None,
) -> dict:
    """基于当前文风与目标风格差异，生成改进建议"""
    current = await style_analyze(novel_id=novel_id, chapter_no=chapter_no)
    if current.get("status") != "ok":
        return {"status": "no_data", "suggestions": []}

    analysis = current["analysis"]
    suggestions = []

    if analysis["avg_sentence_length"] > 40:
        suggestions.append(
            f"平均句长偏长（{analysis['avg_sentence_length']:.0f}字），建议适当拆分长句提升阅读节奏"
        )
    if analysis["dialogue_ratio"] < 0.1:
        suggestions.append(
            f"对话占比偏低（{analysis['dialogue_ratio']:.1%}），可适当增加角色对话增强代入感"
        )
    if analysis["dialogue_ratio"] > 0.6:
        suggestions.append(
            f"对话占比偏高（{analysis['dialogue_ratio']:.1%}），建议补充环境描写和心理描写"
        )
    if analysis["paragraph_count"] < 5:
        suggestions.append("段落数偏少，建议增加段落分层提升视觉节奏")
    if target_style:
        suggestions.append(f"目标风格: {target_style} - 请结合上述指标向目标靠拢")

    return {
        "status": "ok",
        "current_analysis": analysis,
        "suggestions": suggestions,
    }


# ============================================================
# P2 — 策略管理（2 个）
# ============================================================

async def strategy_set_goal(
    novel_id: int,
    goal_type: str,
    target_value: str,
    description: str = "",
    priority: int = 5,
) -> dict:
    """设置创作策略目标（字数目标、完成日期、风格方向等）"""
    db = await _get_db()
    try:
        now = _now()
        try:
            cursor = await db.execute(
                """INSERT INTO creative_strategies
                   (novel_id, goal_type, target_value, description, priority, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'active', ?, ?)""",
                (novel_id, goal_type, target_value, description, priority, now, now),
            )
            await db.commit()
            return {
                "id": cursor.lastrowid,
                "novel_id": novel_id,
                "goal_type": goal_type,
                "target_value": target_value,
                "status": "active",
                "created_at": now,
            }
        except Exception:
            # 表可能不存在，降级返回
            return {
                "status": "fallback",
                "goal_type": goal_type,
                "target_value": target_value,
                "description": description,
            }
    finally:
        await db.close()


async def strategy_update_progress(
    strategy_id: int,
    current_value: str = "",
    status: Optional[str] = None,
    notes: str = "",
) -> dict:
    """更新策略目标进度"""
    db = await _get_db()
    try:
        updates, values = [], []
        if current_value:
            updates.append("current_value=?")
            values.append(current_value)
        if status:
            updates.append("status=?")
            values.append(status)
        if notes:
            updates.append("notes=?")
            values.append(notes)
        if not updates:
            return {"id": strategy_id, "updated": False, "reason": "no_fields"}
        updates.append("updated_at=?")
        values.append(_now())
        values.append(strategy_id)
        try:
            await db.execute(
                f"UPDATE creative_strategies SET {', '.join(updates)} WHERE id=?",
                values,
            )
            await db.commit()
            return {"id": strategy_id, "updated": True}
        except Exception as e:
            return {"id": strategy_id, "updated": False, "error": str(e)}
    finally:
        await db.close()


# ============================================================
# P3 — 终端命令执行（1 个）
# ============================================================

async def terminal_execute(
    command: str,
    timeout: int = 30,
    workdir: str = "",
    on_chunk: Optional[Any] = None,
    actor: str = "agent",
    novel_id: Optional[Any] = None,
    **kwargs,
) -> dict:
    """
    执行系统命令（受限模式，对标 VS Code / Claude Code 工作区安全模型）。

    安全与工作区策略：
    1. 身份与通道分流（Dual-Track Auth）：
       - actor == 'agent'：Fail-Closed。严格要求 allow_terminal=True，始终需要确认门。
       - actor == 'user'：用户交互终端（如开发者控制台）。在受信任工作区内自由执行，仅拦截高危破坏命令与越界逃逸。
    2. 命令风险分级（CommandRiskLevel）：
       - SAFE_READ（只读/探测型命令）
       - WORKSPACE_MUTATE（工作区修改/脚本构建）
       - DESTRUCTIVE_BLOCK（系统破坏级命令，无论用户还是 Agent 全通道阻断）
    3. 有状态 CWD 与受控 cd 目录导航：
       - 支持 cd <path> 切换工作目录，自动校验目标路径是否归属受信任工作区。
       - 并在终端会话中保持当前 CWD。
    4. 工作区边界限制（Canonical Workspace Roots）：
       - 允许范围为 REPO_ROOT（含前后端）、DATA_DIR 与当前小说沙盒 VAULTS_DIR/{novel_id}。
    5. 超时治理与子进程树回收（超时 kill 结合 taskkill /F /T 兜底）。
    6. 长输出保护性截断（保留前后各 5000 字符）。
    """
    import asyncio
    import os
    import time
    import uuid
    import pathlib
    from datetime import datetime
    from app.core.paths import REPO_ROOT, get_trusted_workspace_roots, resolve_workspace_path
    from app.core.terminal_security import classify_command, CommandRiskLevel, parse_cd_target, find_protected_target

    process_session_id = kwargs.get("process_session_id") or f"proc_{uuid.uuid4().hex[:8]}"
    invocation_id = f"inv_{uuid.uuid4().hex[:8]}"
    t_start = time.monotonic()

    # 0. 确定当前终端会话工作目录基准
    current_session_cwd = get_terminal_session_cwd(process_session_id, default_dir=REPO_ROOT)

    # 1. 身份策略校验：如果是 Agent 发起，Fail-Closed。终端开关只由后端持久化策略决定。
    if actor == "agent":
        allow_terminal = False
        try:
            from app.core.paths import DATABASE_PATH
            import sqlite3, json
            if DATABASE_PATH.exists():
                with sqlite3.connect(str(DATABASE_PATH)) as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT value FROM settings WHERE key = 'agent_security_policy'")
                    row = cur.fetchone()
                    if row and row[0]:
                        pol = json.loads(row[0])
                        allow_terminal = bool(pol.get("allow_terminal", False))
        except Exception as e:
            logger.debug(f"[Terminal] 读取安全策略异常，Fail-Closed 默认禁用: {e}")
            allow_terminal = False

        if not allow_terminal:
            return {
                "success": False,
                "process_session_id": process_session_id,
                "invocation_id": invocation_id,
                "command": command,
                "workdir": workdir or str(current_session_cwd),
                "stdout": "",
                "stderr": "安全拦截：终端命令执行已被系统安全策略禁用 (allow_terminal=False)。",
                "error": "安全拦截：终端命令执行已被系统安全策略禁用 (allow_terminal=False)。",
                "returncode": -1,
                "blocked": True,
                "direct_response": "⚠️ **安全拦截**：终端命令执行已被系统安全策略禁用 (`allow_terminal=False`)。如需在 AI 助手中直接执行终端命令，请前往「设置 -> 智能体安全 -> 允许宿主终端执行」开启开关后再试。",
            }

    # 2. 危险命令检测（统一委托 terminal_security 分类引擎）
    risk_level, risk_reason = classify_command(command)
    if risk_level == CommandRiskLevel.DESTRUCTIVE_BLOCK:
        return {
            "success": False,
            "process_session_id": process_session_id,
            "invocation_id": invocation_id,
            "command": command,
            "workdir": workdir or str(current_session_cwd),
            "stdout": "",
            "stderr": f"安全拦截：检测到危险命令模式 '{risk_reason}'，执行被阻止。",
            "returncode": -1,
            "blocked": True,
            "error": f"安全拦截：高危系统破坏指令: {risk_reason}",
            "direct_response": f"⚠️ **安全拦截**：检测到危险命令模式 `{risk_reason}`，执行已被阻止。",
        }

    # 2.5 系统文件强制保护层（对标 Trae SOS / Claude Code bypass 仍 deny）：
    #     任何权限档位（含完全权限）与执行主体均不可关闭。
    #     - 写型命令触碰系统关键目录 → 拦截
    #     - 只读命令允许浏览系统目录，但触碰凭据/密钥类敏感文件 → 拦截
    protected_reason = find_protected_target(
        command,
        include_protected_dirs=(risk_level != CommandRiskLevel.SAFE_READ),
    )
    if protected_reason:
        return {
            "success": False,
            "process_session_id": process_session_id,
            "invocation_id": invocation_id,
            "command": command,
            "workdir": workdir or str(current_session_cwd),
            "stdout": "",
            "stderr": f"安全拦截：{protected_reason}，该目标受系统强制保护，任何权限模式均不可操作。",
            "returncode": -1,
            "blocked": True,
            "error": f"安全拦截：系统保护目标: {protected_reason}",
            "direct_response": f"⚠️ **安全拦截**：{protected_reason}。该目标属于系统强制保护范围（系统关键目录/凭据文件），任何权限模式下均不可操作。",
        }

    # 3. workdir 限制与规范化物理路径解析
    target_workdir_str = workdir if workdir and str(workdir).strip() else str(current_session_cwd)
    is_trusted, resolved_workdir, reason = resolve_workspace_path(
        target_workdir_str,
        base_dir=current_session_cwd,
        novel_id=novel_id,
    )
    if not is_trusted:
        return {
            "success": False,
            "process_session_id": process_session_id,
            "invocation_id": invocation_id,
            "command": command,
            "workdir": workdir,
            "stdout": "",
            "stderr": f"安全拦截：指定工作目录 '{workdir}' 超出允许的项目边界，执行被阻止。",
            "returncode": -1,
            "blocked": True,
            "error": f"安全拦截：工作目录超出合法边界: {workdir}",
            "direct_response": f"⚠️ **安全拦截**：指定工作目录 `{workdir}` 超出允许的项目边界，执行已被阻止。",
        }
    target_workdir = resolved_workdir

    # 4. 受控 cd / 目录导航处理（状态保持）
    cd_target = parse_cd_target(command)
    if cd_target is not None:
        if cd_target == ".":
            cwd_str = str(target_workdir)
            if on_chunk:
                on_chunk("stdout", cwd_str + chr(10))
            return {
                "success": True,
                "process_session_id": process_session_id,
                "invocation_id": invocation_id,
                "command": command,
                "workdir": cwd_str,
                "stdout": cwd_str + chr(10),
                "stderr": "",
                "returncode": 0,
                "is_cd": True,
                "current_cwd": cwd_str,
                "direct_response": f"当前工作目录: `{cwd_str}`",
            }
        
        # 校验 cd 目标路径是否在受信任工作区内
        cd_ok, cd_resolved, cd_reason = resolve_workspace_path(
            cd_target,
            base_dir=target_workdir,
            novel_id=novel_id,
        )
        if not cd_ok:
            err_msg = f"安全拦截：目录切换目标 '{cd_target}' 超出允许的项目边界，保持当前目录。"
            if on_chunk:
                on_chunk("stderr", err_msg + chr(10))
            return {
                "success": False,
                "process_session_id": process_session_id,
                "invocation_id": invocation_id,
                "command": command,
                "workdir": str(target_workdir),
                "stdout": "",
                "stderr": err_msg,
                "returncode": 1,
                "blocked": True,
                "is_cd": True,
                "current_cwd": str(target_workdir),
            }

        if not cd_resolved.exists() or not cd_resolved.is_dir():
            err_msg = f"系统提示：目标目录不存在: '{cd_target}'"
            if on_chunk:
                on_chunk("stderr", err_msg + chr(10))
            return {
                "success": False,
                "process_session_id": process_session_id,
                "invocation_id": invocation_id,
                "command": command,
                "workdir": str(target_workdir),
                "stdout": "",
                "stderr": err_msg,
                "returncode": 1,
                "is_cd": True,
                "current_cwd": str(target_workdir),
            }

        # 成功切换工作目录，更新会话状态
        set_terminal_session_cwd(process_session_id, cd_resolved)
        out_msg = f"📂 工作目录已切换至: {cd_resolved}"
        if on_chunk:
            on_chunk("stdout", out_msg + chr(10))
        return {
            "success": True,
            "process_session_id": process_session_id,
            "invocation_id": invocation_id,
            "command": command,
            "workdir": str(cd_resolved),
            "stdout": out_msg + chr(10),
            "stderr": "",
            "returncode": 0,
            "is_cd": True,
            "current_cwd": str(cd_resolved),
            "direct_response": out_msg,
        }

    # 5. 超时限制
    timeout = min(max(timeout, 5), 600)

    def _decode_output(raw_bytes: bytes) -> str:
        if not raw_bytes:
            return ""
        try:
            return raw_bytes.decode('utf-8')
        except UnicodeDecodeError:
            try:
                return raw_bytes.decode('gbk')
            except UnicodeDecodeError:
                return raw_bytes.decode('utf-8', errors='replace')

    proc = None
    stdout_chunks = []
    stderr_chunks = []
    total_stdout_len = 0
    total_stderr_len = 0
    truncated = False

    try:
        # Windows 跨平台别名兼容（防止 pwd/which 在 cmd.exe 下报错退出）
        exec_cmd = command
        if os.name == 'nt':
            stripped_cmd = command.strip()
            if stripped_cmd.lower() == 'pwd':
                exec_cmd = 'cd'
            elif stripped_cmd.lower().startswith('which '):
                exec_cmd = 'where ' + stripped_cmd[6:]

        proc = await asyncio.create_subprocess_shell(
            exec_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(target_workdir),
        )
        _ACTIVE_TERMINAL_PROCESSES[process_session_id] = {
            "proc": proc,
            "pid": getattr(proc, "pid", None),
            "command": command,
            "started_at": datetime.now().isoformat(),
            "workdir": str(target_workdir),
        }

        async def _read_stream(stream, stream_name):
            nonlocal truncated, total_stdout_len, total_stderr_len
            while True:
                chunk = await stream.read(1024)
                if not chunk:
                    break
                text = _decode_output(chunk)
                if not text:
                    continue
                if stream_name == "stdout":
                    if total_stdout_len < 10000:
                        stdout_chunks.append(text)
                        total_stdout_len += len(text)
                    else:
                        truncated = True
                else:
                    if total_stderr_len < 10000:
                        stderr_chunks.append(text)
                        total_stderr_len += len(text)
                    else:
                        truncated = True

                if on_chunk:
                    try:
                        res = on_chunk(stream_name, text)
                        if asyncio.iscoroutine(res):
                            await res
                    except Exception as cb_err:
                        logger.debug(f"[Terminal] on_chunk 回调异常: {cb_err}")

        reader_task = asyncio.gather(
            _read_stream(proc.stdout, "stdout"),
            _read_stream(proc.stderr, "stderr"),
        )

        await asyncio.wait_for(
            asyncio.gather(reader_task, proc.wait()),
            timeout=timeout,
        )

        stdout_text = "".join(stdout_chunks)
        stderr_text = "".join(stderr_chunks)
        duration_ms = round((time.monotonic() - t_start) * 1000, 1)

        # 4. 长输出截断整理
        if len(stdout_text) > 10000:
            stdout_text = stdout_text[:5000] + "\n\n...(输出已截断)...\n\n" + stdout_text[-5000:]
            truncated = True

        out_body = stdout_text or stderr_text or "(命令已执行完成，无文本输出)"
        direct_resp = f"```console\n$ {command}\n{out_body}\n```\n退出码: `{proc.returncode}` (耗时: {duration_ms}ms)"

        # 保留当前成功执行后的 CWD
        set_terminal_session_cwd(process_session_id, target_workdir)

        res_dict = {
            "success": proc.returncode == 0,
            "process_session_id": process_session_id,
            "invocation_id": invocation_id,
            "command": command,
            "workdir": str(target_workdir),
            "current_cwd": str(target_workdir),
            "stdout": stdout_text,
            "stderr": stderr_text,
            "returncode": proc.returncode,
            "duration_ms": duration_ms,
            "truncated": truncated,
            "direct_response": direct_resp,
        }
        if proc.returncode != 0:
            res_dict["error"] = stderr_text or f"命令执行异常退出 (退出码 {proc.returncode})"
        return res_dict
    except asyncio.TimeoutError:
        # 必须强行杀灭子进程并回收，严防孤儿/僵尸进程常驻
        if proc:
            try:
                proc.kill()
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            except Exception as kill_err:
                logger.debug(f"[Terminal] 终止超时子进程异常: {kill_err}")
        err_msg = f"命令执行超时（{timeout}秒），已被系统强行终止并回收资源。"
        duration_ms = round((time.monotonic() - t_start) * 1000, 1)
        return {
            "success": False,
            "process_session_id": process_session_id,
            "invocation_id": invocation_id,
            "command": command,
            "workdir": str(target_workdir),
            "stdout": "".join(stdout_chunks),
            "stderr": err_msg,
            "error": err_msg,
            "returncode": -1,
            "duration_ms": duration_ms,
            "timeout": True,
            "side_effect_uncertain": True,
            "direct_response": f"⚠️ **执行超时**：命令 `$ {command}` 执行超过 `{timeout}s` 上限，已被强行终止。",
        }
    except Exception as e:
        if proc:
            try:
                proc.kill()
            except Exception as kill_err:
                logger.debug(f"[Terminal] 终止子进程异常: {kill_err}")
        err_msg = f"命令执行失败: {str(e)}"
        duration_ms = round((time.monotonic() - t_start) * 1000, 1)
        return {
            "success": False,
            "process_session_id": process_session_id,
            "invocation_id": invocation_id,
            "command": command,
            "workdir": str(target_workdir),
            "stdout": "",
            "stderr": err_msg,
            "returncode": -1,
            "duration_ms": duration_ms,
            "error": str(e),
            "direct_response": f"❌ **执行失败**：{err_msg}",
        }
    finally:
        _ACTIVE_TERMINAL_PROCESSES.pop(process_session_id, None)


# ============================================================
# P3.5: 工作区文件读写 (file_write / file_read)
# ============================================================

async def file_write(
    path: str,
    content: str,
    mode: str = "overwrite",
) -> dict:
    """
    在项目工作区写入本地文件（受限安全模式，对标 VS Code / Claude Code 工作区安全边界）。
    - 路径限制在受信任项目工作区（Monorepo/数据/Vaults 目录）下，防止目录穿越逃逸
    - 自动创建缺失的各级父目录
    - 返回写入的相对路径、绝对路径、字符数与行数
    """
    import os
    from app.core.paths import (
        resolve_workspace_path, REPO_ROOT,
        is_protected_system_path, is_sensitive_file,
    )

    if not path or not path.strip():
        return {"success": False, "error": "文件路径不能为空"}

    is_trusted, target_path_obj, reason = resolve_workspace_path(path)
    if not is_trusted:
        return {
            "success": False,
            "error": f"安全拦截：目标路径 '{path}' 超出项目工作区范围，禁止写入。",
            "path": path,
        }

    # 系统文件强制保护层：系统关键目录与凭据/密钥类敏感文件，任何权限档位均不可写
    hit_protected, protected_reason = is_protected_system_path(path)
    if hit_protected:
        return {
            "success": False,
            "error": f"安全拦截：{protected_reason}，受系统强制保护，任何权限模式下均禁止写入。",
            "path": path,
        }
    hit_sensitive, sensitive_reason = is_sensitive_file(path)
    if hit_sensitive:
        return {
            "success": False,
            "error": f"安全拦截：{sensitive_reason}，禁止智能体写入凭据/密钥类文件。",
            "path": path,
        }

    target_path = str(target_path_obj)
    try:
        os.makedirs(os.path.dirname(target_path), exist_ok=True)
        write_mode = "a" if mode == "append" else "w"
        with open(target_path, write_mode, encoding="utf-8") as f:
            f.write(content)

        lines_count = len(content.splitlines())
        size_bytes = len(content.encode("utf-8"))
        try:
            rel_path = os.path.relpath(target_path, str(REPO_ROOT))
        except ValueError:
            rel_path = target_path

        return {
            "success": True,
            "path": rel_path,
            "absolute_path": target_path,
            "lines": lines_count,
            "size_bytes": size_bytes,
            "message": f"成功写入文件 {rel_path}（{lines_count} 行，{size_bytes} 字节）",
            "direct_response": f"✅ 已成功将内容写入文件 `{rel_path}`（共 {lines_count} 行，{size_bytes} 字节）。",
        }
    except Exception as e:
        return {
            "success": False,
            "error": f"写入文件失败: {str(e)}",
            "path": path,
        }


async def file_read(
    path: str,
    max_lines: int = 500,
) -> dict:
    """
    读取项目工作区中的文件内容（只读安全模式）。
    """
    import os
    from app.core.paths import resolve_workspace_path, REPO_ROOT, is_sensitive_file

    if not path or not path.strip():
        return {"success": False, "error": "文件路径不能为空"}

    is_trusted, target_path_obj, reason = resolve_workspace_path(path)
    if not is_trusted:
        return {
            "success": False,
            "error": f"安全拦截：目标路径 '{path}' 超出项目工作区范围，禁止读取。",
            "path": path,
        }

    # 凭据/密钥类敏感文件读取保护（对标 Claude Code 默认 deny .env）：任何权限档位均不可读
    hit_sensitive, sensitive_reason = is_sensitive_file(path)
    if hit_sensitive:
        return {
            "success": False,
            "error": f"安全拦截：{sensitive_reason}，禁止智能体读取凭据/密钥类文件。如确需查看，请在软件外手动打开。",
            "path": path,
        }

    target_path = str(target_path_obj)
    if not os.path.isfile(target_path):
        return {
            "success": False,
            "error": f"文件不存在: {path}",
            "path": path,
        }

    try:
        with open(target_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()

        truncated = len(lines) > max_lines
        selected_lines = lines[:max_lines]
        content = "".join(selected_lines)
        try:
            rel_path = os.path.relpath(target_path, str(REPO_ROOT))
        except ValueError:
            rel_path = target_path

        return {
            "success": True,
            "path": rel_path,
            "total_lines": len(lines),
            "returned_lines": len(selected_lines),
            "truncated": truncated,
            "content": content,
            "direct_response": f"📄 **读取文件 `{rel_path}`**（共 {len(lines)} 行）：\n```\n{content[:2000]}\n```" + ("\n...(其余内容已省略)..." if truncated or len(content) > 2000 else ""),
        }
    except Exception as e:
        return {
            "success": False,
            "error": f"读取文件失败: {str(e)}",
            "path": path,
        }


# ============================================================
# 注册入口（在 startup_event 中调用）
# ============================================================

def initialize_creative_crud_tools():
    """
    将 29 个创作 CRUD 工具注册到 AgentToolRegistry。
    在 FastAPI startup_event 中调用。
    """
    from app.core.agent_tool_registry import AgentToolRegistry

    logger.info("[CreativeCrudTools] 开始注册 29 个创作 CRUD 工具...")

    # ==================== P0: 角色 CRUD ====================
    AgentToolRegistry.register_tool(
        name="character.create",
        description="创建新角色（含姓名、别名、性格、背景、认知状态、压力值）",
        func=character_create,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "name": {"type": "string", "description": "角色姓名"},
                "alias": {"type": "string", "default": "", "description": "别名"},
                "description": {"type": "string", "default": "", "description": "角色简介"},
                "personality": {"type": "string", "default": "", "description": "性格特征"},
                "background": {"type": "string", "default": "", "description": "背景故事"},
                "cognitive_state": {"type": "string", "default": "", "description": "认知状态"},
                "stress_state": {"type": "integer", "default": 50, "description": "压力值 0-100"},
            },
            "required": ["novel_id", "name"],
        },
        category="character",
    )

    AgentToolRegistry.register_tool(
        name="character.update",
        description="更新角色属性（仅传入需要修改的字段）",
        func=character_update,
        schema={
            "type": "object",
            "properties": {
                "character_id": {"type": "integer", "description": "角色ID"},
                "name": {"type": "string", "description": "新姓名"},
                "alias": {"type": "string", "description": "新别名"},
                "description": {"type": "string", "description": "新简介"},
                "personality": {"type": "string", "description": "新性格"},
                "background": {"type": "string", "description": "新背景"},
                "cognitive_state": {"type": "string", "description": "新认知状态"},
                "stress_state": {"type": "integer", "description": "新压力值"},
            },
            "required": ["character_id"],
        },
        category="character",
    )

    AgentToolRegistry.register_tool(
        name="character.delete",
        description="删除角色（不可恢复）",
        func=character_delete,
        schema={
            "type": "object",
            "properties": {
                "character_id": {"type": "integer", "description": "角色ID"},
            },
            "required": ["character_id"],
        },
        category="character",
    )

    # ==================== P0: 大纲 CRUD ====================
    AgentToolRegistry.register_tool(
        name="outline.create",
        description="创建大纲条目（标题 + 内容 + 章节范围）",
        func=outline_create,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "title": {"type": "string", "description": "大纲标题"},
                "content": {"type": "string", "default": "", "description": "大纲内容"},
                "chapter_range": {"type": "string", "default": "", "description": "覆盖章节范围"},
                "sort_order": {"type": "integer", "default": 0, "description": "排序序号"},
            },
            "required": ["novel_id", "title"],
        },
        category="outline",
    )

    AgentToolRegistry.register_tool(
        name="outline.update",
        description="更新大纲条目",
        func=outline_update,
        schema={
            "type": "object",
            "properties": {
                "outline_id": {"type": "integer", "description": "大纲ID"},
                "title": {"type": "string", "description": "新标题"},
                "content": {"type": "string", "description": "新内容"},
                "chapter_range": {"type": "string", "description": "新章节范围"},
                "sort_order": {"type": "integer", "description": "新排序"},
            },
            "required": ["outline_id"],
        },
        category="outline",
    )

    AgentToolRegistry.register_tool(
        name="outline.delete",
        description="删除大纲条目",
        func=outline_delete,
        schema={
            "type": "object",
            "properties": {
                "outline_id": {"type": "integer", "description": "大纲ID"},
            },
            "required": ["outline_id"],
        },
        category="outline",
    )

    # ==================== P0: 伏笔 CRUD ====================
    AgentToolRegistry.register_tool(
        name="foreshadowing.create",
        description="创建伏笔（含分类、埋设章节、回收章节、优先级、重要性）",
        func=foreshadowing_create,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "title": {"type": "string", "description": "伏笔标题"},
                "description": {"type": "string", "default": "", "description": "伏笔描述"},
                "category": {"type": "string", "default": "plot", "description": "分类: plot/character/world/item"},
                "recovery_level": {"type": "string", "default": "medium", "description": "回收难度"},
                "plant_chapter": {"type": "string", "default": "", "description": "埋设章节"},
                "resolve_chapter": {"type": "string", "default": "", "description": "计划回收章节"},
                "status": {"type": "string", "default": "planted", "description": "状态: planted/resolved"},
                "priority": {"type": "integer", "default": 5, "description": "优先级 1-10"},
                "importance": {"type": "number", "default": 0.5, "description": "重要性 0-1"},
            },
            "required": ["novel_id", "title"],
        },
        category="foreshadowing",
    )

    AgentToolRegistry.register_tool(
        name="foreshadowing.update",
        description="更新伏笔（标记回收、调整优先级等）",
        func=foreshadowing_update,
        schema={
            "type": "object",
            "properties": {
                "foreshadowing_id": {"type": "integer", "description": "伏笔ID"},
                "title": {"type": "string", "description": "新标题"},
                "description": {"type": "string", "description": "新描述"},
                "status": {"type": "string", "description": "新状态"},
                "resolve_chapter": {"type": "string", "description": "实际回收章节"},
                "priority": {"type": "integer", "description": "新优先级"},
                "importance": {"type": "number", "description": "新重要性"},
                "is_revealed": {"type": "integer", "description": "是否已揭示 0/1"},
            },
            "required": ["foreshadowing_id"],
        },
        category="foreshadowing",
    )

    AgentToolRegistry.register_tool(
        name="foreshadowing.delete",
        description="删除伏笔",
        func=foreshadowing_delete,
        schema={
            "type": "object",
            "properties": {
                "foreshadowing_id": {"type": "integer", "description": "伏笔ID"},
            },
            "required": ["foreshadowing_id"],
        },
        category="foreshadowing",
    )

    # ==================== P0: 世界设定 CRUD ====================
    AgentToolRegistry.register_tool(
        name="world_setting.create",
        description="创建世界观设定（含分类、名称、描述、规则）",
        func=world_setting_create,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "name": {"type": "string", "description": "设定名称"},
                "category": {"type": "string", "default": "general", "description": "分类"},
                "description": {"type": "string", "default": "", "description": "设定描述"},
                "rules": {"type": "string", "default": "[]", "description": "规则 JSON"},
            },
            "required": ["novel_id", "name"],
        },
        category="world",
    )

    AgentToolRegistry.register_tool(
        name="world_setting.update",
        description="更新世界观设定",
        func=world_setting_update,
        schema={
            "type": "object",
            "properties": {
                "setting_id": {"type": "integer", "description": "设定ID"},
                "category": {"type": "string", "description": "新分类"},
                "name": {"type": "string", "description": "新名称"},
                "description": {"type": "string", "description": "新描述"},
                "rules": {"type": "string", "description": "新规则 JSON"},
            },
            "required": ["setting_id"],
        },
        category="world",
    )

    AgentToolRegistry.register_tool(
        name="world_setting.delete",
        description="删除世界观设定",
        func=world_setting_delete,
        schema={
            "type": "object",
            "properties": {
                "setting_id": {"type": "integer", "description": "设定ID"},
            },
            "required": ["setting_id"],
        },
        category="world",
    )

    # ==================== P1: 时间线 CRUD ====================
    AgentToolRegistry.register_tool(
        name="timeline.create",
        description="创建剧情时序事件（含时间标签、章节、情绪强度）",
        func=timeline_create,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "title": {"type": "string", "description": "事件标题"},
                "description": {"type": "string", "default": "", "description": "事件描述"},
                "time_label": {"type": "string", "default": "", "description": "时间标签"},
                "chapter": {"type": "string", "default": "", "description": "所属章节"},
                "event_type": {"type": "string", "default": "plot", "description": "类型"},
                "caused_by": {"type": "string", "default": "", "description": "因果关系"},
                "emotion_intensity": {"type": "integer", "default": 5, "description": "情绪强度 1-10"},
                "emotion_type": {"type": "string", "default": "", "description": "情绪类型"},
                "importance": {"type": "string", "default": "normal", "enum": ["high", "medium", "low", "normal"], "description": "重点度"},
            },
            "required": ["novel_id", "title"],
        },
        category="timeline",
    )

    AgentToolRegistry.register_tool(
        name="timeline.update",
        description="更新剧情时序事件",
        func=timeline_update,
        schema={
            "type": "object",
            "properties": {
                "event_id": {"type": "integer", "description": "事件ID"},
                "title": {"type": "string", "description": "新标题"},
                "description": {"type": "string", "description": "新描述"},
                "time_label": {"type": "string", "description": "新时间标签"},
                "chapter": {"type": "string", "description": "新章节"},
                "event_type": {"type": "string", "description": "新类型"},
                "sort_order": {"type": "integer", "description": "新排序"},
                "emotion_intensity": {"type": "integer", "description": "新情绪强度"},
                "importance": {"type": "string", "enum": ["high", "medium", "low", "normal"], "description": "重点度"},
            },
            "required": ["event_id"],
        },
        category="timeline",
    )

    AgentToolRegistry.register_tool(
        name="timeline.delete",
        description="删除剧情时序事件",
        func=timeline_delete,
        schema={
            "type": "object",
            "properties": {
                "event_id": {"type": "integer", "description": "事件ID"},
            },
            "required": ["event_id"],
        },
        category="timeline",
    )

    # ==================== P1: 关系管理 ====================
    AgentToolRegistry.register_tool(
        name="relationship.create",
        description="创建角色关系（幂等：同源同目标同类型不重复创建）",
        func=relationship_create,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "source_character_id": {"type": "integer", "description": "源角色ID"},
                "target_character_id": {"type": "integer", "description": "目标角色ID"},
                "relation_type": {"type": "string", "description": "关系类型"},
                "affinity_score": {"type": "number", "default": 0.0, "description": "好感度 -1~1"},
                "description": {"type": "string", "default": "", "description": "关系描述"},
            },
            "required": ["novel_id", "source_character_id", "target_character_id", "relation_type"],
        },
        category="relationship",
    )

    AgentToolRegistry.register_tool(
        name="relationship.update",
        description="更新角色关系",
        func=relationship_update,
        schema={
            "type": "object",
            "properties": {
                "relationship_id": {"type": "integer", "description": "关系ID"},
                "relation_type": {"type": "string", "description": "新关系类型"},
                "affinity_score": {"type": "number", "description": "新好感度"},
                "description": {"type": "string", "description": "新描述"},
            },
            "required": ["relationship_id"],
        },
        category="relationship",
    )

    # ==================== P1: 故事弧线检查 ====================
    AgentToolRegistry.register_tool(
        name="story.arc_check",
        description="跨章节弧线一致性检查（物理/情绪/道具/承诺/线索）",
        func=story_arc_check,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "min_chapter": {"type": "integer", "default": 1, "description": "起始章节"},
                "max_chapter": {"type": "integer", "description": "结束章节"},
                "check_types": {"type": "array", "items": {"type": "string"}, "description": "检查类型"},
            },
            "required": ["novel_id"],
        },
        category="story",
    )

    # ==================== P1: 修订触发 ====================
    AgentToolRegistry.register_tool(
        name="revision.plan",
        description="生成章节修订计划（分析原文 + 生成修改步骤，不执行修改）",
        func=revision_plan,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "chapter_no": {"type": "integer", "description": "章节号"},
                "original_text": {"type": "string", "default": "", "description": "原文"},
                "revision_goal": {"type": "string", "default": "", "description": "修订目标"},
            },
            "required": ["novel_id", "chapter_no"],
        },
        category="revision",
    )

    # ==================== P1: 梗库操作 ====================
    AgentToolRegistry.register_tool(
        name="meme.suggest",
        description="智能推荐热梗（基于题材匹配 + 语义相似度 + 时效性）",
        func=meme_suggest,
        schema={
            "type": "object",
            "properties": {
                "genre": {"type": "string", "default": "", "description": "目标品类"},
                "chapter_context": {"type": "string", "default": "", "description": "章节上下文"},
                "limit": {"type": "integer", "default": 10, "description": "推荐数量"},
            },
        },
        category="meme",
    )

    AgentToolRegistry.register_tool(
        name="meme.accept",
        description="采纳热梗（状态标记为 accepted + 记录使用日志）",
        func=meme_accept,
        schema={
            "type": "object",
            "properties": {
                "meme_id": {"type": "string", "description": "热梗ID"},
                "novel_id": {"type": "string", "default": "", "description": "关联小说ID"},
                "chapter_id": {"type": "string", "default": "", "description": "关联章节ID"},
            },
            "required": ["meme_id"],
        },
        category="meme",
    )

    AgentToolRegistry.register_tool(
        name="meme.dismiss",
        description="忽略热梗（状态标记为 dismissed + 记录忽略原因）",
        func=meme_dismiss,
        schema={
            "type": "object",
            "properties": {
                "meme_id": {"type": "string", "description": "热梗ID"},
                "reason": {"type": "string", "default": "", "description": "忽略原因"},
            },
            "required": ["meme_id"],
        },
        category="meme",
    )

    # ==================== P2: 叙事工程 ====================
    AgentToolRegistry.register_tool(
        name="narrative.yagni_check",
        description="YAGNI 设定剪枝检查（判断新设定是否冗余）",
        func=narrative_yagni_check,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "setting_name": {"type": "string", "description": "设定名称"},
                "setting_category": {"type": "string", "default": "other", "description": "分类"},
            },
            "required": ["novel_id", "setting_name"],
        },
        category="narrative",
    )

    AgentToolRegistry.register_tool(
        name="narrative.refactor_plan",
        description="生成剧情重构计划（分析影响范围 + 建议步骤）",
        func=narrative_refactor_plan,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "target_chapter_no": {"type": "integer", "description": "目标章节号"},
                "original_event": {"type": "string", "description": "原始事件"},
                "new_event": {"type": "string", "description": "新事件"},
            },
            "required": ["novel_id", "target_chapter_no", "original_event", "new_event"],
        },
        category="narrative",
    )

    # ==================== P2: 文风分析 ====================
    AgentToolRegistry.register_tool(
        name="style.analyze",
        description="分析文风特征（句长、对话占比、节奏模式）",
        func=style_analyze,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "chapter_no": {"type": "integer", "description": "章节号"},
                "sample_text": {"type": "string", "default": "", "description": "自定义文本"},
            },
            "required": ["novel_id"],
        },
        category="style",
    )

    AgentToolRegistry.register_tool(
        name="style.suggest",
        description="基于当前文风与目标风格差异，生成改进建议",
        func=style_suggest,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "target_style": {"type": "string", "default": "", "description": "目标风格"},
                "chapter_no": {"type": "integer", "description": "章节号"},
            },
            "required": ["novel_id"],
        },
        category="style",
    )

    # ==================== P2: 策略管理 ====================
    AgentToolRegistry.register_tool(
        name="strategy.set_goal",
        description="设置创作策略目标（字数目标、完成日期、风格方向）",
        func=strategy_set_goal,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说ID"},
                "goal_type": {"type": "string", "description": "目标类型"},
                "target_value": {"type": "string", "description": "目标值"},
                "description": {"type": "string", "default": "", "description": "目标描述"},
                "priority": {"type": "integer", "default": 5, "description": "优先级"},
            },
            "required": ["novel_id", "goal_type", "target_value"],
        },
        category="strategy",
    )

    AgentToolRegistry.register_tool(
        name="strategy.update_progress",
        description="更新策略目标进度",
        func=strategy_update_progress,
        schema={
            "type": "object",
            "properties": {
                "strategy_id": {"type": "integer", "description": "策略ID"},
                "current_value": {"type": "string", "default": "", "description": "当前进度值"},
                "status": {"type": "string", "description": "状态"},
                "notes": {"type": "string", "default": "", "description": "备注"},
            },
            "required": ["strategy_id"],
        },
        category="strategy",
    )

    # ==================== P3: 终端命令执行 ====================
    AgentToolRegistry.register_tool(
        name="terminal",
        description="执行系统命令（受限模式）：危险命令拦截 + workdir 限定数据目录 + 超时 600s + 长输出截断",
        func=terminal_execute,
        schema={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "要执行的命令"},
                "timeout": {"type": "integer", "default": 30, "description": "超时秒数（5-600）"},
                "workdir": {"type": "string", "default": "", "description": "工作目录（默认项目数据目录）"},
            },
            "required": ["command"],
        },
        category="terminal",
        permission_level="SYSTEM",
    )

    # ==================== P3.5: 工作区文件读写 ====================
    AgentToolRegistry.register_tool(
        name="file_write",
        description="在项目工作区写入或创建本地文件（受限安全模式）：自动创建父目录，路径限制在工作区范围内（需作者审查确认后执行）",
        func=file_write,
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文件相对路径（如 scripts/test.py 或 my_mcp/server.py）"},
                "content": {"type": "string", "description": "要写入的文件完整文本内容"},
                "mode": {"type": "string", "enum": ["overwrite", "append"], "default": "overwrite", "description": "写入模式: overwrite(覆盖) / append(追加)"},
            },
            "required": ["path", "content"],
        },
        category="filesystem",
        permission_level="WRITE",
    )

    AgentToolRegistry.register_tool(
        name="file_read",
        description="读取项目工作区中的文件内容（只读安全模式）：限制在工作区内，支持长文本行数截断",
        func=file_read,
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文件相对路径或绝对路径"},
                "max_lines": {"type": "integer", "default": 500, "description": "最大读取行数"},
            },
            "required": ["path"],
        },
        category="filesystem",
        permission_level="READ",
    )

    # ==================== V17 权限分级补齐（P2 确认门的前提） ====================
    # 上方 register_tool 调用漏传 permission_level，29 个工具全部默认 READ——
    # 对话通道 WRITE 白名单（get_tools_metadata_by_permission("WRITE")）恒空，
    # tool_confirm 确认门线上永不触发（单测 mock 掩盖）。按名称语义修正：
    # create/update → WRITE（进对话通道须过确认门）；delete → DELETE（v1 不进对话通道）；
    # 其余查询/分析类保持 READ。
    _MUTATING_TOOLS = [
        "character.create", "character.update",
        "outline.create", "outline.update",
        "foreshadowing.create", "foreshadowing.update",
        "world_setting.create", "world_setting.update",
        "timeline.create", "timeline.update",
        "relationship.create", "relationship.update",
        "meme.accept", "meme.dismiss",
        "strategy.set_goal", "strategy.update_progress",
        "file_write",
    ]
    _DELETING_TOOLS = [
        "character.delete", "outline.delete", "foreshadowing.delete",
        "world_setting.delete", "timeline.delete",
    ]
    for _n in _MUTATING_TOOLS:
        AgentToolRegistry.set_permission_level(_n, "WRITE")
    for _n in _DELETING_TOOLS:
        AgentToolRegistry.set_permission_level(_n, "DELETE")
    AgentToolRegistry.set_permission_level("file_read", "READ")
    AgentToolRegistry.set_permission_level("terminal", "SYSTEM")

    stats = AgentToolRegistry.get_stats()
    logger.info(
        f"[CreativeCrudTools] 创作 CRUD 与文件系统工具注册完成，"
        f"总计 {stats['total_tools']} 个工具，"
        f"分类: {stats['categories']}"
    )
