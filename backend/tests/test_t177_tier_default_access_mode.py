"""T-177：三档权限的**默认值** —— 缺行 = 本档内置默认，不是 full。

背景（任务书 T-177 / T-174 实测）：入口档位接线已正确（ai_chat→global、
incubate_assistant→incubation、agent_run→creative），但本机 settings 表里**只有 global
一行**（access_mode=full），::incubation 与 ::creative 没有行。旧兜底是"缺失即 full"，
于是用户在孵化页 / 创作页什么都没选过，AI 拿到的却是**完全权限** —— 沉默被当成了授权。

新规则（写死在 agent_access_mode.TIER_DEFAULT_ACCESS_MODE，不靠改用户数据库）：
    global      → full
    incubation  → workspace_write
    creative    → workspace_write
兜底规则：**策略行缺失 ⇒ 该档内置默认**（不再回落 full）。理由写在那个常量上方。

本文件钉住任务书的 a–g（每条都写明它证明什么）：
  a. 缺行 ⇒ incubation = workspace_write（**不是 full**）；
  b. 缺行 ⇒ creative  = workspace_write；
  c. 缺行 ⇒ global    = full（唯一有历史包袱的一档，T-035 承诺不静默收紧）；
  d. 显式行优先：写了 read_only 就是 read_only，写了 full 就是 full（三档各读自己的行）；
  e. 三档 × 关键工具矩阵（读章节 / 存正文 / 终端 / 插件安装 / MCP）：每一格都必须有
     "放行" 或 "本档不许"的明确判定 —— 没有任何一项是"功能不存在"；
  f. 设置页写 ::creative 不会改到 ::global（存储键只来自解析后的 tier，不抄 request.tier）；
  g. 端到端：孵化入口真跑一次，闸门日志 access_mode=workspace_write，越界操作被拒且
     理由是能照着做的人话。
反向验证（手工，见任务书回报）：把兜底改回"缺失即 full" ⇒ a / b 必须红。
"""
from __future__ import annotations

import json
import pathlib
import sqlite3

import pytest
from starlette.requests import Request

from app.api import incubate as incubate_api
from app.api import settings as settings_api
from app.core import agent_access_mode as am
from app.core import agent_runtime as ar
from app.core import agent_tier, dsh_bridge
from app.core.agent_runtime import AuthAction, Channel, RuntimeContext, authorize_tool
from app.core.agent_tier import ENTRY_TIERS, AgentTier, tier_for_entry

POLICY_KEY = "agent_security_policy"

# 关键工具（任务书 e）：读章节 / 存正文 / 终端 / 插件安装 / MCP 调用
KEY_TOOLS = (
    "read_chapter_content",
    "save_chapter_content",
    "terminal",
    "plugin_install",
    "mcp_call_tool",
)

# 允许出现在 DENY 上的结构化理由：要么 access_mode 层拒（本档不许），要么档位层拒
# （本档不许），要么既有策略门（终端未授权 / 扩展能力未开）—— 都不等于"功能不存在"。
_LEGITIMATE_DENY_CODES = {"access_mode_denied", "tier_denied"}
_LEGITIMATE_DENY_REASONS = {"policy_terminal_disabled", "capability_disabled"}

# 判定里绝不该出现的字样（出现即等于告诉用户"这个功能不存在"）
_NOT_EXIST_WORDS = ("不存在", "未注册", "未知工具", "没有这个工具", "未实现")

_REPLY = "T-177 回复"
_SK_RE_KEY = "sk-test-SECRET-T177"


# ============================================================
# 夹具
# ============================================================

def _create_settings_table(db_path) -> None:
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "key TEXT PRIMARY KEY, value TEXT, category TEXT DEFAULT 'general', "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.commit()


def _write_policy_row(db_path, key: str, payload) -> None:
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, 'agent')",
            (key, json.dumps(payload)),
        )
        conn.commit()


