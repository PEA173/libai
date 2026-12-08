"""Token 大盘「新调用模型排上方」的数据回归：今日用量必须带最近调用时间。"""
import aiosqlite
import pytest

from app.services.token_tracker import TokenTrackerService


@pytest.mark.asyncio
async def test_today_usage_exposes_last_used_at(tmp_path):
    db = await aiosqlite.connect(str(tmp_path / "token.db"))
    try:
        await db.execute(
            """CREATE TABLE llm_token_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date_utc TEXT,
                model_name TEXT,
                provider_name TEXT,
                request_count INTEGER DEFAULT 0,
                input_cached INTEGER DEFAULT 0,
                input_uncached INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                created_at TEXT,
                updated_at TEXT
            )"""
        )
        today = TokenTrackerService.get_beijing_date()
        await db.execute(
            "INSERT INTO llm_token_logs(date_utc, model_name, provider_name, request_count, "
            "input_cached, input_uncached, output_tokens, updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (today, "old-model", "p1", 1, 10, 20, 30, "2026-12-08T01:00:00+00:00"),
        )
        await db.execute(
            "INSERT INTO llm_token_logs(date_utc, model_name, provider_name, request_count, "
            "input_cached, input_uncached, output_tokens, updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (today, "new-model", "p2", 1, 5, 6, 7, "2026-12-08T09:30:00+00:00"),
        )
        await db.commit()

        result = await TokenTrackerService.get_today_usage(db)
    finally:
        await db.close()

    rows = {item["model_name"]: item for item in result["data"]}
    assert rows["new-model"]["last_used_at"] == "2026-12-08T09:30:00+00:00"
    assert rows["old-model"]["last_used_at"] == "2026-12-08T01:00:00+00:00"
    # 前端按该字段倒序即可把新调用的模型排在上方
    ordered = sorted(result["data"], key=lambda item: item["last_used_at"], reverse=True)
    assert [item["model_name"] for item in ordered] == ["new-model", "old-model"]
