"""
V15.0 四层上下文压缩器 — 对标 Claude Code 四层压缩管线

层级:
  Layer 1: Snip — 移除旧工具结果内容 (轻量截断)
  Layer 2: Microcompact — 单条工具结果压缩
  Layer 3: Context Collapse — 折叠旧上下文段为摘要
  Layer 4: AutoCompact — 完整对话压缩 (超阈值时触发)

小说创作适配: 压缩摘要模板从代码导向改为创作导向
  (角色状态、情节进展、伏笔追踪、世界观一致性)
"""

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 显式引用保护：这些标记来自用户主动操作（#锚点 / 选中片段 / 附件 / 引用回复）。
# 压缩时即使落在旧消息里也必须保留，不能被摘要掉（2026-12-08 认知 P1-8）。
_EXPLICIT_CONTEXT_MARKERS = (
    "【上下文引用 - ",
    "【作者当前在编辑器选中的正文片段",
    "【文本附件 - ",
    "【引用 ",
)


def _is_explicit_context_message(msg: Any) -> bool:
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return False
    content = str(msg.get("content") or "")
    return any(marker in content for marker in _EXPLICIT_CONTEXT_MARKERS)


def _keep_with_explicit_refs(messages: List[Dict]) -> List[Dict]:
    """最近 4 条 + 任何带显式引用标记的旧消息（按原顺序）。"""
    keep = set(range(max(0, len(messages) - 4), len(messages)))
    for idx, msg in enumerate(messages):
        if _is_explicit_context_message(msg):
            keep.add(idx)
    return [messages[i] for i in sorted(keep)]


@dataclass
class CompressionStats:
    """压缩统计"""
    original_tokens: int = 0
    compressed_tokens: int = 0
    messages_removed: int = 0
    layers_applied: List[str] = field(default_factory=list)
    compression_ratio: float = 0.0