@pytest.fixture
def global_only_db(tmp_path, monkeypatch):
    """复刻 T-174 实测的本机现状：settings 表里**只有 global 一行**（access_mode=full）。

    孵化 / 创作两档没有行 —— 本文件 a / b 要证明的正是这两档此时不回落 full。
    """
    db_path = tmp_path / "t177_policy.db"
    _create_settings_table(db_path)
    _write_policy_row(db_path, POLICY_KEY, {"access_mode": "full"})
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    return db_path


@pytest.fixture
def empty_db(tmp_path, monkeypatch):
    """表在、行全无（连 global 都没有）：兜底规则的最极端情形。"""
    db_path = tmp_path / "t177_empty.db"
    _create_settings_table(db_path)
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    return db_path


class _FakeCursor:
    def __init__(self, row=None):
        self._row = row

    async def fetchone(self):
        return self._row


class _FakeDB:
    """settings 表的最小替身（与 test_access_mode 同构：只认 key/value）。"""

    def __init__(self, store):
        self._store = store

    async def execute(self, sql, params=()):
        if sql.strip().split()[0].upper() == "SELECT":
            value = self._store.get(params[0]) if params else None
            return _FakeCursor(None if value is None else (value,))
        self._store[params[0]] = params[1]
        return _FakeCursor(None)

    async def commit(self):
        return None

    async def close(self):
        return None


@pytest.fixture
def policy_store(monkeypatch):
    """设置页（settings_api）走的库：内存字典，能看清"到底写了哪一行"。"""
    store = {}

    async def _fake_get_standalone_db(_name):
        return _FakeDB(store)

    monkeypatch.setattr(settings_api, "get_standalone_db", _fake_get_standalone_db)
    return store


def _http_request(operator: str = "unit-test") -> Request:
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/settings/agent-policy",
        "query_string": b"",
        "headers": [(b"x-agent-operator", operator.encode("utf-8"))],
        "client": ("127.0.0.1", 43300),
        "server": ("testserver", 80),
        "scheme": "http",
        "root_path": "",
    }
    return Request(scope)


@pytest.fixture(scope="module")
def real_registry():
    """生产 startup 引导后的真注册表视图（permission_level 一律来自注册表，不手抄）。

    conftest 的 isolate_process_singletons 会在每个用例结束时把 AgentToolRegistry 还原成
    "进来时的快照"，但**不会**还原各注册器的模块级幂等标记：引导标记一旦是 True，
    下一次 bootstrap 就只跑一半（plugins 那一段直接 return）。这里把该标记归位并强制引导，
    否则本文件会看到"插件安装不存在"这种假象 —— 那不是产品缺陷，是测试隔离的缝。
    """
    import app.api.plugins as _plugins_mod

    _plugins_mod._PLUGIN_TOOLS_REGISTERED = False
    failures = agent_tier.bootstrap_registry(force=True)
    agent_tier.refresh_ceilings(force=True)
    index = agent_tier.registry_tool_index(force=True)

    class _RealRegistry:
        _registry = {
            name: {"permission_level": level} for name, level in index.items()
        }

    return _RealRegistry(), index, failures


def _auth(tool_name: str, tier: str, registry, channel=Channel.BLOCKING):
    return authorize_tool(tool_name, RuntimeContext(tier=tier), channel=channel, registry=registry)


# ============================================================
# 默认值表本身：三档各一个值 + 兜底函数
# ============================================================

def test_三档内置默认值就是_global_full_其余workspace_write():
    """默认值表逐键断言：这是本任务的产品口径，改动必须先改测试与文档。"""
    assert am.TIER_DEFAULT_ACCESS_MODE == {
        "global": am.ACCESS_MODE_FULL,
        "incubation": am.ACCESS_MODE_WORKSPACE_WRITE,
        "creative": am.ACCESS_MODE_WORKSPACE_WRITE,
    }
    assert set(am.TIER_DEFAULT_ACCESS_MODE) == {t.value for t in AgentTier}


