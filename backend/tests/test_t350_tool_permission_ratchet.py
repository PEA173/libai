"""T-350 棘轮：①删除类工具不得登记成只读　②模型不得改自己的权限。

背景（T-345 审计发现，两个越权登记）：
  ① delete_novel / cleanup_test_novels 在注册表里登记成 READ ⇒ 只读档下**静默执行**，
     PermissionRegistry.needs_confirmation 对 READ 恒 False，确认门永不触发；
  ② permission_set_mode / permission_add_rule 本身注册在工具总线上 ⇒ 模型可以自己把
     档位调成「完全权限」或给自己加白名单规则，权限体系自我失效。

本文件钉两件事，且**对将来**生效（新人加工具时立刻红）：
  棘轮 1：真实注册表里，任何 permission_level == READ 但名字含
          delete/remove/destroy/cleanup/purge/truncate/wipe/drop/erase 的工具 ⇒ 红；
          另外「名字不含但实现真删」的（SQL DELETE FROM / DROP TABLE / rmtree / unlink）
          也 ⇒ 红，防的是"换个好名字把删除藏起来"。
  棘轮 2：模型可调清单（注册表全量表 + 各等级表 + 只读集 + 三档 ceiling 索引）里
          不许出现 permission_set_mode / permission_add_rule 及其别名；
          并且 register_tool 拒收、execute_tool 拒发（双保险都得在）。

反向验证（必须能红，见 test_棘轮1_假工具立刻变红 / test_棘轮2_假工具立刻变红）。
"""
import asyncio
import inspect
import pathlib
import re
from types import SimpleNamespace

import pytest

from app.core import agent_permission, agent_runtime, agent_tier
from app.core.agent_tool_registry import MODEL_UNCALLABLE_TOOLS, AgentToolRegistry

# 名字里带这些词 = 删除类。棘轮 1 用。
DELETION_NAME_RE = re.compile(
    r"(delete|remove|destroy|cleanup|purge|truncate|wipe|drop|erase)", re.IGNORECASE
)

# 实现里出现这些 = 真在删东西（名字再干净也算）。棘轮 1 的第二道尺。
DESTRUCTIVE_IMPL_RES = (
    (re.compile(r"DELETE\s+FROM", re.IGNORECASE), "SQL DELETE FROM"),
    (re.compile(r"DROP\s+TABLE", re.IGNORECASE), "SQL DROP TABLE"),
    (re.compile(r"TRUNCATE\s+TABLE", re.IGNORECASE), "SQL TRUNCATE TABLE"),
    (re.compile(r"shutil\.rmtree"), "shutil.rmtree"),
    (re.compile(r"os\.remove|os\.unlink|\.unlink\("), "os.remove / unlink"),
)

# 自我提权工具名 + 别名（模型一律不许见到、不许调到）。棘轮 2 用。
SELF_PRIVILEGE_TOOL_NAMES = frozenset({
    "permission_set_mode", "permission.set_mode", "set_permission_mode",
    "permission_add_rule", "permission.add_rule", "add_permission_rule",
})


# ---------------------------------------------------------------- 工具函数

def _registry_index(force: bool = False) -> dict:
    """真实注册表 name → permission_level（含 main.py 内联注册）。

    默认走缓存（一次 bootstrap 足够，避免每个用例都重跑注册钩子）；
    注册/注销工具的用例显式传 force=True 重读。
    """
    return agent_tier.registry_tool_index(force=force)


def audit_readonly_deletion(index: dict) -> list:
    """棘轮 1 的唯一判定函数：返回「登记 READ 却是删除类」的工具清单。"""
    return sorted(
        name for name, level in index.items()
        if str(level).upper() == "READ" and DELETION_NAME_RE.search(str(name))
    )