class FourLayerCompressor:
    """
    四层上下文压缩器

    对标 Claude Code 的四层压缩管线，适配小说创作场景。
    """

    def __init__(
        self,
        # 压缩预算与「上下文窗口」同源：曾经写死 128000，导致 1M 窗口的模型
        # 在 96k 就被 AutoCompact 折叠（用户 2026-10-20 反馈「128k 要改成 1M」）。
        max_tokens: Optional[int] = None,
        snip_threshold: float = 0.6,
        collapse_threshold: float = 0.75,
        compact_threshold: float = 0.9,
        protect_first_n: int = 3,
        protect_last_n: int = 6,
    ):
        if max_tokens is None:
            from app.core.context_limits import DEFAULT_CONTEXT_WINDOW

            max_tokens = DEFAULT_CONTEXT_WINDOW
        self.max_tokens = max_tokens
        self.snip_threshold = snip_threshold
        self.collapse_threshold = collapse_threshold
        self.compact_threshold = compact_threshold
        self.protect_first_n = protect_first_n
        self.protect_last_n = protect_last_n

    async def compress(
        self,
        messages: List[Dict[str, Any]],
        token_budget: Any = None,
    ) -> List[Dict[str, Any]]:
        """
        四层压缩管线入口

        按层级逐步压缩，直到 Token 数降到安全范围。
        """
        stats = CompressionStats()
        stats.original_tokens = self.estimate_tokens(messages)

        # Layer 1: Snip — 截断旧工具结果
        messages = self._layer1_snip(messages)
        stats.layers_applied.append("snip")

        current_tokens = self.estimate_tokens(messages)
        target = self._get_target_tokens(token_budget)

        if current_tokens <= target * self.snip_threshold:
            stats.compressed_tokens = current_tokens
            stats.compression_ratio = 1 - (current_tokens / max(stats.original_tokens, 1))
            return messages

        # Layer 2: Microcompact — 压缩单条工具结果
        messages = self._layer2_microcompact(messages)
        stats.layers_applied.append("microcompact")

        current_tokens = self.estimate_tokens(messages)
        if current_tokens <= target * self.collapse_threshold:
            stats.compressed_tokens = current_tokens
            stats.compression_ratio = 1 - (current_tokens / max(stats.original_tokens, 1))
            return messages

        # Layer 3: Context Collapse — 折叠旧上下文
        messages = self._layer3_collapse(messages)
        stats.layers_applied.append("collapse")

        current_tokens = self.estimate_tokens(messages)
        if current_tokens <= target * self.compact_threshold:
            stats.compressed_tokens = current_tokens
            stats.compression_ratio = 1 - (current_tokens / max(stats.original_tokens, 1))
            return messages

        # Layer 4: AutoCompact — 完整对话压缩
        messages = await self._layer4_auto_compact(messages)
        stats.layers_applied.append("auto_compact")

        stats.compressed_tokens = self.estimate_tokens(messages)
        stats.compression_ratio = 1 - (stats.compressed_tokens / max(stats.original_tokens, 1))

        logger.info(
            f"[Compressor] 压缩完成: {stats.original_tokens}→{stats.compressed_tokens} tokens "
            f"(ratio={stats.compression_ratio:.1%}), layers={stats.layers_applied}"
        )

        return messages

    # --------------------------------------------------------
    # Layer 1: Snip — 截断旧工具结果
    # --------------------------------------------------------

    def _layer1_snip(self, messages: List[Dict]) -> List[Dict]:
        """
        截断旧的工具调用结果到 200 字符。
        保留最近 protect_last_n 条消息的完整内容。
        """
        result = []
        total = len(messages)
        protected_start = max(0, total - self.protect_last_n)

        for i, msg in enumerate(messages):
            if msg.get("role") == "tool" and i < protected_start:
                content = msg.get("content", "")
                if len(content) > 200:
                    msg = dict(msg)
                    msg["content"] = content[:200] + "... [已截断]"
            result.append(msg)

        return result

    # --------------------------------------------------------
    # Layer 2: Microcompact — 压缩单条工具结果
    # --------------------------------------------------------

    def _layer2_microcompact(self, messages: List[Dict]) -> List[Dict]:
        """
        对较长的工具结果进行智能压缩:
        - 保留关键数据 (JSON 字段名、数值)
        - 移除冗余描述
        - 截断到 500 字符
        """
        result = []
        total = len(messages)
        protected_start = max(0, total - self.protect_last_n)

        for i, msg in enumerate(messages):
            if msg.get("role") == "tool" and i < protected_start:
                content = msg.get("content", "")
                if len(content) > 500:
                    msg = dict(msg)
                    msg["content"] = self._microcompact_content(content, 500)
            result.append(msg)

        return result

    def _microcompact_content(self, content: str, max_len: int) -> str:
        """智能压缩单条内容"""
        # 尝试解析为 JSON 并提取关键字段
        try:
            data = json.loads(content)
            if isinstance(data, dict):
                # 保留键名和短值
                compact = {}
                for k, v in data.items():
                    v_str = str(v)
                    if len(v_str) > 100:
                        compact[k] = v_str[:100] + "..."
                    else:
                        compact[k] = v
                result = json.dumps(compact, ensure_ascii=False, indent=None)
                if len(result) <= max_len:
                    return result
        except (json.JSONDecodeError, ValueError) as exc:
            logger.debug("[context_compressor] Suppressed: %s", exc)

        # 非 JSON: 提取前 max_len 字符
        return content[:max_len] + "... [已压缩]"

    # --------------------------------------------------------
    # Layer 3: Context Collapse — 折叠旧上下文
    # --------------------------------------------------------

    def _layer3_collapse(self, messages: List[Dict]) -> List[Dict]:
        """
        将中间段消息折叠为一条摘要。
        保留: system 消息 + 前 N 条 + 后 M 条
        """
        if len(messages) <= self.protect_first_n + self.protect_last_n + 2:
            return messages

        # 分类消息
        system_msgs = []
        early_msgs = []
        middle_msgs = []
        late_msgs = []

        for i, msg in enumerate(messages):
            if msg.get("role") == "system":
                system_msgs.append(msg)
            elif i < self.protect_first_n:
                early_msgs.append(msg)
            elif i >= len(messages) - self.protect_last_n:
                late_msgs.append(msg)
            else:
                middle_msgs.append(msg)

        if not middle_msgs:
            return messages

        # 生成折叠摘要 (创作导向)
        summary = self._generate_creative_summary(middle_msgs)
        collapse_msg = {
            "role": "system",
            "content": f"[上下文折叠: {len(middle_msgs)} 条历史消息]\n{summary}"
        }

        return system_msgs[:2] + early_msgs + [collapse_msg] + late_msgs

    def _generate_creative_summary(self, messages: List[Dict]) -> str:
        """
        生成创作导向的上下文摘要。
        提取: 角色状态、情节进展、伏笔、决策等关键信息。
        """
        summaries = []
        user_points = []
        assistant_points = []

        for msg in messages:
            role = msg.get("role", "")
            content = msg.get("content", "") or ""

            if not content or content.startswith("[上下文"):
                continue

            # 提取前 80 字符作为要点
            snippet = content[:80].replace("\n", " ").strip()
            if len(content) > 80:
                snippet += "..."

            if role == "user":
                user_points.append(snippet)
            elif role == "assistant":
                assistant_points.append(snippet)
            elif role == "tool":
                # 工具结果只保留工具名
                tool_name = msg.get("name", "unknown")
                summaries.append(f"  [工具:{tool_name}] {snippet[:50]}")

        if user_points:
            summaries.insert(0, f"用户请求 ({len(user_points)} 条):")
            for p in user_points[:3]:
                summaries.append(f"  - {p}")
            if len(user_points) > 3:
                summaries.append(f"  ... 等 {len(user_points)} 条")

        if assistant_points:
            summaries.append(f"AI 响应 ({len(assistant_points)} 条):")
            for p in assistant_points[:3]:
                summaries.append(f"  - {p}")

        return "\n".join(summaries) if summaries else "[无关键信息]"

    # --------------------------------------------------------
    # Layer 4: AutoCompact — 完整对话压缩
    # --------------------------------------------------------

    async def _layer4_auto_compact(self, messages: List[Dict]) -> List[Dict]:
        """
        完整对话压缩 — 使用 LLM 生成结构化摘要。
        如果 LLM 不可用，降级为规则压缩。
        """
        # 尝试 LLM 压缩
        try:
            compressed = await self._llm_compact(messages)
            if compressed:
                return compressed
        except Exception as e:
            logger.warning(f"[Compressor] LLM 压缩失败，降级为规则压缩: {e}")

        # 降级: 激进规则压缩
        return self._aggressive_compress(messages)

    async def _llm_compact(self, messages: List[Dict]) -> Optional[List[Dict]]:
        """使用 LLM 生成结构化摘要"""
        try:
            from app.core.llm_helper import call_llm

            # 提取需要压缩的消息内容
            content_parts = []
            for msg in messages:
                role = msg.get("role", "")
                content = msg.get("content", "") or ""
                if content and role != "system":
                    content_parts.append(f"[{role}]: {content[:200]}")

            if not content_parts:
                return None

            compact_prompt = (
                "请将以下对话历史压缩为结构化摘要，保留关键信息。\n"
                "摘要格式:\n"
                "1. 用户核心需求\n"
                "2. 已完成的关键步骤\n"
                "3. 当前工作状态\n"
                "4. 待处理的任务\n"
                "5. 重要的创作决策和约束\n\n"
                f"对话历史 ({len(content_parts)} 条):\n"
                + "\n".join(content_parts[:30])
            )

            summary = await call_llm(
                messages=[{"role": "user", "content": compact_prompt}],
                temperature=0.1,
                max_tokens=1000,
                feature_domain="writing",
            )

            # 保留 system 消息 + 最近消息（显式引用的旧消息必须保留，不能被摘要掉）
            system_msgs = [m for m in messages if m.get("role") == "system"]
            recent_msgs = _keep_with_explicit_refs(messages)

            summary_msg = {
                "role": "system",
                "content": f"[对话压缩摘要]\n{summary}"
            }

            return system_msgs[:1] + [summary_msg] + recent_msgs

        except Exception:
            return None

    def _aggressive_compress(self, messages: List[Dict]) -> List[Dict]:
        """激进压缩: 只保留 system + 最后 4 条（显式引用的旧消息仍保留）"""
        system_msgs = [m for m in messages if m.get("role") == "system"]
        recent_msgs = _keep_with_explicit_refs(messages)

        removed = len(messages) - len(system_msgs) - len(recent_msgs)
        if removed <= 0:
            return messages

        summary = {
            "role": "system",
            "content": f"[激进压缩: {removed} 条消息已移除，保留最近 {len(recent_msgs)} 条]"
        }

        return system_msgs[:1] + [summary] + recent_msgs

    # --------------------------------------------------------
    # Token 估算
    # --------------------------------------------------------

    def estimate_tokens(self, messages: List[Dict]) -> int:
        """粗略估算 Token 数 (中文约 2 字符/token)"""
        total = 0
        for msg in messages:
            content = msg.get("content", "")
            if content:
                total += len(content) // 2 + 50
            # tool_calls 也有 token 开销
            if msg.get("tool_calls"):
                total += 200
        return total

    def _get_target_tokens(self, token_budget: Any) -> int:
        """获取目标 Token 数"""
        if token_budget and hasattr(token_budget, 'compression_trigger'):
            return token_budget.compression_trigger
        return int(self.max_tokens * self.collapse_threshold)


# ============================================================
# 全局单例
# ============================================================

_compressor_instance: Optional[FourLayerCompressor] = None


def get_compressor() -> FourLayerCompressor:
    """获取全局压缩器单例"""
    global _compressor_instance
    if _compressor_instance is None:
        _compressor_instance = FourLayerCompressor()
    return _compressor_instance
