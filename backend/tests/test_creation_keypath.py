"""
关键路径贯通验收测试 (回应 PARTIAL 审查):

E2E-KEY: CreationDraft -> Source -> Revision -> SourceSet -> Snapshot
         -> Incubation -> Finalize -> Manifest -> Novel
         -> Outline -> 第一卷 -> 前三章 Plan (全部真实落库行, 非 UI 假象)

NEG-CAS: confirm_cas stale-view / head-moved 必须失败且不污染状态;
         double finalize 只有一个赢家.
NEG-FRESH: FOLLOW_CURRENT 变 STALE / PINNED 不漂移 /
           REFERENCE_ONLY 不触发 / RECOMPUTING 保护 / 不可解析保守 STALE.
NEG-IMMUT: 数据库触发器层面验证不可变 (直接 SQL 也改不动).
IDEM: 幂等键重复拒绝; formal ensure 重复不产生重复行.
API: creation 路由 contract (200/404/409) — 生产同款挂载路径.
MIG: 迁移幂等 (跑两次) + 触发器存在 + 中断后可恢复.

全部使用真实 service 代码 (monkeypatch 仅替换 DB 连接工厂),
断言全部针对数据库真实行.
"""
import json
import tempfile
from pathlib import Path

import aiosqlite
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.migration_creation_pipeline import migrate_creation_pipeline
from app.models.creation_pipeline import (
    Authorship,
    ConflictSeverity,
    IntegrationDecision,
    IntegrationSnapshot,
    Reference,
    DependencyType,
)
from app.services import creation_pipeline as svc


CORE_TABLES = [
    """CREATE TABLE IF NOT EXISTS novels (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT DEFAULT '',
        genre TEXT DEFAULT '', tags TEXT DEFAULT '[]', status TEXT DEFAULT 'draft',
        word_count INTEGER DEFAULT 0, author TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS outlines (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '', content TEXT DEFAULT '',
        chapter_range TEXT DEFAULT '', sort_order INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS chapters (
        id TEXT PRIMARY KEY, novel_id TEXT NOT NULL, title TEXT NOT NULL,
        content TEXT DEFAULT '', chapter_number INTEGER NOT NULL,
        word_count INTEGER DEFAULT 0, status TEXT DEFAULT 'draft',
        content_hash TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS characters (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT NOT NULL,
        name TEXT NOT NULL, alias TEXT DEFAULT '', description TEXT DEFAULT '',
        personality TEXT DEFAULT '', background TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS world_settings (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT NOT NULL,
        category TEXT DEFAULT 'general', name TEXT NOT NULL,
        description TEXT DEFAULT '', rules TEXT DEFAULT '[]',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS character_relationships (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT NOT NULL,
        source_character_id INTEGER NOT NULL, target_character_id INTEGER NOT NULL,
        relation_type TEXT NOT NULL DEFAULT '', affinity_score INTEGER DEFAULT 0,
        description TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS items (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT NOT NULL,
        name TEXT NOT NULL, icon TEXT DEFAULT '', category TEXT DEFAULT '装备',
        sub_category TEXT DEFAULT '', rarity TEXT DEFAULT '普通', effect TEXT DEFAULT '',
        acquisition TEXT DEFAULT '', status TEXT DEFAULT '未获取',
        owner_id TEXT DEFAULT '', location_id TEXT DEFAULT '',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS pf_volume_plans (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
        volume_no INTEGER, plan_json TEXT)""",
    """CREATE TABLE IF NOT EXISTS pf_chapter_plans (
        id INTEGER PRIMARY KEY AUTOINCREMENT, novel_id TEXT,
        volume_no INTEGER, chapter_no INTEGER, plan_json TEXT)""",
]


@pytest.fixture
async def keydb(tmp_path, monkeypatch):
    """Isolated DB file: core tables + pipeline migration, services patched."""
    db_path = str(tmp_path / "keypath.db")
    setup = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
    setup.row_factory = aiosqlite.Row
    await setup.execute("PRAGMA journal_mode=WAL;")
    await setup.execute("PRAGMA busy_timeout=30000;")
    for sql in CORE_TABLES:
        await setup.execute(sql)
    await setup.commit()
    await migrate_creation_pipeline(setup)
    await setup.commit()
    await setup.close()

    async def _factory(name: str = "app"):
        con = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
        con.row_factory = aiosqlite.Row
        await con.execute("PRAGMA busy_timeout=30000;")
        return con

    monkeypatch.setattr(svc, "get_standalone_db", _factory)

    async def _raw():
        con = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
        con.row_factory = aiosqlite.Row
        return con

    yield {"path": db_path, "raw": _raw}


async def _count(raw_factory, table, where="", params=()):
    con = await raw_factory()
    try:
        sql = f"SELECT COUNT(*) AS c FROM [{table}]" + (f" WHERE {where}" if where else "")
        cur = await con.execute(sql, params)
        return (await cur.fetchone())["c"]
    finally:
        await con.close()


async def _all(raw_factory, sql, params=()):
    con = await raw_factory()
    try:
        cur = await con.execute(sql, params)
        return [dict(r) for r in await cur.fetchall()]
    finally:
        await con.close()


# ============================================================
# FORMAL OUTLINE SEMANTICS (语义正确性, 非仅行数)
# ============================================================

_SEM_PAYLOAD = {
    "positioning": "SEM-定位",
    "selling": "SEM-卖点",
    "story_core": "SEM-故事核心",
    "conflict": "SEM-核心冲突",
    "mainline": "SEM-主线",
    "loop": "SEM-循环",
    "arc": "SEM-弧光",
    "synopsis": "SEM-总纲",
    "vol1": "SEM-卷纲",
    "ch1": "SEM-第一章梗概",
    "ch2": "SEM-第二章梗概",
    "ch3": "SEM-第三章梗概",
    "rhythm": "SEM-节奏",
}


