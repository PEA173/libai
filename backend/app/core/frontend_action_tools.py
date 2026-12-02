"""
V15.0 前端操作工具集（Frontend Action Tools）

对标 Agent 全功能打通方案 §二/§五：
  新增 6 个前端操作工具，让 Agent 从"看得到"升级为"做得到"。

工具清单：
  1. navigate_to_page    — 导航到指定页面
  2. read_page_state     — 读取页面状态快照
  3. execute_page_action — 执行页面操作
  4. insert_text         — 向编辑器插入文本
  5. fill_form           — 填充表单
  6. query_frontend_registry — 查询前端能力注册表

工作原理：
  后端工具 → WebSocket 下行命令 → 前端命令分发器 → Store Action → WebSocket 上行结果
  通过 _pending_commands 字典维护 commandId → asyncio.Future 映射，实现异步等待。
"""

import asyncio
import logging
import time
import uuid
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# ============================================================
# 待确认命令队列（commandId → Future）
# ============================================================

_pending_commands: Dict[str, asyncio.Future] = {}


async def _send_and_wait(
    ws_manager,
    action: str,
    payload: dict,
    timeout: float = 30.0,
) -> dict:
    """
    通过 WebSocket 向前端发送命令并异步等待结果。

    Args:
        ws_manager: WebSocket 连接管理器（proactive_system 或等效对象）
        action: 下行命令 action
        payload: 命令载荷
        timeout: 等待超时（秒）

    Returns:
        前端回传的结果字典
    """
    command_id = f"cmd_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"

    # 创建 Future 等待前端回传
    loop = asyncio.get_event_loop()
    future = loop.create_future()
    _pending_commands[command_id] = future

    # 构建下行命令
    command = {
        "action": action,
        "commandId": command_id,
        **payload,
    }

    try:
        # 通过 WebSocket 广播下发命令（使用 broadcast_raw，与 proactive_system 兼容）
        if ws_manager:
            clients = getattr(ws_manager, "_connections", getattr(ws_manager, "_clients", None))
            if clients is not None and len(clients) == 0:
                logger.warning("[FrontendActionTools] 当前无活跃客户端连接，无法派发前端操作命令")
                return {"success": False, "error": "当前无活动前端客户端连接，动作无法派发", "page_loaded": False}
            await ws_manager.broadcast_raw(command)
        else:
            logger.warning("[FrontendActionTools] WebSocket 管理器不可用")
            return {"success": False, "error": "WebSocket 未连接", "page_loaded": False}

        # 异步等待前端回传结果
        result = await asyncio.wait_for(future, timeout=timeout)
        return result

    except asyncio.TimeoutError:
        logger.warning(f"[FrontendActionTools] 命令超时 ({timeout}s): {action} ({command_id})")
        return {"success": False, "error": f"前端响应超时 ({timeout}s)", "commandId": command_id}

    except Exception as e:
        logger.error(f"[FrontendActionTools] 命令异常: {action} - {e}")
        return {"success": False, "error": str(e), "commandId": command_id}

    finally:
        _pending_commands.pop(command_id, None)


def resolve_command(command_id: str, result: dict):
    """
    前端回传结果时调用，唤醒等待的 Future。

    由 WebSocket Handler 在收到 action_result 事件时调用。
    """
    future = _pending_commands.get(command_id)
    if future and not future.done():
        future.set_result(result)
        logger.debug(f"[FrontendActionTools] 命令完成: {command_id}")
    else:
        logger.debug(f"[FrontendActionTools] 未找到等待中的命令: {command_id}")


# ============================================================
# 7 个前端操作工具
# ============================================================

async def navigate_to_page(
    path: str,
    label: str = "",
    wait_for_load: bool = True,
    timeout: float = 12.0,
) -> dict:
    """
    工具 1: 可视化导航到指定页面（带虚拟光标提示与新页面元素快照）

    Args:
        path: 目标路由路径，如 "/ranking"、"/incubate"、"/books/123/detail"
        label: 给用户看的简短中文动作说明，如 "正在前往「AI 扫榜」"
        wait_for_load: 是否等待页面加载完成
        timeout: 超时秒数
    """
    from app.services.proactive_conversation import proactive_system

    result = await _send_and_wait(
        ws_manager=proactive_system,
        action="ui_visual_navigate",
        payload={
            "targetPage": path,
            "label": label,
            "waitForLoad": wait_for_load,
        },
        timeout=timeout,
    )

    is_success = bool(result.get("success", False))
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    return {
        "success": is_success,
        "action": "a2ui",
        "a2ui_type": "navigate",
        "target_path": path,
        "navigated_to": data.get("route") or (path if is_success else None),
        "page_loaded": is_success,
        "snapshot": data.get("snapshot") if is_success else None,
        "error": result.get("error") if not is_success else None,
    }


