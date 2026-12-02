"""T-297：删除旧助手引擎枚举 —— `ASSISTANT_ENGINE` 只剩 `dsh`。

用户裁定（A 选项）：旧引擎底座（harness_boot 等）已在 B7 删除，那个取值**跑不起来**，
留着就是一个会撒谎的开关。于是：枚举值删除；读到它（或任何别的值）一律按 `dsh` 运行，
并记**恰好一条**中性日志。

本文件钉住任务书里的 a–g（h 的 `import app.main` 与三棘轮在交付命令里跑）：

  a  `app/` 里那个已删除的枚举常量（名字见任务台账 T-297）归零；棘轮在
     test_base_cleanup_ratchet.py 里做文本级拦截
  b  `ASSISTANT_ENGINE=legacy` ⇒ 运行时按 dsh 走，且恰好一条中性日志
  c  `ASSISTANT_ENGINE=dsh` ⇒ 行为不变（对照组）
  d  不写开关 ⇒ 默认 dsh（**行为变化**：旧默认是 legacy）
  e  未知值（如 `foo`）⇒ 回落 dsh + 一条日志，不崩
  f  助手端点回归：`/api/assistant-hub/sessions` 与 `/modes` 真发 HTTP，状态码与
     关键字段不变；响应文案里不出现 `legacy`
  g  棘轮演示：临时写一个含该常量的 py ⇒ 棘轮必须红（演示后删）
"""
from __future__ import annotations

import importlib.util
import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import ai as ai_api
from app.api import assistant_hub as hub_api
from app.core import agent_tier, dsh_bridge

BACKEND_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = BACKEND_ROOT / "app"

# 常量名拼出来：本文件自己不许出现那个字面量（否则 a 项与棘轮自相矛盾）
_LEGACY_CONST = "ASSISTANT_ENGINE_" + "LEGACY"
_LEGACY_VALUE = "legacy"

_REQUEST = {
    "messages": [
        {"role": "system", "content": "你是梨最好食 AI 助手"},
        {"role": "user", "content": "你好"},
    ],
    "provider": "deepseek",
    "model": "deepseek-chat",
    "apiKey": "sk-test-SECRET-T297",
}

_DSH_REPLY = "T-297 内核回复"
_NEUTRAL_FALLBACK = "[dsh] ASSISTANT_ENGINE=legacy 已不再支持，按 dsh 运行"


# ---------------------------------------------------------------- 假件

# T-310：这里原本还有一个「旧 Agent Loop 替身」fixture（patch blocking_loop_impl）。
# 旧引擎分支删除后它已无对象可替：本文件改由 kernel fixture（run_assistant_task 桩）
# 证明「这一轮交给了谁」。


@pytest.fixture
def endpoint_isolation(monkeypatch):
    monkeypatch.setattr(ai_api, "refresh_credentials", lambda *a, **k: None)

    async def _quality(user_message, answer):
        return {"available": False, "mode": "observe", "rewritten": False}

    monkeypatch.setattr(ai_api, "_assess_answer_quality", _quality)


@pytest.fixture
def kernel(monkeypatch):
    """把**入口唯一的分流目标**（run_assistant_task）换成假实现。

    只替换这一个函数：本文件判的是「这一轮交给了谁」，不是内核内部的闸门/路由
    （那两层的失败是本机 DSH_HOME 环境问题，另有专门用例）。
    """
    calls = []

    async def _fake(prompt, **kwargs):
        calls.append({"prompt": prompt, **kwargs})
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text=_DSH_REPLY, exit_code=0, elapsed_s=0.01
        )

    monkeypatch.setattr(dsh_bridge, "run_assistant_task", _fake)
    return calls


def _clear_switch(monkeypatch):
    monkeypatch.delenv(dsh_bridge.ASSISTANT_ENGINE_ENV, raising=False)
    monkeypatch.setattr(agent_tier, "_DOTENV_CACHE", {}, raising=False)


def _fallback_records(caplog):
    """只挑那条「按 dsh 运行」的中性日志（其它 info 行不算这次回落）。"""
    return [r for r in caplog.records if "按 dsh 运行" in r.getMessage()]


