"""
test_worldview_inverted_index_and_cache.py
专项测试：世界观冲突检测倒排索引加速、增量内容哈希缓存与毫秒级即时响应 (G-25 闭环验证)
"""

import pytest
import time
from unittest.mock import patch, AsyncMock
from app.services.worldview_contradiction_service import (
    build_worldview_inverted_index,
    filter_relevant_rules_with_index,
    fast_heuristic_contradiction_check,
    scan_worldview_contradictions,
    clear_worldview_cache,
    _WORLDVIEW_SCAN_CACHE
)


def test_inverted_index_building_and_filtering():
    """测试面对数百条世界观法则时，倒排索引能毫秒级提取最相关子集"""
    rules = [
        "【境界体系】筑基修士真元容量有限，无法凭虚御风超过三炷香时间，无法硬撼金丹真人。",
        "【天道稀缺】纯阳九叶天莲乃上古造化灵物，世间仅此一株，一经服食天地气运归一，不可再生。",
        "【地理法则】东荒与中州隔有十万里绝灵死海，死海之上罡风凌冽真元冻结，非跨界渡厄宝舟不可渡。",
    ]
    # 生成 100 条不相干的背景设定 (如宗门服饰、凡间货币、节气习俗等)
    for i in range(100):
        rules.append(f"【背景设定{i}】南方群岛的第{i}个小渔村使用银贝作为日常交易货币，民风淳朴，盛产青玉椰。")

    assert len(rules) == 103

    start_t = time.perf_counter()
    inverted_index = build_worldview_inverted_index(rules)
    build_cost = time.perf_counter() - start_t
    assert build_cost < 0.05, f"倒排索引构建耗时过长: {build_cost:.4f}s"
    assert "筑基" in inverted_index
    assert "死海" in inverted_index

    # 测试相关性过滤
    chapter_content = "主角来到海边，望向无边无际的绝灵死海，罡风呼啸，寻思着如何乘坐渡厄宝舟横渡。"
    filtered = filter_relevant_rules_with_index(chapter_content, rules, inverted_index, max_rules=5)

    assert len(filtered) <= 5
    # 必须精准命中死海地理法则
    assert any("绝灵死海" in r for r in filtered)
    # 不相干的凡间渔村设定应被成功剔除
    assert not any("南方群岛" in r for r in filtered)


def test_fast_heuristic_contradiction_detection():
    """测试本地毫秒级启发式冲突检测（零网络延迟拦截）"""
    rules = [
        "【境界体系】筑基修士真元容量有限，无法凭虚御风超过三炷香时间，无法硬撼金丹真人。"
    ]
    # 构造违背战力境界的正文
    bad_content = "那筑基长老在半空御风凌虚，居高临下追杀主角数个时辰，千里不休，甚至硬撼金丹宗主一掌毫发无损！"
    conflicts = fast_heuristic_contradiction_check(bad_content, rules, chapter_no=7)

    assert len(conflicts) >= 1
    c = conflicts[0]
    assert c["conflict_category"] == "战力法则违背"
    assert c["severity"] == "HIGH"
    assert "筑基" in c["conflict_excerpt"]


@pytest.mark.asyncio
@patch("app.services.worldview_contradiction_service.call_llm", new_callable=lambda: AsyncMock(side_effect=RuntimeError("LLM should not be called on cache hit")))
async def test_incremental_hash_cache_hit(mock_llm):
    """测试增量哈希缓存命中：相同章节与内容再次请求在 <1ms 内返回，不调用 LLM"""
    novel_id = "test_novel_cache_001"
    chapter_no = 3
    content = "平淡的一天，主角在洞府吐纳天地灵气，修为微有精进。"

    clear_worldview_cache(novel_id)

    # 首次调用
    res1 = await scan_worldview_contradictions(novel_id=novel_id, chapter_no=chapter_no, chapter_content=content)
    assert isinstance(res1, list)

    # 二次调用：必须直接命中缓存
    t0 = time.perf_counter()
    res2 = await scan_worldview_contradictions(novel_id=novel_id, chapter_no=chapter_no, chapter_content=content)
    cost = time.perf_counter() - t0

    assert cost < 0.05, f"缓存命中应在 50ms 以内，实际耗时 {cost:.4f}s"
    assert len(res1) == len(res2)

    # 测试清理缓存后重新生效
    clear_worldview_cache(novel_id)
    assert not any(k.startswith(f"{novel_id}_") for k in _WORLDVIEW_SCAN_CACHE)
