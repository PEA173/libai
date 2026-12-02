"""
T-349 —— 对话摘要标题端点（自动生成，失败一律回落首条消息截断）

用户原话：「把这个 ai 摘要按钮删掉，但是这个功能改为自动为当前对话生成对话摘要标题」

后端只负责一件事：喂进来的对话素材 → 一句 ≤20 字的中文标题。
失败（超时/异常/素材不足/模型输出空）一律 success=False + 空标题，
前端据此保持「首条消息截断」，不报错、不弹窗、不占位。
"""
import asyncio

import pytest

from app.api import ai as ai_api


class _FakeRequest:
    """只要一个能和 await 打成一片的 json()，够端点用。"""

    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


def _user(text):
    return {"role": "user", "content": text}


def _assistant(text):
    return {"role": "assistant", "content": text}


# ---------- 标题整形：≤20 字、一行、去装饰 ----------

def test_summary_title_normalize_caps_at_20_chars():
    long = "把第三章开头的雨夜独白改成白天集市里的追逐戏然后还要保留伏笔"
    out = ai_api._normalize_summary_title(long)
    assert len(out) <= ai_api.SUMMARY_TITLE_MAX_CHARS == 20
    assert out == long[:20]


def test_summary_title_normalize_strips_prefix_quotes_and_tail_punct():
    assert ai_api._normalize_summary_title("标题：\u201c改第 3 章开头\u201d。") == "改第 3 章开头"
    assert ai_api._normalize_summary_title("对话标题：封面文字配色调整\n解释：……") == "封面文字配色调整"
    assert ai_api._normalize_summary_title("   \n\n  ") == ""


def test_summary_title_normalize_keeps_first_line_only():
    assert ai_api._normalize_summary_title("查 Qwen2.5-VL-3B 模型资料\n（依据：用户第一条）") == "查 Qwen2.5-VL-3B 模型资料"


# ---------- 素材：只取 user/assistant 正文，剥掉面板注入的环境标签 ----------

def test_summary_title_material_strips_env_prefix_and_skips_empty():
    messages = [
        _user("【系统感知环境】当前页：章节编辑器\n帮我改第 3 章开头"),
        {"role": "tool", "content": "不应进素材"},
        {"role": "assistant", "content": "   "},
        _assistant("好，先看开头。"),
    ]
    text = ai_api._summary_title_material(messages)
    assert "系统感知环境" not in text
    assert "帮我改第 3 章开头" in text
    assert "工具" not in text
    assert text.splitlines()[-1].startswith("助手：")


def test_summary_title_material_limits_recent_count_and_length():
    messages = [_user("第%d条" % i) for i in range(20)]
    text = ai_api._summary_title_material(messages)
    lines = text.splitlines()
    assert len(lines) == ai_api.SUMMARY_TITLE_MATERIAL_LIMIT
    assert lines[-1].endswith("第19条")
    long_text = "啊" * 1000
    single = ai_api._summary_title_material([_user(long_text)])
    assert len(single) <= ai_api.SUMMARY_TITLE_PER_MESSAGE_CHARS + len("用户：")


def test_summary_title_material_rejects_non_list():
    assert ai_api._summary_title_material(None) == ""
    assert ai_api._summary_title_material("不是列表") == ""


# ---------- 端点：成功 / 失败 / 超时 ----------

def test_summary_title_endpoint_success(monkeypatch):
    async def fake_llm(messages, model="", provider="", **kwargs):
        assert messages[0]["role"] == "system"
        assert "20" in messages[0]["content"]
        return "\u201c查 Qwen2.5-VL-3B 模型资料\u201d"

    monkeypatch.setattr(ai_api, "_call_llm_resolved", fake_llm)
    result = asyncio.run(
        ai_api.generate_chat_summary_title(
            _FakeRequest({"messages": [_user("帮我找一下 Qwen2.5-VL-3B 这个模型的资料"), _assistant("好的")]})
        )
    )
    assert result["success"] is True
    assert result["summary_title"] == "查 Qwen2.5-VL-3B 模型资料"


def test_summary_title_endpoint_no_material_is_not_an_error(monkeypatch):
    async def boom(*args, **kwargs):  # 素材不足时压根不该调模型
        raise AssertionError("不该调用模型")

    monkeypatch.setattr(ai_api, "_call_llm_resolved", boom)
    result = asyncio.run(ai_api.generate_chat_summary_title(_FakeRequest({"messages": []})))
    assert result["success"] is False
    assert result["summary_title"] == ""


def test_summary_title_endpoint_timeout_returns_failure(monkeypatch):
    async def slow(*args, **kwargs):
        raise asyncio.TimeoutError()

    monkeypatch.setattr(ai_api, "_call_llm_resolved", slow)
    result = asyncio.run(
        ai_api.generate_chat_summary_title(_FakeRequest({"messages": [_user("帮我找资料"), _assistant("好")]}))
    )
    assert result["success"] is False
    assert result["summary_title"] == ""


def test_summary_title_endpoint_exception_returns_failure(monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("模型挂了")

    monkeypatch.setattr(ai_api, "_call_llm_resolved", broken)
    result = asyncio.run(
        ai_api.generate_chat_summary_title(_FakeRequest({"messages": [_user("帮我找资料"), _assistant("好")]}))
    )
    assert result["success"] is False
    assert result["summary_title"] == ""


def test_summary_title_endpoint_empty_model_output_returns_failure(monkeypatch):
    async def blank(*args, **kwargs):
        return "   \n  \u201c\u201d "

    monkeypatch.setattr(ai_api, "_call_llm_resolved", blank)
    result = asyncio.run(
        ai_api.generate_chat_summary_title(_FakeRequest({"messages": [_user("帮我找资料"), _assistant("好")]}))
    )
    assert result["success"] is False


def test_summary_title_prompt_demands_summary_not_repeat():
    prompt = ai_api.SUMMARY_TITLE_SYSTEM_PROMPT
    # 是"概括"不是"复述首条消息"，并且 ≤20 字写死在提示词里（代码里还会再截一次）
    assert "概括" in prompt
    assert "不是复述" in prompt
    assert "20" in prompt
