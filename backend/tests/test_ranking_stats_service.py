"""ranking_stats_service 定向测试：确定性统计的口径钉死（零 LLM、缺失=null、样本门）。

对应 docs/AI扫榜与排行榜优化方案 v2 的验收条款：
- 每个数字可由 books 逐条复算；
- 缺失字段不进统计（0 = 库里没有，不是零字/零读者）；
- 样本不足显式 unavailable_reason，不算趋势；
- 相邻两期差分（新进/上升/掉出）按书名匹配。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.ranking_stats_service import (  # noqa: E402
    compute_board_stats,
    render_stats_block,
)


def _book(name, rank, words=0, heat=0, tags=None, status=""):
    return {
        "name": name,
        "author": "作者",
        "rank": rank,
        "words": words,
        "heat": heat,
        "tags": tags or [],
        "status": status,
    }


def _full_board(n=25):
    books = []
    for i in range(1, n + 1):
        books.append(
            _book(
                f"书名{i}",
                i,
                words=500_000 + i * 100_000,
                heat=10_000 * (n - i + 1),
                tags=[f"标签{i % 5}"],
                status="连载中" if i % 3 else "完结",
            )
        )
    return books


def test_missing_values_are_null_not_zero():
    """words/heat 全缺失：中位数必须是 null，绝不用 0 冒充。"""
    books = [_book(f"书{i}", i) for i in range(1, 21)]
    payload = compute_board_stats(books, None, platform="fanqie", category="都市")
    assert payload["available"] is True  # 20 本达到样本门
    assert payload["stats"]["words"]["median"] is None
    assert payload["stats"]["words"]["n"] == 0
    assert payload["stats"]["heat"]["median"] is None
    assert payload["stats"]["heat"]["top3_share"] is None


def test_median_and_buckets_are_computable():
    books = _full_board(25)
    payload = compute_board_stats(books, None, platform="fanqie", category="玄幻")
    words = payload["stats"]["words"]
    # 25 本：50w+10w*i，i=1..25 → 中位第 13 本 = 180 万
    assert words["median"] == 1_800_000
    assert words["n"] == 25
    assert words["coverage"] == 1.0
    b = words["buckets"]
    # 字数 500k+10w*i（i=1..25），仅 i=25 恰好 300 万落进 gt_300w
    assert b["lt_50w"] == 0 and b["gt_300w"] == 1 and sum(b.values()) == 25
    heat = payload["stats"]["heat"]
    assert heat["max"] == 250_000
    # 前三名热度 25+24+23 万 / 全榜合计（服务契约保留 4 位小数）
    total = sum(10_000 * (26 - i) for i in range(1, 26))
    expected = round((250_000 + 240_000 + 230_000) / total, 4)
    assert heat["top3_share"] == expected


def test_sample_gate_blocks_small_board():
    """低于 MIN_SAMPLE（20）不许算：available=False + too_few_samples。"""
    books = _full_board(10)
    payload = compute_board_stats(books, None, platform="fanqie", category="都市")
    assert payload["available"] is False
    assert payload["unavailable_reason"] == "too_few_samples"


def test_empty_corpus_reason():
    payload = compute_board_stats([], None, platform="fanqie", category="玄幻")
    assert payload["available"] is False
    assert payload["unavailable_reason"] == "empty_corpus"


def test_status_missing_is_null_not_zero():
    """快照层没有 status 字段：连载/完结给 null，unknown=全量，不冒充全连载。"""
    books = [_book(f"书{i}", i, words=600_000) for i in range(1, 21)]
    payload = compute_board_stats(books, None, platform="fanqie", category="都市")
    st = payload["stats"]["status"]
    assert st["serializing"] is None and st["completed"] is None
    assert st["unknown"] == 20


def test_first_snapshot_has_no_deltas():
    payload = compute_board_stats(_full_board(25), None, platform="fanqie", category="玄幻")
    assert payload["is_first_snapshot"] is True
    assert payload["deltas"] is None


def test_deltas_new_risers_dropouts():
    cur = _full_board(20)
    prev = list(cur)
    # 3 本新书插入 1/2/3 名 → 原 1-19 名各下移 3 位、原第 20 名掉出
    new_books = [_book("新书甲", 1, words=800_000), _book("新书乙", 2), _book("新书丙", 3)]
    shifted = []
    for b in cur:
        if b["name"] == "书名20":
            continue  # 掉出榜
        b2 = dict(b)
        b2["rank"] = b["rank"] + 3
        shifted.append(b2)
    payload = compute_board_stats(
        new_books + shifted, prev,
        platform="fanqie", category="玄幻",
        snapshot_date="2026-11-09", prev_snapshot_date="2026-11-08",
    )
    d = payload["deltas"]
    names_new = {x["name"] for x in d["new_entries"]}
    assert {"新书甲", "新书乙", "新书丙"} <= names_new
    assert d["dropouts_total"] == 1 and d["dropouts"][0]["name"] == "书名20"
    assert d["risers"] == []  # 新书空降只会把旧书往下挤
    dropper = next(x for x in d["droppers"] if x["name"] == "书名1")
    assert dropper["from"] == 1 and dropper["to"] == 4 and dropper["delta"] == -3
    # 上期对比：本期多了 3 本 80/0/0 万字 → 字数中位变化可复算
    assert d["words_median_delta"] is not None


def test_render_stats_block_quotes_program_numbers():
    payload = compute_board_stats(_full_board(25), None, platform="fanqie", category="玄幻")
    block = render_stats_block(payload)
    assert "共 25 本" in block
    assert "字数中位 1800000 字" in block
    assert "第一次看这个榜" in block  # 首期禁升降
    assert "高频标签" in block
