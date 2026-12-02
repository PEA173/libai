import pytest
from app.services.author_profile_service import AuthorProfileService


class TestCalculateWeight:
    def test_high_word_count_high_rank(self):
        weight = AuthorProfileService._calculate_weight(
            total_words=18_000_000, max_rank=3, works_count=10, completed_count=8
        )
        assert 7.0 <= weight <= 10.0

    def test_low_word_count_low_rank(self):
        weight = AuthorProfileService._calculate_weight(
            total_words=1_000, max_rank=990, works_count=0, completed_count=0
        )
        assert 1.0 <= weight <= 3.0

    def test_medium_values(self):
        weight = AuthorProfileService._calculate_weight(
            total_words=1_000_000, max_rank=200, works_count=1, completed_count=0
        )
        assert 3.0 <= weight <= 7.0

    def test_weight_bounds_min(self):
        weight = AuthorProfileService._calculate_weight(
            total_words=0, max_rank=999, works_count=0, completed_count=0
        )
        assert weight >= 1.0

    def test_weight_bounds_max(self):
        weight = AuthorProfileService._calculate_weight(
            total_words=100_000_000, max_rank=1, works_count=20, completed_count=15
        )
        assert weight <= 10.0

    def test_zero_words_no_crash(self):
        weight = AuthorProfileService._calculate_weight(
            total_words=0, max_rank=1000, works_count=0, completed_count=0
        )
        assert weight == 1.0


class TestDefaultProfile:
    def test_returns_default_weight(self):
        profile = AuthorProfileService._default_profile("TestAuthor", "起点")
        assert profile["calculated_weight"] == 1.0
        assert profile["author_name"] == "TestAuthor"
        assert profile["platform"] == "起点"

    def test_empty_author_name(self):
        profile = AuthorProfileService._default_profile("", "番茄")
        assert profile["calculated_weight"] == 1.0
        assert profile["author_name"] == ""
