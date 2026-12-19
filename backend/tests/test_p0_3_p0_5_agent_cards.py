"""P0-3/P0-5 卡片协议：建卡钳制、幂等、过期、结果回写。临时库。"""
import pytest

from app.core import agent_cards


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "cards.db")


def test_choice_card_option_clamp(db):
    assert agent_cards.create_card("s1", "choice", {"options": ["a", "b", "c"]}, db_path=db) is None
    card = agent_cards.create_card("s1", "choice", {"options": ["写入设定表", "先出细纲"]}, db_path=db)
    assert card["status"] == "pending" and card["type"] == "choice"


def test_act_idempotent_and_resolved_once(db):
    card = agent_cards.create_card("s1", "confirm", {"tool": "write_file"}, db_path=db)
    first = agent_cards.act_on_card(card["card_id"], "approve", idempotency_key="k1", db_path=db)
    assert first["ok"] and first["card"]["status"] == "resolved"
    again = agent_cards.act_on_card(card["card_id"], "approve", idempotency_key="k1", db_path=db)
    assert again["ok"] and again.get("deduplicated") is True
    other = agent_cards.act_on_card(card["card_id"], "approve", idempotency_key="k2", db_path=db)
    assert not other["ok"]


def test_expired_card_action_gets_clear_error(db):
    card = agent_cards.create_card("s1", "confirm", {}, ttl_seconds=30, db_path=db)
    # 手工把过期时间拨到过去，模拟重启后过期
    import sqlite3
    conn = sqlite3.connect(db)
    conn.execute("UPDATE agent_cards SET expires_at = '2000-01-01T00:00:00+00:00'")
    conn.commit(); conn.close()
    out = agent_cards.act_on_card(card["card_id"], "approve", db_path=db)
    assert not out["ok"] and "过期" in out["error"]
    assert agent_cards.list_cards("s1", db_path=db)[0]["status"] == "expired"


def test_resolve_by_payload_match_writes_result(db):
    card = agent_cards.create_card(
        "s1", "confirm", {"tool": "write_file", "ticket_id": "t-9"}, db_path=db)
    resolved = agent_cards.resolve_by_payload_match(
        "s1", "confirm", "ticket_id", "t-9",
        {"approved": True, "executed": True, "verify": "ok"}, db_path=db)
    assert resolved["card_id"] == card["card_id"]
    assert resolved["result"]["executed"] is True
    assert agent_cards.resolve_by_payload_match(
        "s1", "confirm", "ticket_id", "nope", {}, db_path=db) is None


def test_list_cards_restores_after_restart(db):
    agent_cards.create_card("s1", "progress", {"label": "拆书中"}, db_path=db)
    agent_cards.create_card("s1", "result", {"label": "拆书结论"}, db_path=db)
    cards = agent_cards.list_cards("s1", db_path=db)
    assert [c["type"] for c in cards] == ["progress", "result"]
