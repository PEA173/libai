"""
V15.0 页面能力注册表 — Agent 前端操作工具集

Agent 通过此注册表了解前端 31 个页面的能力，
并通过 WebSocket 命令前端执行导航、查询、操作。

能力类型:
  - query: 只读查询 (自动执行)
  - mutation: 数据修改 (需确认)
  - navigation: 页面跳转 (自动执行)
  - ui_control: UI 控制 (需确认)

权限级别:
  - auto: Agent 可自主执行
  - confirm: 需用户确认
  - forbidden: 禁止 Agent 执行
"""

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class CapabilityType(Enum):
    """能力类型"""
    QUERY = "query"               # 只读查询
    MUTATION = "mutation"         # 数据修改
    NAVIGATION = "navigation"     # 页面跳转
    UI_CONTROL = "ui_control"     # UI 控制


class PermissionLevel(Enum):
    """权限级别"""
    AUTO = "auto"                 # 自动执行
    CONFIRM = "confirm"           # 需确认
    FORBIDDEN = "forbidden"       # 禁止


@dataclass
class PageCapability:
    """单个页面能力声明"""
    name: str                                     # 能力名 (如 "query_chapters")
    description: str                              # 能力描述
    cap_type: CapabilityType                      # 能力类型
    permission: PermissionLevel = PermissionLevel.AUTO
    parameters: Dict[str, Any] = field(default_factory=dict)  # 参数 schema
    returns: str = ""                             # 返回值描述


@dataclass
class PageRegistration:
    """页面注册信息"""
    route: str                                    # 前端路由路径
    name: str                                     # 页面名称
    module: str                                   # 所属模块
    capabilities: List[PageCapability] = field(default_factory=list)
    description: str = ""


