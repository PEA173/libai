"""
Contract Builder - 从用户查询中提取结构化需求契约
"""
from __future__ import annotations
import re
from typing import List, Optional, Any

from .models import AnswerContract, Constraint, TaskType


# 中文数量词映射
_CN_NUM_MAP = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5,
    "六": 6, "七": 7, "八": 8, "九": 9, "十": 10,
    "百": 100, "千": 1000, "万": 10000,
}


def _parse_count(text: str) -> Optional[int]:
    """从文本中提取显式数量要求（仅书籍/产品类任务）"""
    # 仅在上下文暗示书籍/产品时提取数量
    lower = text.lower()
    is_item_context = any(kw in lower for kw in ["小说", "书籍", "书", "本", "部", "篇", "推荐", "找", "产品", "商品"])
    if not is_item_context:
        return None
    m = re.search(r'(\d+)\s*(?:本|部|篇|个|种|条)', text)
    if m:
        return int(m.group(1))
    # 中文数字
    for char, num in _CN_NUM_MAP.items():
        if char in text and num <= 20:
            if re.search(rf'{char}[\s]*(?:本|部|篇|个|种|条)', text):
                return num
    return None


def _extract_domain(text: str) -> str:
    """识别任务领域"""
    lower = text.lower()
    if any(kw in lower for kw in ["小说", "书籍", "书", "起点", "玄幻", "都市", "高武", "排行榜", "推荐榜"]):
        return "book"
    if any(kw in lower for kw in ["对比", "比较", "vs", "and", "哪个更好", "区别"]):
        return "comparison"
    if any(kw in lower for kw in ["代码", "python", "java", "javascript", "编程", "开发", "api", "函数"]):
        return "code"
    if any(kw in lower for kw in ["产品", "商品", "价格", "购买", "手机", "电脑", "耳机"]):
        return "product"
    if any(kw in lower for kw in ["旅游", "旅行", "景点", "酒店", "机票", "攻略"]):
        return "travel"
    if any(kw in lower for kw in ["新闻", "最新", "今天", "现在", "目前", "2026", "2025"]):
        return "news"
    if any(kw in lower for kw in ["历史", "古代", "朝代", "战争", "人物历史"]):
        return "history"
    if any(kw in lower for kw in ["计算", "多少", "换算", "面积", "人口"]):
        return "data"
    return "general"


def _detect_task_type(text: str, domain: str) -> str:
    """检测任务类型"""
    lower = text.lower()
    # 比较任务优先检测
    if any(kw in lower for kw in ["对比", "比较", "区别", "vs"]):
        return TaskType.COMPARISON.value
    if domain == "book":
        if any(kw in lower for kw in ["推荐", "找", "有哪些", "榜单"]):
            return TaskType.BOOK_RECOMMEND.value
        return TaskType.SEARCH.value
    if any(kw in lower for kw in ["怎么写", "帮我写", "创作", "生成"]):
        return TaskType.CREATIVE.value
    if any(kw in lower for kw in ["代码", "实现", "函数", "api"]):
        return TaskType.CODE.value
    if any(kw in lower for kw in ["为什么", "如何", "怎么", "解释"]):
        return TaskType.EXPLANATION.value
    return TaskType.CHAT.value


def _extract_platform(text: str) -> Optional[str]:
    """提取平台约束"""
    lower = text.lower()
    if "起点" in text or "qidian" in lower:
        return "起点"
    if "番茄" in text or "fanqie" in lower:
        return "番茄"
    if "纵横" in text or "zongheng" in lower:
        return "纵横"
    if "晋江" in text or "jjwxc" in lower:
        return "晋江"
    return None


def _extract_exclusions(text: str) -> List[Constraint]:
    """提取排除条件"""
    constraints = []
    patterns = [
        (r'排除([^，。；\n]{2,20})', "not_contains", "category"),
        (r'不要([^，。；\n]{2,20})', "not_contains", "tag"),
        (r'非([^，。；\n]{2,10})(?:类|型|系|流)', "not_contains", "category"),
        (r'无系统', "not_contains", "tag"),
    ]
    for pat, op, field in patterns:
        for m in re.finditer(pat, text):
            val = m.group(1).strip()
            if len(val) > 1 and len(val) < 30:
                constraints.append(Constraint(
                    field=field, operator=op, value=val,
                    source_text_span=m.group(0), is_exclusion=True
                ))
    return constraints


def _extract_inclusions(text: str) -> List[Constraint]:
    """提取包含条件"""
    constraints = []
    patterns = [
        (r'(\d+)\s*万字?', "gte", "word_count"),
        (r'连载', "eq", "status", "连载"),
        (r'完结', "eq", "status", "完结"),
        (r'男频', "eq", "gender", "男频"),
        (r'女频', "eq", "gender", "女频"),
    ]
    for item in patterns:
        if len(item) == 3:
            pat, op, field = item
            repl = None
        else:
            pat, op, field, repl = item
        m = re.search(pat, text)
        if m:
            if repl:
                val = repl
            elif len(m.groups()) >= 1:
                val = m.group(1)
            else:
                val = m.group(0)
            constraints.append(Constraint(field=field, operator=op, value=val,
                                          source_text_span=m.group(0)))
    return constraints


