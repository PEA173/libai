"""T-045B-1：五个只读领域工具登记进权限注册表后的三档放行矩阵 + 两条负面。

为什么有这个文件：这 5 个工具（novels.list / chapters.list / chapter.read /
outline.current / characters.list）此前只活在 app/api/agent.py 的 DOMAIN_READ_TOOLS
私有表里，注册表看不见 → 由注册表派生的三档 ceiling 里也没有这些键 →
孵化(incubation) / 创作(creative) 两档一律 tier_denied。登记成 READ 之后：

  ① 三个档位（lzh-assistant=global / lzh-incubate=incubation / lzh-creative=creative）
     调这 5 个工具全部放行，且真的读到真库真数据（不是只过门禁的空壳）；
  ② 未登记的工具名在三档仍被拒 —— 白名单没有变成「全放行」；
  ③ 创作档调 WRITE 级工具仍被拒 —— 档位天花板没被抬高。

端点是真端点（POST /api/agent/tools/{name}、POST /api/agent/authorize），
数据是真库真表（conftest 已把 DATABASE_PATH 指向临时目录）。

T-089 补充：孵化 / 创作两档此后多了一道**本项目围栏**——调用方必须让"本次会话服务的
项目"可验证（控制字段 scope_novel_id，或其前端上报的当前聚焦作品），读到别的作品会被
workspace_scope_denied 拒掉。所以本矩阵的请求体多了 scope_novel_id=NOVEL_ID：
五行的语义是"低档读**自己这个项目**仍全部放行"，而不是"低档可以随便读任何作品"。
围栏本身的六条用例在 tests/test_agent_workspace_scope_fence.py。
"""
from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.core import agent_tier
from app.core.paths import DATABASE_PATH

NOVEL_ID = "t045b-novel-1"
CHAPTER_ID = "t045b-ch-1"
NOVEL_TITLE = "梨山食记T045B"
CHAPTER_CONTENT = "梨最好食，T045B 登记后由孵化与创作两档读。"
OUTLINE_TITLE = "梨山食记T045B·总纲"
OUTLINE_CONTENT = "第一章 开梨\n阿梨在梨山开了一间梨膏铺。"

# profile → 该 profile 映射到的档位名（映射写死在 app/api/agent.py，不来自请求体）
PROFILE_TIER = {
    "lzh-assistant": "global",
    "lzh-incubate": "incubation",
    "lzh-creative": "creative",
}

DOMAIN_TOOLS = ("novels.list", "chapters.list", "chapter.read", "outline.current", "characters.list")

# 每个工具的真实入参（都用本文件造的夹具数据，故 count 恒为 1）
DOMAIN_CALL_ARGS = {
    "novels.list": {"keyword": "T045B"},
    "chapters.list": {"novel_id": NOVEL_ID},
    "chapter.read": {"chapter_id": CHAPTER_ID},
    "outline.current": {"novel_id": NOVEL_ID},
    "characters.list": {"novel_id": NOVEL_ID},
}

# 创作档必须仍拒的 WRITE 级工具（都是 global-only 的写面，不属于创作核心流程）
GLOBAL_ONLY_WRITE_TOOLS = ("publish_prompt_version", "mcp_add_server")


@pytest.fixture(scope="module", autouse=True)
def _ceilings_from_real_registry():
    """按生产 startup 全量注册后的注册表重建三档 ceiling（与棘轮测试同一真源）。"""
    agent_tier.refresh_ceilings(force=True)
    yield
    agent_tier.refresh_ceilings(force=True)