class TestFormalOutlineSemantics:
    async def _sem_novel(self, keydb, tag):
        raw = keydb["raw"]
        nid = f"sem-{tag}"
        con = await raw()
        try:
            await con.execute("INSERT INTO novels (id, title) VALUES (?, ?)", (nid, tag))
            await con.commit()
        finally:
            await con.close()
        report = await svc.FormalOutlineService.ensure_formal_outline(nid, dict(_SEM_PAYLOAD))
        assert report["verified"] is True
        return nid

    async def test_thirteen_nodes_exact_semantics(self, keydb):
        raw = keydb["raw"]
        nid = await self._sem_novel(keydb, "exact")
        rows = await _all(
            raw, "SELECT chapter_range, title, sort_order, content FROM outlines "
                 "WHERE novel_id=? AND chapter_range LIKE 'formal:%'", (nid,))
        assert len(rows) == 13, [r["chapter_range"] for r in rows]
        by_key = {r["chapter_range"][len("formal:"):]: r for r in rows}
        expected = {n["key"]: n for n in svc.FormalOutlineService.FORMAL_NODES}
        assert set(by_key) == set(expected)  # 恰为 13 个预期语义节点, 不多不少
        for key, node in expected.items():
            r = by_key[key]
            assert r["title"] == node["title"], key
            assert r["sort_order"] == node["order"], key
            assert r["content"] == _SEM_PAYLOAD[key], key  # 内容语义正确, 非占位
        assert len({r["chapter_range"] for r in rows}) == 13  # 无重复 marker

    async def test_edit_keeps_identity_and_ensure_preserves_edit(self, keydb):
        raw = keydb["raw"]
        nid = await self._sem_novel(keydb, "edit")
        before = await _one(
            raw, "SELECT id, chapter_range FROM outlines WHERE novel_id=? "
                 "AND chapter_range='formal:conflict'", (nid,))
        con = await raw()
        try:
            await con.execute("UPDATE outlines SET content=? WHERE id=?",
                              ("用户改写后的冲突", before["id"]))
            await con.commit()
        finally:
            await con.close()
        after = await _one(raw, "SELECT id, chapter_range, content FROM outlines WHERE id=?",
                           (before["id"],))
        assert after["id"] == before["id"]  # 同一 Node
        assert after["chapter_range"] == "formal:conflict"
        assert after["content"] == "用户改写后的冲突"
        # 重跑 ensure: 不复制、不覆盖用户编辑
        await svc.FormalOutlineService.ensure_formal_outline(nid, dict(_SEM_PAYLOAD))
        kept = await _one(raw, "SELECT content FROM outlines WHERE id=?", (before["id"],))
        assert kept["content"] == "用户改写后的冲突"
        assert await _count(raw, "outlines", "novel_id=? AND chapter_range LIKE 'formal:%'",
                            (nid,)) == 13

    async def test_chapter_rename_keeps_identity(self, keydb):
        raw = keydb["raw"]
        nid = await self._sem_novel(keydb, "rename")
        ch = await _one(raw, "SELECT id FROM chapters WHERE id=?", (f"{nid}_ch1",))
        assert ch is not None
        con = await raw()
        try:
            await con.execute("UPDATE chapters SET title=? WHERE id=?",
                              ("初入末世", f"{nid}_ch1"))
            await con.commit()
        finally:
            await con.close()
        renamed = await _one(raw, "SELECT id, title, chapter_number FROM chapters WHERE id=?",
                             (f"{nid}_ch1",))
        assert renamed["id"] == f"{nid}_ch1"  # 标题变, 身份不变
        assert renamed["title"] == "初入末世"
        assert int(renamed["chapter_number"]) == 1
        report = await svc.FormalOutlineService.ensure_formal_outline(nid, dict(_SEM_PAYLOAD))
        assert report["verified"] is True


# ============================================================
# CHAPTER PLAN SEMANTICS + FRESHNESS RECOVERY
# ============================================================

class TestChapterPlanSemantics:
    async def _plan_novel(self, keydb, tag):
        raw = keydb["raw"]
        nid = f"plan-{tag}"
        con = await raw()
        try:
            await con.execute("INSERT INTO novels (id, title) VALUES (?, ?)", (nid, tag))
            await con.commit()
        finally:
            await con.close()
        report = await svc.FormalOutlineService.ensure_formal_outline(nid, dict(_SEM_PAYLOAD))
        assert report["verified"] is True
        return nid

    async def test_plan_chapter_linkage_exact(self, keydb):
        raw = keydb["raw"]
        nid = await self._plan_novel(keydb, "link")
        plans = await _all(
            raw, "SELECT chapter_no, chapter_id, volume_no FROM pf_chapter_plans "
                 "WHERE novel_id=? ORDER BY chapter_no ASC", (nid,))
        assert [p["chapter_no"] for p in plans] == [1, 2, 3]
        for p in plans:
            n = p["chapter_no"]
            assert p["volume_no"] == 1
            assert p["chapter_id"] == f"{nid}_ch{n}", f"plan{n} 串章"
            ch = await _one(raw, "SELECT id, chapter_number FROM chapters WHERE id=?",
                            (p["chapter_id"],))
            assert ch is not None and int(ch["chapter_number"]) == n
        await svc.FormalOutlineService.ensure_formal_outline(nid, dict(_SEM_PAYLOAD))
        assert await _count(raw, "pf_chapter_plans", "novel_id=?", (nid,)) == 3  # 无第二套

    async def test_baseline_fresh_stale_recovered(self, keydb):
        raw = keydb["raw"]
        nid = await self._plan_novel(keydb, "fresh")
        con = await raw()
        try:
            rep = await svc.FormalOutlineService.check_plan_freshness_on_db(con, nid)
        finally:
            await con.close()
        assert rep["summary"] == "FRESH"
        assert all(p["status"] == "FRESH" for p in rep["plans"])
        # 上游人物新增 -> STALE, 且 drifted 精确定位到 character 维度
        con = await raw()
        try:
            await con.execute("INSERT INTO characters (novel_id, name) VALUES (?, ?)",
                              (nid, "顾明"))
            await con.commit()
            rep2 = await svc.FormalOutlineService.check_plan_freshness_on_db(con, nid)
        finally:
            await con.close()
        assert rep2["summary"] == "STALE"
        assert len(rep2["plans"]) == 3
        for p in rep2["plans"]:
            assert p["status"] == "STALE"
            assert p["drifted"] == ["character"], p
        # 重新基线 -> FRESH (STALE 可恢复)
        con = await raw()
        try:
            n = await svc.FormalOutlineService.rebaseline_plans_on_db(con, nid, commit=True)
            assert n == 3
            rep3 = await svc.FormalOutlineService.check_plan_freshness_on_db(con, nid)
        finally:
            await con.close()
        assert rep3["summary"] == "FRESH"

    async def test_legacy_empty_baseline_is_unknown_never_fresh(self, keydb):
        raw = keydb["raw"]
        nid = await self._plan_novel(keydb, "legacy")
        con = await raw()
        try:
            await con.execute(
                "UPDATE pf_chapter_plans SET outline_fingerprint='' "
                "WHERE novel_id=? AND chapter_no=1", (nid,))
            await con.commit()
            rep = await svc.FormalOutlineService.check_plan_freshness_on_db(con, nid)
        finally:
            await con.close()
        by_no = {p["chapter_no"]: p for p in rep["plans"]}
        assert by_no[1]["status"] == "UNKNOWN"  # 保守, 不误报 FRESH
        assert by_no[2]["status"] == "FRESH"  # 未被污染


# ============================================================
# SNAPSHOT PROVENANCE (整链不可替换)
# ============================================================

