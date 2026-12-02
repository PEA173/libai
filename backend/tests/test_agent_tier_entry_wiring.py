"""T-013c 入口 → 档位「水源」接线 + 只读检索放行 + 启用前影响清单。

钉七件事：
① 开关默认关闭：未设置 / "0" / 空串 / 垃圾值 → False；"1"/true/yes/on → True（纯函数可注入 env）。
② 开关关闭 = 今天行为：tier_for_entry 一律 None；/api/agent/run 链路对 global 专属工具零 tier_denied。
③ 开关开启的映射：ai_* → global；incubate_assistant → incubation；agent_run / agent_blocking_loop
   → creative；未登记入口 → global（不猜、不放宽）。
④ 调用点必须受开关保护：ai.py / agent.py 的 tier= 实参只能是 tier_for_entry(<键>)，不得写死档位。
⑤ BLOCKING 通道：LoopContext.tier 透传到 authorize_tool —— tier=creative 被 tier_denied，
   tier=None 同一工具不被档位门禁拒绝（对照）。
⑥ 只读检索放行：web_search / hybrid_search / query_* / read_chapter_content 在两低档都放行，
   且必须同时登记进 GLOBAL_TOOL_KEYS（否则 key_kind 认不出，低档仍判未知键）；破坏/系统类仍被拒。
⑦ 影响清单可复算：global 恒 0 拒绝；低档拒绝集逐项等于「非本档 ceiling」。
"""
import ast
import pathlib
import sqlite3

import pytest

from app.core import agent_tier
from app.core.agent_tier import (
    AgentTier,
    ENTRY_TIERS,
    GLOBAL_TOOL_KEYS,
    READ_ONLY_RETRIEVAL_EXCLUDED,
    READ_ONLY_RETRIEVAL_TOOL_KEYS,
    is_key_allowed,
    resolve_entry_tier,
    tier_enforcement_enabled,
    tier_for_entry,
)
from app.core.agent_runtime import tier_denied_error
from app.core.agent_tool_registry import AgentToolRegistry
from app.core.creative_agent_loop import (
    AgentLoopConfig,
    CreativeAgentLoop,
    LoopContext,
    SessionType,
)

APP_DIR = pathlib.Path(agent_tier.__file__).resolve().parent.parent


@pytest.fixture
def policy_db(tmp_path, monkeypatch):
    """隔离策略库：authorize_tool 每次都现读 settings 表。"""
    db_path = tmp_path / "tier_entry_wiring.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "key TEXT PRIMARY KEY, value TEXT, category TEXT DEFAULT 'general', "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.commit()
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    return db_path


# ============================================================
# ① 开关解析（纯函数，默认关闭）
# ============================================================

@pytest.mark.parametrize("env,expected", [
    ({}, False),
    ({agent_tier.TIER_ENFORCEMENT_ENV: ""}, False),
    ({agent_tier.TIER_ENFORCEMENT_ENV: "0"}, False),
    ({agent_tier.TIER_ENFORCEMENT_ENV: "off"}, False),
    ({agent_tier.TIER_ENFORCEMENT_ENV: "random"}, False),
    ({agent_tier.TIER_ENFORCEMENT_ENV: "1"}, True),
    ({agent_tier.TIER_ENFORCEMENT_ENV: "true"}, True),
    ({agent_tier.TIER_ENFORCEMENT_ENV: " ON "}, True),
])
def test_开关解析是纯函数且默认关闭(env, expected):
    assert tier_enforcement_enabled(env) is expected


def _clear_all_switch_sources(monkeypatch):
    """把开关的**全部**输入清空：进程环境 + .env 兜底（否则用例会依赖本机 backend/.env）。"""
    monkeypatch.delenv(agent_tier.TIER_ENFORCEMENT_ENV, raising=False)
    monkeypatch.setattr(agent_tier, "_DOTENV_CACHE", {}, raising=False)


def test_开关未设置时读进程环境也按关闭处理(monkeypatch):
    _clear_all_switch_sources(monkeypatch)
    assert tier_enforcement_enabled() is False


def test_env文件里的开关能生效_进程环境优先(monkeypatch):
    """T-013 补：本仓无 load_dotenv，写进 .env 的开关必须能被读到（否则静默失效）。"""
    monkeypatch.delenv(agent_tier.TIER_ENFORCEMENT_ENV, raising=False)
    monkeypatch.setattr(
        agent_tier, "_DOTENV_CACHE", {agent_tier.TIER_ENFORCEMENT_ENV: "1"}, raising=False
    )
    assert tier_enforcement_enabled() is True
    # 进程环境优先级更高：显式 0 能压住 .env 的 1
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "0")
    assert tier_enforcement_enabled() is False


