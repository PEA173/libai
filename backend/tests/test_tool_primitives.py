"""T-011 工具面收窄 —— 7 原语 + 2 元工具的棘轮测试（stub 注册表，不联网）。

钉这些事：
  ① 暴露面严格 7 + 2 = 9；
  ② 覆盖棘轮：真实注册表（agent_tier.registry_tool_index 的 169 口径）里每个工具
     都能 primitive_for() 到某个原语，或在 UNMAPPED 里带理由出现；两者都不满足 → 红；
     同时反向检查「声明了但注册表里没有」（ghost）→ 红；
  ③ domain_help() 空 query 只给概览（9 个暴露面），不吐全量命令；
  ④ call_primitive 遇到未知原语 / 缺参 / 参数类型错 → 结构化错误，绝不抛；
  ⑤ 门禁不被绕过：authorize_tool 返回 DENY 时原样返回该拒绝，且 execute_tool
     **一次都没被调用**；只有 EXECUTE 才转发到 execute_tool。
"""
import json

import pytest

from app.core import tool_primitives as tp
from app.core.agent_tier import refresh_ceilings, registry_tool_index

REPO_REGISTRY_SIZE = 173  # 真实 startup 全量注册后的工具数（T-045B-1 登记 5 个只读领域工具 +5）


# ============================================================
# ①②暴露面与覆盖棘轮（走真实注册表）
# ============================================================

@pytest.fixture(scope="module", autouse=True)
def aligned_face():
    """按生产 startup 全量注册一遍（与 test_agent_tier_registry_alignment 同法）。"""
    refresh_ceilings(force=True)
    yield
    refresh_ceilings(force=True)


def _real_index():
    return registry_tool_index()


def test_原语严格七个_元工具两个_暴露名九个():
    assert len(tp.PRIMITIVES) == 7
    assert len(tp.META_TOOLS) == 2
    assert set(tp.META_TOOLS) == {"domain_run", "domain_help"}
    assert len(tp.EXPOSED_TOOL_NAMES) == 9
    assert len(set(tp.EXPOSED_TOOL_NAMES)) == 9
    # 原语名与元工具名不许重叠（否则暴露面会被同一个名字吃掉）
    assert not (set(tp.PRIMITIVES) & set(tp.META_TOOLS))
    for name, decl in tp.PRIMITIVES.items():
        assert decl["name"] == name
        assert decl["summary"].strip()
        assert decl["tools"], f"{name} 没声明任何命令"
        assert decl["params"].get("op")


def test_覆盖棘轮_注册表每个工具都被映射或带理由列入UNMAPPED():
    index = _real_index()
    assert len(index) == REPO_REGISTRY_SIZE, (
        f"注册表规模漂移（{len(index)} != {REPO_REGISTRY_SIZE}）："
        "先确认新工具是否已映射到某个原语或写入 UNMAPPED"
    )
    missing, reasonless = [], []
    for name in sorted(index):
        if tp.primitive_for(name) is not None:
            continue
        reason = tp.unmapped_reason(name)
        if reason is None:
            missing.append(name)
        elif not str(reason).strip():
            reasonless.append(name)
    assert not missing, f"既没映射也没列入 UNMAPPED 的工具: {missing}"
    assert not reasonless, f"UNMAPPED 里没有写理由的工具: {reasonless}"


def test_覆盖棘轮_声明表与注册表双向对齐且无重复归属():
    index = _real_index()
    declared_mapped = set(tp.TOOL_TO_PRIMITIVE)
    # 反向：声明了但注册表里查不到 → ghost
    ghost = sorted(name for name in tp.ALL_DECLARED_TOOLS if name not in index)
    assert not ghost, f"声明表里有注册表不存在（ghost）的命令: {ghost}"
    # 每个工具只归属一个原语（构建期已自检，这里再断言一次结果）
    total = 0
    for primitive_name, decl in tp.PRIMITIVES.items():
        for tool in decl["tools"]:
            assert tp.primitive_for(tool) == primitive_name
            total += 1
    assert total == len(declared_mapped)
    assert len(tp.ALL_DECLARED_TOOLS) == len(index)
    # 覆盖率统计自检：每个原语都有实包，且没有空原语
    per_primitive = {
        name: len(decl["tools"]) for name, decl in tp.PRIMITIVES.items()
    }
    assert sum(per_primitive.values()) + len(tp.UNMAPPED) == len(index)
    assert all(count > 0 for count in per_primitive.values())