@pytest.mark.parametrize("tier,expected", [
    ("global", am.ACCESS_MODE_FULL),
    ("incubation", am.ACCESS_MODE_WORKSPACE_WRITE),
    ("creative", am.ACCESS_MODE_WORKSPACE_WRITE),
    (AgentTier.INCUBATION, am.ACCESS_MODE_WORKSPACE_WRITE),
    (AgentTier.CREATIVE, am.ACCESS_MODE_WORKSPACE_WRITE),
    (None, am.ACCESS_MODE_FULL),
    ("", am.ACCESS_MODE_FULL),
    ("no_such_tier", am.ACCESS_MODE_FULL),
])
def test_default_access_mode_for_tier(tier, expected):
    """档位名 → 内置默认；未知 / 空 / None 一律 global（与 AgentTier.parse 同口径）。"""
    assert am.default_access_mode_for_tier(tier) == expected


def test_dsh兜底表与唯一真源逐键一致():
    """dsh_bridge 的镜像表只允许与 agent_access_mode 那张表逐键相等（漂移即红）。"""
    assert dsh_bridge._FALLBACK_ACCESS_MODE_BY_TIER == am.TIER_DEFAULT_ACCESS_MODE


def test_access_mode_from_policy_合法值优先_缺失与非法按本档默认():
    assert am.access_mode_from_policy({"access_mode": "read_only"}, "incubation") == "read_only"
    assert am.access_mode_from_policy({}, "incubation") == am.ACCESS_MODE_WORKSPACE_WRITE
    assert am.access_mode_from_policy({"access_mode": "god_mode"}, "creative") == (
        am.ACCESS_MODE_WORKSPACE_WRITE
    )
    assert am.access_mode_from_policy(None, "global") == am.ACCESS_MODE_FULL
    # 老策略里没有这个字段（字段级）仍按 full 读：T-035 的兼容承诺，global 档逐位不变
    assert am.normalize_access_mode(None) == am.ACCESS_MODE_FULL


# ============================================================
# a / b / c：缺行 ⇒ 本档内置默认
# ============================================================

@pytest.mark.parametrize("tier,expected", [
    ("incubation", am.ACCESS_MODE_WORKSPACE_WRITE),
    ("creative", am.ACCESS_MODE_WORKSPACE_WRITE),
    ("global", am.ACCESS_MODE_FULL),
])
def test_缺行时按本档内置默认(global_only_db, tier, expected):
    """a / b / c 一起钉：同一张表（只有 global 一行），三档各读自己的默认值。"""
    mode, why = dsh_bridge.resolve_access_mode(tier)
    assert mode == expected, "%s 档缺行时读到 %r（来源：%s）" % (tier, mode, why)
    if tier == "global":
        # 这台机器上 global 那一行**存在**（复刻 T-174 实测现状），来源就该说 DB 行
        assert "DB 行" in why, "global 有行就该说 DB 行，实际：%s" % why
    else:
        assert mode != am.ACCESS_MODE_FULL, "缺行不许回落完全权限（这就是本任务要修的 bug）"
        assert "内置默认" in why, "来源说明必须如实写「内置默认」，实际：%s" % why


def test_a_缺行时incubation不是full(global_only_db):
    mode, why = dsh_bridge.resolve_access_mode("incubation")
    assert mode == am.ACCESS_MODE_WORKSPACE_WRITE, why
    assert mode != am.ACCESS_MODE_FULL, "a 条：缺行 ⇒ 孵化档必须是工作区内修改，不是完全权限"
    assert "agent_security_policy::incubation" in why, "必须读本档那一行：%s" % why


def test_b_缺行时creative不是full(global_only_db):
    mode, why = dsh_bridge.resolve_access_mode("creative")
    assert mode == am.ACCESS_MODE_WORKSPACE_WRITE, why
    assert "agent_security_policy::creative" in why, "必须读本档那一行：%s" % why


def test_c_缺行时global仍是full(global_only_db):
    mode, why = dsh_bridge.resolve_access_mode("global")
    assert mode == am.ACCESS_MODE_FULL, why
    assert "agent_security_policy" in why


