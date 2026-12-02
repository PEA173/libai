"""
V16.0 插件钩子系统 — 对标 Claude Code 27 Hooks + OpenClaw 35 Hooks

钩子列表 (30 种):

  === 原有 12 种 (V15.0) ===
  pre_llm_call           — LLM 调用前 (注入上下文)
  post_llm_call          — LLM 调用后 (质量评分)
  on_tool_calls          — 工具调用前 (策略过滤)
  on_tool_result         — 工具结果后 (结果处理)
  on_compact             — 上下文压缩时 (记忆固化)
  on_complete            — 任务完成时
  on_session_start       — 会话开始
  on_session_end         — 会话结束
  on_chapter_start       — 章节开始 (加载角色卡/前情提要)
  on_chapter_complete    — 章节完成 (守卫检查/伏笔检查)
  on_goal_complete       — 目标完成
  on_error               — 错误发生

  === 新增 18 种 (V16.0, 对标 Claude Code + OpenClaw) ===
  pre_tool_use           — 工具使用前 (支持 approve/deny/ask 决策)
  post_tool_use_failure  — 工具使用失败后
  permission_request     — 权限请求时 (支持 approve/deny/ask 决策)
  permission_denied      — 权限拒绝时
  user_prompt_submit     — 用户提交输入前 (可拦截/修改)
  stop                   — Agent 停止时
  stop_failure           — Agent 停止失败时
  subagent_start         — 子 Agent 启动时
  subagent_stop          — 子 Agent 停止时
  pre_compact            — 压缩前 (区别于 on_compact, 可取消压缩)
  post_compact           — 压缩后
  notification           — 通知事件
  setup                  — 初始化设置
  task_created           — 任务创建时
  task_completed         — 任务完成时
  config_change          — 配置变更时
  file_changed           — 文件变更时
  instructions_loaded    — 指令加载时
"""

import asyncio
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


# ============================================================
# 枚举与数据类
# ============================================================

class HookDecision(Enum):
    """钩子决策枚举 — 用于 pre_tool_use / permission_request 等需要审批的钩子"""
    APPROVE = "approve"    # 批准继续
    DENY = "deny"          # 拒绝
    ASK = "ask"            # 需要用户确认
    CONTINUE = "continue"  # 继续（不干预，默认值）


class HookTimeoutPolicy(Enum):
    """钩子超时策略"""
    FAIL_OPEN = "fail_open"      # 超时时放行（默认）
    FAIL_CLOSED = "fail_closed"  # 超时时阻断


@dataclass
class HookConfig:
    """单个 Hook 事件的运行配置"""
    hook_name: str
    timeout_seconds: float = 30.0           # 超时时间（秒）
    timeout_policy: HookTimeoutPolicy = HookTimeoutPolicy.FAIL_OPEN  # 超时策略
    enabled: bool = True                    # 是否启用
    priority_filter: Optional[int] = None   # 只执行此优先级以下的 hook（数值 <= priority_filter）


# ============================================================
# 全部 30 种 Hook 事件的名称与描述（类级别常量）
# ============================================================

_ALL_HOOK_EVENTS: Dict[str, str] = {
    # --- 原有 12 种 ---
    "pre_llm_call":          "LLM 调用前 (注入上下文)",
    "post_llm_call":         "LLM 调用后 (质量评分)",
    "on_tool_calls":         "工具调用前 (策略过滤)",
    "on_tool_result":        "工具结果后 (结果处理)",
    "on_compact":            "上下文压缩时 (记忆固化)",
    "on_complete":           "任务完成时",
    "on_session_start":      "会话开始",
    "on_session_end":        "会话结束",
    "on_chapter_start":      "章节开始 (加载角色卡/前情提要)",
    "on_chapter_complete":   "章节完成 (守卫检查/伏笔检查)",
    "on_goal_complete":      "目标完成",
    "on_error":              "错误发生",
    # --- 新增 18 种 (对标 Claude Code + OpenClaw) ---
    "pre_tool_use":          "工具使用前 (支持 approve/deny/ask 决策)",
    "post_tool_use_failure": "工具使用失败后",
    "permission_request":    "权限请求时 (支持 approve/deny/ask 决策)",
    "permission_denied":     "权限拒绝时",
    "user_prompt_submit":    "用户提交输入前 (可拦截/修改)",
    "stop":                  "Agent 停止时",
    "stop_failure":          "Agent 停止失败时",
    "subagent_start":        "子 Agent 启动时",
    "subagent_stop":         "子 Agent 停止时",
    "pre_compact":           "压缩前 (区别于 on_compact, 可取消压缩)",
    "post_compact":          "压缩后",
    "notification":          "通知事件",
    "setup":                 "初始化设置",
    "task_created":          "任务创建时",
    "task_completed":        "任务完成时",
    "config_change":         "配置变更时",
    "file_changed":          "文件变更时",
    "instructions_loaded":   "指令加载时",
}

