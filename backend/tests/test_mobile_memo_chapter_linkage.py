import asyncio
import pytest
from unittest.mock import patch, MagicMock
from app.services.mobile_memo_service import MobileMemoService


def test_merge_to_novel_inspiration_with_chapter():
    """验证灵感便签合并时支持挂接至特定章节 ID"""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    mock_cursor.fetchone.return_value = {
        "memo_id": "memo_101",
        "title": "深夜灵感：纯阳神雷",
        "content": "在第七章突破时引入天降九重神雷",
        "category": "plot",
    }

    async def _fake_create(**kwargs):
        return {"id": "insp-1", "exists": False}
    with patch("app.services.mobile_memo_service._get_db", return_value=mock_conn), \
            patch("app.services.inspiration_box_service.create_inspiration", _fake_create):
        res = asyncio.run(MobileMemoService.merge_to_novel_inspiration(
            memo_id="memo_101",
            target_novel_id="novel_999",
            chapter_id="chap_777",
        ))

        assert res["success"] is True
        assert res["memo_id"] == "memo_101"
        assert res["novel_id"] == "novel_999"

        # 验证 SQL UPDATE 执行了 chapter_id 写入
        update_calls = [
            call for call in mock_cursor.execute.call_args_list
            if "UPDATE mobile_inspiration_memos" in str(call)
        ]
        assert len(update_calls) > 0
        sql, params = update_calls[0][0]
        assert params == ("novel_999", "chap_777", "memo_101")
