"""
V16.0 增强版 Token 管理 — 对标 Claude Code BudgetTracker + Hermes 3 层持久化

模块职责:
  1. ToolResultBudget  — 工具结果预算管理 (Hermes 3 层持久化)
     Layer 1: 内联预览 (1500 字符)
     Layer 2: 单结果限制 (50000 字符)
     Layer 3: 单轮总预算 (200000 字符)

  2. BudgetTracker — Token 预算追踪器 (对标 Claude Code BudgetTracker)
     - continuation_count / last_delta_tokens / last_global_turn_tokens
     - COMPLETION_THRESHOLD = 0.9
     - DIMINISHING_THRESHOLD = 500

  3. TokenEstimator — 增强版 Token 估算器 (对标 Hermes model_metadata.py)
     - 中英文混合精确估算
     - 消息级 / 请求级 / 工具结果级估算

  4. 工具注册 — initialize_token_budget_tools()
     - token_budget_status() — 查看当前预算状态
     - token_estimate(text)  — 估算文本 token 数
"""

import json
import logging
import math
import re
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core import locality

logger = logging.getLogger(__name__)


# ============================================================
# TokenEstimator — 增强版 Token 估算器
# ============================================================

class TokenEstimator:
    """
    增强版 Token 估算器 — 对标 Hermes model_metadata.py

    针对中英文混合场景 (小说创作) 提供精确估算:
    - 中文: 约 2 字符/token (CJK 字符在多数 tokenizer 中占 1-2 token)
    - 英文: 约 4 字符/token (BPE 对英文更紧凑)
    - 消息开销: 每条消息额外 50 token (role + formatting)
    - tool_calls 开销: 额外 200 token (JSON schema 序列化)
    """

    CHARS_PER_TOKEN_ZH = 2       # 中文约 2 字符/token
    CHARS_PER_TOKEN_EN = 4       # 英文约 4 字符/token
    MESSAGE_OVERHEAD = 50        # 每条消息额外 50 token
    TOOL_CALL_OVERHEAD = 200     # tool_calls 消息额外 200 token

    # 预编译正则: 检测中文字符
    _ZH_PATTERN = re.compile(r'[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]')
    # 标点、数字、空白等归为 "其他"，按 3 字符/token 估算
    _CHARS_PER_TOKEN_OTHER = 3

    def estimate_tokens(self, text: str) -> int:
        """
        估算单段文本的 token 数 (中英文混合感知)

        算法:
          1. 统计中文字符数 → 按 CHARS_PER_TOKEN_ZH 换算
          2. 统计英文单词数 → 按 1.3 token/word 换算
          3. 剩余字符 → 按 CHARS_PER_TOKEN_OTHER 换算
          4. 三者求和
        """
        if not text:
            return 0

        zh_chars = len(self._ZH_PATTERN.findall(text))
        # 英文单词: 以空白分词后统计纯 ASCII 词
        en_words = len(re.findall(r'[a-zA-Z]+', text))
        # 其他字符: 总长度减去中文和英文字母
        other_chars = len(text) - zh_chars - sum(len(w) for w in re.findall(r'[a-zA-Z]+', text))

        tokens = (
            zh_chars / self.CHARS_PER_TOKEN_ZH
            + en_words * 1.3
            + other_chars / self._CHARS_PER_TOKEN_OTHER
        )
        return max(1, math.ceil(tokens))

    def estimate_messages_tokens(self, messages: List[Dict]) -> int:
        """
        估算消息列表的总 token 数

        包含:
          - 每条消息的 content token
          - 每条消息的 MESSAGE_OVERHEAD
          - tool_calls 消息的 TOOL_CALL_OVERHEAD
        """
        total = 0
        for msg in messages:
            content = msg.get("content", "") or ""
            total += self.estimate_tokens(content)
            total += self.MESSAGE_OVERHEAD

            # tool_calls 额外开销 (JSON 序列化后的 token)
            tool_calls = msg.get("tool_calls")
            if tool_calls:
                total += self.TOOL_CALL_OVERHEAD
                for tc in tool_calls:
                    args = tc.get("function", {}).get("arguments", "")
                    total += self.estimate_tokens(args)

            # tool 角色的 name 字段
            if msg.get("name"):
                total += self.estimate_tokens(msg["name"])

        return total

    def estimate_request_tokens(
        self,
        messages: List[Dict],
        tools: Optional[List[Dict]] = None,
    ) -> int:
        """
        估算完整 API 请求的 token 数 (含 system prompt + tools 定义)

        对标 Hermes 的请求级估算，用于判断是否超出上下文窗口。
        """
        total = self.estimate_messages_tokens(messages)

        # 工具定义的 token 开销 (JSON Schema 序列化)
        if tools:
            for tool_def in tools:
                schema_str = json.dumps(tool_def, ensure_ascii=False)
                total += self.estimate_tokens(schema_str)
                total += 20  # 工具定义的结构开销

        return total

    def estimate_tool_result_tokens(self, result: str) -> int:
        """
        估算工具结果的 token 数

        工具结果通常是 JSON 或纯文本，这里提供快速估算。
        """
        return self.estimate_tokens(result)