# ============================================================
# ③ domain_help：空 query 只给概览
# ============================================================

def _all_lists(obj):
    if isinstance(obj, dict):
        for value in obj.values():
            yield from _all_lists(value)
    elif isinstance(obj, (list, tuple)):
        yield obj
        for value in obj:
            yield from _all_lists(value)


def test_domain_help_空query只给概览不吐全量():
    overview = tp.domain_help()
    assert overview["scope"] == "overview"
    assert len(overview["primitives"]) == 7
    assert len(overview["meta_tools"]) == 2
    assert len(overview["primitives"]) + len(overview["meta_tools"]) == 9

    # 概览里任何列表都远小于全量：没有 169 条命令清单
    lengths = [len(item) for item in _all_lists(overview)]
    assert max(lengths) <= 9, f"概览里出现了过长列表: {lengths}"

    # 概览只报数字，不列命令名
    assert overview["coverage"]["declared_commands"] == len(tp.ALL_DECLARED_TOOLS)
    dumped = json.dumps(overview, ensure_ascii=False)
    mentioned = [name for name in tp.ALL_DECLARED_TOOLS if f'"{name}"' in dumped]
    assert len(mentioned) <= 8, f"概览里出现了过多具体命令名: {mentioned}"
    # 概览体量远小于全量目录体量（169 条命令逐条列出会远超此上限）
    assert len(dumped) < 12000


def test_domain_help_按原语过滤与limit生效():
    result = tp.domain_help(query="novel_graph")
    assert result["scope"] == "commands"
    graph_tools = set(tp.PRIMITIVES["novel_graph"]["tools"])
    got = {item["name"] for item in result["items"]}
    assert got == graph_tools
    assert result["total_matched"] == len(graph_tools)
    for item in result["items"]:
        assert item["primitive"] == "novel_graph"
        assert set(item) >= {"name", "summary", "permission", "primitive", "required"}

    limited = tp.domain_help(query="browser", limit=3)
    assert limited["returned"] <= 3
    assert len(limited["items"]) <= 3
    assert limited["total_matched"] >= len(
        [name for name in tp.UNMAPPED if "browser" in name]
    )


def test_domain_help_空字符串与None等价且limit非法值不抛():
    assert tp.domain_help(query="   ")["scope"] == "overview"
    assert tp.domain_help(query=None)["scope"] == "overview"
    assert tp.domain_help(query="browser", limit="not-a-number")["returned"] > 0
    assert tp.domain_help(query="browser", limit=-5)["returned"] == 1


# ============================================================
# ④ 参数校验：结构化错误，不抛异常
# ============================================================

async def test_call_primitive_未知原语返回结构化错误():
    result = await tp.call_primitive("novel_telekinesis", {"op": "query_chapters"})
    assert result["success"] is False
    assert result["code"] == "unknown_primitive"
    assert "expected" in result["data"]
    assert set(result["data"]["expected"]) == set(tp.EXPOSED_TOOL_NAMES)


@pytest.mark.parametrize(
    "args, expected_code, expected_key",
    [
        ({}, "bad_args", "required"),
        ({"op": 123}, "bad_args", "param"),
        ({"op": "  "}, "bad_args", "param"),
        ({"op": "query_chapters", "args": "not-an-object"}, "bad_args", "param"),
        (["op", "query_chapters"], "bad_args", "type"),
    ],
)
async def test_call_primitive_参数错返回bad_args(args, expected_code, expected_key):
    result = await tp.call_primitive("novel_read", args)
    assert result["success"] is False
    assert result["code"] == expected_code
    assert expected_key in result["data"]["expected"]


