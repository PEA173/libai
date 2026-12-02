"""双流派融合④：孵化 AI 对话的上下文自动压缩（滚动摘要）。

agentic 对话流不像阶段流水线那样有天然边界，聊到二十几轮会同时踩三个坑：
token 预算被历史吃掉、模型注意力被稀释越聊越敷衍、同样的历史反复付费重发。
所以超出预算就把较早的轮次压成滚动摘要，只留最近几轮原文。

这里锁住三条纪律：
1. 不触发阈值时必须原样返回（短对话不能有任何额外开销，也不许丢轮次）；
2. 摘要的内容问责——必须要求摘要保留「已定结论 / 悬而未决 / 作者禁忌」三类，
   否则摘要会退化成「两人讨论了创作方向」这种什么都没留下的废话；
3. 压缩失败（模型挂了/返回空）必须退回原文，绝不能让本来能聊的对话崩掉。
"""
import pytest
from unittest.mock import patch

from app.api.incubate import (
    _CTX_KEEP_RECENT_TURNS,
    compress_chat_history,
    reset_ctx_summary_cache,
)


def _history(n: int, chars: int = 400):
    """造 n 轮（2n 条）对话，每条 chars 字"""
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


@pytest.mark.asyncio
async def test_short_history_untouched():
    hist = _history(3, chars=100)
    out, summary = await compress_chat_history(hist, "书名与简介")
    assert out == hist
    assert summary == ""


@pytest.mark.asyncio
async def test_long_history_compresses_older_turns():
    hist = _history(10, chars=500)  # 20 条 × ~500 字 = 1 万字，远超阈值
    with patch("app.api.incubate.call_llm", return_value="已定：书名改成《XX》；待决：世界观缺失；禁忌：不要系统文。") as m:
        out, summary = await compress_chat_history(hist, "书名与简介")
        assert m.called, "长历史必须调用一次模型做压缩"
    assert len(out) < len(hist), "较早轮次必须被压掉"
    assert out == hist[len(hist) - len(out):], "保留的必须是最近的消息原文"
    assert "《XX》" in summary


@pytest.mark.asyncio
async def test_compress_prompt_demands_decisions_and_taboos():
    """摘要空话化是本功能的头号死法：prompt 必须点名要「结论/待决/禁忌」"""
    hist = _history(10, chars=500)
    with patch("app.api.incubate.call_llm", return_value="摘要") as m:
        await compress_chat_history(hist, "世界观")
    prompt = m.call_args[0][0][-1]["content"]
    for kw in ("已确定", "悬而未决", "偏好", "禁忌", "300 字"):
        assert kw in prompt, f"压缩 prompt 缺少「{kw}」要求，摘要会退化成空话"


@pytest.mark.asyncio
async def test_summary_cache_avoids_recompute():
    hist = _history(10, chars=500)
    with patch("app.api.incubate.call_llm", return_value="缓存摘要") as m:
        await compress_chat_history(hist, "书名与简介")
        calls_first = m.call_count
        await compress_chat_history(hist, "书名与简介")
        assert m.call_count == calls_first, "同一段前缀不该重复烧模型"

        # 尾部新增一轮（前缀没变）也应命中缓存
        grown = hist + [{"role": "user", "content": "再问一下：这个方向行不行？"}]
        _, s = await compress_chat_history(grown, "书名与简介")
        assert m.call_count == calls_first, "前缀未变，尾部新增不应重算摘要"
        assert s == "缓存摘要"


@pytest.mark.asyncio
async def test_compress_failure_falls_back_to_full_history():
    hist = _history(10, chars=500)
    with patch("app.api.incubate.call_llm", side_effect=RuntimeError("模型不可用")):
        out, summary = await compress_chat_history(hist, "书名与简介")
    assert out == hist, "压缩失败必须退回整段历史，不许丢上下文"
    assert summary == ""