class PageCapabilityRegistry:
    """
    V15.0 页面能力注册表

    Agent 通过此注册表:
    1. 了解所有页面及其能力
    2. 生成工具定义供 LLM 选择
    3. 将 LLM 的工具调用转化为前端 WebSocket 命令
    """

    def __init__(self):
        self._pages: Dict[str, PageRegistration] = {}
        self._capabilities: Dict[str, PageCapability] = {}  # name → capability
        self._command_handlers: Dict[str, Callable] = {}     # command → handler

    # --------------------------------------------------------
    # 注册
    # --------------------------------------------------------

    def register_page(self, page: PageRegistration):
        """注册页面及其能力"""
        self._pages[page.route] = page
        for cap in page.capabilities:
            self._capabilities[cap.name] = cap
            logger.debug(f"[CapabilityRegistry] 注册能力: {cap.name} → {page.route}")
        logger.info(
            f"[CapabilityRegistry] 注册页面: {page.route} "
            f"({len(page.capabilities)} 个能力)"
        )

    def register_command_handler(self, command: str, handler: Callable):
        """注册 WebSocket 命令处理器"""
        self._command_handlers[command] = handler

    # --------------------------------------------------------
    # 查询
    # --------------------------------------------------------

    def get_page(self, route: str) -> Optional[PageRegistration]:
        """获取页面注册信息"""
        return self._pages.get(route)

    def get_capability(self, name: str) -> Optional[PageCapability]:
        """获取能力定义"""
        return self._capabilities.get(name)

    def list_pages(self, module: Optional[str] = None) -> List[PageRegistration]:
        """列出所有页面 (可按模块过滤)"""
        pages = list(self._pages.values())
        if module:
            pages = [p for p in pages if p.module == module]
        return pages

    def list_capabilities(
        self,
        cap_type: Optional[CapabilityType] = None,
        permission: Optional[PermissionLevel] = None,
    ) -> List[PageCapability]:
        """列出所有能力 (可按类型/权限过滤)"""
        caps = list(self._capabilities.values())
        if cap_type:
            caps = [c for c in caps if c.cap_type == cap_type]
        if permission:
            caps = [c for c in caps if c.permission == permission]
        return caps

    # --------------------------------------------------------
    # Agent 工具生成
    # --------------------------------------------------------

    def generate_agent_tools(self) -> List[Dict]:
        """
        为 Agent Loop 生成工具定义列表
        将页面能力转化为 LLM 可理解的工具 schema
        """
        tools = []

        # 1. 导航工具 (合并所有页面的导航能力)
        nav_routes = []
        for page in self._pages.values():
            nav_routes.append({
                "route": page.route,
                "name": page.name,
                "module": page.module,
            })
        tools.append({
            "name": "navigate_to_page",
            "description": "导航到指定页面。可用页面: " + ", ".join(
                f"{p['name']}({p['route']})" for p in nav_routes[:10]
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "route": {
                        "type": "string",
                        "description": "目标页面路由路径",
                    },
                    "params": {
                        "type": "object",
                        "description": "页面参数 (如 novel_id)",
                    },
                },
                "required": ["route"],
            },
            "permission": PermissionLevel.AUTO.value,
        })

        # 2. 查询工具 (auto 权限)
        for cap in self._capabilities.values():
            if cap.permission == PermissionLevel.FORBIDDEN:
                continue

            tool = {
                "name": cap.name,
                "description": cap.description,
                "parameters": {
                    "type": "object",
                    "properties": cap.parameters,
                },
                "permission": cap.permission.value,
                "cap_type": cap.cap_type.value,
            }
            tools.append(tool)

        # 3. 通用页面查询
        tools.append({
            "name": "get_page_data",
            "description": "获取指定页面的当前数据 (只读)",
            "parameters": {
                "type": "object",
                "properties": {
                    "route": {"type": "string", "description": "页面路由"},
                    "query": {"type": "string", "description": "数据查询条件"},
                },
                "required": ["route"],
            },
            "permission": PermissionLevel.AUTO.value,
        })

        return tools

    # --------------------------------------------------------
    # 命令执行
    # --------------------------------------------------------

    async def execute_capability(
        self, capability_name: str, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        执行页面能力
        返回: {"success": bool, "data": Any, "requires_confirm": bool}
        """
        cap = self._capabilities.get(capability_name)
        if not cap:
            return {"success": False, "error": f"未知能力: {capability_name}"}

        if cap.permission == PermissionLevel.FORBIDDEN:
            return {"success": False, "error": f"能力 {capability_name} 被禁止"}

        # 需要确认的能力
        if cap.permission == PermissionLevel.CONFIRM:
            return {
                "success": True,
                "requires_confirm": True,
                "confirm_message": f"Agent 请求执行: {cap.description}",
                "capability": capability_name,
                "arguments": arguments,
            }

        # 自动执行
        handler = self._command_handlers.get(capability_name)
        if handler:
            try:
                import asyncio
                if asyncio.iscoroutinefunction(handler):
                    result = await handler(arguments)
                else:
                    result = handler(arguments)
                return {"success": True, "data": result}
            except Exception as e:
                return {"success": False, "error": str(e)}

        # 无本地处理器 → 生成 WebSocket 命令发给前端
        return {
            "success": True,
            "ws_command": {
                "action": "page_action",
                "capability": capability_name,
                "arguments": arguments,
            },
        }

    # --------------------------------------------------------
    # 统计
    # --------------------------------------------------------

    def get_stats(self) -> Dict[str, Any]:
        """获取注册表统计"""
        type_dist = {}
        for ct in CapabilityType:
            type_dist[ct.value] = sum(
                1 for c in self._capabilities.values() if c.cap_type == ct
            )

        perm_dist = {}
        for pl in PermissionLevel:
            perm_dist[pl.value] = sum(
                1 for c in self._capabilities.values() if c.permission == pl
            )

        return {
            "total_pages": len(self._pages),
            "total_capabilities": len(self._capabilities),
            "type_distribution": type_dist,
            "permission_distribution": perm_dist,
            "command_handlers": len(self._command_handlers),
        }


# ============================================================
# 预注册: 31 页面能力矩阵
# ============================================================

def _build_default_registry() -> PageCapabilityRegistry:
    """构建默认注册表 (预注册所有页面)"""
    registry = PageCapabilityRegistry()

    # ---- 创作核心模块 ----
    registry.register_page(PageRegistration(
        route="/deconstruct", name="解构引擎", module="创作核心",
        capabilities=[
            PageCapability("run_deconstruct", "运行解构分析",
                           CapabilityType.MUTATION, PermissionLevel.CONFIRM,
                           parameters={"novel_id": {"type": "integer"}}),
            PageCapability("get_deconstruct_result", "获取解构结果",
                           CapabilityType.QUERY),
        ],
    ))

    registry.register_page(PageRegistration(
        route="/outline", name="大纲管理", module="创作核心",
        capabilities=[
            PageCapability("get_outline_versions", "获取大纲版本历史",
                           CapabilityType.QUERY),
            PageCapability("update_outline", "更新大纲内容",
                           CapabilityType.MUTATION, PermissionLevel.CONFIRM),
        ],
    ))

    # ---- 叙事工程学模块 ----
    registry.register_page(PageRegistration(
        route="/narrative/foreshadow", name="伏笔追踪", module="叙事工程学",
        capabilities=[
            PageCapability("query_foreshadows", "查询伏笔清单",
                           CapabilityType.QUERY),
            PageCapability("create_foreshadow", "创建新伏笔",
                           CapabilityType.MUTATION, PermissionLevel.CONFIRM),
        ],
    ))

    registry.register_page(PageRegistration(
        route="/narrative/causality", name="因果链", module="叙事工程学",
        capabilities=[
            PageCapability("query_causality", "查询因果链",
                           CapabilityType.QUERY),
        ],
    ))

    # ---- 知识库模块 ----
    registry.register_page(PageRegistration(
        route="/knowledge", name="知识库", module="知识库",
        capabilities=[
            PageCapability("search_knowledge", "搜索知识库",
                           CapabilityType.QUERY, parameters={
                               "query": {"type": "string"},
                               "limit": {"type": "integer", "description": "返回数量"},
                           }),
        ],
    ))

    registry.register_page(PageRegistration(
        route="/chat", name="AI 对话", module="AI 助手",
        capabilities=[
            PageCapability("send_message", "发送消息到 AI",
                           CapabilityType.MUTATION, PermissionLevel.CONFIRM),
            PageCapability("get_chat_history", "获取聊天历史",
                           CapabilityType.QUERY),
        ],
    ))

    registry.register_page(PageRegistration(
        route="/group-chat", name="多模型群聊", module="AI 助手",
        capabilities=[
            PageCapability("get_group_status", "获取群聊状态",
                           CapabilityType.QUERY),
        ],
    ))

    # ---- 市场模块 ----
    registry.register_page(PageRegistration(
        route="/ranking", name="排行榜", module="市场",
        capabilities=[
            PageCapability("get_ranking", "获取排行榜数据",
                           CapabilityType.QUERY, parameters={
                               "platform": {"type": "string"},
                               "genre": {"type": "string"},
                           }),
            PageCapability("generate_trend_report", "生成趋势报告",
                           CapabilityType.QUERY),
        ],
    ))

    registry.register_page(PageRegistration(
        route="/discovery", name="发现", module="市场",
        capabilities=[
            PageCapability("search_books", "搜索书籍",
                           CapabilityType.QUERY, parameters={
                               "query": {"type": "string"},
                           }),
        ],
    ))

    # ---- 系统模块 ----
    registry.register_page(PageRegistration(
        route="/settings", name="系统设置", module="系统",
        capabilities=[
            PageCapability("get_settings", "获取系统设置",
                           CapabilityType.QUERY),
            PageCapability("update_settings", "更新系统设置",
                           CapabilityType.MUTATION, PermissionLevel.FORBIDDEN),
        ],
    ))

    registry.register_page(PageRegistration(
        route="/billing", name="结算中心", module="系统",
        capabilities=[
            PageCapability("get_billing_stats", "获取结算统计",
                           CapabilityType.QUERY),
        ],
    ))

    # 其余页面以简化方式注册 (导航-only)
    simple_pages = [
        ("/novel", "小说管理", "创作核心"),
        ("/book", "书籍管理", "创作核心"),
        ("/guard", "ProseForge 守卫", "创作核心"),
        ("/presets", "预设管理", "系统"),
        ("/search", "全局搜索", "系统"),
        ("/meme", "梗库", "知识库"),
        ("/policy", "策略管理", "系统"),
        ("/ollama", "Ollama 管理", "系统"),
        ("/cognitive", "认知记忆", "AI 助手"),
        ("/v13-features", "时空图谱", "叙事工程学"),
    ]
    for route, name, module in simple_pages:
        registry.register_page(PageRegistration(
            route=route, name=name, module=module,
            capabilities=[],
        ))

    return registry


# ============================================================
# 全局单例
# ============================================================

_registry_instance: Optional[PageCapabilityRegistry] = None


def get_capability_registry() -> PageCapabilityRegistry:
    """获取全局能力注册表单例"""
    global _registry_instance
    if _registry_instance is None:
        _registry_instance = _build_default_registry()
    return _registry_instance


def reset_capability_registry():
    """重置能力注册表"""
    global _registry_instance
    _registry_instance = None