# ============================================================
# ② 开关关闭 = 行为与今天逐位一致
# ============================================================

def test_开关关闭时所有入口一律传None(monkeypatch):
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "0")
    for entry in ENTRY_TIERS:
        assert tier_for_entry(entry) is None


def test_开关未设置时入口一律传None(monkeypatch):
    _clear_all_switch_sources(monkeypatch)
    assert tier_for_entry("agent_run") is None
    assert tier_for_entry("ai_chat_stream") is None
    assert tier_for_entry("incubate_assistant") is None


# ============================================================
# ③ 开关开启的入口 → 档位映射
# ============================================================

@pytest.mark.parametrize("entry,expected", [
    ("ai_chat", "global"),
    ("ai_chat_stream", "global"),
    ("ai_draw_card_compare", "global"),
    ("incubate_assistant", "incubation"),
    ("agent_run", "creative"),
    ("agent_blocking_loop", "creative"),
    ("sub_agent", "global"),
])
def test_开关开启时入口映射到档位(monkeypatch, entry, expected):
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    assert tier_for_entry(entry) == expected
    assert resolve_entry_tier(entry).value == expected


@pytest.mark.parametrize("entry", ["some_new_entry", "", None])
def test_未登记入口一律global(entry):
    assert resolve_entry_tier(entry) is AgentTier.GLOBAL


# ============================================================
# ④ 调用点受开关保护（AST 静态断言，防写死档位绕过开关）
# ============================================================

def _tier_keyword_values(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    values = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "tier":
                    values.append(kw.value)
    return values


def _entry_of(node):
    """tier_for_entry("x") → "x"；其它形态 → None。"""
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "tier_for_entry" and node.args):
        arg = node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
    return None


@pytest.mark.parametrize("rel,expected", [
    ("api/ai.py", {"ai_chat", "ai_chat_stream", "ai_draw_card_compare"}),
    ("api/agent.py", {"agent_run"}),
])
def test_入口调用点的tier只能来自tier_for_entry(rel, expected):
    nodes = _tier_keyword_values(APP_DIR / rel)
    assert nodes, f"{rel} 必须至少有一个 tier= 传参点"
    entries = set()
    for node in nodes:
        entry = _entry_of(node)
        assert entry is not None, f"{rel} 的 tier= 实参必须是 tier_for_entry(<键>)，不得写死档位"
        entries.add(entry)
    assert entries == expected


def test_sub_agent继承父档位且受开关保护():
    src = (APP_DIR / "core" / "sub_agent.py").read_text(encoding="utf-8")
    assert 'parent_context.get("tier")' in src
    assert 'tier_for_entry("sub_agent")' in src
    nodes = _tier_keyword_values(APP_DIR / "core" / "sub_agent.py")
    assert any(isinstance(n, ast.Name) and n.id == "_sub_tier" for n in nodes), \
        "sub_agent 必须把父档位/开关结果透传给 loop.run(tier=...)"


# ============================================================
# ⑤ BLOCKING 通道：LoopContext.tier → authorize_tool
# ============================================================

@pytest.fixture
def no_side_effects(monkeypatch):
    """工具真执行一律拦在注册表门口（只验证档位判定，不碰真实副作用）。"""
    calls = []

    async def _fake_execute(cls, name, arguments, preview_mode=False):
        calls.append(name)
        return {"success": True, "data": {"tool": name}}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(_fake_execute))
    return calls


async def _run_blocking_tool_once(tier, tool_name):
    loop = CreativeAgentLoop(AgentLoopConfig(enable_tool_policy=False))
    ctx = LoopContext(session_type=SessionType.CREATIVE, novel_id=123, tier=tier)
    return await loop._execute_single_tool({"name": tool_name, "arguments": {}}, ctx)


@pytest.mark.parametrize("tool_name", ["terminal", "plugin_install", "character.delete"])
async def test_BLOCKING通道tier透传到档位门禁(policy_db, tool_name):
    res = await _run_blocking_tool_once("creative", tool_name)
    assert res.success is False
    assert isinstance(res.result, dict) and res.result.get("code") == "tier_denied"
    assert res.result["data"]["tier"] == "creative"


@pytest.mark.parametrize("tool_name", ["terminal", "plugin_install", "character.delete"])
async def test_BLOCKING通道不传tier时无档位拒绝(policy_db, tool_name):
    res = await _run_blocking_tool_once(None, tool_name)
    assert not (isinstance(res.result, dict) and res.result.get("code") == "tier_denied")


