"""
Answer Quality - Book Domain Validator Tests
测试书籍领域专用验证器：分类混淆、平台约束、排除条件、计数、字数、状态
"""
import pytest
from app.services.answer_quality.models import AnswerContract, Claim, ValidationResult, EvidenceItem, Constraint
from app.services.answer_quality.domain.books import validate as validate_books


def _make_book_contract(count=5, platform="起点", exclude=None, include=None):
    c = AnswerContract(
        task_type="book_recommend", domain="book", count=count,
        platform=platform, source_policy="ANY", risk_tier="R2",
    )
    if exclude:
        for ex in exclude:
            c.exclude_constraints.append(Constraint(
                field="category", operator="not_contains", value=ex,
                source_text_span=ex, is_exclusion=True
            ))
    if include:
        for inc in include:
            c.include_constraints.append(Constraint(**inc))
    return c


class TestBookCategoryAccuracy:
    def test_pass_correct_category(self):
        contract = _make_book_contract()
        answer = "《武道》是都市高武小说，分类：都市高武"
        claims = [Claim(id="c1", text="《武道》都市高武", risk_tier="R2", entity="都市高武")]
        results = validate_books(contract, answer, claims, {})
        blockers = [r for r in results if r.severity == "BLOCKER"]
        assert len(blockers) == 0

    def test_fail_category_confusion_dushi_vs_xuanhuan(self):
        """都市 vs 玄幻是不同类别，不得混淆"""
        contract = _make_book_contract()
        contract.intent = "找起点都市高武小说"  # 设置意图以推断目标分类
        # 答案把玄幻书推荐为都市高武
        answer = "推荐《斗破苍穹》，分类：玄幻"
        claims = [Claim(id="c1", text="《斗破苍穹》玄幻", risk_tier="R2", entity="玄幻")]
        results = validate_books(contract, answer, claims, {})
        blockers = [r for r in results if r.severity == "BLOCKER"]
        assert len(blockers) > 0

    def test_fail_confusing_gaowu_with_xuanhuan(self):
        """高武 ≠ 玄幻"""
        contract = _make_book_contract(exclude=["玄幻"])
        answer = "《XXX》是玄幻大作，分类玄幻"
        claims = [Claim(id="c1", text="《XXX》玄幻", risk_tier="R2", entity="玄幻")]
        results = validate_books(contract, answer, claims, {})
        blockers = [r for r in results if r.severity == "BLOCKER"]
        assert len(blockers) > 0


class TestPlatformConstraint:
    def test_pass_platform_match(self):
        contract = _make_book_contract(platform="起点")
        answer = "《书名》在起点中文网连载"
        results = validate_books(contract, answer, [], {})
        majors = [r for r in results if r.severity == "MAJOR"]
        assert all(r.validator_name != "book_platform" for r in majors)

    def test_fail_platform_mismatch(self):
        contract = _make_book_contract(platform="起点")
        answer = "《书名》在晋江文学城连载"
        results = validate_books(contract, answer, [], {})
        majors = [r for r in results if r.validator_name == "book_platform"]
        assert len(majors) > 0


class TestExclusionConstraint:
    def test_pass_exclude_not_in_answer(self):
        contract = _make_book_contract(exclude=["玄幻", "异世界"])
        # 答案中不包含任何被排除的类别
        answer = "《武道》都市高武小说，连载于起点"
        results = validate_books(contract, answer, [], {})
        blockers = [r for r in results if r.severity == "BLOCKER" and r.validator_name == "book_exclusion"]
        assert len(blockers) == 0

    def test_fail_exclude_violated(self):
        """排除玄幻但答案推荐了玄幻书"""
        contract = _make_book_contract(exclude=["玄幻异世界"])
        contract.intent = "找起点都市高武小说"
        answer = "推荐《斗破苍穹》，经典的玄幻异世界作品"
        claims = [Claim(id="c1", text="《斗破苍穹》玄幻异世界", risk_tier="R2")]
        results = validate_books(contract, answer, claims, {})
        blockers = [r for r in results if r.validator_name == "book_exclusion"]
        assert len(blockers) > 0


class TestCountConstraint:
    def test_pass_count_met(self):
        contract = _make_book_contract(count=5)
        answer = "《A》《B》《C》《D》《E》五本书"
        results = validate_books(contract, answer, [], {})
        count_issues = [r for r in results if r.validator_name == "book_count"]
        assert len([r for r in count_issues if r.severity in ("BLOCKER", "MAJOR")]) == 0

    def test_fail_count_not_met(self):
        contract = _make_book_contract(count=5)
        answer = "只找到《A》一本"
        results = validate_books(contract, answer, [], {})
        count_issues = [r for r in results if r.validator_name == "book_count"]
        assert len(count_issues) > 0
        assert count_issues[0].severity in ("MAJOR", "BLOCKER")

    def test_unknown_not_padded(self):
        """要求10本但只确认4本，其余标记UNKNOWN，不得凑数"""
        contract = _make_book_contract(count=10)
        answer = "《A》《B》《C》《D》四本书确认，其余未知"
        results = validate_books(contract, answer, [], {})
        # 应该报告 UNKNOWN 数量而非假装凑够
        major_issues = [r for r in results if r.severity == "MAJOR" and r.validator_name == "book_count"]
        assert len(major_issues) > 0


class TestWordCountConstraint:
    def test_pass_word_count_met(self):
        contract = _make_book_contract(include=[{"field": "word_count", "operator": "gte", "value": "100"}])
        answer = "《A》约300万字，符合100万字要求"
        results = validate_books(contract, answer, [], {})
        wc_issues = [r for r in results if r.validator_name == "book_word_count" and r.severity in ("BLOCKER", "MAJOR")]
        assert len(wc_issues) == 0

    def test_fail_word_count_not_met(self):
        contract = _make_book_contract(include=[{"field": "word_count", "operator": "gte", "value": "100"}])
        answer = "《A》只有50万字"
        results = validate_books(contract, answer, [], {})
        wc_issues = [r for r in results if r.validator_name == "book_word_count"]
        assert len(wc_issues) > 0


class TestStatusConstraint:
    def test_pass_status_match(self):
        contract = _make_book_contract(include=[{"field": "status", "operator": "eq", "value": "连载"}])
        answer = "《A》正在连载"
        results = validate_books(contract, answer, [], {})
        status_issues = [r for r in results if r.validator_name == "book_status"]
        assert len(status_issues) == 0

    def test_fail_status_missing(self):
        contract = _make_book_contract(include=[{"field": "status", "operator": "eq", "value": "连载"}])
        answer = "《A》是一本好书"
        results = validate_books(contract, answer, [], {})
        status_issues = [r for r in results if r.validator_name == "book_status"]
        assert len(status_issues) > 0