class TestSnapshotProvenance:
    async def test_provenance_chain_unforgeable(self, keydb):
        from app.models.creation_pipeline import Source, SourceType, compute_hash
        raw = keydb["raw"]
        draft = await svc.CreationDraftService.create("u-prov", "溯源小说")
        src = Source(draft_id=draft.id, source_type=SourceType.INSPIRATION,
                     raw_content="灵感", title="t")
        await svc.SourceService.create(src)
        rev = await svc.RevisionService.create_revision(
            source_id=src.id, content_json={"a": 1},
            authorship=Authorship.USER_AUTHORED)
        await svc.RevisionService.confirm_cas(src.id, rev.id, rev.id, scope="all")
        ss = await svc.SourceSetService.create(draft.id, "S")
        await svc.SourceSetService.add_source(ss.id, src.id, rev.id)
        ss_loaded = await svc.SourceSetService.get(ss.id)
        check = await svc.ConflictCheckService.create_check(draft.id)
        conflict = await svc.ConflictCheckService.add_conflict(
            check.id, ConflictSeverity.ADVISORY, "口径差异", "style")
        dec = IntegrationDecision(
            conflict_id=conflict.id, conflict_check_id=check.id,
            snapshot_build_fingerprint="prov-fp",
            selected_outcome="keep-a", user_action="choose-a",
            source_revision_refs=[rev.id])
        await svc.IntegrationDecisionService.create(dec)
        await svc.ConflictCheckService.complete(check.id, "advisory resolved")
        snap = IntegrationSnapshot(
            draft_id=draft.id, source_set_generation=ss_loaded.generation,
            source_set_id=ss.id, build_set_fingerprint="prov-fp",
            revision_set=[rev.id], integration_decisions=[dec.id],
            final_result_json={"seed": "prov"}, final_content_hash="",
            content="prov")
        snap.final_content_hash = compute_hash(snap.final_result_json)
        await svc.SnapshotService.create(snap)

        # --- 整链断言 (全部读原始行) ---
        srow = await _one(raw, "SELECT * FROM integration_snapshots WHERE id=?", (snap.id,))
        assert srow["source_set_id"] == ss.id
        sset = await _one(raw, "SELECT generation FROM source_sets WHERE id=?", (ss.id,))
        assert int(srow["source_set_generation"]) == int(sset["generation"]) == 2
        revset = json.loads(srow["revision_set"])
        assert revset == [rev.id]
        for rid in revset:  # 每个 revision 真实存在且同属本 draft (防跨 draft 替换)
            rrow = await _one(
                raw, "SELECT sr.id FROM source_revisions sr JOIN sources s "
                     "ON s.id=sr.source_id WHERE sr.id=? AND s.draft_id=?",
                (rid, draft.id))
            assert rrow is not None, rid
        decs = json.loads(srow["integration_decisions"])
        assert decs == [dec.id]
        drow = await _one(raw, "SELECT * FROM integration_decisions WHERE id=?", (dec.id,))
        assert drow["conflict_check_id"] == check.id
        assert drow["snapshot_build_fingerprint"] == srow["build_set_fingerprint"]
        crow = await _one(raw, "SELECT * FROM conflict_results WHERE id=?",
                          (drow["conflict_id"],))
        assert crow is not None and crow["conflict_check_id"] == check.id
        chkrow = await _one(raw, "SELECT draft_id, status FROM conflict_checks WHERE id=?",
                            (check.id,))
        assert chkrow["draft_id"] == draft.id and chkrow["status"] == "COMPLETED"
        # hash 绑定的是库内真实内容 (防"Hash 正确但内容被换")
        assert compute_hash(json.loads(srow["final_result_json"])) == srow["final_content_hash"]
        # 篡改内容行级被触发器拒绝
        con = await raw()
        try:
            with pytest.raises(Exception):
                await con.execute(
                    "UPDATE integration_snapshots SET final_result_json='{}' WHERE id=?",
                    (snap.id,))
        finally:
            await con.close()


async def _one(raw_factory, sql, params=()):
    con = await raw_factory()
    try:
        cur = await con.execute(sql, params)
        row = await cur.fetchone()
        return dict(row) if row else None
    finally:
        await con.close()


# ============================================================
# E2E-KEY: 整条关键路径真实贯通
# ============================================================

