"""红果信号源单测：作品榜扩展 / 快照 diff / 筛选 / 灵感篮 / 相似度 / 未登录诚实。"""
import pytest

from app.services.ranking_sources import hongguo, hongguo_signal


def _item(book_id, title, heat=1000, rank=1, **kw):
    base = {
        "book_id": book_id, "title": title, "heat": heat, "rank": rank,
        "genre_type": 2, "genre_label": "漫剧", "category": "都市",
        "tags": ["逆袭"], "description": "", "cover_url": "", "producer": "",
        "original_book_name": "", "original_book_id": "", "episode_count": 0,
        "online_date": "", "audience_gender": "unknown", "rating": 0.0,
    }
    base.update(kw)
    return base


# ------------------------------------------------ 作品榜 genre_type + 字段提取

def test_work_ranking_genre_param_and_extraction(monkeypatch):
    captured = {}

    def fake_request(path, params, cookie=None):
        captured.update(params)
        return {"code": 0, "data": {"items": [
            {
                "series_id": "s1", "series_name": "重生后我成了首富",
                "book_name": "重生之都市首富", "genre_type": 2,
                "episode_count": 60, "online_date": "2026-12-01 10:00:00",
                "audience_gender": "男频", "hot_value": 123456,
                "tags": ["重生", "逆袭"], "abstract": "简介",
            },
            {
                "series_id": "s2", "series_name": "无原著的剧",
                "book_name": "无原著的剧", "genre_type": 2, "hot_value": 10,
            },
        ]}}

    monkeypatch.setattr(hongguo, "_request_json", fake_request)
    books = hongguo.fetch_work_ranking(1, 1, genre_type=2, board_name="漫剧热播")
    assert captured["genre_type"] == 2
    assert captured["rank_channel"] == 1 and captured["rank_type"] == 1
    b1, b2 = books
    assert b1["original_book_name"] == "重生之都市首富"
    assert b1["episode_count"] == 60
    assert b1["online_date"] == "2026-12-01"
    assert b1["audience_gender"] == "male"
    assert b1["genre_type"] == 2
    # 取不到不编：book_name==剧名不认定为原著，性别 unknown
    assert b2["original_book_name"] == ""
    assert b2["episode_count"] == 0 and b2["online_date"] == ""
    assert b2["audience_gender"] == "unknown"


def test_audience_gender_ratio_and_unknown():
    assert hongguo._extract_audience_gender({"male_rate": 0.8, "female_rate": 0.2}) == "male"
    assert hongguo._extract_audience_gender({"male_rate": 50, "female_rate": 50}) == "unknown"
    assert hongguo._extract_audience_gender({}) == "unknown"


# ------------------------------------------------ diff / baseline

def test_diff_new_and_growth():
    prev = [_item("a", "甲", heat=1000, rank=3), _item("b", "乙", heat=500, rank=1)]
    cur = [_item("a", "甲", heat=1500, rank=1), _item("c", "丙", heat=800, rank=2)]
    out = {it["book_id"]: it for it in hongguo_signal.compute_diff(cur, prev)}
    assert out["a"]["is_new"] is False
    assert out["a"]["heat_delta"] == 500
    assert out["a"]["heat_growth_pct"] == 50.0
    assert out["a"]["rank_delta"] == 2  # 3 -> 1 上升
    assert out["c"]["is_new"] is True
    assert out["c"]["heat_delta"] is None


def test_diff_baseline_no_previous():
    out = hongguo_signal.compute_diff([_item("a", "甲")], None)
    assert out[0]["is_new"] is None
    assert out[0]["heat_growth_pct"] is None


def test_snapshot_roundtrip_and_board_baseline(tmp_path):
    db = tmp_path / "crawler.db"
    hongguo_signal.save_snapshot(
        "manju_hot", [_item("a", "甲", heat=100, rank=1)],
        snapshot_date="2026-12-18", db_path=db)
    board = hongguo_signal.get_board("manju_hot", db_path=db)
    assert board["baseline"] is True and board["prev_date"] is None
    assert "baseline" in board["note"]
    hongguo_signal.save_snapshot(
        "manju_hot",
        [_item("a", "甲", heat=200, rank=1), _item("b", "乙", heat=50, rank=2)],
        snapshot_date="2026-12-19", db_path=db)
    board = hongguo_signal.get_board("manju_hot", only_new=True, db_path=db)
    assert board["baseline"] is False and board["prev_date"] == "2026-12-18"
    assert [it["book_id"] for it in board["items"]] == ["b"]


