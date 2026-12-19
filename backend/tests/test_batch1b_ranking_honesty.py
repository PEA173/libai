"""批1B 假成功止血（扫榜/拆书域）防回潮。"""
import asyncio
import pathlib

from app.services.topic_hotspot_radar import mine_novel_topic_gaps

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_topic_trend_not_fabricated():
    books = [
        {"title": f"书{i}", "author": "甲", "rank": i + 1, "category": "都市",
         "tags": ["重生"], "readCount": 50000 - i * 1000}
        for i in range(10)
    ]
    data = mine_novel_topic_gaps(books)
    assert data["topics"], "应聚类出题材"
    for t in data["topics"]:
        assert t["trend"] == [], "无历史快照不许公式构造趋势线"


def test_general_hotspot_declares_not_web_verified():
    src = (ROOT / "backend/app/services/topic_hotspot_radar.py").read_text(encoding="utf-8")
    assert "未联网核实" in src
    assert '"web_verified": False' in src
    # 模型编的 trend 不再进结果
    assert "raw_trend" not in src


def test_imitation_failure_no_template_success():
    src = (ROOT / "backend/app/api/ranking.py").read_text(encoding="utf-8")
    assert "绑定超级兑换商城" not in src
    assert "本地确定性启发式生成兜底" not in src
    assert "AI 仿写失败：模型未返回内容" in src


def test_platform_timestamps_unknown_not_now():
    src = (ROOT / "backend/app/api/ranking.py").read_text(encoding="utf-8")
    assert 'now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")' not in src


def test_multi_board_truncation_announced():
    src = (ROOT / "backend/app/services/multi_board_insight_service.py").read_text(encoding="utf-8")
    assert "dropped_boards" in src and "未纳入本次解读" in src
    assert "dropped_models" in src


def test_scheduler_per_platform_jobs():
    src = (ROOT / "backend/app/core/scheduler.py").read_text(encoding="utf-8")
    assert "AUTO_SYNC_PLATFORMS" in src
    assert "ranking_sync_job_{platform}" in src
    assert "_sync_external_platform_job" in src


def test_probe_respects_auto_sync_off(monkeypatch):
    from app.services import ranking_scheduler as rs

    class Cfg:
        is_auto_sync = False
        sync_frequency = "daily"

    async def fake_cfg(platform="fanqie"):
        return Cfg()

    monkeypatch.setattr(rs.RankingService, "get_sync_config", staticmethod(fake_cfg))
    out = asyncio.run(rs.ranking_scheduler.probe_and_sync("fanqie"))
    assert out["skipped"] is True
    assert "自动同步已关闭" in out["message"]