async def read_page_state(
    target_page: str = "",
    fields: list = None,
    timeout: float = 10.0,
) -> dict:
    """
    工具 2: 读取页面状态快照

    Args:
        target_page: 目标页面路由（空字符串表示当前页面）
        fields: 指定读取的字段名列表（空表示全部）
        timeout: 超时秒数
    """
    from app.services.proactive_conversation import proactive_system

    result = await _send_and_wait(
        ws_manager=proactive_system,
        action="page_query",
        payload={
            "targetPage": target_page,
            "queryType": "fields",
            "fields": fields or [],
        },
        timeout=timeout,
    )

    return result


async def execute_page_action(
    capability_id: str,
    data: dict = None,
    target_page: str = "",
    timeout: float = 15.0,
) -> dict:
    """
    工具 3: 执行页面操作

    Args:
        capability_id: 能力 ID，如 "editor.insert_text"
        data: 操作参数
        target_page: 目标页面（可选）
        timeout: 超时秒数
    """
    from app.services.proactive_conversation import proactive_system

    result = await _send_and_wait(
        ws_manager=proactive_system,
        action="page_action",
        payload={
            "capabilityId": capability_id,
            "data": data or {},
            "targetPage": target_page,
        },
        timeout=timeout,
    )

    return result


async def insert_text(
    text: str,
    mode: str = "append",
    position: int = 0,
    timeout: float = 10.0,
) -> dict:
    """
    工具 4: 向编辑器插入文本

    Args:
        text: 要插入的文本内容
        mode: 插入模式 (append/cursor/replace/prepend)
        position: 插入位置（mode=cursor 时使用）
        timeout: 超时秒数
    """
    from app.services.proactive_conversation import proactive_system

    result = await _send_and_wait(
        ws_manager=proactive_system,
        action="text_insert",
        payload={
            "data": {
                "text": text,
                "mode": mode,
                "position": position,
            },
        },
        timeout=timeout,
    )

    return result


async def fill_form(
    form_id: str,
    fields: dict = None,
    timeout: float = 10.0,
) -> dict:
    """
    工具 5: 填充表单

    Args:
        form_id: 表单标识
        fields: 字段名→值映射
        timeout: 超时秒数
    """
    from app.services.proactive_conversation import proactive_system

    result = await _send_and_wait(
        ws_manager=proactive_system,
        action="form_fill",
        payload={
            "data": {
                "form_id": form_id,
                "fields": fields or {},
            },
        },
        timeout=timeout,
    )

    return result


async def query_frontend_registry(
    query_type: str = "all",
    goal: str = "",
    timeout: float = 10.0,
) -> dict:
    """
    工具 7: 查询前端能力注册表

    Args:
        query_type: 查询类型 (all/current_page/search_capability)
        goal: 搜索目标（query_type=search_capability 时使用）
        timeout: 超时秒数
    """
    from app.services.proactive_conversation import proactive_system

    result = await _send_and_wait(
        ws_manager=proactive_system,
        action="registry_query",
        payload={
            "queryType": query_type,
            "goal": goal,
        },
        timeout=timeout,
    )

    return result


async def ui_plan_workflow(
    goal: str,
    steps: list = None,
    current_step: int = 0,
    timeout: float = 8.0,
) -> dict:
    """声明或更新当前 AI 动态制定的跨页面自动操作计划，在软件界面点亮可视化接管态与步骤进度。"""
    from app.services.proactive_conversation import proactive_system

    return await _send_and_wait(
        ws_manager=proactive_system,
        action="ui_plan",
        payload={
            "goal": goal,
            "steps": steps or [],
            "currentStep": current_step,
        },
        timeout=timeout,
    )


async def ui_inspect_page(
    label: str = "",
    timeout: float = 10.0,
) -> dict:
    """扫描当前可见页面的按钮、标签页、输入框与链接，供 AI 根据不同任务自主决定下一步操作。"""
    from app.services.proactive_conversation import proactive_system

    return await _send_and_wait(
        ws_manager=proactive_system,
        action="ui_inspect",
        payload={"label": label},
        timeout=timeout,
    )


