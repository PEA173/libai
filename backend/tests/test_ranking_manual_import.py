"""test_ranking_manual_import.py — 手动导入榜单数据兜底自动化测试。

测试覆盖：
1. CSV 格式导入：排名、书名、作者、分类、热度、字数；
2. 书名列表导入：带书名号《书名》与作者；
3. 幂等性：同一天同平台同榜单重新导入，旧数据替换；
4. 校验 source='manual' 标记，确保溯源清晰。
"""

import sqlite3
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.ranking_sources.sync_service import manual_import_list, SyncError


def test_empty_raw_text_raises_error():
    with pytest.raises(SyncError, match="不能为空"):
        manual_import_list("   ")


def test_manual_import_csv_and_book_list(tmp_path, monkeypatch):
    db_file = tmp_path / "test_manual.db"
    status_file = tmp_path / "status.json"
    monkeypatch.setattr("app.services.ranking_sources.sync_service.CRAWLER_DB_PATH", db_file)
    monkeypatch.setattr("app.services.ranking_sources.status._status_path", lambda: status_file)

    csv_text = """
    1, 偏偏宠爱, 藤萝为枝, 现代言情, 22282596352, 336649
    2, 难哄, 竹已, 现代言情, 21417449472, 389931
    3, 《万相之王》 天蚕土豆
    """

    res = manual_import_list(
        csv_text,
        platform="custom",
        board_name="人工录入榜",
        channel="male",
        category_name="综合",
        list_key="manual_demo",
        snapshot_date="2026-11-10",
    )

    assert res["success"] is True
    assert res["inserted"] == 3
    assert res["source"] == "manual"

    con = sqlite3.connect(str(db_file))
    rows = con.execute(
        "SELECT current_rank, title, author_name, source, list_key FROM daily_ranking_snapshots WHERE platform='custom' ORDER BY current_rank"
    ).fetchall()
    con.close()

    assert len(rows) == 3
    assert rows[0] == (1, "偏偏宠爱", "藤萝为枝", "manual", "manual_demo")
    assert rows[1] == (2, "难哄", "竹已", "manual", "manual_demo")
    assert rows[2] == (3, "万相之王", "天蚕土豆", "manual", "manual_demo")


def test_manual_import_idempotent(tmp_path, monkeypatch):
    db_file = tmp_path / "test_manual_idemp.db"
    status_file = tmp_path / "status.json"
    monkeypatch.setattr("app.services.ranking_sources.sync_service.CRAWLER_DB_PATH", db_file)
    monkeypatch.setattr("app.services.ranking_sources.status._status_path", lambda: status_file)

    text_v1 = "1, 书A, 作A\n2, 书B, 作B"
    text_v2 = "1, 书A改, 作A\n2, 书C, 作C\n3, 书D, 作D"

    manual_import_list(text_v1, platform="custom", board_name="测试榜", list_key="m1", snapshot_date="2026-11-10")
    con = sqlite3.connect(str(db_file))
    assert con.execute("SELECT COUNT(*) FROM daily_ranking_snapshots").fetchone()[0] == 2
    con.close()

    # 第二次导入同日同榜，整榜替换
    manual_import_list(text_v2, platform="custom", board_name="测试榜", list_key="m1", snapshot_date="2026-11-10")
    con = sqlite3.connect(str(db_file))
    count = con.execute("SELECT COUNT(*) FROM daily_ranking_snapshots").fetchone()[0]
    titles = [r[0] for r in con.execute("SELECT title FROM daily_ranking_snapshots ORDER BY current_rank").fetchall()]
    con.close()

    assert count == 3
    assert titles == ["书A改", "书C", "书D"]
