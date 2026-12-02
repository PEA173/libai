"""
test_decon_p0.py — 拆书 P0 修复的回归测试（2026-10-05 审计核对清单落地）

对应四项修复：
1. 章号全局锚定：prompt 注入「本段真实章头」，章号禁止模型自编号（_chapter_anchor）；
2. 落库前章号消毒：超正文可证实上限的幻觉章号归 0（_chapter_ceiling/_sanitize_chapter_no），
   角色轨迹同章合并（「21 章区间出场 39 章」即重复未合并）、伏笔埋/收颠倒交换；
3. 字数统一口径：cov.chars 与 style_stats.chars 共用 body_char_count（同报告不再两个字数）；
4. 提示词纪律：伏笔排除世界观设定、回收章号必须大于埋设章号。
"""
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services.deconstruct_engine import (  # noqa: E402
    OPENING_SYSTEM_PROMPT_DEFAULT,
    OPENING_USER_TEMPLATE,
    OUTLINE_SYSTEM_PROMPT_DEFAULT,
    OUTLINE_USER_TEMPLATE,
    DeconstructEngine,
    get_deconstruct_engine,
)
from app.services.text_sample_picker import body_char_count, compute_style_stats  # noqa: E402


# ───────────────────────── 1. 章号锚定 ─────────────────────────


def test_chapter_anchor_lists_real_heads_in_order():
    chunk = "第12章 风雪夜\n苏烬推开门。\n第13章 孤城\n程都跟上。"
    anchor = DeconstructEngine._chapter_anchor(chunk)
    assert "第12章" in anchor and "第13章" in anchor
    assert anchor.index("第12章") < anchor.index("第13章")  # 按正文顺序


def test_chapter_anchor_without_heads_forbids_self_numbering():
    anchor = DeconstructEngine._chapter_anchor("一段没有章头的正文")
    assert "0" in anchor and "禁止" in anchor


def test_chapter_anchor_caps_long_head_lists():
    chunk = "\n".join(f"第{i}章 标题{i}" for i in range(1, 51))
    anchor = DeconstructEngine._chapter_anchor(chunk, cap=40)
    assert "共 50 章" in anchor
    assert anchor.count("第") <= 41  # 至多 40 个被列出


def test_outline_template_has_anchor_slot_and_survives_braces_in_values():
    assert "{chapter_anchor}" in OUTLINE_USER_TEMPLATE
    prompt = OUTLINE_USER_TEMPLATE.format(
        book_name="P0书", category="都市", chunk_index=1, chunk_total=2,
        chapter_anchor="第1章 起点、第2章 转折",
        full_text_excerpt="正文里有花括号 {oops} 也不会破坏 format",
    )
    assert "第1章 起点" in prompt
    assert "{oops}" in prompt  # 值里的花括号不会被二次解析


def test_opening_template_has_anchor_slot():
    assert "{chapter_anchor}" in OPENING_USER_TEMPLATE
    prompt = OPENING_USER_TEMPLATE.format(
        book_name="P0书", category="都市",
        chapter_anchor="第1章 起点", full_text_excerpt="正文",
    )
    assert "第1章 起点" in prompt


def test_prompt_disciplines_locked():
    # 章号禁止自编号
    assert "禁止从 1 重新编号" in OUTLINE_SYSTEM_PROMPT_DEFAULT
    # 伏笔排除世界观设定（审计：公文包空间/灰雾五天被当伏笔）
    assert "世界观设定、金手指规则、势力背景不是伏笔" in OUTLINE_SYSTEM_PROMPT_DEFAULT
    # 回收章号必须大于埋设章号
    assert "回收的 chapter_no 必须大于埋设章号" in OUTLINE_SYSTEM_PROMPT_DEFAULT
    # 开篇：标题不许凭空编造
    assert "严禁凭空编造章名" in OPENING_SYSTEM_PROMPT_DEFAULT


# ───────────────────────── 2. 章号消毒 ─────────────────────────


def test_chapter_ceiling_takes_max_not_last():
    assert DeconstructEngine._chapter_ceiling("第12章 a\n第3章 b") == 12


def test_chapter_ceiling_none_for_unparseable_or_empty():
    assert DeconstructEngine._chapter_ceiling("第五章 只有中文数字") is None
    assert DeconstructEngine._chapter_ceiling("") is None


