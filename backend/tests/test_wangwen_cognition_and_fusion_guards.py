"""市场认知数据包 + 熔炼确定性护栏（单测，不打网络/不调 LLM）。

覆盖：
- 长篇/短篇榜单分流（长篇不读番茄短故事与盐言；短篇只读番茄短故事 + 盐言）
- 昨日首秀快照「完整日」选择与回退标注
- AI 发散 META 块（市场分析参考 / 思考过的脑洞 / 选中 / 20 项）解析
- 熔炼：n-gram 重合、书名撞车、输入同质度、拍板冲突、确定性原创度、结构分
"""

import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.wangwen_cognition import (  # noqa: E402
    LONG_BOARDS,
    SHORT_BOARDS,
    _pick_complete_date,
    build_market_cognition,
    parse_tags,
    resolve_boards,
)
from app.api.incubate import (  # noqa: E402
    MarketCognitionRequest,
    _extract_ideation_meta,
    _market_extras,
    get_market_cognition,
)
from app.services.fusion_workspace_service import (  # noqa: E402
    _detect_decision_conflicts,
    _deterministic_originality,
    _input_homogeneity,
    _ngram_overlap,
    _structure_score_candidate,
    _title_bigram_sim,
)


@pytest.fixture()
def fake_crawler_db(tmp_path, monkeypatch):
    """临时 crawler.db：满足篇幅分流/完整日/首秀统计断言，不依赖仓库真实 508MB 库。"""
    from app.services import wangwen_cognition as wc

    db_path = tmp_path / "crawler.db"
    con = sqlite3.connect(str(db_path))
    con.execute(
        "CREATE TABLE daily_ranking_snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, snapshot_date TEXT, "
        "platform TEXT, channel TEXT, board_name TEXT, category_name TEXT, book_id TEXT, title TEXT, "
        "author_name TEXT, synopsis TEXT, tags TEXT, current_rank INTEGER, yesterday_rank INTEGER, "
        "rank_delta INTEGER, chapter_count INTEGER)"
    )
    con.execute(
        "CREATE TABLE ranking_books (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, author TEXT, "
        "category TEXT, words INTEGER, heat INTEGER, tags TEXT, description TEXT, platform TEXT)"
    )

    def seed(date_s: str, platform: str, board: str, n: int, channel: str = "male", cat_a: str = "都市高武", cat_b: str = "玄幻脑洞"):
        for i in range(1, n + 1):
            cat = cat_a if i % 2 else cat_b
            tags = json.dumps(["都市", "高武"] if i % 2 else ["玄幻"], ensure_ascii=False)
            con.execute(
                "INSERT INTO daily_ranking_snapshots (snapshot_date, platform, channel, board_name, category_name, "
                "book_id, title, author_name, synopsis, tags, current_rank, yesterday_rank, rank_delta, chapter_count) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (date_s, platform, channel, board, cat, f"{platform}_{i}", f"{board}样例书{i}", "作者甲",
                 f"简介{i}：都市高武规则执法的故事", tags, i, i + 2 if i <= 5 else i - 1, 2 if i <= 5 else -1, None),
            )

    seed("2026-12-16", "fanqie", "新书榜", 25)
    seed("2026-12-17", "fanqie", "新书榜", 3)   # 当日不完整，不能被当作昨日
    seed("2026-12-16", "fanqie", "阅读榜", 22)
    seed("2026-12-15", "fanqie", "短故事", 25, channel="female", cat_a="大女主", cat_b="悬疑")
    seed("2026-12-16", "zhihu_yanyan", "热度榜", 25, channel="female", cat_a="大女主", cat_b="追妻")
    seed("2026-12-16", "zhihu_yanyan", "盐气榜", 22, channel="female", cat_a="言情", cat_b="悬疑")
    # 晋江：库内全部 channel=female；男频应走轻量参考，女频全量
    seed("2026-12-16", "jjwxc", "总分榜", 30, channel="female", cat_a="言情", cat_b="纯爱")
    seed("2026-12-16", "jjwxc", "千字金榜", 30, channel="female", cat_a="言情", cat_b="纯爱")
    con.execute(
        "INSERT INTO ranking_books (name, author, category, words, heat, tags, description, platform) "
        "VALUES (?,?,?,?,?,?,?,?)",
        ("我在高武世界当规则执法员", "某甲", "都市高武", 300000, 99999, json.dumps(["高武"], ensure_ascii=False), "规则执法故事", "fanqie"),
    )
    con.commit()
    con.close()
    wc._cache.clear()
    monkeypatch.setattr(wc, "_crawler_db_path", lambda: str(db_path))
    yield db_path
    wc._cache.clear()