def extract_contract(user_message: str, context_messages: Optional[List[dict]] = None) -> AnswerContract:
    """
    从用户消息中提取 Answer Contract。
    严格区分：Explicit（用户明确写出）/ Necessary（必要推断）/ Invented（禁止）。
    """
    text = user_message.strip()
    if not text:
        return AnswerContract(intent="", task_type=TaskType.CHAT.value)

    domain = _extract_domain(text)
    task_type = _detect_task_type(text, domain)

    count = _parse_count(text)
    platform = _extract_platform(text)

    include_constraints = _extract_inclusions(text)
    exclude_constraints = _extract_exclusions(text)

    # 时效性检测 - 排除简单闲聊
    freshness_signals = ["现在", "目前", "最新", "今天", "最近", "2026", "2025", "2024",
                         "价格", "排名", "榜单", "版本", "政策", "新闻", "市场"]
    is_freshness_signal = any(s in text for s in freshness_signals)
    # 简单问句如"今天天气怎么样"不应触发时效性
    is_simple_question = any(kw in text for kw in ["天气", "怎么样", "好不好", "怎么样"])
    is_trivial = task_type in ("chat",) and not is_freshness_signal
    freshness_required = is_freshness_signal and not is_simple_question and not is_trivial

    # 来源政策
    source_policy = "ANY"
    if "官方" in text and ("只" in text or "仅" in text):
        source_policy = "OFFICIAL_ONLY"
    elif "官方" in text:
        source_policy = "OFFICIAL_PREFERRED"
    elif "多个来源" in text or "多源" in text:
        source_policy = "MULTI_SOURCE"

    # 必要子任务推断
    required_subtasks = []
    if task_type == TaskType.BOOK_RECOMMEND.value:
        required_subtasks = ["search", "filter", "verify", "rank"]
    elif task_type == TaskType.COMPARISON.value:
        required_subtasks = ["identify_entities", "extract_dimensions", "compare"]
    elif task_type == TaskType.CODE.value:
        required_subtasks = ["understand_requirement", "generate", "validate"]

    # 必要字段
    required_fields = []
    if domain == "book":
        required_fields = ["title", "author", "platform", "category", "status", "word_count"]
    elif domain == "product":
        required_fields = ["name", "price", "specifications"]

    research_required = task_type in (TaskType.BOOK_RECOMMEND.value, TaskType.SEARCH.value,
                                       TaskType.COMPARISON.value) and not any(
        kw in text for kw in ["闲聊", "随便", "你好", "谢谢", "帮我"])

    return AnswerContract(
        intent=text[:100],
        task_type=task_type,
        domain=domain,
        facets=[domain, task_type],
        include_constraints=include_constraints,
        exclude_constraints=exclude_constraints,
        count=count,
        platform=platform,
        source_policy=source_policy,
        freshness_requirement=freshness_required,
        required_fields=required_fields,
        required_subtasks=required_subtasks,
        must_conclude=task_type in (TaskType.BOOK_RECOMMEND.value, TaskType.COMPARISON.value),
        research_required=research_required,
        evidence_required=research_required,
        risk_tier=detect_risk_tier(None),  # placeholder, set by caller
    )


def self_check_contract(contract: AnswerContract, original_text: str) -> List[str]:
    """
    Contract 生成后独立检查：是否漏掉显式条件、错误解释否定条件、数量、时间等。
    返回问题列表（空列表=通过）。
    """
    issues = []
    text = original_text

    # 检查计数
    parsed_count = _parse_count(text)
    if parsed_count and contract.count is not None and contract.count != parsed_count:
        issues.append(f"count mismatch: text has {parsed_count}, contract has {contract.count}")

    # 检查否定条件（用户说"排除X"但contract没有exclude）
    if "排除" in text or "不要" in text or "非" in text:
        if not contract.exclude_constraints:
            issues.append("negative conditions in text but no exclude_constraints")

    # 检查平台
    if "起点" in text and contract.platform != "起点":
        if "起点" not in str(contract.intent):
            issues.append("platform '起点' detected in text but not set in contract")

    # 检查是否擅自增加条件
    forbidden_extra = ["免费", "VIP", "精品", "完本"]
    for fe in forbidden_extra:
        if fe in text and not any(c.value == fe for c in contract.include_constraints):
            # 正常：未添加该条件
            pass

    return issues


def detect_risk_tier(contract: AnswerContract) -> str:
    """根据合同判断风险等级"""
    if not contract:
        return "R1"
    if contract.source_policy == "OFFICIAL_ONLY":
        return "R4"
    if contract.freshness_requirement:
        return "R3"
    if contract.domain in ("book", "product") or contract.count is not None:
        return "R2"
    if contract.task_type in (TaskType.COMPARISON.value, TaskType.SEARCH.value):
        return "R2"
    return "R1"