class TestKeyPathE2E:
    async def test_e2e_key_path_to_three_chapter_plans(self, keydb):
        raw = keydb["raw"]
        incubation_payload = {
            "positioning": "末世求生+系统流，男频",
            "selling": "杀伐果断，扮猪吃虎",
            "story_core": "底层崛起，以杀证道",
            "conflict": "人类联邦 vs 荒兽，以及主角与中央系统的授权冲突",
            "mainline": "获得残缺系统 -> 荒野求生 -> 加入开拓团 -> 揭开系统真相",
            "loop": "困境 -> 反击 -> 变强 -> 新困境",
            "arc": "从独狼到领袖",
            "synopsis": "末世第十年，顾明绑定残缺求生系统",
            "vol1": "第一卷：荒野求生，活下去",
            "ch1": "第1章：苏醒，绑定系统，首杀荒兽",
            "ch2": "第2章：开拓团招募，初露锋芒",
            "ch3": "第3章：兽潮前夜，立下军令状",
            "rhythm": "三章一小爽，五章一大爽，章末留钩子",
        }

        # 1. Draft
        draft = await svc.CreationDraftService.create("u-key", "关键路径小说")
        assert draft.status.value == "ACTIVE"

        # 2. Source (我的灵感)
        from app.models.creation_pipeline import Source, SourceType
        src = Source(draft_id=draft.id, source_type=SourceType.INSPIRATION,
                     raw_content="末世+系统，主角顾明", title="末世灵感")
        await svc.SourceService.create(src)

        # 3. Revision -> CAS confirm (head)
        rev = await svc.RevisionService.create_revision(
            source_id=src.id,
            content_json={"ideas": ["末世", "系统"], "characters": ["顾明"]},
            authorship=Authorship.USER_AUTHORED)
        confirmed = await svc.RevisionService.confirm_cas(
            src.id, rev.id, rev.id, scope="all")
        assert confirmed.confirmation_status.value == "CONFIRMED"

        # 4. SourceSet (Generation 追踪)
        ss = await svc.SourceSetService.create(draft.id, "主来源集")
        await svc.SourceSetService.add_source(ss.id, src.id, rev.id)
        ss_loaded = await svc.SourceSetService.get(ss.id)
        assert ss_loaded.generation == 2
        assert ss_loaded.get_active_revisions()[0]["revision_id"] == rev.id

        # 5. Conflict check (无 BLOCKING) -> 6. Snapshot (真实落库, hash 可验)
        check = await svc.ConflictCheckService.create_check(draft.id)
        await svc.ConflictCheckService.complete(check.id, "no blocking")
        snap = IntegrationSnapshot(
            draft_id=draft.id, source_set_generation=ss_loaded.generation,
            source_set_id=ss.id, build_set_fingerprint="fp",
            revision_set=[rev.id],
            final_result_json={"outline_seed": "末世系统流"},
            final_content_hash="", content="seed")
        from app.models.creation_pipeline import compute_hash as _h
        snap.final_content_hash = _h(snap.final_result_json)
        await svc.SnapshotService.create(snap)
        assert snap.verify_integrity() is True
        db_snap = await _one(raw, "SELECT status FROM integration_snapshots WHERE id=?", (snap.id,))
        assert db_snap["status"] == "CURRENT"

        # 7. Incubation branch (锁定 snapshot) -> revision -> finalize
        branch = await svc.IncubationService.create_branch(
            draft.id, snap.id, snap.final_content_hash, name="主线孵化")
        assert branch.snapshot_id == snap.id
        irev = await svc.IncubationService.create_revision(
            branch.id, incubation_payload, Authorship.USER_AUTHORED)
        final = await svc.IncubationService.finalize(
            branch.id, irev.id, snap.id, snap.final_content_hash,
            incubation_payload, expected_revision=irev.id)
        assert final is not None

        # 8. Manifest -> 9. Novel 创建 (门控: 必须 READY 且正式大纲真实存在)
        manifest = await svc.ManifestService.create(
            draft.id, {"incubation_content": incubation_payload})
        await svc.ManifestService.add_node(manifest.id, "world", "world_rules", order=1)
        await svc.ManifestService.add_node(manifest.id, "character", "顾明", order=2)
        await svc.ManifestService.add_node(manifest.id, "outline", "formal_outline", order=3)
        novel_id, _rev_id = await svc.NovelCreationService.create_from_manifest(
            manifest.id, "关键路径小说", "u-key")

        novel = await _one(raw, "SELECT readiness_status FROM novels WHERE id=?", (novel_id,))
        assert novel["readiness_status"] == "READY"

        # 10. Outline: 13 个正式节点真实存在 (复用 outlines 表, 可编辑)
        assert await _count(raw, "outlines", "novel_id=?", (novel_id,)) >= 13
        markers = await _one(
            raw, "SELECT COUNT(*) AS c FROM outlines WHERE novel_id=? AND chapter_range LIKE 'formal:%'",
            (novel_id,))
        assert markers["c"] >= 13

        # 11. 第一卷真实存在
        vol = await _one(
            raw, "SELECT * FROM pf_volume_plans WHERE novel_id=? AND volume_no=1", (novel_id,))
        assert vol is not None

        # 12. 前三章: 稳定身份 + Plan 八字段齐全
        for n in (1, 2, 3):
            ch = await _one(raw, "SELECT * FROM chapters WHERE id=?", (f"{novel_id}_ch{n}",))
            assert ch is not None, f"chapter {n} missing"
            assert int(ch["chapter_number"]) == n
            plan = await _one(
                raw, "SELECT * FROM pf_chapter_plans WHERE novel_id=? AND chapter_no=?",
                (novel_id, n))
            assert plan is not None, f"plan {n} missing"
            pj = json.loads(plan["plan_json"])
            for field in ("goal", "core_event", "core_conflict",
                          "reveals", "emotion_hook", "ending_hook", "next_link"):
                assert str(pj.get(field, "")).strip() != "", f"plan{n}.{field} empty"
            # 正文可以为空, Plan 必须存在
            assert ch["content"] == ""

        # 13. Formal verify 接口同样通过
        report = await svc.FormalOutlineService.ensure_formal_outline(
            novel_id, incubation_payload)
        assert report["verified"] is True

        # 14. 幂等: 再 ensure 一次不产生重复行
        before = await _count(raw, "outlines", "novel_id=?", (novel_id,))
        await svc.FormalOutlineService.ensure_formal_outline(novel_id, incubation_payload)
        assert await _count(raw, "outlines", "novel_id=?", (novel_id,)) == before
        assert await _count(
            raw, "pf_chapter_plans", "novel_id=?", (novel_id,)) == 3


# ============================================================
# NEG-CAS
# ============================================================

class TestNegCAS:
    async def test_stale_view_confirm_rejected_without_side_effects(self, keydb):
        raw = keydb["raw"]
        draft = await svc.CreationDraftService.create("u-cas", "CAS小说")
        from app.models.creation_pipeline import Source, SourceType
        src = Source(draft_id=draft.id, source_type=SourceType.INSPIRATION,
                     raw_content="v1", title="t")
        await svc.SourceService.create(src)
        rev1 = await svc.RevisionService.create_revision(
            source_id=src.id, content_json={"v": 1})
        # B 页面追加了 V2 (head 移动)
        rev2 = await svc.RevisionService.create_revision(
            source_id=src.id, content_json={"v": 2}, parent_ids=[rev1.id])
        # A 用过期视图确认 V1 -> 必须 409 级失败
        with pytest.raises(svc.RevisionService.CASConflict):
            await svc.RevisionService.confirm_cas(src.id, rev1.id, rev1.id)
        # 状态无污染: V1 仍是 DRAFT, 无 confirmed 指纹
        r1 = await _one(raw, "SELECT confirmation_status, confirmed_fingerprint "
                             "FROM source_revisions WHERE id=?", (rev1.id,))
        assert r1["confirmation_status"] == "DRAFT"
        assert (r1["confirmed_fingerprint"] or "") == ""
        # 传错 expected head 也失败
        with pytest.raises(svc.RevisionService.CASConflict):
            await svc.RevisionService.confirm_cas(src.id, rev2.id, rev1.id)
        # 正确 head 成功
        ok = await svc.RevisionService.confirm_cas(src.id, rev2.id, rev2.id, scope="all")
        assert ok.confirmation_status.value == "CONFIRMED"

    async def test_double_finalize_single_winner(self, keydb):
        raw = keydb["raw"]
        draft = await svc.CreationDraftService.create("u-fin", "F")
        branch = await svc.IncubationService.create_branch(draft.id, "snap-x", "h-x")
        irev = await svc.IncubationService.create_revision(branch.id, {"a": 1})
        first = await svc.IncubationService.finalize(
            branch.id, irev.id, "snap-x", "h-x", {"a": 1})
        second = await svc.IncubationService.finalize(
            branch.id, irev.id, "snap-x", "h-x", {"a": 2})
        assert first is not None
        assert second is None  # CAS 输家, 不覆盖
        n = await _count(raw, "incubation_finals", "branch_id=?", (branch.id,))
        assert n == 1
        kept = await _one(raw, "SELECT content_json FROM incubation_finals WHERE branch_id=?",
                           (branch.id,))
        assert json.loads(kept["content_json"]) == {"a": 1}


# ============================================================
# NEG-FRESH
# ============================================================