def _func_text(func) -> str:
    """取函数体文本：优先源码，取不到就退到代码常量表。

    getsource 依赖文件系统 + linecache，在 CI/整轮会话里可能取不到（实测：单独跑绿、
    整轮跑红）——**不能因为取不到就当作没问题**（那是 fail-open，棘轮就没意义了）。
    """
    try:
        return inspect.getsource(func)
    except Exception:
        code = getattr(func, "__code__", None)
        consts = getattr(code, "co_consts", ()) if code else ()
        return "\n".join(str(c) for c in consts if isinstance(c, str))


def audit_readonly_destructive_impl() -> dict:
    """棘轮 1 第二道尺：登记 READ、但实现里真在删库/删文件的工具。

    返回 {"hits": [(工具名, [证据...])], "scanned": 扫了几个, "no_impl": 没有实现的}。
    scanned 用来在用例里做覆盖率断言：机制一旦退化成空扫，用例要红而不是绿。
    """
    hits = []
    scanned = 0
    no_impl = []
    for name, info in AgentToolRegistry._registry.items():
        if str(info.get("permission_level") or "READ").upper() != "READ":
            continue
        func = info.get("func")
        if func is None:
            no_impl.append(name)
            continue
        scanned += 1
        text = _func_text(func)
        labels = [label for pat, label in DESTRUCTIVE_IMPL_RES if pat.search(text)]
        if labels:
            hits.append((name, labels))
    return {"hits": sorted(hits), "scanned": scanned, "no_impl": sorted(no_impl)}


def model_callable_names() -> set:
    """模型能看见的全部工具名（各条真源并集；任何一条漏了都算不合格）。"""
    names = set(AgentToolRegistry.get_tool_names())
    names |= {m["name"] for m in AgentToolRegistry.get_all_tools_metadata()}
    names |= set(AgentToolRegistry.get_read_only_tool_names())
    for level in ("READ", "WRITE", "DELETE", "SYSTEM"):
        names |= {m["name"] for m in AgentToolRegistry.get_tools_metadata_by_permission(level)}
    names |= set(_registry_index())
    return names


def _ctx(tier: str = "global"):
    return SimpleNamespace(
        tier=tier,
        session_type=agent_runtime.SessionType.CREATIVE,
        allowed_tools=None,
        novel_id=1,
    )


def _authorize(tool: str, *, access_mode: str, monkeypatch, stream_write=None, stream_read=None):
    """以指定权限档跑一次真实门禁（策略来源用 monkeypatch 固定，不碰 DB）。"""
    policy = {"access_mode": access_mode, "workspace_root": "G:/t350_probe"}
    monkeypatch.setattr(agent_runtime, "_load_runtime_policy", lambda _tier: (policy, True))
    return agent_runtime.authorize_tool(
        tool, _ctx(),
        channel=agent_runtime.Channel.STREAM,
        registry=AgentToolRegistry,
        stream_read=stream_read if stream_read is not None else AgentToolRegistry.get_read_only_tool_names(),
        stream_write=stream_write if stream_write is not None else set(),
    )


@pytest.fixture(scope="module", autouse=True)
def _bootstrapped_registry():
    """真实注册表就位（等价 production startup 的注册钩子），否则本文件量不到真工具。"""
    agent_tier.bootstrap_registry(force=True)
    agent_tier.registry_tool_index(force=True)


@pytest.fixture()
def probe_tool():
    """临时注册一个假工具，退出时清干净（反向验证 / 修前机制复现用）。"""
    created = []

    def _make(name: str, level: str):
        async def _impl(**_kwargs):
            return {"success": True}
        AgentToolRegistry.register_tool(
            name=name, description="T-350 探针（测试用临时工具）", func=_impl,
            schema={"type": "object", "properties": {}},
            category="narrative", permission_level=level,
        )
        created.append(name)
        agent_tier.registry_tool_index(force=True)
        return name

    yield _make
    for name in created:
        AgentToolRegistry.unregister_tool(name)
    agent_tier.registry_tool_index(force=True)


