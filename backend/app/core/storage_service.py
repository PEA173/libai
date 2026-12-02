"""
Storage Service — 统一文件生命周期管理

职责：
1. 统一所有用户内容删除入口
2. 软删除（ACTIVE → TRASH → ARCHIVED → PURGED）
3. 与 world_model.db 同步
4. 孤儿文件检测

硬约束：
- 禁止业务模块直接调用 os.remove / Path.unlink
- 所有删除必须经过本模块
"""

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Literal

from app.core.paths import VAULTS_DIR, get_world_model_db_path

logger = logging.getLogger(__name__)

# 生命周期状态
LifecycleStatus = Literal["active", "trash", "archived", "purged"]


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def get_world_model_conn(novel_id: str) -> sqlite3.Connection | None:
    """获取 world_model.db 连接"""
    db_path = get_world_model_db_path(novel_id)
    if not db_path.exists():
        return None
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


async def soft_delete_entity(
    db,  # aiosqlite.Connection (app.db)
    table: str,
    entity_id: int,
    novel_id: str,
    entity_name: str,
    entity_type: str,
) -> dict:
    """
    软删除实体（app.db + world_model.db 同步）。

    流程：
    1. 检查 app.db 中实体是否存在
    2. 标记 status='trash'（而非物理删除）
    3. 同步删除 world_model.db 中对应实体
    4. 返回结果
    """
    result = {
        "deleted_id": entity_id,
        "table": table,
        "world_model_synced": False,
        "status": "trash",
    }

    try:
        # 1. 检查实体存在
        cursor = await db.execute(
            f"SELECT id, name FROM {table} WHERE id=?",
            (entity_id,),
        )
        row = await cursor.fetchone()
        if not row:
            return {"code": 0, "message": "entity not found", "data": result}

        # 2. 软删除（标记为 trash）
        # 先尝试用 status 列，如果不存在则回退到物理删除
        try:
            await db.execute(
                f"UPDATE {table} SET status='trash', deleted_at=? WHERE id=?",
                (_now_iso(), entity_id),
            )
            await db.commit()
            result["status"] = "trash"
        except Exception:
            # 表没有 status 列，回退到物理删除
            await db.execute(f"DELETE FROM {table} WHERE id=?", (entity_id,))
            await db.commit()
            result["status"] = "purged"

        # 3. 同步 world_model.db
        try:
            wm_conn = get_world_model_conn(novel_id)
            if wm_conn:
                # 删除 entities_index 中对应实体
                wm_conn.execute(
                    "DELETE FROM entities_index WHERE name=? AND entity_type=? AND branch_id='main'",
                    (entity_name, entity_type),
                )
                # 删除 legacy_id_map 映射
                wm_conn.execute(
                    "DELETE FROM legacy_id_map WHERE old_id=? AND old_table=?",
                    (str(entity_id), table),
                )
                wm_conn.commit()
                wm_conn.close()
                result["world_model_synced"] = True
                logger.info(
                    f"[StorageService] world_model.db 同步删除: {entity_type}/{entity_name}"
                )
        except Exception as e:
            logger.warning(f"[StorageService] world_model.db 同步失败（非致命）: {e}")

        # 4. Mark entity_dictionary as inactive (canonical store)
        try:
            await db.execute(
                "UPDATE entity_dictionary SET status='deleted', updated_at=? WHERE novel_id=? AND (canonical_name=? OR name=?)",
                (_now_iso(), novel_id, entity_name, entity_name),
            )
            await db.commit()
            result["entity_dictionary_synced"] = True
            logger.info(
                f"[StorageService] entity_dictionary 标记删除: {entity_name}"
            )
        except Exception as e:
            logger.warning(f"[StorageService] entity_dictionary 同步失败（非致命）: {e}")

        return {"code": 0, "message": "success", "data": result}

    except Exception as e:
        logger.error(f"[StorageService] 软删除失败: {e}")
        raise


async def soft_delete_character(db, character_id: int, novel_id: str) -> dict:
    """软删除角色"""
    cursor = await db.execute("SELECT name FROM characters WHERE id=?", (character_id,))
    row = await cursor.fetchone()
    name = dict(row)["name"] if row else "unknown"
    return await soft_delete_entity(
        db, "characters", character_id, novel_id, name, "character"
    )


async def soft_delete_world_setting(db, setting_id: int, novel_id: str) -> dict:
    """软删除世界观设定"""
    cursor = await db.execute("SELECT name FROM world_settings WHERE id=?", (setting_id,))
    row = await cursor.fetchone()
    name = dict(row)["name"] if row else "unknown"
    return await soft_delete_entity(
        db, "world_settings", setting_id, novel_id, name, "location"
    )


async def soft_delete_creative_item(
    db, table: str, item_id: int, novel_id: str, entity_type: str
) -> dict:
    """通用软删除创作项"""
    cursor = await db.execute(f"SELECT id FROM {table} WHERE id=?", (item_id,))
    row = await cursor.fetchone()
    if not row:
        return {"code": 0, "message": "entity not found", "data": {"deleted_id": item_id}}
    return await soft_delete_entity(
        db, table, item_id, novel_id, f"id:{item_id}", entity_type
    )


# ============================================================
# Orphan Detection
# ============================================================

def scan_orphans(novel_id: str) -> dict:
    """
    扫描孤儿文件。

    检测：
    - vaults/{novel_id}/ 中不被 world_model.db 引用的文件
    - 检查 entities_index.file_path 与实际文件的一致性
    """
    result = {
        "novel_id": novel_id,
        "orphan_files": [],
        "missing_files": [],
        "mismatch": [],
        "total_scanned": 0,
    }

    vault_dir = VAULTS_DIR / novel_id
    if not vault_dir.exists():
        return result

    wm_conn = get_world_model_conn(novel_id)
    if not wm_conn:
        return result

    try:
        rows = wm_conn.execute(
            "SELECT file_path, name, entity_type FROM entities_index WHERE file_path IS NOT NULL"
        ).fetchall()

        recorded_paths = set()
        for row in rows:
            fp = row["file_path"]
            recorded_paths.add(fp)
            full_path = vault_dir / fp
            if not full_path.exists():
                result["missing_files"].append({
                    "file_path": fp,
                    "name": row["name"],
                    "entity_type": row["entity_type"],
                })
            result["total_scanned"] += 1

        for f in vault_dir.rglob("*"):
            if f.is_file() and f.name != "world_model.db":
                rel_path = str(f.relative_to(vault_dir))
                if rel_path not in recorded_paths:
                    result["orphan_files"].append({
                        "file_path": rel_path,
                        "size": f.stat().st_size,
                    })

    finally:
        wm_conn.close()

    return result


def scan_uploads_orphans() -> dict:
    """
    扫描 uploads/ 目录中的孤儿文件。
    """
    from app.core.paths import UPLOAD_DIR

    result = {
        "orphan_dirs": [],
        "orphan_files": [],
        "total_size": 0,
    }

    if not UPLOAD_DIR.exists():
        return result

    for item in UPLOAD_DIR.iterdir():
        if item.is_dir():
            file_count = sum(1 for _ in item.rglob("*") if _.is_file())
            total_size = sum(
                _.stat().st_size for _ in item.rglob("*") if _.is_file()
            )
            result["orphan_dirs"].append({
                "path": item.name,
                "files": file_count,
                "size": total_size,
            })
            result["total_size"] += total_size
        elif item.is_file():
            result["orphan_files"].append({
                "path": item.name,
                "size": item.stat().st_size,
            })
            result["total_size"] += item.stat().st_size

    return result
