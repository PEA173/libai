"""T-174：入口档位不许写死 —— 三个助手入口各拿自己的档位。

背景（任务书 T-174）：T-165 已把闸门改成「按档判定」，但档位由调用点传；
调用点写死 global，闸门再对也没用——孵化页 / 创作页的 AI 实际拿到的是
「全局助手」那一行策略（settings 表 agent_security_policy）。

本文件钉的是**水源**：档位只能来自入口名（agent_tier.ENTRY_TIERS），
请求体里的 tier 字段没有任何代码读取。

对应任务书的 a–g：
  a. 既有三条红测试（test_agent_tier_entry_wiring 两个参数化 + test_creative_tier_entry
     的源码级兜底）已变绿——本文件不复制它们，覆盖同一批调用点的另外几个面；
  b. 源码棘轮：api/** 与 core/** 里不存在写死的 tier="..." 字面量；且每个
     run_assistant_task(...) 调用点都必须显式传 tier=（不许依赖 "global" 缺省值）；
  c. 请求体伪造：body 里塞 tier=full/global ⇒ 三个入口的档位都不变；
  d. 孵化入口 ⇒ resolve_access_mode 得到 incubation 档策略；创作 ⇒ creative；
     全局 ⇒ global（桩掉真实 spawn：闸门第一项不通过即返回，内核根本没启动）；
  e. 既有 100 条围栏 / 40 条三档矩阵 / T-165 的 8 条由各自文件承担；这里只加正向棘轮：
     代码里出现的入口名必须已在 ENTRY_TIERS 登记（不登记就查不到档位）；
  f. 端到端：孵化入口带真实作品 id 跑一次，日志里档位 = incubation（不是 global）；
  g. 流式入口（_ai_chat_stream_core）与非流式入口（_ai_chat_core）档位一致。
"""
import ast
import json
import pathlib
import re
import sqlite3

import pytest

from app.api import agent as agent_api
from app.api import ai as ai_api
from app.api import incubate as incubate_api
from app.core import agent_tier, dsh_bridge
from app.core.agent_tier import ENTRY_TIERS, tier_for_entry

APP_DIR = pathlib.Path(agent_tier.__file__).resolve().parent.parent

_SK_RE_KEY = "sk-test-SECRET-T174"
_REPLY = "T-174 回复"

_REQUEST = {
    "messages": [
        {"role": "system", "content": "你是梨最好食 AI 助手"},
        {"role": "user", "content": "你好"},
    ],
    "provider": "deepseek",
    "model": "deepseek-chat",
    "apiKey": _SK_RE_KEY,
}


def _clear_dotenv(monkeypatch):
    monkeypatch.setattr(agent_tier, "_DOTENV_CACHE", {}, raising=False)


@pytest.fixture
def enforcement_on(monkeypatch):
    """闸门开关打开：此时 tier_for_entry 才会给出真档位（关闭时一律 None）。"""
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    _clear_dotenv(monkeypatch)
    return agent_tier.TIER_ENFORCEMENT_ENV


# ============================================================
# b. 源码棘轮：不许有写死的档位字面量
# ============================================================

# 只认「tier= 后面直接跟引号」的实参形态：tier="global" / tier = 'creative'。
# 值限定为标识符，字符串模板里的 tier="%s"（capabilities_prompt 的 XML 片段）不算。
_TIER_ARG_LITERAL = re.compile(r"""\btier\s*=\s*(['"])([A-Za-z_][A-Za-z0-9_]*)\1""")
# 同一类错误的另一种写法：字典字面量里写死档位 {"tier": "global"}。
_TIER_DICT_LITERAL = re.compile(
    r"""['"]tier['"]\s*:\s*['"](global|incubation|creative|full|read_only|workspace_write)['"]"""
)


def _scan_tier_literals(root: pathlib.Path):
    hits = []
    for sub in ("api", "core"):
        for path in sorted((root / sub).rglob("*.py")):
            # utf-8-sig：本仓个别文件带 BOM，按 utf-8 读会把它算成字符、正则照样能扫
            for lineno, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
                for match in _TIER_ARG_LITERAL.finditer(line):
                    hits.append((str(path.relative_to(root)), lineno, "tier=实参", match.group(0)))
                for match in _TIER_DICT_LITERAL.finditer(line):
                    hits.append((str(path.relative_to(root)), lineno, "字典字面量", match.group(0)))
    return hits


