"""
V18.0 GEPA 自我学习闭环 — 对标 Hermes Agent GEPA (Generative Experience & Prompt Augmentation)

核心流程:
  1. 轨迹捕获 (Trace Capture) — 记录 Agent 每次工具调用的完整轨迹
  2. 成功判定 (Success Detection) — 自动识别成功的执行序列
  3. 经验提炼 (Experience Distillation) — 将成功轨迹提炼为结构化 Skill
  4. 技能沉淀 (Skill Crystallization) — 写入 skills.md 持久化
  5. 技能召回 (Skill Retrieval) — 遇到相似问题时自动匹配并应用

对标:
  - Hermes Agent GEPA 自我提升闭环
  - Hermes skills.md 自创技能系统
"""

import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.paths import ROOT_DIR, SKILLS_ROOT, safe_save_json, safe_load_json
from app.core.agent_tool_registry import AgentToolRegistry

logger = logging.getLogger(__name__)

# ============================================================
# 持久化路径
# ============================================================

GEPA_DIR = ROOT_DIR / "data" / "gepa"
TRACES_PATH = GEPA_DIR / "traces.json"
SKILLS_DIR = SKILLS_ROOT / "_learned"
SKILLS_INDEX_PATH = GEPA_DIR / "skills_index.json"


def _ensure_gepa_dirs():
    """确保 GEPA 持久化目录存在"""
    GEPA_DIR.mkdir(parents=True, exist_ok=True)
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# 1. ExecutionTrace 数据类
# ============================================================

@dataclass
class ExecutionTrace:
    """记录一次 Agent 任务执行的完整轨迹"""
    id: str                                        # 轨迹ID
    timestamp: float                               # 时间戳
    task_description: str                          # 任务描述
    tool_calls: List[Dict] = field(default_factory=list)  # 工具调用序列
    outcome: str = "pending"                       # "success" | "failure" | "partial" | "pending"
    total_duration_ms: float = 0.0                 # 总耗时
    retry_count: int = 0                           # 重试次数
    context_tags: List[str] = field(default_factory=list)  # 上下文标签
    token_usage: int = 0                           # Token消耗


# ============================================================
# 2. LearnedSkill 数据类
# ============================================================

@dataclass
class LearnedSkill:
    """从成功轨迹中提炼出的结构化 Skill"""
    id: str                                        # 技能ID
    name: str                                      # 技能名称
    description: str                               # 技能描述
    trigger_pattern: str                           # 触发模式（匹配什么类型的问题）
    tool_sequence: List[Dict] = field(default_factory=list)  # 工具调用模板序列
    success_rate: float = 1.0                      # 历史成功率
    usage_count: int = 0                           # 使用次数
    last_used: float = 0.0                         # 最后使用时间
    created_from: str = ""                         # 来源轨迹ID
    markdown_content: str = ""                     # 完整的 Skill Markdown 文档
    tags: List[str] = field(default_factory=list)  # 标签
    confidence: float = 0.8                        # 置信度 (0-1)


# ============================================================
# 3. TraceCapture — 轨迹捕获器
# ============================================================

class TraceCapture:
    """
    记录 Agent 每次执行的完整轨迹。

    使用内存列表 + JSON 文件持久化：
    - 活跃轨迹保存在内存中（_active_traces）
    - 完成的轨迹追加到 JSON 文件（traces.json）
    """

    def __init__(self):
        self._active_traces: Dict[str, ExecutionTrace] = {}
        self._completed_traces: List[ExecutionTrace] = []
        self._load_completed_traces()

    # ---- 内部持久化方法 ----

    def _load_completed_traces(self):
        """从 JSON 文件加载已完成轨迹"""
        data = safe_load_json(TRACES_PATH, {"traces": []})
        raw_list = data.get("traces", [])
        for raw in raw_list:
            try:
                trace = ExecutionTrace(
                    id=raw["id"],
                    timestamp=raw["timestamp"],
                    task_description=raw["task_description"],
                    tool_calls=raw.get("tool_calls", []),
                    outcome=raw.get("outcome", "pending"),
                    total_duration_ms=raw.get("total_duration_ms", 0.0),
                    retry_count=raw.get("retry_count", 0),
                    context_tags=raw.get("context_tags", []),
                    token_usage=raw.get("token_usage", 0),
                )
                self._completed_traces.append(trace)
            except (KeyError, TypeError) as e:
                logger.warning(f"[TraceCapture] 加载轨迹失败: {e}")

    def _persist_traces(self):
        """将所有已完成轨迹持久化到 JSON 文件"""
        _ensure_gepa_dirs()
        data = {
            "traces": [asdict(t) for t in self._completed_traces],
            "last_updated": time.time(),
        }
        safe_save_json(TRACES_PATH, data)

    # ---- 公开接口 ----

    def start_trace(self, task_description: str, context_tags: List[str] = None) -> str:
        """
        开始记录新轨迹，返回 trace_id。

        Args:
            task_description: 任务描述文本
            context_tags: 可选的上下文标签列表（如 ["角色创建", "大纲生成"]）

        Returns:
            str: 新生成的 trace_id
        """
        trace_id = f"trace_{uuid.uuid4().hex[:12]}"
        trace = ExecutionTrace(
            id=trace_id,
            timestamp=time.time(),
            task_description=task_description,
            tool_calls=[],
            outcome="pending",
            total_duration_ms=0.0,
            retry_count=0,
            context_tags=context_tags or [],
            token_usage=0,
        )
        self._active_traces[trace_id] = trace
        logger.info(f"[GEPA] 开始轨迹记录: {trace_id} — {task_description[:50]}")
        return trace_id

    def record_tool_call(
        self,
        trace_id: str,
        tool_name: str,
        args: Dict,
        result: Any,
        success: bool,
        duration_ms: float,
    ):
        """
        记录一次工具调用。

        Args:
            trace_id: 轨迹ID
            tool_name: 工具名称
            args: 工具参数
            result: 工具返回结果
            success: 是否成功
            duration_ms: 本次调用耗时（毫秒）
        """
        if trace_id not in self._active_traces:
            logger.warning(f"[GEPA] 轨迹 {trace_id} 不存在，忽略工具调用记录")
            return

        trace = self._active_traces[trace_id]
        call_record = {
            "tool_name": tool_name,
            "args": _sanitize_for_json(args),
            "result": _sanitize_for_json(result),
            "success": success,
            "duration_ms": duration_ms,
            "recorded_at": time.time(),
        }
        trace.tool_calls.append(call_record)

    def end_trace(self, trace_id: str, outcome: str) -> Optional[ExecutionTrace]:
        """
        结束轨迹，返回完整的 ExecutionTrace。

        Args:
            trace_id: 轨迹ID
            outcome: 执行结果 "success" | "failure" | "partial"

        Returns:
            Optional[ExecutionTrace]: 完整的轨迹对象，如果 trace_id 不存在返回 None
        """
        if trace_id not in self._active_traces:
            logger.warning(f"[GEPA] 轨迹 {trace_id} 不存在，无法结束")
            return None

        trace = self._active_traces.pop(trace_id)
        trace.outcome = outcome
        trace.total_duration_ms = (time.time() - trace.timestamp) * 1000

        # 统计重试次数：同一工具连续失败后再次调用算作重试
        retry_count = 0
        prev_failed = False
        for call in trace.tool_calls:
            if prev_failed and call.get("success", False):
                retry_count += 1
            prev_failed = not call.get("success", True)
        trace.retry_count = retry_count

        # 统计 token 使用（从结果中提取，如果有的话）
        total_tokens = 0
        for call in trace.tool_calls:
            result = call.get("result", {})
            if isinstance(result, dict):
                total_tokens += result.get("token_usage", 0)
                total_tokens += result.get("tokens_used", 0)
        trace.token_usage = total_tokens

        # 移入已完成列表并持久化
        self._completed_traces.append(trace)
        self._persist_traces()

        logger.info(
            f"[GEPA] 轨迹结束: {trace_id} | 结果={outcome} | "
            f"工具调用={len(trace.tool_calls)}步 | "
            f"耗时={trace.total_duration_ms:.0f}ms"
        )
        return trace

    def get_recent_traces(self, limit: int = 50) -> List[ExecutionTrace]:
        """
        获取最近的轨迹。

        Args:
            limit: 返回数量上限

        Returns:
            List[ExecutionTrace]: 按时间倒序排列的轨迹列表
        """
        sorted_traces = sorted(
            self._completed_traces, key=lambda t: t.timestamp, reverse=True
        )
        return sorted_traces[:limit]

    def get_traces_by_tag(self, tag: str) -> List[ExecutionTrace]:
        """
        按标签获取轨迹。

        Args:
            tag: 上下文标签

        Returns:
            List[ExecutionTrace]: 包含指定标签的轨迹列表
        """
        return [
            t for t in self._completed_traces
            if tag in t.context_tags
        ]


