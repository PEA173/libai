"""
P0 Adoption Tests - OpenWrite P0补全验证
覆盖 P0-001/002/003/004 最小实现, 不依赖外部模型
"""
import pytest
import asyncio

# P0-001: 先展示后确认 - tool_policy 标记
def test_p0_001_creative_write_tools_require_confirm():
    from app.core.tool_policy import get_tool_policy_pipeline
    pipeline = get_tool_policy_pipeline()
    # 创作写入工具应被标记为需确认 (confirm_tools)
    assert "character.create" in pipeline._global_policy.confirm_tools
    assert "world_setting.create" in pipeline._global_policy.confirm_tools
    assert "outline.create" in pipeline._global_policy.confirm_tools
    # 非创作工具不应在 confirm 列表
    assert "hybrid_search" not in pipeline._global_policy.confirm_tools

@pytest.mark.asyncio
async def test_p0_001_evaluate_creative_write_logs_but_allows():
    from app.core.tool_policy import get_tool_policy_pipeline
    pipeline = get_tool_policy_pipeline()
    allowed, reason = await pipeline.evaluate("character.create", {}, None)
    # 当前策略为软确认: Agent模式自动允许但记录, 前端负责二次确认
    assert allowed is True

# P0-002: 轻量四件套
@pytest.mark.asyncio
async def test_p0_002_lightweight_pack_structure():
    from app.services.context_assembly_service import assemble_lightweight_context
    pack = await assemble_lightweight_context(novel_id=99999)
    assert hasattr(pack, 'characters')
    assert hasattr(pack, 'world')
    assert hasattr(pack, 'summary')
    assert hasattr(pack, 'recent_chapters')
    assert hasattr(pack, 'total_chars')
    assert hasattr(pack, 'truncated')
    assert hasattr(pack, 'to_prompt')
    prompt = pack.to_prompt()
    assert isinstance(prompt, str)

@pytest.mark.asyncio
async def test_p0_002_lightweight_pack_empty_novel():
    from app.services.context_assembly_service import assemble_lightweight_context
    pack = await assemble_lightweight_context(novel_id=1, chapter_id=None)
    # 空 novel 应返回空但不报错
    assert isinstance(pack.total_chars, int)
    assert pack.total_chars >= 0

# P0-003: 预算显式化
@pytest.mark.asyncio
async def test_p0_003_budget_endpoint():
    from app.api.context_budget import get_context_budget
    res = await get_context_budget(novel_id=1, chapter_id=None)
    assert res["success"] is True
    data = res["data"]
    assert "context_limit" in data
    assert "used" in data
    assert "remaining" in data
    assert "usage_pct" in data
    assert "compression_status" in data
    assert "auto_clear" in data
    # T-214：上限跟随模型声明的窗口；模型没声明就是 None（不再回落成 1M 假数字）
    assert data["context_limit"] is None or data["context_limit"] > 0
    if data["usage_pct"] is not None:
        assert 0 <= data["usage_pct"] <= 100

@pytest.mark.asyncio
async def test_p0_003_budget_no_novel():
    from app.api.context_budget import get_context_budget
    res = await get_context_budget(novel_id=None, chapter_id=None)
    assert res["success"] is True
    assert res["data"]["context_limit"] is None or res["data"]["context_limit"] > 0

@pytest.mark.asyncio
async def test_p0_003_lightweight_endpoint():
    from app.api.context_budget import get_lightweight_context
    res = await get_lightweight_context(novel_id=99999, chapter_id=None)
    assert res["success"] is True
    assert "characters" in res["data"]
    assert "world" in res["data"]
    assert "summary" in res["data"]
    assert "recent_chapters" in res["data"]
    assert "prompt" in res["data"]

# P0-004: 一键排版 - 前端 formatOneClick 逻辑的 Python 等价校验 (后端 content_cleaner 已有, 这里校验前端逻辑的等价实现)
def test_p0_004_format_logic():
    # 模拟前端 formatOneClick 的核心规则: 压缩空行, 去除行尾空白
    def format_one_click(text: str):
        if not text:
            return text
        import re
        out = text.replace("\r\n", "\n")
        out = "\n".join(l.rstrip() for l in out.split("\n"))
        out = out.strip()
        out = re.sub(r"\n{3,}", "\n\n", out)
        out = out.replace("\u3000", "")
        return out

    assert format_one_click("a\n\n\n\nb") == "a\n\nb"
    assert format_one_click("hello   \nworld  ") == "hello\nworld"
    assert format_one_click("") == ""
    assert format_one_click("a\u3000b") == "ab"
    # 正常文本不变
    assert format_one_click("第一章\n\n正文") == "第一章\n\n正文"

def test_p0_004_word_count_stats():
    from app.services.content_cleaner import get_content_cleaner
    cleaner = get_content_cleaner()
    # 内容清洗不应影响正常中文
    res = cleaner.clean("第一章\n\n这是正文。\n\n第二段。", min_chars=1)
    assert res.quality_score > 0
    assert "这是正文" in res.text