# 需要决策的 Hook 集合（fire_with_decision 专用）
_DECISION_HOOKS = {"pre_tool_use", "permission_request"}

# Void hook 默认超时（不需要返回数据的 hook）
_VOID_HOOK_TIMEOUT = 30.0
# Modifying hook 默认超时（需要返回/修改数据的 hook）
_MODIFYING_HOOK_TIMEOUT = 15.0


class PluginHookManager:
    """
    插件钩子管理器 — 对标 Claude Code 27 Hooks + OpenClaw 35 Hooks

    支持:
    - 同步/异步钩子
    - 优先级排序
    - 钩子链式传递
    - 错误隔离 (单个钩子失败不影响其他)
    - 超时控制 (void hook 30s / modifying hook 15s)
    - 决策支持 (approve/deny/ask/continue)
    - fail_open / fail_closed 策略
    - 每 Hook 独立配置 (HookConfig)
    """

    def __init__(self):
        self._hooks: Dict[str, List[Dict]] = {}
        # 全部 30 种合法 Hook 名称
        self._valid_hook_names = set(_ALL_HOOK_EVENTS.keys())
        # 每 Hook 运行配置
        self._hook_configs: Dict[str, HookConfig] = {}
        # 统计数据: 每个 hook 的触发次数和异常次数
        self._fire_counts: Dict[str, int] = {name: 0 for name in _ALL_HOOK_EVENTS}
        self._error_counts: Dict[str, int] = {name: 0 for name in _ALL_HOOK_EVENTS}
        self._timeout_counts: Dict[str, int] = {name: 0 for name in _ALL_HOOK_EVENTS}

    # --------------------------------------------------------
    # Hook 配置管理
    # --------------------------------------------------------

    def register_hook_config(self, hook_name: str, config: HookConfig):
        """
        注册/更新某个 Hook 事件的运行配置。

        Args:
            hook_name: Hook 事件名称
            config: HookConfig 配置对象
        """
        if hook_name not in self._valid_hook_names:
            logger.warning(f"[PluginHooks] register_hook_config: 未知钩子名 {hook_name}")
        self._hook_configs[hook_name] = config
        logger.debug(
            f"[PluginHooks] 配置: {hook_name} timeout={config.timeout_seconds}s "
            f"policy={config.timeout_policy.value} enabled={config.enabled}"
        )

    def get_hook_config(self, hook_name: str) -> HookConfig:
        """
        获取某个 Hook 事件的运行配置。如果未注册则返回默认配置。

        Args:
            hook_name: Hook 事件名称

        Returns:
            HookConfig 实例（默认或已注册的）
        """
        if hook_name in self._hook_configs:
            return self._hook_configs[hook_name]
        # 返回默认配置
        return HookConfig(hook_name=hook_name)

    # --------------------------------------------------------
    # 注册 / 注销
    # --------------------------------------------------------

    def register(
        self,
        hook_name: str,
        handler: Callable,
        priority: int = 100,
        name: Optional[str] = None,
    ):
        """
        注册钩子

        Args:
            hook_name: 钩子名称
            handler: 处理函数 (同步或异步)
            priority: 优先级 (数字越小越先执行)
            name: 钩子处理器名称 (用于日志)
        """
        if hook_name not in self._valid_hook_names:
            logger.warning(f"[PluginHooks] 未知钩子名: {hook_name}")

        if hook_name not in self._hooks:
            self._hooks[hook_name] = []

        handler_name = name or handler.__name__
        self._hooks[hook_name].append({
            "handler": handler,
            "priority": priority,
            "name": handler_name,
        })

        # 按优先级排序
        self._hooks[hook_name].sort(key=lambda x: x["priority"])

        logger.debug(
            f"[PluginHooks] 注册: {hook_name}.{handler_name} "
            f"(priority={priority})"
        )

    def unregister(self, hook_name: str, handler_name: str):
        """注销钩子"""
        if hook_name in self._hooks:
            self._hooks[hook_name] = [
                h for h in self._hooks[hook_name]
                if h["name"] != handler_name
            ]

    # --------------------------------------------------------
    # 核心: fire() — 向后兼容，内部增强
    # --------------------------------------------------------

    async def fire(
        self,
        hook_name: str,
        context: Any = None,
        data: Any = None,
    ) -> Any:
        """
        触发钩子链（向后兼容签名不变）。

        增强特性:
        - 自动读取 HookConfig 获取超时和策略
        - 超时处理: 根据 fail_open / fail_closed 决定放行或阻断
        - 统计触发次数 / 异常次数 / 超时次数

        单个处理器异常不影响其他处理器。
        """
        # 读取配置
        config = self.get_hook_config(hook_name)

        # 如果该 hook 被禁用，直接返回原始数据
        if not config.enabled:
            logger.debug(f"[PluginHooks] {hook_name} 已禁用, 跳过")
            return data

        handlers = self._hooks.get(hook_name, [])
        if not handlers:
            return data

        # 应用优先级过滤器: 只执行 priority <= config.priority_filter 的 handler
        if config.priority_filter is not None:
            handlers = [h for h in handlers if h["priority"] <= config.priority_filter]
            if not handlers:
                return data

        # 更新触发计数
        self._fire_counts.setdefault(hook_name, 0)
        self._fire_counts[hook_name] += 1

        timeout = config.timeout_seconds
        result = data

        for entry in handlers:
            handler = entry["handler"]
            handler_name = entry["name"]
            try:
                # 对每个 handler 施加超时控制
                if asyncio.iscoroutinefunction(handler):
                    result = await asyncio.wait_for(
                        handler(context, result),
                        timeout=timeout,
                    )
                else:
                    # 同步函数放入线程池执行以实现超时控制
                    loop = asyncio.get_running_loop()
                    result = await asyncio.wait_for(
                        loop.run_in_executor(None, handler, context, result),
                        timeout=timeout,
                    )
            except asyncio.TimeoutError:
                self._timeout_counts.setdefault(hook_name, 0)
                self._timeout_counts[hook_name] += 1
                if config.timeout_policy == HookTimeoutPolicy.FAIL_CLOSED:
                    # fail_closed: 超时时阻断，抛出异常终止链
                    logger.error(
                        f"[PluginHooks] 钩子 {hook_name}.{handler_name} 超时 "
                        f"({timeout}s), fail_closed 策略 → 阻断"
                    )
                    raise TimeoutError(
                        f"Hook {hook_name}.{handler_name} 超时 ({timeout}s), "
                        f"fail_closed 策略阻断"
                    )
                else:
                    # fail_open: 超时时放行，记录警告并继续
                    logger.warning(
                        f"[PluginHooks] 钩子 {hook_name}.{handler_name} 超时 "
                        f"({timeout}s), fail_open 策略 → 放行"
                    )
                    # 超时时保持 result 不变，继续下一个 handler
            except Exception as e:
                self._error_counts.setdefault(hook_name, 0)
                self._error_counts[hook_name] += 1
                logger.warning(
                    f"[PluginHooks] 钩子 {hook_name}.{handler_name} 异常: {e}"
                )
                # 异常时保持 result 不变，继续下一个 handler
        return result

    # --------------------------------------------------------
    # 新增: fire_with_decision() — 决策型触发
    # --------------------------------------------------------

    async def fire_with_decision(
        self,
        hook_name: str,
        context: Any = None,
        data: Any = None,
        timeout: float = 30.0,
        timeout_policy: HookTimeoutPolicy = HookTimeoutPolicy.FAIL_OPEN,
    ) -> Dict:
        """
        触发钩子并获取决策结果。

        主要用于 pre_tool_use / permission_request 等需要审批决策的 Hook，
        但也可用于任何 Hook 事件。

        每个 handler 可以返回以下格式之一:
          1. HookDecision 枚举值
          2. dict: {"decision": "approve"|"deny"|"ask"|"continue", "reason": str, "data": Any}
          3. 其他值: 视为对 data 的修改（modifying hook 行为），decision 默认为 CONTINUE

        Args:
            hook_name: 钩子名称
            context: 上下文对象
            data: 传递给钩子的数据
            timeout: 单个 handler 超时时间（秒）
            timeout_policy: 超时策略

        Returns:
            {
                "decision": "approve" | "deny" | "ask" | "continue",
                "reason": str,
                "data": Any,          # 可能被 hook 修改的数据
                "hooks_fired": int,   # 实际执行的 handler 数量
                "timeout": bool,      # 是否有 handler 超时
            }
        """
        result = {
            "decision": HookDecision.CONTINUE.value,
            "reason": "",
            "data": data,
            "hooks_fired": 0,
            "timeout": False,
        }

        # 读取配置（如果存在则覆盖参数）
        config = self.get_hook_config(hook_name)
        if not config.enabled:
            result["reason"] = f"Hook {hook_name} 已禁用"
            return result

        # 使用参数中的 timeout/policy（调用方显式指定的优先）
        effective_timeout = timeout if timeout != 30.0 else config.timeout_seconds
        effective_policy = timeout_policy

        handlers = self._hooks.get(hook_name, [])
        if not handlers:
            result["reason"] = "无已注册的 handler"
            return result

        # 应用优先级过滤器
        if config.priority_filter is not None:
            handlers = [h for h in handlers if h["priority"] <= config.priority_filter]

        # 更新触发计数
        self._fire_counts.setdefault(hook_name, 0)
        self._fire_counts[hook_name] += 1

        current_data = data

        for entry in handlers:
            handler = entry["handler"]
            handler_name = entry["name"]
            result["hooks_fired"] += 1

            try:
                if asyncio.iscoroutinefunction(handler):
                    handler_result = await asyncio.wait_for(
                        handler(context, current_data),
                        timeout=effective_timeout,
                    )
                else:
                    loop = asyncio.get_running_loop()
                    handler_result = await asyncio.wait_for(
                        loop.run_in_executor(None, handler, context, current_data),
                        timeout=effective_timeout,
                    )

                # 解析 handler 返回值
                if isinstance(handler_result, HookDecision):
                    # 直接返回 HookDecision 枚举
                    result["decision"] = handler_result.value
                    result["reason"] = f"{handler_name} 返回 {handler_result.value}"
                    # 如果是 DENY 或 ASK，立即终止链
                    if handler_result in (HookDecision.DENY, HookDecision.ASK):
                        return result
                elif isinstance(handler_result, dict):
                    # dict 格式: 可能包含 decision / reason / data
                    if "decision" in handler_result:
                        decision_val = handler_result["decision"]
                        # 支持字符串和 HookDecision 枚举
                        if isinstance(decision_val, HookDecision):
                            result["decision"] = decision_val.value
                        else:
                            result["decision"] = str(decision_val)
                        result["reason"] = handler_result.get("reason", "")
                        if "data" in handler_result:
                            current_data = handler_result["data"]
                        # DENY / ASK 立即终止
                        if result["decision"] in ("deny", "ask"):
                            result["data"] = current_data
                            return result
                    else:
                        # 纯数据修改（modifying hook 行为）
                        current_data = handler_result
                        result["decision"] = HookDecision.CONTINUE.value
                # 其他类型: 视为对 data 的修改
                elif handler_result is not None:
                    current_data = handler_result

            except asyncio.TimeoutError:
                self._timeout_counts.setdefault(hook_name, 0)
                self._timeout_counts[hook_name] += 1
                result["timeout"] = True

                if effective_policy == HookTimeoutPolicy.FAIL_CLOSED:
                    # fail_closed: 超时 → 视为 DENY
                    result["decision"] = HookDecision.DENY.value
                    result["reason"] = (
                        f"{handler_name} 超时 ({effective_timeout}s), "
                        f"fail_closed → deny"
                    )
                    logger.error(
                        f"[PluginHooks] {hook_name}.{handler_name} 超时, "
                        f"fail_closed → deny"
                    )
                    return result
                else:
                    # fail_open: 超时 → 放行
                    logger.warning(
                        f"[PluginHooks] {hook_name}.{handler_name} 超时, "
                        f"fail_open → 放行"
                    )
                    # 继续下一个 handler

            except Exception as e:
                self._error_counts.setdefault(hook_name, 0)
                self._error_counts[hook_name] += 1
                logger.warning(
                    f"[PluginHooks] 钩子 {hook_name}.{handler_name} 异常: {e}"
                )
                # 异常时保持当前 decision 不变，继续下一个 handler

        result["data"] = current_data
        return result

    # --------------------------------------------------------
    # 查询方法
    # --------------------------------------------------------

    @classmethod
    def get_all_hook_events(cls) -> Dict[str, str]:
        """
        返回所有 30 种 Hook 事件名及其描述。

        Returns:
            Dict[str, str]: {hook_name: description}
        """
        return dict(_ALL_HOOK_EVENTS)

    def get_registered_hooks(self) -> Dict[str, List[str]]:
        """获取所有已注册的钩子"""
        return {
            name: [h["name"] for h in handlers]
            for name, handlers in self._hooks.items()
        }

    def get_stats(self) -> Dict[str, Any]:
        """
        获取钩子统计信息。

        返回所有 30 种 Hook 事件的:
        - registered: 已注册的 handler 数量
        - fired: 累计触发次数
        - errors: 累计异常次数
        - timeouts: 累计超时次数
        """
        stats = {}
        for name in _ALL_HOOK_EVENTS:
            handlers = self._hooks.get(name, [])
            stats[name] = {
                "registered": len(handlers),
                "fired": self._fire_counts.get(name, 0),
                "errors": self._error_counts.get(name, 0),
                "timeouts": self._timeout_counts.get(name, 0),
            }
        return stats


