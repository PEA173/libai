"""P1-4 策展记忆：superseded/expired 不召回、注入账本、删除生效。临时库。"""
import time

import pytest

from app.core import curated_memory as cm


@pytest.fixture()
def db(tmp_path):
    return str(tmp_path / "curated.db")


def test_new_fact_supersedes_old(db):
    cm.remember("主角名", "林晚", db_path=db)
    new_id = cm.remember("主角名", "林晚晴", db_path=db)
    active = cm.recall_active(db_path=db)
    assert len(active) == 1
    assert active[0]["id"] == new_id and active[0]["content"] == "林晚晴"
    all_entries = cm.list_entries(include_inactive=True, db_path=db)
    assert {e["status"] for e in all_entries} == {"active", "superseded"}


def test_expired_not_recalled(db):
    cm.remember("临时偏好", "今天想看悬疑", expires_at=time.time() - 1, db_path=db)
    assert cm.recall_active(db_path=db) == []
    assert cm.list_entries(include_inactive=True, db_path=db)[0]["status"] == "expired"


def test_injection_block_carries_ids(db):
    entry_id = cm.remember("写作习惯", "先列细纲再写正文", db_path=db)
    block = cm.build_injection_block(cm.recall_active(db_path=db))
    assert entry_id in block and "先列细纲" in block
    assert cm.build_injection_block([]) == ""


def test_delete_entry(db):
    entry_id = cm.remember("可删", "x", db_path=db)
    assert cm.delete_entry(entry_id, db_path=db) is True
    assert cm.recall_active(db_path=db) == []
    assert cm.delete_entry(entry_id, db_path=db) is False