# ============================================================
# a：app/ 里那个常量归零
# ============================================================

def test_a_app目录里旧引擎常量归零():
    hits = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if _LEGACY_CONST in text:
            hits.append(path.relative_to(BACKEND_ROOT).as_posix())
    assert hits == [], "app/ 里仍出现旧引擎常量：" + ", ".join(hits)


def test_a2_常量对象本身已不存在():
    assert not hasattr(dsh_bridge, _LEGACY_CONST), "枚举常量必须真的删掉，不能只清字符串"


# ============================================================
# b：ASSISTANT_ENGINE=legacy ⇒ 按 dsh 运行 + 恰好一条中性日志
# ============================================================

def test_b_读到legacy按dsh解析且恰好一条中性日志(caplog):
    with caplog.at_level(logging.INFO, logger="app.core.dsh_bridge"):
        engine = dsh_bridge.assistant_engine({dsh_bridge.ASSISTANT_ENGINE_ENV: _LEGACY_VALUE})

    assert engine == dsh_bridge.ASSISTANT_ENGINE_DSH
    records = _fallback_records(caplog)
    assert len(records) == 1, "回落只许记一条日志，实际 %d 条" % len(records)
    assert len(caplog.records) == 1, "除那条中性日志外不该有别的噪声"
    assert records[0].getMessage() == _NEUTRAL_FALLBACK
    assert records[0].levelno == logging.INFO, "这是信息不是错误：配错一个死开关不该报警"


@pytest.mark.asyncio
async def test_b2_端点层读到legacy按dsh走_旧循环一次都不跑(
    monkeypatch, caplog, endpoint_isolation, kernel
):
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, _LEGACY_VALUE)
    monkeypatch.setenv(dsh_bridge.FALLBACK_ENABLED_ENV, "0")

    with caplog.at_level(logging.INFO):
        resp = await ai_api.ai_chat(dict(_REQUEST))

    assert len(kernel) == 1, "legacy 取值必须落到内核（它已不再是另一条路径）"
    assert resp["code"] == 0 and resp["data"]["engine"] == "dsh"
    assert resp["data"]["response"] == _DSH_REPLY
    assert len(_fallback_records(caplog)) == 1, "整轮对话只该记一条回落日志"


# ============================================================
# c：ASSISTANT_ENGINE=dsh ⇒ 行为不变（对照组）
# ============================================================

def test_c_读到dsh时一条日志都不多(caplog):
    with caplog.at_level(logging.INFO, logger="app.core.dsh_bridge"):
        engine = dsh_bridge.assistant_engine({dsh_bridge.ASSISTANT_ENGINE_ENV: "dsh"})

    assert engine == dsh_bridge.ASSISTANT_ENGINE_DSH
    assert _fallback_records(caplog) == [], "正常取值不该出现回落日志"
    assert caplog.records == [], "正常取值不该有任何噪声"


@pytest.mark.asyncio
async def test_c2_端点层dsh行为不变(
    monkeypatch, caplog, endpoint_isolation, kernel
):
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "dsh")
    monkeypatch.setenv(dsh_bridge.FALLBACK_ENABLED_ENV, "0")

    with caplog.at_level(logging.INFO):
        resp = await ai_api.ai_chat(dict(_REQUEST))

    assert len(kernel) == 1
    assert "你是梨最好食 AI 助手" in kernel[0]["prompt"]
    assert kernel[0]["tier"] == "global", "档位仍按入口取"
    assert resp["data"]["engine"] == "dsh"
    assert _fallback_records(caplog) == []


# ============================================================
# d：不写开关 ⇒ 默认 dsh（行为变化：旧默认是 legacy）
# ============================================================

def test_d_不写开关默认dsh(caplog):
    with caplog.at_level(logging.INFO, logger="app.core.dsh_bridge"):
        bare = dsh_bridge.assistant_engine({})
        entry = dsh_bridge.assistant_engine_for_entry("t297")

    assert bare == dsh_bridge.ASSISTANT_ENGINE_DSH, "裸解析器的缺省值已从 legacy 变成 dsh"
    assert entry == dsh_bridge.ASSISTANT_ENGINE_DSH
    assert _fallback_records(caplog) == [], "没写开关不是「旧值」，不该记回落日志"


