# backend/tests/test_t337_skill_override_archive.py
"""T-337：所有技能都能改正文；内置技能只能停用、不能删除。

用户口径（2026-11-01，两条）：
  · 「所有技能都能改正文，取消内置/自定义决定权限的二分」
  · 「内置技能不能彻底删除，其他技能可以」

于是行为合同变成：
  · 内置技能改正文 ⇒ 写 skills/.overrides/<id>.md 覆盖层，**原文件逐字节不变**
    （升级/回滚不丢用户改动，也不会把出厂正文改脏）；恢复默认 = 删掉覆盖层；
  · 内置技能删除 ⇒ 后端硬拒（4xx），只给「停用」（搬进 skills/.archived/，可恢复）；
  · 我的技能改正文 ⇒ 直接改自己的 SKILL.md；删除 ⇒ 真删文件；
  · 停用/停用恢复都要让 get_prompt 走得通：读不到就回落代码内联默认，绝不返回空串。

覆盖 a–l：
  a 内置改正文 → get_prompt 返回覆盖版，原文件 sha256 未变
  b 恢复默认 → get_prompt 回到原版，覆盖层被清除
  c 覆盖层留痕（谁 / 何时 / 原版 sha256 / revision 递增）+ 修改记录
  d 内置停用 → 不在启用列表、get_prompt 走内联兜底且不报错
  e 停用后恢复 → 回到可用（覆盖层一并回来）
  f 我的技能删除 → 文件消失、列表不再出现、get_prompt 走兜底
  g 内置技能删除（绕过界面直接调接口 + 直接调 curator）→ 必须被拒，文件仍在
  h 我的技能改正文 → 改的是自己的文件，不产生覆盖层
  i 停用内置技能后，受影响的端点逐个实测不出 5xx
  j 列表标签：来源归一到「内置 / 我的 / 自动学习」+ 已修改标记 + 可不可删
  k 迁移技能（frontmatter type: custom 但在产品清单里）也算内置、也删不掉
  l 停用的技能包不会被 prompt_versioning 当成生效提示词登记
"""
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import aiosqlite
import pytest
from fastapi import HTTPException

from app.api import skill_api
from app.core import prompt_registry
from app.core import skill_curator as curator_mod
from app.core.skill_curator import SkillCurator, is_builtin_skill, read_override

ALPHA_BODY = "ALPHA 出厂正文：你是一位结构编辑。"
BETA_BODY = "BETA 迁移技能正文：信息分流降问答。"
MINE_BODY = "MINE 我自己写的正文。"


def _skill_md(name: str, body: str, type_line: str = "") -> str:
    head = [f"name: {name}", "description: 测试用技能"]
    if type_line:
        head.append(type_line)
    return "---\n" + "\n".join(head) + "\n---\n\n" + body + "\n"


@pytest.fixture()
async def skill_env(tmp_path, monkeypatch):
    """临时技能根 + 隔离数据库：不碰生产 skills/，也不碰生产 app.db。"""
    root = tmp_path / "skills"
    root.mkdir()
    (root / ".builtin_manifest.json").write_text(
        json.dumps({"ids": ["builtin_alpha", "builtin_beta"]}, ensure_ascii=False),
        encoding="utf-8",
    )
    # 内置提示词包（frontmatter 无 type）
    (root / "builtin_alpha").mkdir()
    (root / "builtin_alpha" / "SKILL.md").write_text(_skill_md("builtin_alpha", ALPHA_BODY), encoding="utf-8")
    # 8 个迁移技能那种：frontmatter type: custom，但它是产品自带的
    (root / "builtin_beta").mkdir()
    (root / "builtin_beta" / "SKILL.md").write_text(
        _skill_md("builtin_beta", BETA_BODY, "type: custom"), encoding="utf-8"
    )
    # 用户自己新建的技能：不在清单里
    (root / "mine_skill").mkdir()
    (root / "mine_skill" / "SKILL.md").write_text(
        _skill_md("mine_skill", MINE_BODY, "type: custom"), encoding="utf-8"
    )
    (root / "_learned").mkdir()
    (root / "_learned" / "learned_one.md").write_text("# 学到的\n自动学习正文\n", encoding="utf-8")

    db_path = tmp_path / "t337_app.db"

    async def fake_standalone_db(name="app"):
        conn = await aiosqlite.connect(str(db_path))
        conn.row_factory = aiosqlite.Row
        return conn

    async with aiosqlite.connect(str(db_path)) as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT,"
            " category TEXT DEFAULT 'skills', updated_at TEXT)"
        )
        await conn.commit()

    monkeypatch.setattr(skill_api, "_skills_root", lambda: root)
    monkeypatch.setattr(skill_api, "_record_version_change", _noop_record_version)
    monkeypatch.setattr(curator_mod, "SKILLS_DIR", root)
    monkeypatch.setattr(prompt_registry, "SKILLS_DIR", root)
    with patch("app.core.database.get_standalone_db", side_effect=fake_standalone_db):
        prompt_registry._cache.clear()
        yield {"root": root, "db_path": db_path}
    prompt_registry._cache.clear()


