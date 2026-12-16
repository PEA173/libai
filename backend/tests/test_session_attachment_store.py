import pytest

from app.api.ai import _compute_dsh_timeout_s, _guard_large_turn_input
from app.services import session_attachment_store as store


def test_session_attachment_store_roundtrip(tmp_path):
    db = str(tmp_path / "att.db")
    content = "\n\n".join(
        f"第{i}章 测试标题{i}\n" + ("这里是正文内容，包含关键伏笔青铜门。" * 30)
        for i in range(1, 25)
    )
    meta = store.save_attachment("sess_1", "参考大书.txt", content, db_path=db)
    assert meta["attachment_id"].startswith("att_")
    assert meta["total_chars"] == len(content)
    assert len(meta["toc"]) >= 20

    part = store.read_attachment_range(meta["attachment_id"], start_char=0, length=4000, db_path=db)
    assert part["start_char"] == 0
    assert part["end_char"] == 4000
    assert part["has_more"] is True
    assert len(part["content"]) == 4000

    found = store.search_attachment("青铜门", attachment_id=meta["attachment_id"], limit=5, db_path=db)
    assert found["hit_count"] == 5
    assert "青铜门" in found["hits"][0]["snippet"]


@pytest.mark.asyncio
async def test_guard_large_turn_input_and_adaptive_timeout():
    assert _compute_dsh_timeout_s(2_000) == 180.0
    assert _compute_dsh_timeout_s(30_000) == 240.0
    assert _compute_dsh_timeout_s(120_000) == 300.0

    short_msg = "请帮我润色这段话"
    assert await _guard_large_turn_input(short_msg, session_id="s_short") == short_msg

    huge_msg = "【开头指令】请拆解以下全文。\n" + ("第1章 起步\n" + "内容" * 35000) + "\n【结尾指令】按大纲格式输出。"
    guarded = await _guard_large_turn_input(huge_msg, session_id="s_huge")
    assert len(guarded) < 15_000
    assert "read_session_attachment" in guarded
    assert "【开头指令】" in guarded
    assert "【结尾指令】" in guarded