# ------------------------------------------------ 筛选

def test_filters_gender_heat_q_tag_sort():
    items = [
        _item("a", "都市逆袭记", heat=900, rank=2, audience_gender="male",
              tags=["逆袭", "都市"], original_book_name="都市之王"),
        _item("b", "豪门甜宠", heat=2000, rank=1, audience_gender="female",
              tags=["甜宠"]),
        _item("c", "未知受众剧", heat=3000, rank=3, audience_gender="unknown",
              tags=["逆袭"]),
    ]
    for it in items:
        it.update({"is_new": False, "heat_growth_pct": None})
    items[0]["heat_growth_pct"] = 80.0
    items[1]["heat_growth_pct"] = 10.0

    male = hongguo_signal.apply_filters(items, gender="male")
    assert [i["book_id"] for i in male] == ["a"]  # unknown 不混入
    assert [i["book_id"] for i in hongguo_signal.apply_filters(items, min_heat=1500, sort="heat")] == ["c", "b"]
    assert [i["book_id"] for i in hongguo_signal.apply_filters(items, q="都市之王")] == ["a"]  # 搜原著
    assert [i["book_id"] for i in hongguo_signal.apply_filters(items, q="甜宠")] == ["b"]  # 搜标签
    assert {i["book_id"] for i in hongguo_signal.apply_filters(items, tag="逆袭")} == {"a", "c"}
    growth = hongguo_signal.apply_filters(items, sort="growth")
    assert growth[0]["book_id"] == "a" and growth[-1]["book_id"] == "c"  # None 最后


# ------------------------------------------------ 未登录诚实

def test_sync_auth_required_no_fake_data(tmp_path):
    def raising_fetcher(*a, **kw):
        raise hongguo.HongguoAuthRequiredError("请先配置 Cookie")

    db = tmp_path / "crawler.db"
    result = hongguo_signal.sync_board("manju_hot", fetcher=raising_fetcher, db_path=db)
    assert result["status"] == "auth_required" and result["count"] == 0
    assert hongguo_signal.snapshot_dates("manju_hot", db_path=db) == []  # 不落空快照
    all_result = hongguo_signal.sync_all(fetcher=raising_fetcher, db_path=db)
    assert all_result["status"] == "auth_required"


def test_sync_ok_maps_board_params(tmp_path):
    seen = {}

    def fetcher(rank_channel, rank_type, genre_type=0, board_name=""):
        seen.update(channel=rank_channel, type=rank_type, genre=genre_type)
        return [{"book_id": "hongguo_work_1", "name": "漫剧甲", "rank": 1,
                 "heat": 999, "genre_type": genre_type, "tags": ["逆袭"],
                 "original_book_name": "原著甲", "episode_count": 40,
                 "audience_gender": "male"}]

    db = tmp_path / "crawler.db"
    result = hongguo_signal.sync_board(
        "manju_hot", fetcher=fetcher, snapshot_date="2026-12-19", db_path=db)
    assert result["status"] == "ok" and result["count"] == 1
    assert seen == {"channel": 1, "type": 1, "genre": 2}
    board = hongguo_signal.get_board("manju_hot", db_path=db)
    assert board["items"][0]["original_book_name"] == "原著甲"


def test_boards_mapping_honest_names():
    boards = hongguo_signal.SIGNAL_BOARDS
    assert set(boards) == {"manju_hot", "ai_hot", "real_hot", "hg_all_hot", "dy_hot"}
    assert boards["ai_hot"]["genre_type"] == 3
    assert boards["real_hot"]["genre_type"] == 1
    assert boards["dy_hot"]["rank_channel"] == 2
    for cfg in boards.values():
        assert "新剧" not in cfg["name"]  # 热播口径不冒充新剧榜


# ------------------------------------------------ 灵感篮 + 相似度

