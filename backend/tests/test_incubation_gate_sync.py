"""孵化门禁/同步安全单测（2026-12-19 全套）：DELETE 鉴权、sync schema/体积、
CAS 冲突字段级合并、短篇前置、成稿入参门禁、旧端点 410。"""
import asyncio
import json

import pytest
from fastapi import HTTPException

from app.api import incubate as inc
from app.middleware.auth import require_destructive_auth


def _project(pid="ip_t1", title="标题A", protagonist="主角A", ts_title="2026-12-19T02:00:00Z"):
    return {
        "project_id": pid,
        "project_name": title,
        "status": "in_progress",
        "updated_at": "2026-12-19T02:00:00Z",
        "blueprint": {"story_length": "short", "category": "现言虐恋", "title": title,
                      "lead": "我" * 60, "core_genres": [], "key_tags": []},
        "stage_contents": {"characters": {"fields": {"protagonist": protagonist}}},
        "ai_content": {},
        "stage_progress": {},
        "_field_ts": {"blueprint\x1ftitle": ts_title},
        "_sync_rev": 0,
    }


def test_delete_route_requires_destructive_auth():
    for route in inc.router.routes:
        if getattr(route, "path", "") == "/incubate/sync/projects/{project_id}" and "DELETE" in route.methods:
            deps = [getattr(d, 'dependency', None) for d in route.dependencies]
            assert require_destructive_auth in deps
            return
    raise AssertionError("DELETE sync route not found")


def test_sync_schema_validation():
    inc._validate_sync_project(_project(), "ip_t1")
    with pytest.raises(HTTPException) as e:
        inc._validate_sync_project(_project(pid="other"), "ip_t1")
    assert e.value.status_code == 400
    bad = _project(); bad["blueprint"] = "nope"
    with pytest.raises(HTTPException):
        inc._validate_sync_project(bad, "ip_t1")
    bad = _project(); bad["status"] = "hacked"
    with pytest.raises(HTTPException):
        inc._validate_sync_project(bad, "ip_t1")
    bad = _project(); bad["blueprint"]["story_length"] = "medium"
    with pytest.raises(HTTPException):
        inc._validate_sync_project(bad, "ip_t1")
    bad = _project(); bad["blueprint"]["title"] = "x" * (2 * 1024 * 1024 + 1)
    with pytest.raises(HTTPException):
        inc._validate_sync_project(bad, "ip_t1")


def test_field_level_merge_no_overwrite():
    stored = _project(title="服务端标题", protagonist="服务端主角", ts_title="2026-12-19T03:00:00Z")
    incoming = _project(title="客户端旧标题", protagonist="客户端新主角", ts_title="2026-12-19T01:00:00Z")
    incoming["_field_ts"]["stage_contents\x1fcharacters\x1ffields\x1fprotagonist"] = "2026-12-19T04:00:00Z"
    stored["_field_ts"]["stage_contents\x1fcharacters\x1ffields\x1fprotagonist"] = "2026-12-19T01:00:00Z"
    merged = inc._merge_sync_projects(stored, incoming)
    assert merged["blueprint"]["title"] == "服务端标题"  # 同格取新
    assert merged["stage_contents"]["characters"]["fields"]["protagonist"] == "客户端新主角"  # 不同格不覆盖


def test_put_cas_conflict_merges(tmp_path, monkeypatch):
    monkeypatch.setattr(inc, "INCUBATION_SYNC_DB_PATH", tmp_path / "incubation.db")

    async def run():
        r1 = await inc.incubation_sync_put("ip_t1", inc.IncubationSyncPutBody(
            data=json.dumps(_project()), base_rev=0))
        assert r1["rev"] == 1
        # 过期 base_rev + 改了别的格子 → 字段级合并而非整包覆盖
        other = _project(title="标题A", protagonist="另一端主角")
        other["_field_ts"]["stage_contents\x1fcharacters\x1ffields\x1fprotagonist"] = "2026-12-19T05:00:00Z"
        r2 = await inc.incubation_sync_put("ip_t1", inc.IncubationSyncPutBody(
            data=json.dumps(other), base_rev=0))
        assert r2.get("conflict") is True
        merged = json.loads(r2["merged"])
        assert merged["stage_contents"]["characters"]["fields"]["protagonist"] == "另一端主角"
        # schema 坏数据 400；超体积 413
        with pytest.raises(HTTPException) as e:
            await inc.incubation_sync_put("ip_t1", inc.IncubationSyncPutBody(data='{"project_id":"x"}'))
        assert e.value.status_code == 400
        with pytest.raises(HTTPException) as e:
            await inc.incubation_sync_put("ip_t1", inc.IncubationSyncPutBody(data="x" * (17 * 1024 * 1024)))
        assert e.value.status_code == 413

    asyncio.run(run())


def test_short_stage_prereq_no_channel_no_goldfinger():
    ctx = inc.IncubateContext(
        blueprint={"story_length": "short", "category": "现言虐恋", "channel": "", "lead": "我" * 60},
        stage_contents={},
    )
    assert inc._stage_has_content(ctx, "category") is True
    assert inc._stage_has_content(ctx, "intro") is True


def test_short_draft_gate_and_old_endpoint_gone():
    async def run():
        with pytest.raises(HTTPException) as e:
            await inc.generate_short_draft(inc.GenerateShortDraftRequest(novel_id="n1", title="t", characters="c", outline="o"))
        assert e.value.status_code == 410
        # 成稿入参门禁：导语太短 → 400（不进模型）
        body = inc.ShortDraftWorkspaceRequest(
            title="标题", lead="太短", characters="人设", outline="大纲")
        with pytest.raises(HTTPException) as e:
            await inc.stream_workspace_short_draft(body, None)
        assert e.value.status_code == 400

    asyncio.run(run())
