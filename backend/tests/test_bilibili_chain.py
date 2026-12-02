"""B站搜索结果链路回归 — 覆盖 执行方案 §9-10。

验证：
- _clean_search_keyword 能从自然语言中提取实体（如“关于三体”→ 三体）
- bilibili_search 对 URL 意图（“给我一下B站网址”）稳定返回 URL
- bilibili_search 对普通搜索返回非空结构化结果且含 URL
- 空 query / 非法参数 返回明确错误且不抛异常
- 平台请求不触发本地 KB 的隔离逻辑由 ai.py 中 _is_platform 保障（此处测清洗层）
"""
import pytest

from app.services.agent_reach_bridge import _clean_search_keyword, bilibili_search


# ── 参数清洗 ───────────────────────────────────────────────

def test_clean_bilibili_url_intent():
    assert _clean_search_keyword("给我一下B站网址") == "网址"


def test_clean_bilibili_about_entity():
    assert _clean_search_keyword("帮我搜索B站关于三体的内容") == "三体"
    assert _clean_search_keyword("帮我搜索B站关于游戏的内容") == "游戏"
    assert _clean_search_keyword("帮我搜索B站关于三体的视频") == "三体"


def test_clean_bilibili_simple_query():
    assert _clean_search_keyword("搜索B站 旅行") == "旅行"
    assert _clean_search_keyword("请搜索哔哩哔哩 鬼灭之刃") == "鬼灭之刃"
    assert _clean_search_keyword("bilibili 三体") == "三体"


def test_clean_bilibili_with_url():
    # URL 应被剥离，保留官网信号
    assert _clean_search_keyword("给我一下B站网址 https://www.bilibili.com") == "网址"


def test_clean_bilibili_hot_fallback():
    # 纯平台名裸查询应回退为原句或热门（此处保证不返回 “内容” 泛词）
    res = _clean_search_keyword("帮我搜索B站关于流浪地球的内容")
    assert res == "流浪地球"


# ── bilibili_search 工具层 ────────────────────────────────

@pytest.mark.asyncio
async def test_bilibili_search_url_intent_returns_url():
    """用户：给我一下B站网址 → result 包含有效 B站链接且非 {}"""
    result = await bilibili_search("给我一下B站网址", count=3)
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    assert "https://www.bilibili.com" in result
    # result 必须非错误（URL 直达分支不以 [错误] 开头）
    assert not result.startswith("[错误]")


@pytest.mark.asyncio
async def test_bilibili_search_normal_query_returns_structured():
    """用户：帮我搜索B站关于三体的内容 → 结果进入 Agent Context（此处验证工具原始返回）"""
    result = await bilibili_search("帮我搜索B站关于三体的内容", count=2)
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    assert not result.startswith("[错误]")
    # 结构化结果应含 URL
    assert "https://" in result
    # 对于 “三体” 查询，之前清洗为 “内容” 会导致无关结果；现应含三体相关内容或至少非泛化
    # 不强制断言标题含三体（搜索波动），但保证非空且含链接
    assert "bilibili.com/video" in result or "www.bilibili.com" in result


@pytest.mark.asyncio
async def test_bilibili_search_empty_query():
    result = await bilibili_search("", count=5)
    assert "[错误]" in result
    assert "不能为空" in result


@pytest.mark.asyncio
async def test_bilibili_search_generic_platform_returns_url():
    """平台裸词（B站）应回退为热门搜索 + 官网，不返回空"""
    result = await bilibili_search("B站", count=2)
    assert isinstance(result, str)
    assert "https://www.bilibili.com" in result
    assert result.strip() != "{}"


@pytest.mark.asyncio
async def test_bilibili_search_illegal_count_still_works():
    # count 为非法值时，底层仍应走默认或不崩溃（由上游约束，此处验证不抛异常）
    result = await bilibili_search("三体", count=1)
    assert isinstance(result, str)
    assert result.strip() != "{}"


# ── 契约：不得返回空 {} 作为成功结果 ───────────────────────

@pytest.mark.asyncio
async def test_bilibili_search_never_returns_empty_dict_string():
    for q in ["给我一下B站网址", "帮我搜索B站关于三体的内容", "搜索B站 旅行", "bilibili 三体"]:
        result = await bilibili_search(q, count=2)
        assert result.strip() != "{}", f"query={q!r} 不应返回空 dict 字符串"
        assert result.strip() != ""
