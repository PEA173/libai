"""
V16: 内置钩子插件

为小说创作软件提供默认的钩子实现。
这些钩子在系统启动时自动注册。
"""

import asyncio
import time
from typing import Any, Dict, Optional

from loguru import logger

from app.services.hook_system import (
    HookContext,
    HookEvent,
    HookExecutionMode,
    HookFailurePolicy,
    HookResult,
    HookSystem,
    hook_system,
)


# ============================================================
# 内置钩子处理器
# ============================================================

class BuiltinHookHandlers:
    """内置钩子处理器集合"""
    
    # === 会话生命周期 ===
    
    @staticmethod
    async def on_session_start(ctx: HookContext) -> Optional[HookResult]:
        """会话开始钩子"""
        logger.debug(f"[Hook] 会话开始: session_id={ctx.session_id}")
        return None
    
    @staticmethod
    async def on_session_end(ctx: HookContext) -> Optional[HookResult]:
        """会话结束钩子"""
        logger.debug(f"[Hook] 会话结束: session_id={ctx.session_id}")
        return None
    
    # === Agent 生命周期 ===
    
    @staticmethod
    async def on_agent_start(ctx: HookContext) -> Optional[HookResult]:
        """Agent 开始处理钩子"""
        logger.debug(f"[Hook] Agent 开始处理: session_id={ctx.session_id}")
        return None
    
    @staticmethod
    async def on_agent_end(ctx: HookContext) -> Optional[HookResult]:
        """Agent 结束处理钩子"""
        logger.debug(f"[Hook] Agent 结束处理: session_id={ctx.session_id}")
        return None
    
    @staticmethod
    async def on_agent_step(ctx: HookContext) -> Optional[HookResult]:
        """Agent 每轮循环钩子"""
        # 可用于监控 Agent 循环次数
        return None
    
    # === LLM 调用 ===
    
    @staticmethod
    async def pre_llm_call(ctx: HookContext, data: Dict[str, Any]) -> Optional[HookResult]:
        """
        LLM 调用前钩子（Modifying 模式）
        
        可用于注入额外上下文、修改 prompt 等。
        """
        # 示例：注入创作相关上下文
        novel_id = ctx.novel_id
        if novel_id:
            inject = f"\n\n[当前作品 ID: {novel_id}]"
            return HookResult(
                modified_data=data,
                inject_context=inject,
            )
        
        return HookResult(modified_data=data)
    
    @staticmethod
    async def post_llm_call(ctx: HookContext, data: Dict[str, Any]) -> Optional[HookResult]:
        """
        LLM 调用后钩子（Modifying 模式）
        
        可用于后处理响应、提取关键信息等。
        """
        # 可用于记录 LLM 响应
        return HookResult(modified_data=data)
    
    # === 消息处理 ===
    
    @staticmethod
    async def on_message_received(ctx: HookContext) -> Optional[HookResult]:
        """消息接收钩子"""
        logger.debug(f"[Hook] 消息接收: session_id={ctx.session_id}")
        return None
    
    @staticmethod
    async def on_message_sending(ctx: HookContext, data: Dict[str, Any]) -> Optional[HookResult]:
        """
        消息发送中钩子（Modifying 模式）
        
        可用于修改消息内容、添加签名等。
        """
        return HookResult(modified_data=data)
    
    @staticmethod
    async def on_message_sent(ctx: HookContext) -> Optional[HookResult]:
        """消息已发送钩子"""
        return None
    
    # === 创作相关 ===
    
    @staticmethod
    async def on_chapter_start(ctx: HookContext) -> Optional[HookResult]:
        """章节开始创作钩子"""
        logger.info(f"[Hook] 章节开始创作: novel_id={ctx.novel_id}, chapter_id={ctx.chapter_id}")
        return None
    
    @staticmethod
    async def on_chapter_end(ctx: HookContext) -> Optional[HookResult]:
        """章节创作完成钩子"""
        logger.info(f"[Hook] 章节创作完成: novel_id={ctx.novel_id}, chapter_id={ctx.chapter_id}")
        return None
    
    @staticmethod
    async def on_character_update(ctx: HookContext) -> Optional[HookResult]:
        """角色信息更新钩子"""
        logger.debug(f"[Hook] 角色信息更新: novel_id={ctx.novel_id}")
        return None
    
    @staticmethod
    async def on_plot_update(ctx: HookContext) -> Optional[HookResult]:
        """剧情更新钩子"""
        logger.debug(f"[Hook] 剧情更新: novel_id={ctx.novel_id}")
        return None
    
    @staticmethod
    async def on_worldbuild_update(ctx: HookContext) -> Optional[HookResult]:
        """世界观更新钩子"""
        logger.debug(f"[Hook] 世界观更新: novel_id={ctx.novel_id}")
        return None
    
    @staticmethod
    async def on_meme_discover(ctx: HookContext) -> Optional[HookResult]:
        """发现新梗钩子"""
        logger.debug(f"[Hook] 发现新梗")
        return None
    
    # === 记忆系统 ===
    
    @staticmethod
    async def on_memory_store(ctx: HookContext) -> Optional[HookResult]:
        """记忆存储钩子"""
        logger.debug(f"[Hook] 记忆存储: session_id={ctx.session_id}")
        return None
    
    @staticmethod
    async def on_memory_retrieve(ctx: HookContext) -> Optional[HookResult]:
        """记忆检索钩子"""
        logger.debug(f"[Hook] 记忆检索: session_id={ctx.session_id}")
        return None
    
    @staticmethod
    async def on_memory_forget(ctx: HookContext) -> Optional[HookResult]:
        """记忆遗忘钩子"""
        logger.debug(f"[Hook] 记忆遗忘: session_id={ctx.session_id}")
        return None
    
    @staticmethod
    async def on_memory_consolidate(ctx: HookContext) -> Optional[HookResult]:
        """记忆固化钩子"""
        logger.debug(f"[Hook] 记忆固化: session_id={ctx.session_id}")
        return None
    
    # === PSI 系统 ===
    
    @staticmethod
    async def on_psi_update(ctx: HookContext) -> Optional[HookResult]:
        """PSI 状态更新钩子"""
        # 可用于监控 PSI 状态变化
        return None
    
    @staticmethod
    async def on_psi_alert(ctx: HookContext) -> Optional[HookResult]:
        """PSI 警报触发钩子"""
        logger.warning(f"[Hook] PSI 警报触发: session_id={ctx.session_id}")
        return None
    
    @staticmethod
    async def on_desire_trigger(ctx: HookContext) -> Optional[HookResult]:
        """欲望触发钩子"""
        logger.debug(f"[Hook] 欲望触发: session_id={ctx.session_id}")
        return None
    
    # === 主动对话 ===
    
    @staticmethod
    async def on_proactive_trigger(ctx: HookContext) -> Optional[HookResult]:
        """主动对话触发钩子"""
        logger.debug(f"[Hook] 主动对话触发: session_id={ctx.session_id}")
        return None
    
    @staticmethod
    async def on_notification_send(ctx: HookContext) -> Optional[HookResult]:
        """通知发送钩子"""
        logger.debug(f"[Hook] 通知发送: session_id={ctx.session_id}")
        return None
    
    # === 系统事件 ===
    
    @staticmethod
    async def on_system_start(ctx: HookContext) -> Optional[HookResult]:
        """系统启动钩子"""
        logger.info("[Hook] 系统启动")
        return None
    
    @staticmethod
    async def on_system_stop(ctx: HookContext) -> Optional[HookResult]:
        """系统停止钩子"""
        logger.info("[Hook] 系统停止")
        return None


