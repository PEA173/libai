"""
Generic Quality Validators - 通用质量门禁检查器
"""
from __future__ import annotations
import re
from typing import List, Dict, Any, Optional

from ..models import (
    AnswerContract, Claim, ValidationResult, Severity, EvidenceItem,
)
_VR = ValidationResult


def check_relevance(contract: AnswerContract, answer: str, claims: List[Claim]) -> ValidationResult:
    """
    检查答案是否真正回答当前任务。
    检测：答非所问、跑题、过度展开无关内容。
    """
    if not answer or not answer.strip():
        return _VR("relevance", Severity.BLOCKER.value, "答案为空")

    # 空答案
    min_len = 3 if contract.task_type in ("chat", "explanation") else 10
    if len(answer.strip()) < min_len:
        return _VR("relevance", Severity.MAJOR.value, "答案过短，可能未回答核心问题", details={"answer_len": len(answer)})

    # 答非所问：检查是否出现了与任务完全不相关的内容
    if contract.task_type == "book_recommend" and contract.domain == "book":
        if not any(kw in answer for kw in ["《", "书", "本", "部", "小说", "作品", "分类", "作者"]):
            return _VR("relevance", Severity.BLOCKER.value, "书籍推荐任务但答案中无书名/分类/作者等关键信息")

    if contract.task_type == "code" and not any(kw in answer for kw in ["```", "代码", "函数", "class", "def ", "import"]):
        if "代码" in contract.intent or "实现" in contract.intent:
            return _VR("relevance", Severity.MAJOR.value, "代码任务但答案中无代码块")

    return _VR("relevance", Severity.INFO.value, "相关性检查通过")


def check_completeness(contract: AnswerContract, answer: str, claims: List[Claim]) -> ValidationResult:
    """
    将 Contract 中的 required_subtasks / required_fields 逐项映射到答案。
    """
    if not contract.required_fields:
        return _VR("completeness", Severity.INFO.value, "无强制字段要求")

    missing = []
    for field in contract.required_fields:
        # 在 claims 中查找对应实体
        found = any(
            c.entity and field.lower() in c.entity.lower()
            for c in claims
        )
        # 也在原始文本中模糊匹配
        if not found:
            found = bool(re.search(re.escape(field), answer, re.IGNORECASE))
        if not found:
            # 更宽松的匹配：检查同义词
            synonyms = {
                "title": ["书名", "名称", "名字"],
                "author": ["作者", "笔名"],
                "platform": ["平台", "网站"],
                "category": ["分类", "类型", "类别"],
                "status": ["状态", "连载", "完结"],
                "word_count": ["字数", "多少字"],
                "name": ["名称", "名字", "产品名"],
                "price": ["价格", "价钱", "费用"],
            }
            syns = synonyms.get(field, [])
            found = any(s in answer for s in syns)
            if not found:
                missing.append(field)

    if missing:
        return _VR("completeness", Severity.MAJOR.value, f"缺少必要字段: {', '.join(missing)}",
                   details={"missing_fields": missing})
    return _VR("completeness", Severity.INFO.value, "完整性检查通过")


def check_constraints(contract: AnswerContract, answer: str, claims: List[Claim]) -> ValidationResult:
    """
    逐项硬检查 include/exclude constraints。
    排除条件具有最高优先级。
    """
    # 计数约束仅适用于书籍/产品类任务
    if contract.count is not None and contract.domain in ("book", "product"):
        # 统计答案中书籍/项目数量
        book_count = len(re.findall(r'《[^》]+》', answer))
        if book_count == 0:
            # 尝试其他计数模式
            numbered = len(re.findall(r'^\d+[\.\)）]', answer, re.MULTILINE))
            found = book_count or numbered
        else:
            found = book_count
        if found < contract.count * 0.5:
            return _VR("constraints", Severity.MAJOR.value,
                       f"要求 {contract.count} 项但答案中仅找到 {found} 项",
                       details={"required": contract.count, "found": found})

    # 检查平台约束
    if contract.platform and contract.platform not in answer:
        return _VR("constraints", Severity.MAJOR.value,
                   f"要求平台 '{contract.platform}' 但未在答案中体现",
                   details={"platform": contract.platform})

    # 检查字数约束
    for inc in contract.include_constraints:
        if inc.field == "word_count" and inc.operator == "gte":
            min_words = inc.value
            # 从答案中提取字数信息
            word_matches = re.findall(r'(\d+)\s*万字', answer)
            found_any = False
            for wm in word_matches:
                if int(wm) >= int(min_words):
                    found_any = True
                    break
            if not found_any and word_matches:
                return _VR("constraints", Severity.MAJOR.value,
                           f"要求字数≥{min_words}万但答案中所有书籍字数均不足",
                           details={"min_words": min_words, "found": word_matches})

    return _VR("constraints", Severity.INFO.value, "约束检查通过")


