

"""
IMPORT DEEP WATER (§2) + HISTORY/UNDO (§8) + MUTATION CAS (§4/§19).

真实 services + 真实 DB（复用 test_creation_keypath.keydb 隔离库），
覆盖指令 12 个导入场景、undo 链、CSP adopt/pin/reselect/decision/snapshot。
"""
import json

import pytest

from app.models.creation_pipeline import Authorship
from app.services import creation_pipeline as svc
from tests.test_creation_keypath import _all, _count, _one, keydb  # noqa: F401

__all__ = ["keydb"]


# ============================================================
# IMPORT DEEP WATER (§2): 12 scenarios, real services + real DB
# ============================================================

async def _imp_novel(keydb, tag):
    raw = keydb["raw"]
    nid = f"imp-{tag}"
    con = await raw()
    try:
        await con.execute("INSERT INTO novels (id, title) VALUES (?, ?)", (nid, tag))
        await con.commit()
    finally:
        await con.close()
    return nid


async def _imp_rev_count(raw, novel_id):
    return await _count(raw, "novel_revisions", "novel_id=?", (novel_id,))


async def _imp_contents(raw, novel_id):
    rows = await _all(raw, "SELECT scope, identity, content FROM import_documents "
                           "WHERE novel_id=? AND tombstone=0", (novel_id,))
    out = {}
    for r in rows:
        out.setdefault(r["scope"], {})[r["identity"]] = json.loads(r["content"] or "{}")
    return out


async def _imp_hash(raw, novel_id):
    return await svc.ImportApplyService.current_fingerprint(novel_id)


async def _imp_setup(keydb, tag, seed):
    """Seed user docs + establish genesis baseline. Returns (nid, baseline_docs)."""
    nid = await _imp_novel(keydb, tag)
    for scope, docs in seed.items():
        n = await svc.ImportApplyService.seed_documents(nid, scope, docs, "USER_CREATED")
        assert n == len(docs)
    res = await svc.ImportApplyService.establish_baseline(nid, sorted(seed), dict(seed))
    assert res["scopes"] == sorted(seed)
    base = {s: {k: dict(v) for k, v in docs.items()} for s, docs in seed.items()}
    return nid, base


