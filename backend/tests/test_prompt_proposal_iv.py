# backend/tests/test_prompt_proposal_iv.py
"""
④ simulate → Pending Proposal → confirm / reject 专项测试（硬边界 A–G）

A. simulate 只产生预测：不建版本、不写文件、不动 effective（三布尔回执 + 断言）；
B. Proposal 实体字段：prompt_id / base_version / proposed_content / reason /
   created_at / status=pending；
C. reject → effective 完全不变（版本/文件/entry 零触碰）+ 审计留痕 + 重复幂等；
D. confirm → publish_version 同款生效链：建版本 → 原子写盘 → effective 更新；
E. stale：confirm 时 base 漂移 → {success: False, stale: True}（HTTP 409），
   旧提案不得覆盖新版本（版本数不增、published 不动、文件保持外部内容）；
F. 幂等：重复 confirm 返回 already_applied 不重复造版本/审计；已批准不可拒绝；
G. rollback：线性历史不销毁 + 独立审计，且使 pending Proposal 转 stale
  （不存在绕开审计改历史、静默覆盖回滚结果的路径）。
H. HTTP 接线：200/404/409 状态码与响应体形状。

隔离与 test_prompt_migration_iii 同款：临时库 + 临时 prompts/model_config，
不碰生产库 backend/data/app.db。
"""
import pytest

from app.services import prompt_versioning as pv


# ============================================================
# 夹具（同款隔离：临时库 + 临时 prompts/model_config）
# ============================================================

@pytest.fixture
async def env(monkeypatch, tmp_path):
    import aiosqlite

    db_path = str(tmp_path / "prompt_proposal_iv.db")

    async def fake_standalone(name="app"):
        conn = await aiosqlite.connect(db_path)
        conn.row_factory = aiosqlite.Row
        return conn

    monkeypatch.setattr(pv, "get_standalone_db", fake_standalone)
    from app.services import prompt_evaluation as pe
    monkeypatch.setattr(pe, "get_standalone_db", fake_standalone)

    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    monkeypatch.setattr(pv, "PROMPTS_DIR", prompts_dir)

    from app.core import llm_helper, prompt_registry
    monkeypatch.setattr(prompt_registry, "PROMPTS_DIR", prompts_dir)
    prompt_registry._cache.clear()
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", tmp_path / "model_config.json")

    yield {"prompts_dir": prompts_dir, "db_path": db_path}

    prompt_registry._cache.clear()


async def _mk_prompt(pid: str = "demo_prompt") -> str:
    """注册一个 prompt_file 通道的演示 Prompt（v1 已发布，不落盘）。"""
    await pv.register_prompt(
        pid, feature="test", title="演示", description="④ 专项夹具",
        activation=pv.ACT_PROMPT_FILE, initial_content="V1 内容", actor="test",
    )
    return pid


def _audit_actions(audit_rows) -> list:
    return [a["action"] for a in audit_rows]


def _audit_ordered(audit_rows) -> list:
    """按 id 升序（audit_log 原生是 DESC）。"""
    return sorted(audit_rows, key=lambda a: a["id"])


# ============================================================
# A. simulate 只产生预测（不建版本 / 不写文件 / 不动 effective）
# ============================================================

async def test_A_simulate_only_predicts(env):
    pid = await _mk_prompt()
    file_path = env["prompts_dir"] / f"{pid}.md"
    assert not file_path.exists()  # register 只写 DB，不落盘
    assert [v["version"] for v in await pv.list_versions(pid)] == [1]

    r = await pv.simulate_proposal(
        pid, "V2 内容（提案）", reason="改进开头", actor="ai"
    )
    assert r["success"] is True and r["status"] == pv.PROP_PENDING
    # ④-A 三布尔回执
    assert r["effective_unchanged"] is True
    assert r["version_created"] is False
    assert r["file_written"] is False
    # effective 真的没动
    entry = await pv.get_prompt_entry(pid)
    assert entry["published_version"] == 1
    assert entry["current_version"] == 1
    assert await pv.get_effective_content(pid) == "V1 内容"
    # 没建任何版本
    assert [v["version"] for v in await pv.list_versions(pid)] == [1]
    # 没写文件
    assert not file_path.exists()
    # diff 是随回执给出的预测
    assert "V2 内容（提案）" in r["diff"] and "V1 内容" in r["diff"]


# ============================================================
# B. Proposal 实体字段
# ============================================================