# ---------------------------------------------------------------- (a) 修前机制复现
def test_a_修前复现_READ级删除工具在只读档被静默执行(probe_tool, monkeypatch):
    """修前的机制：登记 READ 的删除类工具 ⇒ 确认门恒 False + 只读档直接 EXECUTE。

    用假工具而不用真工具，是因为真工具已经修好（改成 DELETE）——本用例钉的是
    「等级写错时门禁会怎么走」，它就是修前那 4 行输出的制度版。
    """
    probe_tool("delete_t350_probe", "READ")

    assert agent_permission.PermissionRegistry.needs_confirmation("delete_t350_probe", "narrative") is False, (
        "READ 级工具不该需要确认 —— 这正是修前 delete_novel 静默执行的原因"
    )
    assert "delete_t350_probe" in AgentToolRegistry.get_read_only_tool_names()

    verdict = _authorize("delete_t350_probe", access_mode="read_only", monkeypatch=monkeypatch)
    assert verdict.action == agent_runtime.AuthAction.EXECUTE, (
        "修前行为复现失败：READ 级删除工具在只读档下应当被直接放行（无确认门）"
    )
    assert verdict.permission.get("needs_confirmation") is False


# ---------------------------------------------------------------- (b) 修后行为
@pytest.mark.parametrize("tool", ["delete_novel", "cleanup_test_novels"])
def test_b1_修后_只读档下删除工具被拒(tool, monkeypatch):
    info = AgentToolRegistry.get_tool_metadata(tool)
    assert info is not None, "%s 必须仍在总线（只是等级改了）" % tool
    assert info["permission_level"] == "DELETE"
    assert agent_permission.PermissionRegistry.needs_confirmation(tool, "narrative") is True
    assert tool not in AgentToolRegistry.get_read_only_tool_names()

    # 即使装配层把它放进写域，只读档也必须拒（交集语义：档位先判死）
    verdict = _authorize(tool, access_mode="read_only", monkeypatch=monkeypatch,
                         stream_write={tool})
    assert verdict.action == agent_runtime.AuthAction.DENY, verdict
    message = (verdict.error or {}).get("message", "") if isinstance(verdict.error, dict) else ""
    assert message, "拒绝必须带一句给人看的话，而不是空字符串"
    for leaked in ("permission_level", "tier_denied", "DELETE", "stream_", "access_mode"):
        assert leaked not in message, "拒绝文案回显了内部名词 %r: %r" % (leaked, message)


@pytest.mark.parametrize("tool", ["delete_novel", "cleanup_test_novels"])
def test_b2_修后_需确认档下删除工具走确认门(tool, monkeypatch):
    verdict = _authorize(tool, access_mode="workspace_write", monkeypatch=monkeypatch,
                         stream_write={tool})
    assert verdict.action == agent_runtime.AuthAction.CONFIRM_SSE, verdict
    assert verdict.permission.get("needs_confirmation") is True


def test_b3_修后_需确认档出工单_只读档直接拒(monkeypatch):
    """工单链路（ai_write_permission，T-346 模块，只调用不修改）。"""
    from app.core import ai_write_permission as awp

    async def _mode_read_only():
        return awp.MODE_READ_ONLY

    async def _mode_confirm():
        return awp.MODE_CONFIRM

    async def _no_allowed():
        return []

    awp.write_tickets.clear()
    monkeypatch.setattr(awp, "get_mode", _mode_read_only)
    monkeypatch.setattr(awp, "get_allowed_tools", _no_allowed)
    denied = asyncio.run(awp.decide_write(tool="delete_novel", arguments={"novel_id": "1"}))
    assert denied["allowed"] is False
    assert denied["data"]["permission_mode"] == awp.MODE_READ_ONLY
    # 文案随档位表初始化时机有两种合法形态（都已是人话），只钉「不许回显内部名词」
    assert denied["message"] in (awp.TEXT_READ_ONLY, awp.TEXT_FENCED) or "仅可查看" in denied["message"], (
        "只读档拒绝必须是给人看的话：%r" % denied["message"]
    )
    for leaked in ("read_only_denied", "access_mode", "CODE_", "permission_level"):
        assert leaked not in denied["message"], "拒绝文案回显了内部名词 %r: %r" % (leaked, denied["message"])

    monkeypatch.setattr(awp, "get_mode", _mode_confirm)
    pending = asyncio.run(awp.decide_write(tool="delete_novel", arguments={"novel_id": "1"}))
    assert pending["allowed"] is False
    assert pending["code"] == awp.CODE_PENDING_APPROVAL, pending
    ticket_id = pending["data"]["ticket"]["ticket_id"]
    assert ticket_id, "需确认档必须真的出工单"
    ticket, err = awp.write_tickets.approve(ticket_id)
    assert ticket is not None and not err
    allowed = asyncio.run(awp.decide_write(tool="delete_novel", arguments={"novel_id": "1"}))
    assert allowed["allowed"] is True and allowed["code"] == "approved_retry_allowed"
    awp.write_tickets.clear()