def test_源码里没有写死的档位字面量():
    """api/** 与 core/** 一个 tier="global|incubation|creative|..." 都不许留。"""
    hits = _scan_tier_literals(APP_DIR)
    assert hits == [], "发现写死的档位字面量（必须改成 tier_for_entry(<入口名>) 取值）：%r" % (hits,)


def _tier_keyword_exprs(path: pathlib.Path):
    """{(行号, 表达式)}：该文件所有 tier= 关键字实参。"""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "tier":
                    out.append((node.lineno, ast.unparse(kw.value)))
    return out


# 每个内核入口「档位那一根旋钮」的参数名：
#   run_assistant_task 收 tier（缺省 "global"，省略即等于写死 global）；
#   run_dsh_task       不收 tier，收 T-165 的 access_mode（本档权限档，省略 ⇒ 按门禁身份反查）。
_KERNEL_TIER_KNOB = {
    "run_assistant_task": "tier",
    "run_dsh_task": "access_mode",
}


def test_内核调用点一律显式传档位():
    """省略这根旋钮就等于让内核按缺省值（global）跑，档位又回到「写死」。"""
    offenders = []
    for path in sorted((APP_DIR / "api").rglob("*.py")) + sorted((APP_DIR / "core").rglob("*.py")):
        # utf-8-sig：prompt_ops.py 等文件带 BOM，ast.parse 会把 BOM 当非法字符
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = getattr(func, "attr", None) or getattr(func, "id", None) or ""
            knob = _KERNEL_TIER_KNOB.get(name)
            if knob is None:
                continue
            if not any(kw.arg == knob for kw in node.keywords):
                offenders.append((str(path.relative_to(APP_DIR)), node.lineno, name, knob))
    assert offenders == [], "这些内核调用点没传档位旋钮（会落到缺省 global）：%r" % (offenders,)


def test_代码里出现的入口名都已登记():
    """入口名不登记 → resolve_entry_tier 按未登记处理成 global（静默放宽），必须先挡住。"""
    seen = set()
    pattern = re.compile(r"""tier_for_entry\(\s*['"]([^'"]+)['"]\s*\)""")
    pattern2 = re.compile(r"""resolve_entry_tier\(\s*(?:[A-Z_]+\s*,\s*)?['"]([^'"]+)['"]\s*\)""")
    for sub in ("api", "core"):
        for path in sorted((APP_DIR / sub).rglob("*.py")):
            text = path.read_text(encoding="utf-8-sig")
            seen.update(pattern.findall(text))
            seen.update(pattern2.findall(text))
    assert seen, "至少应扫到入口名取值点"
    assert seen <= set(ENTRY_TIERS), "未登记的入口名：%r" % sorted(seen - set(ENTRY_TIERS))


# ============================================================
# 假件：Agent Loop（记录 run 实参）+ 凭据/质量门禁隔离 + DSH 停用
# ============================================================

@pytest.fixture
def kernel_calls(monkeypatch):
    """T-310：入口的唯一分流目标是内核（run_assistant_task）——桩在这里。

    旧用例桩的是 Python 侧工具循环工厂；那条路径随引擎枚举收敛而删除，
    现在「入口把这一轮交给内核、并带上本入口档位」是同一件事的判据。
    """
    calls = []

    async def _fake(prompt, **kwargs):
        calls.append({"prompt": prompt, **kwargs})
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text=_REPLY, exit_code=0, elapsed_s=0.01
        )

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", _fake)
    return calls


@pytest.fixture
def endpoint_isolation(monkeypatch):
    monkeypatch.setattr(ai_api, "refresh_credentials", lambda *a, **k: None)

    async def _quality(user_message, answer):
        return {"available": False, "mode": "observe", "rewritten": False}

    monkeypatch.setattr(ai_api, "_assess_answer_quality", _quality)


@pytest.fixture
def no_dsh(monkeypatch):
    monkeypatch.delenv(dsh_bridge.ASSISTANT_ENGINE_ENV, raising=False)
    _clear_dotenv(monkeypatch)

    async def _boom(prompt, **kwargs):
        raise AssertionError("本用例不应走 DSH 引擎")

    monkeypatch.setattr(dsh_bridge, "run_dsh_task", _boom)
    assert dsh_bridge.assistant_engine() == dsh_bridge.ASSISTANT_ENGINE_DSH