async def test_call_primitive_缺必备业务参数返回bad_args(monkeypatch):
    _use_stub(monkeypatch)
    result = await tp.call_primitive("novel_read", {"op": "query_chapters"})
    assert result["code"] == "bad_args"
    assert result["data"]["expected"]["missing"] == ["novel_id"]
    assert STUB_REGISTRY.executed == [], "参数校验未通过时不得触达 execute_tool"


async def test_call_primitive_业务参数类型不符返回bad_args(monkeypatch):
    _use_stub(monkeypatch)
    result = await tp.call_primitive(
        "novel_read", {"op": "query_chapters", "novel_id": 42}
    )
    assert result["code"] == "bad_args"
    assert result["data"]["expected"]["param"] == "novel_id"
    assert result["data"]["expected"]["type"] == "string"
    assert STUB_REGISTRY.executed == []


async def test_call_primitive_原语归属错与未纳入原语的命令都被拦():
    other = await tp.call_primitive("novel_read", {"op": "review_chapter"})
    assert other["code"] == "op_not_in_primitive"
    assert other["data"]["expected"] == "novel_review"

    unmapped = await tp.call_primitive("novel_meta", {"op": "terminal"})
    assert unmapped["code"] == "op_not_in_primitive"
    assert unmapped["data"]["unmapped_reason"].strip()


async def test_call_primitive_未知命令返回unknown_tool():
    result = await tp.call_primitive("novel_read", {"op": "definitely_not_a_tool"})
    assert result["code"] == "unknown_tool"
    assert result["success"] is False


async def test_domain_run_未知命令返回结构化错误且不抛():
    result = await tp.domain_run("definitely_not_a_tool", {})
    assert result["code"] == "unknown_tool"
    assert result["success"] is False
    assert (await tp.domain_run("", {}))["code"] == "bad_args"
    assert (await tp.domain_run("query_chapters", "nope"))["code"] == "bad_args"


# ============================================================
# ⑤ 门禁不被绕过（stub：authorize_tool → 注册表）
# ============================================================

class _StubAuth:
    def __init__(self, action, reason="", error=None, permission=None):
        self.action = action
        self.reason = reason
        self.error = error
        self.permission = permission or {"level": "READ", "needs_confirmation": False}

    @property
    def permission_level(self):
        return str(self.permission.get("level", "READ"))


class _StubAuthAction:
    EXECUTE = "execute"
    MOCK = "mock"
    CONFIRM_TRUST_DIALOG = "confirm_trust_dialog"
    CONFIRM_SSE = "confirm_sse"
    DENY = "deny"


class _StubChannel:
    BLOCKING = "blocking"


class _StubRuntime:
    AuthAction = _StubAuthAction
    Channel = _StubChannel

    def __init__(self, auth=None):
        self.auth = auth or _StubAuth(_StubAuthAction.EXECUTE)
        self.authorize_calls = []

    def authorize_tool(self, tool_name, ctx, **kwargs):
        self.authorize_calls.append({"tool": tool_name, "ctx": ctx, "kwargs": kwargs})
        return self.auth

    @staticmethod
    def mock_tool_result(tool_name, arguments):
        return {"mock": True, "tool": tool_name}


class _StubRegistry:
    """stub 注册表：只认 query_chapters / save_chapter_content 两个命令。"""

    metadata = {
        "query_chapters": {
            "name": "query_chapters",
            "description": "查询章节目录（stub）",
            "permission_level": "READ",
            "category": "narrative",
            "schema": {
                "type": "object",
                "properties": {"novel_id": {"type": "string"}},
                "required": ["novel_id"],
            },
        },
        "save_chapter_content": {
            "name": "save_chapter_content",
            "description": "保存章节正文（stub）",
            "permission_level": "WRITE",
            "category": "editing",
            "schema": {"type": "object", "properties": {}},
        },
    }
    executed = []
    _registry = {}

    @classmethod
    def get_tool_metadata(cls, name):
        return cls.metadata.get(name)

    @classmethod
    def get_tool_names(cls):
        return list(cls.metadata)

    @classmethod
    async def execute_tool(cls, name, arguments, preview_mode=False):
        cls.executed.append({"tool": name, "args": dict(arguments)})
        return {"success": True, "tool": name, "data": {"echo": dict(arguments)}}


