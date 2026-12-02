"""
Book Validator - 书籍领域专用门禁
严格处理：都市/都市高武/高武/玄幻/异世界/系统流
禁止把语义相近当成类别相同
"""
from __future__ import annotations
import re
from typing import List, Dict, Any, Optional

from ..models import AnswerContract, Claim, ValidationResult, Severity, EvidenceItem
from ..claim_extractor import extract_claims


# 明确的分类互斥规则
CATEGORY_EXCLUSION_MAP = {
    "玄幻": ["异世界", "穿越", "西方奇幻"],
    "异世界": ["玄幻", "穿越"],
    "都市": ["玄幻", "异世界", "历史", "武侠"],
    "都市高武": ["玄幻", "异世界", "系统流"],  # 都市高武≠系统流
    "高武": ["玄幻", "异世界"],
    "系统流": [],  # 系统流是标签，不是类别
}

# 易混淆标签 - 双向映射
CONFUSION_LABELS = {
    "玄幻": ["高武", "都市高武", " fantasy"],
    "异世界": ["玄幻", "穿越"],
    "都市": ["都市异能", "都市修仙", "高武"],
    "都市高武": ["玄幻", "异世界", "系统流"],
    "高武": ["玄幻", "异世界"],
    "系统流": ["高武", "玄幻"],
}


def validate(contract: AnswerContract, answer: str, claims: List[Claim],
             evidence_map: Dict[str, List[EvidenceItem]]) -> List[ValidationResult]:
    """
    书籍领域专用验证。
    检查：title, author, platform, gender, category, subcategory,
          status, word_count, ranking, recommendation_basis
    """
    results: List[ValidationResult] = []

    if contract.domain != "book" and contract.task_type not in ("book_recommend",):
        return results

    # 1. 分类正确性检查
    category_errors = _check_category_accuracy(contract, answer, claims)
    results.extend(category_errors)

    # 2. 平台一致性检查
    platform_errors = _check_platform(contract, answer)
    results.extend(platform_errors)

    # 3. 排除条件违反检查
    exclusion_errors = _check_exclusions(contract, answer, claims)
    results.extend(exclusion_errors)

    # 4. 计数验证
    count_errors = _check_count(contract, answer, claims)
    results.extend(count_errors)

    # 5. 字数验证
    word_count_errors = _check_word_count(contract, answer)
    results.extend(word_count_errors)

    # 6. 状态验证
    status_errors = _check_status(contract, answer)
    results.extend(status_errors)

    return results


def _check_category_accuracy(contract: AnswerContract, answer: str, claims: List[Claim]) -> List[ValidationResult]:
    """检查分类是否正确，特别是都市高武 vs 玄幻 vs 异世界"""
    results = []

    # 提取所有提到的分类
    category_mentions = re.findall(r'(?:分类|类型|类别)[：:]\s*([^\s，。；\n]{2,10})', answer)
    category_mentions += re.findall(r'《[^》]+》\s*.*?(玄幻|异世界|都市|高武|系统流|修仙|仙侠)', answer)

    # 提取目标分类：优先从 include_constraints，其次从 domain
    target_category = None
    for c in contract.include_constraints:
        if c.field in ("category", "subcategory"):
            target_category = str(c.value)
            break
    if not target_category and contract.domain == "book":
        # 从 intent 中推断目标分类（优先匹配精确类别关键词）
        _category_keywords = ["都市高武", "玄幻异世界", "系统流", "高武", "玄幻", "都市", "异世界"]
        for _kw in _category_keywords:
            if _kw in contract.intent:
                target_category = _kw
                break

    # 检查是否有分类混淆
    for cm in category_mentions:
        cm_clean = cm.strip()
        if target_category and cm_clean in CONFUSION_LABELS.get(target_category, []):
            results.append(ValidationResult(
                validator_name="book_category",
                severity=Severity.BLOCKER.value,
                message=f"分类混淆：目标 '{target_category}' 与 '{cm_clean}' 是不同类别",
                details={"target": target_category, "found": cm_clean}
            ))
        # 检查排除的分类是否出现在答案中作为推荐
        if cm_clean in ("玄幻", "异世界") and any(
            exc.value in ("玄幻", "异世界", "玄幻异世界")
            for exc in contract.exclude_constraints
        ):
            results.append(ValidationResult(
                validator_name="book_category",
                severity=Severity.BLOCKER.value,
                message=f"答案推荐了被排除的类别 '{cm_clean}'",
                details={"excluded": cm_clean}
            ))

    return results


def _check_platform(contract: AnswerContract, answer: str) -> List[ValidationResult]:
    """检查平台约束"""
    results = []
    if contract.platform:
        if contract.platform not in answer:
            results.append(ValidationResult(
                validator_name="book_platform",
                severity=Severity.MAJOR.value,
                message=f"要求平台 '{contract.platform}' 但答案中未提及",
                details={"platform": contract.platform}
            ))
    return results


def _check_exclusions(contract: AnswerContract, answer: str, claims: List[Claim]) -> List[ValidationResult]:
    """检查排除条件"""
    results = []
    for excl in contract.exclude_constraints:
        val = str(excl.value)
        if excl.operator == "not_contains":
            # 检查排除项是否出现在答案中（简单子串匹配）
            if val in answer:
                results.append(ValidationResult(
                    validator_name="book_exclusion",
                    severity=Severity.BLOCKER.value,
                    message=f"排除条件 '{val}' 出现在答案中，疑似被推荐",
                    details={"excluded": val}
                ))
    return results


def _check_count(contract: AnswerContract, answer: str, claims: List[Claim]) -> List[ValidationResult]:
    """检查数量约束"""
    results = []
    if contract.count is None:
        return results

    # 统计书名数量
    book_count = len(re.findall(r'《[^》]+》', answer))
    if book_count == 0:
        # 尝试其他模式
        numbered = len(re.findall(r'^\d+[\.\)）]', answer, re.MULTILINE))
        book_count = max(book_count, numbered)

    if book_count < contract.count:
        verified = book_count
        unknown = contract.count - book_count
        results.append(ValidationResult(
            validator_name="book_count",
            severity=Severity.MAJOR.value,
            message=f"要求 {contract.count} 本但仅找到 {verified} 本（{unknown} 本 UNKNOWN）",
            details={"required": contract.count, "found": verified, "unknown": unknown}
        ))

    return results


def _check_word_count(contract: AnswerContract, answer: str) -> List[ValidationResult]:
    """检查字数约束"""
    results = []
    for inc in contract.include_constraints:
        if inc.field == "word_count" and inc.operator == "gte":
            try:
                min_words = int(inc.value)
            except (ValueError, TypeError):
                continue
            # 提取答案中所有字数
            word_matches = re.findall(r'(\d+)\s*万字', answer)
            for wm in word_matches:
                wc = int(wm)
                if wc < min_words:
                    results.append(ValidationResult(
                        validator_name="book_word_count",
                        severity=Severity.MINOR.value,
                        message=f"字数 {wc}万 < 要求 {min_words}万",
                        details={"found": wc, "required": min_words}
                    ))
    return results


def _check_status(contract: AnswerContract, answer: str) -> List[ValidationResult]:
    """检查状态约束"""
    results = []
    for inc in contract.include_constraints:
        if inc.field == "status":
            status_val = str(inc.value)
            if status_val not in answer:
                results.append(ValidationResult(
                    validator_name="book_status",
                    severity=Severity.MAJOR.value,
                    message=f"要求状态 '{status_val}' 但答案中未明确体现",
                    details={"required": status_val}
                ))
    return results
