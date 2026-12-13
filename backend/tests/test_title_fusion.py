"""书名阶段的熔炉融合 + 本轮条数（`app/services/title_fusion.py`）。

三条必须钉住的口径，都与「不骗人」有关：
1. 只有扫榜卡（书名+简介）、没拆过书的，不许被说成「能用它的机制」——料是空的就得写空；
2. 书不够两本时不熔，返回空块，界面与提示词都不许出现「已熔合 A+B+C」这种话；
3. 条数只认 3/6/12，传 5 收敛到 6 而不是 12——界面写 5 条却拿回 12 条就是说谎。
"""
from __future__ import annotations

from app.services.title_fusion import (
    FUSION_MIN_BOOKS,
    collect_fusion_books,
    count_block,
    fusion_block,
    fusion_meta,
    normalize_title_count,
)


def _ranking(title: str, category: str = "都市高武", tags=None) -> dict:
    return {
        "type": "ranking",
        "book_title": title,
        "category": category,
        "tags": tags or ["神豪", "爽文"],
        "heat": "62万",
        "description": "一句简介。",
    }


def _decon(title: str, *, gold: dict | None = None, chars=None, opening=None) -> dict:
    return {
        "type": "book_analysis",
        "book_title": title,
        "coverage": {
            "report": {
                "golden_finger": gold,
                "characters": chars or [],
                "genre_track": "都市高武",
            },
            "opening": opening or {},
        },
    }


def test_collect_prefers_books_with_real_materials():
    """有拆书结论的书排在只有扫榜信息的书前面，且同书多卡只算一本。"""
    ai_content = {
        "source_cards": [
            _ranking("只有榜单一"),
            _ranking("料全的"),
            _decon(
                "料全的",
                gold={"name": "每日签到", "mechanism": "签到换钱"},
                chars=[{"role": "主角", "surface": "窝囊赘婿", "actual": "满级战神"}],
                opening={"opening_summary": "开局被退婚当众打脸"},
            ),
            # 同一本书的第二段范围拆书卡：只能算一本
            _decon("料全的", opening={"opening_summary": "重复段"}),
        ]
    }
    books = collect_fusion_books(ai_content, limit=3)
    assert [b["title"] for b in books] == ["料全的", "只有榜单一"]
    assert books[0]["has_intel"] is True
    assert books[0]["materials"][0]["role"] == "金手指机制"
    assert "每日签到" in books[0]["materials"][0]["text"]
    assert books[1]["materials"] == []


def test_collect_ignores_explicit_titles_not_in_library():
    """请求点名的书必须真在素材库里：对不上就不塞，免得提示词里出现一本不存在的书。"""
    ai_content = {"source_cards": [_ranking("甲"), _decon("乙", gold={"name": "读心"}), _ranking("丙")]}
    books = collect_fusion_books(ai_content, explicit=["不存在的书", "乙"], limit=3)
    titles = [b["title"] for b in books]
    assert "不存在的书" not in titles
    assert titles[0] == "乙"
    # 名单不够时用料最足的补满，不是只给一本就收工
    assert len(titles) >= 2


def test_fusion_block_names_the_three_materials_and_forbids_splicing():
    ai_content = {
        "source_cards": [
            _decon("甲", gold={"name": "捡垃圾换钱"}),
            _decon("乙", chars=[{"role": "女主", "surface": "乖乖女", "actual": "资本操盘手"}]),
            _decon("丙", opening={"opening_summary": "第一章直播翻车"}),
        ]
    }
    books = collect_fusion_books(ai_content)
    block = fusion_block(books)
    assert "爆款熔炉融合" in block
    assert "A《甲》" in block and "B《乙》" in block and "C《丙》" in block
    assert "金手指机制" in block and "人设反差" in block and "开篇钩子" in block
    assert "禁止把上面几本的书名各取一半拼起来" in block
    assert "fusion 字段" in block


def test_fusion_block_is_empty_when_library_has_one_book():
    """一本叫借鉴不叫熔炉：不生成熔炉段，也不编第二本。"""
    books = collect_fusion_books({"source_cards": [_ranking("独苗")]})
    assert len(books) < FUSION_MIN_BOOKS
    assert fusion_block(books) == ""
    meta = fusion_meta(books, requested=True)
    assert meta["enabled"] is False
    assert "至少要" in meta["reason"]


def test_rank_only_books_are_told_to_borrow_topic_not_invent_mechanics():
    """两本都只有榜单信息时，提示词必须写「没有拆书结论、不许编造机制」。"""
    books = collect_fusion_books({"source_cards": [_ranking("甲"), _ranking("乙")]})
    block = fusion_block(books)
    assert "没有拆书结论" in block
    assert "不许替它编造机制" in block
    assert fusion_meta(books, requested=True)["enabled"] is True


def test_count_normalizes_to_allowed_steps():
    assert normalize_title_count(0) == 0
    assert normalize_title_count("") == 0
    assert normalize_title_count(3) == 3
    assert normalize_title_count(5) == 6
    assert normalize_title_count(11) == 12
    assert normalize_title_count(99) == 12
    assert normalize_title_count("abc") == 0


def test_count_block_covers_the_hardcoded_twelve_and_scales_quota():
    block = count_block(3)
    assert "本轮条数：3 条" in block
    assert "覆盖上文写死的「12 个」口径" in block
    assert "不强制「每种至少 2 条」" in block
    # 12 条时不需要那条豁免，配额照旧
    big = count_block(12)
    assert "A/B/C/D 四种手法都要覆盖" in big
    assert count_block(0) == ""


def test_title_stage_extra_wires_blocks_only_when_asked():
    """端点侧拼装：勾了熔炉才出熔炉段；选了条数才出条数段；两者都没要时一个字都不多。"""
    from app.api.incubate import GenerateStageRequest, _title_stage_extra

    cards = [
        _decon("甲", gold={"name": "捡垃圾换钱"}),
        _decon("乙", chars=[{"role": "女主", "surface": "乖乖女", "actual": "资本操盘手"}]),
        _ranking("丙"),
    ]
    plain = GenerateStageRequest(stage="title", context={"ai_content": {"source_cards": cards}})
    text = _title_stage_extra(plain)
    assert "爆款熔炉融合" not in text
    assert "本轮条数" not in text

    asked = GenerateStageRequest(
        stage="title",
        context={"ai_content": {"source_cards": cards}},
        fuse=True,
        title_count=6,
    )
    text = _title_stage_extra(asked)
    assert "爆款熔炉融合" in text
    assert "A《甲》" in text
    # 条数块必须排在熔炉之后：它在覆盖提示词里写死的「12 个」
    assert text.index("本轮条数：6 条") > text.index("爆款熔炉融合")

