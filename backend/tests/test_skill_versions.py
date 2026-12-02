"""技能版本层单测（2026-10-25：effective_version / 版本历史 / diff / 回滚 / 审计）

覆盖：
1. 派生子版本不改原件：编辑内置技能 → v2 派生，v1（内置原版）内容与哈希不变，来源翻成 user_copy
2. 历史列表顺序：新→旧，is_effective 标记当前生效版本
3. diff 正确：增/删行都能定位（统一格式 + 逐行分类）
4. 回滚：effective_version 变更、磁盘内容 == 目标版本内容、被回滚的版本仍在历史里
5. 审计：derive / rollback 都落 skill_version_audit，带 from→to、actor、reason
6. 非法版本号 → HTTP 400（非数字 / 不存在 / 0 / 非法 base）
7. 老技能兼容：库内无版本记录时用默认快照当 v1、磁盘现状当 v2

全部使用临时目录 + 临时 DB，不触碰生产技能库与生产库。
"""
from pathlib import Path

import aiosqlite
import pytest
from fastapi import HTTPException

import app.api.skill_api as skill_api
from app.services import skill_versioning

ORIGINAL_BODY = "第一行原版\n第二行原版"


@pytest.fixture()
def skill_env(tmp_path, monkeypatch):
    """临时 skills/ 目录 + 临时修改记录库 + 临时版本库。"""
    root = tmp_path / "skills"
    root.mkdir()
    builtin = root / "demo_skill"
    builtin.mkdir()
    (builtin / "SKILL.md").write_text(
        "---\nname: demo_skill\ndisplay_name: 示例技能\ndescription: 演示用\n---\n\n"
        + ORIGINAL_BODY + "\n",
        encoding="utf-8",
    )
    record_db_path = tmp_path / "skill_record.db"
    version_db_path = tmp_path / "skill_version.db"

    async def fake_skill_db():
        # 既有「修改记录」库（skill_edit_log / skill_defaults）
        conn = await aiosqlite.connect(str(record_db_path))
        conn.row_factory = aiosqlite.Row
        await conn.executescript(skill_api.EDIT_LOG_DDL)
        await conn.commit()
        return conn

    async def fake_version_db(name: str = "app"):
        # 版本层库（skill_version_entries / skill_versions / skill_version_audit）
        conn = await aiosqlite.connect(str(version_db_path))
        conn.row_factory = aiosqlite.Row
        return conn

    monkeypatch.setattr(skill_api, "_skills_root", lambda: root)
    monkeypatch.setattr(skill_api, "_skill_db", fake_skill_db)
    monkeypatch.setattr(skill_versioning, "get_standalone_db", fake_version_db)
    return {"root": root, "record_db": record_db_path, "version_db": version_db_path}


def _disk(root: Path) -> str:
    return (root / "demo_skill" / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_derive_version_keeps_builtin_original(skill_env):
    """编辑内置技能 = 派生新版本，不覆盖原版；来源标记为内置→用户副本。"""
    res = await skill_api.save_builtin_skill(
        "demo_skill",
        skill_api.BuiltinSkillSaveRequest(content="新版正文\n第二行原版", actor="tester"),
    )
    assert res["code"] == 0 and res["data"]["changed"] is True
    assert res["data"]["version"] == 2

    data = (await skill_api.list_skill_versions("demo_skill"))["data"]
    assert data["effective_version"] == 2
    assert data["source"] == "user_copy"
    assert data["derived_from"] == "builtin:demo_skill@v1"

    by_version = {it["version"]: it for it in data["items"]}
    assert by_version[1]["origin"] == "builtin"
    assert by_version[2]["origin"] == "derived"
    assert by_version[2]["derived_from"] == "builtin:demo_skill@v1"

    # 原件（v1）内容与哈希都没被改动
    v1 = await skill_versioning.get_version("demo_skill", 1)
    assert v1["content"] == ORIGINAL_BODY
    assert v1["content_hash"] == skill_versioning.content_hash(ORIGINAL_BODY)
    v2 = await skill_versioning.get_version("demo_skill", 2)
    assert v2["content"] == "新版正文\n第二行原版"

    # T-337：内置原文件逐字节不变（frontmatter 与正文都没动），新版正文落在覆盖层
    from app.core.skill_curator import read_override
    disk = _disk(skill_env["root"])
    assert "display_name: 示例技能" in disk
    assert "新版正文" not in disk, "内置原文件被改写了：升级/回滚会丢东西"
    assert ORIGINAL_BODY in disk
    assert "新版正文" in read_override("demo_skill", skill_env["root"])["body"]


@pytest.mark.asyncio
async def test_version_list_is_newest_first(skill_env):
    """历史列表顺序：新→旧，且标出当前生效版本。"""
    await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="v2 正文", actor="tester")
    )
    await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="v3 正文", actor="tester")
    )
    data = (await skill_api.list_skill_versions("demo_skill"))["data"]
    assert [it["version"] for it in data["items"]] == [3, 2, 1]
    assert data["effective_version"] == 3
    assert data["items"][0]["is_effective"] is True
    assert all(it["is_effective"] is False for it in data["items"][1:])
    # 每版都有作者/时间/摘要/内容哈希
    for it in data["items"]:
        assert it["author"] and it["created_at"] and it["summary"] and it["content_hash"]