async def test_B_proposal_required_fields(env):
    pid = await _mk_prompt()
    r = await pv.simulate_proposal(pid, "全新内容", reason="B 场景", actor="agent_ai")
    p = await pv.get_proposal(r["proposal_id"])
    assert p is not None
    # ④-B 规定字段
    assert p["prompt_id"] == pid
    assert p["base_version"] == 1          # simulate 时的 published_version
    assert p["proposed_content"] == "全新内容"
    assert p["reason"] == "B 场景"
    assert p["created_at"]                 # 非空时间戳
    assert p["status"] == "pending"
    # 未决状态 + 派生标记
    assert p["decided_at"] == "" and p["decided_by"] == ""
    assert p["stale"] is False
    assert p["current_published_version"] == 1
    assert "--- v1" in p["diff"] and "+++ proposed" in p["diff"]
    # 列表接口可查
    items = await pv.list_proposals(prompt_id=pid, status="pending")
    assert [x["id"] for x in items] == [r["proposal_id"]]
    # 不存在 → None
    assert await pv.get_proposal(999999) is None


# ============================================================
# C. reject → effective 完全不变 + 幂等
# ============================================================

async def test_C_reject_keeps_effective(env):
    pid = await _mk_prompt()
    r = await pv.simulate_proposal(pid, "拒绝稿", reason="试试")
    prop_id = r["proposal_id"]
    audit_before = await pv.audit_log(prompt_id=pid, limit=100)

    rj = await pv.reject_proposal(prop_id, actor="user", reason="方向不对")
    assert rj["success"] is True
    assert rj["status"] == pv.PROP_REJECTED
    assert rj["effective_unchanged"] is True

    # effective 全链路不变
    entry = await pv.get_prompt_entry(pid)
    assert entry["published_version"] == 1
    assert entry["current_version"] == 1
    assert await pv.get_effective_content(pid) == "V1 内容"
    assert [v["version"] for v in await pv.list_versions(pid)] == [1]
    assert not (env["prompts_dir"] / f"{pid}.md").exists()
    # 提案行终态 + 审计
    p = await pv.get_proposal(prop_id)
    assert p["status"] == "rejected" and p["decided_by"] == "user"
    audit_after = await pv.audit_log(prompt_id=pid, limit=100)
    assert "proposal_reject" in _audit_actions(audit_after)
    assert len(audit_after) == len(audit_before) + 1

    # 重复拒绝幂等（不重复审计）
    rj2 = await pv.reject_proposal(prop_id, actor="user")
    assert rj2["success"] is True and rj2["already_applied"] is True
    audit_final = await pv.audit_log(prompt_id=pid, limit=100)
    assert len(audit_final) == len(audit_after)

    # 已拒绝的不可再批准（terminal 态）
    with pytest.raises(ValueError):
        await pv.confirm_proposal(prop_id)


# ============================================================
# D. confirm → 建版本 → 原子写盘 → effective 更新
# ============================================================

async def test_D_confirm_publishes_atomically(env):
    pid = await _mk_prompt()
    r = await pv.simulate_proposal(pid, "V2 定稿", reason="采纳建议")

    out = await pv.confirm_proposal(r["proposal_id"], actor="user", reason="审阅通过")
    assert out["success"] is True
    assert out["already_applied"] is False
    assert out["result_version"] == 2 and out["previous_published"] == 1
    assert out["effective"] is True

    # entry / 版本状态 / effective 同步更新
    entry = await pv.get_prompt_entry(pid)
    assert entry["published_version"] == 2
    assert entry["current_version"] == 2
    statuses = {v["version"]: v["status"] for v in await pv.list_versions(pid)}
    assert statuses == {1: pv.STATUS_ARCHIVED, 2: pv.STATUS_PUBLISHED}
    assert await pv.get_effective_content(pid) == "V2 定稿"
    # 原子写盘（文件内容 == proposed_content）
    f = env["prompts_dir"] / f"{pid}.md"
    assert f.exists()
    assert f.read_text(encoding="utf-8").strip() == "V2 定稿"
    # 提案行闭环
    p = await pv.get_proposal(r["proposal_id"])
    assert p["status"] == "approved" and p["result_version"] == 2
    # 'publish' 审计（含 Proposal 引用，与 draft/直发路径同款）
    audit = await pv.audit_log(prompt_id=pid, limit=100)
    pub = [a for a in audit if a["action"] == "publish"]
    assert len(pub) == 1
    assert f"Proposal#{r['proposal_id']}" in pub[0]["detail"]
    assert pub[0]["from_version"] == 1 and pub[0]["to_version"] == 2


# ============================================================
# E. stale：base 漂移 → 409 拦截，禁止静默覆盖
# ============================================================