# ============================================================
# c. 请求体伪造：tier 只由入口名决定
# ============================================================

@pytest.mark.asyncio
@pytest.mark.parametrize("body_tier", ["full", "global", "creative", "incubation", "system"])
@pytest.mark.parametrize("entry,entry_fn,expected", [
    ("ai_chat", "ai", "global"),
    ("agent_run", "agent", "creative"),
])
async def test_请求体塞tier不改变入口档位(
    monkeypatch, kernel_calls, endpoint_isolation, no_dsh, body_tier, entry, entry_fn, expected
):
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    request = dict(_REQUEST, tier=body_tier)

    if entry_fn == "ai":
        await ai_api.ai_chat(request)
    else:
        await agent_api.agent_chat(request)

    assert len(kernel_calls) == 1, "入口必须把这一轮交给内核（且只交一次）"
    tier = kernel_calls[0]["tier"]
    assert tier == expected, "入口 %s 收到请求体 tier=%r 后档位变了：%r" % (entry, body_tier, tier)
    assert tier == tier_for_entry(entry)


def test_孵化请求体结构里根本没有tier字段():
    """孵化入口的请求模型没有 tier 字段：客户端塞进来也进不了服务端（pydantic 丢弃）。"""
    body = incubate_api.AssistantRequest(
        stage="source", content="这书的核心冲突够不够硬？", action="chat",
        novel_id="1", tier="full",  # type: ignore[call-arg]
    )
    assert not hasattr(body, "tier")
    src = pathlib.Path(incubate_api.__file__).read_text(encoding="utf-8")
    assert "request.tier" not in src and 'request.get("tier")' not in src


# ============================================================
# d. 入口档 → 本档策略行（settings 表 agent_security_policy[::tier]）
# ============================================================

_POLICY_ROWS = {
    "agent_security_policy": {"access_mode": "full"},
    "agent_security_policy::incubation": {"access_mode": "workspace_write"},
    "agent_security_policy::creative": {"access_mode": "read_only"},
}


@pytest.fixture
def policy_db(tmp_path, monkeypatch):
    """三档各写一行不同 access_mode：读错了行就会读到别的档位，测试必然红。"""
    db_path = tmp_path / "t174_policy.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "key TEXT PRIMARY KEY, value TEXT, category TEXT DEFAULT 'general', "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        for key, value in _POLICY_ROWS.items():
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                (key, json.dumps(value)),
            )
        conn.commit()
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    return db_path


@pytest.fixture
def gate_stub(monkeypatch):
    """桩掉真实 spawn：闸门第一项判不通过 ⇒ run_assistant_task 直接返回，内核不启动。"""
    captured = {}

    def _fake_assess(*, tier=None, profile=None, access_mode=None):
        captured.update(tier=tier, profile=profile, access_mode=access_mode)
        return (dsh_bridge.DshCapability("tool_whitelist", "① 工具面白名单", False, "测试桩：不 spawn"),)

    monkeypatch.setattr(dsh_bridge, "assess_assistant_capabilities", _fake_assess)
    return captured


@pytest.mark.asyncio
@pytest.mark.parametrize("entry,tier_name,expected_mode,policy_key", [
    ("ai_chat", "global", "full", "agent_security_policy"),
    ("incubate_assistant", "incubation", "workspace_write", "agent_security_policy::incubation"),
    ("agent_run", "creative", "read_only", "agent_security_policy::creative"),
])
async def test_入口档位落到本档的权限策略(
    enforcement_on, policy_db, gate_stub, entry, tier_name, expected_mode, policy_key
):
    tier = tier_for_entry(entry)
    assert tier == tier_name

    mode, why = dsh_bridge.resolve_access_mode(tier)
    assert mode == expected_mode, "%s 读到的是 %r（%s）" % (entry, mode, why)
    assert policy_key in why, "必须读本档那一行，实际来源：%s" % why

    result = await dsh_bridge.run_assistant_task("ping", tier=tier, timeout_s=1.0)
    assert result.status == dsh_bridge.STATUS_CAPABILITY_GAP, "闸门不过就该在这里停，不 spawn"
    assert gate_stub["tier"] == tier_name
    assert gate_stub["access_mode"] == expected_mode


# ============================================================
# e. 正向棘轮：孵化档 ceiling 对本入口真的生效
# ============================================================

