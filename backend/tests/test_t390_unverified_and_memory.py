"""T-390 回归钉：两个真问题（记忆没写进去 / 零工具调用却谎报"已完成"）。

用户实测证据（2026-11-02 接口复核）：
  · GET /api/agent/audit/stats → total=0（这一轮**没有任何内核工具调用**）
  · GET /api/ai/memory/search?query=MEM-OK → data=[]
  · 但模型回答逐项声称"已打开 http://… 标题：…"、"[来源](https://web.search.results)"、"已存储"

根因：
  ① 全局助手走内核流式主线（ai.py 的 dsh 臂），它在 done 处直接 return，
     旧流式链路上的 record_chat_turn_memory 永远走不到 ⇒ 一轮对话零记忆写入；
  ② 零工具调用的回答里出现链接/"已检索"字样时，那一轮没有向界面暴露"未验证"。

本文件钉住：写入链路真的是真链路（掐掉写入必须红）、
显式"记住"不被重要性阈值吞、人设里有禁编造条款、done 事件带 unverified_claims。
"""

import asyncio
from pathlib import Path

import pytest
import yaml

from app.api import ai as ai_api
from app.core import dsh_bridge
from app.core.episodic_memory import EpisodicMemory

REPO_ROOT = Path(__file__).resolve().parents[2]
PERSONA_FILES = [
    REPO_ROOT / "dsh" / "lzh-plugin" / "profile-brain" / "cordis.patch.yml",
    REPO_ROOT / "dsh" / "lzh-plugin" / "profile-brain-rw" / "cordis.patch.yml",
    REPO_ROOT / "dsh" / "lzh-plugin" / "profile-brain-full" / "cordis.patch.yml",
]


def _fresh_memory(monkeypatch, tmp_path) -> EpisodicMemory:
    """真 sqlite（临时目录），不是假对象：钉住的是真写入链路。"""
    mem = EpisodicMemory(base_dir=str(tmp_path))
    import app.core.episodic_memory as em

    monkeypatch.setattr(em, "get_episodic_memory", lambda: mem)
    return mem


# ------------------------------------------------------------------ ① 记忆写入

def test_explicit_remember_is_actually_written(monkeypatch, tmp_path):
    """用户显式要求记住 ⇒ 记忆库真新增，且内容里有那个标记。"""
    mem = _fresh_memory(monkeypatch, tmp_path)
    before = mem.get_stats()["total_episodes"]

    ok = asyncio.run(
        ai_api._remember_assistant_turn(
            "记住 MEM-TEST-001 这个标记，并告诉我你存哪",
            "好，记下了：MEM-TEST-001。",
            None,
            "sess-t390-a",
        )
    )

    after = mem.get_stats()["total_episodes"]
    assert ok is True
    assert after > before, f"记忆没新增：before={before} after={after}"
    assert any("MEM-TEST-001" in r["content"] for r in mem.list_recent(10))


def test_memory_write_link_is_not_vacuous(monkeypatch, tmp_path):
    """反向验证：把写入掐掉（record 与兜底都换成不做事的），上一条必须红。

    这条测试存在的前提就是 test_explicit_remember_is_actually_written 依赖真实写入——
    如果哪天写入链路被删/被 raise 吞掉，这里立刻变成 False + 0 条。
    """
    mem = _fresh_memory(monkeypatch, tmp_path)
    import app.services.assistant_context as ac

    async def _noop(*_a, **_k):
        return False

    monkeypatch.setattr(ac, "record_chat_turn_memory", _noop)
    monkeypatch.setattr(ai_api, "_force_remember_episode", lambda *_a, **_k: False)

    ok = asyncio.run(
        ai_api._remember_assistant_turn("记住 MEM-TEST-001", "好", None, "sess-t390-b")
    )
    assert ok is False
    assert mem.get_stats()["total_episodes"] == 0


def test_explicit_remember_survives_importance_filter(monkeypatch, tmp_path):
    """"记住 MEM-X" 这类短句即使被重要性阈值挡掉，也必须兜底落库。"""
    mem = _fresh_memory(monkeypatch, tmp_path)
    import app.services.assistant_context as ac

    async def _filtered(*_a, **_k):
        return False

    monkeypatch.setattr(ac, "record_chat_turn_memory", _filtered)

    ok = asyncio.run(
        ai_api._remember_assistant_turn("记住 MEM-FORCE-9", "好", None, "sess-t390-c")
    )
    assert ok is True
    assert any("MEM-FORCE-9" in r["content"] for r in mem.list_recent(10))


def test_chitchat_is_not_forced_into_memory(monkeypatch, tmp_path):
    """反向：没要求记住的短句不许被兜底塞进记忆（防噪声）。"""
    mem = _fresh_memory(monkeypatch, tmp_path)
    import app.services.assistant_context as ac

    async def _filtered(*_a, **_k):
        return False

    monkeypatch.setattr(ac, "record_chat_turn_memory", _filtered)

    ok = asyncio.run(ai_api._remember_assistant_turn("今天天气不错", "是啊", None, "s"))
    assert ok is False
    assert mem.get_stats()["total_episodes"] == 0


# ------------------------------------------------------------------ ② 人设硬规则

def test_personas_forbid_fabricated_tool_results():
    """喂给模型的 personaPrefix 里必须真有那段禁编造条款（读 YAML 解析结果，不读源码）。"""
    for path in PERSONA_FILES:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        entry = next(e for e in doc if isinstance(e, dict) and e.get("id") == "system-prompt")
        persona = entry["config"]["personaPrefix"]
        assert "【不许编造工具结果】" in persona, path
        assert "跳过：未调用到工具" in persona, path
        assert "不要编造网址、标题、来源链接" in persona, path


# ------------------------------------------------------------------ ② 可检测性

@pytest.mark.parametrize(
    "answer,calls,expected",
    [
        # 用户实测那一轮：零工具调用 + 编造的来源域名
        ("联网检索：DeepSeek Harness 是什么 [来源](https://web.search.results)", 0, True),
        # 零工具调用 + 声称已打开网页
        ("已打开 http://127.0.0.1:5200 标题：梨最好食小说创作软件主界面", 0, True),
        # 零工具调用 + 声称已检索（无链接）
        ("已检索完毕，共 3 条结果。", 0, True),
        # 真调过工具 ⇒ 不算未验证
        ("[来源](https://example.com/a) 这是官方说明。", 2, False),
        # 零调用但也无任何动作声明 ⇒ 不标记
        ("好的，我来帮你梳理第三章的因果链。", 0, False),
        # 空回答不标记
        ("", 0, False),
    ],
)
def test_detect_unverified_claims(answer, calls, expected):
    assert dsh_bridge.detect_unverified_claims(answer, calls) is expected


def test_done_event_field_marks_unverified_claims():
    """done 事件里的 unverified_claims 就是这条纯函数的产物（桩：零 tool_call + 链接）。"""
    fields = ai_api._done_evidence_fields(
        "第 6 项 联网检索：[来源](https://web.search.results)", 0
    )
    assert fields["unverified_claims"] is True
    assert fields["tool_calls"] == 0

    verified = ai_api._done_evidence_fields("已读取页面正文。", 1)
    assert verified["unverified_claims"] is False
    assert verified["tool_calls"] == 1