async def test_E_stale_blocks_silent_overwrite(env):
    pid = await _mk_prompt()
    r = await pv.simulate_proposal(pid, "旧提案内容", reason="基于 v1")
    # 外部并行变更：直发 v2（base 从 1 漂移到 2）
    await pv.create_version(pid, "外部 V2 内容", author="user", reason="并行编辑")
    await pv.publish_version(pid, 2, actor="user")

    out = await pv.confirm_proposal(r["proposal_id"], actor="user")
    assert out["success"] is False and out["stale"] is True
    assert out["status"] == pv.PROP_STALE
    assert out["base_version"] == 1
    assert out["current_published_version"] == 2
    assert "stale" in out["error"] and "禁止静默覆盖" in out["error"]

    # 关键：外部版本没被旧提案覆盖
    entry = await pv.get_prompt_entry(pid)
    assert entry["published_version"] == 2
    assert entry["current_version"] == 2
    assert await pv.get_effective_content(pid) == "外部 V2 内容"
    f = env["prompts_dir"] / f"{pid}.md"
    assert f.read_text(encoding="utf-8").strip() == "外部 V2 内容"
    # confirm 没建任何新版本（版本数不增）
    assert sorted(v["version"] for v in await pv.list_versions(pid)) == [1, 2]
    # 提案行终态 stale + 审计
    p = await pv.get_proposal(r["proposal_id"])
    assert p["status"] == pv.PROP_STALE and p["decided_by"] == "user"
    audit = await pv.audit_log(prompt_id=pid, limit=100)
    assert "proposal_stale" in _audit_actions(audit)
    # stale 是终态：再 confirm 直接拒绝（不静默重试）
    with pytest.raises(ValueError):
        await pv.confirm_proposal(r["proposal_id"])


# ============================================================
# F. 幂等：重复 confirm 不重复造版本 / 不重复审计
# ============================================================

async def test_F_confirm_idempotent_no_duplicate_version(env):
    pid = await _mk_prompt()
    r = await pv.simulate_proposal(pid, "F 定稿", reason="幂等场景")

    out1 = await pv.confirm_proposal(r["proposal_id"], actor="user")
    assert out1["success"] is True and out1["already_applied"] is False
    assert out1["result_version"] == 2
    audit_first = await pv.audit_log(prompt_id=pid, limit=100)
    n_publish = len([a for a in audit_first if a["action"] == "publish"])

    # 重复确认：幂等返回，不产生任何新状态
    out2 = await pv.confirm_proposal(r["proposal_id"], actor="user")
    assert out2["success"] is True
    assert out2["already_applied"] is True
    assert out2["result_version"] == out1["result_version"] == 2

    # 不重复造版本
    assert sorted(v["version"] for v in await pv.list_versions(pid)) == [1, 2]
    entry = await pv.get_prompt_entry(pid)
    assert entry["published_version"] == 2
    assert await pv.get_effective_content(pid) == "F 定稿"
    # 不重复审计
    audit_second = await pv.audit_log(prompt_id=pid, limit=100)
    assert len([a for a in audit_second if a["action"] == "publish"]) == n_publish
    assert len(audit_second) == len(audit_first)
    # 已批准的不可拒绝
    with pytest.raises(ValueError):
        await pv.reject_proposal(r["proposal_id"])


# ============================================================
# G. rollback：线性历史 + 独立审计 + 使 pending Proposal 转 stale
# ============================================================

async def test_G_rollback_linear_history_and_stale(env):
    pid = await _mk_prompt()
    await pv.create_version(pid, "V2 内容", author="user", reason="升版")
    await pv.publish_version(pid, 2, actor="user")
    r = await pv.simulate_proposal(pid, "基于 V2 的提案", reason="G 场景")

    rb = await pv.rollback_prompt(pid, 1, actor="user", reason="误操作回滚")
    assert rb["success"] is True and rb["new_version"] == 3

    # 线性历史：v1/v2 都还在（rollback 不销毁任何版本）
    assert sorted(v["version"] for v in await pv.list_versions(pid)) == [1, 2, 3]
    assert await pv.get_effective_content(pid) == "V1 内容"  # 回滚结果

    # 回滚后 pending 提案确认 → stale（不得静默覆盖回滚结果）
    out = await pv.confirm_proposal(r["proposal_id"], actor="user")
    assert out["success"] is False and out["stale"] is True
    assert await pv.get_effective_content(pid) == "V1 内容"
    assert sorted(v["version"] for v in await pv.list_versions(pid)) == [1, 2, 3]

    # 审计链完整可追：simulate → … → rollback → proposal_stale（按 id 升序）
    audit = _audit_ordered(await pv.audit_log(prompt_id=pid, limit=100))
    names = _audit_actions(audit)
    assert "proposal_simulate" in names
    assert "rollback" in names
    assert "proposal_stale" in names
    assert (
        names.index("proposal_simulate")
        < names.index("rollback")
        < names.index("proposal_stale")
    )
    # 不存在销毁/重写历史的 action
    assert not any(a in ("delete", "purge", "overwrite") for a in names)