class TestImportDeepWater:
    async def test_source_modified_accept_single_revision(self, keydb):
        raw = keydb["raw"]
        nid, base = await _imp_setup(keydb, "mod", {"outline": {"ch1": {"title": "A"}}})
        fp = await _imp_hash(raw, nid)
        incoming = {"outline": {"ch1": {"title": "B"}}}
        res = await svc.ImportApplyService.apply(
            nid, ["outline"],
            [{"scope": "outline", "identity": "ch1", "field": "title",
              "decision": "ACCEPT"}],
            base, incoming, fp, "k-mod-1")
        assert res["replayed"] is False
        assert res["revision_number"] == 1
        assert res["applied"] == [{"scope": "outline", "identity": "ch1",
                                   "field": "title", "type": "MODIFIED"}]
        assert (await _imp_contents(raw, nid))["outline"]["ch1"]["title"] == "B"
        assert await _imp_rev_count(raw, nid) == 1
        # baseline advanced for outline
        rows = await _all(raw, "SELECT scope, current_fingerprint FROM import_bases "
                               "WHERE novel_id=? ORDER BY baseline_version", (nid,))
        assert '"outline"' in rows[-1]["scope"]

    async def test_source_added_and_silent_missing_kept_then_explicit_deleted(self, keydb):
        raw = keydb["raw"]
        nid, base = await _imp_setup(keydb, "add", {"outline": {"ch1": {"title": "A"}}})
        fp = await _imp_hash(raw, nid)
        # source adds ch2
        res = await svc.ImportApplyService.apply(
            nid, ["outline"],
            [{"scope": "outline", "identity": "ch2", "field": "",
              "decision": "ACCEPT"}],
            base, {"outline": {"ch1": {"title": "A"}, "ch2": {"title": "N"}}},
            fp, "k-add-1")
        assert res["revision_number"] == 1
        docs = await _imp_contents(raw, nid)
        assert docs["outline"]["ch2"]["title"] == "N"
        origin = await _all(raw, "SELECT origin FROM import_documents WHERE novel_id=? "
                                 "AND scope='outline' AND identity='ch2'", (nid,))
        assert origin[0]["origin"] == "IMPORTED"
        # silent missing in next incoming => kept, no new revision
        base2 = await _imp_contents(raw, nid)
        fp2 = await _imp_hash(raw, nid)
        res2 = await svc.ImportApplyService.apply(
            nid, ["outline"], [],
            {"outline": base2["outline"]},
            {"outline": {"ch1": {"title": "A"}}},
            fp2, "k-add-2")
        assert res2["revision_number"] == 0  # no-op: no revision
        assert (await _imp_contents(raw, nid))["outline"]["ch2"]["title"] == "N"
        assert await _imp_rev_count(raw, nid) == 1
        # explicit delete + accept => tombstone (row kept), +1 revision
        base3 = await _imp_contents(raw, nid)
        fp3 = await _imp_hash(raw, nid)
        res3 = await svc.ImportApplyService.apply(
            nid, ["outline"],
            [{"scope": "outline", "identity": "ch2", "field": "",
              "decision": "ACCEPT"}],
            {"outline": base3["outline"]},
            {"outline": {"ch1": {"title": "A"},
                         "ch2": {"__explicit_delete__": True}}},
            fp3, "k-add-3")
        assert res3["applied"][0]["type"] == "EXPLICIT_DELETE"
        tomb = await _all(raw, "SELECT tombstone FROM import_documents WHERE novel_id=? "
                               "AND scope='outline' AND identity='ch2'", (nid,))
        assert tomb[0]["tombstone"] == 1  # soft delete, row preserved
        assert "ch2" not in (await _imp_contents(raw, nid))["outline"]
        assert await _imp_rev_count(raw, nid) == 2

    async def test_user_added_source_deleted_protected(self, keydb):
        raw = keydb["raw"]
        nid, base = await _imp_setup(
            keydb, "uadd", {"outline": {"chU": {"title": "mine"}}})
        fp = await _imp_hash(raw, nid)
        # incoming silently drops chU => USER_CREATED protected, no revision
        res = await svc.ImportApplyService.apply(
            nid, ["outline"], [], base, {"outline": {}}, fp, "k-uadd-1")
        assert res["revision_number"] == 0
        assert (await _imp_contents(raw, nid))["outline"]["chU"]["title"] == "mine"
        assert await _imp_rev_count(raw, nid) == 0

    async def test_user_deleted_source_modified_no_restore(self, keydb):
        raw = keydb["raw"]
        nid, base = await _imp_setup(keydb, "udel", {"outline": {"ch1": {"title": "A"}}})
        await svc.ImportApplyService.delete_document(nid, "outline", "ch1")
        fp = await _imp_hash(raw, nid)
        # incoming still carries modified ch1 => CONFLICT(USER_DELETED); ACCEPT keeps deleted
        res = await svc.ImportApplyService.apply(
            nid, ["outline"],
            [{"scope": "outline", "identity": "ch1", "field": "",
              "decision": "ACCEPT"}],
            base, {"outline": {"ch1": {"title": "B"}}}, fp, "k-udel-1")
        assert res["revision_number"] == 0  # kept deleted: no effective change
        assert "ch1" not in (await _imp_contents(raw, nid)).get("outline", {})
        # ledger recorded the ACCEPT decision even though nothing applied
        decs = await _all(raw, "SELECT decision FROM import_decisions WHERE novel_id=? "
                               "AND object_identity='ch1'", (nid,))
        assert decs and decs[0]["decision"] == "ACCEPT"

    async def test_both_modify_same_field_reject_keeps_novel(self, keydb):
        raw = keydb["raw"]
        nid, base = await _imp_setup(keydb, "conf", {"outline": {"ch1": {"title": "A"}}})
        await svc.ImportApplyService.apply_user_edit(nid, "outline", "ch1", {"title": "A-user"})
        h0rows = await _all(raw, "SELECT novel_state_hash FROM novels WHERE id=?", (nid,))
        h0 = h0rows[0]["novel_state_hash"]
        fp = await _imp_hash(raw, nid)
        res = await svc.ImportApplyService.apply(
            nid, ["outline"],
            [{"scope": "outline", "identity": "ch1", "field": "title",
              "decision": "REJECT", "reason": "keep mine"}],
            base, {"outline": {"ch1": {"title": "A-src"}}}, fp, "k-conf-1")
        assert res["revision_number"] == 0
        assert (await _imp_contents(raw, nid))["outline"]["ch1"]["title"] == "A-user"
        h1 = (await _all(raw, "SELECT novel_state_hash FROM novels WHERE id=?", (nid,)))[0]["novel_state_hash"]
        assert h0 == h1  # formal novel untouched
        assert await _imp_rev_count(raw, nid) == 0
        decs = await _all(raw, "SELECT decision, decision_reason FROM import_decisions "
                               "WHERE novel_id=?", (nid,))
        assert decs[0]["decision"] == "REJECT" and "keep mine" in decs[0]["decision_reason"]

    async def test_baseline_partial_advance(self, keydb):
        raw = keydb["raw"]
        seed = {"outline": {"ch1": {"title": "A"}}, "world": {"w1": {"rule": "R1"}}}
        nid, base = await _imp_setup(keydb, "part", seed)
        before = await _all(raw, "SELECT baseline_version, scope, current_fingerprint "
                                 "FROM import_bases WHERE novel_id=? ORDER BY baseline_version",
                            (nid,))
        world_before = [(r["baseline_version"], r["current_fingerprint"]) for r in before
                        if '"world"' in r["scope"]]
        assert world_before, "genesis must cover world"
        fp = await _imp_hash(raw, nid)
        incoming = {"outline": {"ch1": {"title": "B"}}, "world": {"w1": {"rule": "R2"}}}
        res = await svc.ImportApplyService.apply(
            nid, ["outline"],  # approve outline ONLY
            [{"scope": "outline", "identity": "ch1", "field": "title",
              "decision": "ACCEPT"}],
            base, incoming, fp, "k-part-1")
        assert res["revision_number"] == 1
        docs = await _imp_contents(raw, nid)
        assert docs["outline"]["ch1"]["title"] == "B"
        assert docs["world"]["w1"]["rule"] == "R1"  # unapproved scope untouched
        after = await _all(raw, "SELECT baseline_version, scope, current_fingerprint "
                                "FROM import_bases WHERE novel_id=? ORDER BY baseline_version",
                           (nid,))
        world_after = [(r["baseline_version"], r["current_fingerprint"]) for r in after
                       if '"world"' in r["scope"]]
        assert world_after == world_before  # world baseline NOT advanced
        outline_rows = [r for r in after if '"outline"' in r["scope"]]
        assert len(outline_rows) > len([r for r in before if '"outline"' in r["scope"]])

    async def test_replay_no_second_change(self, keydb):
        raw = keydb["raw"]
        nid, base = await _imp_setup(keydb, "replay", {"outline": {"ch1": {"title": "A"}}})
        fp = await _imp_hash(raw, nid)
        kw = dict(novel_id=nid, approved_scopes=["outline"],
                  decisions=[{"scope": "outline", "identity": "ch1", "field": "title",
                              "decision": "ACCEPT"}],
                  baseline_docs=base,
                  incoming_docs={"outline": {"ch1": {"title": "B"}}},
                  expected_current_fingerprint=fp, idempotency_key="k-replay-1")
        r1 = await svc.ImportApplyService.apply(**kw)
        assert r1["replayed"] is False and r1["revision_number"] == 1
        r2 = await svc.ImportApplyService.apply(**kw)
        assert r2["replayed"] is True
        assert r2["revision_id"] == r1["revision_id"]
        assert await _imp_rev_count(raw, nid) == 1

    async def test_cross_novel_decision_rejected(self, keydb):
        raw = keydb["raw"]
        nid_a, base_a = await _imp_setup(keydb, "xa", {"outline": {"ch1": {"title": "A"}}})
        nid_b, _ = await _imp_setup(keydb, "xb", {"outline": {"ch9": {"title": "Z"}}})
        fp = await _imp_hash(raw, nid_a)
        try:
            await svc.ImportApplyService.apply(
                nid_a, ["outline"],
                [{"scope": "outline", "identity": "ch9", "field": "title",
                  "decision": "ACCEPT", "novel_id": nid_b}],
                base_a, {"outline": {"ch1": {"title": "A"}}}, fp, "k-xa-1")
            raise AssertionError("cross-novel decision must be rejected")
        except svc.ScopeError:
            pass
        assert await _imp_rev_count(raw, nid_a) == 0
        assert await _imp_rev_count(raw, nid_b) == 0

    async def test_stale_cas_rejected_zero_writes(self, keydb):
        raw = keydb["raw"]
        nid, base = await _imp_setup(keydb, "stale", {"outline": {"ch1": {"title": "A"}}})
        stale_fp = await _imp_hash(raw, nid)
        await svc.ImportApplyService.apply_user_edit(nid, "outline", "ch1", {"title": "A2"})
        try:
            await svc.ImportApplyService.apply(
                nid, ["outline"],
                [{"scope": "outline", "identity": "ch1", "field": "title",
                  "decision": "ACCEPT"}],
                base, {"outline": {"ch1": {"title": "B"}}}, stale_fp, "k-stale-1")
            raise AssertionError("stale CAS must be rejected")
        except svc.CASConflict:
            pass
        assert (await _imp_contents(raw, nid))["outline"]["ch1"]["title"] == "A2"
        assert await _imp_rev_count(raw, nid) == 0

    async def test_tampered_baseline_rejected(self, keydb):
        raw = keydb["raw"]
        nid, base = await _imp_setup(keydb, "tamp", {"outline": {"ch1": {"title": "A"}}})
        fp = await _imp_hash(raw, nid)
        evil_base = {"outline": {"ch1": {"title": "EVIL"}}}
        try:
            await svc.ImportApplyService.apply(
                nid, ["outline"],
                [{"scope": "outline", "identity": "ch1", "field": "title",
                  "decision": "ACCEPT"}],
                evil_base, {"outline": {"ch1": {"title": "B"}}}, fp, "k-tamp-1")
            raise AssertionError("tampered baseline must be rejected")
        except svc.CASConflict:
            pass
        assert await _imp_rev_count(raw, nid) == 0

    async def test_unknown_decision_target_rejected(self, keydb):
        raw = keydb["raw"]
        nid, base = await _imp_setup(keydb, "unkt", {"outline": {"ch1": {"title": "A"}}})
        fp = await _imp_hash(raw, nid)
        try:
            await svc.ImportApplyService.apply(
                nid, ["outline"],
                [{"scope": "outline", "identity": "ghost", "field": "",
                  "decision": "ACCEPT"}],
                base, {"outline": {"ch1": {"title": "A"}}}, fp, "k-unkt-1")
            raise AssertionError("unknown decision target must be rejected")
        except svc.ScopeError:
            pass

    async def test_double_baseline_establish_rejected(self, keydb):
        nid, base = await _imp_setup(keydb, "dbl", {"outline": {"ch1": {"title": "A"}}})
        try:
            await svc.ImportApplyService.establish_baseline(nid, ["outline"], base)
            raise AssertionError("second establish must be rejected")
        except svc.CASConflict:
            pass


