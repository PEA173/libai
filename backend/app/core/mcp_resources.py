"""
V17 MCP Resources — 轻量化 Model Context Protocol 资源层

将世界观/角色/大纲/伏笔抽象为标准只读资源，Agent 通过统一接口获取结构化 Markdown，
无需编写 SQL 查询。

设计理念（借鉴 Claude Code MCP）：
  - Resource = 只读数据源 + Markdown 格式化
  - 不引入 node-mcp 依赖，用 FastAPI/aiosqlite 原生实现
  - 统一接口: list_resources(novel_id) → 概要列表
  - 统一接口: get_resource(novel_id, resource_type, resource_id) → 详情 Markdown
"""

import json
import logging
from typing import Callable, Optional

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class MCPResource(BaseModel):
    """MCP 资源定义（开闭原则：通过 register() 扩展新资源类型）

    每种资源类型注册一对异步处理器：
      - list_handler: async (novel_id) -> str  列出该类型全部资源概要
      - get_handler:  async (novel_id, resource_id) -> str  获取单个资源详情
    """
    resource_type: str = Field(description="资源类型标识")
    description: str = Field(default="", description="资源类型描述")
    list_handler: Optional[Callable] = Field(default=None, description="列表处理器")
    get_handler: Optional[Callable] = Field(default=None, description="详情处理器")


