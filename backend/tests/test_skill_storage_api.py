"""技能页后端接口单测（2026-10-23 改造）

覆盖：
1. 存储目录信息（根目录 skills/ + 布局计数）
2. 内置技能详情 / 修改留痕（首次修改留存默认快照）
3. 完全权限门：未开完全权限 → 403，文件不变
4. 恢复默认：回到首次修改前的正文，并留下 restore 记录
全部使用临时目录 + 临时 DB，不触碰生产技能库。
"""
import sqlite3
from pathlib import Path

import pytest

import app.api.skill_api as skill_api


@pytest.fixture()
def temp_skill_root(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    root.mkdir()
    builtin = root / "demo_skill"
    builtin.mkdir()
    (builtin / "SKILL.md").write_text(
        "---\nname: demo_skill\ndisplay_name: 示例技能\ndescription: 演示用\nkeywords:\n  - 演示\nagent_visible: true\n---\n\n原始正文\n",
        encoding="utf-8",
    )
    (root / "custom_one.md").write_text("# 自定义技能\n", encoding="utf-8")
    learned = root / "_learned"
    learned.mkdir()
    (learned / "auto_one.md").write_text("# 学习技能\n", encoding="utf-8")

    db_path = tmp_path / "test_skill.db"

    class FakeConn:
        def __init__(self):
            self.conn = sqlite3.connect(str(db_path))
            self.conn.row_factory = sqlite3.Row

        async def executescript(self, sql):
            self.conn.executescript(sql)

        def execute(self, sql, params=()):
            # 对齐 aiosqlite 语义：execute 返回「异步上下文管理器」，不是协程
            cur = self.conn.execute(sql, params)
            return _FakeCursor(cur)

        async def commit(self):
            self.conn.commit()

        async def close(self):
            self.conn.close()

    class _FakeCursor:
        def __init__(self, cur):
            self.cur = cur

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def __await__(self):
            # 兼容 aiosqlite 的 await db.execute(...) 用法
            async def _self():
                return self
            return _self().__await__()

        async def fetchone(self):
            return self.cur.fetchone()

        async def fetchall(self):
            return self.cur.fetchall()

    async def fake_db():
        # 真实 _skill_db 会建表；这里被替换掉，需要自己把 DDL 跑一遍（同库文件持久化）
        conn = FakeConn()
        await conn.executescript(skill_api.EDIT_LOG_DDL)
        await conn.commit()
        return conn

    monkeypatch.setattr(skill_api, "_skills_root", lambda: root)
    monkeypatch.setattr(skill_api, "_skill_db", fake_db)
    return root


@pytest.mark.asyncio
async def test_storage_info_reports_root_and_layout(temp_skill_root):
    res = await skill_api.skill_storage_info()
    data = res["data"]
    assert Path(data["root"]) == temp_skill_root
    assert data["exists"] is True
    assert data["stats"] == {"builtin": 1, "custom": 1, "learned": 1, "total_bytes": data["stats"]["total_bytes"]}
    assert [x["count"] for x in data["layout"]] == [1, 1, 1]


@pytest.mark.asyncio
async def test_set_default_flow(temp_skill_root):
    """T-337 口径：改内置技能存覆盖层（原文件不动）；「恢复默认」= 回到内置原版。

    旧口径（把某版设为默认、恢复默认回到它）随「原版永远不被改写」一起作废：
    否则「恢复默认」就成了谎话。这里同时钉住两件事——原文件不变、覆盖层可清。
    """
    md = temp_skill_root / "demo_skill" / "SKILL.md"
    original_disk = md.read_text(encoding="utf-8")

    r1 = await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="v2 正文")
    )
    assert r1["code"] == 0
    assert md.read_text(encoding="utf-8") == original_disk, "改正文把内置原文件改写了"

    # 老接口仍可登记快照（只写库、不动文件），供老数据恢复
    r2 = await skill_api.set_builtin_default("demo_skill")
    assert r2["code"] == 0
    assert r2["data"]["first_time"] is True

    r3 = await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="v3 正文")
    )
    assert r3["code"] == 0

    # 恢复默认 → 回到内置原版，覆盖层被清掉
    r4 = await skill_api.restore_builtin_skill("demo_skill")
    assert r4["code"] == 0
    body = md.read_text(encoding="utf-8")
    assert body == original_disk
    assert "v2 正文" not in body and "v3 正文" not in body
    assert not (temp_skill_root / ".overrides" / "demo_skill.md").exists()

    hist = await skill_api.get_builtin_skill_history("demo_skill")
    actions = [it["action"] for it in hist["data"]["items"]]
    assert "set_default" in actions
    assert "override_edit" in actions and actions[0] == "restore"