def test_basket_card_and_differentiation():
    items = [
        _item("a", "重生逆袭都市王", heat=5000, rank=1, tags=["重生", "逆袭"],
              episode_count=60, audience_gender="male", category="都市"),
        _item("b", "离婚后我暴富了", heat=3000, rank=2, tags=["逆袭", "打脸"],
              episode_count=40, audience_gender="male", category="都市"),
    ]
    result = hongguo_signal.build_basket(items, manga_pacing=True)
    card = result["card"]
    assert "逆袭" in card["motif"]
    assert card["target_reader"] == "男频读者"
    assert "50" in card["pacing"]  # 平均集数 (60+40)/2
    assert "漫改向" in card["pacing"]
    assert card["first_three_chapters_hook"]
    dims = {d["dimension"] for d in result["differentiation_checklist"]}
    assert {"世界观", "主角身份关系", "核心机制", "关键桥段"} <= dims
    assert all(d["hint"] for d in result["differentiation_checklist"])
    assert result["similarity_warning"] is False
    # 定位诚实：不宣称防查重/过签/流量
    blob = str(result)
    assert "防查重" not in blob and "双份流量" not in blob


def test_basket_requires_2_to_3():
    with pytest.raises(ValueError):
        hongguo_signal.build_basket([_item("a", "甲")])
    with pytest.raises(ValueError):
        hongguo_signal.build_basket([_item(str(i), f"剧{i}") for i in range(4)])


def test_similarity_warning_on_near_copy():
    source = _item("a", "重生逆袭都市王", description="重生逆袭都市王打脸豪门复仇爽文")
    copied_text = "重生逆袭都市王打脸豪门复仇爽文重生逆袭都市王"
    checks = hongguo_signal.similarity_check(copied_text, [source])
    assert checks[0]["overlap"] >= 0.30 and checks[0]["warning"] is True
    clean = hongguo_signal.similarity_check("田园种菜养鸡日常温馨治愈", [source])
    assert clean[0]["warning"] is False


# ------------------------------------------------ 路由顺序 / 开关

def test_routes_before_platform_catchall_and_enabled(monkeypatch):
    # 沙箱 no_proxy 含 [::1] 会让 httpx 在导入 crawler 时解析失败（存量环境问题）
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    from app.api import ranking

    assert ranking.HONGGUO_PLATFORM_ENABLED is True
    paths = [getattr(r, "path", "") for r in ranking.router.routes]
    signal_idx = paths.index("/ranking/hongguo-signal/boards")
    catchall_idx = paths.index("/ranking/{platform}")
    assert signal_idx < catchall_idx
    for p in ("/ranking/hongguo-signal/{board_key}",
              "/ranking/hongguo-signal/sync",
              "/ranking/hongguo-signal/basket"):
        assert p in paths and paths.index(p) < catchall_idx


def test_evidence_and_basket_card_adoption(tmp_path):
    """熔炼/对话同口径：证据块带来源+差异化，无数据明说，选题卡可落库采用。"""
    from app.services.ranking_sources import hongguo_signal as h
    db = tmp_path / "c.db"
    assert "无红果快照" in h.evidence_block(db_path=db)
    items = [
        {"book_id": "a", "title": "剧甲", "heat": 100, "rank": 1, "tags": ["逆袭"],
         "category": "都市", "episode_count": 60, "audience_gender": "male"},
        {"book_id": "b", "title": "剧乙", "heat": 200, "rank": 2, "tags": ["逆袭"],
         "category": "都市", "episode_count": 80, "audience_gender": "male"},
    ]
    h.save_snapshot("manju_hot", items, snapshot_date="2026-12-18", db_path=db)
    items2 = [dict(items[0], heat=300), dict(items[1], heat=210),
              {"book_id": "c", "title": "剧丙", "heat": 50, "rank": 3, "tags": ["逆袭"]}]
    h.save_snapshot("manju_hot", items2, snapshot_date="2026-12-19", db_path=db)
    ev = h.evidence_items(terms=["逆袭"], db_path=db)
    assert ev["has_data"] and ev["snapshot_date"] == "2026-12-19"
    assert any(i["is_new"] for i in ev["items"])
    card = h.build_basket(items)
    cid = h.save_basket_card(card, db_path=db)
    assert cid >= 1
    block = h.evidence_block(terms=["逆袭"], db_path=db)
    assert "红果信号/漫剧热播" in block and "差异化清单" in block
    assert "灵感篮选题卡" in block and "不宣称过签" in block
