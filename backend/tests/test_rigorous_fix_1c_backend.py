# -*- coding: utf-8 -*-
"""批1C 假成功止血后端回归（2026-12-19 全修）。

- 平台预设按作品落库、无 novel_id 拒绝、contracts 按 novel_id 真注入；
- 熔炼逐模块采用落 traceability、整体采用门禁判据、进入孵化幂等；
- 灵感「暂时不用」真暂缓（召回排除/可恢复）、素材角色三值落库；
- AI 质检解析失败 degraded 无结论（源码判据，端点需模型不直跑）。
"""
import asyncio
import sqlite3
from pathlib import Path

import pytest

from app.services import inspiration_box_service as insp
from app.services import platform_preset_service as preset_svc


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def preset_db(tmp_path, monkeypatch):
    db_path = tmp_path / "app.db"
    monkeypatch.setattr(preset_svc, "_preset_db_path", lambda: db_path)
    return db_path


def test_platform_preset_persists_per_novel(preset_db):
    applied = preset_svc.apply_platform_preset("novel-1", "qidian_master")
    assert applied["persisted"] is True and applied["novel_id"] == "novel-1"
    # 另一本书选别的预设不串书
    preset_svc.apply_platform_preset("novel-2", "fanqie_burst")
    assert preset_svc.get_active_platform_preset("novel-1")["presetId"] == "qidian_master"
    assert preset_svc.get_active_platform_preset("novel-2")["presetId"] == "fanqie_burst"
    assert preset_svc.get_active_platform_preset("novel-3") is None
    frag = preset_svc.platform_preset_prompt_fragment("novel-1")
    assert "起点平台写作准则" in frag and "开篇准则" in frag


def test_platform_preset_without_novel_rejected(preset_db):
    with pytest.raises(ValueError):
        preset_svc.apply_platform_preset("", "fanqie_burst")
    assert preset_svc.apply_platform_preset("novel-1", "不存在") is None


def test_contracts_injects_preset_for_novel(preset_db, monkeypatch):
    preset_svc.apply_platform_preset("novel-9", "feilu_crush")
    from app.core import contracts
    block, manifest = contracts.load_contracts("novel", novel_id="novel-9")
    assert "飞卢平台写作准则" in block
    assert any(m["file"] == "platform-preset(novel)" for m in manifest)
    block2, _ = contracts.load_contracts("novel", novel_id="novel-other")
    assert "飞卢平台写作准则" not in block2


def test_fusion_confirmed_modules_gate():
    from app.services import fusion_workspace_service as fsvc
    bp = {"positioning": "定位", "worldview": "世界",
          "traceability": {"confirmed_modules": ["positioning", "bogus"]}}
    assert fsvc.confirmed_modules_of(bp) == ["positioning"]
    assert fsvc.unconfirmed_modules(bp) == ["worldview"]
    bp["traceability"]["confirmed_modules"] = ["positioning", "worldview"]
    assert fsvc.unconfirmed_modules(bp) == []


@pytest.fixture()
def box(tmp_path, monkeypatch):
    db_path = tmp_path / "app.db"
    monkeypatch.setattr(insp, "DATABASE_PATH", db_path)
    monkeypatch.setattr(insp, "_SCHEMA_READY_FOR", None)
    return db_path


def test_inspiration_ignore_snoozes_and_restore(box):
    oid = run(insp.create_inspiration("暂缓我", run_interpret=False))["id"]
    res = run(insp.add_feedback(oid, "ignore"))
    assert res["snoozed_until"]  # 真落暂缓到期，不再只是记一条反馈
    assert res["feedback_weight"] == 1.0  # 权重保留（与不相关降权区分）
    items = run(insp.list_inspirations())["items"]
    assert items and items[0]["snoozed_until"] == res["snoozed_until"]
    # 静默召回候选排除未到期暂缓；主动搜索仍可找到
    silent = run(insp._collect_candidates("暂缓我"))
    assert all(c["id"] != oid for c in silent)
    active = run(insp._collect_candidates("暂缓我", include_dormant=True))
    assert any(c["id"] == oid for c in active)
    res2 = run(insp.add_feedback(oid, "restore"))
    assert res2["snoozed_until"] == ""


def test_inspiration_material_role_persisted(box):
    oid = run(insp.create_inspiration("核心机制", run_interpret=False, usage="core"))["id"]
    items = run(insp.list_inspirations())["items"]
    row = next(i for i in items if i["id"] == oid)
    assert row["material_role"] == "core"
    assert row["usages"] == []  # 角色不是去向，不冒充已使用


def test_quality_check_parse_failure_is_degraded_not_failed():
    src = (Path(__file__).resolve().parents[1] / "app" / "api" / "incubate.py").read_text()
    seg = src[src.index('"/quality-check"'):]
    assert '"passed": None' in seg and '"degraded": True' in seg
    assert '"passed": False, "summary": raw' not in seg
