import pytest
from unittest.mock import patch, MagicMock
from app.services.chapter_transaction_service import ChapterTransactionService


def test_atomic_reorder_chapters_success():
    """验证两阶段原子重排成功将章节序号规整为连续整数"""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    # 模拟 chapters 表中已有该小说下的 3 个章节
    mock_cursor.fetchall.return_value = [
        {"id": "c1", "chapter_number": 1},
        {"id": "c2", "chapter_number": 2},
        {"id": "c3", "chapter_number": 3},
    ]

    new_order = ["c3", "c1", "c2"]

    with patch("app.services.chapter_transaction_service._get_db", return_value=mock_conn):
        res = ChapterTransactionService.atomic_reorder_chapters("novel_test_reorder", new_order)
        assert res["success"] is True
        assert res["reordered_count"] == 3

        # 验证开启了 BEGIN IMMEDIATE 排他事务
        mock_cursor.execute.assert_any_call("BEGIN IMMEDIATE")

        # 提取所有 UPDATE 语句的参数
        updates = [
            call[0][1] for call in mock_cursor.execute.call_args_list
            if "UPDATE chapters SET chapter_number" in str(call)
        ]

        # 第一阶段：3 次负数中间序号
        phase1_seqs = [args[0] for args in updates[:3]]
        for s in phase1_seqs:
            assert s < 0

        # 第二阶段：3 次连续目标正序号 (1, 2, 3) 赋予 c3, c1, c2
        phase2_seqs = [args[0] for args in updates[3:]]
        assert phase2_seqs == [1, 2, 3]

        # 验证提交了事务
        mock_conn.commit.assert_called_once()


def test_atomic_reorder_chapters_rollback_on_missing_id():
    """验证传入非法或不存在的章节 ID 时触发全量 ROLLBACK"""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    # 库里只有 c1，传入了 c1 和不存在的 c_fake
    mock_cursor.fetchall.return_value = [{"id": "c1", "chapter_number": 1}]

    with patch("app.services.chapter_transaction_service._get_db", return_value=mock_conn):
        res = ChapterTransactionService.atomic_reorder_chapters("novel_test_rb", ["c1", "c_fake"])
        assert res["success"] is False
        assert "部分章节不存在" in res["message"]
        # 验证执行了 rollback
        mock_conn.rollback.assert_called_once()


def test_atomic_move_chapter():
    """验证单章移动到指定序号位置并重新编号"""
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_conn.cursor.return_value = mock_cursor

    # 模拟当前顺序 c1, c2, c3, c4
    mock_cursor.fetchall.side_effect = [
        [{"id": "c1", "chapter_number": 1}, {"id": "c2", "chapter_number": 2}, {"id": "c3", "chapter_number": 3}, {"id": "c4", "chapter_number": 4}],
        # 验证存在的二次查询
        [{"id": "c1", "chapter_number": 1}, {"id": "c2", "chapter_number": 2}, {"id": "c3", "chapter_number": 3}, {"id": "c4", "chapter_number": 4}],
    ]

    with patch("app.services.chapter_transaction_service._get_db", return_value=mock_conn):
        # 将 c4 移动到第 1 章
        res = ChapterTransactionService.atomic_move_chapter("novel_test_move", "c4", 1)
        assert res["success"] is True
        assert res["reordered_count"] == 4
