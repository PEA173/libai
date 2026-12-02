"""
V16: 插件钩子系统

基于 OpenClaw/Hermes/Claude Code 的钩子架构设计，
为小说创作软件提供可扩展的插件钩子系统。

支持三种执行模式：
- Void: 观察型，并行执行，不返回值
- Modifying: 修改型，串行执行，可修改数据
- Claiming: 认领型，首个认领者获胜
"""

import asyncio
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Optional,
    Set,
    Union,
)
from loguru import logger


# ============================================================
# 钩子事件类型
# ============================================================

class HookEvent(str, Enum):
    """
    钩子事件类型
    
    借鉴 OpenClaw 的 34 种事件，筛选出适合小说创作软件的事件。
    """
    # === 会话生命周期 ===
    SESSION_START = "session_start"           # 会话开始
    SESSION_END = "session_end"               # 会话结束
    SESSION_RESET = "session_reset"           # 会话重置
    
    # === Agent 生命周期 ===
    AGENT_START = "agent_start"               # Agent 开始处理
    AGENT_END = "agent_end"                   # Agent 结束处理
    AGENT_STEP = "agent_step"                 # Agent 每轮循环
    AGENT_IDLE = "agent_idle"                 # Agent 空闲
    
    # === LLM 调用 ===
    PRE_LLM_CALL = "pre_llm_call"             # LLM 调用前（可修改 prompt）
    POST_LLM_CALL = "post_llm_call"           # LLM 调用后（可处理响应）
    LLM_INPUT = "llm_input"                   # LLM 输入（观察）
    LLM_OUTPUT = "llm_output"                 # LLM 输出（观察）
    
    # === 工具调用 ===
    PRE_TOOL_CALL = "pre_tool_call"           # 工具调用前（可拦截/修改参数）
    POST_TOOL_CALL = "post_tool_call"         # 工具调用后（可处理结果）
    
    # === 消息处理 ===
    MESSAGE_RECEIVED = "message_received"     # 消息接收
    MESSAGE_SENDING = "message_sending"       # 消息发送中（可修改/取消）
    MESSAGE_SENT = "message_sent"             # 消息已发送
    USER_PROMPT = "user_prompt"               # 用户提交提示
    
    # === 创作相关 ===
    CHAPTER_START = "chapter_start"           # 章节开始创作
    CHAPTER_END = "chapter_end"               # 章节创作完成
    CHARACTER_UPDATE = "character_update"     # 角色信息更新
    PLOT_UPDATE = "plot_update"               # 剧情更新
    WORLDBUILD_UPDATE = "worldbuild_update"   # 世界观更新
    MEME_DISCOVER = "meme_discover"           # 发现新梗
    
    # === 记忆系统 ===
    MEMORY_STORE = "memory_store"             # 记忆存储
    MEMORY_RETRIEVE = "memory_retrieve"       # 记忆检索
    MEMORY_FORGET = "memory_forget"           # 记忆遗忘
    MEMORY_CONSOLIDATE = "memory_consolidate" # 记忆固化
    
    # === PSI 系统 ===
    PSI_UPDATE = "psi_update"                 # PSI 状态更新
    PSI_ALERT = "psi_alert"                   # PSI 警报触发
    DESIRE_TRIGGER = "desire_trigger"         # 欲望触发
    
    # === 主动对话 ===
    PROACTIVE_TRIGGER = "proactive_trigger"   # 主动对话触发
    NOTIFICATION_SEND = "notification_send"   # 通知发送
    
    # === 系统事件 ===
    SYSTEM_START = "system_start"             # 系统启动
    SYSTEM_STOP = "system_stop"               # 系统停止
    CONFIG_CHANGE = "config_change"           # 配置变更


# ============================================================
# 钩子执行模式
# ============================================================

class HookExecutionMode(str, Enum):
    """钩子执行模式"""
    VOID = "void"           # 观察型：并行执行，不返回值
    MODIFYING = "modifying" # 修改型：串行执行，可修改数据
    CLAIMING = "claiming"   # 认领型：首个认领者获胜


class HookFailurePolicy(str, Enum):
    """钩子故障策略"""
    FAIL_OPEN = "fail_open"     # 出错时继续执行
    FAIL_CLOSED = "fail_closed" # 出错时中断执行


# ============================================================
# 钩子上下文和结果类型
# ============================================================

@dataclass
class HookContext:
    """钩子执行上下文"""
    event: HookEvent
    session_id: Optional[str] = None
    novel_id: Optional[int] = None
    chapter_id: Optional[int] = None
    user_id: Optional[int] = None
    agent_state: Optional[Dict[str, Any]] = None
    data: Dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)