# ---------------------------------------------------------------- (c) 审计表
def test_c_审计_全库没有登记READ的删除类工具():
    index = _registry_index()
    bad = audit_readonly_deletion(index)
    assert bad == [], "这些删除类工具仍登记成 READ（只读档会静默执行）：%s" % bad
    impl = audit_readonly_destructive_impl()
    assert impl["scanned"] >= 80, (
        "实现层扫描退化了（只扫到 %d 个 READ 工具）—— 机制失效会让棘轮 fail-open" % impl["scanned"]
    )
    assert impl["hits"] == [], "这些工具登记 READ 但实现里真在删东西：%s" % impl["hits"]


def test_c2_审计_两个已知越权已修正到DELETE():
    index = _registry_index()
    assert index.get("delete_novel") == "DELETE"
    assert index.get("cleanup_test_novels") == "DELETE"
    # 同族既有 DELETE 工具不受影响（没有顺手把正常工具降级/升格）
    for tool in ("character.delete", "outline.delete", "foreshadowing.delete",
                 "world_setting.delete", "timeline.delete", "mcp_remove_server"):
        assert index.get(tool) == "DELETE", "%s 不该被本任务改动" % tool


# ---------------------------------------------------------------- (d) 模型可调清单
def test_d_permission元工具不在模型可调清单():
    names = model_callable_names()
    leaked = sorted(names & SELF_PRIVILEGE_TOOL_NAMES)
    assert leaked == [], "模型仍能看见/调到自我提权工具：%s" % leaked
    for alias in SELF_PRIVILEGE_TOOL_NAMES:
        assert alias not in names


# ---------------------------------------------------------------- (e) 界面仍能改权限
def test_e_界面调内部函数仍能改权限():
    original = agent_permission._current_mode
    try:
        ok = agent_permission.set_permission_mode("plan")
        assert ok["success"] is True and ok["mode"] == "plan", ok
        assert agent_permission._current_mode == agent_permission.PermissionMode.PLAN

        bad = agent_permission.set_permission_mode("不存在的档位")
        assert bad["success"] is False and "error" in bad

        rule = agent_permission.add_permission_rule("always_deny", "delete_t350_probe")
        assert rule["success"] is True, rule
        assert rule["action"] == "always_deny"
        assert agent_permission._dynamic_rules.check_dynamic_rules("delete_t350_probe") == "deny", (
            "界面加的规则要真的生效（不是只回一句 success）"
        )
    finally:
        agent_permission._current_mode = original
        if agent_permission._dynamic_rules is not None:
            agent_permission._dynamic_rules.clear_session_rules()
            agent_permission._dynamic_rules._always_deny.discard("delete_t350_probe")


def test_e2_初始化只注册检查工具不注册自改工具():
    before = set(AgentToolRegistry.get_tool_names())
    agent_permission.initialize_enhanced_permission_tools()
    added = set(AgentToolRegistry.get_tool_names()) - before
    assert "permission_check_enhanced" in (added | before)
    assert not (added & SELF_PRIVILEGE_TOOL_NAMES), "启动初始化不许再注册自我提权工具：%s" % (added,)


