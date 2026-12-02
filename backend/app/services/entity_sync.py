"""
实体自动同步建档器（Entity Sync Trigger）
当后台分析任务提取到节点时，自动执行全局查重与建档同步

核心功能：
1. 角色同步：检查 characters 表，若不存在则自动创建
2. 道具同步：检查 items 表，若不存在则自动创建（如果表存在）
3. 世界观同步：检查 world_settings 表，若不存在则自动创建（如果表存在）
"""

import logging
from typing import Dict, Any, List, Optional
from datetime import datetime

from app.services.character_name_validator import is_valid_character_name

logger = logging.getLogger(__name__)


class EntitySyncer:
    """
    实体自动同步建档器
    
    当 GraphExtractor 提取到实体时，自动将新实体同步到全局数据库表中
    """
    
    def __init__(self, db):
        self.db = db
    
    async def sync_entities(self, novel_id: Any, entities: List[Dict[str, Any]]) -> Dict[str, int]:
        """
        同步提取的实体到全局数据库
        
        Args:
            novel_id: 小说 ID
            entities: 提取的实体列表
            
        Returns:
            同步统计：{"characters": N, "items": N, "world": N}
        """
        stats = {"characters": 0, "items": 0, "world": 0}
        
        for entity in entities:
            entity_type = entity.get("type", "").lower()
            entity_name = entity.get("name", "").strip()
            
            if not entity_name:
                continue
            
            try:
                if entity_type in ("character", "person", "人物", "角色"):
                    if await self._sync_character(novel_id, entity):
                        stats["characters"] += 1
                        
                elif entity_type in ("item", "prop", "道具", "法宝", "武器"):
                    if await self._sync_item(novel_id, entity):
                        stats["items"] += 1
                        
                elif entity_type in ("location", "place", "faction", "势力", "地点", "组织"):
                    if await self._sync_world_setting(novel_id, entity):
                        stats["world"] += 1
                        
            except Exception as e:
                logger.warning(f"[EntitySyncer] 同步实体 '{entity_name}' 失败: {e}")
        
        return stats
    
    async def _sync_character(self, novel_id: int, entity: Dict[str, Any]) -> bool:
        """同步角色到 characters 表"""
        name = entity.get("name", "").strip()
        if not name:
            return False
        if not is_valid_character_name(name):
            return False
        
        # Check entity_dictionary first (canonical store)
        async with self.db.execute(
            "SELECT id, canonical_name FROM entity_dictionary WHERE novel_id=? AND (name=? OR canonical_name=?) LIMIT 1",
            (novel_id, name, name)
        ) as cursor:
            canonical_existing = await cursor.fetchone()
        
        # 检查是否已存在 in characters table
        async with self.db.execute(
            "SELECT id FROM characters WHERE novel_id=? AND name=?",
            (novel_id, name)
        ) as cursor:
            existing = await cursor.fetchone()
        
        if existing:
            return False  # 已存在，跳过
        
        # 创建新角色
        now = datetime.now().isoformat()
        await self.db.execute(
            """INSERT INTO characters (novel_id, name, alias, description, personality, background, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                novel_id,
                name,
                entity.get("alias", ""),
                entity.get("description", "通过 AI 在章节中自动提取并建档"),
                entity.get("personality", "自动分析中"),
                entity.get("background", ""),
                now,
                now,
            )
        )
        
        # Also add to entity_dictionary (canonical store)
        if not canonical_existing:
            await self.db.execute(
                """INSERT OR IGNORE INTO entity_dictionary (novel_id, name, canonical_name, entity_type, source, created_at)
                   VALUES (?, ?, ?, 'person', 'entity_sync', ?)""",
                (novel_id, name, name, now)
            )
        
        logger.info(f"[EntitySyncer] 自动创建角色: {name}")
        return True
    
    async def _sync_item(self, novel_id: int, entity: Dict[str, Any]) -> bool:
        """同步道具（如果 items 表存在）"""
        name = entity.get("name", "").strip()
        if not name:
            return False
        
        # 检查 items 表是否存在
        try:
            async with self.db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='items'"
            ) as cursor:
                table_exists = await cursor.fetchone()
            
            if not table_exists:
                # 创建 items 表（如果不存在）
                await self.db.execute("""
                    CREATE TABLE IF NOT EXISTS items (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        novel_id INTEGER NOT NULL,
                        name TEXT NOT NULL,
                        type TEXT DEFAULT '其他',
                        rarity TEXT DEFAULT '普通',
                        description TEXT DEFAULT '',
                        status TEXT DEFAULT '已获取',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
                    )
                """)
        except Exception as exc:
            logger.debug("[entity_sync] Suppressed: %s", exc)
        
        # Check entity_dictionary first (canonical store)
        try:
            async with self.db.execute(
                "SELECT id FROM entity_dictionary WHERE novel_id=? AND (name=? OR canonical_name=?) LIMIT 1",
                (novel_id, name, name)
            ) as cursor:
                canonical_existing = await cursor.fetchone()
        except Exception:
            canonical_existing = None
        
        # 检查是否已存在
        try:
            async with self.db.execute(
                "SELECT id FROM items WHERE novel_id=? AND name=?",
                (novel_id, name)
            ) as cursor:
                existing = await cursor.fetchone()
            
            if existing:
                return False
            
            # 创建新道具
            now = datetime.now().isoformat()
            await self.db.execute(
                """INSERT INTO items (novel_id, name, type, rarity, description, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    novel_id,
                    name,
                    entity.get("type", "装备"),
                    entity.get("rarity", "普通"),
                    entity.get("description", "通过 AI 在章节中自动提取并建档"),
                    entity.get("status", "已获取"),
                    now,
                    now,
                )
            )
            
            # Also add to entity_dictionary (canonical store)
            if not canonical_existing:
                await self.db.execute(
                    """INSERT OR IGNORE INTO entity_dictionary (novel_id, name, canonical_name, entity_type, source, created_at)
                       VALUES (?, ?, ?, 'item', 'entity_sync', ?)""",
                    (novel_id, name, name, now)
                )
            
            logger.info(f"[EntitySyncer] 自动创建道具: {name}")
            return True
        except Exception as e:
            logger.warning(f"[EntitySyncer] 道具同步失败: {e}")
            return False
    
    async def _sync_world_setting(self, novel_id: int, entity: Dict[str, Any]) -> bool:
        """同步世界观/地点（如果 world_settings 表存在）"""
        name = entity.get("name", "").strip()
        if not name:
            return False
        
        # 检查 world_settings 表是否存在
        try:
            async with self.db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='world_settings'"
            ) as cursor:
                table_exists = await cursor.fetchone()
            
            if not table_exists:
                # 创建 world_settings 表（如果不存在）
                await self.db.execute("""
                    CREATE TABLE IF NOT EXISTS world_settings (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        novel_id INTEGER NOT NULL,
                        title TEXT NOT NULL,
                        content TEXT DEFAULT '',
                        category TEXT DEFAULT 'geography',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        FOREIGN KEY (novel_id) REFERENCES novels(id) ON DELETE CASCADE
                    )
                """)
        except Exception as exc:
            logger.debug("[entity_sync] Suppressed: %s", exc)
        
        # Check entity_dictionary first (canonical store)
        try:
            async with self.db.execute(
                "SELECT id FROM entity_dictionary WHERE novel_id=? AND (name=? OR canonical_name=?) LIMIT 1",
                (novel_id, name, name)
            ) as cursor:
                canonical_existing = await cursor.fetchone()
        except Exception:
            canonical_existing = None
        
        # 检查是否已存在
        try:
            async with self.db.execute(
                "SELECT id FROM world_settings WHERE novel_id=? AND title=?",
                (novel_id, name)
            ) as cursor:
                existing = await cursor.fetchone()
            
            if existing:
                return False
            
            # 创建新世界观设定
            now = datetime.now().isoformat()
            await self.db.execute(
                """INSERT INTO world_settings (novel_id, title, content, category, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    novel_id,
                    name,
                    entity.get("description", "通过 AI 在章节中自动提取并建档"),
                    entity.get("category", "geography"),
                    now,
                    now,
                )
            )
            
            # Also add to entity_dictionary (canonical store)
            if not canonical_existing:
                entity_type = "location" if entity.get("category", "geography") in ("geography", "location") else "org"
                await self.db.execute(
                    """INSERT OR IGNORE INTO entity_dictionary (novel_id, name, canonical_name, entity_type, source, created_at)
                       VALUES (?, ?, ?, ?, 'entity_sync', ?)""",
                    (novel_id, name, name, entity_type, now)
                )
            
            logger.info(f"[EntitySyncer] 自动创建世界观设定: {name}")
            return True
        except Exception as e:
            logger.warning(f"[EntitySyncer] 世界观同步失败: {e}")
            return False


# 全局单例
entity_syncer = None


def get_entity_syncer(db=None):
    """获取实体同步器实例"""
    global entity_syncer
    if entity_syncer is None and db is not None:
        entity_syncer = EntitySyncer(db)
    return entity_syncer