# 全局估算器单例
_estimator_instance: Optional[TokenEstimator] = None


def get_token_estimator() -> TokenEstimator:
    """获取全局 Token 估算器单例"""
    global _estimator_instance
    if _estimator_instance is None:
        _estimator_instance = TokenEstimator()
    return _estimator_instance


# ============================================================
# ToolResultBudget — 工具结果预算管理 (Hermes 3 层持久化)
# ============================================================

class ToolResultBudget:
    """
    工具结果预算管理 — 对标 Hermes 3 层持久化

    Layer 1: 内联预览 (PREVIEW_SIZE = 1500 字符)
      → 持久化后的结果只保留 1500 字符的预览内联显示

    Layer 2: 单结果限制 (DEFAULT_RESULT_SIZE = 50000 字符)
      → 单个工具结果最大保留 50000 字符，超出截断

    Layer 3: 单轮总预算 (TURN_BUDGET = 200000 字符)
      → 一轮内所有工具结果总计不超过 200000 字符

    持久化策略:
      超出 Layer 2 的结果写入临时文件，内联只保留预览。
      可通过 persist_path 检索完整内容。
    """

    PREVIEW_SIZE = 1_500              # 持久化后的内联预览大小
    DEFAULT_RESULT_SIZE = 50_000      # 单工具结果最大字符
    TURN_BUDGET = 200_000             # 单轮所有工具结果总预算
    MAX_TOKENS_PER_RESULT = 100_000   # 单结果最大 token (估算)

    def __init__(self, persist_dir: Optional[str] = None):
        """
        Args:
            persist_dir: 持久化目录路径，默认落在软件目录内的缓存区（审计 A4 / 规矩 D-25）。
                原来落到 %TEMP%\novel_tool_results，是本审计里"自动写入(必改)"的一条。
        """
        self._persist_dir = persist_dir or str(locality.tool_results_dir())
        os.makedirs(self._persist_dir, exist_ok=True)

        # 特定工具的大小覆盖 (tool_name → max_chars)
        self._tool_overrides: Dict[str, int] = {
            "hybrid_search": 10_000,
            "run_guards": 15_000,
            "collect_anomalies": 8_000,
            "brainstorm": 20_000,
            "character.create": 2_000,
            "character.update": 2_000,
            "outline.create": 2_000,
            "outline.update": 2_000,
            "query_foreshadows": 5_000,
            "query_causality": 5_000,
            "generate_trend_report": 15_000,
            "token_estimate": 500,
            "context_compress": 1_000,
            "context_stats": 2_000,
        }

        self._estimator = get_token_estimator()

    def get_tool_override(self, tool_name: str) -> Optional[int]:
        """获取特定工具的大小覆盖 (max_chars)"""
        return self._tool_overrides.get(tool_name)

    def set_tool_override(self, tool_name: str, max_chars: Optional[int]):
        """设置特定工具的大小覆盖"""
        if max_chars is None:
            self._tool_overrides.pop(tool_name, None)
        else:
            self._tool_overrides[tool_name] = max_chars

    def budget_result(self, tool_name: str, result: str) -> Dict:
        """
        对单个工具结果应用预算 (Layer 1 + Layer 2)

        流程:
          1. 检查是否有工具特定的大小覆盖
          2. 如果结果超出限制，截断并持久化到磁盘
          3. 返回结构化结果

        Returns:
            {
                "result": str,          # 截断/预览后的结果
                "truncated": bool,      # 是否被截断
                "original_size": int,   # 原始大小 (字符数)
                "display_size": int,    # 显示大小 (字符数)
                "persisted": bool,      # 是否持久化到磁盘
                "preview": str,         # 预览片段
                "persist_path": str,    # 持久化文件路径 (如果持久化)
            }
        """
        original_size = len(result)
        max_chars = self._tool_overrides.get(tool_name, self.DEFAULT_RESULT_SIZE)

        # 未超限: 直接返回
        if original_size <= max_chars:
            return {
                "result": result,
                "truncated": False,
                "original_size": original_size,
                "display_size": original_size,
                "persisted": False,
                "preview": result[:self.PREVIEW_SIZE] if original_size > self.PREVIEW_SIZE else result,
                "persist_path": "",
            }

        # 超限: 截断 + 持久化
        preview = self._extract_preview(result, tool_name)
        persist_path = self._persist_result(tool_name, result)

        return {
            "result": preview,
            "truncated": True,
            "original_size": original_size,
            "display_size": len(preview),
            "persisted": True,
            "preview": preview,
            "persist_path": persist_path,
        }

    def budget_turn(self, results: List[Dict]) -> List[Dict]:
        """
        对单轮所有工具结果应用总预算 (Layer 3)

        当总字符数超出 TURN_BUDGET 时，按以下策略缩减:
          1. 优先截断最大的结果
          2. 逐步压缩直到总预算达标
          3. 每个结果至少保留 PREVIEW_SIZE 字符

        Args:
            results: budget_result() 返回的结果列表

        Returns:
            调整后的结果列表
        """
        total_chars = sum(r.get("display_size", len(r.get("result", ""))) for r in results)

        if total_chars <= self.TURN_BUDGET:
            return results

        # 按大小降序排序，优先截断最大的结果
        indexed = [(i, r) for i, r in enumerate(results)]
        indexed.sort(
            key=lambda x: x[1].get("display_size", len(x[1].get("result", ""))),
            reverse=True,
        )

        adjusted = list(results)  # 浅拷贝
        remaining_budget = self.TURN_BUDGET

        for idx, original_result in indexed:
            current_size = adjusted[idx].get("display_size", len(adjusted[idx].get("result", "")))

            if remaining_budget <= 0:
                # 预算耗尽: 只保留最小预览
                min_preview = adjusted[idx].get("preview", "")[:self.PREVIEW_SIZE]
                adjusted[idx] = dict(adjusted[idx])
                adjusted[idx]["result"] = min_preview + "\n... [轮预算耗尽，已截断]"
                adjusted[idx]["display_size"] = len(min_preview)
                adjusted[idx]["truncated"] = True
                continue

            # 按比例分配预算
            share = remaining_budget // max(1, len(indexed) - indexed.index((idx, original_result)))
            target_size = max(self.PREVIEW_SIZE, min(current_size, share))

            if current_size > target_size:
                result_text = adjusted[idx].get("result", "")
                truncated_text = result_text[:target_size] + "\n... [轮预算限制，已截断]"
                adjusted[idx] = dict(adjusted[idx])
                adjusted[idx]["result"] = truncated_text
                adjusted[idx]["display_size"] = len(truncated_text)
                adjusted[idx]["truncated"] = True

            remaining_budget -= adjusted[idx].get("display_size", 0)

        return adjusted

    def _extract_preview(self, result: str, tool_name: str) -> str:
        """
        从工具结果中提取智能预览

        策略:
          1. 尝试解析 JSON → 提取关键字段
          2. 非 JSON → 提取前 PREVIEW_SIZE 字符
        """
        try:
            data = json.loads(result)
            if isinstance(data, dict):
                # 提取关键字段: success, error, 以及前几个短值字段
                preview_data = {}
                for key in ("success", "error", "status", "count", "total", "id"):
                    if key in data:
                        preview_data[key] = data[key]
                # 添加前 3 个短值字段
                count = 0
                for k, v in data.items():
                    if count >= 3:
                        break
                    v_str = str(v)
                    if len(v_str) <= 200:
                        preview_data[k] = v
                        count += 1

                preview = json.dumps(preview_data, ensure_ascii=False, indent=2)
                if len(preview) <= self.PREVIEW_SIZE:
                    return (
                        preview
                        + f"\n\n... [结果已持久化，原始大小 {len(result)} 字符]"
                    )
        except (json.JSONDecodeError, ValueError, TypeError) as exc:
            logger.debug("[token_budget] Suppressed: %s", exc)

        # 非 JSON 或 JSON 预览超限: 截取前 PREVIEW_SIZE 字符
        return (
            result[:self.PREVIEW_SIZE]
            + f"\n\n... [结果已持久化，原始大小 {len(result)} 字符]"
        )

    def _persist_result(self, tool_name: str, result: str) -> str:
        """将完整结果持久化到磁盘文件"""
        import hashlib
        import time

        # 生成唯一文件名: tool_name + 时间戳 + 哈希
        ts = int(time.time() * 1000)
        hash_suffix = hashlib.md5(result.encode()).hexdigest()[:8]
        filename = f"{tool_name}_{ts}_{hash_suffix}.json"
        filepath = os.path.join(self._persist_dir, filename)

        try:
            with open(filepath, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "tool_name": tool_name,
                        "timestamp": ts,
                        "original_size": len(result),
                        "content": result,
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
            logger.debug(f"[ToolResultBudget] 持久化: {filepath} ({len(result)} chars)")
            return filepath
        except Exception as e:
            logger.warning(f"[ToolResultBudget] 持久化失败: {e}")
            return ""


# ============================================================
# BudgetTracker — Token 预算追踪器 (对标 Claude Code)
# ============================================================

class BudgetTracker:
    """
    Token 预算追踪器 — 对标 Claude Code BudgetTracker

    追踪指标:
      - continuation_count: 续传次数 (连续推理轮次)
      - last_delta_tokens: 上一轮增量 token 数
      - last_global_turn_tokens: 上一轮全局 token 数
      - total_tokens_used: 累计使用 token 数

    决策阈值:
      - COMPLETION_THRESHOLD = 0.9 (90% 预算时建议停止)
      - DIMINISHING_THRESHOLD = 500 (连续两次增量 < 500 视为收益递减)

    决策输出:
      - decision: "continue" | "stop"
      - reason: 停止/继续原因
      - usage_ratio: 当前使用比例
      - diminishing: 是否处于收益递减状态
    """

    COMPLETION_THRESHOLD = 0.9        # 90% 预算时建议停止
    DIMINISHING_THRESHOLD = 500       # 连续两次增量 < 500 token 视为收益递减
    MAX_CONTINUATIONS = 50            # 最大续传次数 (安全阀)

    def __init__(self, max_tokens: int = 200_000):
        """
        Args:
            max_tokens: 总 token 预算上限
        """
        self.max_tokens = max_tokens
        self.continuation_count = 0
        self.last_delta_tokens = 0
        self.last_global_turn_tokens = 0
        self.total_tokens_used = 0
        self._delta_history: List[int] = []  # 最近几轮的增量记录

    def check_budget(self, current_tokens: int, max_tokens: Optional[int] = None) -> Dict:
        """
        检查预算状态并给出决策

        Args:
            current_tokens: 当前已使用的 token 数
            max_tokens: 可选的临时预算覆盖

        Returns:
            {
                "decision": "continue" | "stop",
                "reason": str,
                "usage_ratio": float,       # 0.0 ~ 1.0
                "diminishing": bool,         # 是否收益递减
                "continuation_count": int,   # 当前续传次数
                "tokens_remaining": int,     # 剩余 token
            }
        """
        effective_max = max_tokens or self.max_tokens
        usage_ratio = current_tokens / max(effective_max, 1)
        tokens_remaining = max(0, effective_max - current_tokens)

        # 检查停止条件
        reasons = []

        # 条件 1: 预算耗尽
        if usage_ratio >= 1.0:
            return {
                "decision": "stop",
                "reason": f"预算耗尽: {current_tokens}/{effective_max} tokens (100%)",
                "usage_ratio": usage_ratio,
                "diminishing": self.is_diminishing(),
                "continuation_count": self.continuation_count,
                "tokens_remaining": 0,
            }

        # 条件 2: 达到完成阈值 (90%)
        if usage_ratio >= self.COMPLETION_THRESHOLD:
            reasons.append(f"接近预算上限: {usage_ratio:.0%} 已使用")

        # 条件 3: 收益递减
        if self.is_diminishing():
            reasons.append(f"收益递减: 连续 {len(self._delta_history)} 轮增量 < {self.DIMINISHING_THRESHOLD} tokens")

        # 条件 4: 续传次数过多
        if self.continuation_count >= self.MAX_CONTINUATIONS:
            reasons.append(f"续传次数达到上限: {self.continuation_count}/{self.MAX_CONTINUATIONS}")

        if reasons:
            return {
                "decision": "stop",
                "reason": "; ".join(reasons),
                "usage_ratio": usage_ratio,
                "diminishing": self.is_diminishing(),
                "continuation_count": self.continuation_count,
                "tokens_remaining": tokens_remaining,
            }

        return {
            "decision": "continue",
            "reason": f"预算充足: {usage_ratio:.0%} 已使用, 剩余 {tokens_remaining} tokens",
            "usage_ratio": usage_ratio,
            "diminishing": False,
            "continuation_count": self.continuation_count,
            "tokens_remaining": tokens_remaining,
        }

    def record_turn(self, tokens_used: int):
        """
        记录一轮的 token 使用

        更新:
          - continuation_count += 1
          - last_delta_tokens = tokens_used - last_global_turn_tokens
          - last_global_turn_tokens = tokens_used
          - total_tokens_used += delta
          - _delta_history 追加 delta
        """
        delta = max(0, tokens_used - self.last_global_turn_tokens)
        self.continuation_count += 1
        self.last_delta_tokens = delta
        self.last_global_turn_tokens = tokens_used
        self.total_tokens_used += delta

        # 保留最近 5 轮的增量记录
        self._delta_history.append(delta)
        if len(self._delta_history) > 5:
            self._delta_history.pop(0)

        logger.debug(
            f"[BudgetTracker] 轮次 {self.continuation_count}: "
            f"delta={delta}, total={tokens_used}, "
            f"累计={self.total_tokens_used}"
        )

    def is_diminishing(self) -> bool:
        """
        检查是否收益递减

        条件: 最近连续 2 次增量都 < DIMINISHING_THRESHOLD
        """
        if len(self._delta_history) < 2:
            return False
        recent = self._delta_history[-2:]
        return all(d < self.DIMINISHING_THRESHOLD for d in recent)

    def get_status(self) -> Dict:
        """获取当前预算追踪状态快照"""
        return {
            "max_tokens": self.max_tokens,
            "total_tokens_used": self.total_tokens_used,
            "continuation_count": self.continuation_count,
            "last_delta_tokens": self.last_delta_tokens,
            "last_global_turn_tokens": self.last_global_turn_tokens,
            "usage_ratio": self.total_tokens_used / max(self.max_tokens, 1),
            "diminishing": self.is_diminishing(),
            "delta_history": list(self._delta_history),
        }

    def reset(self):
        """重置所有追踪状态"""
        self.continuation_count = 0
        self.last_delta_tokens = 0
        self.last_global_turn_tokens = 0
        self.total_tokens_used = 0
        self._delta_history.clear()
        logger.debug("[BudgetTracker] 已重置")


# ============================================================
# 全局单例
# ============================================================

_budget_tracker_instance: Optional[BudgetTracker] = None
_tool_result_budget_instance: Optional[ToolResultBudget] = None


def get_budget_tracker(max_tokens: int = 200_000) -> BudgetTracker:
    """获取全局 BudgetTracker 单例"""
    global _budget_tracker_instance
    if _budget_tracker_instance is None:
        _budget_tracker_instance = BudgetTracker(max_tokens=max_tokens)
    return _budget_tracker_instance


def get_tool_result_budget() -> ToolResultBudget:
    """获取全局 ToolResultBudget 单例"""
    global _tool_result_budget_instance
    if _tool_result_budget_instance is None:
        # 不传 persist_dir：默认值本身就是 CACHE_DIR/tool_results（审计 A4 要求单例与默认值一致）
        _tool_result_budget_instance = ToolResultBudget()
    return _tool_result_budget_instance


# ============================================================
# Agent 工具注册 — initialize_token_budget_tools()
# ============================================================

def initialize_token_budget_tools():
    """
    将 Token 预算管理功能注册为 Agent 可调用工具

    注册工具:
      - token_budget_status() — 查看当前预算状态
      - token_estimate(text)  — 估算文本 token 数
    """
    from app.core.agent_tool_registry import AgentToolRegistry

    logger.info("[TokenBudget] 开始注册 Token 预算管理工具...")

    # ----------------------------------------------------------
    # 工具 1: token_budget_status — 查看当前预算状态
    # ----------------------------------------------------------
    def _token_budget_status() -> Dict:
        """查看当前 Token 预算状态 (BudgetTracker + ToolResultBudget)"""
        tracker = get_budget_tracker()
        budget = get_tool_result_budget()

        tracker_status = tracker.get_status()
        return {
            "budget_tracker": tracker_status,
            "tool_result_config": {
                "preview_size": ToolResultBudget.PREVIEW_SIZE,
                "default_result_size": ToolResultBudget.DEFAULT_RESULT_SIZE,
                "turn_budget": ToolResultBudget.TURN_BUDGET,
                "tool_overrides_count": len(budget._tool_overrides),
            },
        }

    AgentToolRegistry.register_tool(
        name="token_budget_status",
        description="查看当前 Token 预算状态 (使用量/续传次数/收益递减检测/工具结果配置)",
        func=_token_budget_status,
        schema={
            "type": "object",
            "properties": {},
        },
        category="budget",
    )

    # ----------------------------------------------------------
    # 工具 2: token_estimate — 估算文本 token 数
    # ----------------------------------------------------------
    def _token_estimate(text: str) -> Dict:
        """估算给定文本的 token 数 (中英文混合感知)"""
        estimator = get_token_estimator()
        estimated = estimator.estimate_tokens(text)
        return {
            "text_length": len(text),
            "estimated_tokens": estimated,
            "chars_per_token": round(len(text) / max(estimated, 1), 1),
            "preview": text[:100] + ("..." if len(text) > 100 else ""),
        }

    AgentToolRegistry.register_tool(
        name="token_estimate",
        description="估算给定文本的 token 数量 (支持中英文混合，返回字符数和估算 token 数)",
        func=_token_estimate,
        schema={
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "需要估算 token 数的文本内容",
                },
            },
            "required": ["text"],
        },
        category="budget",
    )

    stats = AgentToolRegistry.get_stats()
    budget_tools = [t for t in stats.get("tool_names", []) if "token" in t or "budget" in t]
    logger.info(
        f"[TokenBudget] Token 预算管理工具注册完成: {budget_tools}"
    )