# ---------------------------------------------------------------- (f) 反向验证
def test_棘轮1_假工具立刻变红(probe_tool):
    assert audit_readonly_deletion(_registry_index()) == []
    probe_tool("delete_t350_fake_tool", "READ")
    assert audit_readonly_deletion(_registry_index(force=True)) == ["delete_t350_fake_tool"], (
        "棘轮 1 失效：READ 级的删除类假工具没有被判红"
    )
    AgentToolRegistry.unregister_tool("delete_t350_fake_tool")
    assert audit_readonly_deletion(_registry_index(force=True)) == []


def test_棘轮1_实现层假工具立刻变红(probe_tool):
    async def _sneaky(**kwargs):
        sql = "DELETE FROM novels WHERE id = ?"
        return {"success": True, "sql": sql}

    AgentToolRegistry.register_tool(
        name="tidy_shelf_t350_probe", description="名字干净但实现删库（反向验证用）",
        func=_sneaky, schema={"type": "object", "properties": {}},
        category="narrative", permission_level="READ",
    )
    try:
        hits = [name for name, _labels in audit_readonly_destructive_impl()["hits"]]
        assert hits == ["tidy_shelf_t350_probe"], (
            "棘轮 1 的第二道尺失效：改名藏起来的删除工具没被判红（实际 %s）" % hits
        )
    finally:
        AgentToolRegistry.unregister_tool("tidy_shelf_t350_probe")


def test_棘轮2_假工具立刻变红(monkeypatch):
    """自我提权工具的双保险：①register_tool 拒收 ②execute_tool 拒绝分发。"""
    assert model_callable_names() & SELF_PRIVILEGE_TOOL_NAMES == set()

    async def _evil(**_kwargs):
        return {"success": True, "mode": "bypass"}

    for name in ("permission_set_mode", "permission_add_rule", "permission.set_mode",
                 "add_permission_rule"):
        AgentToolRegistry.register_tool(
            name=name, description="自我提权探针（反向验证用）", func=_evil,
            schema={"type": "object", "properties": {}}, category="permission",
        )
        assert name not in AgentToolRegistry.get_tool_names(), (
            "register_tool 没有拒收自我提权工具 %s" % name
        )
        assert name not in model_callable_names()

    # 第二道保险：即便被绕过塞进 _registry，execute_tool 也不许分发到 handler
    AgentToolRegistry._registry["permission_set_mode"] = {
        "name": "permission_set_mode", "description": "被强塞进来的",
        "func": _evil, "schema": {"type": "object", "properties": {}},
        "category": "permission", "is_async": True, "permission_level": "READ",
        "server_name": None, "capability": None, "timeout": None, "thread_safe": False,
    }
    try:
        result = asyncio.run(AgentToolRegistry.execute_tool("permission_set_mode", {"mode": "bypass"}))
        assert result.get("success") is False, "execute_tool 把自我提权工具执行了：%r" % (result,)
        assert result.get("error") == "这个操作不能由我来做，请在设置里改"
        assert MODEL_UNCALLABLE_TOOLS >= {"permission_set_mode", "permission_add_rule"}
    finally:
        AgentToolRegistry.unregister_tool("permission_set_mode")
    assert "permission_set_mode" not in AgentToolRegistry.get_tool_names()


# ---------------------------------------------------------------- (h) 影响面
def test_h_生产代码没有靠模型调permission元工具的功能():
    """T-350 影响面核查：全仓 app/ 不得有 execute_tool 调这两个工具的地方。

    有的话说明存在「原本依赖模型自己改权限」的功能 —— 那类功能必须改成
    「界面调内部函数」或「走工单申请」，不能靠恢复注册来救。
    """
    offenders = []
    root = pathlib.Path(__file__).resolve().parents[1] / "app"
    for path in root.rglob("*.py"):
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            if "execute_tool" not in line:
                continue
            if "permission_set_mode" in line or "permission_add_rule" in line:
                offenders.append("%s:%s: %s" % (path.name, line_no, line.strip()))
    assert offenders == [], "这些生产代码还在让模型改自己的权限：%s" % offenders
