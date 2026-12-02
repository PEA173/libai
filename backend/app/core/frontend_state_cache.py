"""
V15.0 前端状态缓存服务（Frontend State Cache）

接收并缓存前端通过 WebSocket 上报的：
1. 页面能力注册表快照（registry_data）— 36 个页面的能力矩阵 + mounted 状态
2. 当前页面状态（page_state）— 当前页面的实时 stateFields
3. 当前活跃页面路由（active_page）— 用户正在查看的页面

Agent Loop 的 _inject_agent_context() 从本缓存读取数据，
注入到 system prompt 中，让 Agent 能"感知"前端界面状态。

数据流：
  前端 pageCapabilityRegistry.toJSON()
    → WebSocket registry_data 事件
    → 本缓存 update_registry()
    → _inject_agent_context() 读取 → system prompt

  前端 agentCommandDispatcher._sendPageState()
    → WebSocket page_state 事件
    → 本缓存 update_page_state()
    → _inject_agent_context() 读取 → system prompt
"""
import logging
import time
from typing import Dict, List, Optional, Any

logger = logging.getLogger(__name__)


class FrontendStateCache:
    """
    全局单例：前端状态缓存。

    线程安全说明：
    - 所有写操作通过 asyncio 事件循环串行执行（WebSocket handler 在同一个 loop 中）
    - 读操作是快照读取，不需要锁
    """

    _instance: Optional["FrontendStateCache"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True

        # 注册表快照：前端 toJSON() 的完整输出
        # 格式: List[{routePattern, pageName, module, capabilities: [{id, description, type, permission}], mounted}]
        self._registry_snapshot: List[Dict[str, Any]] = []

        # 当前页面状态：最新一次 page_state 上报的 fields
        # 格式: {field_name: value, ...}
        self._current_page_state: Dict[str, Any] = {}

        # P2-A: 心流状态数据（独立存储，避免被 update_page_state 重新赋值擦除）
        # 格式: {flow_index, blocker_index, typing_speed, pause_duration}
        self._flow_state: Dict[str, Any] = {}

        # 当前活跃页面路由
        self._active_page: str = ""

        # 当前活跃小说 ID
        self._active_novel_id: int = 0

        # 时间戳
        self._registry_updated_at: float = 0.0
        self._page_state_updated_at: float = 0.0

        logger.info("[FrontendStateCache] 初始化完成")

    # ============================================================
    # 写操作（由 WebSocket handler 调用）
    # ============================================================

    def update_registry(self, pages: List[Dict[str, Any]]) -> None:
        """
        更新注册表快照。前端上报 registry_data 事件时调用。

        Args:
            pages: pageCapabilityRegistry.toJSON() 的输出数组
        """
        self._registry_snapshot = pages
        self._registry_updated_at = time.time()
        mounted_count = sum(1 for p in pages if p.get("mounted", False))
        total_caps = sum(len(p.get("capabilities", [])) for p in pages)
        logger.info(
            f"[FrontendStateCache] 注册表更新: "
            f"{len(pages)} 页面, {mounted_count} 已挂载, {total_caps} 能力"
        )

    def update_page_state(
        self,
        fields: List[Dict[str, Any]],
        current_page: str = "",
    ) -> None:
        """
        更新当前页面状态。前端上报 page_state 事件时调用。

        Args:
            fields: PageStateField 数组 [{name, type, description, value}]
            current_page: 当前页面路由
        """
        # 转换为 {name: value} 字典
        self._current_page_state = {
            f["name"]: f.get("value") for f in fields if "name" in f
        }
        if current_page:
            self._active_page = current_page
        self._page_state_updated_at = time.time()
        logger.debug(
            f"[FrontendStateCache] 页面状态更新: "
            f"page={current_page}, fields={len(fields)}"
        )

    def update_active_context(self, active_page: str = "", novel_id: int = 0) -> None:
        """
        更新活跃页面/小说（由 user_sensory_sync 事件调用）。

        Args:
            active_page: 当前路由路径
            novel_id: 当前小说 ID
        """
        if active_page:
            self._active_page = active_page
        if novel_id:
            self._active_novel_id = novel_id

    def update_flow_state(
        self,
        flow_index: float = 0.0,
        blocker_index: float = 0.0,
        typing_speed: float = 0.0,
        pause_duration: int = 0,
    ) -> None:
        """
        更新心流状态数据（由 user_sensory_sync 事件调用）。

        Args:
            flow_index: 心流指数 (0.0-1.0)
            blocker_index: 阻碍指数 (0.0-1.0)
            typing_speed: 打字速度 (字符/秒)
            pause_duration: 停顿时长 (毫秒)
        """
        self._flow_state["flow_index"] = flow_index
        self._flow_state["blocker_index"] = blocker_index
        self._flow_state["typing_speed"] = typing_speed
        self._flow_state["pause_duration"] = pause_duration

    def get_flow_state(self) -> Dict[str, Any]:
        """获取心流状态数据"""
        return dict(self._flow_state)

    # ============================================================
    # 读操作（由 _inject_agent_context 和 copilot_bridge 调用）
    # ============================================================

    def get_active_page(self) -> str:
        """获取当前活跃页面路由"""
        return self._active_page

    def get_active_novel_id(self) -> int:
        """获取当前活跃小说 ID"""
        return self._active_novel_id

    def get_current_page_state(self) -> Dict[str, Any]:
        """获取当前页面状态快照"""
        return dict(self._current_page_state)

    def get_mounted_pages(self) -> List[Dict[str, Any]]:
        """获取所有已挂载的页面列表"""
        return [p for p in self._registry_snapshot if p.get("mounted", False)]

    def get_page_capabilities(self, route_pattern: str = "") -> List[Dict[str, Any]]:
        """
        获取指定页面的能力列表。
        如果 route_pattern 为空，返回当前活跃页面的能力。
        """
        target = route_pattern or self._active_page
        if not target:
            return []

        for page in self._registry_snapshot:
            pattern = page.get("routePattern", "")
            if pattern and self._route_matches(pattern, target):
                return page.get("capabilities", [])
        return []

    def build_frontend_context_block(self) -> str:
        """
        构建 system prompt 中的"前端感知"文本块。
        由 creative_agent_loop._inject_agent_context() 调用。

        返回格式化的字符串，可直接拼接到 system_parts 中。
        """
        parts = []

        # 1. 当前活跃页面
        if self._active_page:
            parts.append(f"- 用户当前页面: {self._active_page}")
        else:
            parts.append("- 用户当前页面: 未知（前端未上报）")

        # 2. 当前小说
        if self._active_novel_id:
            parts.append(f"- 当前聚焦小说: #{self._active_novel_id}")

        # 3. 已挂载页面概览
        mounted = self.get_mounted_pages()
        if mounted:
            module_groups: Dict[str, List[str]] = {}
            for p in mounted:
                mod = p.get("module", "unknown")
                name = p.get("pageName", "?")
                module_groups.setdefault(mod, []).append(name)

            module_summary = ", ".join(
                f"{mod}({len(pages)}页)"
                for mod, pages in sorted(module_groups.items())
            )
            parts.append(f"- 已挂载页面: {len(mounted)} 个 [{module_summary}]")
        else:
            parts.append("- 已挂载页面: 无（前端尚未上报注册表）")

        # 4. 当前页面能力（如果当前页面有注册能力）
        current_caps = self.get_page_capabilities()
        if current_caps:
            cap_descs = [
                f"  - {c['id']}: {c.get('description', '')} [{c.get('permission', 'auto')}]"
                for c in current_caps[:10]  # 限制最多 10 个，避免 prompt 过长
            ]
            parts.append(f"- 当前页面可用操作 ({len(current_caps)}):\n" + "\n".join(cap_descs))

        # 5. 当前页面状态字段
        if self._current_page_state:
            state_descs = [
                f"  - {k}: {v}"
                for k, v in list(self._current_page_state.items())[:8]
            ]
            parts.append(f"- 当前页面状态:\n" + "\n".join(state_descs))

        # 6. 前端操作工具提示
        parts.append(
            "- 前端操作工具: navigate_to_page, read_page_state, "
            "execute_page_action, insert_text, fill_form, trigger_workflow, "
            "query_frontend_registry"
        )

        if not parts:
            return ""

        return "\n== 前端界面感知 ==\n" + "\n".join(parts)

    def get_stats(self) -> Dict[str, Any]:
        """获取缓存统计信息（供 API 调试用）"""
        return {
            "registry_pages": len(self._registry_snapshot),
            "registry_mounted": sum(1 for p in self._registry_snapshot if p.get("mounted")),
            "registry_updated_at": self._registry_updated_at,
            "active_page": self._active_page,
            "active_novel_id": self._active_novel_id,
            "page_state_fields": len(self._current_page_state),
            "page_state_updated_at": self._page_state_updated_at,
        }

    # ============================================================
    # 内部工具
    # ============================================================

    @staticmethod
    def _route_matches(pattern: str, path: str) -> bool:
        """
        简单的路由模式匹配。
        '/books/:id/detail' 匹配 '/books/123/detail'
        """
        if pattern == path:
            return True
        pattern_parts = pattern.strip("/").split("/")
        path_parts = path.strip("/").split("/")
        if len(pattern_parts) != len(path_parts):
            return False
        for pp, rp in zip(pattern_parts, path_parts):
            if pp.startswith(":"):
                continue  # 动态参数，匹配任意
            if pp != rp:
                return False
        return True


# 全局单例
frontend_state_cache = FrontendStateCache()