@dataclass
class HookResult:
    """钩子执行结果"""
    handled: bool = False           # 是否已处理（用于 claiming 模式）
    modified_data: Optional[Dict[str, Any]] = None  # 修改后的数据
    block: bool = False             # 是否阻止继续执行
    block_reason: Optional[str] = None  # 阻止原因
    inject_context: Optional[str] = None  # 注入的上下文
    priority: int = 0               # 结果优先级
    error: Optional[str] = None     # 错误信息


@dataclass
class HookRegistration:
    """钩子注册信息"""
    event: HookEvent
    handler: Callable
    plugin_id: str
    priority: int = 0               # 优先级（高者优先）
    timeout_ms: int = 5000          # 超时时间（毫秒）
    failure_policy: HookFailurePolicy = HookFailurePolicy.FAIL_OPEN
    execution_mode: HookExecutionMode = HookExecutionMode.VOID
    description: str = ""


# ============================================================
# 钩子注册表
# ============================================================

class HookRegistry:
    """
    钩子注册表
    
    管理所有钩子注册，提供注册/注销/查询功能。
    """
    
    def __init__(self):
        self._registrations: Dict[HookEvent, List[HookRegistration]] = {
            event: [] for event in HookEvent
        }
        self._plugins: Dict[str, Dict[str, Any]] = {}
        logger.info("[HookSystem] 钩子注册表已初始化")
    
    def register(
        self,
        event: HookEvent,
        handler: Callable,
        plugin_id: str,
        priority: int = 0,
        timeout_ms: int = 5000,
        failure_policy: HookFailurePolicy = HookFailurePolicy.FAIL_OPEN,
        execution_mode: HookExecutionMode = HookExecutionMode.VOID,
        description: str = "",
    ) -> str:
        """
        注册钩子
        
        Args:
            event: 钩子事件类型
            handler: 钩子处理函数
            plugin_id: 插件标识
            priority: 优先级（高者优先）
            timeout_ms: 超时时间
            failure_policy: 故障策略
            execution_mode: 执行模式
            description: 描述
            
        Returns:
            注册 ID
        """
        registration = HookRegistration(
            event=event,
            handler=handler,
            plugin_id=plugin_id,
            priority=priority,
            timeout_ms=timeout_ms,
            failure_policy=failure_policy,
            execution_mode=execution_mode,
            description=description,
        )
        
        # 按优先级插入（高优先级在前）
        registrations = self._registrations[event]
        insert_idx = 0
        for i, reg in enumerate(registrations):
            if reg.priority < priority:
                break
            insert_idx = i + 1
        
        registrations.insert(insert_idx, registration)
        
        logger.debug(
            f"[HookSystem] 注册钩子: {event.value} "
            f"(plugin={plugin_id}, priority={priority}, mode={execution_mode.value})"
        )
        
        return f"{plugin_id}:{event.value}:{len(registrations)}"
    
    def unregister(self, registration_id: str) -> bool:
        """注销钩子"""
        for event, registrations in self._registrations.items():
            for i, reg in enumerate(registrations):
                reg_id = f"{reg.plugin_id}:{event.value}:{i}"
                if reg_id == registration_id:
                    registrations.pop(i)
                    logger.debug(f"[HookSystem] 注销钩子: {registration_id}")
                    return True
        return False
    
    def unregister_all(self, plugin_id: str) -> int:
        """注销某插件的所有钩子"""
        count = 0
        for event, registrations in self._registrations.items():
            to_remove = [r for r in registrations if r.plugin_id == plugin_id]
            for reg in to_remove:
                registrations.remove(reg)
                count += 1
        
        if count > 0:
            logger.info(f"[HookSystem] 注销插件 {plugin_id} 的 {count} 个钩子")
        
        return count
    
    def get_registrations(self, event: HookEvent) -> List[HookRegistration]:
        """获取某事件的所有注册（按优先级排序）"""
        return self._registrations.get(event, [])
    
    def register_plugin(self, plugin_id: str, metadata: Dict[str, Any]) -> None:
        """注册插件元数据"""
        self._plugins[plugin_id] = metadata
        logger.info(f"[HookSystem] 注册插件: {plugin_id}")
    
    def get_plugin(self, plugin_id: str) -> Optional[Dict[str, Any]]:
        """获取插件元数据"""
        return self._plugins.get(plugin_id)
    
    def list_plugins(self) -> List[str]:
        """列出所有已注册插件"""
        return list(self._plugins.keys())
    
    def get_stats(self) -> Dict[str, Any]:
        """获取钩子系统统计信息"""
        total_hooks = sum(len(regs) for regs in self._registrations.values())
        return {
            "total_hooks": total_hooks,
            "total_plugins": len(self._plugins),
            "hooks_by_event": {
                event.value: len(regs)
                for event, regs in self._registrations.items()
                if len(regs) > 0
            },
        }