def test_表与行全都没有时仍是本档默认(empty_db):
    """连 global 行都没有：三档一律按内置默认（不是"读不到就 full"）。"""
    assert dsh_bridge.resolve_access_mode("incubation")[0] == am.ACCESS_MODE_WORKSPACE_WRITE
    assert dsh_bridge.resolve_access_mode("creative")[0] == am.ACCESS_MODE_WORKSPACE_WRITE
    assert dsh_bridge.resolve_access_mode("global")[0] == am.ACCESS_MODE_FULL


def test_运行时策略快照按档给默认值(global_only_db):
    """authorize_tool 读的 _load_runtime_policy 与 dsh 闸门同源：同一次缺行，同一个默认。"""
    for tier, expected in (
        (AgentTier.INCUBATION, am.ACCESS_MODE_WORKSPACE_WRITE),
        (AgentTier.CREATIVE, am.ACCESS_MODE_WORKSPACE_WRITE),
        (AgentTier.GLOBAL, am.ACCESS_MODE_FULL),
    ):
        policy, loaded = ar._load_runtime_policy(tier)
        assert loaded is (tier is AgentTier.GLOBAL), (
            "只有 global 有行；孵化/创作必须报 loaded=False（否则下面那句就不是「缺行」了）"
        )
        assert policy["access_mode"] == expected, "%s 档：%r" % (tier.value, policy["access_mode"])


async def test_设置页缺行时读到本档默认并如实标注来源(policy_store):
    """设置页（GET ?tier=）：缺行就显示本档默认值，并说清"这是内置默认，不是你存的"。"""
    policy_store[POLICY_KEY] = json.dumps({"access_mode": "full"})

    incubation = (await settings_api.get_agent_security_policy(tier="incubation"))["data"]
    assert incubation["access_mode"] == am.ACCESS_MODE_WORKSPACE_WRITE
    assert incubation["access_mode_source"] == "builtin_default"
    assert incubation["access_mode_default"] == am.ACCESS_MODE_WORKSPACE_WRITE
    assert incubation["storage_key"] == "agent_security_policy::incubation"

    creative = (await settings_api.get_agent_security_policy(tier="creative"))["data"]
    assert creative["access_mode"] == am.ACCESS_MODE_WORKSPACE_WRITE
    assert creative["access_mode_source"] == "builtin_default"

    glob = (await settings_api.get_agent_security_policy(tier="global"))["data"]
    assert glob["access_mode"] == am.ACCESS_MODE_FULL
    assert glob["access_mode_source"] == "saved"

    # 不传 tier（四个既有调用方）：字段集合与取值逐位不变，仍是 global 那一行
    legacy = (await settings_api.get_agent_security_policy())["data"]
    assert legacy["access_mode"] == am.ACCESS_MODE_FULL
    assert "access_mode_source" not in legacy, "老调用方不得看到新增顶层字段"


# ============================================================
# d. 显式行优先
# ============================================================

@pytest.mark.parametrize("tier,written,expected", [
    ("incubation", "read_only", am.ACCESS_MODE_READ_ONLY),
    ("creative", "read_only", am.ACCESS_MODE_READ_ONLY),
    ("incubation", "full", am.ACCESS_MODE_FULL),
    ("creative", "workspace_write", am.ACCESS_MODE_WORKSPACE_WRITE),
])
def test_d_显式行优先于内置默认(global_only_db, tier, written, expected):
    _write_policy_row(global_only_db, "%s::%s" % (POLICY_KEY, tier), {"access_mode": written})
    mode, why = dsh_bridge.resolve_access_mode(tier)
    assert mode == expected, "显式写了 %s，读到 %r（%s）" % (written, mode, why)
    assert "DB 行" in why, "来源必须说清是 DB 行：%s" % why


def test_d_显式read_only时写工具被拒且理由是人话(global_only_db, real_registry):
    """显式 read_only 落到真门禁：存正文被拒，理由来自 access_mode 层。"""
    _write_policy_row(
        global_only_db, "%s::creative" % POLICY_KEY, {"access_mode": "read_only"}
    )
    registry, _index, _failures = real_registry
    denied = _auth("save_chapter_content", "creative", registry)
    assert denied.action == AuthAction.DENY
    assert denied.error["code"] == "access_mode_denied"
    assert denied.error["data"]["access_mode"] == "read_only"
    assert "仅可查看" in denied.error["data"]["reason"]