async def _noop_record_version(*_args, **_kwargs):
    """版本层旁路：本文件只验覆盖层/停用语义，版本层另有 test_skill_versions.py。"""
    return None


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _override_file(root: Path, name: str) -> Path:
    return root / ".overrides" / f"{name}.md"


async def _list() -> dict:
    res = await skill_api.list_all_skills()
    assert res["code"] == 0, res
    return res["data"]


async def _save(name: str, content: str, actor: str = "tester"):
    return await skill_api.save_skill_body(name, skill_api.BuiltinSkillSaveRequest(content=content, actor=actor))


# ── a. 内置改正文 → 覆盖版生效，原文件 sha256 未变 ─────────────────────
@pytest.mark.asyncio
async def test_a_builtin_edit_writes_override_and_keeps_original(skill_env):
    root = skill_env["root"]
    md = root / "builtin_alpha" / "SKILL.md"
    before = _sha(md)

    res = await _save("builtin_alpha", "ALPHA 我的手改版")
    assert res["code"] == 0, res
    assert res["data"]["kind"] == "builtin"
    assert res["data"]["changed"] is True

    assert prompt_registry.get_prompt("builtin_alpha", "INLINE") == "ALPHA 我的手改版"
    assert _sha(md) == before, "内置原文件被改写了 —— 升级/回滚会丢东西"
    assert _override_file(root, "builtin_alpha").exists()
    assert "ALPHA 出厂正文" in md.read_text(encoding="utf-8")


# ── b. 恢复默认 → 回到原版，覆盖层被清除 ─────────────────────────────
@pytest.mark.asyncio
async def test_b_restore_default_drops_override(skill_env):
    root = skill_env["root"]
    md = root / "builtin_alpha" / "SKILL.md"
    before = _sha(md)

    await _save("builtin_alpha", "ALPHA 临时改一版")
    assert prompt_registry.get_prompt("builtin_alpha", "INLINE") == "ALPHA 临时改一版"

    res = await skill_api.restore_builtin_skill("builtin_alpha")
    assert res["code"] == 0, res
    assert prompt_registry.get_prompt("builtin_alpha", "INLINE") == ALPHA_BODY
    assert not _override_file(root, "builtin_alpha").exists(), "覆盖层没清掉"
    assert _sha(md) == before

    hist = await skill_api.get_builtin_skill_history("builtin_alpha")
    assert hist["data"]["items"][0]["action"] == "restore"

    # 再点一次：当前就是原版，说清楚而不是报错栈
    again = await skill_api.restore_builtin_skill("builtin_alpha")
    assert again["code"] == 1 and "无需恢复" in again["message"]