class TestNegFreshness:
    async def _two_source_set(self, keydb, mode="FOLLOW_CURRENT"):
        draft = await svc.CreationDraftService.create("u-fr", "FR")
        from app.models.creation_pipeline import Source, SourceType
        up = Source(draft_id=draft.id, source_type=SourceType.RANKING,
                    raw_content="榜单", title="up")
        await svc.SourceService.create(up)
        down = Source(draft_id=draft.id, source_type=SourceType.INSPIRATION,
                      raw_content="灵感", title="down")
        await svc.SourceService.create(down)
        ru = await svc.RevisionService.create_revision(source_id=up.id, content_json={"m": 1})
        await svc.RevisionService.confirm_cas(up.id, ru.id, ru.id)
        rd = await svc.RevisionService.create_revision(source_id=down.id, content_json={"d": 1})
        ss = await svc.SourceSetService.create(draft.id, "S")
        await svc.SourceSetService.add_source(ss.id, up.id, ru.id)
        await svc.SourceSetService.add_source(ss.id, down.id, rd.id, mode=mode)
        return draft, ss, up, ru, down, rd

    async def test_follow_current_goes_stale_pinned_does_not(self, keydb):
        # FOLLOW_CURRENT: 上游出现新 CONFIRMED head -> STALE
        _, ss, up, ru, _, rd = await self._two_source_set(keydb, "FOLLOW_CURRENT")
        res = await svc.FreshnessService.recompute_for_source_set(ss.id)
        assert res[ru.id] == "FRESH"
        ru2 = await svc.RevisionService.create_revision(
            source_id=up.id, content_json={"m": 2}, parent_ids=[ru.id])
        await svc.RevisionService.confirm_cas(up.id, ru2.id, ru2.id)
        res = await svc.FreshnessService.recompute_for_source_set(ss.id)
        assert res[ru.id] == "STALE"
        # selection 本身不得漂移
        loaded = await svc.SourceSetService.get(ss.id)
        sel = [m for m in loaded.memberships if m.source_id == up.id][0]
        assert sel.selected_revision_id == ru.id

        # PINNED: 上游 head 移动 -> PINNED 成员保持 FRESH 且锁定旧 revision;
        # (同一集合里 FOLLOW_CURRENT 的 up 成员变 STALE 是正确的, 与 PINNED 无关)
        _, ss2, up2, ru_b, down2, rd_b = await self._two_source_set(keydb, "PINNED_HISTORICAL")
        res = await svc.FreshnessService.recompute_for_source_set(ss2.id)
        assert res[ru_b.id] == "FRESH"
        assert res[rd_b.id] == "FRESH"
        ru_b2 = await svc.RevisionService.create_revision(
            source_id=up2.id, content_json={"m": 2}, parent_ids=[ru_b.id])
        await svc.RevisionService.confirm_cas(up2.id, ru_b2.id, ru_b2.id)
        res = await svc.FreshnessService.recompute_for_source_set(ss2.id)
        assert res[ru_b.id] == "STALE"  # up2 成员是 FOLLOW_CURRENT, 正确变 STALE
        assert res[rd_b.id] == "FRESH"  # PINNED 成员不受 head 移动影响
        loaded2 = await svc.SourceSetService.get(ss2.id)
        by_src = {m.source_id: m for m in loaded2.memberships if m.active}
        assert by_src[up2.id].selected_revision_id == ru_b.id  # 不漂移
        assert by_src[down2.id].selected_revision_id == rd_b.id  # 不漂移
        assert by_src[down2.id].selection_mode.value == "PINNED_HISTORICAL"

    async def test_reference_only_never_forces_stale(self, keydb):
        raw = keydb["raw"]
        _, ss, up, ru, down, rd = await self._two_source_set(keydb)
        # rd 仅 REFERENCE_ONLY 引用 ru (审计用途)
        ref = Reference(revision_id=rd.id,
                        dependency_type=DependencyType.REFERENCE_ONLY,
                        normalized_scope="market.trends",
                        scope_fingerprint="s1", content_fingerprint="c1")
        await svc.ReferenceService.create(ref)
        # 上游 head 移动
        ru2 = await svc.RevisionService.create_revision(
            source_id=up.id, content_json={"m": 9}, parent_ids=[ru.id])
        await svc.RevisionService.confirm_cas(up.id, ru2.id, ru2.id)
        res = await svc.FreshnessService.recompute_for_source_set(ss.id)
        # up 自身 FOLLOW_CURRENT -> STALE (head 移动), 但原因不是 REFERENCE_ONLY
        assert res[ru.id] == "STALE"
        # down 的 STALE 只能来自它自己的 HARD 依赖, 这里没有 -> FRESH
        # (down 的 membership 同样 FOLLOW_CURRENT, 但 down 源没有新 head)
        assert res[rd.id] == "FRESH"

    async def test_recomputing_is_never_flipped_to_fresh(self, keydb):
        _, ss, _, ru, _, _ = await self._two_source_set(keydb)
        await svc.FreshnessService.mark_recomputing(ru.id)
        res = await svc.FreshnessService.recompute_for_source_set(ss.id)
        assert res[ru.id] == "RECOMPUTING"

    async def test_unresolvable_reference_is_stale_not_fresh(self, keydb):
        _, ss, _, _, down, rd = await self._two_source_set(keydb)
        ref = Reference(revision_id=rd.id,
                        dependency_type=DependencyType.HARD_DEPENDENCY,
                        normalized_scope="ghost.scope",
                        scope_fingerprint="g1", content_fingerprint="g2",
                        target_revision_id="rev-that-does-not-exist")
        await svc.ReferenceService.create(ref)
        res = await svc.FreshnessService.recompute_for_source_set(ss.id)
        assert res[rd.id] == "STALE"


# ============================================================
# NEG-IMMUT (触发器层面)
# ============================================================