# ============================================================
# e. 三档 × 关键工具矩阵（没有一格是"功能不存在"）
# ============================================================

def _tier_default_mode(tier: str) -> str:
    """该档缺行时的生效档位（本文件的前提：数据库里只有 global 行）。"""
    return dsh_bridge.resolve_access_mode(tier)[0]


@pytest.mark.parametrize("tier", [t.value for t in AgentTier])
@pytest.mark.parametrize("tool", KEY_TOOLS)
def test_e_三档关键工具矩阵(global_only_db, real_registry, tier, tool):
    registry, index, failures = real_registry
    assert failures == [], "注册表引导有失败项，下面的矩阵就不可信：%s" % failures

    # ① 功能存在：工具真在注册表里，且是 global 档（=全量）里的成员
    assert tool in index, "%s 不在注册表里 —— 这样就分不清「本档不许」和「功能不存在」" % tool
    assert str(index[tool]).upper() in {"READ", "WRITE", "SYSTEM", "DELETE"}
    assert tool in agent_tier.tool_keys_for(AgentTier.GLOBAL), "%s 连 global 档都没有" % tool

    # ② access_mode 层：每一格都有明确判定（放行 = 空理由；不许 = 有中文理由）
    mode = _tier_default_mode(tier)
    allowed, reason = am.access_mode_allows(mode, index[tool], tool, "/ws/root")
    if allowed:
        assert reason == ""
    else:
        assert reason, "拒绝必须给理由"
        assert "当前权限档" in reason, reason
        assert not any(word in reason for word in _NOT_EXIST_WORDS), reason

    # ③ 真门禁（authorize_tool）：DENY 只能来自"本档不许"，绝不能是"功能不存在"
    auth = _auth(tool, tier, registry)
    if auth.action == AuthAction.DENY:
        if auth.error is not None:
            assert auth.error["code"] in _LEGITIMATE_DENY_CODES, auth.error
            message = str(auth.error.get("message") or "")
            assert message and not any(word in message for word in _NOT_EXIST_WORDS), message
            assert any("\u4e00" <= ch <= "\u9fff" for ch in message), "理由必须是人话：%s" % message
        else:
            assert auth.reason in _LEGITIMATE_DENY_REASONS, auth.reason


def test_e_读章节三档都放行_存正文在孵化档是被档位拒而不是不存在(global_only_db, real_registry):
    registry, index, _failures = real_registry

    for tier in ("global", "incubation", "creative"):
        read = _auth("read_chapter_content", tier, registry)
        assert read.action != AuthAction.DENY, "%s 档读章节不该被拒：%s" % (tier, read.reason)

    saved_creative = _auth("save_chapter_content", "creative", registry)
    assert saved_creative.action != AuthAction.DENY, saved_creative.reason

    saved_incubation = _auth("save_chapter_content", "incubation", registry)
    assert saved_incubation.action == AuthAction.DENY
    assert saved_incubation.error["code"] == "tier_denied", "孵化档拒存正文来自档位层（不是不存在）"
    assert "属于更高档" in saved_incubation.error["message"]

    # 终端在孵化/创作两档是「本档不许」（档位层）
    for tier in ("incubation", "creative"):
        term = _auth("terminal", tier, registry)
        assert term.action == AuthAction.DENY
        assert term.error["code"] in _LEGITIMATE_DENY_CODES
        assert "孵化 AI" in term.error["message"] or "创作 AI" in term.error["message"]

    # 插件安装 / MCP 调用：本档不许。两层的理由都要能给人看
    root = ar._load_runtime_policy(AgentTier.INCUBATION)[0]["workspace_root"]
    for tool in ("plugin_install", "mcp_call_tool"):
        allowed, reason = am.access_mode_allows(
            am.ACCESS_MODE_WORKSPACE_WRITE, index[tool], tool, root
        )
        assert allowed is False, "%s 在 workspace_write 档必须被拒（默认就是这一档）" % tool
        assert "工作区内修改" in reason and "本档不放行" in reason, reason
        denied = _auth(tool, "incubation", registry)
        assert denied.action == AuthAction.DENY
        assert denied.error["code"] in _LEGITIMATE_DENY_CODES, denied.error