class MCPResourceManager:
    """MCP 资源管理器（单例）"""

    _instance: Optional["MCPResourceManager"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    # 默认资源类型（向后兼容；register() 会同步此列表）
    RESOURCE_TYPES = ["world_setting", "character", "outline", "foreshadowing", "item_trajectory"]

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True
        self._resources: dict[str, MCPResource] = {}
        # I-5: 通过 register() 注册默认资源类型（开闭原则，替代硬编码）
        self.register(
            "world_setting",
            list_handler=self._list_world_settings,
            get_handler=self._get_world_setting,
            description="世界观设定",
        )
        self.register(
            "character",
            list_handler=self._list_characters,
            get_handler=self._get_character,
            description="角色",
        )
        self.register(
            "outline",
            list_handler=self._list_outlines,
            get_handler=self._get_outline,
            description="大纲",
        )
        self.register(
            "foreshadowing",
            list_handler=self._list_foreshadowings,
            get_handler=self._get_foreshadowing,
            description="伏笔",
        )
        self.register(
            "item_trajectory",
            list_handler=self._list_item_trajectories,
            get_handler=self._get_item_trajectory,
            description="物品轨迹",
        )

    def register(
        self,
        resource_type: str,
        list_handler: Optional[Callable] = None,
        get_handler: Optional[Callable] = None,
        description: str = "",
    ):
        """注册一种新的资源类型（开闭原则扩展点）

        Args:
            resource_type: 资源类型标识
            list_handler: 异步列表处理器 async (novel_id) -> str
            get_handler:  异步详情处理器 async (novel_id, resource_id) -> str
            description:  资源类型描述
        """
        self._resources[resource_type] = MCPResource(
            resource_type=resource_type,
            description=description,
            list_handler=list_handler,
            get_handler=get_handler,
        )
        # 保持 RESOURCE_TYPES 类属性同步（向后兼容）
        if resource_type not in MCPResourceManager.RESOURCE_TYPES:
            MCPResourceManager.RESOURCE_TYPES.append(resource_type)
        logger.info(f"[MCP] 注册资源类型: {resource_type} ({description})")

    async def _get_db(self):
        from app.core.database import get_standalone_db
        return await get_standalone_db()

    # ============================================================
    # 资源查询接口（对外接口保持不变）
    # ============================================================

    async def list_resources(self, novel_id: int, resource_type: str = "") -> str:
        """列出指定小说的所有资源（概要），返回 Markdown"""
        if resource_type:
            if resource_type not in self._resources:
                return f"错误: 未知资源类型 '{resource_type}'"
            return await self._list_single_type(novel_id, resource_type)
        # 列出所有类型
        parts = [f"# 小说 #{novel_id} 资源总览\n"]
        for rtype in self._resources:
            summary = await self._list_single_type(novel_id, rtype)
            if summary.strip():
                parts.append(summary)
        return "\n---\n".join(parts)

    async def get_resource(
        self, novel_id: int, resource_type: str, resource_id: int
    ) -> str:
        """获取单个资源的详情，返回 Markdown"""
        resource = self._resources.get(resource_type)
        if not resource or not resource.get_handler:
            return f"错误: 未知资源类型 '{resource_type}'"
        return await resource.get_handler(novel_id, resource_id)

    # ============================================================
    # 世界观设定
    # ============================================================

    async def _list_world_settings(self, novel_id: int) -> str:
        db = await self._get_db()
        try:
            cursor = await db.execute(
                "SELECT id, category, name, description FROM world_settings WHERE novel_id = ? ORDER BY category, id",
                [novel_id],
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
        if not rows:
            return ""
        lines = ["## 世界观设定\n"]
        for row in rows:
            rid, category, name, desc = row
            desc_preview = (desc or "")[:80]
            lines.append(f"- **[{category}] {name}** (ID:{rid}): {desc_preview}")
        return "\n".join(lines)

    async def _get_world_setting(self, novel_id: int, resource_id: int) -> str:
        db = await self._get_db()
        try:
            cursor = await db.execute(
                "SELECT id, category, name, description, rules FROM world_settings WHERE novel_id = ? AND id = ?",
                [novel_id, resource_id],
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
        if not rows:
            return f"错误: 世界观设定 #{resource_id} 不存在"
        rid, category, name, desc, rules_json = rows[0]
        rules = []
        try:
            rules = json.loads(rules_json) if rules_json else []
        except (json.JSONDecodeError, TypeError) as exc:
            logger.debug("[mcp_resources] Suppressed: %s", exc)
        lines = [
            f"# 世界观设定: {name}",
            f"\n- **分类**: {category}",
            f"- **ID**: {rid}",
            f"\n## 描述\n{desc or '（无描述）'}",
        ]
        if rules:
            lines.append("\n## 规则")
            for i, rule in enumerate(rules, 1):
                lines.append(f"{i}. {rule}")
        return "\n".join(lines)

    # ============================================================
    # 角色
    # ============================================================

    async def _list_characters(self, novel_id: int) -> str:
        db = await self._get_db()
        try:
            cursor = await db.execute(
                "SELECT id, name, alias, description FROM characters WHERE novel_id = ? ORDER BY id",
                [novel_id],
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
        if not rows:
            return ""
        lines = ["## 角色\n"]
        for row in rows:
            rid, name, alias, desc = row
            alias_str = f"（{alias}）" if alias else ""
            desc_preview = (desc or "")[:80]
            lines.append(f"- **{name}{alias_str}** (ID:{rid}): {desc_preview}")
        return "\n".join(lines)

    async def _get_character(self, novel_id: int, resource_id: int) -> str:
        db = await self._get_db()
        try:
            cursor = await db.execute(
                "SELECT id, name, alias, description, personality, background FROM characters WHERE novel_id = ? AND id = ?",
                [novel_id, resource_id],
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
        if not rows:
            return f"错误: 角色 #{resource_id} 不存在"
        rid, name, alias, desc, personality, background = rows[0]
        lines = [
            f"# 角色档案: {name}",
            f"\n- **ID**: {rid}",
        ]
        if alias:
            lines.append(f"- **别名**: {alias}")
        lines.append(f"\n## 简介\n{desc or '（无描述）'}")
        if personality:
            lines.append(f"\n## 性格\n{personality}")
        if background:
            lines.append(f"\n## 背景\n{background}")
        return "\n".join(lines)

    # ============================================================
    # 大纲
    # ============================================================

    async def _list_outlines(self, novel_id: int) -> str:
        db = await self._get_db()
        try:
            cursor = await db.execute(
                "SELECT id, title, chapter_range, sort_order FROM outlines WHERE novel_id = ? ORDER BY sort_order, id",
                [novel_id],
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
        if not rows:
            return ""
        lines = ["## 大纲\n"]
        for row in rows:
            rid, title, chapter_range, sort_order = row
            range_str = f" [{chapter_range}]" if chapter_range else ""
            lines.append(f"- **{title}**{range_str} (ID:{rid}, 排序:{sort_order})")
        return "\n".join(lines)

    async def _get_outline(self, novel_id: int, resource_id: int) -> str:
        db = await self._get_db()
        try:
            cursor = await db.execute(
                "SELECT id, title, content, chapter_range, sort_order FROM outlines WHERE novel_id = ? AND id = ?",
                [novel_id, resource_id],
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
        if not rows:
            return f"错误: 大纲 #{resource_id} 不存在"
        rid, title, content, chapter_range, sort_order = rows[0]
        lines = [
            f"# 大纲: {title}",
            f"\n- **ID**: {rid}",
            f"- **章节范围**: {chapter_range or '未指定'}",
            f"- **排序**: {sort_order}",
            f"\n## 内容\n{content or '（无内容）'}",
        ]
        return "\n".join(lines)

    # ============================================================
    # 伏笔
    # ============================================================

    async def _list_foreshadowings(self, novel_id: int) -> str:
        db = await self._get_db()
        try:
            cursor = await db.execute(
                "SELECT id, title, category, recovery_level, status, plant_chapter FROM foreshadowings WHERE novel_id = ? ORDER BY priority DESC, id",
                [novel_id],
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
        if not rows:
            return ""
        lines = ["## 伏笔\n"]
        for row in rows:
            rid, title, category, recovery_level, status, plant_chapter = row
            status_emoji = {"planted": "🌱", "resolved": "✅", "abandoned": "❌"}.get(status, "❓")
            lines.append(
                f"- {status_emoji} **{title}** (ID:{rid}) [{category}/{recovery_level}]"
                f" 埋于:{plant_chapter or '未指定'}"
            )
        return "\n".join(lines)

    async def _get_foreshadowing(self, novel_id: int, resource_id: int) -> str:
        db = await self._get_db()
        try:
            cursor = await db.execute(
                "SELECT id, title, description, category, recovery_level, plant_chapter, resolve_chapter, status, priority "
                "FROM foreshadowings WHERE novel_id = ? AND id = ?",
                [novel_id, resource_id],
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
        if not rows:
            return f"错误: 伏笔 #{resource_id} 不存在"
        rid, title, desc, category, recovery_level, plant_chapter, resolve_chapter, status, priority = rows[0]
        lines = [
            f"# 伏笔: {title}",
            f"\n- **ID**: {rid}",
            f"- **分类**: {category}",
            f"- **回收等级**: {recovery_level}",
            f"- **状态**: {status}",
            f"- **优先级**: {priority}",
            f"- **埋设章节**: {plant_chapter or '未指定'}",
            f"- **回收章节**: {resolve_chapter or '未回收'}",
            f"\n## 描述\n{desc or '（无描述）'}",
        ]
        return "\n".join(lines)

    # ============================================================
    # 物品轨迹（事实核查引擎第5类资源）
    # ============================================================

    async def _list_item_trajectories(self, novel_id: int) -> str:
        from app.core.database import ensure_item_trajectories_table
        db = await self._get_db()
        try:
            await ensure_item_trajectories_table(db)
            cursor = await db.execute(
                "SELECT id, item_name, current_holder, current_location, status, last_chapter "
                "FROM item_trajectories WHERE novel_id = ? ORDER BY id",
                [novel_id],
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
        if not rows:
            return ""
        lines = ["## 物品轨迹\n"]
        for row in rows:
            rid, item_name, holder, location, status, last_chapter = row
            lines.append(
                f"- **{item_name}** (ID:{rid}) 持有者:{holder or '未知'}"
                f" 位置:{location or '未知'} 状态:{status}"
                f" 最后登场:{last_chapter or '未记录'}"
            )
        return "\n".join(lines)

    async def _get_item_trajectory(self, novel_id: int, resource_id: int) -> str:
        from app.core.database import ensure_item_trajectories_table
        db = await self._get_db()
        try:
            await ensure_item_trajectories_table(db)
            cursor = await db.execute(
                "SELECT id, item_name, description, current_holder, current_location, "
                "status, first_chapter, last_chapter, timeline "
                "FROM item_trajectories WHERE novel_id = ? AND id = ?",
                [novel_id, resource_id],
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()
        if not rows:
            return f"错误: 物品轨迹 #{resource_id} 不存在"
        rid, item_name, desc, holder, location, status, first_ch, last_ch, timeline_json = rows[0]
        timeline = []
        try:
            timeline = json.loads(timeline_json) if timeline_json else []
        except (json.JSONDecodeError, TypeError) as exc:
            logger.debug("[mcp_resources] Suppressed: %s", exc)
        lines = [
            f"# 物品轨迹档案: {item_name}",
            f"\n- **ID**: {rid}",
            f"- **当前持有者**: {holder or '未知'}",
            f"- **当前位置**: {location or '未知'}",
            f"- **状态**: {status}",
            f"- **首次登场**: {first_ch or '未记录'}",
            f"- **最后登场**: {last_ch or '未记录'}",
            f"\n## 描述\n{desc or '（无描述）'}",
        ]
        if timeline:
            lines.append("\n## 状态演变记录")
            for i, event in enumerate(timeline, 1):
                chapter = event.get("chapter", "?")
                holder_e = event.get("holder", "")
                location_e = event.get("location", "")
                desc_e = event.get("event", "")
                lines.append(
                    f"{i}. [章节 {chapter}] 持有者:{holder_e or '?'} 位置:{location_e or '?'} — {desc_e}"
                )
        return "\n".join(lines)

    # ============================================================
    # 内部分发
    # ============================================================

    async def _list_single_type(self, novel_id: int, resource_type: str) -> str:
        resource = self._resources.get(resource_type)
        if not resource or not resource.list_handler:
            return f"错误: 未知资源类型 '{resource_type}'"
        return await resource.list_handler(novel_id)


# 全局单例
mcp_resource_manager = MCPResourceManager()


# ============================================================
# MCP 资源工具函数（供 AgentToolRegistry 注册）
# ============================================================

async def mcp_list_resources(novel_id: int, resource_type: str = "") -> dict:
    """列出小说的创作资源（世界观/角色/大纲/伏笔），返回 Markdown 概要"""
    try:
        result = await mcp_resource_manager.list_resources(novel_id, resource_type)
        return {"markdown": result, "resource_type": resource_type or "all"}
    except Exception as e:
        logger.error(f"[MCP] list_resources 失败: {e}")
        return {"error": str(e)}


async def mcp_get_resource(novel_id: int, resource_type: str, resource_id: int) -> dict:
    """获取单个创作资源的详情，返回 Markdown"""
    try:
        result = await mcp_resource_manager.get_resource(novel_id, resource_type, resource_id)
        return {"markdown": result, "resource_type": resource_type, "resource_id": resource_id}
    except Exception as e:
        logger.error(f"[MCP] get_resource 失败: {e}")
        return {"error": str(e)}


# ============================================================
# 工具注册入口（在 startup_event 中调用）
# ============================================================

def initialize_mcp_resources_tools():
    """
    将 MCP 资源只读工具注册到 AgentToolRegistry。
    在 FastAPI startup_event 中调用，与 initialize_creative_crud_tools() 并列。

    注册 2 个只读工具：
      - mcp.list_resources: 列出小说的全部创作资源概要（Markdown）
      - mcp.get_resource:  获取单个创作资源详情（Markdown）
    两者均标记为 permission_level="READ"（只读静默，无需信任审批）。
    """
    from app.core.agent_tool_registry import AgentToolRegistry

    logger.info("[MCPResources] 开始注册 MCP 资源只读工具...")

    AgentToolRegistry.register_tool(
        name="mcp.list_resources",
        description=(
            "列出小说的创作资源（世界观/角色/大纲/伏笔/物品轨迹），返回 Markdown 概要。"
            "参数：novel_id（必填）、resource_type（可选，world_setting/character/outline/foreshadowing/item_trajectory）"
        ),
        func=mcp_list_resources,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说 ID"},
                "resource_type": {
                    "type": "string",
                    "description": "资源类型（留空返回全部）",
                    "enum": ["world_setting", "character", "outline", "foreshadowing", "item_trajectory", ""],
                },
            },
            "required": ["novel_id"],
        },
        category="mcp",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="mcp.get_resource",
        description="获取单个创作资源的详情 Markdown。参数：novel_id、resource_type、resource_id",
        func=mcp_get_resource,
        schema={
            "type": "object",
            "properties": {
                "novel_id": {"type": "integer", "description": "小说 ID"},
                "resource_type": {
                    "type": "string",
                    "enum": ["world_setting", "character", "outline", "foreshadowing", "item_trajectory"],
                },
                "resource_id": {"type": "integer", "description": "资源 ID"},
            },
            "required": ["novel_id", "resource_type", "resource_id"],
        },
        category="mcp",
        permission_level="READ",
    )

    logger.info("[MCPResources] MCP 资源只读工具注册完成（mcp.list_resources, mcp.get_resource）")
