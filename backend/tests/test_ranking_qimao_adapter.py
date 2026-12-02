"""qimao 适配器 fixture replay 测试（健康门第 1 条：离线解析测试）。

fixture 来自实机 dry-run 存档（backend/tests/fixtures/ranking_sources/qimao/）；
解析器在线离线同源。防回退：
- 解析不出 ≥10 本即 FAIL（fail closed）；
- 书名/作者/排名必须 100%；
- 0 重复书、0 占位书；
- 热度/字数缺失就是 None，绝不允许补 0。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.ranking_sources.qimao import parse_fixture  # noqa: E402

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "ranking_sources" / "qimao" / "hot_date_male.html"


def _books():
    if not FIXTURE.exists():
        # fixture 还没落盘（dry-run 未跑过）：显式跳过而不是装作通过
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


def test_fields_missing_is_none_not_zero():
    books = _books()
    for b in books:
        # 有值就必须是真值；缺失就是 None，不允许 0 冒充
        if b.get("heat") is not None:
            assert b["heat"] > 0
        if b.get("words") is not None:
            assert b["words"] > 0
    # 实机大热榜热度覆盖应是 100%（有 rank-num），抽查首条
    first = books[0]
    assert first["heat"] and first["heat"] > 0


def test_book_ids_are_platform_qualified():
    books = _books()
    assert all(b["book_id"].startswith("qimao_") for b in books)
    assert all(b["source"] == "qimao_html" for b in books)


def test_rank_sequence_is_plausible():
    books = _books()
    ranks = [b["rank"] for b in books]
    assert ranks[0] == 1  # 首条为榜一
    assert ranks == sorted(ranks)  # 名次单调
