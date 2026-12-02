from __future__ import annotations
import threading
from app.services.input_gate import understand
from app.services.recommendation import extract_preference, build_explanation
from app.services.recommendation.feedback import record_feedback
from app.services.preference_memory import gate_preference, clear_user, get_active_preferences
from app.services.preference_memory.confirmation import confirm_candidate, reject_candidate
from app.services.preference_memory.resilience import verify_recovery, with_retry
from app.services.preference_memory.audit import clear_audit, get_audit_trail, verify_lifecycle
from app.services.preference_memory.observability import clear_traces
from app.services.preference_memory.store import delete_preference, upsert_preference, is_revoked, get_preferences
from app.services.research.models import Candidate, FilterResult, FilterVerdict, Evidence
from app.services.research.ranking import rank_candidates

U = "test_resilience"

def setup_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)

def teardown_function(_):
    clear_user(U)
    clear_audit(U)
    clear_traces(U)

def _cand(title, snippet="都市 高武", url="https://www.qidian.com/book/1", metadata=None):
    c = Candidate(title=title, snippet=snippet, url=url, metadata=metadata or {})
    v = FilterVerdict(FilterResult.PASS, "ok")
    e = Evidence(claim=title, source_url=url, source_type="官方", supporting_text=snippet, confidence=0.95, evidence_type="FACT")
    return {"candidate": c, "verdict": v, "evidence": e}

def _make_candidate(value="都市高武"):
    gate = understand(f"我喜欢{value}")
    pref = extract_preference(gate, gate.normalized_text)
    if "category" not in pref.preferences:
        from app.services.recommendation.preference_extractor import PreferenceResult
        pref = PreferenceResult(source="explicit_preference", preferences={"category": value}, evidence="test", confidence=0.92)
    gate_preference(pref, f"我喜欢{value}", U)
    return list(pref.preferences.keys())[0], str(list(pref.preferences.values())[0])

# 1. duplicate confirm
def test_duplicate_confirm():
    k, v = _make_candidate()
    r1 = confirm_candidate(U, k, v)
    r2 = confirm_candidate(U, k, v)
    assert r1["ok"] is True and r2["ok"] is True
    assert len(get_active_preferences(U)) == 1
    trail = get_audit_trail(U, k, v)
    assert sum(1 for e in trail if e["action"] == "confirm") == 1

# 2. duplicate reject
def test_duplicate_reject():
    k, v = _make_candidate()
    r1 = reject_candidate(U, k, v)
    r2 = reject_candidate(U, k, v)
    assert r1["ok"] is True and r2["ok"] is True
    assert len(get_active_preferences(U)) == 0

# 3. duplicate revoke
def test_duplicate_revoke():
    k, v = _make_candidate()
    confirm_candidate(U, k, v)
    assert delete_preference(U, k, v) is True
    assert delete_preference(U, k, v) is True
    assert is_revoked(U, k, v) is True

# 4. duplicate feedback
def test_duplicate_feedback():
    r1 = record_feedback(U, "1", "喜欢", key="category", value="都市高武")
    r2 = record_feedback(U, "1", "喜欢", key="category", value="都市高武")
    assert r1["candidate"] is not None and r2["candidate"] is not None
    assert len(get_preferences(U, only_confirmed=False, include_expired=True)) == 1