# ---------- 篇幅分流 ----------

def test_long_boards_exclude_short_story_and_yanyan():
    boards = resolve_boards("long")
    platforms = {p for p, _ in boards}
    assert "zhihu_yanyan" not in platforms
    assert ("fanqie", "短故事") not in boards
    assert ("fanqie", "新书榜") in boards and ("fanqie", "阅读榜") in boards
    assert platforms >= {"fanqie", "qidian", "qimao", "faloo", "jjwxc"}


def test_short_boards_only_fanqie_short_and_yanyan():
    boards = resolve_boards("short")
    assert boards == SHORT_BOARDS
    assert {p for p, _ in boards} == {"fanqie", "zhihu_yanyan"}
    assert ("fanqie", "短故事") in boards
    assert ("fanqie", "新书榜") not in boards


def test_parse_tags_handles_json_array_and_csv():
    assert parse_tags('["\\u60ac\\u7591\\u8111\\u6d1e"]') == ["悬疑脑洞"]
    assert parse_tags('["都市","高武"]') == ["都市", "高武"]
    assert parse_tags("都市，高武、异能") == ["都市", "高武", "异能"]
    assert parse_tags("") == []


def test_pick_complete_date_prefers_yesterday_and_marks_fallback():
    from datetime import date

    today = date(2026, 12, 17)
    d, c, fb = _pick_complete_date([("2026-12-17", 248), ("2026-12-16", 1092), ("2026-12-15", 200)], today)
    assert (d, c, fb) == ("2026-12-16", 1092, False)
    # 昨日不完整/缺失时回退最近完整日，并标记 fallback
    d2, c2, fb2 = _pick_complete_date([("2026-12-15", 200), ("2026-12-14", 10)], today)
    assert (d2, c2, fb2) == ("2026-12-15", 200, True)
    # 只有当日快照时不能把「当日不完整数据」当昨日
    d3, c3, fb3 = _pick_complete_date([("2026-12-17", 248)], today)
    assert d3 == "2026-12-17" and fb3 is True


# ---------- 数据包 ----------

@pytest.mark.asyncio
async def test_market_pack_long_vs_short_boards(fake_crawler_db):
    long_pack = await build_market_cognition(
        story_length="long", channel="male", category="都市", genres=["都市", "高武"],
        tags=["高武"], include_chapters=False, include_trends=False,
    )
    assert "长篇" in long_pack["markdown"]
    assert "番茄小说·短故事" not in long_pack["markdown"]
    assert "知乎盐言·" not in long_pack["markdown"]
    boards = long_pack["meta"]["boards"]
    assert boards and all(b["platform"] != "zhihu_yanyan" and b["board"] != "短故事" for b in boards)
    debut = long_pack["meta"]["yesterday_debut"]
    assert debut["available"] and debut["total_rows"] > 0
    assert debut["boards"][0]["platform"] == "fanqie" and debut["boards"][0]["board"] == "新书榜"
    assert all("平台昨日新书榜" in debut["note"] for _ in [0])

    short_pack = await build_market_cognition(
        story_length="short", category="悬疑", include_chapters=False, include_trends=False,
    )
    assert "短篇" in short_pack["markdown"]
    short_boards = short_pack["meta"]["boards"]
    assert {b["platform"] for b in short_boards} <= {"fanqie", "zhihu_yanyan"}
    assert {b["board"] for b in short_boards} <= {"短故事", "热度榜", "盐气榜"}
    ref = short_pack["meta"]["market_reference"]
    assert ref["themes"] and ref["idea_directions"]


