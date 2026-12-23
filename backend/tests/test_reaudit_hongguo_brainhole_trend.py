"""复排查回归：红果同步隔离/空快照/证据时效/篮子来源、脑洞检查、风向标缓存与打分防刷。"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app.services.ranking_sources import hongguo_signal as hs
from app.core.wangwen_checks import check_brainhole_framework
from app.services.creation_trend_service import score_title, _split_polished

def _it(i, h=100):
    return {"book_id": f"b{i}", "title": f"剧{i}", "rank": i, "heat": h,
            "tags": ["重生"], "audience_gender": "unknown"}

def test_empty_sync_does_not_wipe_snapshot(tmp_path):
    db = str(tmp_path / "c.db")
    hs.save_snapshot("manju_hot", [_it(1), _it(2)], "2026-12-19", db_path=db)
    r = hs.sync_board("manju_hot", fetcher=lambda *a, **k: [], db_path=db)
    assert r["status"] == "empty"
    assert hs.get_board("manju_hot", db_path=db)["total"] == 2

def test_sync_error_isolated_and_dup_deduped(tmp_path):
    db = str(tmp_path / "c.db")
    def boom(*a, **k): raise RuntimeError("upstream 500")
    assert hs.sync_board("manju_hot", fetcher=boom, db_path=db)["status"] == "error"
    assert hs.save_snapshot("manju_hot", [_it(1), _it(1)], "2026-12-19", db_path=db) == 1

def test_normalize_robust_and_growth_tiny_base():
    assert hs.normalize_item({"book_id": "x", "heat": "abc", "tags": "重生、逆袭"})["tags"] == ["重生", "逆袭"]
    assert hs.compute_diff([_it(1, 100)], [_it(1, 1)])[0]["heat_growth_pct"] is None

def test_evidence_stale_label_and_dedupe(tmp_path):
    db = str(tmp_path / "c.db")
    hs.save_snapshot("manju_hot", [_it(1)], "2026-11-01", db_path=db)
    hs.save_snapshot("manju_hot", [_it(1), _it(2)], "2026-11-02", db_path=db)
    hs.save_snapshot("hg_all_hot", [_it(2)], "2026-11-02", db_path=db)
    block = hs.evidence_block(db_path=db)
    assert "今日新上榜" not in block and "已过期" in block
    assert block.count("《剧2》") == 1

def test_basket_distinct_and_source_resolution(tmp_path):
    db = str(tmp_path / "c.db")
    hs.save_snapshot("manju_hot", [_it(1), _it(2)], "2026-12-19", db_path=db)
    try:
        hs.build_basket([_it(1), _it(1)]); assert False
    except ValueError: pass
    resolved = hs.resolve_basket_items([{"book_id": "b1", "heat": 999999}, {"book_id": "b2"}], db_path=db)
    assert resolved[0]["heat"] == 100  # 以快照为准，客户端热度不作数
    try:
        hs.resolve_basket_items([{"book_id": "fake"}, {"book_id": "b2"}], db_path=db); assert False
    except ValueError: pass
    cid = hs.save_basket_card({"card": {"motif": "m"}}, db_path=db)
    assert hs.delete_basket_card(cid, db_path=db) is True
    assert hs.list_basket_cards(db_path=db) == []

def test_brainhole_order_risk_and_outdated_window():
    full = ("脑洞核心元素拆解 适配赛道 题材四格 唯一平台分类 世界背景设定 故事基础设定 主角完整设定 姓名 身份 年龄 "
            "性格 核心动机 行动动力 缺陷 主角核心目标 开篇设计 金手指首秀悬念线 故事整体发展方向 单元剧 "
            "场景 冲突 行动 结局 差异化清单 风险与排雷 开篇钩：醒来被全宗追杀 中段追更点：每卷揭一层身世 结尾回收：回收开篇灭门真相承诺")
    assert check_brainhole_framework(full) == []
    rules = [i["rule"] for i in check_brainhole_framework(full.replace("风险与排雷", ""))]
    assert any("风险" in r for r in rules)
    # 改造二字远离套路不再放行
    far = full + " 退婚流开篇。" + "填充" * 200 + "改造"
    assert any("过时" in i["rule"] for i in check_brainhole_framework(far))

def test_title_anti_salad_and_split():
    assert score_title("全班宿舍门外站着我自己，我不当")["score"] < 80
    assert score_title("末世：全小区重生，我不当圣母了")["score"] == 100
    assert score_title("宿舍求生：我不当圣母了")["score"] == 74
    assert _split_polished(["12岁那年我重生了", "1. 宿舍全班破防"]) == ["12岁那年我重生了", "宿舍全班破防"]