# 5. concurrent confirm/revoke
def test_concurrent_confirm_revoke():
    k, v = _make_candidate()
    confirm_candidate(U, k, v)
    # 先 revoke，再并发 confirm（应阻断）与 revoke（幂等）
    delete_preference(U, k, v)
    results = []
    def do_confirm():
        results.append(confirm_candidate(U, k, v))
    threads = [threading.Thread(target=do_confirm) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(r["ok"] is False for r in results)
    assert is_revoked(U, k, v) is True
    assert len(get_active_preferences(U)) == 0

# 6. concurrent update/confirm
def test_concurrent_update_confirm():
    k, v = _make_candidate("都市高武")
    confirm_candidate(U, k, v)
    # 并发对新值 confirm（冲突应拦截，不产生双 active）
    upsert_preference(U, k, "玄幻", "explicit_preference", 0.9, confirmed=False, raw_query="t")
    results = []
    def do_confirm():
        results.append(confirm_candidate(U, k, "玄幻"))
    threads = [threading.Thread(target=do_confirm) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(r["ok"] is False for r in results)
    actives = [p for p in get_active_preferences(U) if p["key"] == k]
    assert len(actives) == 1 and actives[0]["value"] == "都市高武"

# 7. conflict race
def test_conflict_race():
    k, _ = _make_candidate("都市高武")
    confirm_candidate(U, k, "都市高武")
    upsert_preference(U, k, "玄幻", "explicit_preference", 0.9, confirmed=False, raw_query="t")
    upsert_preference(U, k, "仙侠", "explicit_preference", 0.9, confirmed=False, raw_query="t")
    r1 = confirm_candidate(U, k, "玄幻")
    r2 = confirm_candidate(U, k, "仙侠")
    # 至少其一被冲突拦截（若 r1 成功则 r2 必冲突；若 r1 被旧值拦截则两者皆拦截）
    assert (r1["ok"] is False) or (r2["ok"] is False)
    assert verify_lifecycle(U)["ok"] is True

# 8. revoked race
def test_revoked_race():
    k, v = _make_candidate()
    confirm_candidate(U, k, v)
    results = []
    def do_revoke():
        results.append(delete_preference(U, k, v))
    def do_confirm():
        results.append(confirm_candidate(U, k, v))
    threads = [threading.Thread(target=do_revoke), threading.Thread(target=do_confirm),
               threading.Thread(target=do_revoke), threading.Thread(target=do_confirm)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    # 终态合法：active 或 revoked 二选一；若 revoked 则永不再 active
    if is_revoked(U, k, v):
        assert len(get_active_preferences(U)) == 0
        assert confirm_candidate(U, k, v)["ok"] is False
    else:
        assert len(get_active_preferences(U)) == 1
    assert verify_lifecycle(U)["ok"] is True

# 9. partial DB failure（审计写入失败不得留半成功）
class _FailAuditConn:
    """代理连接：审计 INSERT 抛错，验证业务+审计原子回滚。"""

    def __init__(self, real):
        object.__setattr__(self, "_real", real)

    def execute(self, sql, *args, **kwargs):
        if isinstance(sql, str) and "INSERT INTO preference_audit" in sql:
            raise RuntimeError("audit fail")
        return object.__getattribute__(self, "_real").execute(sql, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_real"), name)


def test_partial_db_failure():
    k, v = _make_candidate()
    from app.services.preference_memory import store as _store
    import unittest.mock as _mock
    real_get_conn = _store._get_conn
    with _mock.patch.object(_store, "_get_conn", side_effect=lambda: _FailAuditConn(real_get_conn())):
        res = confirm_candidate(U, k, v)
    # 审计失败 → 整体回滚，不留半成功
    assert res["ok"] is False
    assert len(get_active_preferences(U)) == 0
    from app.services.preference_memory.confirmation import get_candidate_display
    assert get_candidate_display(U)[0]["status"] == "candidate"
    from app.services.preference_memory.audit import get_audit_trail
    assert not any(e["action"] == "confirm" for e in get_audit_trail(U, k, v))

# 10. audit failure（审计表缺失时 confirm 不得半成功）
def test_audit_failure():
    k, v = _make_candidate()
    from app.services.preference_memory import store as _store
    conn = _store._get_conn()
    try:
        conn.execute("DROP TABLE IF EXISTS preference_audit")
        conn.commit()
    finally:
        conn.close()
    # confirm 内部自建审计表，应仍成功且一致
    res = confirm_candidate(U, k, v)
    assert res["ok"] is True
    assert len(get_active_preferences(U)) == 1

# 11. retry idempotency
def test_retry_idempotency():
    k, v = _make_candidate()
    r = with_retry(lambda: confirm_candidate(U, k, v))
    assert r["ok"] is True
    r2 = with_retry(lambda: confirm_candidate(U, k, v))
    assert r2["ok"] is True
    from app.services.preference_memory.audit import get_audit_trail
    trail = get_audit_trail(U, k, v)
    assert sum(1 for e in trail if e["action"] == "confirm") == 1

# 12. restart recovery
def test_restart_recovery():
    k, v = _make_candidate()
    confirm_candidate(U, k, v)
    from app.services.preference_memory.store import init_db
    from app.services.preference_memory.audit import init_audit_db
    init_db()
    init_audit_db()
    from app.services.preference_memory.resilience import verify_recovery
    res = verify_recovery(U)
    assert res["ok"] is True
    assert len(get_active_preferences(U)) == 1

# 13. invalid transition
def test_invalid_transition():
    from app.services.preference_memory.audit import is_legal_transition
    assert is_legal_transition(None, "active") is False
    assert is_legal_transition("revoked", "active") is False
    assert is_legal_transition("rejected", "active") is False
    assert is_legal_transition("expired", "active") is False
    assert is_legal_transition("active", "candidate") is False
    assert is_legal_transition("candidate", "active") is True
    # 非法确认路径
    assert confirm_candidate(U, "category", "不存在")["ok"] is False

# 14. application isolation
def test_application_isolation():
    k, v = _make_candidate()
    from app.services.preference_memory.application import get_applicable_preferences
    assert len(get_applicable_preferences(U)) == 0  # candidate 不得应用
    delete_preference(U, k, v)  # candidate 直接 revoke
    assert len(get_applicable_preferences(U)) == 0

# 15. ranking invariant
def test_ranking_invariant():
    verified = [
        _cand("A", "都市 高武 热度 9000", "https://www.qidian.com/book/1", metadata={"heat": 9000, "has_structured": True}),
        _cand("B", "都市 高武 热度 1000", "https://www.qidian.com/book/2", metadata={"heat": 1000, "has_structured": True}),
    ]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    before = [(r["candidate"].title, r["ranking"].final_score, r["ranking"].rank, r["ranking"].source_label) for r in ranked]
    k, v = _make_candidate()
    confirm_candidate(U, k, v)
    delete_preference(U, k, v)
    confirm_candidate(U, k, v)
    ranked2 = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    after = [(r["candidate"].title, r["ranking"].final_score, r["ranking"].rank, r["ranking"].source_label) for r in ranked2]
    assert before == after

# 16. final_score invariant
def test_final_score_invariant():
    verified = [_cand("A", "都市 高武 热度 5000", "https://www.qidian.com/book/1", metadata={"heat": 5000, "has_structured": True})]
    ranked = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    s0 = ranked[0]["ranking"].final_score
    for _ in range(3):
        k, v = _make_candidate()
        confirm_candidate(U, k, v)
    ranked2 = rank_candidates(verified, "找都市高武", ["都市", "高武"])
    assert ranked2[0]["ranking"].final_score == s0

# 17. E2E recovery
def test_e2e_recovery():
    gate = understand("我喜欢都市高武")
    from app.services.recommendation import extract_preference
    pref = extract_preference(gate, gate.normalized_text)
    from app.services.preference_memory import gate_preference as _gate
    _gate(pref, gate.normalized_text, U)
    key = list(pref.preferences.keys())[0]
    val = str(list(pref.preferences.values())[0])
    with_retry(lambda: confirm_candidate(U, key, val))
    verified = [_cand("A"), _cand("B")]
    ranked = rank_candidates(verified, gate.normalized_text, ["都市"])
    from app.services.recommendation import align_preference_with_ranking, build_explanation
    aligned = align_preference_with_ranking(pref, ranked)
    expl = build_explanation(aligned[0]["candidate"], aligned[0]["ranking"], pref, gate)
    assert "用户明确偏好" in expl["preference_evidence"]
    from app.services.preference_memory.resilience import verify_recovery
    assert verify_recovery(U)["ok"] is True
    assert [x["candidate"].title for x in aligned] == [x["candidate"].title for x in ranked]