@pytest.mark.asyncio
async def test_jjwxc_light_reference_for_male_full_for_female(fake_crawler_db, monkeypatch):
    from app.services import wangwen_cognition as wc

    # 假发表时间：排名 1-3 为近两年新书，其余为 2019 老书
    pub_map = {f"jjwxc_{i}": ("2026-06-01" if i <= 3 else "2019-01-01") for i in range(1, 31)}
    monkeypatch.setattr(wc, "_load_jjwxc_publish_dates", lambda: (dict(pub_map), ""))
    # 临时库里晋江只种了 2026-12-16；用当天视角的最近完整日即可（日期不强制为昨日）
    male_pack = await build_market_cognition(
        story_length="long", channel="male", category="都市", genres=["都市", "高武"],
        tags=["高武"], include_chapters=False, include_trends=True,
    )
    meta = male_pack["meta"]
    assert meta["jjwxc_mode"] == "light_reference"
    jj_boards = [b for b in meta["boards"] if b["platform"] == "jjwxc"]
    assert jj_boards and all(b["mode"] == "light_reference" for b in jj_boards)
    assert all(b["rows"] <= 8 for b in jj_boards)
    # 近两年过滤：每榜扫描 30 本，只留排名 1-3 的新书
    assert all(b["scanned"] == 30 and b["rows"] == 3 for b in jj_boards)
    assert all(b["recent_filter"]["dropped_old"] == 27 and b["recent_filter"]["dropped_unknown"] == 0 for b in jj_boards)
    # 轻量参考不进竞品摘要、不看趋势
    assert all("晋江文学城" not in line for line in meta["board_digest_lines"])
    assert all("晋江" not in t.get("label", "") for t in meta["trends"])
    # 独立轻量参考：合并去重后只剩近两年新书
    light = meta["jjwxc_light_reference"]
    assert light and light["mode"] == "light_reference"
    rows = light["rows"]
    assert len(rows) == 3
    assert {r["book_id"] for r in rows} == {"jjwxc_1", "jjwxc_2", "jjwxc_3"}
    assert all(r["publish_date"] == "2026-06-01" for r in rows)
    flt = light["filter"]
    assert flt["applied"] is True and flt["scanned"] == 60 and flt["kept"] == 6
    assert flt["dropped_old"] == 54 and flt["dropped_unknown"] == 0
    md = male_pack["markdown"]
    assert "晋江轻量参考" in md and "只借感情线" in md
    assert "近两年在榜新书" in md and "发表 2026-06-01" in md
    # 女频：完整抓取（两榜各 30 行都参与），不出现轻量参考
    female_pack = await build_market_cognition(
        story_length="long", channel="female", category="言情", genres=["言情"],
        tags=["言情"], include_chapters=False, include_trends=True,
    )
    fmeta = female_pack["meta"]
    assert fmeta["jjwxc_mode"] == "full"
    fj = [b for b in fmeta["boards"] if b["platform"] == "jjwxc"]
    assert fj and all(b["mode"] == "full" and b["rows"] == 30 for b in fj)
    assert fmeta["jjwxc_light_reference"] is None
    assert any("晋江文学城" in line for line in fmeta["board_digest_lines"])
    assert "晋江轻量参考" not in female_pack["markdown"]
    # 短篇：不读晋江
    short_pack = await build_market_cognition(
        story_length="short", category="悬疑", include_chapters=False, include_trends=False,
    )
    assert short_pack["meta"]["jjwxc_mode"] == "none"
    assert short_pack["meta"]["jjwxc_light_reference"] is None


