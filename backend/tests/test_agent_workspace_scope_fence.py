"""T-089：孵化 / 创作两档的「本项目围栏」+ overlay 只补缺不覆盖。

缺口 A：领域读端点此前只在策略里**显式**设置了 workspace_novel_id 时才做作品围栏
（默认空 = 不限制），于是低档助手拿任意 novel_id 就能读书架上的**别的**作品。
新语义：孵化 / 创作两档默认以「当前会话所属作品」为围栏，且这个作品必须是
**服务端可验证**的（novels 表里有这一行）；拿不到就拒（fail-closed），
而不是回落到"没有围栏"。global 档（全局助手）是用户明确在用的跨作品工具，行为不变。

缺口 B：agent.py 的 _GateRegistryView 曾把 overlay **覆盖**在真实注册表之上，
permission_level 写死 READ ⇒ 注册表将来把某工具改成 WRITE，域端点门禁仍看到 READ
（静默提权）。改成只补缺不覆盖之后，判定一律以注册表为准。

端点/夹具口径与 T-045A / T-045B-1 一致：真端点 + 真库真表（conftest 已把
DATABASE_PATH 指向临时目录），被拒路径用"会抛异常的领域查询替身"证明零数据访问。
"""
from __future__ import annotations

import asyncio
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import agent as agent_api
from app.core import agent_runtime as ar
from app.core.frontend_state_cache import FrontendStateCache
from app.core.paths import DATABASE_PATH

# 本次会话正在孵化的项目 / 书架上的另一部作品
SCOPE_NOVEL = "t089-novel-scope"
OTHER_NOVEL = "t089-novel-other"
SCOPE_CHAPTER = "t089-ch-scope"
OTHER_CHAPTER = "t089-ch-other"

LOW_PROFILES = ("lzh-incubate", "lzh-creative")
PROFILE_TIER = {
    "lzh-assistant": "global",
    "lzh-incubate": "incubation",
    "lzh-creative": "creative",
}