class TestNegImmutability:
    async def test_triggers_block_direct_sql_mutation(self, keydb):
        raw = keydb["raw"]
        draft = await svc.CreationDraftService.create("u-im", "IM")
        from app.models.creation_pipeline import Source, SourceType
        src = Source(draft_id=draft.id, source_type=SourceType.INSPIRATION,
                     raw_content="x", title="t")
        await svc.SourceService.create(src)
        rev = await svc.RevisionService.create_revision(source_id=src.id, content_json={"a": 1})

        con = await raw()
        try:
            # 1. 直接改 revision 内容 -> 触发器拒绝
            with pytest.raises(Exception):
                await con.execute(
                    "UPDATE source_revisions SET content_hash='tampered' WHERE id=?",
                    (rev.id,))
            # 2. confirmation 维度允许 (独立轴)
            await con.execute(
                "UPDATE source_revisions SET confirmation_status='CONFIRMED' WHERE id=?",
                (rev.id,))
            await con.commit()
            # 3. snapshot 内容不可改, status 允许 CURRENT->OUTDATED
            snap = IntegrationSnapshot(
                draft_id=draft.id, source_set_generation=1,
                source_set_id="ss-x", build_set_fingerprint="b",
                revision_set=[rev.id], final_result_json={"k": "v"},
                final_content_hash="h", content="c")
            # source_set 不存在则 snapshot 外键? 无 FK, 直接插行级测试触发器:
            con2 = await raw()
            try:
                await con2.execute(
                    """INSERT INTO integration_snapshots (id, draft_id, source_set_generation,
                       source_set_id, build_set_fingerprint, final_result_json,
                       final_content_hash, status, created_at)
                       VALUES ('snap-t','d',1,'ss','b','{}','h','CURRENT','t')""")
                await con2.commit()
                with pytest.raises(Exception):
                    await con2.execute(
                        "UPDATE integration_snapshots SET final_content_hash='x' WHERE id='snap-t'")
                await con2.execute(
                    "UPDATE integration_snapshots SET status='OUTDATED' WHERE id='snap-t'")
                await con2.commit()
                with pytest.raises(Exception):
                    await con2.execute("DELETE FROM integration_snapshots WHERE id='snap-t'")
            finally:
                await con2.close()
            # 4. events 完全不可改/删
            await con.execute(
                """INSERT INTO events (id, aggregate_id, aggregate_type, sequence, action)
                   VALUES ('ev-t','agg-t','t',1,'CREATE')""")
            await con.commit()
            with pytest.raises(Exception):
                await con.execute("UPDATE events SET action='HACK' WHERE id='ev-t'")
            with pytest.raises(Exception):
                await con.execute("DELETE FROM events WHERE id='ev-t'")
        finally:
            await con.close()


# ============================================================
# EVENT CONCURRENCY (fencing)
# ============================================================

class TestEventConcurrency:
    async def test_concurrent_appends_serialize_gapless(self, keydb):
        import asyncio as _aio
        raw = keydb["raw"]
        agg = "agg-concurrent"
        n = 20
        results = await _aio.gather(*[
            svc.EventService.append(agg, "creation_draft", f"ACT-{i}")
            for i in range(n)
        ])
        assert len(results) == n  # 无 UNIQUE 冲突逃逸, 全部成功
        seqs = sorted(e.sequence for e in results)
        assert seqs == list(range(1, n + 1))  # 严格递增无间隙
        vers = sorted(e.aggregate_version for e in results)
        assert vers == list(range(1, n + 1))
        stored = await _one(
            raw, "SELECT COUNT(*) AS c FROM events WHERE aggregate_id=? "
                 "AND aggregate_type='creation_draft'", (agg,))
        assert stored["c"] == n

    async def test_concurrent_duplicate_idempotency_single_effect(self, keydb):
        """同幂等键并发: 只有一个落库成功, 另一个必须以唯一约束失败."""
        import asyncio as _aio
        raw = keydb["raw"]
        agg = "agg-idem-race"
        outcomes = await _aio.gather(*[
            svc.EventService.append(agg, "creation_draft", "ACT",
                                    idempotency_key="race-key")
            for _ in range(2)
        ], return_exceptions=True)
        ok = [o for o in outcomes if not isinstance(o, Exception)]
        failed = [o for o in outcomes if isinstance(o, Exception)]
        assert len(ok) == 1 and len(failed) == 1
        stored = await _one(
            raw, "SELECT COUNT(*) AS c FROM events WHERE aggregate_id=?", (agg,))
        assert stored["c"] == 1


# ============================================================
# IDEM
# ============================================================

class TestIdempotency:
    async def test_changeset_and_event_keys_reject_duplicates(self, keydb):
        raw = keydb["raw"]
        con = await raw()
        try:
            await con.execute("INSERT INTO novels (id, title) VALUES ('n1','N')")
            await con.commit()
            await con.execute(
                """INSERT INTO novel_changesets (id, novel_id, change_set_hash,
                   origin_operation, idempotency_key) VALUES ('cs1','n1','h','EDIT','k1')""")
            await con.commit()
            with pytest.raises(Exception):
                await con.execute(
                    """INSERT INTO novel_changesets (id, novel_id, change_set_hash,
                       origin_operation, idempotency_key) VALUES ('cs2','n1','h','EDIT','k1')""")
            await con.execute(
                """INSERT INTO events (id, aggregate_id, aggregate_type, sequence, action,
                   idempotency_key) VALUES ('e1','a1','t',1,'CREATE','ek1')""")
            await con.commit()
            with pytest.raises(Exception):
                await con.execute(
                    """INSERT INTO events (id, aggregate_id, aggregate_type, sequence, action,
                       idempotency_key) VALUES ('e2','a1','t',2,'CREATE','ek1')""")
        finally:
            await con.close()

    async def test_double_confirm_is_idempotent(self, keydb):
        draft = await svc.CreationDraftService.create("u-idem", "I")
        from app.models.creation_pipeline import Source, SourceType
        src = Source(draft_id=draft.id, source_type=SourceType.INSPIRATION,
                     raw_content="x", title="t")
        await svc.SourceService.create(src)
        rev = await svc.RevisionService.create_revision(source_id=src.id, content_json={"a": 1})
        r1 = await svc.RevisionService.confirm(rev.id, scope="s")
        r2 = await svc.RevisionService.confirm(rev.id, scope="s")
        assert r1.confirmation_status.value == "CONFIRMED"
        assert r2.confirmation_status.value == "CONFIRMED"


# ============================================================
# API CONTRACT (生产同款挂载)
# ============================================================

def _make_client(patch_target):
    from app.api.creation import router as creation_router
    app = FastAPI()
    app.include_router(creation_router, prefix="/api/creation")
    return TestClient(app)