@pytest.fixture(scope="module", autouse=True)
def _real_schema_and_rows(tmp_path_factory):
    """建真表 + 造真数据（临时库 / 临时数据目录内），模块结束后清掉。"""
    from app.core.database import init_db
    from app.core.tool_audit import ToolAuditLog

    asyncio.run(init_db())
    asyncio.run(ToolAuditLog.ensure_table())

    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM chapters WHERE novel_id = ?", (NOVEL_ID,))
        cur.execute("DELETE FROM characters WHERE novel_id = ?", (NOVEL_ID,))
        cur.execute("DELETE FROM novels WHERE id = ?", (NOVEL_ID,))
        cur.execute(
            "INSERT INTO novels (id, title, description, genre, tags, status, word_count,"
            " author, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (NOVEL_ID, NOVEL_TITLE, "T-045B-1 夹具", "美食", "[]", "draft", 20,
             "测试作者", "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
        )
        cur.execute(
            "INSERT INTO chapters (id, novel_id, title, content, chapter_number, word_count,"
            " status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (CHAPTER_ID, NOVEL_ID, "第一章 T045B", CHAPTER_CONTENT, 1, 20, "draft",
             "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
        )
        cur.execute(
            "INSERT INTO characters (novel_id, name, alias, description) VALUES (?,?,?,?)",
            (NOVEL_ID, "阿梨T045B", "梨子", "主角"),
        )
        conn.commit()
    finally:
        conn.close()

    # 大纲真相在**文件**里（T-087）：把 OutlineManager 的 DATA_DIR 指到临时目录后真写一份
    from app.services.proseforge.outline import outline_manager as outline_manager_module

    data_dir = tmp_path_factory.mktemp("t045b-outline-data")
    original_data_dir = outline_manager_module.DATA_DIR
    outline_manager_module.DATA_DIR = data_dir
    manager = outline_manager_module.OutlineManager(NOVEL_ID)
    manager.workspace_dir.mkdir(parents=True, exist_ok=True)
    (manager.workspace_dir / "registry.json").write_text(
        json.dumps({"active_slot": "slot_001", "slots": [{"id": "slot_001", "status": "active"}]},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    written = asyncio.run(
        manager.add_outline(content=OUTLINE_CONTENT, title=OUTLINE_TITLE, genre="美食")
    )
    assert written.get("status") == "ok", f"夹具必须真写成功大纲文件: {written}"

    yield

    outline_manager_module.DATA_DIR = original_data_dir
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM chapters WHERE novel_id = ?", (NOVEL_ID,))
        cur.execute("DELETE FROM characters WHERE novel_id = ?", (NOVEL_ID,))
        cur.execute("DELETE FROM novels WHERE id = ?", (NOVEL_ID,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def client():
    mini = FastAPI()
    # 与 main.py 一致：路由自带 /agent 段，挂载前缀只有 /api
    mini.include_router(agent_api.agent_router, prefix="/api")
    return TestClient(mini)


# ============================================================
# ① 登记事实：5 个工具在注册表里、权限恒 READ、三档 ceiling 都含它们
# ============================================================

@pytest.mark.parametrize("tool_name", DOMAIN_TOOLS)
def test_五个工具已按READ登记进注册表(tool_name):
    from app.core.agent_tool_registry import AgentToolRegistry

    meta = AgentToolRegistry.get_tool_metadata(tool_name)
    assert meta is not None, f"{tool_name} 没进注册表（孵化/创作两档就又读不到了）"
    assert meta["permission_level"] == "READ", f"{tool_name} 必须是 READ：{meta['permission_level']}"
    assert meta["category"] == "narrative"
    assert callable(meta["func"]), "执行体必须可调用（复用 app.api.agent 的 _domain_* 实现）"


@pytest.mark.parametrize("profile", sorted(PROFILE_TIER))
@pytest.mark.parametrize("tool_name", DOMAIN_TOOLS)
def test_三档ceiling都放行这五个工具(profile, tool_name):
    tier = agent_tier.AgentTier.parse(PROFILE_TIER[profile])
    assert agent_tier.is_key_allowed(tier, tool_name), (profile, tier.value, tool_name)


# ============================================================
# ② 三档 × 5 工具的放行矩阵（真端点 + 真数据）
# ============================================================

@pytest.mark.parametrize("profile", sorted(PROFILE_TIER))
@pytest.mark.parametrize("tool_name", DOMAIN_TOOLS)
def test_三档调五个工具都放行且读到真数据(client, profile, tool_name):
    # scope_novel_id：本次会话服务的项目（T-089）。global 档不看它，低档靠它成立围栏。
    body = {"profile": profile, "scope_novel_id": NOVEL_ID, **DOMAIN_CALL_ARGS[tool_name]}
    resp = client.post(f"/api/agent/tools/{tool_name}", json=body)
    payload = resp.json()

    assert resp.status_code == 200, payload
    assert payload["allowed"] is True, (profile, tool_name, payload)
    assert payload["code"] == 0 and payload["success"] is True
    assert payload["data"]["tier"] == PROFILE_TIER[profile]
    assert payload["data"]["permission_level"] == "READ"
    assert payload["data"]["count"] == 1, f"{tool_name} 必须真读到夹具数据: {payload['data']}"

    if tool_name == "novels.list":
        assert payload["data"]["items"][0]["id"] == NOVEL_ID
    elif tool_name == "chapters.list":
        assert [c["id"] for c in payload["data"]["items"]] == [CHAPTER_ID]
    elif tool_name == "chapter.read":
        assert payload["data"]["chapter"]["content"] == CHAPTER_CONTENT
    elif tool_name == "outline.current":
        assert payload["data"]["items"][0]["title"] == OUTLINE_TITLE
    elif tool_name == "characters.list":
        assert payload["data"]["items"][0]["name"] == "阿梨T045B"


# ============================================================
# ③ 负面一：未登记的工具名，三档都拒（白名单没变成「全放行」）
# ============================================================

@pytest.mark.parametrize("profile", sorted(PROFILE_TIER))
def test_未登记工具名三档都拒(client, profile):
    unknown = "t045b.no_such_tool"
    assert unknown not in agent_tier.registry_tool_index(), "本用例的工具名必须真的未登记"

    resp = client.post("/api/agent/authorize", json={"tool": unknown, "profile": profile})
    body = resp.json()
    assert resp.status_code == 200, body
    assert body["allowed"] is False, (profile, body)
    assert body["success"] is False
    # AuthAction 是枚举，端点里 str() 出来是 "AuthAction.DENY"
    assert str(body["data"]["action"]).endswith("DENY"), body["data"]["action"]
    assert body["data"]["tier"] == PROFILE_TIER[profile]
    if PROFILE_TIER[profile] != "global":
        # 两个子档走到的是档位门禁的结构化拒绝
        assert body["data"]["code"] == "tier_denied", body


# ============================================================
# ④ 负面二：创作档调 WRITE 级工具仍被拒（档位天花板没被抬高）
# ============================================================

@pytest.mark.parametrize("tool_name", GLOBAL_ONLY_WRITE_TOOLS)
def test_创作档调WRITE级工具仍被拒(client, tool_name):
    index = agent_tier.registry_tool_index()
    assert index.get(tool_name) == "WRITE", f"{tool_name} 必须是 WRITE 级才有意义: {index.get(tool_name)}"
    assert not agent_tier.is_key_allowed(agent_tier.AgentTier.INCUBATION, tool_name)
    assert not agent_tier.is_key_allowed(agent_tier.AgentTier.CREATIVE, tool_name)

    resp = client.post("/api/agent/authorize",
                       json={"tool": tool_name, "profile": "lzh-creative"})
    body = resp.json()
    assert resp.status_code == 200, body
    assert body["allowed"] is False, body
    assert body["data"]["tier"] == "creative"
    assert body["data"]["code"] == "tier_denied", body