async def ui_click_element(
    target: str,
    label: str = "",
    timeout: float = 12.0,
) -> dict:
    """在界面上高亮并滑入 AI 虚拟光标，点击任意可见按钮、标签页、卡片或菜单项。"""
    from app.services.proactive_conversation import proactive_system

    return await _send_and_wait(
        ws_manager=proactive_system,
        action="ui_click",
        payload={
            "target": target,
            "label": label,
        },
        timeout=timeout,
    )


async def ui_type_text(
    target: str,
    text: str,
    label: str = "",
    press_enter: bool = False,
    timeout: float = 12.0,
) -> dict:
    """在界面上高亮并滑入 AI 虚拟光标，向指定输入框/文本域填写内容。"""
    from app.services.proactive_conversation import proactive_system

    return await _send_and_wait(
        ws_manager=proactive_system,
        action="ui_type",
        payload={
            "target": target,
            "text": text,
            "label": label,
            "pressEnter": press_enter,
        },
        timeout=timeout,
    )


async def ui_finish_workflow(
    summary: str = "",
    timeout: float = 8.0,
) -> dict:
    """结束本次可视化 AI 自动操作，关闭接管呼吸边框、虚拟光标与底部控制胶囊。"""
    from app.services.proactive_conversation import proactive_system

    return await _send_and_wait(
        ws_manager=proactive_system,
        action="ui_finish",
        payload={"summary": summary},
        timeout=timeout,
    )


# ============================================================
# 工具注册入口（在 startup_event 中调用）
# ============================================================