@pytest.mark.asyncio
async def test_d2_不写开关时端点直走内核(
    monkeypatch, endpoint_isolation, kernel
):
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.FALLBACK_ENABLED_ENV, "0")

    resp = await ai_api.ai_chat(dict(_REQUEST))

    assert len(kernel) == 1, "缺省态必须直接走内核"
    assert resp["data"]["engine"] == "dsh"


# ============================================================
# e：未知值 ⇒ 回落 dsh + 一条日志，不崩
# ============================================================

@pytest.mark.parametrize("raw", ["foo", "dshh", "1", "true", " legacy "])
def test_e_未知值回落dsh且不抛错(raw, caplog):
    with caplog.at_level(logging.INFO, logger="app.core.dsh_bridge"):
        engine = dsh_bridge.assistant_engine({dsh_bridge.ASSISTANT_ENGINE_ENV: raw})

    assert engine == dsh_bridge.ASSISTANT_ENGINE_DSH
    assert len(_fallback_records(caplog)) == 1
    assert len(caplog.records) == 1


@pytest.mark.asyncio
async def test_e2_未知值时端点仍然正常出答(
    monkeypatch, endpoint_isolation, kernel
):
    _clear_switch(monkeypatch)
    monkeypatch.setenv(dsh_bridge.ASSISTANT_ENGINE_ENV, "foo")
    monkeypatch.setenv(dsh_bridge.FALLBACK_ENABLED_ENV, "0")

    resp = await ai_api.ai_chat(dict(_REQUEST))

    assert resp["code"] == 0
    assert resp["data"]["engine"] == "dsh"
    assert resp["data"]["response"] == _DSH_REPLY
    assert len(kernel) == 1


# ============================================================
# f：助手端点回归（真发 HTTP；状态码 + 关键字段 + 文案纪律）
# ============================================================

@pytest.fixture(scope="module")
def hub_client():
    mini = FastAPI()
    mini.include_router(hub_api.router, prefix="/api")
    return TestClient(mini)


def test_f1_会话列表读端点状态与字段不变(hub_client):
    resp = hub_client.get("/api/assistant-hub/sessions", params={"include_kernel": False})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"code", "message", "data"}
    assert body["code"] == 0 and body["message"] == "success"
    data = body["data"]
    assert isinstance(data["sessions"], list)
    assert set(data["counts"]) == {"local", "kernel", "total"}
    assert isinstance(data["storage"], dict)
    assert _LEGACY_VALUE not in resp.text, "接口文案里不许出现旧引擎字样"


def test_f2_助手模式读端点状态与字段不变(hub_client):
    resp = hub_client.get("/api/assistant-hub/modes")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"code", "message", "data"}
    assert body["code"] == 0 and body["message"] == "success"
    data = body["data"]
    assert "current" in data and "modes" in data
    assert isinstance(data["modes"], list) and data["modes"], "模式列表不许变成空"
    assert _LEGACY_VALUE not in resp.text, "接口文案里不许出现旧引擎字样"


# ============================================================
# g：棘轮演示 —— 临时写一个含该常量的 py，棘轮必须红
# ============================================================

def test_g_棘轮能拦住回流的常量(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "ratchet_t297", BACKEND_ROOT / "tests" / "test_base_cleanup_ratchet.py"
    )
    ratchet = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ratchet)

    assert ratchet.legacy_engine_enum_offenders(APP_ROOT) == [], "当前 app/ 应当是干净的"

    probe = APP_ROOT / "_t297_ratchet_probe.py"
    probe.write_text(
        "ASSISTANT_ENGINE_" "LEGACY = \"legacy\"\n", encoding="utf-8"
    )
    try:
        offenders = ratchet.legacy_engine_enum_offenders(APP_ROOT)
        assert offenders == ["app/_t297_ratchet_probe.py"], (
            "棘轮没拦住回流的枚举常量：%r" % (offenders,)
        )
    finally:
        probe.unlink(missing_ok=True)

    assert ratchet.legacy_engine_enum_offenders(APP_ROOT) == [], "演示文件必须已删除"