# ============================================================
# 自定义钩子处理器工厂（支持通过 API 注册，无需写代码）
# ============================================================

# 已注册的自定义钩子（持久化跟踪，用于注销和查询）
_custom_hooks: Dict[str, Dict] = {}


def create_custom_handler(action_type: str, params: Dict) -> Callable:
    """
    根据动作类型和参数创建钩子处理器。

    支持的动作类型:
      - prompt_inject: 向 LLM 上下文注入片段
        params: { text: str }
      - log: 记录日志（调试用）
        params: { message: str }
    """

    if action_type == "prompt_inject":
        text = params.get("text", "")

        async def handler(context, data):
            # 向 data 中注入文本片段（如果 data 是 dict）
            if isinstance(data, dict):
                existing = data.get("injected_prompts", [])
                existing.append(text)
                data["injected_prompts"] = existing
            return data

        return handler

    elif action_type == "log":
        msg = params.get("message", "hook fired")

        async def handler(context, data):
            logger.info(f"[CustomHook] {msg} | context={type(context).__name__}")
            return data

        return handler

    else:
        raise ValueError(f"未知动作类型: {action_type}")


def register_custom_hook(hook_name: str, handler_name: str, action_type: str, params: Dict, priority: int = 50) -> bool:
    """通过 API 注册自定义钩子"""
    try:
        handler = create_custom_handler(action_type, params)
        hm = get_hook_manager()
        hm.register(hook_name, handler, priority=priority, name=handler_name)

        # 记录自定义钩子信息
        _custom_hooks[handler_name] = {
            "hook_name": hook_name,
            "handler_name": handler_name,
            "action_type": action_type,
            "params": params,
            "priority": priority,
        }
        logger.info(f"[CustomHook] 注册: {hook_name}.{handler_name} (action={action_type})")
        return True
    except Exception as e:
        logger.error(f"[CustomHook] 注册失败: {e}")
        return False


def unregister_custom_hook(handler_name: str) -> bool:
    """通过 API 注销自定义钩子"""
    if handler_name not in _custom_hooks:
        return False
    info = _custom_hooks[handler_name]
    hm = get_hook_manager()
    hm.unregister(info["hook_name"], handler_name)
    del _custom_hooks[handler_name]
    logger.info(f"[CustomHook] 注销: {handler_name}")
    return True


def get_custom_hooks() -> Dict[str, Dict]:
    """获取所有自定义钩子"""
    return dict(_custom_hooks)


# ============================================================
# 全局单例
# ============================================================

_hook_manager_instance: Optional[PluginHookManager] = None


def get_hook_manager() -> PluginHookManager:
    """获取全局钩子管理器单例"""
    global _hook_manager_instance
    if _hook_manager_instance is None:
        _hook_manager_instance = PluginHookManager()

    return _hook_manager_instance