# ============================================================
# 4. SuccessDetector — 成功判定器
# ============================================================

class SuccessDetector:
    """
    自动识别成功的执行序列。

    判定逻辑:
    - is_successful: 严格判定（outcome=success, 重试<=2, 耗时合理）
    - is_worth_learning: 判定是否值得提炼为 Skill
    - compute_quality_score: 综合质量评分
    """

    # 质量评分权重
    WEIGHT_OUTCOME = 0.30
    WEIGHT_RETRY = 0.20
    WEIGHT_DURATION = 0.20
    WEIGHT_TOOL_SUCCESS = 0.15
    WEIGHT_TOKEN_EFFICIENCY = 0.15

    # 合理耗时上限（毫秒）
    MAX_REASONABLE_DURATION_MS = 300_000  # 5 分钟

    def is_successful(self, trace: ExecutionTrace) -> bool:
        """
        判定轨迹是否成功。

        条件:
        - outcome == "success"
        - 重试次数 <= 2
        - 总耗时在合理范围内
        - 至少有一次工具调用

        Args:
            trace: 待判定的轨迹

        Returns:
            bool: 是否成功
        """
        if trace.outcome != "success":
            return False
        if trace.retry_count > 2:
            return False
        if trace.total_duration_ms > self.MAX_REASONABLE_DURATION_MS:
            return False
        if len(trace.tool_calls) == 0:
            return False
        # 至少有一次成功的工具调用
        has_success = any(c.get("success", False) for c in trace.tool_calls)
        return has_success

    def is_worth_learning(self, trace: ExecutionTrace) -> bool:
        """
        判定是否值得学习为 Skill。

        条件:
        - 轨迹成功
        - 工具调用 >= 2 步（单步操作太简单，不值得学习）
        - 非平凡任务（任务描述长度 > 5 字符，排除空描述）
        - 质量分 >= 0.5

        Args:
            trace: 待判定的轨迹

        Returns:
            bool: 是否值得学习
        """
        if not self.is_successful(trace):
            return False
        if len(trace.tool_calls) < 2:
            return False
        if len(trace.task_description.strip()) < 5:
            return False
        quality = self.compute_quality_score(trace)
        if quality < 0.5:
            return False
        return True

    def compute_quality_score(self, trace: ExecutionTrace) -> float:
        """
        计算轨迹质量分 (0-1)。

        考虑因素:
        - 执行结果（success=1.0, partial=0.5, failure=0.0）
        - 重试次数（0次=1.0，每多一次-0.2）
        - 耗时效率（越快越好，超过阈值急剧下降）
        - 工具调用成功率
        - Token 效率（token 越少越好，但不过分惩罚）

        Args:
            trace: 待评分的轨迹

        Returns:
            float: 质量分 (0-1)
        """
        # 1. 结果分
        outcome_score = {
            "success": 1.0,
            "partial": 0.5,
            "failure": 0.0,
            "pending": 0.0,
        }.get(trace.outcome, 0.0)

        # 2. 重试分（0次重试=1.0，每次-0.2，最低0.0）
        retry_score = max(0.0, 1.0 - trace.retry_count * 0.2)

        # 3. 耗时效率分
        if trace.total_duration_ms <= 0:
            duration_score = 1.0
        elif trace.total_duration_ms <= 10_000:
            duration_score = 1.0  # 10秒内满分
        elif trace.total_duration_ms <= 60_000:
            duration_score = 0.8  # 1分钟内
        elif trace.total_duration_ms <= self.MAX_REASONABLE_DURATION_MS:
            duration_score = 0.5  # 5分钟内
        else:
            duration_score = 0.1  # 超时

        # 4. 工具调用成功率
        if trace.tool_calls:
            success_count = sum(1 for c in trace.tool_calls if c.get("success", False))
            tool_success_score = success_count / len(trace.tool_calls)
        else:
            tool_success_score = 0.0

        # 5. Token 效率分（基于经验阈值）
        if trace.token_usage <= 0:
            token_score = 1.0  # 无 token 数据时给满分
        elif trace.token_usage <= 2000:
            token_score = 1.0
        elif trace.token_usage <= 5000:
            token_score = 0.8
        elif trace.token_usage <= 15000:
            token_score = 0.6
        elif trace.token_usage <= 50000:
            token_score = 0.3
        else:
            token_score = 0.1

        # 加权求和
        total = (
            self.WEIGHT_OUTCOME * outcome_score
            + self.WEIGHT_RETRY * retry_score
            + self.WEIGHT_DURATION * duration_score
            + self.WEIGHT_TOOL_SUCCESS * tool_success_score
            + self.WEIGHT_TOKEN_EFFICIENCY * token_score
        )

        return round(max(0.0, min(1.0, total)), 4)