async def test_agent_run链路开关关闭不产生任何tier_denied(policy_db, no_side_effects, monkeypatch):
    """验收加条：/api/agent/run（开关 "0"）与今天逐位一致。"""
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "0")
    tier = tier_for_entry("agent_run")
    assert tier is None
    for tool_name in ("terminal", "plugin_install", "character.delete", "web_search", "query_novels"):
        res = await _run_blocking_tool_once(tier, tool_name)
        assert not (isinstance(res.result, dict) and res.result.get("code") == "tier_denied"), tool_name


async def test_agent_run链路开关开启后按creative档拦截(policy_db, no_side_effects, monkeypatch):
    """验收加条：/api/agent/run（开关 "1"）→ creative 档生效，且只读检索仍放行。"""
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    tier = tier_for_entry("agent_run")
    assert tier == "creative"

    denied = await _run_blocking_tool_once(tier, "plugin_install")
    assert denied.result.get("code") == "tier_denied"

    for tool_name in ("web_search", "query_novels", "read_chapter_content"):
        ok = await _run_blocking_tool_once(tier, tool_name)
        assert not (isinstance(ok.result, dict) and ok.result.get("code") == "tier_denied"), tool_name


# ============================================================
# ⑥ 只读检索/知识键在两低档放行（联网检索能力保留）
# ============================================================

@pytest.mark.parametrize("key", sorted(READ_ONLY_RETRIEVAL_TOOL_KEYS))
def test_只读检索键在两低档放行且已登记进global(key):
    assert key in GLOBAL_TOOL_KEYS, f"{key} 必须同时在 GLOBAL_TOOL_KEYS 内，否则 key_kind 认不出"
    assert is_key_allowed(AgentTier.INCUBATION, key)
    assert is_key_allowed(AgentTier.CREATIVE, key)


def test_联网与本地检索核心键在两低档都放行():
    for key in ("web_search", "hybrid_search", "query_novels", "query_chapters",
                "read_chapter_content"):
        assert is_key_allowed(AgentTier.INCUBATION, key), key
        assert is_key_allowed(AgentTier.CREATIVE, key), key


@pytest.mark.parametrize("key", ["terminal", "plugin_install", "character.delete",
                                 "mcp_call_tool", "execute_page_action",
                                 "delete_novel"])
def test_高危或带副作用键在两低档仍被拒(key):
    for tier in (AgentTier.INCUBATION, AgentTier.CREATIVE):
        assert not is_key_allowed(tier, key), (tier, key)


def test_排除清单与本轮放行清单不重叠():
    assert not (READ_ONLY_RETRIEVAL_TOOL_KEYS & READ_ONLY_RETRIEVAL_EXCLUDED)


# ============================================================
# ⑦ 影响清单可复算（global 恒 0 拒绝；低档拒绝集 = 非本档 ceiling）
# ============================================================

_BASELINE_TOOLS = {
    "terminal", "plugin_install", "character.delete",    # 高档专属 → 低档必拒
    "web_search", "query_novels", "read_chapter_content",  # 本轮放行的只读检索
    "add_outline", "save_chapter_content",              # 线上真实创作写工具（词汇未对齐）
}


def _normalized_allowed(tier, name):
    return any(is_key_allowed(tier, v) for v in (name, name.replace("_", "."), name.replace(".", "_")))


def test_影响清单用真实门禁复算_global恒零拒绝低档逐项可复算():
    """影响清单的可信度靠 gate 本身复算：global 恒放行；低档拒绝集 = 非本档 ceiling。

    工具面取「真实注册表 ∪ 线上真实工具基线」，避免注册表被别的用例污染时清单失真。
    """
    names = sorted(
        {m["name"] for m in AgentToolRegistry.get_all_tools_metadata() if m.get("name")}
        | _BASELINE_TOOLS
    )

    # gate 语义：global 早退放行（ceiling 是全量），任何名字都不产生 tier_denied
    for name in names:
        assert tier_denied_error(AgentTier.GLOBAL, name) is None, name

    for tier in (AgentTier.INCUBATION, AgentTier.CREATIVE):
        denied = [n for n in names if tier_denied_error(tier, n) is not None]
        assert denied, f"{tier.value} 应存在拒绝项（否则清单无意义）"
        for name in denied:
            assert name not in agent_tier.ceiling_for(tier).tools, name
        # 未被拒的一定归一命中本档 ceiling（不存在第三种判定）
        for name in names:
            if name not in denied:
                assert _normalized_allowed(tier, name), name

    # 本轮修复的两个典型点：只读检索进档内，系统级仍被拒
    for tier in (AgentTier.INCUBATION, AgentTier.CREATIVE):
        assert tier_denied_error(tier, "web_search") is None
        assert tier_denied_error(tier, "terminal") is not None
