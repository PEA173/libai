# -*- coding: utf-8 -*-
"""Aris 引导卡：pending→complete/skip 不再问，存量已填不打扰。"""
from app.core import author_profile as ap


def test_guide_pending_then_complete(tmp_path):
    db = tmp_path / "t.db"
    assert ap.get_profile(db_path=db)["guide"]["status"] == "pending"
    p = ap.complete_guide(
        {"genres": ["玄幻"], "target_platforms": ["番茄"], "pen_name": "阿白",
         "taboos": ["不该收"]}, db_path=db)
    assert p["guide"]["status"] == "done"
    assert p["fields"]["genres"] == ["玄幻"]
    assert p["fields"]["pen_name"] == "阿白"
    assert p["fields"]["taboos"] == []
    assert p["field_meta"]["pen_name"]["manual_locked"] is True
    assert "_guide" not in p["field_meta"]


def test_guide_skip_and_partial(tmp_path):
    db = tmp_path / "t.db"
    p = ap.skip_guide(db_path=db)
    assert p["guide"]["status"] == "skipped"
    assert ap.get_profile(db_path=db)["guide"]["status"] == "skipped"

    db2 = tmp_path / "t2.db"
    p2 = ap.complete_guide({"pen_name": "阿白"}, db_path=db2)
    assert p2["guide"]["status"] == "done"
    assert set(p2["guide"]["skipped_fields"]) == {"genres", "target_platforms"}


def test_existing_user_not_nagged(tmp_path):
    db = tmp_path / "t.db"
    ap.update_profile({"pen_name": "老作者"}, db_path=db)
    assert ap.get_profile(db_path=db)["guide"]["status"] == "done"