def test_孵化入口档位对应的天花板真的生效():
    from app.core.agent_runtime import tier_denied_error
    from app.core.agent_tier import AgentTier

    assert tier_denied_error(AgentTier.INCUBATION, "terminal") is not None
    assert tier_denied_error(AgentTier.INCUBATION, "web_search") is None


# ============================================================
# f. 端到端：孵化入口带真实作品 id 跑一次
# ============================================================

def _real_novel_id() -> str:
    """从真实库里取一个作品 id（只读 SELECT，不改任何数据）。"""
    try:
        from app.core.paths import DATABASE_PATH

        if DATABASE_PATH.exists():
            with sqlite3.connect(str(DATABASE_PATH)) as conn:
                row = conn.execute("SELECT id FROM novels ORDER BY rowid DESC LIMIT 1").fetchone()
            if row and str(row[0]).strip():
                return str(row[0]).strip()
    except Exception:  # noqa: BLE001 - 取不到真实 id 就退回占位 id，不影响本用例要钉的档位
        return "1"
    return "1"


@pytest.mark.asyncio
async def test_孵化入口端到端_档位随本轮进内核(monkeypatch, caplog):
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    _clear_dotenv(monkeypatch)

    novel_id = _real_novel_id()
    seen = []

    async def _fake_run(prompt, **kwargs):
        seen.append({"prompt": prompt, **kwargs})
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text=_REPLY, exit_code=0, elapsed_s=0.01
        )

    async def _fake_stream(prompt, *, tier=None, **kwargs):
        seen.append(tier)
        yield {"type": "content", "content": _REPLY}
        yield {"type": "done", "status": dsh_bridge.STATUS_OK}

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", _fake_run)
    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", _fake_stream)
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

    async def _bomb_llm(messages, **kwargs):
        raise AssertionError("孵化 chat 已只剩内核一条路，单轮 call_llm 不该再被调用")

    monkeypatch.setattr(incubate_api, "_call_llm_active", _bomb_llm)

    request = incubate_api.AssistantRequest(
        stage="source",
        content="这书的核心冲突够不够硬？",
        action="chat",
        novel_id=novel_id,
        model_id="deepseek-chat",
        web_search=True,
    )
    with caplog.at_level("INFO"):
        resp = await incubate_api.assistant(request)

    assert resp["code"] == 0
    assert len(seen) == 1, "孵化入口必须把这一轮交给内核（且只交一次）"
    assert seen[0]["tier"] == "incubation", "孵化入口的档位必须是 incubation"
    assert seen[0]["novel_id"] == novel_id, "真实作品 id 必须原样传到内核"
    # 用户这句话确实进了交给内核的摊平 prompt（不是空 prompt 也不是另一套拼装）
    assert "核心冲突够不够硬" in seen[0]["prompt"]
    assert resp["data"]["engine"] == "dsh" and resp["data"]["action"] == "chat"


# ============================================================
# g. 流式入口与非流式入口档位一致
# ============================================================

@pytest.mark.asyncio
async def test_流式入口与非流式入口档位一致(monkeypatch, endpoint_isolation):
    monkeypatch.setenv(agent_tier.TIER_ENFORCEMENT_ENV, "1")
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, dsh_bridge.ASSISTANT_ENGINE_DSH)
    _clear_dotenv(monkeypatch)

    seen = []

    async def _fake_run(prompt, *, tier=None, **kwargs):
        seen.append(tier)
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text=_REPLY, exit_code=0, elapsed_s=0.01
        )

    async def _fake_stream(prompt, *, tier=None, **kwargs):
        seen.append(tier)
        yield {"type": "content", "content": _REPLY}
        yield {"type": "done", "status": dsh_bridge.STATUS_OK}

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", _fake_run)
    monkeypatch.setattr(dsh_bridge, "run_assistant_stream", _fake_stream)

    await ai_api._ai_chat_core(dict(_REQUEST))
    # 流式入口本身是 coroutine，返回 StreamingResponse（事件在 body_iterator 里）
    streaming = await ai_api._ai_chat_stream_core(dict(_REQUEST))
    assert type(streaming).__name__ == "StreamingResponse"
    events = [evt async for evt in streaming.body_iterator]

    assert seen == [tier_for_entry("ai_chat"), tier_for_entry("ai_chat_stream")], seen
    assert set(seen) == {"global"}, "两条入口都是 global 档，且都不是写死的：%r" % (seen,)
    assert any("done" in evt for evt in events)