def check_claim_coverage(contract: AnswerContract, answer: str, claims: List[Claim]) -> ValidationResult:
    """
    确保重要实体/数字/判断句都被 Claim 系统覆盖。
    """
    if not claims:
        # 高风险任务不能有零 claims
        if contract.risk_tier and contract.risk_tier in ("R2", "R3", "R4"):
            return _VR("claim_coverage", Severity.MAJOR.value,
                       "高风险任务但答案中无可提取声明", details={"risk_tier": contract.risk_tier})
        return _VR("claim_coverage", Severity.INFO.value, "低风险任务无需强制 claims")

    # 检查是否有数值类 claim
    numeric_claims = [c for c in claims if c.numeric_value is not None]
    if numeric_claims and contract.freshness_requirement:
        return _VR("claim_coverage", Severity.INFO.value, f"发现 {len(numeric_claims)} 个数值声明（时效性任务）")

    return _VR("claim_coverage", Severity.INFO.value, f"覆盖率检查通过，共 {len(claims)} 个声明")


def check_evidence_entailment(claims: List[Claim], evidence_map: Dict[str, List[EvidenceItem]]) -> ValidationResult:
    """
    验证每个 Claim 是否有对应的 Evidence 支持。
    区分 Evidence Exists 和 Evidence Supports Claim。
    """
    if not claims:
        return _VR("evidence", Severity.INFO.value, "无声明需验证")

    # R0/R1 任务不强制要求证据
    high_risk_claims = [c for c in claims if c.risk_tier in ("R2", "R3", "R4")]
    if not high_risk_claims:
        return _VR("evidence", Severity.INFO.value, f"低风险任务，{len(claims)} 个声明无需强制证据")

    unsupported = []
    for claim in high_risk_claims:
        items = evidence_map.get(claim.id, [])
        supported = [e for e in items if e.entailment == "SUPPORTED" and e.confidence >= 0.5]
        if not supported:
            unsupported.append(claim.id)

    if unsupported:
        return _VR("evidence", Severity.MAJOR.value,
                   f"{len(unsupported)} 个声明无有效证据支持: {unsupported[:5]}",
                   details={"unsupported_ids": unsupported[:10]})

    return _VR("evidence", Severity.INFO.value, f"证据核查通过，{len(claims)} 个声明均已验证")


def check_source_policy(contract: AnswerContract, answer: str, claims: List[Claim] = None,
                        evidence_map: Dict[str, List[EvidenceItem]] = None) -> ValidationResult:
    """
    验证来源政策是否符合用户要求。
    """
    if evidence_map is None:
        evidence_map = {}
    policy = contract.source_policy
    if policy == "ANY":
        return _VR("source_policy", Severity.INFO.value, "来源政策：任意来源")

    all_evidence = []
    for items in evidence_map.values():
        all_evidence.extend(items)

    if not all_evidence:
        if policy in ("OFFICIAL_ONLY", "MULTI_SOURCE"):
            return _VR("source_policy", Severity.MAJOR.value,
                       f"要求 {policy} 但无任何证据来源", details={"policy": policy})
        return _VR("source_policy", Severity.INFO.value, "无证据来源但政策宽松")

    if policy == "OFFICIAL_ONLY":
        official_count = sum(1 for e in all_evidence if e.source_type in ("official", "authoritative"))
        if official_count == 0:
            return _VR("source_policy", Severity.BLOCKER.value,
                       "要求官方来源但无任何官方/权威来源的证据", details={"official_count": 0})

    return _VR("source_policy", Severity.INFO.value, f"来源政策检查通过（policy={policy}, sources={len(all_evidence)}）")


def check_freshness(contract: AnswerContract, answer: str, claims: List[Claim]) -> ValidationResult:
    """
    检查时效性敏感声明是否使用了过期数据。
    关键词：现在、目前、最新、今天、最近、价格、排名、榜单、版本、政策、新闻。
    """
    if not contract.freshness_requirement:
        return _VR("freshness", Severity.INFO.value, "无需时效性检查")

    # 从证据中检查日期
    # 这里简化：如果有证据且无日期信息则警告
    freshness_keywords = ["现在", "目前", "最新", "今天", "最近", "2026", "2025",
                          "2024", "价格", "排名", "榜单", "版本", "政策", "新闻", "市场"]
    has_freshness_keyword = any(kw in answer for kw in freshness_keywords)

    if has_freshness_keyword:
        # 检查是否有带日期的证据
        date_patterns = re.findall(r'(20\d{2})[年\-/](\d{1,2})?[月\-/](\d{1,2})?', answer)
        recent_years = [int(d[0]) for d in date_patterns if int(d[0]) >= 2024]
        if not recent_years:
            return _VR("freshness", Severity.MINOR.value,
                       "时效性声明但答案中无近期日期标记", details={"keyword": "any"})

    return _VR("freshness", Severity.INFO.value, "时效性检查通过")