# ============================================================
# f. 设置页写的是本档那一行（T-174 警告的 request.tier 误抄）
# ============================================================

async def test_f_写creative不会改到global(policy_store):
    global_row = json.dumps(
        {"mutation_gate_mode": "always_ask", "access_mode": "full", "workspace_root": ""},
        ensure_ascii=False,
    )
    policy_store[POLICY_KEY] = global_row
    policy_store["%s::incubation" % POLICY_KEY] = json.dumps({"access_mode": "read_only"})

    resp = await settings_api.update_agent_security_policy(
        settings_api.AgentSecurityPolicyRequest(
            mutation_gate_mode="always_ask", access_mode="workspace_write", tier="creative",
        ),
        _http_request(),
    )
    assert resp["code"] == 0 and resp["data"]["tier"] == "creative"

    creative_row = json.loads(policy_store["%s::creative" % POLICY_KEY])
    assert creative_row["access_mode"] == "workspace_write"
    assert policy_store[POLICY_KEY] == global_row, "写 creative 绝不能碰 global 那一行"
    assert json.loads(policy_store["%s::incubation" % POLICY_KEY])["access_mode"] == "read_only"

    # 读回三档：各是各的值
    assert (await settings_api.get_agent_security_policy(tier="creative"))["data"][
        "access_mode"] == "workspace_write"
    assert (await settings_api.get_agent_security_policy(tier="incubation"))["data"][
        "access_mode"] == "read_only"
    assert (await settings_api.get_agent_security_policy(tier="global"))["data"][
        "access_mode"] == "full"


async def test_f_保存孵化档缺行时落库的就是本档默认值(policy_store):
    """设置页对缺行档点一次保存：写进去的必须是"界面上正显示的那个值"，不许写 full。"""
    resp = await settings_api.update_agent_security_policy(
        settings_api.AgentSecurityPolicyRequest(mutation_gate_mode="always_ask", tier="incubation"),
        _http_request(),
    )
    assert resp["code"] == 0
    stored = json.loads(policy_store["%s::incubation" % POLICY_KEY])
    assert stored["access_mode"] == am.ACCESS_MODE_WORKSPACE_WRITE
    assert POLICY_KEY not in policy_store, "保存孵化档不得顺手创建 global 行"


def test_f_源码棘轮_存储键只来自解析后的tier():
    """T-174 的坑：写策略时必须用 parse 后的 tier 算存储键，不能直接抄 request.tier。"""
    src = pathlib.Path(settings_api.__file__).read_text(encoding="utf-8")
    assert "_agent_policy_storage_key(request.tier)" not in src
    assert "_agent_policy_storage_key(tier)" in src


# ============================================================
# g. 端到端
# ============================================================

@pytest.mark.asyncio
async def test_g_孵化入口真跑一次_档位是incubation且本档默认是workspace_write(
    global_only_db, monkeypatch
):
    """真跑孵化入口（内核桩掉 spawn 侧），同时验证它那一档的默认权限档。"""
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    monkeypatch.setattr(agent_tier, "_DOTENV_CACHE", {}, raising=False)

    seen = []

    async def _fake_run(prompt, **kwargs):
        seen.append({"prompt": prompt, **kwargs})
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text="主编回复", exit_code=0, elapsed_s=0.01
        )

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", _fake_run)
    monkeypatch.setattr(
        incubate_api, "validate_and_resolve_model",
        lambda **kwargs: ("deepseek", "deepseek-chat", _SK_RE_KEY, "", None),
    )

    async def _fake_compress(history, stage_label):
        return list(history), ""

    monkeypatch.setattr(incubate_api, "compress_chat_history", _fake_compress)

    async def _fake_methodology(nid, message):
        return ""

    monkeypatch.setattr(
        "app.services.methodology.context_provider.build_copilot_methodology_context",
        _fake_methodology,
    )

    request = incubate_api.AssistantRequest(
        stage="source", content="这书的核心冲突够不够硬？", action="chat",
        novel_id="1", model_id="deepseek-chat", web_search=True,
    )
    resp = await incubate_api.assistant(request)
    assert resp["code"] == 0

    # 入口 → 档位 → 本档默认权限档，三段都落到实处
    entry_tier = tier_for_entry("incubate_assistant")
    assert entry_tier == AgentTier.INCUBATION
    assert len(seen) == 1, "孵化入口必须把这一轮交给内核（且只交一次）"
    assert seen[0]["tier"] == "incubation"
    assert seen[0]["novel_id"] == "1", "真实作品 id 必须原样传到内核"
    mode, why = dsh_bridge.resolve_access_mode(str(entry_tier))
    assert mode == am.ACCESS_MODE_WORKSPACE_WRITE, why
    assert resp["data"]["engine"] == "dsh"


