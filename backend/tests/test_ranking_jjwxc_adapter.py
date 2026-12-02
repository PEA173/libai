"""jjwxc 适配器 fixture replay 测试（健康门第 1 条：离线解析测试）。

fixture 来自实机 dry-run 存档；解析器在线离线同源。
防回退：≥10 本、书名/作者 100%、0 重复、缺失=None 不补 0、平台前缀 id。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.ranking_sources.jjwxc import parse_fixture  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "ranking_sources" / "jjwxc" / "totalpoints_female.html"


def _books():
    if not FIXTURE.exists():
        import pytest

        pytest.skip(f"缺 fixture（先跑 dry-run CLI）: {FIXTURE}")
    return parse_fixture(FIXTURE.read_text(encoding="utf-8"))


def test_fixture_parses_full_board():
    books = _books()
    assert len(books) >= 10
    assert all(b["name"] for b in books)
    assert all(b["author"] for b in books)
    assert all(b["rank"] for b in books)
    assert len({b["name"] for b in books}) == len(books)  # 0 重复


def test_points_and_words_missing_is_none_not_zero():
    books = _books()
    for b in books:
        if b.get("heat") is not None:
            assert b["heat"] > 0  # 积分有值必须为真值
        if b.get("words") is not None:
            assert b["words"] > 0
    assert books[0]["heat"] and books[0]["heat"] > 0  # 实机总分榜积分覆盖 100%


def test_book_ids_and_heat_label():
    books = _books()
    assert all(b["book_id"].startswith("jjwxc_") for b in books)
    assert all(b["heat_label"] == "积分" for b in books)
    assert all(b["source"] == "jjwxc_html" for b in books)


def test_no_cross_table_rank_reset():
    books = _books()
    ranks = [b["rank"] for b in books]
    assert ranks[0] == 1 and ranks == sorted(ranks)  # 单榜连续名次（完结全订榜多表防护）