@pytest.fixture(scope="module", autouse=True)
def _real_schema_and_rows():
    """建真表 + 造两部作品（当前项目与另一部），模块结束后清掉。"""
    from app.core.database import init_db
    from app.core.tool_audit import ToolAuditLog

    asyncio.run(init_db())
    asyncio.run(ToolAuditLog.ensure_table())

    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        for novel, chapter, title in (
            (SCOPE_NOVEL, SCOPE_CHAPTER, "当前项目·梨山食记"),
            (OTHER_NOVEL, OTHER_CHAPTER, "别的作品·杏花村"),
        ):
            cur.execute("DELETE FROM chapters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM characters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM novels WHERE id = ?", (novel,))
            cur.execute(
                "INSERT INTO novels (id, title, description, genre, tags, status, word_count,"
                " author, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (novel, title, "T-089 夹具", "美食", "[]", "draft", 10,
                 "测试作者", "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
            )
            cur.execute(
                "INSERT INTO chapters (id, novel_id, title, content, chapter_number,"
                " word_count, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (chapter, novel, f"{title}·第一章", f"{title} 的正文", 1, 8, "draft",
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
            cur.execute(
                "INSERT INTO characters (novel_id, name, alias, description)"
                " VALUES (?,?,?,?)",
                (novel, f"{title}·主角", "小名", "T-089 夹具人物"),
            )
        conn.commit()
    finally:
        conn.close()
    yield
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        for novel in (SCOPE_NOVEL, OTHER_NOVEL):
            cur.execute("DELETE FROM chapters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM characters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM novels WHERE id = ?", (novel,))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def _reset_frontend_active_novel():
    """前端"当前聚焦作品"是进程级单例：每条用例前后清空，避免用例间互相围栏。"""
    cache = FrontendStateCache()
    original = cache.get_active_novel_id()
    cache._active_novel_id = 0
    yield
    cache._active_novel_id = original


@pytest.fixture()
def client():
    mini = FastAPI()
    mini.include_router(agent_api.agent_router, prefix="/api")
    return TestClient(mini)


def _call(client, tool: str, **body):
    return client.post(f"/api/agent/tools/{tool}", json=body).json()


def _forbid_query(monkeypatch, tool: str):
    """把领域查询换成会炸的替身：被拒路径一旦触达它，测试立刻红（= 零数据访问）。"""
    def _boom(*_args, **_kwargs):
        raise AssertionError(f"{tool} 被拒时不得执行任何领域查询")

    monkeypatch.setitem(agent_api.DOMAIN_READ_TOOLS[tool], "handler", _boom)


# ============================================================
# a) 低档 + novel_id = 当前作品 ⇒ 放行（真读到真数据）
# ============================================================

@pytest.mark.parametrize("profile", LOW_PROFILES)
@pytest.mark.parametrize("tool", ("chapters.list", "characters.list"))
def test_a_低档读当前项目的放行(client, profile, tool):
    body = _call(client, tool, profile=profile, scope_novel_id=SCOPE_NOVEL,
                 novel_id=SCOPE_NOVEL)
    assert body["allowed"] is True, (profile, tool, body)
    assert body["code"] == 0
    assert body["data"]["count"] == 1
    if tool == "chapters.list":
        assert [c["id"] for c in body["data"]["items"]] == [SCOPE_CHAPTER]
    else:
        assert [c["name"] for c in body["data"]["items"]] == ["当前项目·梨山食记·主角"]


@pytest.mark.parametrize("profile", LOW_PROFILES)
def test_a_低档按chapter_id读当前项目的章节也放行(client, profile):
    body = _call(client, "chapter.read", profile=profile,
                 scope_novel_id=SCOPE_NOVEL, chapter_id=SCOPE_CHAPTER)
    assert body["allowed"] is True, body
    assert body["data"]["chapter"]["content"] == "当前项目·梨山食记 的正文"


# ============================================================
# b) D-26（用户裁定，2026-10-27）：低档**读可跨项目、写只能在本项目**
#
# 用户原话：「**孵化 ai 只能改孵化项目内容，孵化项目以外的只能查看**」。
# 本节原来（T-089）钉的是"低档连读都只能读当前项目"：读别的作品 ⇒
# workspace_scope_denied / workspace_scope_required。D-26 把"读"这一半翻过来了：
#   · 读（permission_level == READ）→ 跨项目**放行**（b / b1 / b2 / b3）；
#   · 写（WRITE / DELETE / SYSTEM）→ 仍只能落在当前项目，项目外照旧拒（b4 / b5）；
#   · 连"当前项目"都确认不了的**写**动作 → 仍 fail-closed（b5）。
# 收紧方向一条没松：被拦下来的依然是被拦在 handler 之前（零数据访问）。
# ============================================================

@pytest.mark.parametrize("profile", LOW_PROFILES)
@pytest.mark.parametrize("tool", ("chapters.list", "characters.list"))
def test_b_d26_低档读别的作品放行(client, profile, tool):
    """D-26：读可跨项目 —— 低档可以查看别的作品，不再 403。"""
    body = _call(client, tool, profile=profile, scope_novel_id=SCOPE_NOVEL,
                 novel_id=OTHER_NOVEL)
    assert body["allowed"] is True, (profile, tool, body)
    assert body["code"] == 0
    if tool == "chapters.list":
        assert [c["id"] for c in body["data"]["items"]] == [OTHER_CHAPTER]
    else:
        assert [c["name"] for c in body["data"]["items"]] == ["别的作品·杏花村·主角"]


@pytest.mark.parametrize("profile", LOW_PROFILES)
def test_b_d26_低档按chapter_id读别的作品的章节放行(client, profile):
    """D-26：chapter.read 读别的作品的章节同样放行（读的是"查看"）。"""
    body = _call(client, "chapter.read", profile=profile,
                 scope_novel_id=SCOPE_NOVEL, chapter_id=OTHER_CHAPTER)
    assert body["allowed"] is True, body
    assert body["data"]["chapter"]["content"] == "别的作品·杏花村 的正文"


def test_b_d26_低档拿不到当前项目时读仍放行(client):
    """D-26：读不需要"当前项目"这个前提 —— 没有它照样能查看别的作品。"""
    body = _call(client, "chapters.list", profile="lzh-incubate", novel_id=OTHER_NOVEL)
    assert body["allowed"] is True, body
    assert [c["id"] for c in body["data"]["items"]] == [OTHER_CHAPTER]


def test_b_d26_读时声明一个不存在的项目也不影响(client):
    """D-26：scope 只是"当前项目"这个锚点；读不挂锚点，锚点验不过也不影响读。"""
    body = _call(client, "chapters.list", profile="lzh-incubate",
                 scope_novel_id="t089-novel-不存在的项目", novel_id=OTHER_NOVEL)
    assert body["allowed"] is True, body


def test_b4_d26_写别的作品仍被拒且handler零调用(monkeypatch):
    """D-26 的另一半：**写**必须落在当前孵化项目里。

    用孵化档真实允许的写工具 world_setting.create：目标作品写成别的作品 ⇒
    workspace_scope_denied，且 handler 一次都没被调用（零数据改动）。
    """
    from types import SimpleNamespace

    calls = []

    def _boom(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("被拒时不得触达 handler")

    import app.core.creative_crud_tools as crud

    monkeypatch.setattr(crud, "_save_world_setting", _boom, raising=False)
    denial = ar.workspace_fence_denial(
        "world_setting.create", {"novel_id": OTHER_NOVEL, "name": "越界设定"},
        SimpleNamespace(tier="incubation", novel_id=None),
        enforce_session_scope=True, requested_scope=SCOPE_NOVEL,
    )
    assert denial is not None, "写别的作品必须被拒"
    assert denial["code"] == "workspace_scope_denied", denial
    assert "只能修改当前项目的内容" in denial["message"], denial["message"]
    assert SCOPE_NOVEL in denial["message"] and OTHER_NOVEL in denial["message"]
    assert calls == [], "被拒时 handler 不得被调用"


def test_b5_d26_写动作在拿不到当前项目时仍fail_closed(monkeypatch):
    """D-26：读不再 fail-closed，但**写**依旧 —— 不知道改的是哪一部，就不许改。"""
    from types import SimpleNamespace

    def _boom(_tier):
        raise RuntimeError("模拟设置表读失败")

    monkeypatch.setattr(ar, "_load_runtime_policy", _boom)
    # 读：D-26 之后不设围栏，策略读失败也不影响（显式给权限级别：本用例只钉读/写的分界，
    # 不依赖该进程里注册表引导到了哪一步）
    read_denial = ar.workspace_fence_denial(
        "chapters.list", {"novel_id": SCOPE_NOVEL},
        SimpleNamespace(tier="incubation", novel_id=None), enforce_session_scope=True,
        permission_level="READ",
    )
    assert read_denial is None, read_denial
    # 写：策略读不出来 = 无从确认范围 ⇒ 拒（fail-closed）
    write_denial = ar.workspace_fence_denial(
        "world_setting.create", {"novel_id": SCOPE_NOVEL},
        SimpleNamespace(tier="incubation", novel_id=None), enforce_session_scope=True,
    )
    assert write_denial is not None, "低档写动作读策略失败必须拒绝，而不是回落到不设限"
    assert write_denial["code"] == "workspace_scope_required"
    assert "只能修改当前项目的内容" in write_denial["message"]

    # global 档维持 T-035 既有语义：策略读失败跳过围栏，不因运维抖动打死老调用方
    global_tier = ar.workspace_fence_denial(
        "world_setting.create", {"novel_id": SCOPE_NOVEL},
        SimpleNamespace(tier="global", novel_id=None), enforce_session_scope=True,
    )
    assert global_tier is None


def test_b6_d26_写时声明的scope不属于本机作品库仍然拒绝(monkeypatch):
    """D-26：读不挂锚点，**写**挂 —— 声明的当前项目编不出来 ⇒ 拒（不降级成放行）。"""
    from types import SimpleNamespace

    denial = ar.workspace_fence_denial(
        "world_setting.create", {"novel_id": SCOPE_NOVEL},
        SimpleNamespace(tier="incubation", novel_id=None),
        enforce_session_scope=True, requested_scope="t089-novel-不存在的项目",
    )
    assert denial is not None, denial
    assert denial["code"] == "workspace_scope_unverified", denial
    assert "只能修改当前项目的内容" in denial["message"]


def test_b_d26_前端上报的当前作品构成写围栏而不拦读(client):
    """没有显式 scope 时，前端上报的"当前聚焦作品"（模型改不到的服务端信号）就是当前项目。

    D-26：它约束的是**写**往哪儿落；读不再被它拦（读可跨项目）。
    """
    from types import SimpleNamespace

    FrontendStateCache().update_active_context(novel_id=SCOPE_NOVEL)
    ok = _call(client, "chapters.list", profile="lzh-incubate", novel_id=SCOPE_NOVEL)
    assert ok["allowed"] is True, ok
    assert ok["data"]["count"] == 1

    # 读别的作品：放行（D-26）
    other = _call(client, "chapters.list", profile="lzh-incubate", novel_id=OTHER_NOVEL)
    assert other["allowed"] is True, other
    assert [c["id"] for c in other["data"]["items"]] == [OTHER_CHAPTER]

    # 写别的作品：同一个"当前项目"信号把它拦下
    denied = ar.workspace_fence_denial(
        "world_setting.create", {"novel_id": OTHER_NOVEL, "name": "越界设定"},
        SimpleNamespace(tier="incubation", novel_id=None),
        enforce_session_scope=True, permission_level="WRITE",
    )
    assert denied is not None, denied
    assert denied["code"] == "workspace_scope_denied"
    assert denied["data"]["scope_source"] == "frontend_active_novel", denied["data"]


# ============================================================
# c) global 档 + 别的作品 ⇒ 仍放行（行为不变，防过度收紧）
# ============================================================

def test_c_global档读别的作品仍放行(client):
    body = _call(client, "chapters.list", profile="lzh-assistant", novel_id=OTHER_NOVEL)
    assert body["allowed"] is True, body
    assert [c["id"] for c in body["data"]["items"]] == [OTHER_CHAPTER]
    assert body["data"]["tier"] == "global"


def test_c_global档没有scope也不受影响(client):
    """global 不要求 scope：既不 workspace_scope_required，也不收窄书架。"""
    body = _call(client, "novels.list", profile="lzh-assistant")
    assert body["allowed"] is True, body
    ids = {item["id"] for item in body["data"]["items"]}
    assert {SCOPE_NOVEL, OTHER_NOVEL} <= ids, body["data"]
    assert "scope" not in body["data"], "global 档不得被收窄"


# ============================================================
# d) novels.list 在低档 ⇒ 全书架元数据 + 如实标注 scope
#
# T-098 改判：书架清单只有书名/作者/题材/字数/章节数，**不含任何正文**。
# 围栏要防的是"读别的作品的内容"，不是"知道用户有哪些书"——孵化第一步（还没有
# 本书）AI 就靠这份清单问"你要续写哪一本"。T-089 的"收窄成当前项目一条 + 
# only_current=True"因此作废：清单不裁，只标注。
# ============================================================

def test_d_低档novels_list返回全书架并标注有围栏(client):
    body = _call(client, "novels.list", profile="lzh-incubate", scope_novel_id=SCOPE_NOVEL)
    assert body["allowed"] is True, body
    ids = {item["id"] for item in body["data"]["items"]}
    assert {SCOPE_NOVEL, OTHER_NOVEL} <= ids, body["data"]
    assert body["data"]["count"] == len(body["data"]["items"])
    assert body["data"]["scope"] == {
        "only_current": False,
        "note": "书架清单（仅元数据，不含正文）",
        "current_novel_id": SCOPE_NOVEL,
    }, body["data"]


def test_d_低档novels_list拿不到当前项目时仍然放行(client):
    """孵化第一步（还没有本书）：连书架都读不到，AI 就无法问"你要续写哪一本"。"""
    body = _call(client, "novels.list", profile="lzh-creative")
    assert body["allowed"] is True, body
    ids = {item["id"] for item in body["data"]["items"]}
    assert {SCOPE_NOVEL, OTHER_NOVEL} <= ids, body["data"]
    assert body["data"]["scope"] == {
        "only_current": False, "note": "书架清单（仅元数据，不含正文）",
    }, body["data"]


# ============================================================
# e) overlay 只补缺不覆盖：门禁按**注册表**判定
# ============================================================

def _overlay_view(monkeypatch, metas):
    """构造一个"注册表里是这些元数据"的门禁注册表视图（真合并逻辑，真 overlay）。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    monkeypatch.setattr(
        AgentToolRegistry, "get_all_tools_metadata", staticmethod(lambda: list(metas))
    )
    return agent_api._GateRegistryView(agent_api._domain_tool_metadata())._registry


def test_e_注册表标WRITE时overlay的READ不得覆盖(monkeypatch):
    """情形二：注册表标 WRITE、overlay 标 READ ⇒ 门禁必须看到 WRITE。"""
    metas = [{
        "name": "chapters.list",
        "description": "（模拟）将来某天被改成写操作",
        "permission_level": "WRITE",
        "parameters": {},
        "category": "narrative",
    }]
    registry_view = _overlay_view(monkeypatch, metas)
    assert registry_view["chapters.list"]["permission_level"] == "WRITE", registry_view
    assert registry_view["chapters.list"]["description"].startswith("（模拟）"), \
        "描述这类非权限字段也不该被 overlay 盖掉（注册表是唯一真源）"


def test_e_注册表标READ时overlay不参与判定(monkeypatch):
    """情形一：注册表标 READ、overlay 无此项 ⇒ 门禁仍按注册表放行（READ）。"""
    metas = [{
        "name": "chapters.list",
        "description": "注册表里的只读描述",
        "permission_level": "READ",
        "parameters": {},
        "category": "narrative",
    }]
    registry_view = _overlay_view(monkeypatch, metas)
    assert registry_view["chapters.list"]["permission_level"] == "READ"
    assert registry_view["chapters.list"]["description"] == "注册表里的只读描述"


def test_e_注册表缺项时overlay才补缺(monkeypatch):
    """overlay 的正向作用仍在：注册表里根本没有的领域工具，元数据由 overlay 补齐。"""
    registry_view = _overlay_view(monkeypatch, [])
    for name in agent_api.DOMAIN_READ_TOOLS:
        assert name in registry_view, f"{name} 既不在注册表也没被 overlay 补上"
        assert registry_view[name]["permission_level"] == "READ"


def test_e_注册表标WRITE时域端点门禁按WRITE拒绝(client, monkeypatch):
    """端到端：同一请求，注册表说 WRITE ⇒ 只读权限档（read_only）当场拒绝。

    这就是"静默提权"的可观测后果：旧写法下门禁看到 READ，就会在只读档里放行
    一个写操作。
    """
    metas = [{
        "name": "chapters.list",
        "description": "（模拟）写操作",
        "permission_level": "WRITE",
        "parameters": {},
        "category": "narrative",
    }]
    _overlay_view(monkeypatch, metas)
    policy = {
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "audit_logging_enabled": True,
        "allow_terminal": False,
        "autonomous_whitelist": [],
        "capabilities": {},
        "access_mode": "read_only",
        "workspace_root": "",
        "workspace_novel_id": "",
    }
    monkeypatch.setattr(ar, "_load_runtime_policy", lambda _tier: (dict(policy), True))
    body = _call(client, "chapters.list", profile="lzh-creative",
                 scope_novel_id=SCOPE_NOVEL, novel_id=SCOPE_NOVEL)
    assert body["allowed"] is False, body
    assert body["error_code"] == "access_mode_denied", body
    assert body["data"]["permission_level"] == "WRITE", body["data"]


# ============================================================
# f) 三档 × 五个领域工具：放行矩阵与新围栏同时成立
# ============================================================

@pytest.mark.parametrize("profile", sorted(PROFILE_TIER))
@pytest.mark.parametrize("tool", sorted(agent_api.DOMAIN_READ_TOOLS))
def test_f_三档五工具在新围栏下仍全部放行(client, profile, tool):
    args = {"novels.list": {}, "chapters.list": {"novel_id": SCOPE_NOVEL},
            "chapter.read": {"chapter_id": SCOPE_CHAPTER},
            "outline.current": {"novel_id": SCOPE_NOVEL},
            "characters.list": {"novel_id": SCOPE_NOVEL}}[tool]
    body = _call(client, tool, profile=profile, scope_novel_id=SCOPE_NOVEL, **args)
    assert body["allowed"] is True, (profile, tool, body)
    assert body["data"]["tier"] == PROFILE_TIER[profile]
    assert body["data"]["permission_level"] == "READ"


# ============================================================
# T-098 问题 A：元数据不受**内容**围栏限制；内容型工具仍然 fail-closed
#
# 用户裁定：novels.list 只返回书名/作者/题材/字数/章节数这类清单信息，不含任何正文。
# 围栏要防的是"读别的作品的**内容**"，不是"知道有哪些书"——孵化第一步（还没有本书）
# AI 就靠这份清单问"你要续写哪一本"。
# ============================================================

@pytest.mark.parametrize("profile", LOW_PROFILES)
def test_t098_a_低档无围栏novels_list放行且返回全书架(client, profile):
    body = _call(client, "novels.list", profile=profile)
    assert body["allowed"] is True, body
    ids = {item["id"] for item in body["data"]["items"]}
    assert {SCOPE_NOVEL, OTHER_NOVEL} <= ids, "低档必须看见全书架元数据（不许裁成一条）"
    assert body["data"]["count"] == len(body["data"]["items"])
    assert body["data"]["scope"] == {
        "only_current": False, "note": "书架清单（仅元数据，不含正文）",
    }, body["data"]
    assert body["data"]["tier"] == PROFILE_TIER[profile]


@pytest.mark.parametrize("profile", LOW_PROFILES)
@pytest.mark.parametrize("tool,args", [
    ("chapters.list", {"novel_id": SCOPE_NOVEL}),
    ("chapter.read", {"chapter_id": SCOPE_CHAPTER}),
    ("outline.current", {"novel_id": SCOPE_NOVEL}),
    ("characters.list", {"novel_id": SCOPE_NOVEL}),
])
def test_t098_b_d26_低档无当前项目时内容型工具仍可读(client, profile, tool, args):
    """D-26：读不需要"当前项目"这个前提 —— 没有它照样能查看内容，不再 fail-closed。

    依据 D-26（用户裁定）：孵化 AI 项目外只能查看 ⇒ 只读不受作品围栏约束。
    **写**动作仍然是 fail-closed，见 test_b5_d26_写动作在拿不到当前项目时仍fail_closed。
    """
    body = _call(client, tool, profile=profile, **args)
    assert body["allowed"] is True, (tool, body)
    assert body["code"] == 0


@pytest.mark.parametrize("profile", LOW_PROFILES)
def test_t098_c_d26_低档读本作品与别的作品都放行(client, profile):
    """D-26：读这一侧不再区分"本项目 / 别的作品"，两个方向都要能读到真数据。"""
    ok = _call(client, "chapter.read", profile=profile,
               scope_novel_id=SCOPE_NOVEL, chapter_id=SCOPE_CHAPTER)
    assert ok["allowed"] is True, ok
    assert ok["data"]["chapter"]["content"] == "当前项目·梨山食记 的正文"

    other = _call(client, "chapter.read", profile=profile,
                  scope_novel_id=SCOPE_NOVEL, chapter_id=OTHER_CHAPTER)
    assert other["allowed"] is True, other
    assert other["data"]["chapter"]["content"] == "别的作品·杏花村 的正文"


# ============================================================
# T-098 问题 B：进程内通路（注册表直调）必须过同一道围栏
#
# 孵化 / 创作两条循环不走端点，而是 execute_and_audit → AgentToolRegistry.execute_tool
# → 领域 handler。围栏曾只挂在端点上，于是"低档读别的作品"在循环里一路畅通。
# 下面这些用例直接调注册表（不经端点），证明同一道判定已经接到这条通路上。
# ============================================================

def _registry_ready():
    """按生产 startup 注册全量工具（注册表是进程级缓存，重复调用幂等）。"""
    from app.core.agent_tool_registry import initialize_v10_tools

    initialize_v10_tools()


def _low_ctx(tier: str = "incubation", novel_id: str = SCOPE_NOVEL):
    from app.core.agent_runtime import RuntimeContext

    return RuntimeContext(tier=tier, novel_id=novel_id)


def _run_inprocess(tool: str, args: dict, ctx):
    """进程内直调：只经过注册表，不经过任何端点。

    inprocess_session_ctx 就是 execute_and_audit 在生产链路上用的那个入口——
    循环调工具时会把会话上下文（档位 / 当前项目）交下去。
    """
    from app.core.agent_runtime import inprocess_session_ctx
    from app.core.agent_tool_registry import AgentToolRegistry

    async def _run():
        with inprocess_session_ctx(ctx):
            return await AgentToolRegistry.execute_tool(tool, dict(args))

    return asyncio.run(_run())


def test_t098_d_d26_进程内直调chapter_read读别的作品放行():
    """D-26：不经端点、直调注册表，低档读别的作品的正文同样放行（读可跨项目）。"""
    _registry_ready()
    FrontendStateCache().update_active_context(novel_id=SCOPE_NOVEL)

    out = _run_inprocess("chapter.read", {"chapter_id": OTHER_CHAPTER}, _low_ctx())
    assert out.get("success") is True, out
    assert out["data"]["chapter"]["content"] == "别的作品·杏花村 的正文"

    out2 = _run_inprocess(
        "chapter.read", {"novel_id": OTHER_NOVEL, "chapter_id": OTHER_CHAPTER}, _low_ctx()
    )
    assert out2.get("success") is True, out2
    assert out2["data"]["chapter"]["content"] == "别的作品·杏花村 的正文"


def test_t098_d2_d26_进程内低档无当前项目时内容型工具仍可读():
    """D-26：读不受"当前项目"约束 —— 没有它，注册表直调也照读。"""
    _registry_ready()
    for tool, args in (
        ("chapters.list", {"novel_id": SCOPE_NOVEL}),
        ("outline.current", {"novel_id": SCOPE_NOVEL}),
        ("characters.list", {"novel_id": SCOPE_NOVEL}),
        ("chapter.read", {"chapter_id": SCOPE_CHAPTER}),
    ):
        out = _run_inprocess(tool, args, _low_ctx())
        assert out.get("success") is True, (tool, out)


def test_t098_d5_d26_进程内低档写别的作品仍被拒且零数据改动(monkeypatch):
    """D-26 的另一半（进程内通路）：写落在别的作品上 ⇒ 拒，理由是"只能修改当前项目"。"""
    _registry_ready()
    FrontendStateCache().update_active_context(novel_id=SCOPE_NOVEL)
    denial, meta = asyncio.run(ar.inprocess_domain_guard(
        "world_setting.create", {"novel_id": OTHER_NOVEL, "name": "越界设定"}, _low_ctx(),
    ))
    assert denial is not None, "写别的作品必须被拒（进程内通路同样是这条判定）"
    assert denial["code"] == "workspace_scope_denied", denial
    assert "只能修改当前项目的内容" in denial["message"], denial["message"]
    assert meta["session_scoped"] is True and meta["scope"] == SCOPE_NOVEL, meta


def test_t098_d3_进程内低档读本作品放行():
    """围栏不是"一律拒"：读当前项目的内容照常读到真数据。"""
    _registry_ready()
    FrontendStateCache().update_active_context(novel_id=SCOPE_NOVEL)

    ok = _run_inprocess("chapter.read", {"chapter_id": SCOPE_CHAPTER}, _low_ctx())
    assert ok.get("success") is True, ok
    assert ok["data"]["chapter"]["content"] == "当前项目·梨山食记 的正文"

    ok_list = _run_inprocess("chapters.list", {"novel_id": SCOPE_NOVEL}, _low_ctx())
    assert ok_list.get("success") is True, ok_list
    assert [c["id"] for c in ok_list["data"]["items"]] == [SCOPE_CHAPTER]


def test_t098_d4_d26_孵化循环执行原语execute_and_audit放行跨项目读_拦住跨项目写(monkeypatch):
    """循环真正走的那条链路（execute_and_audit → 注册表）在 D-26 下的两半：

    读：跨项目放行；写：落在别的作品上 ⇒ 被拒且 handler 零调用。
    """
    from app.core.agent_runtime import RuntimeContext, execute_and_audit
    from app.core.agent_tool_registry import AgentToolRegistry

    _registry_ready()
    FrontendStateCache().update_active_context(novel_id=SCOPE_NOVEL)
    ctx = RuntimeContext(tier="incubation", novel_id=0)

    # 读：跨项目放行（D-26）
    read_tr = asyncio.run(execute_and_audit(
        {"name": "chapter.read",
         "arguments": {"novel_id": OTHER_NOVEL, "chapter_id": OTHER_CHAPTER}},
        ctx, registry=AgentToolRegistry,
    ))
    assert read_tr.success is True, read_tr.result
    assert "别的作品·杏花村 的正文" in str(read_tr.result)

    # 写：跨项目仍被拦（拦在 handler 之前 —— 判定发生在 inprocess_domain_guard 里）
    from app.core import agent_runtime as _ar

    denial, _meta = asyncio.run(_ar.inprocess_domain_guard(
        "world_setting.create", {"novel_id": OTHER_NOVEL, "name": "越界设定"}, ctx,
    ))
    assert denial is not None and denial["code"] == "workspace_scope_denied", denial
    assert "只能修改当前项目的内容" in denial["message"], denial["message"]


def test_t098_e_进程内低档novels_list放行且给全书架():
    """B 的判定对元数据工具是**放行**：没有围栏也照给全书架（问题 A 的要求）。"""
    _registry_ready()
    no_fence = _run_inprocess("novels.list", {}, _low_ctx())
    assert no_fence.get("success") is True, no_fence
    shelf = no_fence["data"]
    ids = {item["id"] for item in shelf["items"]}
    assert {SCOPE_NOVEL, OTHER_NOVEL} <= ids, shelf
    assert shelf["scope"] == {
        "only_current": False, "note": "书架清单（仅元数据，不含正文）",
    }, shelf

    FrontendStateCache().update_active_context(novel_id=SCOPE_NOVEL)
    fenced = _run_inprocess("novels.list", {}, _low_ctx())
    fenced_shelf = fenced["data"]
    assert {item["id"] for item in fenced_shelf["items"]} >= {SCOPE_NOVEL, OTHER_NOVEL}, fenced_shelf
    assert fenced_shelf["scope"] == {
        "only_current": False,
        "note": "书架清单（仅元数据，不含正文）",
        "current_novel_id": SCOPE_NOVEL,
    }, fenced_shelf


def test_t098_f_global档两条通路都不受影响(client):
    """global（全局助手）是用户明确在用的跨作品工具：端点与进程内都逐位不变。"""
    _registry_ready()
    body = _call(client, "chapter.read", profile="lzh-assistant", chapter_id=OTHER_CHAPTER)
    assert body["allowed"] is True, body
    assert body["data"]["chapter"]["content"] == "别的作品·杏花村 的正文"

    # 进程内：global 档 ctx
    out = _run_inprocess("chapter.read", {"chapter_id": OTHER_CHAPTER}, _low_ctx(tier="global"))
    assert out.get("success") is True, out
    assert out["data"]["chapter"]["content"] == "别的作品·杏花村 的正文"

    # 进程内：没有会话上下文（工作流 / 作业 / 插件等内部直调）⇒ 档位缺失 = global
    out2 = _run_inprocess("chapter.read", {"chapter_id": OTHER_CHAPTER}, None)
    assert out2.get("success") is True, out2
    assert out2["data"]["chapter"]["content"] == "别的作品·杏花村 的正文"

    # global 的 novels.list 不标注 scope（不收窄，也不多出新字段）
    out3 = _run_inprocess("novels.list", {}, _low_ctx(tier="global"))
    assert "scope" not in (out3.get("data") or {}), out3


# ============================================================

# T-105 ①：循环入参 novel_id = 服务端会话事实（孵化 / 创作都拿得到"当前项目"）
#
# 缺口：RuntimeContext 没有 novel_id_is_session_context 声明位 ⇒ resolve_session_scope
# 的 ③ 分支永远跳过；④ 前端上报在 app/ 里零调用方 ⇒ 进程内低档只剩"用户手设策略"
# 一个来源（默认空）⇒ 内容型工具全被 workspace_scope_required 拒，孵化助手读不到
# 本作品的大纲与章节（功能退步）。
# 新语义：这个 novel_id 是**调用方（我们的后端）**为该次会话确定的，不是模型在
# 工具参数里自报的 ⇒ 它是可信的会话事实（api/agent.py 里模型自报的仍显式 False）。
#
# 作品 id 夹具用**纯数字**：生产 id 是 str(int(datetime.now().timestamp()*1000))
# （api/novel.py:256），而循环的 RuntimeContext 把 novel_id 规约成 int —— 与生产同形。
# ============================================================

N105 = "9105261001"
OTHER105 = "9105261002"
CH105 = "9105261001-ch"
OTHER_CH105 = "9105261002-ch"


@pytest.fixture(scope="module", autouse=True)
def _t105_numeric_novels(_real_schema_and_rows):
    """再造两部**数字 id**作品（当前项目 / 别的作品），与生产 id 同形。"""
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        for novel, chapter, title in (
            (N105, CH105, "T105 当前项目"),
            (OTHER105, OTHER_CH105, "T105 别的作品"),
        ):
            cur.execute("DELETE FROM chapters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM characters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM novels WHERE id = ?", (novel,))
            cur.execute(
                "INSERT INTO novels (id, title, description, genre, tags, status, word_count,"
                " author, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (novel, title, "T-105 夹具", "美食", "[]", "draft", 10,
                 "测试作者", "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
            )
            cur.execute(
                "INSERT INTO chapters (id, novel_id, title, content, chapter_number,"
                " word_count, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (chapter, novel, f"{title}·第一章", f"{title} 的正文", 1, 8,
                 "draft", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
        conn.commit()
    finally:
        conn.close()
    yield
    conn = sqlite3.connect(str(DATABASE_PATH))
    try:
        cur = conn.cursor()
        for novel in (N105, OTHER105):
            cur.execute("DELETE FROM chapters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM characters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM novels WHERE id = ?", (novel,))
        conn.commit()
    finally:
        conn.close()


def _tc(name: str, **args) -> dict:
    return {"id": f"call_{name}", "name": name, "arguments": args}


def _tool_results(events) -> dict:
    return {
        str((payload or {}).get("tool") or ""): (payload or {})
        for etype, payload in events
        if etype == "tool_result"
    }


def _run_incubate_loop(monkeypatch, *, novel_id, tool_names, tool_calls, tier="incubation"):
    """真实装配：真注册表 + 真循环（只有 planner / 终稿 LLM 是桩）。

    调用口径与 api/incubate.py 一致（build_readonly_tool_loop 只额外钉
    tool_names / allow_write），novel_id 由调用方传入 —— 正是"会话事实"的来源。
    """
    from app.core.assistant_tool_loop import AssistantToolOutcome, run_assistant_tool_loop
    from tests.llm.test_assistant_tool_loop import _make_emit

    rounds = [
        {"content": "", "tool_calls": list(tool_calls), "finish_reason": "tool_calls"},
        {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"},
    ]
    state = {"i": 0}

    async def _fake_llm(messages, **kwargs):
        index = state["i"]
        state["i"] += 1
        return rounds[min(index, len(rounds) - 1)]

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", _fake_llm)

    events, outcome = [], AssistantToolOutcome()

    async def _drive():
        async for _ in run_assistant_tool_loop(
            user_message="读一下我正在写的这一章",
            history_messages=[], novel_id=novel_id,
            emit=_make_emit(events), outcome=outcome,
            provider="deepseek", api_key="k", base_url="https://api.test/v1", model="m",
            max_rounds=3, allow_write=False, allow_web=False,
            tool_names=list(tool_names), tier=tier,
        ):
            pass

    asyncio.run(_drive())
    return events, outcome


def _session_fact_ctx(tier: str = "incubation", novel_id=N105):
    """低档会话上下文：声明 novel_id 是服务端会话事实（生产构造点同款）。"""
    from app.core.agent_runtime import RuntimeContext

    return RuntimeContext(tier=tier, novel_id=novel_id, novel_id_is_session_context=True)


def _forbid_registered_tool(monkeypatch, name: str):
    """把已注册工具的实现换成会炸的替身：被拒路径一旦触达 handler，测试立刻红。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    info = AgentToolRegistry.get_tool_metadata(name)
    assert info is not None, f"{name} 未注册（无法证明零数据访问）"

    def _boom(*_a, **_k):
        raise AssertionError(f"{name} 被围栏拒绝时不得执行 handler（零数据访问）")

    monkeypatch.setitem(info, "func", _boom)


# 12 个姊妹内容工具：参数带 novel_id 即可读别的作品正文（T-105 B 的治理对象）
SIBLING_TARGET_TOOLS = (
    ("hybrid_search", {"query": "梨山食记"}),
    ("query_chapters", {}),
    ("query_characters", {}),
    ("query_world_settings", {}),
    ("query_timeline", {}),
    ("query_foreshadows", {}),
    ("query_causality", {}),
    ("read_chapter_content", {"chapter_id": OTHER_CH105}),
    ("list_outline_versions", {}),
    ("query_contradictions", {}),
    ("contradiction_chain", {}),
    ("query_methodology", {}),
)


def test_t105_a_孵化循环真实装配_会话事实让本作品内容读得到(monkeypatch):
    """a) novel_id=N 的孵化会话读本作品内容 ⇒ 放行且真拿到内容（证明 A 修好了）。"""
    _registry_ready()
    FrontendStateCache()._active_novel_id = 0   # 只留"会话事实"这一条来源
    events, outcome = _run_incubate_loop(
        monkeypatch, novel_id=N105,
        tool_names=("read_chapter_content", "list_outline_versions", "chapter.read"),
        tool_calls=[
            _tc("read_chapter_content", novel_id=N105, chapter_id=CH105),
            _tc("list_outline_versions", novel_id=N105),
            _tc("chapter.read", chapter_id=CH105),
        ],
    )
    results = _tool_results(events)
    assert outcome.tool_calls_executed == 3, results
    for name in ("read_chapter_content", "list_outline_versions", "chapter.read"):
        assert results[name].get("status") in ("success", "done"), results.get(name)
        assert "error" not in results[name], results.get(name)
    assert "只能读取当前项目的内容" not in str(results)
    assert "T105 当前项目 的正文" in str(results["read_chapter_content"].get("result"))
    assert "T105 当前项目 的正文" in str(results["chapter.read"].get("result"))


@pytest.mark.parametrize("tool,args", SIBLING_TARGET_TOOLS)
def test_t105_b_d26_低档带别的作品novel_id的读放行(monkeypatch, tool, args):
    """b) D-26：姊妹内容工具带**别的** novel_id ⇒ 放行（读可跨项目）。

    原来这条钉的是 workspace_scope_denied + handler 零调用（T-089 口径）。
    D-26（用户裁定）：「孵化项目以外的只能查看」⇒ 读别的作品是**允许的**，
    这里改成"不许再以作品围栏拒掉读"，是否读到数据由各工具自身语义决定。
    """
    from app.core.agent_runtime import execute_and_audit
    from app.core.agent_tool_registry import AgentToolRegistry

    _registry_ready()
    tr = asyncio.run(execute_and_audit(
        {"name": tool, "arguments": {**args, "novel_id": OTHER105}},
        _session_fact_ctx(), registry=AgentToolRegistry,
    ))
    assert (tr.result or {}).get("error_code") != "workspace_scope_denied", (tool, tr.result)
    assert "只能修改当前项目的内容" not in str(tr.error or ""), tr.error


def test_t105_b2_低档姊妹工具读本作品放行():
    """b2) 同一道判定不是"一律拒"：目标作品 = 当前项目 ⇒ 照读本作品数据。"""
    from app.core.agent_runtime import execute_and_audit
    from app.core.agent_tool_registry import AgentToolRegistry

    _registry_ready()
    tr = asyncio.run(execute_and_audit(
        {"name": "read_chapter_content",
         "arguments": {"novel_id": N105, "chapter_id": CH105}},
        _session_fact_ctx(), registry=AgentToolRegistry,
    ))
    assert tr.success is True, tr.result
    assert "T105 当前项目 的正文" in str(tr.result), tr.result

    tr2 = asyncio.run(execute_and_audit(
        {"name": "query_chapters", "arguments": {"novel_id": N105}},
        _session_fact_ctx(), registry=AgentToolRegistry,
    ))
    assert tr2.success is True, tr2.result
    assert [row["id"] for row in tr2.result["data"]] == [CH105], tr2.result


# ------------------------------------------------------------
# c) 创作侧同一口径：构造点声明会话事实 + 放行本作品 / 拒绝别的作品
# ------------------------------------------------------------

def _capture_creative_build(monkeypatch):
    """记录 CreativeAgentLoop.run 里 LoopContext 的构造实参（生产构造点原样）。"""
    from app.core import creative_agent_loop as cal

    captured: dict = {}

    class _StopAfterBuild(Exception):
        pass

    def _factory(**kwargs):
        captured.update(kwargs)
        raise _StopAfterBuild("构造点已捕获，提前中止真实循环")

    monkeypatch.setattr(cal, "LoopContext", _factory)
    return captured


def test_t105_c_创作循环构造点声明会话事实并且同口径放行与拒绝(monkeypatch):
    from app.core.agent_runtime import SessionType
    from app.core.creative_agent_loop import AgentLoopConfig, CreativeAgentLoop, LoopContext

    _registry_ready()
    captured = _capture_creative_build(monkeypatch)
    loop = CreativeAgentLoop(AgentLoopConfig(enable_tool_policy=False))
    try:
        asyncio.run(loop.run(
            user_message="读一下这一章", novel_id=N105,
            session_type=SessionType.CREATIVE, tier="creative",
            skip_prompt_assembly=True,
        ))
    except AssertionError:
        raise
    except Exception as exc:  # noqa: BLE001 - 中止手段；断言以 captured 为准
        assert "构造点已捕获" in str(exc), exc
    assert captured.get("novel_id_is_session_context") is True, (
        "创作循环的构造点必须声明 novel_id 是会话事实，否则创作侧读不到本作品"
    )

    ctx = LoopContext(
        session_type=SessionType.CREATIVE, novel_id=N105, tier="creative",
        novel_id_is_session_context=captured["novel_id_is_session_context"],
    )
    ok = asyncio.run(loop._execute_single_tool(
        {"name": "read_chapter_content",
         "arguments": {"novel_id": N105, "chapter_id": CH105}}, ctx,
    ))
    assert ok.success is True, ok.result
    assert "T105 当前项目 的正文" in str(ok.result), ok.result

    # D-26（用户裁定）：读别的作品 = 允许的"查看"，创作侧同一口径
    other = asyncio.run(loop._execute_single_tool(
        {"name": "read_chapter_content",
         "arguments": {"novel_id": OTHER105, "chapter_id": OTHER_CH105}}, ctx,
    ))
    assert other.success is True, other.result
    assert "T105 别的作品 的正文" in str(other.result), other.result


# ------------------------------------------------------------
# d) 不带 novel_id 的工具在低档不受影响（不把循环整块打死）
# ------------------------------------------------------------

def test_t105_d_不带novel_id的工具在低档不受影响(monkeypatch):
    from app.core.agent_runtime import execute_and_audit
    from app.core.agent_tool_registry import AgentToolRegistry

    _registry_ready()
    info = AgentToolRegistry.get_tool_metadata("web_search")
    assert info is not None

    async def _fake_web_search(query="", max_results=5):
        return [{"title": "外部事实", "url": "https://example.com/x", "snippet": "s"}]

    monkeypatch.setitem(info, "func", _fake_web_search)
    monkeypatch.setitem(info, "is_async", True)

    tr = asyncio.run(execute_and_audit(
        {"name": "web_search", "arguments": {"query": "高武 在榜 趋势"}},
        _session_fact_ctx(), registry=AgentToolRegistry,
    ))
    assert tr.success is True, tr.result
    assert tr.result.get("data"), tr.result
    assert "workspace_scope" not in str(tr.result), tr.result
    assert "只能读取当前项目的内容" not in str(tr.result), tr.result


# ------------------------------------------------------------
# e) novels.list（元数据）继续放行且带 scope 标注
# ------------------------------------------------------------

def test_t105_e_低档novels_list仍放行且带scope标注():
    _registry_ready()
    out = _run_inprocess("novels.list", {}, _session_fact_ctx())
    assert out.get("success") is True, out
    shelf = out["data"]
    assert {item["id"] for item in shelf["items"]} >= {N105, OTHER105}, shelf
    assert shelf["scope"]["current_novel_id"] == N105, shelf["scope"]
    assert shelf["scope"]["only_current"] is False, shelf["scope"]


# ------------------------------------------------------------
# f) global 档两条通路都不受影响
# ------------------------------------------------------------

def test_t105_f_global档两条通路都不受影响(client):
    from app.core.agent_runtime import execute_and_audit
    from app.core.agent_tool_registry import AgentToolRegistry

    _registry_ready()
    tr = asyncio.run(execute_and_audit(
        {"name": "read_chapter_content",
         "arguments": {"novel_id": OTHER105, "chapter_id": OTHER_CH105}},
        _session_fact_ctx(tier="global", novel_id=""), registry=AgentToolRegistry,
    ))
    assert tr.success is True, tr.result
    assert "T105 别的作品 的正文" in str(tr.result), tr.result

    body = _call(client, "chapter.read", profile="lzh-assistant",
                 novel_id=OTHER_NOVEL, chapter_id=OTHER_CHAPTER)
    assert body["allowed"] is True, body
    assert body["data"]["chapter"]["content"] == "别的作品·杏花村 的正文"


# ------------------------------------------------------------
# g) 拿不到 scope ⇒ 内容型工具仍 fail-closed（不许回退成"不设限"）
# ------------------------------------------------------------

@pytest.mark.parametrize("tool,args", SIBLING_TARGET_TOOLS)
def test_t105_g_d26_拿不到当前项目时姊妹内容工具不再fail_closed(monkeypatch, tool, args):
    """g) D-26：读不需要"当前项目" —— 拿不到也只是不锚定，不再 workspace_scope_required。

    fail-closed 保留给**写**动作，见 test_b5_d26_写动作在拿不到当前项目时仍fail_closed
    与 test_t109_g_d26_写工具仍被锚定。
    """
    from app.core.agent_runtime import RuntimeContext, execute_and_audit
    from app.core.agent_tool_registry import AgentToolRegistry

    _registry_ready()
    ctx = RuntimeContext(tier="incubation", novel_id="")   # 未声明会话事实 + 前端无上报
    tr = asyncio.run(execute_and_audit(
        {"name": tool, "arguments": {**args, "novel_id": N105}},
        ctx, registry=AgentToolRegistry,
    ))
    assert (tr.result or {}).get("error_code") != "workspace_scope_required", (tool, tr.result)
    assert "只能修改当前项目的内容" not in str(tr.error or ""), tr.error


# ------------------------------------------------------------
# h) A 的第二条来源：前端上报的当前作品必须真的写进缓存（否则永不生效）
# ------------------------------------------------------------

def test_t105_h_前端上报的当前作品真的写进缓存():
    import pathlib

    from app import main as main_module
    from app.core.agent_runtime import RuntimeContext, resolve_session_scope

    src = pathlib.Path(main_module.__file__).read_text(encoding="utf-8")
    assert "update_active_context" in src, (
        "user_sensory_sync 必须把 active_novel_id 写进 FrontendStateCache，"
        "否则 resolve_session_scope 的 ④ 号来源永远读不到"
    )

    # 行为侧：缓存里真有值时，低档即使没有会话事实也定位得到当前项目（两条来源互为兜底）
    FrontendStateCache().update_active_context(novel_id=N105)
    scope, source, denial = resolve_session_scope(
        "query_chapters", RuntimeContext(tier="incubation", novel_id="")
    )
    assert (scope, source, denial) == (N105, "frontend_active_novel", None), (scope, source, denial)


# ============================================================
# T-109 缺口 A：低档"模型不填 novel_id"时，会话事实必须补进参数
#
# T-105 的 session_scope_argument_denial 只在参数里 novel_id **非空**时判定，
# 于是 hybrid_search / query_methodology / query_contradictions 这类"novel_id 有默认
# 空值"的姊妹工具只要模型不填，围栏就形同不存在 —— hybrid_search 落到 fts5_search 的
# 全局分支（SQL 只 MATCH、不带 novel_id 过滤），直接把**别的作品**的正文片段捞回来。
# 新语义（与 T-101「模型漏填写工具就透明补上」同款）：低档执行前，若工具 schema 确实
# 接受 novel_id 而模型没填 ⇒ 用会话事实里的当前作品补上；拿不到当前作品 ⇒
# workspace_scope_required（fail-closed，绝不退回"没有围栏"）；global 档不补
# （跨作品读是它明确在用的能力，行为逐位不变）。
# ============================================================

N109 = "9105262001"
OTHER109 = "9105262002"
CH109 = "9105262001-ch"
OTHER_CH109 = "9105262002-ch"
T109_ANCHOR = "梨山锚点"          # 两部作品正文里**都**出现的词：跨作品命中与否的证据
T109_OWN_TEXT = "T109 当前项目"
T109_OTHER_TEXT = "T109 别的作品"


@pytest.fixture(scope="module", autouse=True)
def _t109_two_novels_indexed(_t105_numeric_novels):
    """再造两部作品并确保它们的章节进了 chapters_fts（否则检索断言是空真）。"""
    import pathlib

    from app.core.paths import DATABASE_PATH as _db_path
    from app.services.fts5_search import FTS5SearchEngine

    conn = sqlite3.connect(str(_db_path))
    try:
        cur = conn.cursor()
        for novel, chapter, title in (
            (N109, CH109, T109_OWN_TEXT),
            (OTHER109, OTHER_CH109, T109_OTHER_TEXT),
        ):
            cur.execute("DELETE FROM chapters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM novels WHERE id = ?", (novel,))
            cur.execute(
                "INSERT INTO novels (id, title, description, genre, tags, status, word_count,"
                " author, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (novel, title, "T-109 夹具", "美食", "[]", "draft", 20,
                 "测试作者", "2026-01-01T00:00:00", "2026-01-02T00:00:00"),
            )
            cur.execute(
                "INSERT INTO chapters (id, novel_id, title, content, chapter_number,"
                " word_count, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (chapter, novel, f"{title}·第一章",
                 f"{title} 的正文：{T109_ANCHOR} 在此", 1, 16, "draft",
                 "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
            )
        conn.commit()
    finally:
        conn.close()

    # 生产 hybrid_search() 用 settings.data_path/app.db 建引擎：与测试库必须是同一个，
    # 否则索引建在一处、查询落在另一处，下面所有断言都会变成"空结果真"。
    default_engine = FTS5SearchEngine()
    assert pathlib.Path(default_engine.db_path).resolve() == pathlib.Path(_db_path).resolve(), (
        default_engine.db_path, _db_path)

    engine = FTS5SearchEngine(db_path=pathlib.Path(_db_path))
    for novel in (N109, OTHER109):
        asyncio.run(engine.ensure_index(novel))

    yield

    conn = sqlite3.connect(str(_db_path))
    try:
        cur = conn.cursor()
        for novel in (N109, OTHER109):
            cur.execute("DELETE FROM chapters WHERE novel_id = ?", (novel,))
            cur.execute("DELETE FROM novels WHERE id = ?", (novel,))
        conn.commit()
    finally:
        conn.close()


def _t109_ctx(tier: str = "incubation", novel_id: str = N109):
    """低档会话上下文：novel_id 声明为服务端会话事实（生产构造点同款）。"""
    from app.core.agent_runtime import RuntimeContext

    return RuntimeContext(
        tier=tier,
        novel_id=novel_id,
        novel_id_is_session_context=bool(str(novel_id or "").strip()),
    )


def _t109_run(tool: str, args: dict, ctx):
    """唯一执行入口（孵化 / 创作两条循环都经这里）：返回 ToolCallResult。"""
    from app.core.agent_runtime import execute_and_audit
    from app.core.agent_tool_registry import AgentToolRegistry

    return asyncio.run(execute_and_audit(
        {"name": tool, "arguments": dict(args)}, ctx, registry=AgentToolRegistry,
    ))


def _t109_hit_ids(result) -> set:
    """hybrid_search 结果里出现的作品 id 集合。

    兼容两种形状：注册表/执行原语的包装体 {"success":..,"data":{"results":..}}
    与直接调服务拿到的 {"results":..}。
    """
    node = result.get("data") if isinstance(result, dict) and "data" in result else result
    rows = (node or {}).get("results") or [] if isinstance(node, dict) else []
    return {str(row.get("novel_id")) for row in rows}


def test_t109_a_d26_低档读工具不再被锚定_跨作品命中是允许的(monkeypatch):
    """a) D-26：读工具不再被"当前项目"锚定 —— 同一句查询跨作品命中，是允许的"查看"。

    原口径（T-109）：不填 novel_id ⇒ 补成当前作品，只读得到 N（跨作品片段一出现就红）。
    D-26（用户裁定）：「孵化项目以外的只能查看」⇒ 读可以跨项目，锚定反而把能力改窄。
    锚定**保留给写**：见 test_t109_g_d26_写工具仍被锚定。
    """
    import json

    from app.services.fts5_search import hybrid_search as _raw_hybrid

    _registry_ready()
    FrontendStateCache()._active_novel_id = 0        # 只留"会话事实"一个来源

    tr = _t109_run("hybrid_search", {"query": T109_ANCHOR}, _t109_ctx())
    assert tr.success is True, tr.result
    assert not str((tr.arguments or {}).get("novel_id") or "").strip(), (
        "读工具不该被锚定：%r" % (tr.arguments,)
    )
    assert _t109_hit_ids(tr.result) >= {N109, OTHER109}, tr.result

    body = json.dumps(tr.result, ensure_ascii=False)
    assert T109_ANCHOR in body, body
    assert T109_OWN_TEXT in body and T109_OTHER_TEXT in body, body

    # 与直接调服务的口径一致（没有"低档偷偷裁过结果"这回事）
    raw = asyncio.run(_raw_hybrid(query=T109_ANCHOR, limit=20))
    assert _t109_hit_ids(raw) >= {N109, OTHER109}, raw


@pytest.mark.parametrize("tool", ("query_methodology", "query_contradictions"))
def test_t109_b_d26_低档不填novel_id的两个查询工具不再被锚定(monkeypatch, tool):
    """b) D-26：这两个也是**读**工具 —— 不填 novel_id 就是不填，不再补成当前作品。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    _registry_ready()
    FrontendStateCache()._active_novel_id = 0
    info = AgentToolRegistry.get_tool_metadata(tool)
    assert info is not None, tool
    seen: dict = {}

    async def _spy(**kwargs):
        seen.update(kwargs)
        return {"tool": tool, "novel_id": kwargs.get("novel_id")}

    monkeypatch.setitem(info, "func", _spy)
    monkeypatch.setitem(info, "is_async", True)

    tr = _t109_run(tool, {}, _t109_ctx())
    assert tr.success is True, tr.result
    assert not str(seen.get("novel_id") or "").strip(), seen   # handler 收到的不是被改写过的目标
    assert not str((tr.arguments or {}).get("novel_id") or "").strip(), tr.arguments


@pytest.mark.parametrize("tool,args", (
    ("hybrid_search", {"query": T109_ANCHOR}),
    ("query_methodology", {}),
    ("query_contradictions", {}),
))
def test_t109_c_d26_低档显式传别的作品时读放行_参数不被改写(monkeypatch, tool, args):
    """c) D-26：显式给别的作品 ⇒ 读放行，且服务端**不改写**模型给的目标（读的是它要的那部）。"""
    _registry_ready()

    tr = _t109_run(tool, {**args, "novel_id": OTHER109}, _t109_ctx())
    assert str((tr.arguments or {}).get("novel_id")) == OTHER109, tr.arguments
    assert (tr.result or {}).get("error_code") != "workspace_scope_denied", (tool, tr.result)
    assert "只能修改当前项目的内容" not in str(tr.error or ""), tr.error


@pytest.mark.parametrize("tool,args", (
    ("hybrid_search", {"query": T109_ANCHOR}),
    ("query_methodology", {}),
    ("query_contradictions", {}),
))
def test_t109_d_d26_低档拿不到当前项目时读不再fail_closed(monkeypatch, tool, args):
    """d) D-26：读没有"当前项目"这个前提 ⇒ 不再 workspace_scope_required（写仍 fail-closed）。"""
    _registry_ready()

    tr = _t109_run(tool, args, _t109_ctx(novel_id=""))   # 完全不填 novel_id，且无会话事实
    assert (tr.result or {}).get("error_code") != "workspace_scope_required", (tool, tr.result)
    assert "只能修改当前项目的内容" not in str(tr.error or ""), tr.error


def test_t109_g_d26_写工具仍被锚定到当前项目(monkeypatch):
    """g) D-26 的另一半：**写**工具不填 novel_id 时仍锚定到当前项目（否则就是跨项目乱改）。"""
    from app.core.agent_runtime import backfill_session_scope_argument

    _registry_ready()
    FrontendStateCache()._active_novel_id = 0
    # 用 schema 真的声明了 novel_id 的写工具（补锚定只给收得下这个参数的工具补）
    args, denial = backfill_session_scope_argument(
        "save_chapter_content", {"content": "正文草稿"}, _t109_ctx(),
    )
    assert denial is None, denial
    assert str(args.get("novel_id")) == N109, args

    # 拿不到当前项目 ⇒ 写动作 fail-closed（不锚定、也不放行）
    _args, denial2 = backfill_session_scope_argument(
        "save_chapter_content", {"content": "正文草稿"}, _t109_ctx(novel_id=""),
    )
    assert denial2 is not None, "写动作拿不到当前项目必须拒"
    assert denial2["code"] == "workspace_scope_required", denial2
    assert "只能修改当前项目的内容" in denial2["message"], denial2["message"]


def test_t109_e_global档不补值行为不变(monkeypatch):
    """e) global 档不补 novel_id：跨作品全局搜索照旧（不把全局助手打死）。"""
    _registry_ready()
    tr = _t109_run("hybrid_search", {"query": T109_ANCHOR}, _t109_ctx(tier="global", novel_id=""))
    assert tr.success is True, tr.result
    assert "novel_id" not in (tr.arguments or {}), tr.arguments
    assert _t109_hit_ids(tr.result) >= {N109, OTHER109}, tr.result


def test_t109_f_起点榜单死路径已删且没有别的get_crawler死调用():
    """f) 源码棘轮：ai.py 不再有「起点榜单直连」，全仓也没有 get_crawler( 死调用。"""
    import inspect
    import pathlib

    from app.api import ai as ai_module
    from app.services.crawler_simple import crawler_manager

    src = pathlib.Path(ai_module.__file__).read_text(encoding="utf-8")
    assert "get_crawler(" not in src, "起点榜单直连路径仍在 ai.py 里"
    assert "【起点榜单直连】" not in src, "已删块的提示文案仍有残留生产者"

    # 当年那行调的是一个**不存在**的方法（异常被 try/except 吞成 warning）：
    with pytest.raises(AttributeError):
        inspect.getattr_static(type(crawler_manager), "get_crawler")

    root = pathlib.Path(ai_module.__file__).resolve().parents[1]     # backend/app
    offenders = [
        str(p) for p in root.rglob("*.py")
        if "get_crawler(" in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert offenders == [], offenders


def test_t109_rev_去掉自动锚定后跨作品片段真的会回流(monkeypatch):
    """反向验证：关掉自动补值，同一句调用就会读到**别的作品**的正文片段。

    这条钉住"a/b 之所以绿是因为自动锚定真的在跑"，而不是夹具里碰巧只有一部作品：
    补值一关，hybrid_search 就落到 fts5_search 的全局分支（SQL 只 MATCH、不带
    novel_id 过滤），跨作品片段原样回来。
    """
    import json

    _registry_ready()
    FrontendStateCache()._active_novel_id = 0

    def _no_backfill(tool_name, arguments, ctx=None, registry=None):
        return arguments, None

    monkeypatch.setattr(ar, "backfill_session_scope_argument", _no_backfill)

    tr = _t109_run("hybrid_search", {"query": T109_ANCHOR}, _t109_ctx())
    assert tr.success is True, tr.result
    assert "novel_id" not in (tr.arguments or {}), tr.arguments
    assert _t109_hit_ids(tr.result) >= {N109, OTHER109}, tr.result
    assert T109_OTHER_TEXT in json.dumps(tr.result, ensure_ascii=False), tr.result