@pytest.mark.parametrize(
    "value,ceiling,expected",
    [
        (5, 10, 5),        # 范围内放行
        (10, 10, 10),      # 上限本身放行
        (99, 10, 0),       # 幻觉章号（100 章的书写到 999）→ 归 0
        (0, 10, 0),        # 模型取不到章头的约定值
        (-3, 10, 0),       # 负数
        ("12", 10, 0),     # 字符串数字不算
        (True, 10, 0),     # bool 是 int 子类，必须挡掉
        (7, None, 7),      # 解析不出上限时不设卡，合法章号放行
        # ── ceiling=None（纯中文数字章头）≠ 不清洗：基础清洗照常 + HARD_CAP 兜底 ──
        (999999, None, 0),   # 万级脏数（核对点）：不设顶也不能放行
        (1.5, None, 0),      # 小数：ceiling 缺席也拦
        (120, None, 120),    # 「第一百二十章」的书：合法大章号在 None 下放行
        (99999, None, 99999),  # HARD_CAP 本身放行
    ],
)
def test_sanitize_chapter_no(value, ceiling, expected):
    assert DeconstructEngine._sanitize_chapter_no(value, ceiling) == expected


def test_chinese_numeral_heads_mode_still_blocks_dirty_numbers():
    """中文数字章头模式（ceiling 解析不出 → None）的组合核验：
    不设顶，但负数/小数/bool/万级脏数一律照拦，合法章号放行。"""
    text = "第十二章 起点\n正文。\n第一百二十章 高潮\n正文。"
    ceiling = DeconstructEngine._chapter_ceiling(text)
    assert ceiling is None  # 解析不出中文数字 → 放弃设卡
    # 核对点：放弃设卡后仍须执行基础清洗 + 绝对兜底
    assert DeconstructEngine._sanitize_chapter_no(999999, ceiling) == 0
    assert DeconstructEngine._sanitize_chapter_no(-5, ceiling) == 0
    assert DeconstructEngine._sanitize_chapter_no(2.5, ceiling) == 0
    assert DeconstructEngine._sanitize_chapter_no(True, ceiling) == 0
    assert DeconstructEngine._sanitize_chapter_no(120, ceiling) == 120
    assert DeconstructEngine._sanitize_chapter_no(12, ceiling) == 12


def test_fix_foreshadow_order_swaps_inverted_payoff():
    f = [{"title": "肉虫", "setup_chapter": 6, "payoff_chapter": 3}]
    DeconstructEngine._fix_foreshadow_order(f)
    assert f[0]["setup_chapter"] == 3 and f[0]["payoff_chapter"] == 6


def test_fix_foreshadow_order_keeps_valid_and_missing():
    f = [
        {"title": "A", "setup_chapter": 3, "payoff_chapter": 76},
        {"title": "B", "setup_chapter": 5, "payoff_chapter": None},
        {"title": "C", "setup_chapter": None, "payoff_chapter": None},
    ]
    DeconstructEngine._fix_foreshadow_order(f)
    assert f[0] == {"title": "A", "setup_chapter": 3, "payoff_chapter": 76}
    assert f[1]["payoff_chapter"] is None
    assert f[2]["setup_chapter"] is None


# ───────────────────────── 3. 字数统一口径 ─────────────────────────


def test_body_char_count_unified_with_style_stats():
    text = "　　第1章 起点\n\n" + ("　　苏烬推开门，走了进去。\n" * 20)
    # 同一表达式：概览 cov.chars 与文风 style_stats.chars 不再是两个数
    assert body_char_count(text) == compute_style_stats(text)["chars"]
    # 规范化去掉了行首全角缩进 → 与原始 len 有差（这正是旧版 24.7万/23.1万 的来源）
    assert body_char_count(text) < len(text)


def test_body_char_count_empty_text_is_zero():
    assert body_char_count("") == 0
    assert compute_style_stats("")["chars"] == 0


def test_count_text_mentions():
    text = "林羽睁开眼。林羽握紧剑。旁人看向林羽。"
    counts = DeconstructEngine._count_text_mentions(text, ["林羽", "不存在的人"])
    assert counts["林羽"] == 3
    assert "不存在的人" not in counts


# ───────────────────────── 4. 管线级：消毒与合并真的生效 ─────────────────────────


