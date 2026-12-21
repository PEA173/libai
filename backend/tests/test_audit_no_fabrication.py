"""T-055 回归：失败/无数据不许被渲染成正常数值（编数字）。

钉住两条底线：
- /ai/audit 只有在评审模型真的返回可解析的 1-10 分时才给分；解析不出来必须是
  available=false（旧实现按维度名 hash 造 7~9 分，让人以为 80 多分是真实评审）；
- /api/settings/audit-stats 读库异常必须返回 success=false + 明确 message，
  不许抹成 total=0 + success=True（那会让用户以为门禁从未拦截过任何操作）。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api import ai as ai_module
from app.api import settings as settings_module


GARBAGE = "抱歉，我无法按 JSON 返回这段评审。"
REAL_JSON = '[{"dimension": "情节连贯性", "score": 8, "comment": "尚可"}, {"dimension": "人物塑造", "score": 6, "comment": "偏平"}]'


def _patch_llm(monkeypatch, reply: str) -> None:
    async def fake_call(messages, model=None, temperature=None, enable_thinking=None, **kwargs):
        return reply

    monkeypatch.setattr(ai_module, "_call_llm_resolved", fake_call)


@pytest.mark.asyncio
async def test_ai_audit_unparseable_reply_reports_no_score(monkeypatch):
    """模型没给出可解析评分 → 明说没有，绝不返回造假分数。"""
    _patch_llm(monkeypatch, GARBAGE)

    payload = await ai_module.ai_audit(ai_module.AuditRequest(text="第一章……"))

    assert payload["available"] is False
    assert payload["success"] is False
    assert payload["data"]["available"] is False
    assert payload["data"]["audit_results"] == []
    assert payload["data"]["overall_score"] is None
    assert payload["message"] == "未评分（暂无评分）"
    assert payload["data"]["score_status"] == "unparsed"
    assert payload["reason"]


@pytest.mark.asyncio
async def test_ai_audit_returns_only_model_reported_scores(monkeypatch):
    """模型真的给了分 → 分数原样透传，总分 = 各维度均值（8 与 6 → 7.0）。"""
    _patch_llm(monkeypatch, REAL_JSON)

    payload = await ai_module.ai_audit(ai_module.AuditRequest(text="第一章……"))

    assert payload["available"] is True
    assert payload["success"] is True
    scores = {item["dimension"]: item["score"] for item in payload["data"]["audit_results"]}
    assert scores == {"情节连贯性": 8.0, "人物塑造": 6.0}
    assert payload["data"]["overall_score"] == 7.0


@pytest.mark.asyncio
async def test_ai_audit_provider_error_is_not_filled_with_fake_scores(monkeypatch):
    """LLM 抛异常 → 500，而不是兜底成一片「表现良好」。"""
    async def boom(messages, model=None, temperature=None, enable_thinking=None, **kwargs):
        raise RuntimeError("provider timeout")

    monkeypatch.setattr(ai_module, "_call_llm_resolved", boom)

    with pytest.raises(HTTPException):
        await ai_module.ai_audit(ai_module.AuditRequest(text="第一章……"))


def test_parse_audit_scores_drops_invalid_entries():
    """越界分、非数值分、非对象条目一律丢弃，不补分也不猜分。"""
    raw = (
        '[{"dimension": "A", "score": 9}, {"dimension": "B", "score": 11},'
        ' {"dimension": "C", "score": "高"}, {"dimension": "D", "score": 0.4},'
        ' "不是对象", {"dimension": "E", "score": 5}]'
    )
    parsed = ai_module._parse_audit_scores(raw, ["A", "B", "C", "D", "E"])

    assert [item["score"] for item in parsed] == [9.0, 5.0]
    assert ai_module._parse_audit_scores("no json here", ["A"]) == []
    assert ai_module._parse_audit_scores("", ["A"]) == []


def test_parse_audit_scores_accepts_fenced_json():
    raw = '```json\n[{"dimension": "文笔流畅度", "score": 7.5, "comment": "流畅"}]\n```'
    parsed = ai_module._parse_audit_scores(raw, ["文笔流畅度"])

    assert len(parsed) == 1
    assert parsed[0]["score"] == 7.5
    assert parsed[0]["dimension"] == "文笔流畅度"


class _FakeCursor:
    def __init__(self, row):
        self._row = row

    async def fetchone(self):
        return self._row


class _FakeDB:
    def __init__(self, row):
        self._row = row

    async def execute(self, *args, **kwargs):
        return _FakeCursor(self._row)

    async def close(self):
        return None


class _BrokenDB:
    async def execute(self, *args, **kwargs):
        raise RuntimeError("database is locked")

    async def close(self):
        return None


@pytest.mark.asyncio
async def test_audit_stats_failure_is_reported_as_failure(monkeypatch):
    """读库失败 → success=false + 明确 message，不再返回 total=0。"""
    async def broken(_name="app"):
        return _BrokenDB()

    monkeypatch.setattr(settings_module, "get_standalone_db", broken)

    payload = await settings_module.get_audit_stats()

    assert payload["success"] is False
    assert payload["message"] == "审计统计读取失败"
    assert payload.get("data") is None


@pytest.mark.asyncio
async def test_audit_stats_passes_through_real_numbers(monkeypatch):
    """正常路径：库里真实的计数原样透传（成功 5 / 拦截 2 / 总计 7）。"""
    async def ok(_name="app"):
        return _FakeDB((7, 5, 2, "2026-10-26 10:00:00"))

    monkeypatch.setattr(settings_module, "get_standalone_db", ok)

    payload = await settings_module.get_audit_stats()

    assert payload["success"] is True
    assert payload["data"] == {
        "total": 7,
        "success_count": 5,
        "fail_count": 2,
        "last_call": "2026-10-26 10:00:00",
    }
