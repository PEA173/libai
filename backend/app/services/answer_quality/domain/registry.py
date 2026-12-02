"""
Domain Validator Registry - 领域验证器注册表
"""
from typing import Dict, List, Any, Optional
from ..models import AnswerContract, Claim, ValidationResult, EvidenceItem

from .books import validate as validate_books


# 领域验证器注册表
_DOMAIN_VALIDATORS: Dict[str, Any] = {
    "book": validate_books,
}


def get_domain_validator(domain: str):
    """获取指定领域的验证器"""
    return _DOMAIN_VALIDATORS.get(domain)


def validate_domain(contract: AnswerContract, answer: str, claims: List[Claim],
                    evidence_map: Dict[str, List[EvidenceItem]]) -> List[ValidationResult]:
    """
    运行领域/任务 Facet 专用验证器。
    多领域可同时工作。
    """
    all_results: List[ValidationResult] = []

    # 主领域
    validator = get_domain_validator(contract.domain)
    if validator:
        all_results.extend(validator(contract, answer, claims, evidence_map))

    # 任务类型附加验证
    task_validator = get_domain_validator(contract.task_type)
    if task_validator and task_validator != validator:
        all_results.extend(task_validator(contract, answer, claims, evidence_map))

    return all_results