class TestAPIContracts:
    async def test_draft_source_revision_contracts(self, keydb, tmp_path):
        client = _make_client(None)
        # drafts
        r = client.post("/api/creation/drafts", json={"user_id": "u1", "title": "T"})
        assert r.status_code == 200, r.text
        draft_id = r.json()["data"]["id"]
        r = client.get("/api/creation/drafts", params={"user_id": "u1"})
        assert r.status_code == 200 and len(r.json()["data"]) >= 1
        r = client.get("/api/creation/drafts/no-such-id")
        assert r.status_code == 404
        # sources: draft mismatch -> 400
        r = client.post(f"/api/creation/drafts/{draft_id}/sources",
                        json={"draft_id": "other", "source_type": "INSPIRATION"})
        assert r.status_code == 400
        r = client.post(f"/api/creation/drafts/{draft_id}/sources",
                        json={"draft_id": draft_id, "source_type": "INSPIRATION",
                              "raw_content": "灵感", "title": "t"})
        assert r.status_code == 200, r.text
        source_id = r.json()["data"]["id"]
        # revisions
        r = client.post("/api/creation/revisions",
                        json={"source_id": source_id, "content_json": {"a": 1}})
        assert r.status_code == 200, r.text
        rev_id = r.json()["data"]["id"]
        r = client.get(f"/api/creation/revisions/{rev_id}")
        assert r.status_code == 200
        r = client.get("/api/creation/revisions/no-such")
        assert r.status_code == 404
        # confirm ok -> 200; unknown -> 404
        r = client.post(f"/api/creation/revisions/{rev_id}/confirm", params={"scope": "all"})
        assert r.status_code == 200, r.text
        r = client.post("/api/creation/revisions/no-such/confirm")
        assert r.status_code == 404
        # confirm-cas stale -> 409
        r = client.post("/api/creation/revisions",
                        json={"source_id": source_id, "content_json": {"a": 2}})
        rev2 = r.json()["data"]["id"]
        r = client.post(f"/api/creation/revisions/{rev_id}/confirm-cas",
                        json={"source_id": source_id,
                              "expected_head_revision_id": rev_id, "scope": "all"})
        assert r.status_code == 409, r.text
        r = client.post(f"/api/creation/revisions/{rev2}/confirm-cas",
                        json={"source_id": source_id,
                              "expected_head_revision_id": rev2, "scope": "all"})
        assert r.status_code == 200, r.text

    async def test_snapshot_incubation_novel_contracts(self, keydb):
        client = _make_client(None)
        r = client.post("/api/creation/drafts", json={"user_id": "u2"})
        draft_id = r.json()["data"]["id"]
        r = client.post(f"/api/creation/drafts/{draft_id}/sources",
                        json={"draft_id": draft_id, "source_type": "INSPIRATION",
                              "raw_content": "x", "title": "t"})
        source_id = r.json()["data"]["id"]
        r = client.post("/api/creation/revisions",
                        json={"source_id": source_id, "content_json": {"a": 1}})
        rev_id = r.json()["data"]["id"]
        r = client.post("/api/creation/source-sets", json={"draft_id": draft_id})
        assert r.status_code == 200
        ss_id = r.json()["data"]["id"]
        r = client.post(f"/api/creation/source-sets/{ss_id}/add",
                        json={"source_id": source_id, "revision_id": rev_id})
        assert r.status_code == 200, r.text
        # generation 在 add 后递增 (1 -> 2)
        r = client.post("/api/creation/snapshots",
                        json={"draft_id": draft_id, "source_set_id": ss_id,
                              "source_set_generation": 2, "revision_set": [rev_id],
                              "final_result_json": {"seed": "x"}, "content": "c"})
        assert r.status_code == 200, r.text
        snap_id = r.json()["data"]["id"]
        assert r.json()["data"]["integrity_ok"] is True
        r = client.get("/api/creation/snapshots/no-such")
        assert r.status_code == 404
        # incubation
        r = client.post("/api/creation/incubation/branches",
                        json={"draft_id": draft_id, "snapshot_id": snap_id})
        assert r.status_code == 200, r.text
        branch_id = r.json()["data"]["id"]
        r = client.post("/api/creation/incubation/revisions",
                        json={"branch_id": branch_id, "content_json": {"vol1": "荒野求生"}})
        assert r.status_code == 200
        irev_id = r.json()["data"]["id"]
        fin_body = {"branch_id": branch_id, "revision_id": irev_id,
                    "snapshot_id": snap_id, "input_snapshot_hash": "h",
                    "content_json": {"vol1": "荒野求生"}}
        r = client.post("/api/creation/incubation/finalize", json=fin_body)
        assert r.status_code == 200, r.text
        r = client.post("/api/creation/incubation/finalize", json=fin_body)
        assert r.status_code == 409
        # manifest + novel (门控 READY + 正式大纲真实行)
        r = client.post("/api/creation/manifests",
                        json={"draft_id": draft_id,
                              "manifest_json": {"incubation_content": {"vol1": "荒野求生"}}})
        assert r.status_code == 200
        manifest_id = r.json()["data"]["id"]
        r = client.post(f"/api/creation/manifests/{manifest_id}/nodes",
                        params={"object_type": "outline", "object_key": "formal_outline"})
        assert r.status_code == 200, r.text
        r = client.post("/api/creation/novels/create",
                        json={"manifest_id": manifest_id, "title": "合同小说"})
        assert r.status_code == 200, r.text
        novel_id = r.json()["data"]["novel_id"]
        r = client.get(f"/api/creation/novels/{novel_id}/formal-outline")
        assert r.status_code == 200, r.text
        assert r.json()["data"]["report"]["verified"] is True
        r = client.get("/api/creation/novels/no-such/formal-outline")
        assert r.status_code == 404
        r = client.get("/api/creation/novels/no-such")
        assert r.status_code == 404

    async def test_artifact_processing_reference_contracts(self, keydb):
        """覆盖此前存在 latent bug 的 artifact 端点 + processing/reference 合同."""
        client = _make_client(None)
        r = client.post("/api/creation/drafts", json={"user_id": "u3"})
        draft_id = r.json()["data"]["id"]
        # artifacts: 非法类型 -> 422; 合法 -> 200; 列表可读
        r = client.post(f"/api/creation/drafts/{draft_id}/artifacts",
                        json={"draft_id": draft_id, "artifact_type": "NOPE"})
        assert r.status_code == 422, r.text
        r = client.post(f"/api/creation/drafts/{draft_id}/artifacts",
                        json={"draft_id": draft_id, "artifact_type": "AI_CONCEPT",
                              "title": "候选A"})
        assert r.status_code == 200, r.text
        artifact_id = r.json()["data"]["id"]
        r = client.get(f"/api/creation/drafts/{draft_id}/artifacts")
        assert r.status_code == 200 and len(r.json()["data"]) == 1
        # sources + revision 作为 processing 输入
        r = client.post(f"/api/creation/drafts/{draft_id}/sources",
                        json={"draft_id": draft_id, "source_type": "INSPIRATION",
                              "raw_content": "x", "title": "t"})
        source_id = r.json()["data"]["id"]
        r = client.post("/api/creation/revisions",
                        json={"source_id": source_id, "content_json": {"a": 1}})
        rev_id = r.json()["data"]["id"]
        # processing-runs: 建 -> 读; 未知 -> 404
        r = client.post("/api/creation/processing-runs",
                        json={"draft_id": draft_id, "logical_operation_id": "op1",
                              "operation_type": "AI_CONCEPT",
                              "input_revision_ids": [rev_id],
                              "input_artifact_ids": [artifact_id]})
        assert r.status_code == 200, r.text
        run_id = r.json()["data"]["id"]
        r = client.get(f"/api/creation/processing-runs/{run_id}")
        assert r.status_code == 200
        r = client.get("/api/creation/processing-runs/no-such")
        assert r.status_code == 404
        # references: 建 -> 按 revision 列出
        r = client.post("/api/creation/references",
                        json={"revision_id": rev_id, "dependency_type": "HARD_DEPENDENCY",
                              "normalized_scope": "characters",
                              "content_fingerprint": "fp1"})
        assert r.status_code == 200, r.text
        r = client.get(f"/api/creation/revisions/{rev_id}/references")
        assert r.status_code == 200 and len(r.json()["data"]) == 1
        r = client.get(f"/api/creation/revisions/{rev_id}/closure")
        assert r.status_code == 200 and rev_id in r.json()["data"]["closure"]


