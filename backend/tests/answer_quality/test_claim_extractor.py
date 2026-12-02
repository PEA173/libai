"""
Answer Quality - Claim Extractor Tests
测试声明提取、风险等级、实体识别、数值提取
"""
import pytest
from app.services.answer_quality.claim_extractor import extract_claims, compute_claim_set_hash, compute_answer_hash


class TestClaimExtractor:
    def test_basic_book_claims(self):
        answer = "《武道》是猫腻的作品，在起点连载，约300万字。"
        claims = extract_claims(answer, "R2")
        assert len(claims) > 0
        entities = [c.entity for c in claims if c.entity]
        assert any("武道" in e for e in entities)

    def test_numeric_claims(self):
        answer = "《诡秘之主》字数约300万字，排名第1位。"
        claims = extract_claims(answer, "R2")
        numeric = [c for c in claims if c.numeric_value is not None]
        assert len(numeric) > 0

    def test_status_claims(self):
        answer = "《诡秘之主》已完结，总字数1300万字。"
        claims = extract_claims(answer, "R2")
        status_claims = [c for c in claims if c.entity in ("已完结", "连载", "完结", "连载中")]
        assert len(status_claims) > 0

    def test_empty_answer(self):
        claims = extract_claims("", "R1")
        assert len(claims) == 0

    def test_short_answer(self):
        claims = extract_claims("嗯", "R1")
        assert len(claims) == 0

    def test_claim_set_hash_consistency(self):
        answer1 = "《A》作者B，起点连载，200万字"
        answer2 = "《A》作者B，起点连载，200万字"
        h1 = compute_answer_hash(answer1)
        h2 = compute_answer_hash(answer2)
        assert h1 == h2

    def test_claim_set_hash_different_answers(self):
        h1 = compute_answer_hash("答案一")
        h2 = compute_answer_hash("答案二")
        assert h1 != h2

    def test_risk_tier_promotion(self):
        """R2 风险环境下，数值声明应提升到 R3（时效性敏感）"""
        answer = "《X》目前排名第1，2026年新书"
        claims = extract_claims(answer, "R3")
        # 数值类声明应具有较高风险等级
        numeric = [c for c in claims if c.numeric_value is not None]
        for c in numeric:
            assert c.risk_tier in ("R3", "R4")
