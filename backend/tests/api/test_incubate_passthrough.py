"""T-312：模型输出原样透传（用户原话「那算了，思考过程必须完整」）。

曾有 ``_strip_reasoning_leak`` 做三件事：整段像英文思考 ⇒ **整条回复替换成固定中文问候**；
检测到泄漏标志行 ⇒ 按行删；删完空了或仍是英文 ⇒ 又替换成问候。它不翻译，只删，
最坏情况用一句固定问候顶替模型真实输出——既隐藏思考、又是「假装」。

T-304 删掉孵化 chat 的单轮尾巴后，它只剩「历史摘要压缩」一个调用点（incubate.py:2483）。
用户拍板思考过程必须完整 ⇒ 那一处也改成原样透传，函数与三个辅助
（``_is_english_instruction_leak`` / ``_REASONING_LEAK_RE`` / ``_CONTEXT_ECHO_LINE_RE``）
在零消费者后一并删除。

本文件锁的是**删除之后的行为**：
1. 摘要拿到什么就返回什么，逐字不变（不删行、不换问候、不翻译）；
2. 模型吐英文思考 ⇒ 界面拿到的就是那段英文；
3. 固定问候兜底不许回来（出现「主编级 AI 助手」即红）；
4. 清洗函数及其常量零残留（AST + 文本引用双证）。
"""
import ast
import pathlib
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.api import incubate as incubate_api
from app.api.incubate import compress_chat_history, reset_ctx_summary_cache

SRC_PATH = pathlib.Path(incubate_api.__file__)
# 兜底问候的独有句子（persona 里本来就有「【主编级 AI 助手】」这种自称，
# 所以判据必须是这两句兜底话术，而不是「主编级 AI 助手」）
GREETING_SENTENCES = ("我已经就绪，随时为您提供", "我已经全面掌握了当前")


def _has_greeting_fallback(text: str) -> bool:
    return any(s in text for s in GREETING_SENTENCES)

# 实锤英文思考泄漏（曾经会被整条替换成问候）
EN_THINKING = (
    "Here's a thinking process:\n"
    "Let me analyze the user input first.\n"
    "Identify the key constraint: male channel, urban high-martial.\n"
    "Conclusion: the title needs a concrete noun and a reversal hook."
)

# 实锤中文推理泄漏 + 复述注入上下文（曾经会被按行删掉）
CN_THINKING = (
    "首先，用户的问题是：「这个阶段的商业承诺够不够清楚？」\n"
    "我需要根据项目背景来回答。\n"
    "项目背景：\n"
    "- 作品定位：频道：男频；分类：都市高武\n\n"
    "结论：目前看不出任何商业承诺，需要重写。"
)