@pytest.mark.asyncio
async def test_jjwxc_light_reference_degrades_when_publish_date_unavailable(fake_crawler_db, monkeypatch):
    from app.services import wangwen_cognition as wc

    monkeypatch.setattr(wc, "_load_jjwxc_publish_dates", lambda: ({}, "晋江发表时间抓取失败"))
    pack = await build_market_cognition(
        story_length="long", channel="male", category="都市", include_chapters=False, include_trends=False,
    )
    meta = pack["meta"]
    light = meta["jjwxc_light_reference"]
    assert light is not None and light["filter"]["applied"] is False
    # 降级：仍按榜单头部取样（每榜 ≤8 本、合计 ≤12 本），不阻断其他榜单
    assert 0 < len(light["rows"]) <= 12
    assert all(r["publish_date"] == "" for r in light["rows"])
    assert any("近两年过滤未生效" in w for w in meta["warnings"])
    assert "近两年过滤未生效" in pack["markdown"]


def test_jjwxc_rank_parser_extracts_publish_date():
    from app.services.ranking_sources.jjwxc import _parse_rank_html

    row = (
        '<tr><td>1</td><td>作者甲</td>'
        '<td><a href="onebook.php?novelid=123456" title="测试书">测试书</a></td>'
        '<td>原创-言情-近代现代-爱情</td><td>连载</td><td>123,456</td><td>9,876,543</td>'
        '<td>2025-07-24 00:00:00</td></tr>'
    )
    html = "<table>" + row * 10 + "</table>"
    books = _parse_rank_html(html)
    assert books and books[0]["book_id"] == "jjwxc_123456"
    assert books[0]["publish_date"] == "2025-07-24"


def test_market_cognition_endpoint_shape(fake_crawler_db):
    res = asyncio.run(get_market_cognition(MarketCognitionRequest(
        story_length="short", category="悬疑", include_chapters=False,
    )))
    assert res["code"] == 0
    data = res["data"]
    assert isinstance(data["markdown"], str) and len(data["markdown"]) > 200
    assert "themes" in data["market_reference"]


# ---------- AI 发散 META 解析 ----------

META_SAMPLE = """===META_START===
【市场分析参考】
题材：都市高武、玄幻脑洞
脑洞：
1. 规则漏洞变成可验证的日常执法道具
2. 低武主角靠信息差反杀
点子方向：
- 武考场景的规则系反杀

【思考过的脑洞清单】
1. 规则系公务员执法：留着
2. 高武卧底食堂：淘汰——没有可复用循环

【选中最合适的脑洞】
选规则系执法：冲突能落到具体人账上。

【脑洞完整概括（20项）】
1. 书名：《我在高武世界当规则执法员》
2. 一句话高概念：现场判罚的执行官
3. 频道与分类标签：男频/都市高武
4. 目标读者与情绪代偿：憋屈打工人
5. 核心卖点：规则可视化
6. 200字简介：...
7. 世界观：高武+执法司
8. 金手指：违规记录簿
9. 主角：林澈
10. 核心反差：最弱文职审判最强
11. 核心对手：武协副会长
12. 关键配角关系：师父/线人
13. 开篇危机：被诬陷
14. 黄金前三章节奏：第1章抓人
15. 剧情循环框架：接案→查证→开罚单→升级
16. 爽点机制与频率：每章一次小执法
17. 长线期待：执法司改革
18. 成长体系：职级
19. 中后期高潮与地图：全省督察
20. 商业评估：适合AI漫剧
===META_END===
===PITCH_START===
书名：我在高武世界当规则执法员
===PITCH_END===
"""


def test_extract_ideation_meta_parses_all_sections():
    meta = _extract_ideation_meta(META_SAMPLE)
    assert meta is not None
    assert len(meta["themes"]) >= 2
    assert len(meta["brainholes"]) == 2
    assert len(meta["idea_directions"]) == 1
    assert len(meta["ideas_considered"]) == 2
    assert "规则系执法" in meta["chosen_idea"]
    assert meta["summary_item_count"] == 20
    assert meta["brainhole_summary"][0]["field"] == "书名"
    assert meta["brainhole_summary"][-1]["field"] == "商业评估"