def initialize_frontend_action_tools():
    """
    将前端操作与可视化自动编排工具注册到 AgentToolRegistry。
    在 FastAPI startup_event 中调用。
    """
    from app.core.agent_tool_registry import AgentToolRegistry

    logger.info("[FrontendActionTools] 开始注册前端可视化操作工具...")

    # 1. navigate_to_page
    AgentToolRegistry.register_tool(
        name="navigate_to_page",
        description="可视化导航到软件内任意页面（显示 AI 虚拟光标与动作说明，并返回新页面的可操作元素列表）",
        func=navigate_to_page,
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "目标路由路径，如 /ranking、/incubate、/fusion、/chapters/123、/cover、/settings"},
                "label": {"type": "string", "default": "", "description": "展示给用户的中文动作说明，如「正在前往 AI 扫榜」"},
                "wait_for_load": {"type": "boolean", "default": True, "description": "是否等待页面加载"},
                "timeout": {"type": "number", "default": 12.0, "description": "超时秒数"},
            },
            "required": ["path"],
        },
        category="frontend",
    )

    # 2. read_page_state
    AgentToolRegistry.register_tool(
        name="read_page_state",
        description="读取前端页面当前状态快照（Store 数据摘要，非截图）",
        func=read_page_state,
        schema={
            "type": "object",
            "properties": {
                "target_page": {"type": "string", "default": "", "description": "目标页面路由（空=当前页面）"},
                "fields": {"type": "array", "items": {"type": "string"}, "default": [], "description": "指定字段列表"},
                "timeout": {"type": "number", "default": 10.0},
            },
        },
        category="frontend",
    )

    # 3. execute_page_action
    AgentToolRegistry.register_tool(
        name="execute_page_action",
        description="在前端页面执行指定能力操作（需用户确认的 mutation 操作会弹出确认框）",
        func=execute_page_action,
        schema={
            "type": "object",
            "properties": {
                "capability_id": {"type": "string", "description": "能力 ID，如 editor.insert_text"},
                "data": {"type": "object", "default": {}, "description": "操作参数"},
                "target_page": {"type": "string", "default": "", "description": "目标页面"},
                "timeout": {"type": "number", "default": 15.0},
            },
            "required": ["capability_id"],
        },
        category="frontend",
    )

    # 4. insert_text
    AgentToolRegistry.register_tool(
        name="insert_text",
        description="向编辑器插入文本（受心流保护锁约束：30秒内打字时排队等待）",
        func=insert_text,
        schema={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要插入的文本内容"},
                "mode": {"type": "string", "default": "append", "enum": ["append", "cursor", "replace", "prepend"], "description": "插入模式"},
                "position": {"type": "integer", "default": 0, "description": "插入位置（mode=cursor时）"},
                "timeout": {"type": "number", "default": 10.0},
            },
            "required": ["text"],
        },
        category="frontend",
    )

    # 5. fill_form
    AgentToolRegistry.register_tool(
        name="fill_form",
        description="填充前端表单字段（需用户确认）",
        func=fill_form,
        schema={
            "type": "object",
            "properties": {
                "form_id": {"type": "string", "description": "表单标识"},
                "fields": {"type": "object", "default": {}, "description": "字段名→值映射"},
                "timeout": {"type": "number", "default": 10.0},
            },
            "required": ["form_id"],
        },
        category="frontend",
    )

    # 6. query_frontend_registry
    AgentToolRegistry.register_tool(
        name="query_frontend_registry",
        description="查询前端页面能力注册表（发现可用页面和能力）",
        func=query_frontend_registry,
        schema={
            "type": "object",
            "properties": {
                "query_type": {
                    "type": "string",
                    "default": "all",
                    "enum": ["all", "current_page", "search_capability"],
                    "description": "查询类型",
                },
                "goal": {"type": "string", "default": "", "description": "搜索目标关键词"},
                "timeout": {"type": "number", "default": 10.0},
            },
        },
        category="frontend",
    )

    # 7. ui_plan_workflow
    AgentToolRegistry.register_tool(
        name="ui_plan_workflow",
        description="开启或更新「可视化 AI 自动操作」动态流程计划（根据当前任务自主制定步骤，点亮界面接管边框、步骤进度条与一键停止接管按钮；每推进到下一步也可调用更新 current_step）",
        func=ui_plan_workflow,
        schema={
            "type": "object",
            "properties": {
                "goal": {"type": "string", "description": "本次跨页面自动操作的总体目标（中文简述）"},
                "steps": {"type": "array", "items": {"type": "string"}, "description": "AI 根据任务自主制定的步骤列表（2-8步）"},
                "current_step": {"type": "integer", "default": 0, "description": "当前正在执行的步骤索引（从 0 开始）"},
            },
            "required": ["goal", "steps"],
        },
        category="frontend",
    )

    # 8. ui_inspect_page
    AgentToolRegistry.register_tool(
        name="ui_inspect_page",
        description="动态扫描当前可见页面的按钮、标签页、输入框与链接，用于跨页面自动操作时识别下一步可点/可填位置",
        func=ui_inspect_page,
        schema={
            "type": "object",
            "properties": {
                "label": {"type": "string", "default": "", "description": "展示给用户的中文动作说明"},
            },
        },
        category="frontend",
    )

    # 9. ui_click_element
    AgentToolRegistry.register_tool(
        name="ui_click_element",
        description="可视化定位并点击当前页面上任意按钮、标签页、卡片或菜单项（自动滚屏高亮目标并滑入 AI 虚拟光标与中文动作气泡）",
        func=ui_click_element,
        schema={
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "目标元素的文字、aria-label 或 data-ai-target（可从 ui_inspect_page 获取）"},
                "label": {"type": "string", "default": "", "description": "展示给用户的中文动作说明，如「正在点击『选书开启百书熔炉』」"},
            },
            "required": ["target"],
        },
        category="frontend",
    )

    # 10. ui_type_text
    AgentToolRegistry.register_tool(
        name="ui_type_text",
        description="可视化定位并向当前页面任意输入框或文本域填入内容（自动高亮输入框并滑入 AI 虚拟光标与中文动作气泡）",
        func=ui_type_text,
        schema={
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "输入框的占位符、标签文字或 data-ai-target"},
                "text": {"type": "string", "description": "要填入的文本内容"},
                "label": {"type": "string", "default": "", "description": "展示给用户的中文动作说明，如「正在填入书名/搜索关键词」"},
                "press_enter": {"type": "boolean", "default": False, "description": "填完后是否自动按回车提交"},
            },
            "required": ["target", "text"],
        },
        category="frontend",
    )

    # 11. ui_finish_workflow
    AgentToolRegistry.register_tool(
        name="ui_finish_workflow",
        description="结束可视化 AI 自动操作并关闭接管边框、虚拟光标与底部控制条（完成跨页面任务后务必调用）",
        func=ui_finish_workflow,
        schema={
            "type": "object",
            "properties": {
                "summary": {"type": "string", "default": "", "description": "简短完成说明"},
            },
        },
        category="frontend",
    )

    stats = AgentToolRegistry.get_stats()
    logger.info(
        f"[FrontendActionTools] 11 个前端可视化操作工具注册完成，"
        f"总计 {stats['total_tools']} 个工具，"
        f"分类: {stats['categories']}"
    )