def _chapter_text(chapters: int) -> str:
    """造 N 章正文（含人物名，供词频断言）；与 test_decon_cancel 同款思路。"""
    return "".join(
        f"第{i}章 情节{i}\n" + (f"林羽走进大厅{i}。" * 800) + "\n\n"
        for i in range(1, chapters + 1)
    )


@pytest.mark.asyncio
async def test_pipeline_sanitizes_chapters_and_dedupes_timeline(monkeypatch):
    """幻觉章号归 0、角色同章合并（保留情绪最强）、着墨词频进实体。"""
    engine = get_deconstruct_engine()

    async def fake_call(system_prompt, user_prompt, on_thinking=None):
        return {
            "segment_summary": "第一单元",
            "chapters": [{"chapter_no": 99, "title": "幻觉章", "summary": "x"}],
            "entities": [{"name": "林羽", "kind": "角色", "note": "主角"}],
            "relations": [],
            "foreshadows": [],
            "character_appearances": [
                {"name": "林羽", "chapter_no": 2, "emotion_intensity": 30, "climax_level": "推进"},
                {"name": "林羽", "chapter_no": 2, "emotion_intensity": 80, "climax_level": "大高潮"},
                {"name": "林羽", "chapter_no": 99, "emotion_intensity": 99, "climax_level": "大高潮"},
                {"name": "林羽", "chapter_no": 5, "emotion_intensity": 10, "climax_level": "推进"},
            ],
            "factions": [],
            "world_rules": [],
            "weird_plots": [{"chapter_no": 99, "plot": "恶趣味幻觉章", "type": "黑色幽默"}],
        }

    monkeypatch.setattr(engine, "_call_json", fake_call)
    full_text = _chapter_text(8)  # 正文可证实上限 = 8
    stats: dict = {}
    genes, pipeline = await engine._deconstruct_chunked(
        book_name="P0消毒书",
        author="佚名",
        category="都市",
        full_text=full_text,
        active_prompt="sys",
        chunk_chars=8000,
        chunk_concurrency=1,
        force_refresh=True,
        stats=stats,
        should_cancel=lambda: False,
    )
    assert genes is not None

    # 章纲：99 > 上限 8 → 归 0（前端显示「章号未标」，不给假章号）
    seg_chapters = [
        c for s in pipeline["outline_segments"] for c in s["chapters"]
    ]
    assert seg_chapters and all(c["chapter_no"] == 0 for c in seg_chapters)

    # 轨迹：章 2 两条合并为一条且保留情绪最强者；99 被消毒丢弃；剩 [2, 5]
    pts = pipeline["character_timelines"]["林羽"]
    assert [p["chapter"] for p in pts] == [2, 5]
    assert pts[0]["emotion_intensity"] == 80

    # 恶趣味：99 → 0（章号未标），不是错标成第 99 章
    assert pipeline["weird_plots"][0]["chapter_no"] == 0

    # 着墨词频：确定性 str.count 真值，不再是命中段数
    ent = pipeline["entities"][0]
    assert ent["text_mentions"] == full_text.count("林羽")
    assert ent["text_mentions"] > ent["mentions"]


@pytest.mark.asyncio
async def test_pipeline_fixes_inverted_foreshadow_chapters(monkeypatch):
    engine = get_deconstruct_engine()

    async def fake_call(system_prompt, user_prompt, on_thinking=None):
        return {
            "segment_summary": "s",
            "chapters": [{"chapter_no": 1, "title": "t", "summary": "x"}],
            "entities": [],
            "relations": [],
            "foreshadows": [
                {"title": "肉虫", "chapter_no": 6, "setup": "钻入体内", "status_hint": "推进"},
                {"title": "肉虫", "chapter_no": 3, "status_hint": "回收", "payoff": "被杀死"},
            ],
            "character_appearances": [],
            "factions": [],
            "world_rules": [],
            "weird_plots": [],
        }

    monkeypatch.setattr(engine, "_call_json", fake_call)
    _, pipeline = await engine._deconstruct_chunked(
        book_name="P0伏笔书",
        author="佚名",
        category="都市",
        full_text=_chapter_text(8),
        active_prompt="sys",
        chunk_chars=8000,
        chunk_concurrency=1,
        force_refresh=True,
        should_cancel=lambda: False,
    )
    fs = pipeline["foreshadows"][0]
    assert fs["setup_chapter"] == 3 and fs["payoff_chapter"] == 6
    assert fs["status"] == "已回收"