# ============================================================
# 5. ExperienceDistiller — 经验提炼器
# ============================================================

# 辅助性工具名（提炼 Skill 时过滤掉这些）
_AUXILIARY_TOOLS = {
    "get_status", "check_status", "log", "debug", "noop",
    "heartbeat", "ping", "get_version", "health_check",
}

# 常见任务模式 → Skill 名称映射
_TASK_PATTERNS = {
    "角色": "角色",
    "人物": "角色",
    "大纲": "大纲",
    "章节": "章节",
    "正文": "正文写作",
    "写作": "正文写作",
    "伏笔": "伏笔管理",
    "因果": "因果链",
    "素材": "素材",
    "搜索": "检索",
    "查询": "检索",
    "保存": "数据持久化",
    "导出": "导出",
    "分析": "分析",
    "生成": "生成",
    "创建": "创建",
    "修改": "修改",
    "删除": "删除",
}


class ExperienceDistiller:
    """
    将成功轨迹提炼为结构化 Skill。

    提炼流程（纯规则，不依赖外部 LLM）:
    1. 分析工具调用序列，提取关键步骤
    2. 泛化参数（将具体值替换为占位符）
    3. 生成 Skill 名称和描述
    4. 构建触发模式
    5. 生成 Markdown 文档
    """

    async def distill(self, trace: ExecutionTrace) -> Optional[LearnedSkill]:
        """
        从成功轨迹提炼 Skill。

        Args:
            trace: 成功的执行轨迹

        Returns:
            Optional[LearnedSkill]: 提炼出的 Skill，如果提炼失败返回 None
        """
        key_steps = self._extract_key_steps(trace.tool_calls)
        if not key_steps:
            logger.info(f"[GEPA] 轨迹 {trace.id} 无有效关键步骤，跳过提炼")
            return None

        # 泛化参数
        generalized_steps = []
        for step in key_steps:
            gen_step = {
                "tool_name": step["tool_name"],
                "args_template": self._generalize_args(step.get("args", {})),
                "description": f"调用 {step['tool_name']} 工具",
            }
            generalized_steps.append(gen_step)

        # 生成名称和描述
        skill_name = self._generate_skill_name(trace.task_description, trace.context_tags)
        skill_description = self._generate_description(trace, key_steps)

        # 生成触发模式
        trigger_pattern = self._generate_trigger_pattern(trace.task_description, trace.context_tags)

        # 构建 LearnedSkill
        skill_id = f"skill_{uuid.uuid4().hex[:12]}"
        skill = LearnedSkill(
            id=skill_id,
            name=skill_name,
            description=skill_description,
            trigger_pattern=trigger_pattern,
            tool_sequence=generalized_steps,
            success_rate=1.0,
            usage_count=0,
            last_used=0.0,
            created_from=trace.id,
            markdown_content="",  # 稍后填充
            tags=list(trace.context_tags),
            confidence=0.8,
        )

        # 生成 Markdown 文档
        skill.markdown_content = self._generate_markdown(skill)

        logger.info(f"[GEPA] 提炼 Skill: {skill.name} (来自轨迹 {trace.id})")
        return skill

    def _extract_key_steps(self, tool_calls: List[Dict]) -> List[Dict]:
        """
        提取关键步骤（过滤掉辅助性调用）。

        过滤规则:
        - 移除辅助性工具（get_status, ping 等）
        - 移除失败的调用
        - 保留所有业务逻辑相关的工具调用

        Args:
            tool_calls: 原始工具调用序列

        Returns:
            List[Dict]: 关键步骤列表
        """
        key_steps = []
        for call in tool_calls:
            tool_name = call.get("tool_name", "")
            # 过滤辅助性工具
            if tool_name.lower() in _AUXILIARY_TOOLS:
                continue
            # 过滤失败的调用
            if not call.get("success", False):
                continue
            key_steps.append({
                "tool_name": tool_name,
                "args": call.get("args", {}),
                "duration_ms": call.get("duration_ms", 0),
            })
        return key_steps

    def _generalize_args(self, args: Dict) -> Dict:
        """
        泛化参数（具体值 -> 占位符模板）。

        规则:
        - 数字 ID → "{id}"
        - 长字符串（>20字符）→ "{text}"
        - 短字符串保留（可能是枚举值/类型名）
        - 布尔值保留
        - 列表 → "{list}"
        - 嵌套字典 → 递归处理

        Args:
            args: 原始参数字典

        Returns:
            Dict: 泛化后的参数模板
        """
        generalized = {}
        for key, value in args.items():
            if isinstance(value, bool):
                generalized[key] = value
            elif isinstance(value, (int, float)):
                # 数字类型：如果是整数且 > 10，视为 ID
                if isinstance(value, int) and value > 10:
                    generalized[key] = f"{{id}}"
                else:
                    generalized[key] = f"{{number}}"
            elif isinstance(value, str):
                if len(value) > 20:
                    generalized[key] = "{text}"
                elif value.isdigit() and int(value) > 10:
                    generalized[key] = "{id}"
                else:
                    generalized[key] = value  # 保留短字符串（可能是类型/枚举）
            elif isinstance(value, list):
                generalized[key] = "{list}"
            elif isinstance(value, dict):
                generalized[key] = self._generalize_args(value)
            elif value is None:
                generalized[key] = None
            else:
                generalized[key] = str(value)
        return generalized

    def _generate_trigger_pattern(self, task_desc: str, tags: List[str]) -> str:
        """
        生成触发匹配模式。

        从任务描述和标签中提取关键词，构建可用于匹配的模式字符串。
        格式: 逗号分隔的关键词列表。

        Args:
            task_desc: 任务描述
            tags: 上下文标签

        Returns:
            str: 触发模式字符串（逗号分隔的关键词）
        """
        keywords = set()

        # 从标签中提取
        for tag in tags:
            keywords.add(tag.strip())

        # 从任务描述中提取关键模式
        for pattern_keyword, category in _TASK_PATTERNS.items():
            if pattern_keyword in task_desc:
                keywords.add(category)

        # 从任务描述中提取动作词
        action_words = re.findall(
            r'(创建|生成|修改|删除|查询|搜索|分析|导出|保存|更新|设置|配置|计算|提取|整理)',
            task_desc,
        )
        for action in action_words:
            keywords.add(action)

        # 移除空字符串
        keywords.discard("")

        return ",".join(sorted(keywords)) if keywords else "通用任务"

    def _generate_skill_name(self, task_desc: str, tags: List[str]) -> str:
        """
        生成 Skill 名称。

        策略: 从标签和任务描述中提取核心信息，组合为简洁的名称。

        Args:
            task_desc: 任务描述
            tags: 上下文标签

        Returns:
            str: Skill 名称
        """
        # 优先使用标签
        if tags:
            tag_part = "、".join(tags[:3])
            return f"{tag_part}工作流"

        # 从任务描述提取
        for keyword, category in _TASK_PATTERNS.items():
            if keyword in task_desc:
                return f"{category}工作流"

        # 兜底：截取任务描述前 15 个字符
        short_desc = task_desc[:15].strip()
        return f"{short_desc}工作流"

    def _generate_description(self, trace: ExecutionTrace, key_steps: List[Dict]) -> str:
        """
        生成 Skill 描述。

        Args:
            trace: 原始轨迹
            key_steps: 关键步骤列表

        Returns:
            str: Skill 描述文本
        """
        tool_names = [s["tool_name"] for s in key_steps]
        unique_tools = list(dict.fromkeys(tool_names))  # 去重保序

        parts = []
        parts.append(f"基于成功执行轨迹提炼的自动化工作流。")
        parts.append(f"原始任务: {trace.task_description[:80]}")
        parts.append(f"涉及工具: {', '.join(unique_tools[:5])}")
        parts.append(f"共 {len(key_steps)} 个关键步骤。")

        return " ".join(parts)

    def _generate_markdown(self, skill: LearnedSkill) -> str:
        """
        生成 Skill 的 SKILL.md 标准格式文档（YAML frontmatter + Markdown 正文）。

        对标 OpenWrite SKILL.md 格式，与 skill_curator 保持一致，
        实现跨系统兼容。GEPA 技能额外包含 confidence/success_rate 等学习元数据。

        Args:
            skill: 已构建的 LearnedSkill 对象

        Returns:
            str: 完整的 SKILL.md 格式文档内容
        """
        # 构建 YAML frontmatter
        frontmatter_lines = [
            "---",
            f"name: {skill.name}",
            f"description: {skill.description or '（无描述）'}",
            f"type: auto_learned",
            f"version: 1.0.0",
            f"enabled: true",
            f"confidence: {skill.confidence:.2f}",
            f"success_rate: {skill.success_rate:.2%}",
            f"skill_id: {skill.id}",
            f"source_trace: {skill.created_from}",
        ]
        # keywords: 从 trigger_pattern 拆分
        if skill.trigger_pattern:
            frontmatter_lines.append("keywords:")
            for kw in skill.trigger_pattern.split(","):
                kw = kw.strip()
                if kw:
                    frontmatter_lines.append(f"  - {kw}")
        # tags
        if skill.tags:
            frontmatter_lines.append("tags:")
            for tag in skill.tags:
                frontmatter_lines.append(f"  - {tag}")
        frontmatter_lines.append("---")
        frontmatter = "\n".join(frontmatter_lines)

        # 构建 Markdown 正文
        body_lines = [
            "",
            f"# {skill.name}",
            "",
            "## 描述",
            skill.description or "（无描述）",
            "",
            "## 触发模式",
            f"当问题匹配以下关键词时自动触发: `{skill.trigger_pattern}`",
            "",
            "## 工具调用序列",
            "",
        ]

        for i, step in enumerate(skill.tool_sequence, 1):
            body_lines.append(f"### 步骤 {i}: {step.get('description', step['tool_name'])}")
            body_lines.append("")
            body_lines.append(f"- **工具**: `{step['tool_name']}`")
            args_template = step.get("args_template", {})
            if args_template:
                body_lines.append("- **参数模板**:")
                body_lines.append("  ```json")
                body_lines.append(f"  {json.dumps(args_template, ensure_ascii=False, indent=4)}")
                body_lines.append("  ```")
            body_lines.append("")

        body_lines.extend([
            "## 使用说明",
            "",
            "1. 当遇到匹配的任务时，系统会自动建议此 Skill",
            "2. 将模板参数替换为实际值即可执行",
            "3. 执行后系统会自动记录反馈并更新置信度",
            "",
            "---",
            f"*自动生成于 {time.strftime('%Y-%m-%d %H:%M:%S')} | 来源: GEPA 自我学习 | Skill ID: {skill.id}*",
            "",
        ])

        return frontmatter + "\n" + "\n".join(body_lines)