# ============================================================
# HISTORY / UNDO (§8/§104)
# ============================================================

class TestUndoHistory:
    async def _two_revs(self, keydb, tag):
        raw = keydb["raw"]
        nid, base = await _imp_setup(keydb, tag, {"outline": {"ch1": {"title": "A"}}})
        fp = await _imp_hash(raw, nid)
        r1 = await svc.ImportApplyService.apply(
            nid, ["outline"],
            [{"scope": "outline", "identity": "ch1", "field": "title", "decision": "ACCEPT"}],
            base, {"outline": {"ch1": {"title": "B"}}}, fp, f"k-{tag}-1")
        assert r1["revision_number"] == 1
        base2 = await _imp_contents(raw, nid)
        fp2 = await _imp_hash(raw, nid)
        r2 = await svc.ImportApplyService.apply(
            nid, ["outline"],
            [{"scope": "outline", "identity": "ch1", "field": "title", "decision": "ACCEPT"}],
            base2, {"outline": {"ch1": {"title": "C"}}}, fp2, f"k-{tag}-2")
        assert r2["revision_number"] == 2
        return nid

    async def test_undo_creates_new_revision_with_old_content(self, keydb):
        raw = keydb["raw"]
        nid = await self._two_revs(keydb, "undo")
        v1 = await _all(raw, "SELECT content_hash FROM novel_revisions WHERE novel_id=? "
                             "AND revision_number=1", (nid,))
        v2 = await _all(raw, "SELECT content_hash FROM novel_revisions WHERE novel_id=? "
                             "AND revision_number=2", (nid,))
        res = await svc.UndoService.undo_to_revision(nid, 1, 2, actor="tester",
                                                     idempotency_key="k-undo-op-1")
        assert res["replayed"] is False and res["revision_number"] == 3
        # V1/V2 immutable
        assert (await _all(raw, "SELECT content_hash FROM novel_revisions WHERE novel_id=? "
                                "AND revision_number=1", (nid,)))[0] == v1[0]
        assert (await _all(raw, "SELECT content_hash FROM novel_revisions WHERE novel_id=? "
                                "AND revision_number=2", (nid,)))[0] == v2[0]
        # V3 carries V1 content
        assert (await _imp_contents(raw, nid))["outline"]["ch1"]["title"] == "B"
        # event logged
        evs = await _all(raw, "SELECT action FROM events WHERE aggregate_id=? "
                              "AND action='UNDO'", (nid,))
        assert len(evs) == 1

    async def test_undo_tombstones_post_target_creations(self, keydb):
        raw = keydb["raw"]
        nid = await self._two_revs(keydb, "undotomb")
        # create chX after rev2 via user channel, then undo to rev1
        await svc.ImportApplyService.seed_documents(nid, "outline", {"chX": {"title": "new"}})
        assert "chX" in (await _imp_contents(raw, nid))["outline"]
        res = await svc.UndoService.undo_to_revision(nid, 1, 2, actor="t")
        assert res["revision_number"] == 3
        assert "chX" not in (await _imp_contents(raw, nid))["outline"]
        row = await _all(raw, "SELECT tombstone FROM import_documents WHERE novel_id=? "
                              "AND scope='outline' AND identity='chX'", (nid,))
        assert row[0]["tombstone"] == 1  # soft, recoverable, row preserved

    async def test_undo_stale_expected_rejected(self, keydb):
        nid = await self._two_revs(keydb, "undostale")
        try:
            await svc.UndoService.undo_to_revision(nid, 1, 1, actor="t")
            raise AssertionError("stale expected revision must be rejected")
        except svc.CASConflict:
            pass

    async def test_undo_unknown_target_rejected(self, keydb):
        nid = await self._two_revs(keydb, "undounk")
        try:
            await svc.UndoService.undo_to_revision(nid, 99, 2, actor="t")
            raise AssertionError("unknown target must be rejected")
        except svc.ScopeError:
            pass

    async def test_undo_replay_idempotent(self, keydb):
        raw = keydb["raw"]
        nid = await self._two_revs(keydb, "undoreplay")
        r1 = await svc.UndoService.undo_to_revision(nid, 1, 2, actor="t",
                                                    idempotency_key="k-undo-op-r")
        r2 = await svc.UndoService.undo_to_revision(nid, 1, 2, actor="t",
                                                    idempotency_key="k-undo-op-r")
        assert r2["replayed"] is True and r2["revision_id"] == r1["revision_id"]
        assert await _imp_rev_count(raw, nid) == 3