# ── c. 覆盖层留痕：谁 / 何时 / 原版 sha256 / revision 递增 ────────────
@pytest.mark.asyncio
async def test_c_override_records_actor_time_and_original_sha(skill_env):
    root = skill_env["root"]
    original_body = (root / "builtin_alpha" / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[-1].strip()

    await _save("builtin_alpha", "第一版覆盖", actor="tester_a")
    info = read_override("builtin_alpha", root)
    meta = info["meta"]
    assert meta["override_for"] == "builtin_alpha"
    assert meta["actor"] == "tester_a"
    assert meta["revision"] == "1"
    assert meta["created_at"]
    assert meta["updated_at"]
    assert meta["original_sha256"] == hashlib.sha256(original_body.encode("utf-8")).hexdigest()
    first_created = meta["created_at"]

    await _save("builtin_alpha", "第二版覆盖", actor="tester_b")
    meta2 = read_override("builtin_alpha", root)["meta"]
    assert meta2["revision"] == "2"
    assert meta2["actor"] == "tester_b"
    assert meta2["created_at"] == first_created, "created_at 应保留首次改动时间"

    hist = await skill_api.get_builtin_skill_history("builtin_alpha")
    items = hist["data"]["items"]
    assert items[0]["action"] == "override_edit"
    assert items[0]["actor"] == "tester_b"
    assert "第二版覆盖" in (items[0]["diff"] or "")


# ── d. 内置停用 → 不在启用列表、get_prompt 走内联兜底 ────────────────
@pytest.mark.asyncio
async def test_d_disable_builtin_hides_it_and_falls_back(skill_env):
    root = skill_env["root"]
    await _save("builtin_alpha", "停用前的覆盖版")

    res = await skill_api.disable_builtin_skill("builtin_alpha")
    assert res["code"] == 0, res

    data = await _list()
    ids = {s["id"] for s in data["skills"]}
    assert "builtin_alpha" not in ids, "停用的技能还在启用列表里"
    assert [a["id"] for a in data["archived"]] == ["builtin_alpha"]
    assert data["stats"]["archived_total"] == 1

    # 读不到就回落内联默认：不抛异常、不返回空串
    assert prompt_registry.get_prompt("builtin_alpha", "INLINE-DEFAULT") == "INLINE-DEFAULT"
    assert prompt_registry.get_skill_body("builtin_alpha") is None
    # 停用时覆盖层一起搬走，否则「停用」是假停用
    assert not _override_file(root, "builtin_alpha").exists()
    assert (root / ".archived" / "builtin_alpha" / "SKILL.md").exists()
    assert (root / ".archived" / "builtin_alpha.override.md").exists()


# ── e. 停用后恢复 → 回到可用（覆盖层一起回来） ───────────────────────
@pytest.mark.asyncio
async def test_e_enable_brings_skill_back_with_override(skill_env):
    root = skill_env["root"]
    await _save("builtin_alpha", "停用前改的那版")
    await skill_api.disable_builtin_skill("builtin_alpha")
    assert prompt_registry.get_prompt("builtin_alpha", "INLINE") == "INLINE"

    res = await skill_api.enable_builtin_skill("builtin_alpha")
    assert res["code"] == 0, res
    data = await _list()
    assert "builtin_alpha" in {s["id"] for s in data["skills"]}
    assert data["archived"] == []
    assert prompt_registry.get_prompt("builtin_alpha", "INLINE") == "停用前改的那版"
    assert _override_file(root, "builtin_alpha").exists()


# ── f. 我的技能删除 → 文件消失、列表不再出现、get_prompt 走兜底 ──────
@pytest.mark.asyncio
async def test_f_mine_delete_removes_file(skill_env):
    root = skill_env["root"]
    skill_path = root / "mine_skill" / "SKILL.md"
    assert prompt_registry.get_prompt("mine_skill", "INLINE") == MINE_BODY

    res = await skill_api.delete_skill("mine_skill")
    assert res["code"] == 0, res
    assert not skill_path.exists(), "删除后文件还在"
    assert not (root / "mine_skill").exists()
    assert prompt_registry.get_prompt("mine_skill", "INLINE") == "INLINE"
    assert "mine_skill" not in {s["id"] for s in (await _list())["skills"]}


# ── g. 内置技能删除：绕过界面直接打接口也必须被拒 ────────────────────
@pytest.mark.asyncio
async def test_g_builtin_delete_is_rejected_and_file_survives(skill_env):
    root = skill_env["root"]
    md = root / "builtin_alpha" / "SKILL.md"
    before = _sha(md)

    with pytest.raises(HTTPException) as err:
        await skill_api.delete_skill("builtin_alpha")
    assert err.value.status_code == 400
    assert "内置技能" in err.value.detail and "停用" in err.value.detail
    assert md.exists() and _sha(md) == before
    assert prompt_registry.get_prompt("builtin_alpha", "INLINE") == ALPHA_BODY

    # 第二道闸：即使绕过 API 直接调策展层，也不许删
    direct = SkillCurator().delete_skill("builtin_alpha")
    assert direct["success"] is False and direct.get("builtin") is True
    assert md.exists() and _sha(md) == before


# ── h. 我的技能改正文 = 改自己的文件，不产生覆盖层 ───────────────────
@pytest.mark.asyncio
async def test_h_mine_edit_writes_own_file(skill_env):
    root = skill_env["root"]
    res = await _save("mine_skill", "MINE 改过的正文")
    assert res["code"] == 0, res
    assert res["data"]["kind"] == "mine"

    text = (root / "mine_skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "MINE 改过的正文" in text
    assert "description: 测试用技能" in text, "frontmatter 被写坏了"
    assert not _override_file(root, "mine_skill").exists(), "我的技能不该有覆盖层"
    assert prompt_registry.get_prompt("mine_skill", "INLINE") == "MINE 改过的正文"


# ── i. 停用后受影响的端点逐个实测：不出 5xx ─────────────────────────
@pytest.mark.asyncio
async def test_i_affected_endpoints_survive_disable(skill_env):
    """停用 builtin_alpha 后，读技能正文的端点必须活下来（回落内联默认）。"""
    await skill_api.disable_builtin_skill("builtin_alpha")

    httpx = pytest.importorskip("httpx")
    from app.main import app

    if not any(str(getattr(r, "path", "")).startswith("/api/skills") for r in app.routes):
        from app.main import _mount_deferred_routers
        await _mount_deferred_routers()

    endpoints = ["/api/skills/list", "/api/skills/archived", "/api/skills/usage", "/api/skills/prompt-panel"]
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t337") as ac:
        for path in endpoints:
            resp = await ac.get(path)
            assert resp.status_code < 500, f"{path} 在停用后炸了: {resp.status_code} {resp.text[:200]}"
            assert resp.json()["code"] == 0, f"{path} 报文异常: {resp.text[:200]}"

    # 正文消费者：读不到就用调用方传进来的内联默认，绝不空串
    assert prompt_registry.get_prompt("builtin_alpha", "内联默认提示词") == "内联默认提示词"


# ── j. 列表标签：来源归一 + 已修改 + 能不能删 ────────────────────────
@pytest.mark.asyncio
async def test_j_list_labels_source_modified_and_deletable(skill_env):
    await _save("builtin_alpha", "ALPHA 改过一版")
    rows = {s["id"]: s for s in (await _list())["skills"]}

    alpha = rows["builtin_alpha"]
    assert alpha["type"] == "builtin" and alpha["origin"] == "builtin"
    assert alpha["source"] == "内置"
    assert alpha["modified"] is True
    assert alpha["deletable"] is False
    assert alpha["restorable"] is True
    assert alpha["modified_by"] == "tester"

    beta = rows["builtin_beta"]
    assert beta["type"] == "builtin" and beta["modified"] is False and beta["deletable"] is False

    mine = rows["mine_skill"]
    assert mine["type"] == "curator" and mine["origin"] == "mine"
    assert mine["source"] == "我的"
    assert mine["deletable"] is True
    assert mine["modified"] is False

    learned_rows = [s for s in rows.values() if s["type"] == "gepa"]
    assert learned_rows, "自动学习技能没进列表"
    assert all(s["origin"] == "learned" for s in learned_rows)


# ── k. 迁移技能（type: custom 但在清单里）也算内置 ──────────────────
@pytest.mark.asyncio
async def test_k_migrated_custom_typed_skill_is_builtin(skill_env):
    root = skill_env["root"]
    assert is_builtin_skill("builtin_beta", root) is True
    assert is_builtin_skill("mine_skill", root) is False

    with pytest.raises(HTTPException):
        await skill_api.delete_skill("builtin_beta")

    res = await _save("builtin_beta", "BETA 改一版")
    assert res["data"]["kind"] == "builtin"
    assert "BETA 迁移技能正文" in (root / "builtin_beta" / "SKILL.md").read_text(encoding="utf-8")
    assert prompt_registry.get_prompt("builtin_beta", "INLINE") == "BETA 改一版"


# ── l. 停用的技能包不会被当成生效提示词登记 ─────────────────────────
@pytest.mark.asyncio
async def test_l_archived_skill_not_registered_as_prompt_file(skill_env):
    from app.services import prompt_versioning as pv

    root = skill_env["root"]
    await skill_api.disable_builtin_skill("builtin_alpha")

    with patch.object(pv, "PROMPTS_DIR", root / "no-prompts"), \
         patch.object(pv, "BUILTIN_SKILLS_DIR", root), \
         patch.object(pv, "SKILLS_DIR", root):
        ids = {prompt_id for _path, prompt_id, _owner, _act, _reader in pv._iter_controlled_files()}
    assert not any("builtin_alpha" in pid for pid in ids),         "停用的技能被当成生效提示词登记了（发布会把停用写回激活）"
    assert any("builtin_beta" in pid for pid in ids), "在用的技能反倒没登记（同步逻辑坏了）"


# ── 兜底：停用不存在的技能 / 恢复没停用的技能：中性报错，不 500 ─────
@pytest.mark.asyncio
async def test_m_disable_enable_error_paths_are_neutral(skill_env):
    with pytest.raises(HTTPException) as err:
        await skill_api.disable_builtin_skill("no_such_skill")
    assert err.value.status_code == 400 and "不存在" in err.value.detail

    with pytest.raises(HTTPException) as err2:
        await skill_api.enable_builtin_skill("builtin_alpha")
    assert err2.value.status_code == 400 and "停用" in err2.value.detail