@pytest.mark.asyncio
async def test_g_闸门日志写workspace_write_越界操作被拒且是人话(global_only_db, real_registry, caplog):
    """闸门真跑一次（spawn 桩掉），日志里的权限档 + 越界拒绝的人话理由。"""
    captured = {}

    def _fake_assess(*, tier=None, profile=None, access_mode=None):
        captured.update(tier=tier, profile=profile, access_mode=access_mode)
        return (
            dsh_bridge.DshCapability("tool_whitelist", "① 工具面白名单", False, "测试桩：不 spawn"),
        )

    original = dsh_bridge.assess_assistant_capabilities
    dsh_bridge.assess_assistant_capabilities = _fake_assess
    try:
        with caplog.at_level("INFO"):
            result = await dsh_bridge.run_assistant_task("ping", tier="incubation", timeout_s=1.0)
    finally:
        dsh_bridge.assess_assistant_capabilities = original

    assert result.status == dsh_bridge.STATUS_CAPABILITY_GAP, "闸门不过就该停在这里，不 spawn"
    assert captured["tier"] == "incubation"
    assert captured["access_mode"] == am.ACCESS_MODE_WORKSPACE_WRITE, captured

    log_text = "\n".join(record.getMessage() for record in caplog.records)
    assert "本轮权限档：workspace_write" in log_text, log_text[-1500:]
    assert "本轮权限档：full" not in log_text, "孵化档不许拿到完全权限：%s" % log_text[-1500:]

    registry, index, _failures = real_registry

    # 越界 ①：系统级操作（插件安装 / MCP 调用）—— 本轮档位（workspace_write）这一层
    # 明确不许，且理由是能照着做的人话；运行时门禁同样拒（理由来自档位层，也不是"不存在"）
    root = ar._load_runtime_policy(AgentTier.INCUBATION)[0]["workspace_root"]
    for tool in ("plugin_install", "mcp_call_tool"):
        allowed, reason = am.access_mode_allows(
            am.ACCESS_MODE_WORKSPACE_WRITE, index[tool], tool, root
        )
        assert allowed is False, "%s 在 workspace_write 档必须被拒" % tool
        assert "工作区内修改" in reason and "本档不放行" in reason, reason
        assert not any(word in reason for word in _NOT_EXIST_WORDS), reason

        denied = _auth(tool, "incubation", registry)
        assert denied.action == AuthAction.DENY
        assert denied.error["code"] in _LEGITIMATE_DENY_CODES, denied.error
        message = str(denied.error.get("message") or "")
        assert message and not any(word in message for word in _NOT_EXIST_WORDS), message

    # 越界 ②：文件落到工作区之外 —— 工作区围栏拒，理由写清"越界"与两侧路径
    ctx = RuntimeContext(tier="creative")
    denial, scope = ar.fence_verdict("file_write", {"path": "E:/outside-t177/evil.txt"}, ctx)
    assert denial is not None, "工作区之外的文件写入必须被拒"
    assert denial["code"] == am.CODE_WORKSPACE_DENIED
    assert "路径越界" in denial["message"]
    assert "E:" in denial["message"] or "outside-t177" in denial["message"]