# ============================================================
# MUTATION CAS AUDIT (§4/§19)
# ============================================================

class TestMutationCAS:
    async def _draft(self, keydb, tag):
        d = await svc.CreationDraftService.create(f"u-{tag}", tag)
        return d.id

    async def test_adopt_happy_replay_and_stale(self, keydb):
        from app.models.creation_pipeline import Artifact
        raw = keydb["raw"]
        did = await self._draft(keydb, "adopt")
        art = Artifact(draft_id=did, artifact_type="CANDIDATE", title="idea-A")
        await svc.ArtifactService.create(art)
        rev = await svc.ArtifactRevisionService.create_revision(
            artifact_id=art.id, content_json={"title": " adopted novel "},
            authorship=Authorship.AI_GENERATED)
        r1 = await svc.ArtifactAdoptService.adopt(
            art.id, rev.id, adopted_by="tester", idempotency_key="k-adopt-1")
        assert r1["replayed"] is False
        src = await _all(raw, "SELECT status FROM sources WHERE id=?", (r1["source_id"],))
        assert src[0]["status"] == "CONFIRMED"
        srev = await _all(raw, "SELECT confirmation_status FROM source_revisions "
                               "WHERE id=?", (r1["source_revision_id"],))
        assert srev[0]["confirmation_status"] == "CONFIRMED"
        # replay same key -> same binding, no second source
        r2 = await svc.ArtifactAdoptService.adopt(
            art.id, rev.id, adopted_by="tester", idempotency_key="k-adopt-1")
        assert r2["replayed"] is True and r2["source_id"] == r1["source_id"]
        assert await _count(raw, "sources", "draft_id=?", (did,)) == 1
        # stale expected revision after a newer artifact revision -> 409 path
        rev2 = await svc.ArtifactRevisionService.create_revision(
            artifact_id=art.id, content_json={"title": "v2"},
            authorship=Authorship.AI_GENERATED, parent_ids=[rev.id])
        try:
            await svc.ArtifactAdoptService.adopt(art.id, rev.id, adopted_by="t")
            raise AssertionError("stale artifact revision must be rejected")
        except svc.CASConflict:
            pass
        assert rev2 is not None

    async def test_pin_cas_and_reselect(self, keydb):
        from app.models.creation_pipeline import Source, SourceType
        raw = keydb["raw"]
        did = await self._draft(keydb, "pin")
        src = Source(draft_id=did, source_type=SourceType.INSPIRATION,
                     raw_content="x", title="t")
        await svc.SourceService.create(src)
        rev1 = await svc.RevisionService.create_revision(
            source_id=src.id, content_json={"v": 1})
        ss = await svc.SourceSetService.create(did, "S")
        await svc.SourceSetService.add_source(ss.id, src.id, rev1.id)
        gen = (await svc.SourceSetService.get(ss.id)).generation
        # stale pin -> 409
        try:
            await svc.SourceSetService.pin_revision_cas(ss.id, src.id, gen + 99)
            raise AssertionError("stale pin must be rejected")
        except svc.CASConflict:
            pass
        gen2 = await svc.SourceSetService.pin_revision_cas(ss.id, src.id, gen)
        assert gen2 == gen + 1
        # reselect historical revision as new row, history kept
        rev2 = await svc.RevisionService.create_revision(
            source_id=src.id, content_json={"v": 2}, parent_ids=[rev1.id])
        gen3 = await svc.SourceSetService.reselect_revision(
            ss.id, src.id, rev1.id, gen2)
        assert gen3 == gen2 + 1
        rows = await _all(raw, "SELECT active, selected_revision_id FROM "
                               "source_set_memberships WHERE source_set_id=? "
                               "ORDER BY added_at", (ss.id,))
        assert len(rows) == 2
        assert rows[0]["active"] == 0 and rows[1]["active"] == 1
        assert rows[1]["selected_revision_id"] == rev1.id
        assert rev2 is not None
        # stale reselect -> 409, nothing written
        try:
            await svc.SourceSetService.reselect_revision(ss.id, src.id, rev2.id, gen2)
            raise AssertionError("stale reselect must be rejected")
        except svc.CASConflict:
            pass
        assert await _count(raw, "source_set_memberships",
                            "source_set_id=?", (ss.id,)) == 2

    async def test_double_integration_decision_rejected(self, keydb):
        from app.models.creation_pipeline import (
            ConflictSeverity, IntegrationDecision, Source, SourceType)
        did = await self._draft(keydb, "dbldec")
        check = await svc.ConflictCheckService.create_check(did)
        c = await svc.ConflictCheckService.add_conflict(
            check.id, ConflictSeverity.BLOCKING, "clash", "outline")
        d1 = IntegrationDecision(
            conflict_id=c.id, conflict_check_id=check.id,
            snapshot_build_fingerprint="fp", selected_outcome="A",
            affected_scope="outline", user_action="choose-a")
        await svc.IntegrationDecisionService.create(d1)
        d2 = IntegrationDecision(
            conflict_id=c.id, conflict_check_id=check.id,
            snapshot_build_fingerprint="fp", selected_outcome="B",
            affected_scope="outline", user_action="choose-b")
        try:
            await svc.IntegrationDecisionService.create(d2)
            raise AssertionError("second decision on resolved conflict must be rejected")
        except svc.CASConflict:
            pass

    async def test_snapshot_stale_generation_rejected(self, keydb):
        from app.models.creation_pipeline import (
            IntegrationSnapshot, Source, SourceType)
        raw = keydb["raw"]
        did = await self._draft(keydb, "snapcas")
        src = Source(draft_id=did, source_type=SourceType.INSPIRATION,
                     raw_content="x", title="t")
        await svc.SourceService.create(src)
        rev = await svc.RevisionService.create_revision(
            source_id=src.id, content_json={"v": 1})
        ss = await svc.SourceSetService.create(did, "S")
        await svc.SourceSetService.add_source(ss.id, src.id, rev.id)
        gen = (await svc.SourceSetService.get(ss.id)).generation
        from app.models.creation_pipeline import compute_hash as _h
        snap = IntegrationSnapshot(
            draft_id=did, source_set_generation=gen, source_set_id=ss.id,
            build_set_fingerprint="fp", revision_set=[rev.id],
            final_result_json={"seed": "x"}, final_content_hash=_h({"seed": "x"}),
            content="c")
        # move generation first, then stale create must fail
        await svc.SourceSetService.add_source(ss.id, src.id, rev.id)
        try:
            await svc.SnapshotService.create(snap, expected_source_set_generation=gen)
            raise AssertionError("stale snapshot generation must be rejected")
        except svc.CASConflict:
            pass
        assert await _count(raw, "integration_snapshots", "draft_id=?", (did,)) == 0
