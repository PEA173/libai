"""
移动端随身灵感闪记与局域网 P2P 同步单测
"""

import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import asyncio
from app.services.mobile_memo_service import MobileMemoService


def test_mobile_memo(tmp_path, monkeypatch):
    test_db = str(tmp_path / "memo_test.db")
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", test_db)
    from app.services.mobile_memo_service import init_mobile_memo_db
    init_mobile_memo_db()

    # 1. 批量保存来自手机端的多条灵感
    mock_memos = [
        {
            "memo_id": "test_memo_001",
            "title": "深海古神的耳语伏笔",
            "category": "foreshadow",
            "content": "主角在第三章潜水时听到的不是洋流，而是沉睡在海沟核心的旧日主宰的呼吸声。",
            "tags": ["克苏鲁", "伏笔", "深海"],
            "novel_id": "test_novel_999"
        },
        {
            "memo_id": "test_memo_002",
            "title": "反转：师尊竟是幕后执棋者",
            "category": "plot",
            "content": "给主角绝世功法的师尊，其实是在培养炉鼎，在筑基大典前夕被主角偶然识破。",
            "tags": ["反转", "修真", "背叛"],
            "novel_id": "test_novel_999"
        }
    ]

    res = MobileMemoService.batch_sync_from_mobile(mock_memos)
    assert res["success"] is True
    assert res["synced_count"] == 2
    print("Batch Sync Result:", res)

    # 2. 查询列表
    memos = MobileMemoService.list_memos(novel_id="test_novel_999")
    assert len(memos) >= 2
    found_001 = any(m["memo_id"] == "test_memo_001" for m in memos)
    assert found_001 is True
    print("Memos Count:", len(memos))

    # 3. 合并到小说
    async def _fake_create(**kwargs):
        assert kwargs["external_id"] == "mobile_memo:test_memo_001"
        return {"id": "insp-1", "exists": False}
    monkeypatch.setattr("app.services.inspiration_box_service.create_inspiration", _fake_create)
    merge_res = asyncio.run(MobileMemoService.merge_to_novel_inspiration("test_memo_001", "test_novel_999"))
    assert merge_res["success"] is True
    print("Merge Result:", merge_res)

    # 验证状态已更新
    updated_memos = MobileMemoService.list_memos(novel_id="test_novel_999")
    m001 = next(m for m in updated_memos if m["memo_id"] == "test_memo_001")
    assert m001["merged_to_novel"] is True

    print("=== MOBILE MEMO TESTS PASSED ===")


if __name__ == "__main__":
    test_mobile_memo()
