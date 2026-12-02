"""
V15.0 ErrorRecoveryPipeline — 对标 Claude Code 多层降级策略

层级:
  Layer 1: ContextTooLarge → 紧急压缩 → 重试
  Layer 2: RateLimit → 指数退避 → 重试
  Layer 3: MaxOutputTokens → 升级限制 → 重试
  Layer 4: AuthError → 备用模型 → 重试
  Layer 5: NetworkError → 连接池重建 → 重试
  Layer 6: 全部失败 → 优雅降级响应
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class ErrorType(Enum):
    """错误分类"""
    CONTEXT_TOO_LARGE = "context_too_large"
    RATE_LIMIT = "rate_limit"
    MAX_OUTPUT_TOKENS = "max_output_tokens"
    AUTH_ERROR = "auth_error"
    NETWORK_ERROR = "network_error"
    MODEL_UNAVAILABLE = "model_unavailable"
    UNKNOWN = "unknown"


@dataclass
class RecoveryAttempt:
    """单次恢复尝试记录"""
    attempt: int
    error_type: ErrorType
    error_message: str
    strategy: str
    success: bool
    duration_ms: float = 0


@dataclass
class RecoveryConfig:
    """恢复策略配置"""
    max_retries: int = 3                    # 每种错误的最大重试次数
    max_total_retries: int = 8              # 总重试上限
    base_backoff_seconds: float = 1.0       # 基础退避时间
    max_backoff_seconds: float = 30.0       # 最大退避时间
    context_compact_ratio: float = 0.5      # 紧急压缩比例
    output_token_upgrade_factor: int = 2    # 输出 Token 升级倍数
    max_output_tokens_cap: int = 64000      # 输出 Token 上限


class ErrorRecoveryPipeline:
    """
    V15.0 多层错误恢复管道 — 对标 Claude Code

    使用方式:
        pipeline = ErrorRecoveryPipeline(config)
        result = await pipeline.call_with_recovery(llm_call_func, messages)
    """

    def __init__(self, config: Optional[RecoveryConfig] = None):
        self.config = config or RecoveryConfig()
        self._fallback_model: Optional[str] = None
        # T-255：「看图」这类链路禁止静默换模型——换了模型结论就不可复现。
        # 默认 True，与既有行为完全一致；调用方显式 set_fallback_allowed(False) 才关闭。
        self._fallback_allowed: bool = True
        self._current_max_output_tokens: int = 4000
        self._attempt_history: List[RecoveryAttempt] = []
        self._consecutive_failures: int = 0

    async def call_with_recovery(
        self,
        llm_call: Callable,
        messages: List[Dict],
        context: Optional[Any] = None,
        **kwargs,
    ) -> Optional[str]:
        """
        带多层恢复的 LLM 调用

        Args:
            llm_call: 异步 LLM 调用函数 (接受 messages, **kwargs)
            messages: 消息列表
            context: LoopContext (用于紧急压缩)
            **kwargs: 传递给 llm_call 的额外参数
        """
        total_attempts = 0
        retry_counters = {et: 0 for et in ErrorType}

        while total_attempts < self.config.max_total_retries:
            start = time.time()
            try:
                result = await llm_call(messages, **kwargs)
                # 成功 → 重置连续失败计数
                self._consecutive_failures = 0
                return result

            except Exception as e:
                total_attempts += 1
                self._consecutive_failures += 1
                error_type = self._classify_error(e)
                error_str = str(e)
                retry_counters[error_type] += 1

                duration_ms = (time.time() - start) * 1000

                # 检查该类型错误是否超过重试上限
                if retry_counters[error_type] > self.config.max_retries:
                    logger.warning(
                        f"[ErrorRecovery] {error_type.value} 重试次数耗尽 "
                        f"({self.config.max_retries} 次)"
                    )
                    # 尝试升级到下一层策略
                    if not await self._escalate(error_type, messages, context, kwargs):
                        break
                    continue

                # 执行恢复策略
                strategy = await self._recover(
                    error_type, e, messages, context, kwargs
                )

                self._attempt_history.append(RecoveryAttempt(
                    attempt=total_attempts,
                    error_type=error_type,
                    error_message=error_str[:200],
                    strategy=strategy,
                    success=True,
                    duration_ms=duration_ms,
                ))

                logger.info(
                    f"[ErrorRecovery] #{total_attempts} {error_type.value} "
                    f"→ {strategy} ({duration_ms:.0f}ms)"
                )

        # 所有策略耗尽
        logger.error(
            f"[ErrorRecovery] 所有恢复策略耗尽 "
            f"(总尝试 {total_attempts}, 连续失败 {self._consecutive_failures})"
        )
        return None

    def _classify_error(self, error: Exception) -> ErrorType:
        """将异常分类为 ErrorType"""
        error_str = str(error).lower()

        if any(kw in error_str for kw in [
            "context length", "too many tokens", "context too large",
            "maximum context", "token limit",
        ]):
            return ErrorType.CONTEXT_TOO_LARGE

        if any(kw in error_str for kw in [
            "rate limit", "429", "too many requests", "throttl",
        ]):
            return ErrorType.RATE_LIMIT

        if any(kw in error_str for kw in [
            "max output", "output tokens", "max_tokens",
            "content_too_long",
        ]):
            return ErrorType.MAX_OUTPUT_TOKENS

        if any(kw in error_str for kw in [
            "auth", "401", "403", "unauthorized", "forbidden",
            "api key", "invalid key",
        ]):
            return ErrorType.AUTH_ERROR

        if any(kw in error_str for kw in [
            "connection", "timeout", "network", "dns",
            "socket", "unreachable", "refused",
        ]):
            return ErrorType.NETWORK_ERROR

        if any(kw in error_str for kw in [
            "model", "not found", "unavailable", "overloaded",
        ]):
            return ErrorType.MODEL_UNAVAILABLE

        return ErrorType.UNKNOWN

    async def _recover(
        self,
        error_type: ErrorType,
        error: Exception,
        messages: List[Dict],
        context: Any,
        kwargs: Dict,
    ) -> str:
        """执行恢复策略，返回策略名称"""

        if error_type == ErrorType.CONTEXT_TOO_LARGE:
            return await self._recover_context_too_large(messages, context)

        if error_type == ErrorType.RATE_LIMIT:
            return await self._recover_rate_limit()

        if error_type == ErrorType.MAX_OUTPUT_TOKENS:
            return self._recover_max_output(kwargs)

        if error_type == ErrorType.AUTH_ERROR:
            return await self._recover_auth(messages, context, kwargs)

        if error_type == ErrorType.NETWORK_ERROR:
            return await self._recover_network()

        if error_type == ErrorType.MODEL_UNAVAILABLE:
            return await self._recover_model_unavailable(kwargs)

        # 未知错误 → 简单退避
        await asyncio.sleep(self.config.base_backoff_seconds)
        return "generic_backoff"

    async def _escalate(
        self,
        error_type: ErrorType,
        messages: List[Dict],
        context: Any,
        kwargs: Dict,
    ) -> bool:
        """
        升级策略 — 当某种错误的重试次数耗尽时尝试更激进的恢复
        返回是否成功升级
        """
        if error_type == ErrorType.CONTEXT_TOO_LARGE:
            # 激进压缩: 只保留 system + 最近 2 条
            if len(messages) > 3:
                system_msgs = [m for m in messages if m.get("role") == "system"]
                recent = messages[-2:]
                messages.clear()
                messages.extend(system_msgs[:1])
                messages.append({
                    "role": "system",
                    "content": "[紧急压缩: 上下文过大，历史消息已全部折叠]"
                })
                messages.extend(recent)
                logger.warning("[ErrorRecovery] 激进压缩已执行")
                return True

        if error_type == ErrorType.AUTH_ERROR:
            # 尝试备用模型（本链路禁止切换时如实失败，不偷偷换）
            if self._switch_to_fallback(kwargs):
                logger.warning(
                    f"[ErrorRecovery] 切换到备用模型: {self._fallback_model}"
                )
                return True

        if error_type == ErrorType.RATE_LIMIT:
            # 长退避
            backoff = min(
                self.config.max_backoff_seconds,
                self.config.base_backoff_seconds * (2 ** self._consecutive_failures)
            )
            logger.warning(f"[ErrorRecovery] 长退避 {backoff}s")
            await asyncio.sleep(backoff)
            return True

        return False

    # --------------------------------------------------------
    # 各层恢复策略
    # --------------------------------------------------------

    async def _recover_context_too_large(
        self, messages: List[Dict], context: Any
    ) -> str:
        """Layer 1: 紧急压缩"""
        if context and hasattr(context, 'messages'):
            # 使用 LoopContext 的压缩器
            if len(messages) > 4:
                system_msgs = [m for m in messages if m.get("role") == "system"]
                recent = messages[-4:]
                compressed_count = len(messages) - len(system_msgs) - len(recent)
                messages.clear()
                messages.extend(system_msgs[:2])
                messages.append({
                    "role": "system",
                    "content": f"[紧急压缩: {compressed_count} 条历史消息已折叠]"
                })
                messages.extend(recent)
                return "reactive_compact"

        # 简单截断
        if len(messages) > 6:
            del messages[2:-4]
            return "truncate_middle"

        return "compact_noop"

    async def _recover_rate_limit(self) -> str:
        """Layer 2: 指数退避"""
        backoff = min(
            self.config.max_backoff_seconds,
            self.config.base_backoff_seconds * (2 ** (self._consecutive_failures - 1))
        )
        await asyncio.sleep(backoff)
        return f"exponential_backoff({backoff:.1f}s)"

    def _recover_max_output(self, kwargs: Dict) -> str:
        """Layer 3: 升级输出限制"""
        current = kwargs.get("max_tokens", self._current_max_output_tokens)
        upgraded = min(
            current * self.config.output_token_upgrade_factor,
            self.config.max_output_tokens_cap,
        )
        kwargs["max_tokens"] = upgraded
        self._current_max_output_tokens = upgraded
        return f"upgrade_output_tokens({current}→{upgraded})"

    async def _recover_auth(
        self, messages: List[Dict], context: Any, kwargs: Dict
    ) -> str:
        """Layer 4: 切换备用模型"""
        if self._switch_to_fallback(kwargs):
            return f"switch_to_fallback({self._fallback_model})"

        # 无备用模型 → 等待后重试
        await asyncio.sleep(2)
        return "auth_retry"

    async def _recover_network(self) -> str:
        """Layer 5: 网络恢复"""
        # 重建 HTTP 连接池
        try:
            from app.core.llm_helper import close_http_client, init_http_client
            await close_http_client()
            await init_http_client()
            logger.info("[ErrorRecovery] HTTP 连接池已重建")
        except Exception as exc:
            logger.debug("[error_recovery] Suppressed: %s", exc)

        await asyncio.sleep(1)
        return "rebuild_http_pool"

    async def _recover_model_unavailable(self, kwargs: Dict) -> str:
        """Layer 6: 模型不可用 → 备用模型"""
        if self._switch_to_fallback(kwargs):
            return f"switch_model({self._fallback_model})"
        await asyncio.sleep(2)
        return "model_retry"

    # --------------------------------------------------------
    # 配置接口
    # --------------------------------------------------------

    def set_fallback_model(self, model_id: str):
        """设置备用模型"""
        self._fallback_model = model_id

    def set_fallback_allowed(self, allowed: bool) -> None:
        """允许/禁止静默切换备用模型（默认允许，行为不变）。"""
        self._fallback_allowed = bool(allowed)

    def _switch_to_fallback(self, kwargs: Dict) -> bool:
        """把 kwargs 的 model 换成备用模型；不允许切换或没配备用模型时返回 False。"""
        if not self._fallback_allowed or not self._fallback_model:
            return False
        kwargs["model"] = self._fallback_model
        return True

    def get_stats(self) -> Dict[str, Any]:
        """获取恢复统计"""
        return {
            "total_attempts": len(self._attempt_history),
            "consecutive_failures": self._consecutive_failures,
            "fallback_model": self._fallback_model,
            "fallback_allowed": self._fallback_allowed,
            "current_max_output_tokens": self._current_max_output_tokens,
            "recent_attempts": [
                {
                    "attempt": a.attempt,
                    "error_type": a.error_type.value,
                    "strategy": a.strategy,
                    "success": a.success,
                }
                for a in self._attempt_history[-10:]
            ],
        }

    def reset(self):
        """重置状态"""
        self._attempt_history.clear()
        self._consecutive_failures = 0
        self._current_max_output_tokens = 4000


# ============================================================
# 全局单例
# ============================================================

_recovery_instance: Optional[ErrorRecoveryPipeline] = None


def get_error_recovery(config: Optional[RecoveryConfig] = None) -> ErrorRecoveryPipeline:
    """获取全局错误恢复管道单例"""
    global _recovery_instance
    if _recovery_instance is None:
        _recovery_instance = ErrorRecoveryPipeline(config)
    return _recovery_instance


def reset_error_recovery():
    """重置错误恢复管道"""
    global _recovery_instance
    _recovery_instance = None