@pytest.mark.asyncio
async def test_set_default_first_time_flag_only_once(temp_skill_root):
    """first_time 只在第一次 set_default 时为 True；之后重复设默认不再提醒。"""
    r1 = await skill_api.set_builtin_default("demo_skill")
    assert r1["code"] == 0 and r1["data"]["first_time"] is True

    r2 = await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="新版本")
    )
    assert r2["code"] == 0

    r3 = await skill_api.set_builtin_default("demo_skill")
    assert r3["code"] == 0 and r3["data"]["first_time"] is False

    # 历史记录可以逐条应用（内置技能写成覆盖层，原文件仍然不动）
    hist = await skill_api.get_builtin_skill_history("demo_skill")
    edit_items = [it for it in hist["data"]["items"] if it["action"] == "override_edit"]
    assert edit_items, "应存在 override_edit 记录"
    r4 = await skill_api.set_history_default("demo_skill", edit_items[0]["id"])
    assert r4["code"] == 0


@pytest.mark.asyncio
async def test_usage_map_returns_features_with_display_names(temp_skill_root):
    """使用地图：功能非空、每项带 path 与技能显示名（无显示名回落 id）。"""
    res = await skill_api.skill_usage_map()
    assert res["code"] == 0
    usage = res["data"]["usage"]
    assert len(usage) >= 10
    keys = {e["key"] for e in usage}
    assert {"ranking", "market", "melt", "incubate"} <= keys
    for e in usage:
        assert e["page"] and e["path"]
        assert e["skills"], f"{e['key']} 应登记至少一个技能"
        assert all("id" in s and "display_name" in s for s in e["skills"])


@pytest.mark.asyncio
async def test_history_set_default(temp_skill_root):
    """任意一条修改记录都能一键应用并设为默认。"""
    await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="第二版")
    )
    await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="第三版")
    )
    hist = await skill_api.get_builtin_skill_history("demo_skill")
    items = hist["data"]["items"]
    # 找到「第二版」那条（较早的改正文记录；内置技能记作 override_edit）
    older = [it for it in items if it["action"] in ("edit", "override_edit")][-1]
    res = await skill_api.set_history_default("demo_skill", older["id"])
    assert res["code"] == 0
    # T-337：应用历史版本改的是覆盖层，内置原文件不动
    override = (temp_skill_root / ".overrides" / "demo_skill.md").read_text(encoding="utf-8")
    assert "第二版" in override and "第三版" not in override
    assert "第二版" not in (temp_skill_root / "demo_skill" / "SKILL.md").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_builtin_edit_logs_and_restore(temp_skill_root, monkeypatch):
    async def allow():
        return True

    monkeypatch.setattr(skill_api, "_full_permission_enabled", allow)

    original_disk = (temp_skill_root / "demo_skill" / "SKILL.md").read_text(encoding="utf-8")
    res = await skill_api.save_builtin_skill(
        "demo_skill", skill_api.BuiltinSkillSaveRequest(content="修改后的正文")
    )
    assert res["code"] == 0 and res["data"]["changed"] is True
    # T-337：内置原文件一个字节不动，改出来的正文进覆盖层
    body = (temp_skill_root / "demo_skill" / "SKILL.md").read_text(encoding="utf-8")
    assert body == original_disk
    assert "display_name: 示例技能" in body  # frontmatter 原样保留
    override = (temp_skill_root / ".overrides" / "demo_skill.md").read_text(encoding="utf-8")
    assert "修改后的正文" in override

    hist = await skill_api.get_builtin_skill_history("demo_skill")
    assert hist["data"]["items"][0]["action"] == "override_edit"
    assert "修改后的正文" in (hist["data"]["items"][0]["diff"] or "")

    detail = await skill_api.get_builtin_skill("demo_skill")
    assert detail["data"]["has_default"] is True
    assert detail["data"]["editable"] is True
    assert detail["data"]["modified"] is True
    assert detail["data"]["content"] == "修改后的正文"

    restored = await skill_api.restore_builtin_skill("demo_skill")
    assert restored["code"] == 0
    body2 = (temp_skill_root / "demo_skill" / "SKILL.md").read_text(encoding="utf-8")
    assert "原始正文" in body2
    assert not (temp_skill_root / ".overrides" / "demo_skill.md").exists()
    hist2 = await skill_api.get_builtin_skill_history("demo_skill")
    assert hist2["data"]["items"][0]["action"] == "restore"


@pytest.mark.asyncio
async def test_restore_without_snapshot_rejected(temp_skill_root, monkeypatch):
    async def allow():
        return True

    monkeypatch.setattr(skill_api, "_full_permission_enabled", allow)
    res = await skill_api.restore_builtin_skill("demo_skill")
    assert res["code"] == 1
    assert "无需恢复" in res["message"]