# ============================================================
# 6. SkillRepository — 技能仓库（对标 Hermes skills.md）
# ============================================================

class SkillRepository:
    """
    管理已学习的 Skill — 对标 Hermes skills.md。

    存储策略:
    - 每个 Skill 保存为独立的 Markdown 文件（skills/<skill_id>.md）
    - 维护一个 JSON 索引文件（skills_index.json）用于快速查询
    - 支持导出为完整的合并 Markdown 文档
    """

    def __init__(self, base_dir: str = None):
        """
        初始化，加载已有 skills。

        Args:
            base_dir: 可选的基础目录，默认使用项目根目录下的 data/gepa/
        """
        _ensure_gepa_dirs()
        self._skills: Dict[str, LearnedSkill] = {}
        self._load_index()

    # ---- 内部持久化方法 ----

    def _load_index(self):
        """从 JSON 索引文件加载 Skill 元数据"""
        data = safe_load_json(SKILLS_INDEX_PATH, {"skills": {}})
        skills_data = data.get("skills", {})
        for skill_id, raw in skills_data.items():
            try:
                skill = LearnedSkill(
                    id=raw["id"],
                    name=raw["name"],
                    description=raw["description"],
                    trigger_pattern=raw["trigger_pattern"],
                    tool_sequence=raw.get("tool_sequence", []),
                    success_rate=raw.get("success_rate", 1.0),
                    usage_count=raw.get("usage_count", 0),
                    last_used=raw.get("last_used", 0.0),
                    created_from=raw.get("created_from", ""),
                    markdown_content=raw.get("markdown_content", ""),
                    tags=raw.get("tags", []),
                    confidence=raw.get("confidence", 0.8),
                )
                self._skills[skill_id] = skill
            except (KeyError, TypeError) as e:
                logger.warning(f"[SkillRepository] 加载 Skill 失败 ({skill_id}): {e}")
        logger.info(f"[SkillRepository] 加载 {len(self._skills)} 个已有 Skill")
        # P0-6 自愈：若索引缺失/为空，但 skills/_learned/*.md 存在，则从磁盘 md 自动重建索引，
        # 避免打包环境 gepa/ 为空时出现「标题学习 0 vs 目录卡片学习 2」计数打架。
        if not self._skills and SKILLS_DIR.is_dir():
            healed = 0
            for md_file in sorted(SKILLS_DIR.glob("*.md")):
                try:
                    content = md_file.read_text(encoding="utf-8")
                    if '"data": "test"' in content:
                        continue  # 跳过历史测试残留
                    sid = md_file.stem
                    title_line = next(
                        (ln.lstrip("#").strip() for ln in content.splitlines() if ln.strip().startswith("#")),
                        sid,
                    )
                    self._skills[sid] = LearnedSkill(
                        id=sid,
                        name=title_line or sid,
                        description=f"从本地学习记录恢复：{title_line or sid}",
                        trigger_pattern=title_line or sid,
                        tool_sequence=[],
                        markdown_content=content,
                    )
                    healed += 1
                except Exception as exc:
                    logger.warning(f"[SkillRepository] 从磁盘恢复 Skill 失败 ({md_file.name}): {exc}")
            if healed:
                logger.info(f"[SkillRepository] 已从 {SKILLS_DIR} 自愈重建 {healed} 个学习技能索引")

    def _save_index(self):
        """保存 Skill 索引到 JSON 文件"""
        _ensure_gepa_dirs()
        data = {
            "skills": {sid: asdict(s) for sid, s in self._skills.items()},
            "last_updated": time.time(),
            "total_count": len(self._skills),
        }
        safe_save_json(SKILLS_INDEX_PATH, data)

    def _save_skill_markdown(self, skill: LearnedSkill):
        """保存单个 Skill 的 Markdown 文件"""
        _ensure_gepa_dirs()
        md_path = SKILLS_DIR / f"{skill.id}.md"
        try:
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(skill.markdown_content)
        except IOError as e:
            logger.error(f"[SkillRepository] 保存 Skill Markdown 失败: {md_path} → {e}")

    def _delete_skill_markdown(self, skill_id: str):
        """删除单个 Skill 的 Markdown 文件"""
        md_path = SKILLS_DIR / f"{skill_id}.md"
        try:
            if md_path.exists():
                md_path.unlink()
        except IOError as e:
            logger.warning(f"[SkillRepository] 删除 Skill Markdown 失败: {md_path} → {e}")

    # ---- 公开接口 ----

    def save_skill(self, skill: LearnedSkill) -> bool:
        """
        保存 Skill 到 skills.md 文件。

        同时更新索引和 Markdown 文件。

        Args:
            skill: 要保存的 Skill 对象

        Returns:
            bool: 保存是否成功
        """
        try:
            self._skills[skill.id] = skill
            self._save_skill_markdown(skill)
            self._save_index()
            logger.info(f"[SkillRepository] 保存 Skill: {skill.name} ({skill.id})")
            return True
        except Exception as e:
            logger.error(f"[SkillRepository] 保存 Skill 失败: {e}")
            return False

    def load_all_skills(self) -> List[LearnedSkill]:
        """
        加载所有已保存的 Skill。

        Returns:
            List[LearnedSkill]: 所有 Skill 列表（按置信度降序）
        """
        skills_list = list(self._skills.values())
        skills_list.sort(key=lambda s: s.confidence, reverse=True)
        return skills_list

    def delete_skill(self, skill_id: str) -> bool:
        """
        删除 Skill。

        Args:
            skill_id: 要删除的 Skill ID

        Returns:
            bool: 删除是否成功
        """
        if skill_id not in self._skills:
            logger.warning(f"[SkillRepository] Skill {skill_id} 不存在")
            return False

        skill_name = self._skills[skill_id].name
        del self._skills[skill_id]
        self._delete_skill_markdown(skill_id)
        self._save_index()
        logger.info(f"[SkillRepository] 删除 Skill: {skill_name} ({skill_id})")
        return True

    def update_skill_stats(self, skill_id: str, used: bool, success: bool):
        """
        更新 Skill 使用统计。

        使用贝叶斯更新策略调整 success_rate 和 confidence。

        Args:
            skill_id: Skill ID
            used: 是否被使用
            success: 使用是否成功
        """
        if skill_id not in self._skills:
            logger.warning(f"[SkillRepository] Skill {skill_id} 不存在，无法更新统计")
            return

        skill = self._skills[skill_id]
        now = time.time()

        if used:
            skill.usage_count += 1
            skill.last_used = now

            # 贝叶斯更新 success_rate
            n = skill.usage_count
            old_rate = skill.success_rate
            new_observation = 1.0 if success else 0.0
            # 滑动平均，新观测权重 1/n
            skill.success_rate = round(old_rate + (new_observation - old_rate) / n, 4)

            # 更新 confidence：成功提升，失败降低
            if success:
                skill.confidence = min(1.0, skill.confidence + 0.02)
            else:
                skill.confidence = max(0.0, skill.confidence - 0.05)

        self._save_index()

    def prune_low_quality(self, min_confidence: float = 0.3, max_age_days: int = 30):
        """
        清理低质量/过期 Skill。

        清理条件:
        - 置信度 < min_confidence
        - 或创建时间超过 max_age_days 且从未使用

        Args:
            min_confidence: 最低置信度阈值
            max_age_days: 最大存活天数（仅对未使用的 Skill 生效）
        """
        now = time.time()
        max_age_seconds = max_age_days * 86400
        to_remove = []

        for skill_id, skill in self._skills.items():
            should_remove = False

            # 条件1: 置信度过低
            if skill.confidence < min_confidence:
                should_remove = True
                reason = f"置信度过低 ({skill.confidence:.2f} < {min_confidence})"

            # 条件2: 过期且从未使用
            elif skill.usage_count == 0 and skill.last_used == 0:
                # 从 created_from 无法直接获取创建时间，使用索引文件时间作为近似
                # 这里用一个保守策略：如果索引文件存在超过 max_age_days
                if SKILLS_INDEX_PATH.exists():
                    file_age = now - SKILLS_INDEX_PATH.stat().st_mtime
                    if file_age > max_age_seconds:
                        should_remove = True
                        reason = f"过期且未使用 (>{max_age_days}天)"

            if should_remove:
                to_remove.append((skill_id, skill.name, reason))

        for skill_id, name, reason in to_remove:
            self.delete_skill(skill_id)
            logger.info(f"[SkillRepository] 清理 Skill: {name} — {reason}")

        if to_remove:
            logger.info(f"[SkillRepository] 共清理 {len(to_remove)} 个低质量 Skill")
        else:
            logger.debug("[SkillRepository] 无需清理")

    def export_as_markdown(self) -> str:
        """
        导出所有 Skill 为完整 Markdown（对标 Hermes skills.md 格式）。

        Returns:
            str: 合并后的完整 Markdown 文档
        """
        if not self._skills:
            return "# GEPA 技能库\n\n暂无已学习的技能。\n"

        lines = []
        lines.append("# GEPA 技能库 (Skills)")
        lines.append("")
        lines.append(f"> 自动生成于 {time.strftime('%Y-%m-%d %H:%M:%S')}")
        lines.append(f"> 共 {len(self._skills)} 个已学习技能")
        lines.append("")
        lines.append("---")
        lines.append("")

        # 目录
        lines.append("## 目录")
        lines.append("")
        for i, skill in enumerate(self.load_all_skills(), 1):
            lines.append(f"{i}. [{skill.name}](#{skill.id}) — 置信度 {skill.confidence:.2f}, 成功率 {skill.success_rate:.0%}")
        lines.append("")
        lines.append("---")
        lines.append("")

        # 各 Skill 详情
        for skill in self.load_all_skills():
            lines.append(skill.markdown_content)
            lines.append("")

        return "\n".join(lines)