STUB_REGISTRY = _StubRegistry


def _use_stub(monkeypatch, auth=None):
    STUB_REGISTRY.executed = []
    runtime = _StubRuntime(auth)
    monkeypatch.setattr(tp, "_runtime_module", lambda: runtime)
    monkeypatch.setattr(tp, "_registry_class", lambda: STUB_REGISTRY)
    return runtime


async def test_门禁DENY时原样返回拒绝且execute_tool未被调用(monkeypatch):
    denial = {
        "code": "tier_denied",
        "success": False,
        "error_code": "tier_denied",
        "message": "创作 AI 无权调用工具 'save_chapter_content'",
        "data": {"tier": "creative", "tool": "save_chapter_content"},
    }
    runtime = _use_stub(monkeypatch, _StubAuth(_StubAuthAction.DENY, error=denial))

    result = await tp.call_primitive(
        "novel_write", {"op": "save_chapter_content", "args": {"novel_id": "n1"}}
    )

    assert result == denial, f"拒绝体必须原样返回，实际: {result!r}"
    assert STUB_REGISTRY.executed == [], "门禁拒绝后绝不允许落到 execute_tool"
    # 门禁先被调用，且拿到的是**底层命令名**（不是原语名）
    assert [call["tool"] for call in runtime.authorize_calls] == ["save_chapter_content"]
    assert runtime.authorize_calls[0]["kwargs"]["registry"] is STUB_REGISTRY
    assert runtime.authorize_calls[0]["kwargs"]["channel"] == _StubChannel.BLOCKING


async def test_门禁EXECUTE才转发到execute_tool且参数原样(monkeypatch):
    _use_stub(monkeypatch)
    result = await tp.call_primitive(
        "novel_read", {"op": "query_chapters", "novel_id": "novel-7"}
    )
    assert result["success"] is True
    assert STUB_REGISTRY.executed == [
        {"tool": "query_chapters", "args": {"novel_id": "novel-7"}}
    ]


async def test_门禁要求确认时不做隐式放行(monkeypatch):
    for action in (_StubAuthAction.CONFIRM_TRUST_DIALOG, _StubAuthAction.CONFIRM_SSE):
        runtime = _use_stub(monkeypatch, _StubAuth(action))
        result = await tp.call_primitive(
            "novel_write", {"op": "save_chapter_content", "novel_id": "n1"}
        )
        assert result["code"] == "confirmation_required"
        assert result["success"] is False
        assert STUB_REGISTRY.executed == []
        assert runtime.authorize_calls, "确认门分支也必须先过门禁"


async def test_沙箱MOCK分支不触达真实注册表(monkeypatch):
    _use_stub(monkeypatch, _StubAuth(_StubAuthAction.MOCK))
    result = await tp.call_primitive(
        "novel_read", {"op": "query_chapters", "novel_id": "n1"}
    )
    assert result["code"] == "sandbox_mock"
    assert STUB_REGISTRY.executed == []


async def test_domain_run同样过门禁(monkeypatch):
    denial = {"code": "capability_disabled", "success": False, "message": "capability off"}
    runtime = _use_stub(monkeypatch, _StubAuth(_StubAuthAction.DENY, error=denial))
    result = await tp.domain_run("save_chapter_content", {"novel_id": "n1"})
    assert result == denial
    assert STUB_REGISTRY.executed == []
    assert [call["tool"] for call in runtime.authorize_calls] == ["save_chapter_content"]


async def test_门禁异常时失败关闭(monkeypatch):
    class _BrokenRuntime(_StubRuntime):
        def authorize_tool(self, tool_name, ctx, **kwargs):
            raise RuntimeError("gate down")

    STUB_REGISTRY.executed = []
    monkeypatch.setattr(tp, "_runtime_module", lambda: _BrokenRuntime())
    monkeypatch.setattr(tp, "_registry_class", lambda: STUB_REGISTRY)
    result = await tp.call_primitive(
        "novel_read", {"op": "query_chapters", "novel_id": "n1"}
    )
    assert result["code"] == "gate_error"
    assert result["success"] is False
    assert STUB_REGISTRY.executed == []