def test_extract_ideation_meta_returns_none_for_plain_output():
    assert _extract_ideation_meta("普通回答，没有 META 块") is None


def test_market_extras_falls_back_to_data_side():
    ctx = {"market_reference": {"themes": ["数据侧题材"], "brainholes": ["数据侧脑洞"], "idea_directions": ["数据侧方向"]},
           "market_cognition": {"story_length": "long"}}
    ex = _market_extras(ctx)
    assert ex["market_analysis"]["source"] == "database"
    assert ex["market_analysis"]["themes"] == ["数据侧题材"]
    ex2 = _market_extras(ctx, _extract_ideation_meta(META_SAMPLE))
    assert ex2["market_analysis"]["source"] == "model+database"
    assert ex2["summary_item_count"] == 20


# ---------- 熔炼确定性护栏 ----------

def test_ngram_overlap_and_title_similarity():
    assert _ngram_overlap("违规记录簿触发条件观察三十秒现场判罚", "违规记录簿触发条件观察三十秒现场判罚其他", 6) == 1.0
    assert _ngram_overlap("完全无关的一段文字内容", "另一段毫不相干的描述", 6) < 0.2
    assert _title_bigram_sim("《我在高武世界当规则执法员》", "我在高武世界当规则执法员") == 1.0
    assert _title_bigram_sim("规则执法员", "星际种田指南") < 0.2


def test_input_homogeneity_flags_high_overlap():
    same = "都市高武规则执法裁判文书违规记录簿触发条件观察三十秒现场判罚"
    res = _input_homogeneity([
        {"source_work_title": "书A", "content": same},
        {"source_work_title": "书B", "content": same + "另一点"},
    ])
    assert res["level"] == "high" and "同质" in res["warning"]
    diff = _input_homogeneity([
        {"source_work_title": "书A", "content": "都市高武规则执法裁判文书违规记录簿"},
        {"source_work_title": "书B", "content": "星际种田 女性向 宅斗 经营 美食 慢热 日常"},
    ])
    assert diff["level"] in ("low", "medium")


def test_detect_decision_conflicts():
    conflicts = _detect_decision_conflicts([
        {"topic": "系统", "verdict": "reject", "chosen": "不要系统"},
        {"topic": "金手指", "verdict": "adopt", "chosen": "给主角系统面板"},
    ])
    assert conflicts and "系统" in conflicts[0]
    assert _detect_decision_conflicts([{"topic": "金手指", "verdict": "adopt", "chosen": "违规记录簿"}]) == []


def test_deterministic_originality_and_structure_score():
    assets = [{"source_work_title": "书A", "content": "都市高武规则执法裁判文书违规记录簿触发条件观察三十秒现场判罚"}]
    bp = "《我在高武世界当规则执法员》\n" + "都市高武规则执法裁判文书违规记录簿触发条件观察三十秒现场判罚" * 2
    det = _deterministic_originality(bp, assets, [])
    assert det["source_ngram_overlap"] > 0.5
    assert det["risk_level"] in ("medium", "high")
    assert 0 <= det["deterministic_score"] <= 100

    cand = {
        "title": "我在高武世界当规则执法员", "tagline": "规则执法",
        "genre_tags": ["男配"], "core_hook": "违规记录簿：触发条件观察三十秒，代价是自身同步受损。" * 3,
        "fusion_rationale": "把规则执法与职场晋升嫁接，冲突落到具体人账上。" * 2,
        "opening_10_chapters_preview": "第1-3章：主角被诬陷后当众开罚单；第4-10章：武协反扑。" * 2,
    }
    sc, notes = _structure_score_candidate(cand, assets, [])
    assert 60 <= sc <= 99
    short_cand = {"title": "随便", "tagline": "", "genre_tags": [], "core_hook": "短", "fusion_rationale": "", "opening_10_chapters_preview": ""}
    sc2, notes2 = _structure_score_candidate(short_cand, assets, [])
    assert sc2 < sc and notes2