# ============================================================
# 7. SkillRetriever — 技能召回器
# ============================================================

class SkillRetriever:
    """
    遇到相似问题时自动匹配并应用已学习的 Skill。

    匹配策略:
    1. 关键词匹配 trigger_pattern
    2. 标签匹配 context_tags
    3. 按 success_rate * confidence 排序
    """

    def __init__(self, repository: SkillRepository):
        """
        初始化。

        Args:
            repository: Skill 仓库实例
        """
        self.repository = repository

    def find_matching_skills(self, query: str, top_k: int = 3) -> List[LearnedSkill]:
        """
        根据当前问题匹配最相关的 Skill。

        匹配算法:
        1. 对每个 Skill 计算匹配分数
           - trigger_pattern 中的关键词出现在 query 中 → +2分/词
           - tags 中的标签出现在 query 中 → +1分/标签
        2. 按 匹配分数 * success_rate * confidence 排序
        3. 返回 top_k 个

        Args:
            query: 当前问题/任务描述
            top_k: 返回数量上限

        Returns:
            List[LearnedSkill]: 匹配度最高的 Skill 列表
        """
        all_skills = self.repository.load_all_skills()
        if not all_skills:
            return []

        scored_skills: List[tuple] = []

        for skill in all_skills:
            match_score = 0.0

            # 1. 关键词匹配 trigger_pattern
            trigger_keywords = [
                kw.strip() for kw in skill.trigger_pattern.split(",") if kw.strip()
            ]
            for keyword in trigger_keywords:
                if keyword in query:
                    match_score += 2.0

            # 2. 标签匹配 context_tags
            for tag in skill.tags:
                if tag in query:
                    match_score += 1.0

            # 3. 名称匹配
            if skill.name in query or any(
                part in query for part in skill.name.replace("工作流", "").split("、")
            ):
                match_score += 3.0

            # 跳过完全无匹配的
            if match_score <= 0:
                continue

            # 综合得分 = 匹配分 * 成功率 * 置信度
            composite_score = match_score * skill.success_rate * skill.confidence
            scored_skills.append((composite_score, skill))

        # 按综合得分降序排列
        scored_skills.sort(key=lambda x: x[0], reverse=True)

        return [skill for _, skill in scored_skills[:top_k]]

    def apply_skill(self, skill: LearnedSkill, current_args: Dict) -> List[Dict]:
        """
        将 Skill 模板应用到当前参数，返回实例化的工具调用序列。

        将模板中的占位符（如 {id}, {text}）替换为 current_args 中的实际值。

        Args:
            skill: 要应用的 Skill
            current_args: 当前任务的实际参数

        Returns:
            List[Dict]: 实例化后的工具调用序列
        """
        instantiated_calls = []

        for step in skill.tool_sequence:
            tool_name = step["tool_name"]
            args_template = step.get("args_template", {})

            # 实例化参数：将占位符替换为实际值
            instantiated_args = self._instantiate_args(args_template, current_args)

            instantiated_calls.append({
                "tool_name": tool_name,
                "args": instantiated_args,
                "description": step.get("description", f"调用 {tool_name}"),
            })

        # 更新使用统计
        self.repository.update_skill_stats(skill.id, used=True, success=True)

        logger.info(
            f"[GEPA] 应用 Skill: {skill.name} → {len(instantiated_calls)} 步工具调用"
        )
        return instantiated_calls

    def _instantiate_args(self, template: Dict, current_args: Dict) -> Dict:
        """
        将参数模板中的占位符替换为实际值。

        替换策略:
        - {id} → current_args 中第一个数字类型的值
        - {text} → current_args 中第一个长字符串类型的值
        - {number} → current_args 中第一个数字类型的值
        - {list} → current_args 中第一个列表类型的值
        - 非占位符值 → 保留原值

        Args:
            template: 参数模板
            current_args: 当前实际参数

        Returns:
            Dict: 实例化后的参数
        """
        result = {}
        # 预提取各类实际值
        id_values = []
        text_values = []
        number_values = []
        list_values = []

        for v in current_args.values():
            if isinstance(v, int) and v > 10:
                id_values.append(v)
            elif isinstance(v, (int, float)):
                number_values.append(v)
            elif isinstance(v, str) and len(v) > 20:
                text_values.append(v)
            elif isinstance(v, str) and v.isdigit() and int(v) > 10:
                id_values.append(int(v))
            elif isinstance(v, list):
                list_values.append(v)

        id_idx = 0
        text_idx = 0
        number_idx = 0
        list_idx = 0

        for key, value in template.items():
            if isinstance(value, str):
                if value == "{id}":
                    if id_idx < len(id_values):
                        result[key] = id_values[id_idx]
                        id_idx += 1
                    else:
                        result[key] = current_args.get(key, 0)
                elif value == "{text}":
                    if text_idx < len(text_values):
                        result[key] = text_values[text_idx]
                        text_idx += 1
                    else:
                        result[key] = current_args.get(key, "")
                elif value == "{number}":
                    if number_idx < len(number_values):
                        result[key] = number_values[number_idx]
                        number_idx += 1
                    else:
                        result[key] = current_args.get(key, 0)
                elif value == "{list}":
                    if list_idx < len(list_values):
                        result[key] = list_values[list_idx]
                        list_idx += 1
                    else:
                        result[key] = current_args.get(key, [])
                else:
                    # 非占位符，保留原值
                    result[key] = value
            elif isinstance(value, dict):
                result[key] = self._instantiate_args(value, current_args)
            elif value is None:
                result[key] = current_args.get(key, None)
            else:
                result[key] = value

        return result

    def record_feedback(self, skill_id: str, success: bool):
        """
        记录 Skill 应用反馈，更新置信度。

        Args:
            skill_id: Skill ID
            success: 应用是否成功
        """
        self.repository.update_skill_stats(skill_id, used=True, success=success)
        status_text = "成功" if success else "失败"
        logger.info(f"[GEPA] Skill {skill_id} 反馈记录: {status_text}")