# ============================================================
# 内置钩子注册
# ============================================================

def register_builtin_hooks() -> None:
    """
    注册内置钩子
    
    在系统启动时调用，注册所有默认钩子。
    """
    plugin_id = "builtin"
    handlers = BuiltinHookHandlers()
    
    # 注册插件元数据
    hook_system.registry.register_plugin(plugin_id, {
        "name": "内置钩子插件",
        "version": "1.0.0",
        "description": "小说创作软件的默认钩子实现",
        "author": "梨最好食",
    })
    
    # === 会话生命周期 ===
    hook_system.register_hook(
        event=HookEvent.SESSION_START,
        handler=handlers.on_session_start,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="会话开始",
    )
    hook_system.register_hook(
        event=HookEvent.SESSION_END,
        handler=handlers.on_session_end,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="会话结束",
    )
    
    # === Agent 生命周期 ===
    hook_system.register_hook(
        event=HookEvent.AGENT_START,
        handler=handlers.on_agent_start,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="Agent 开始处理",
    )
    hook_system.register_hook(
        event=HookEvent.AGENT_END,
        handler=handlers.on_agent_end,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="Agent 结束处理",
    )
    hook_system.register_hook(
        event=HookEvent.AGENT_STEP,
        handler=handlers.on_agent_step,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="Agent 每轮循环",
    )
    
    # === LLM 调用 ===
    hook_system.register_hook(
        event=HookEvent.PRE_LLM_CALL,
        handler=handlers.pre_llm_call,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.MODIFYING,
        description="LLM 调用前（可修改 prompt）",
    )
    hook_system.register_hook(
        event=HookEvent.POST_LLM_CALL,
        handler=handlers.post_llm_call,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.MODIFYING,
        description="LLM 调用后（可处理响应）",
    )
    
    # === 消息处理 ===
    hook_system.register_hook(
        event=HookEvent.MESSAGE_RECEIVED,
        handler=handlers.on_message_received,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="消息接收",
    )
    hook_system.register_hook(
        event=HookEvent.MESSAGE_SENDING,
        handler=handlers.on_message_sending,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.MODIFYING,
        description="消息发送中（可修改内容）",
    )
    hook_system.register_hook(
        event=HookEvent.MESSAGE_SENT,
        handler=handlers.on_message_sent,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="消息已发送",
    )
    
    # === 创作相关 ===
    hook_system.register_hook(
        event=HookEvent.CHAPTER_START,
        handler=handlers.on_chapter_start,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="章节开始创作",
    )
    hook_system.register_hook(
        event=HookEvent.CHAPTER_END,
        handler=handlers.on_chapter_end,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="章节创作完成",
    )
    hook_system.register_hook(
        event=HookEvent.CHARACTER_UPDATE,
        handler=handlers.on_character_update,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="角色信息更新",
    )
    hook_system.register_hook(
        event=HookEvent.PLOT_UPDATE,
        handler=handlers.on_plot_update,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="剧情更新",
    )
    hook_system.register_hook(
        event=HookEvent.WORLDBUILD_UPDATE,
        handler=handlers.on_worldbuild_update,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="世界观更新",
    )
    hook_system.register_hook(
        event=HookEvent.MEME_DISCOVER,
        handler=handlers.on_meme_discover,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="发现新梗",
    )
    
    # === 记忆系统 ===
    hook_system.register_hook(
        event=HookEvent.MEMORY_STORE,
        handler=handlers.on_memory_store,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="记忆存储",
    )
    hook_system.register_hook(
        event=HookEvent.MEMORY_RETRIEVE,
        handler=handlers.on_memory_retrieve,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="记忆检索",
    )
    hook_system.register_hook(
        event=HookEvent.MEMORY_FORGET,
        handler=handlers.on_memory_forget,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="记忆遗忘",
    )
    hook_system.register_hook(
        event=HookEvent.MEMORY_CONSOLIDATE,
        handler=handlers.on_memory_consolidate,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="记忆固化",
    )
    
    # === PSI 系统 ===
    hook_system.register_hook(
        event=HookEvent.PSI_UPDATE,
        handler=handlers.on_psi_update,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="PSI 状态更新",
    )
    hook_system.register_hook(
        event=HookEvent.PSI_ALERT,
        handler=handlers.on_psi_alert,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="PSI 警报触发",
    )
    hook_system.register_hook(
        event=HookEvent.DESIRE_TRIGGER,
        handler=handlers.on_desire_trigger,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="欲望触发",
    )
    
    # === 主动对话 ===
    hook_system.register_hook(
        event=HookEvent.PROACTIVE_TRIGGER,
        handler=handlers.on_proactive_trigger,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="主动对话触发",
    )
    hook_system.register_hook(
        event=HookEvent.NOTIFICATION_SEND,
        handler=handlers.on_notification_send,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="通知发送",
    )
    
    # === 系统事件 ===
    hook_system.register_hook(
        event=HookEvent.SYSTEM_START,
        handler=handlers.on_system_start,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="系统启动",
    )
    hook_system.register_hook(
        event=HookEvent.SYSTEM_STOP,
        handler=handlers.on_system_stop,
        plugin_id=plugin_id,
        priority=0,
        execution_mode=HookExecutionMode.VOID,
        description="系统停止",
    )
    
    # 输出统计信息
    stats = hook_system.get_stats()
    logger.info(
        f"[HookSystem] 内置钩子注册完成: "
        f"{stats['total_hooks']} 个钩子, "
        f"{stats['total_plugins']} 个插件"
    )


# 导出
__all__ = [
    "BuiltinHookHandlers",
    "register_builtin_hooks",
]