@pytest.mark.asyncio
async def test_diff_reports_added_and_removed_lines(skill_env):
    """diff：删掉第一行、加上新行，逐行分类正确。"""
    await skill_api.save_builtin_skill(
        "demo_skill",
        skill_api.BuiltinSkillSaveRequest(content="新版正文\n第二行原版", actor="tester"),
    )
    res = await skill_api.diff_skill_versions("demo_skill", "2")
    assert res["code"] == 0
    data = res["data"]
    assert data["base_version"] == 1 and data["target_version"] == 2
    assert "-第一行原版" in data["diff"]
    assert "+新版正文" in data["diff"]
    assert data["added"] == 1 and data["removed"] == 1
    kinds = [x["type"] for x in data["lines"]]
    assert "remove" in kinds and "add" in kinds and "hunk" in kinds
    assert any(x["text"] == "-第一行原版" for x in data["lines"])

    # 显式指定 base 也一样（v2 vs v1）
    explicit = (await skill_api.diff_skill_versions("demo_skill", "2", base="1"))["data"]
    assert explicit["diff"] == data["diff"]


@pytest.mark.asyncio
async def test_rollback_switches_effective_and_matches_target(skill_env):
    """回滚：effective_version 前进、磁盘内容 == 目标版本，且被回滚掉的版本仍在历史里。"""
    await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="v2 正文", actor="tester")
    )
    await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="v3 正文", actor="tester")
    )
    res = await skill_api.rollback_skill_version(
        "demo_skill", "1",
        skill_api.SkillRollbackRequest(actor="tester", reason="试验回滚"),
    )
    assert res["code"] == 0
    assert res["data"]["changed"] is True
    assert res["data"]["target_version"] == 1
    assert res["data"]["from_version"] == 3
    assert res["data"]["effective_version"] == 4

    data = (await skill_api.list_skill_versions("demo_skill"))["data"]
    assert data["effective_version"] == 4
    assert [it["version"] for it in data["items"]] == [4, 3, 2, 1]
    assert data["items"][0]["origin"] == "rollback"
    assert data["items"][0]["is_effective"] is True

    target = await skill_versioning.get_version("demo_skill", 1)
    applied = await skill_versioning.get_version("demo_skill", 4)
    assert applied["content"] == target["content"]

    disk = _disk(skill_env["root"])
    assert "第一行原版" in disk and "v3 正文" not in disk
    assert "display_name: 示例技能" in disk


@pytest.mark.asyncio
async def test_audit_records_derive_and_rollback(skill_env):
    """审计：谁在何时把 effective 从 A 改到 B、原因是什么。"""
    await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="v2 正文", actor="tester")
    )
    items = (await skill_api.list_skill_version_audit("demo_skill"))["data"]["items"]
    actions = [it["action"] for it in items]
    assert "bootstrap" in actions and "derive" in actions
    derive = [it for it in items if it["action"] == "derive"][0]
    assert derive["from_version"] == 1 and derive["to_version"] == 2
    assert derive["actor"] == "tester"
    assert derive["reason"]

    await skill_api.rollback_skill_version(
        "demo_skill", "1",
        skill_api.SkillRollbackRequest(actor="tester", reason="试验回滚"),
    )
    items2 = (await skill_api.list_skill_version_audit("demo_skill"))["data"]["items"]
    rollback = [it for it in items2 if it["action"] == "rollback"][0]
    assert rollback["from_version"] == 2 and rollback["to_version"] == 3
    assert rollback["reason"] == "试验回滚"
    assert "target_version=v1" in rollback["detail"]


@pytest.mark.asyncio
async def test_invalid_version_number_returns_400(skill_env):
    """非法版本号一律 400（非数字 / 0 / 不存在 / 非法 base）。"""
    await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="v2 正文", actor="tester")
    )
    for bad in ("abc", "v?", ""):
        with pytest.raises(HTTPException) as err:
            await skill_api.diff_skill_versions("demo_skill", bad)
        assert err.value.status_code == 400

    with pytest.raises(HTTPException) as err:
        await skill_api.diff_skill_versions("demo_skill", "0")
    assert err.value.status_code == 400

    with pytest.raises(HTTPException) as err:
        await skill_api.diff_skill_versions("demo_skill", "99")
    assert err.value.status_code == 400

    with pytest.raises(HTTPException) as err:
        await skill_api.diff_skill_versions("demo_skill", "2", base="xyz")
    assert err.value.status_code == 400

    with pytest.raises(HTTPException) as err:
        await skill_api.rollback_skill_version(
            "demo_skill", "abc", skill_api.SkillRollbackRequest()
        )
    assert err.value.status_code == 400


@pytest.mark.asyncio
async def test_legacy_skill_seeded_from_default_snapshot(skill_env):
    """老技能兼容：默认快照 = 内置原版 v1，磁盘现状 = 迁移派生 v2。"""
    # 1) 先落一份默认快照（= 原版正文），模拟版本层上线前的「设为默认」
    assert (await skill_api.set_builtin_default("demo_skill"))["code"] == 0
    # 2) 绕过版本层直接改磁盘，模拟历史上发生过的手工/旧版编辑
    skill_md = skill_env["root"] / "demo_skill" / "SKILL.md"
    skill_md.write_text(
        "---\nname: demo_skill\ndisplay_name: 示例技能\n---\n\n历史编辑后的正文\n",
        encoding="utf-8",
    )
    # 3) 首次访问版本历史 → 惰性播种
    data = (await skill_api.list_skill_versions("demo_skill"))["data"]
    assert data["effective_version"] == 2
    assert data["source"] == "user_copy"
    assert [it["version"] for it in data["items"]] == [2, 1]
    v1 = await skill_versioning.get_version("demo_skill", 1)
    assert v1["content"] == ORIGINAL_BODY
    v2 = await skill_versioning.get_version("demo_skill", 2)
    assert v2["content"] == "历史编辑后的正文"

    # 播种幂等：再读一次不会重复插入
    data2 = (await skill_api.list_skill_versions("demo_skill"))["data"]
    assert len(data2["items"]) == 2