# ============================================================
# 8. GEPALearner — 主控制器
# ============================================================

class GEPALearner:
    """
    GEPA 自我学习闭环主控制器。

    整合所有组件，提供统一的 GEPA 学习和召回接口。
    对标 Hermes Agent 的 GEPA 自我提升循环 —
    在运行中自动捕获成功轨迹，提炼为 Skill，写入 skills.md，
    下次遇到同类问题直接调用。
    """

    def __init__(self):
        self.capture = TraceCapture()
        self.detector = SuccessDetector()
        self.distiller = ExperienceDistiller()
        self.repository = SkillRepository()
        self.retriever = SkillRetriever(self.repository)
        logger.info("[GEPA] 自我学习闭环初始化完成")

    async def on_task_complete(self, trace: ExecutionTrace):
        """
        任务完成回调 — 自动判断是否值得学习。

        流程:
        1. 判定是否成功
        2. 判定是否值得学习
        3. 提炼 Skill
        4. 保存到仓库

        Args:
            trace: 已完成的任务轨迹
        """
        # 1. 判定是否成功
        if not self.detector.is_successful(trace):
            logger.debug(f"[GEPA] 轨迹 {trace.id} 未成功，跳过学习")
            return

        # 2. 判定是否值得学习
        if not self.detector.is_worth_learning(trace):
            quality = self.detector.compute_quality_score(trace)
            logger.info(
                f"[GEPA] 轨迹 {trace.id} 不值得学习 "
                f"(质量分={quality:.2f}, 工具调用={len(trace.tool_calls)}步)"
            )
            return

        # 3. 提炼 Skill
        skill = await self.distiller.distill(trace)
        if skill is None:
            logger.info(f"[GEPA] 轨迹 {trace.id} 提炼 Skill 失败")
            return

        # 4. 保存到仓库
        saved = self.repository.save_skill(skill)
        if saved:
            quality = self.detector.compute_quality_score(trace)
            logger.info(
                f"[GEPA] 新 Skill 已学习: {skill.name} "
                f"(质量分={quality:.2f}, 置信度={skill.confidence:.2f})"
            )
        else:
            logger.error(f"[GEPA] Skill 保存失败: {skill.name}")

    async def suggest_skill(self, task_description: str) -> Optional[LearnedSkill]:
        """
        在执行任务前，建议可能适用的已学习 Skill。

        Args:
            task_description: 当前任务描述

        Returns:
            Optional[LearnedSkill]: 最佳匹配的 Skill，无匹配时返回 None
        """
        matching = self.retriever.find_matching_skills(task_description, top_k=1)
        if matching:
            best = matching[0]
            logger.info(
                f"[GEPA] 建议 Skill: {best.name} "
                f"(置信度={best.confidence:.2f}, 成功率={best.success_rate:.0%})"
            )
            return best
        return None

    def get_learning_stats(self) -> Dict:
        """
        获取学习统计。

        Returns:
            Dict: 包含各项统计指标的字典
        """
        all_traces = self.capture.get_recent_traces(limit=10000)
        all_skills = self.repository.load_all_skills()

        total_traces = len(all_traces)
        success_traces = sum(1 for t in all_traces if t.outcome == "success")
        failure_traces = sum(1 for t in all_traces if t.outcome == "failure")
        partial_traces = sum(1 for t in all_traces if t.outcome == "partial")

        total_skill_usage = sum(s.usage_count for s in all_skills)
        avg_confidence = (
            sum(s.confidence for s in all_skills) / len(all_skills)
            if all_skills else 0.0
        )
        avg_success_rate = (
            sum(s.success_rate for s in all_skills) / len(all_skills)
            if all_skills else 0.0
        )

        return {
            "total_traces": total_traces,
            "success_traces": success_traces,
            "failure_traces": failure_traces,
            "partial_traces": partial_traces,
            "success_rate": (
                round(success_traces / total_traces, 4) if total_traces > 0 else 0.0
            ),
            "total_skills": len(all_skills),
            "total_skill_usage": total_skill_usage,
            "avg_confidence": round(avg_confidence, 4),
            "avg_success_rate": round(avg_success_rate, 4),
            "skills": [
                {
                    "id": s.id,
                    "name": s.name,
                    "confidence": s.confidence,
                    "success_rate": s.success_rate,
                    "usage_count": s.usage_count,
                }
                for s in all_skills
            ],
        }