# ============================================================
# MIG
# ============================================================

class TestMigrationSafety:
    async def test_migration_idempotent_and_triggers_exist(self, tmp_path):
        db_path = str(tmp_path / "mig.db")
        con = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
        con.row_factory = aiosqlite.Row
        for sql in CORE_TABLES:
            await con.execute(sql)
        await con.commit()
        await migrate_creation_pipeline(con)
        await con.commit()
        # 跑第二次: 必须无错 (幂等)
        await migrate_creation_pipeline(con)
        await con.commit()
        cur = await con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
            "('creation_drafts','sources','source_revisions','source_references',"
            "'source_sets','integration_snapshots','incubation_branches',"
            "'incubation_finals','initialization_manifests','novel_revisions','events')")
        tables = {row[0] for row in await cur.fetchall()}
        assert len(tables) == 11, tables
        cur = await con.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'trg_%'")
        triggers = {row[0] for row in await cur.fetchall()}
        for expected in ("trg_src_rev_no_content_update", "trg_snap_no_content_update",
                         "trg_inc_final_no_update", "trg_novel_rev_no_update",
                         "trg_events_no_update", "trg_integ_dec_no_update"):
            assert expected in triggers, triggers
        # 旧保留字表不得存在 (裸名建表必败, 迁移不应留下它)
        cur = await con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='references'")
        assert await cur.fetchone() is None
        # novels 列补齐
        cur = await con.execute("PRAGMA table_info(novels)")
        cols = {row[1] for row in await cur.fetchall()}
        assert "readiness_status" in cols
        cur = await con.execute("PRAGMA table_info(pf_chapter_plans)")
        pcols = {row[1] for row in await cur.fetchall()}
        assert "outline_fingerprint" in pcols and "chapter_id" in pcols
        await con.close()

    async def test_partial_state_recovers(self, tmp_path):
        """模拟中断后的半迁移状态: 仅部分表存在, 重跑必须补齐且无错."""
        db_path = str(tmp_path / "mig2.db")
        con = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
        con.row_factory = aiosqlite.Row
        for sql in CORE_TABLES:
            await con.execute(sql)
        await con.execute(
            "CREATE TABLE creation_drafts (id TEXT PRIMARY KEY, user_id TEXT NOT NULL)")
        await con.commit()
        await migrate_creation_pipeline(con)
        await con.commit()
        cur = await con.execute(
            "SELECT COUNT(*) AS c FROM sqlite_master WHERE type='table' AND name LIKE '%revision%'")
        assert (await cur.fetchone())["c"] >= 3
        await con.close()

    async def test_concurrent_migration_four_processes(self, tmp_path):
        """4 进程同时迁移同一 DB: 全部成功, Schema 完整, 触发器有效."""
        import asyncio as _aio
        import sys as _sys
        from pathlib import Path as _P
        backend = str(_P(__file__).resolve().parent.parent)
        worker = str(_P(__file__).resolve().parent / "_migrate_worker.py")
        db_path = str(tmp_path / "conc.db")
        con = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
        con.row_factory = aiosqlite.Row
        for sql in CORE_TABLES:
            await con.execute(sql)
        await con.commit()
        await con.close()

        async def _one_worker():
            proc = await _aio.create_subprocess_exec(
                _sys.executable, worker, db_path, cwd=backend,
                stdout=_aio.subprocess.PIPE, stderr=_aio.subprocess.STDOUT)
            out, _ = await proc.communicate()
            return proc.returncode, out.decode("utf-8", "replace")[-1500:]

        results = await _aio.gather(*[_one_worker() for _ in range(4)])
        for code, out in results:
            assert code == 0, out
        con = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
        con.row_factory = aiosqlite.Row
        try:
            cur = await con.execute(
                "SELECT COUNT(*) AS c FROM sqlite_master WHERE type='table' AND name IN "
                "('creation_drafts','source_revisions','source_references',"
                "'integration_snapshots','incubation_finals','events')")
            assert (await cur.fetchone())["c"] == 6
            cur = await con.execute(
                "SELECT COUNT(*) AS c FROM sqlite_master WHERE type='trigger' "
                "AND name LIKE 'trg_%'")
            assert (await cur.fetchone())["c"] >= 6
            # 并发建完的触发器功能正常
            await con.execute(
                "INSERT INTO events (id, aggregate_id, aggregate_type, sequence, action)"
                " VALUES ('kc1','ka','t',1,'X')")
            await con.commit()
            with pytest.raises(Exception):
                await con.execute("UPDATE events SET action='Y' WHERE id='kc1'")
        finally:
            await con.close()

    async def test_killed_migration_recovers(self, tmp_path):
        """worker 在迁移循环中途被终止, 重跑必须补齐且 Schema 完整."""
        import asyncio as _aio
        import sys as _sys
        from pathlib import Path as _P
        backend = str(_P(__file__).resolve().parent.parent)
        worker = str(_P(__file__).resolve().parent / "_migrate_worker.py")
        db_path = str(tmp_path / "kill.db")
        con = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
        con.row_factory = aiosqlite.Row
        for sql in CORE_TABLES:
            await con.execute(sql)
        await con.commit()
        await con.close()
        proc = await _aio.create_subprocess_exec(
            _sys.executable, worker, db_path, "--loop", "200", "--gap", "0.02",
            cwd=backend, stdout=_aio.subprocess.DEVNULL, stderr=_aio.subprocess.DEVNULL)
        await _aio.sleep(1.0)
        proc.terminate()  # Windows: 立即终止, 无清理 (kill -9 近似)
        await proc.wait()
        # 重跑补齐 (进程内)
        con = await aiosqlite.connect(db_path, timeout=30.0, isolation_level=None)
        con.row_factory = aiosqlite.Row
        try:
            await migrate_creation_pipeline(con)
            await con.commit()
            cur = await con.execute(
                "SELECT COUNT(*) AS c FROM sqlite_master WHERE type='table' AND name IN "
                "('creation_drafts','source_revisions','source_references',"
                "'integration_snapshots','incubation_finals','events')")
            assert (await cur.fetchone())["c"] == 6
            cur = await con.execute(
                "SELECT COUNT(*) AS c FROM sqlite_master WHERE type='trigger' "
                "AND name LIKE 'trg_%'")
            assert (await cur.fetchone())["c"] >= 6
        finally:
            await con.close()