def _history(n: int = 10, chars: int = 500):
    """造 n 轮（2n 条）对话，每条 ~chars 字：远超压缩阈值才会走到摘要路径。"""
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"第{i + 1}问：" + "稿子问题" * (chars // 4)})
        out.append({"role": "assistant", "content": f"第{i + 1}答：" + "建议修改" * (chars // 4)})
    return out


@pytest.fixture(autouse=True)
def _clean_cache():
    reset_ctx_summary_cache()
    yield
    reset_ctx_summary_cache()


# ---------------- 1. 删除证明：零残留、零消费者 ----------------


def test_sanitizer_helpers_have_zero_residue():
    """函数与常量必须真的不在了：AST 层面无名、文本层面零引用（含注释）。"""
    src = SRC_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src)

    funcs = {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assigned = {
        target.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    }

    assert "_strip_reasoning_leak" not in funcs, "清洗函数还活着"
    assert "_is_english_instruction_leak" not in funcs, "英文泄漏判定还活着"
    assert "_REASONING_LEAK_RE" not in assigned, "泄漏正则还活着"
    assert "_CONTEXT_ECHO_LINE_RE" not in assigned, "上下文复述正则还活着"

    for ident in (
        "_strip_reasoning_leak",
        "_is_english_instruction_leak",
        "_REASONING_LEAK_RE",
        "_CONTEXT_ECHO_LINE_RE",
    ):
        assert src.count(ident) == 0, f"{ident} 仍有 {src.count(ident)} 处引用（消费者没清干净）"


# ---------------- 2. 摘要原样透传 ----------------


@pytest.mark.parametrize("raw", [EN_THINKING, CN_THINKING])
async def test_summary_is_verbatim_passthrough(raw):
    """上游给什么就出什么：逐字相同，不删行、不替换成固定问候。"""
    hist = _history()
    with patch("app.api.incubate.call_llm", new=AsyncMock(return_value=raw)) as m:
        recent, summary = await compress_chat_history(hist, "大纲")
    assert m.called, "长历史必须真的调用一次压缩"
    assert summary == raw, f"摘要被改写了：\n预期 {raw!r}\n实际 {summary!r}"
    assert not _has_greeting_fallback(summary), "固定问候兜底回来了"
    assert recent == hist[len(hist) - len(recent):], "保留的必须是最近若干条原文"


async def test_summary_cache_keeps_verbatim_raw():
    """缓存里也只存原样：没有「清洗后版本」这个中间产物。"""
    hist = _history()
    with patch("app.api.incubate.call_llm", new=AsyncMock(return_value=EN_THINKING)) as m:
        _r1, s1 = await compress_chat_history(hist, "大纲")
        calls = m.call_count
        _r2, s2 = await compress_chat_history(hist, "大纲")
    assert m.call_count == calls, "同一前缀不该重复烧模型"
    assert s1 == EN_THINKING and s2 == EN_THINKING, "缓存命中也必须原样返回"


def test_summary_path_has_no_db_write_dependency():
    """摘要只进提示词（内存缓存 + system 段），没有任何写库前依赖。

    若将来有人把摘要写库并要求「入库前必须干净」，这条会先红：那时不许悄悄
    把清洗接回来，要么只记录长度、要么在报告里单列说明。
    """
    src = SRC_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src)
    func = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "compress_chat_history"
    )
    body = ast.get_source_segment(src, func) or ""
    lower = body.lower()
    assert "insert into" not in lower and "aiosqlite" not in lower, (
        "摘要现在会写库了：先确认入库前是否依赖清洗，再改这条判据"
    )
    assert "_ctx_summary_cache[key] = summary" in body, "摘要的唯一落点是内存缓存"


async def test_whitespace_only_summary_still_treated_as_empty():
    """只判空（空白不算内容），但绝不改写内容本身。"""
    hist = _history()
    with patch("app.api.incubate.call_llm", new=AsyncMock(return_value="   \n\t  ")):
        out, summary = await compress_chat_history(hist, "大纲")
    assert summary == "", "纯空白摘要应回落到「无摘要」"
    assert out == hist, "无摘要时必须退回整段历史"


# ---------------- 3. 真发 HTTP：chat 回复 + 提示词里的摘要 ----------------


async def _http_chat(history=None, reply=EN_THINKING, summary=CN_THINKING):
    """走真 HTTP（ASGI 传输）打 /api/incubate/assistant?action=chat。

    内核与压缩都用确定性桩：上游给什么，这里就返回什么。
    """
    from app.core import dsh_bridge
    from app.main import app

    seen = {}

    async def fake_run(prompt, **kwargs):
        seen["prompt"] = prompt
        return dsh_bridge.DshResult(
            ok=True, status=dsh_bridge.STATUS_OK, text=reply, exit_code=0, elapsed_s=0.01
        )

    async def fake_call_llm(messages, **kwargs):
        sys_text = str(messages[0].get("content", ""))
        if "滚动摘要" in sys_text:
            seen["summary_called"] = True
            return summary
        return "{}"

    body = {
        "stage": "outline",
        "content": "这个方向行不行？",
        "action": "chat",
        "anchors": {"channel": "男频", "category": "都市高武"},
        "history": _history() if history is None else history,
    }
    transport = httpx.ASGITransport(app=app)
    with patch("app.core.dsh_bridge.run_assistant_task", new=fake_run), patch(
        "app.api.incubate.call_llm", new=fake_call_llm
    ), patch("app.core.dsh_bridge.assistant_engine_for_entry", new=lambda *a, **k: "dsh"):
        async with httpx.AsyncClient(transport=transport, base_url="http://t312") as client:
            resp = await client.post("/api/incubate/assistant", json=body)
    return resp, seen


async def test_chat_http_reply_is_verbatim_english_thinking():
    """模型漏英文思考 ⇒ 响应里的 reply 与上游逐字相同（不是问候、不是删行后的版本）。"""
    resp, _seen = await _http_chat()
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["reply"] == EN_THINKING, f"回复被改写了：{data['reply']!r}"
    assert not _has_greeting_fallback(data["reply"]), "固定问候兜底回来了"
    assert data["reply"].count("\n") == EN_THINKING.count("\n"), "有行被删掉了"


async def test_chat_http_prompt_carries_raw_summary():
    """摘要原样进 system 段：提示词里找得到那段英文思考原文，且没有问候替代品。"""
    resp, seen = await _http_chat()
    assert resp.status_code == 200, resp.text
    assert seen.get("summary_called"), "长历史没走压缩路径，这条断言就失去意义"
    prompt = seen["prompt"]
    assert CN_THINKING in prompt, (
        "摘要没有原样进提示词（被清洗过或被截断）：\n" + prompt[:500]
    )
    assert not _has_greeting_fallback(prompt), "提示词里出现了固定问候兜底"