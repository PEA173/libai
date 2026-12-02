"""Guardrails for time-sensitive answers backed by web-search results."""
from datetime import date

from app.api.ai import _build_web_search_evidence_header


def test_web_search_evidence_policy_includes_the_current_date():
    header = _build_web_search_evidence_header()
    assert date.today().isoformat() in header


def test_web_search_evidence_policy_prioritizes_official_sources_and_follow_up_search():
    header = _build_web_search_evidence_header()
    assert "retrieved search evidence outranks" in header
    assert "official stable release page" in header
    assert "superseded" in header
    assert "targeted follow-up web_search" in header
    assert "exact official source URL" in header
    assert "could not be verified" in header