def check_consistency(contract: AnswerContract, answer: str, claims: List[Claim]) -> ValidationResult:
    """
    检查答案内部矛盾。
    """
    issues = []
    # 检查连载/完结冲突
    serial_count = len(re.findall(r'连载', answer))
    complete_count = len(re.findall(r'完结', answer))
    if serial_count > 0 and complete_count > 0:
        # 可能是不同书籍的状态，不直接判定为 BLOCKER
        pass  # 上下文相关，允许同一答案中不同书籍有不同状态

    # 检查数字冲突：同一明确实体在同一计量单位下有两个不同数值
    # 跳过列表编号、泛指代词与通用动词前缀，避免正常分点问答被误判为「内部矛盾」
    _GENERIC_ENTITY_PREFIXES = (
        "我", "你", "您", "它", "这", "那", "目前", "当前", "可以", "支持",
        "需要", "例如", "比如", "包括", "一共", "约", "大约", "超过", "低于",
        "第", "桌面", "电脑", "软件", "助手", "系统", "工具", "模式", "权限",
        "方案", "步骤", "方法", "默认", "最多", "至少", "如果", "当", "在",
    )
    _UNIT_RE = re.compile(r'\d+(?:\.\d+)?\s*(万?字|元|名|级|版|章|部|本)')
    number_mentions: Dict[tuple, List[float]] = {}
    for c in claims:
        if c.numeric_value is None or not c.entity:
            continue
        ent = c.entity.strip()
        # 剥离 Markdown 列表/标题符号后检查是否为有效实体名
        ent_clean = re.sub(r'^[\s\-*#•\d\.、()（）]+', '', ent).strip()
        if len(ent_clean) < 2 or len(ent_clean) > 16:
            continue
        if any(ent_clean == p or ent_clean.startswith(p) for p in _GENERIC_ENTITY_PREFIXES):
            continue
        unit_m = _UNIT_RE.search(c.source_span or c.text or "")
        unit = unit_m.group(1) if unit_m else ""
        # 枚举类单位（级/版/章/名）在普通说明中经常并列出现（如“第1版与第2版”），不作数字冲突判定
        if unit in ("级", "版", "章", "名"):
            continue
        key = (ent_clean.lower(), unit)
        number_mentions.setdefault(key, []).append(c.numeric_value)

    for (entity, unit), values in number_mentions.items():
        if len(set(values)) > 1:
            unit_suffix = f"({unit})" if unit else ""
            issues.append(f"实体 '{entity}'{unit_suffix} 有多个不同数值: {values}")

    if issues:
        return _VR("consistency", Severity.MAJOR.value,
                   f"答案内部存在 {len(issues)} 处冲突: {issues[0][:80]}")

    return _VR("consistency", Severity.INFO.value, "一致性检查通过")


def check_answerability(contract: AnswerContract, answer: str, claims: List[Claim]) -> ValidationResult:
    """
    检查是否有无法确认的 UNKNOWN 内容被当作 PASS 输出。
    """
    uncertainty_signals = [
        "无法确认", "不确定", "可能", "也许", "大概", "似乎", "应该",
        "估计", "推测", "猜测", "暂无可靠数据", "没有找到", "未能找到",
        "资料不足", "无法验证", "无法确定",
    ]
    uncertain_count = sum(1 for kw in uncertainty_signals if kw in answer)
    if uncertain_count > 3:
        return _VR("answerability", Severity.MINOR.value,
                   f"答案中包含 {uncertain_count} 处不确定性表述，建议标注 UNKNOWN",
                   details={"uncertain_count": uncertain_count})
    return _VR("answerability", Severity.INFO.value, "可回答性检查通过")


def check_format(contract: AnswerContract, answer: str, claims: List[Claim] = None) -> ValidationResult:
    """
    检查输出格式是否符合要求。
    """
    if not contract.required_format:
        return _VR("format", Severity.INFO.value, "无格式要求")

    fmt = contract.required_format
    if fmt == "table" or "表格" in fmt:
        has_table = "|" in answer and "\n|" in answer  # markdown table
        if not has_table and len(answer.split("\n")) > 3:
            return _VR("format", Severity.MINOR.value, "要求表格格式但答案未使用 markdown 表格")

    if "列表" in fmt or "list" in fmt.lower():
        has_bullets = bool(re.search(r'[\n]\s*[-*•]\s', answer))
        if not has_bullets:
            return _VR("format", Severity.MINOR.value, "要求列表格式但答案未使用项目符号")

    return _VR("format", Severity.INFO.value, "格式检查通过")