# ============================================================
# 钩子运行器
# ============================================================

class HookRunner:
    """
    钩子运行器
    
    负责执行钩子，支持三种执行模式。
    """
    
    def __init__(self, registry: HookRegistry):
        self._registry = registry
    
    async def run_void(self, event: HookEvent, ctx: HookContext) -> None:
        """
        执行 Void 模式钩子（观察型）
        
        所有处理器并行执行，不返回值。
        用于：日志记录、监控、通知等。
        """
        registrations = self._registry.get_registrations(event)
        if not registrations:
            return
        
        tasks = []
        for reg in registrations:
            if reg.execution_mode == HookExecutionMode.VOID:
                tasks.append(self._execute_hook(reg, ctx))
        
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
    
    async def run_modifying(
        self,
        event: HookEvent,
        ctx: HookContext,
        data: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        执行 Modifying 模式钩子（修改型）
        
        处理器按优先级串行执行，可修改数据。
        用于：prompt 注入、参数修改、结果转换等。
        """
        registrations = self._registry.get_registrations(event)
        if not registrations:
            return data
        
        current_data = data or {}
        
        for reg in registrations:
            if reg.execution_mode != HookExecutionMode.MODIFYING:
                continue
            
            try:
                result = await asyncio.wait_for(
                    self._call_handler(reg, ctx, current_data),
                    timeout=reg.timeout_ms / 1000.0,
                )
                
                if result:
                    if result.block:
                        logger.warning(
                            f"[HookSystem] 钩子阻止执行: {event.value} "
                            f"(plugin={reg.plugin_id}, reason={result.block_reason})"
                        )
                        return None
                    
                    if result.modified_data:
                        current_data = result.modified_data
                    
                    if result.inject_context:
                        current_data["_injected_context"] = (
                            current_data.get("_injected_context", "")
                            + result.inject_context
                        )
            
            except asyncio.TimeoutError:
                logger.warning(
                    f"[HookSystem] 钩子超时: {event.value} "
                    f"(plugin={reg.plugin_id}, timeout={reg.timeout_ms}ms)"
                )
                if reg.failure_policy == HookFailurePolicy.FAIL_CLOSED:
                    raise
            
            except Exception as e:
                logger.error(
                    f"[HookSystem] 钩子执行错误: {event.value} "
                    f"(plugin={reg.plugin_id}, error={e})"
                )
                if reg.failure_policy == HookFailurePolicy.FAIL_CLOSED:
                    raise
        
        return current_data
    
    async def run_claiming(
        self,
        event: HookEvent,
        ctx: HookContext,
    ) -> Optional[HookResult]:
        """
        执行 Claiming 模式钩子（认领型）
        
        处理器按优先级执行，首个返回 handled=True 的获胜。
        用于：消息拦截、命令处理、权限检查等。
        """
        registrations = self._registry.get_registrations(event)
        if not registrations:
            return None
        
        for reg in registrations:
            if reg.execution_mode != HookExecutionMode.CLAIMING:
                continue
            
            try:
                result = await asyncio.wait_for(
                    self._call_handler(reg, ctx),
                    timeout=reg.timeout_ms / 1000.0,
                )
                
                if result and result.handled:
                    logger.debug(
                        f"[HookSystem] 钩子认领: {event.value} "
                        f"(plugin={reg.plugin_id})"
                    )
                    return result
            
            except asyncio.TimeoutError:
                logger.warning(
                    f"[HookSystem] 钩子超时: {event.value} "
                    f"(plugin={reg.plugin_id}, timeout={reg.timeout_ms}ms)"
                )
                if reg.failure_policy == HookFailurePolicy.FAIL_CLOSED:
                    raise
            
            except Exception as e:
                logger.error(
                    f"[HookSystem] 钩子执行错误: {event.value} "
                    f"(plugin={reg.plugin_id}, error={e})"
                )
                if reg.failure_policy == HookFailurePolicy.FAIL_CLOSED:
                    raise
        
        return None
    
    async def emit(self, event: HookEvent, ctx: HookContext) -> None:
        """
        触发钩子（通用入口）
        
        根据注册的执行模式自动选择执行方式。
        """
        registrations = self._registry.get_registrations(event)
        if not registrations:
            return
        
        # 按执行模式分组
        void_regs = [r for r in registrations if r.execution_mode == HookExecutionMode.VOID]
        modifying_regs = [r for r in registrations if r.execution_mode == HookExecutionMode.MODIFYING]
        claiming_regs = [r for r in registrations if r.execution_mode == HookExecutionMode.CLAIMING]
        
        # 并行执行 void 钩子
        if void_regs:
            tasks = [self._execute_hook(reg, ctx) for reg in void_regs]
            await asyncio.gather(*tasks, return_exceptions=True)
        
        # 串行执行 modifying 钩子
        for reg in modifying_regs:
            await self._execute_hook(reg, ctx)
        
        # 执行 claiming 钩子（首个认领者获胜）
        for reg in claiming_regs:
            result = await self._execute_hook(reg, ctx)
            if result and result.handled:
                break
    
    async def _execute_hook(
        self,
        reg: HookRegistration,
        ctx: HookContext,
    ) -> Optional[HookResult]:
        """执行单个钩子"""
        try:
            result = await asyncio.wait_for(
                self._call_handler(reg, ctx),
                timeout=reg.timeout_ms / 1000.0,
            )
            return result
        
        except asyncio.TimeoutError:
            logger.warning(
                f"[HookSystem] 钩子超时: {reg.event.value} "
                f"(plugin={reg.plugin_id}, timeout={reg.timeout_ms}ms)"
            )
            if reg.failure_policy == HookFailurePolicy.FAIL_CLOSED:
                raise
            return None
        
        except Exception as e:
            logger.error(
                f"[HookSystem] 钩子执行错误: {reg.event.value} "
                f"(plugin={reg.plugin_id}, error={e})"
            )
            if reg.failure_policy == HookFailurePolicy.FAIL_CLOSED:
                raise
            return None
    
    async def _call_handler(
        self,
        reg: HookRegistration,
        ctx: HookContext,
        data: Optional[Dict[str, Any]] = None,
    ) -> Optional[HookResult]:
        """调用钩子处理函数"""
        handler = reg.handler
        
        # 根据处理函数签名传递参数
        if asyncio.iscoroutinefunction(handler):
            if data is not None:
                return await handler(ctx, data)
            return await handler(ctx)
        else:
            if data is not None:
                return handler(ctx, data)
            return handler(ctx)


# ============================================================
# 全局钩子系统实例
# ============================================================

class HookSystem:
    """
    钩子系统主类
    
    提供统一的钩子管理接口。
    """
    
    def __init__(self):
        self.registry = HookRegistry()
        self.runner = HookRunner(self.registry)
        self._initialized = False
    
    def initialize(self) -> None:
        """初始化钩子系统"""
        if self._initialized:
            return
        
        self._initialized = True
        logger.info("[HookSystem] V16 插件钩子系统已初始化")
    
    # === 注册接口 ===
    
    def register_hook(
        self,
        event: HookEvent,
        handler: Callable,
        plugin_id: str,
        priority: int = 0,
        timeout_ms: int = 5000,
        failure_policy: HookFailurePolicy = HookFailurePolicy.FAIL_OPEN,
        execution_mode: HookExecutionMode = HookExecutionMode.VOID,
        description: str = "",
    ) -> str:
        """注册钩子"""
        return self.registry.register(
            event=event,
            handler=handler,
            plugin_id=plugin_id,
            priority=priority,
            timeout_ms=timeout_ms,
            failure_policy=failure_policy,
            execution_mode=execution_mode,
            description=description,
        )
    
    def unregister_hook(self, registration_id: str) -> bool:
        """注销钩子"""
        return self.registry.unregister(registration_id)
    
    def unregister_plugin(self, plugin_id: str) -> int:
        """注销插件的所有钩子"""
        return self.registry.unregister_all(plugin_id)
    
    # === 触发接口 ===
    
    async def emit(self, event: HookEvent, **kwargs) -> None:
        """触发钩子"""
        ctx = HookContext(event=event, **kwargs)
        await self.runner.emit(event, ctx)
    
    async def emit_void(self, event: HookEvent, **kwargs) -> None:
        """触发 Void 模式钩子"""
        ctx = HookContext(event=event, **kwargs)
        await self.runner.run_void(event, ctx)
    
    async def emit_modifying(
        self,
        event: HookEvent,
        data: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> Optional[Dict[str, Any]]:
        """触发 Modifying 模式钩子"""
        ctx = HookContext(event=event, **kwargs)
        return await self.runner.run_modifying(event, ctx, data)
    
    async def emit_claiming(self, event: HookEvent, **kwargs) -> Optional[HookResult]:
        """触发 Claiming 模式钩子"""
        ctx = HookContext(event=event, **kwargs)
        return await self.runner.run_claiming(event, ctx)
    
    # === 查询接口 ===
    
    def get_stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        return self.registry.get_stats()
    
    def list_plugins(self) -> List[str]:
        """列出所有插件"""
        return self.registry.list_plugins()


# 全局单例
hook_system = HookSystem()