# ============================================================
# 全局单例
# ============================================================

_gepa_learner: Optional[GEPALearner] = None


def get_gepa_learner() -> GEPALearner:
    """获取 GEPA 学习器全局单例"""
    global _gepa_learner
    if _gepa_learner is None:
        _gepa_learner = GEPALearner()
    return _gepa_learner


# ============================================================
# 工具函数
# ============================================================

def _sanitize_for_json(obj: Any) -> Any:
    """
    清理对象使其可 JSON 序列化。

    将不可序列化的对象转为字符串表示。
    """
    if obj is None:
        return None
    if isinstance(obj, (str, int, float, bool)):
        return obj
    if isinstance(obj, dict):
        return {str(k): _sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_for_json(item) for item in obj]
    # 其他类型转为字符串
    try:
        json.dumps(obj)
        return obj
    except (TypeError, ValueError):
        return str(obj)


# ============================================================
# 9. 工具注册函数 — 注册 5 个 GEPA 工具到 Agent 工具总线
# ============================================================

def initialize_gepa_tools():
    """
    注册 GEPA 工具到 Agent 工具总线。

    注册 5 个工具:
    - gepa_start_trace: 开始记录执行轨迹
    - gepa_end_trace: 结束轨迹并触发学习
    - gepa_suggest_skill: 查询匹配的已学习技能
    - gepa_list_skills: 列出所有已学习的技能
    - gepa_learning_stats: 获取学习统计
    """
    logger.info("[ToolRegistry] 开始注册 GEPA 自我学习闭环工具...")

    gepa = get_gepa_learner()

    # ---- 工具 1: gepa_start_trace ----
    async def gepa_start_trace(task_description: str, context_tags: str = ""):
        """开始记录执行轨迹"""
        tags = [t.strip() for t in context_tags.split(",") if t.strip()] if context_tags else []
        trace_id = gepa.capture.start_trace(task_description, context_tags=tags)
        return {
            "trace_id": trace_id,
            "status": "recording",
            "message": f"开始记录轨迹: {task_description[:50]}",
        }

    AgentToolRegistry.register_tool(
        name="gepa_start_trace",
        description="开始记录 Agent 执行轨迹，用于 GEPA 自我学习闭环。返回 trace_id 供后续记录工具调用",
        func=gepa_start_trace,
        schema={
            "type": "object",
            "properties": {
                "task_description": {
                    "type": "string",
                    "description": "当前任务的描述",
                },
                "context_tags": {
                    "type": "string",
                    "description": "上下文标签，逗号分隔（如 '角色创建,大纲生成'）",
                    "default": "",
                },
            },
            "required": ["task_description"],
        },
        category="gepa",
    )

    # ---- 工具 2: gepa_end_trace ----
    async def gepa_end_trace(trace_id: str, outcome: str = "success"):
        """结束轨迹并触发学习"""
        trace = gepa.capture.end_trace(trace_id, outcome)
        if trace is None:
            return {"success": False, "error": f"轨迹 {trace_id} 不存在"}

        # 异步触发学习流程
        await gepa.on_task_complete(trace)

        quality = gepa.detector.compute_quality_score(trace)
        return {
            "success": True,
            "trace_id": trace_id,
            "outcome": outcome,
            "tool_calls_count": len(trace.tool_calls),
            "duration_ms": round(trace.total_duration_ms, 1),
            "quality_score": quality,
            "learned": gepa.detector.is_worth_learning(trace),
        }

    AgentToolRegistry.register_tool(
        name="gepa_end_trace",
        description="结束执行轨迹并触发 GEPA 自我学习。系统会自动判断是否值得学习并提炼 Skill",
        func=gepa_end_trace,
        schema={
            "type": "object",
            "properties": {
                "trace_id": {
                    "type": "string",
                    "description": "要结束的轨迹ID（由 gepa_start_trace 返回）",
                },
                "outcome": {
                    "type": "string",
                    "description": "执行结果: success / failure / partial",
                    "default": "success",
                },
            },
            "required": ["trace_id"],
        },
        category="gepa",
    )

    # ---- 工具 3: gepa_suggest_skill ----
    async def gepa_suggest_skill(task_description: str):
        """查询匹配的已学习技能"""
        skill = await gepa.suggest_skill(task_description)
        if skill is None:
            return {
                "found": False,
                "message": "未找到匹配的已学习技能",
            }
        return {
            "found": True,
            "skill": {
                "id": skill.id,
                "name": skill.name,
                "description": skill.description,
                "confidence": skill.confidence,
                "success_rate": skill.success_rate,
                "usage_count": skill.usage_count,
                "tool_sequence_count": len(skill.tool_sequence),
            },
            "message": f"找到匹配技能: {skill.name}",
        }

    AgentToolRegistry.register_tool(
        name="gepa_suggest_skill",
        description="根据当前任务描述查询匹配的已学习技能（GEPA 自我学习闭环产出），可加速任务执行",
        func=gepa_suggest_skill,
        schema={
            "type": "object",
            "properties": {
                "task_description": {
                    "type": "string",
                    "description": "当前任务描述，用于匹配已学习的 Skill",
                },
            },
            "required": ["task_description"],
        },
        category="gepa",
    )

    # ---- 工具 4: gepa_list_skills ----
    async def gepa_list_skills():
        """列出所有已学习的技能"""
        skills = gepa.repository.load_all_skills()
        if not skills:
            return {
                "total": 0,
                "skills": [],
                "message": "暂无已学习的技能",
            }
        return {
            "total": len(skills),
            "skills": [
                {
                    "id": s.id,
                    "name": s.name,
                    "description": s.description[:100],
                    "confidence": s.confidence,
                    "success_rate": s.success_rate,
                    "usage_count": s.usage_count,
                    "tags": s.tags,
                    "trigger_pattern": s.trigger_pattern,
                }
                for s in skills
            ],
        }

    AgentToolRegistry.register_tool(
        name="gepa_list_skills",
        description="列出 GEPA 自我学习闭环已学习的所有技能（Skill），含置信度、成功率等统计",
        func=gepa_list_skills,
        schema={
            "type": "object",
            "properties": {},
        },
        category="gepa",
    )

    # ---- 工具 5: gepa_learning_stats ----
    async def gepa_learning_stats():
        """获取学习统计"""
        stats = gepa.get_learning_stats()
        return stats

    AgentToolRegistry.register_tool(
        name="gepa_learning_stats",
        description="获取 GEPA 自我学习闭环的完整统计（轨迹数、成功率、已学习Skill数、使用次数等）",
        func=gepa_learning_stats,
        schema={
            "type": "object",
            "properties": {},
        },
        category="gepa",
    )

    logger.info("[ToolRegistry] GEPA 自我学习闭环工具注册完成 (5 个工具)")


# ============================================================
# 模块级记录工具 — 供 TraceCapture 在工具调用中便捷使用
# ============================================================

def record_tool_call(trace_id: str, tool_name: str, args: Dict,
                     result: Any, success: bool, duration_ms: float):
    """
    便捷函数：记录一次工具调用到指定轨迹。

    供 Agent 执行循环中在每次工具调用后调用。

    Args:
        trace_id: 轨迹ID
        tool_name: 工具名称
        args: 工具参数
        result: 工具返回结果
        success: 是否成功
        duration_ms: 本次调用耗时（毫秒）
    """
    gepa = get_gepa_learner()
    gepa.capture.record_tool_call(trace_id, tool_name, args, result, success, duration_ms)
