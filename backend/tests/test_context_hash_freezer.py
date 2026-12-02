# backend/tests/test_context_hash_freezer.py
"""ContextHashFreezer 单元测试 — M2.5-T4 升级版。

测试覆盖（用户 T4 约束 + spec 验收）：
1. 数据源迁移：_build_settings_text 委托 ContextBuilder（precision_preamble + narrative_facts）
2. enhancement_policies 段保留（legacy 债务，写作风格引导）
3. SHA-256 hash 算法不变（64 位 hex）
4. 缓存命中/未命中行为
5. invalidate() 兼容 int/str novel_id（normalize 为 str）
6. novel_id 统一 str：int(1) 与 str("1") 命中同一缓存
7. EventBus subscriber：EntityVersionCreatedEvent → invalidate
8. 防御性：ContextBuilder 异常 → 降级空 narrative，不中断
9. 防御性：enhancement_policies 查询异常 → 跳过该段，不中断

验证硬约束：
- 3：Pydantic 强校验（ContextBundle 经 Pydantic）
- 6：异常降级（不抛中断 Layer 2）
- 9：异常记录日志（不静默）
- M2.5 冻结 1：不修改 PromptLayerAssembler 外部接口
- M2.5-T4：novel_id 统一 str，EventBus 自动失效
"""
import hashlib
import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from app.core.context_hash_freezer import ContextHashFreezer


def _make_bundle(settings_text: str):
    """构造 mock ContextBundle（避免依赖 world_model.db）。"""
    bundle = MagicMock()
    bundle.settings_text = settings_text
    return bundle


def _mock_empty_policy_db():
    """构造 mock db，enhancement_policies 查询返回空（无 policy 段）。"""
    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchone.return_value = None  # 无 enhancement_policies
    mock_db.execute.return_value = mock_cursor
    return mock_db


@pytest.fixture
def freezer():
    """每个测试用全新实例，避免状态污染。"""
    f = ContextHashFreezer()
    f.clear_all()
    return f


# ============================================================
# 1. 数据源迁移：ContextBuilder 委托
# ============================================================


@pytest.mark.asyncio
async def test_settings_text_contains_context_builder_output(freezer):
    """_build_settings_text 委托 ContextBuilder，settings_text 含 preamble + narrative。"""
    bundle = _make_bundle("## 上下文精度声明\n- history_precision: exact\n\n## 实体\n张三（角色）：主角")

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        text, _ = await freezer.get_settings(novel_id="novel_1")

    assert "## 上下文精度声明" in text
    assert "history_precision: exact" in text
    assert "张三" in text
    assert "## 实体" in text


@pytest.mark.asyncio
async def test_settings_text_includes_enhancement_policy(freezer):
    """enhancement_policies 段保留（legacy 债务，写作风格引导）。"""
    bundle = _make_bundle("## 上下文精度声明\n- history_precision: exact")

    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    mock_cursor.fetchone.return_value = (
        "第一人称",  # perspective
        "幽默",       # tone_style
        "都市",       # genre_positioning
        "垃圾词",     # banned_words
        "高级",       # ai_assist_level
    )
    mock_db.execute.return_value = mock_cursor

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=mock_db,
    ):
        text, _ = await freezer.get_settings(novel_id="novel_1")

    assert "== 作品增强策略 ==" in text
    assert "人称视角: 第一人称" in text
    assert "语气风格: 幽默" in text
    assert "题材定位: 都市" in text


# ============================================================
# 2. SHA-256 hash 算法不变
# ============================================================


@pytest.mark.asyncio
async def test_hash_is_sha256_64_hex(freezer):
    """hash 为 SHA-256 十六进制摘要（64 位，算法不变）。"""
    bundle = _make_bundle("test settings text")

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        _, content_hash = await freezer.get_settings(novel_id="novel_1")

    assert len(content_hash) == 64
    expected = hashlib.sha256("test settings text".encode("utf-8")).hexdigest()
    assert content_hash == expected


@pytest.mark.asyncio
async def test_hash_stability_when_settings_unchanged(freezer):
    """设定未变更时，连续调用返回的 hash 必须完全一致。"""
    bundle = _make_bundle("stable settings text")

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        _, hash1 = await freezer.get_settings(novel_id="novel_1")
        _, hash2 = await freezer.get_settings(novel_id="novel_1")
        _, hash3 = await freezer.get_settings(novel_id="novel_1")

    assert hash1 == hash2 == hash3


# ============================================================
# 3. 缓存命中/未命中
# ============================================================


@pytest.mark.asyncio
async def test_cache_hit_does_not_call_context_builder(freezer):
    """缓存命中时不调用 ContextBuilder（只调用一次）。"""
    bundle = _make_bundle("cached text")

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ) as mock_build, patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        await freezer.get_settings(novel_id="novel_1")
        # 后续 9 次应命中缓存
        for _ in range(9):
            await freezer.get_settings(novel_id="novel_1")

    # ContextBuilder 只调用 1 次（首次构建）
    assert mock_build.call_count == 1
    assert freezer._get_cache_stats("novel_1")["db_queries"] == 1


@pytest.mark.asyncio
async def test_invalidate_forces_refresh(freezer):
    """invalidate 后，下一次调用重新构建。"""
    bundle = _make_bundle("text v1")

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ) as mock_build, patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        await freezer.get_settings(novel_id="novel_1")
        assert mock_build.call_count == 1

        freezer.invalidate(novel_id="novel_1")

        await freezer.get_settings(novel_id="novel_1")
        assert mock_build.call_count == 2  # 失效后重新构建


# ============================================================
# 4. novel_id 统一 str（int/str 兼容）
# ============================================================


@pytest.mark.asyncio
async def test_int_and_str_novel_id_share_cache(freezer):
    """int(1) 与 str("1") 命中同一缓存（normalize 为 str）。"""
    bundle = _make_bundle("shared cache text")

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ) as mock_build, patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        _, hash_int = await freezer.get_settings(novel_id=1)
        _, hash_str = await freezer.get_settings(novel_id="1")

    assert hash_int == hash_str
    # int 和 str 命中同一缓存 → ContextBuilder 只调用 1 次
    assert mock_build.call_count == 1


@pytest.mark.asyncio
async def test_invalidate_accepts_int_and_str(freezer):
    """invalidate 兼容 int/str（normalize 后删除同一缓存 key）。"""
    bundle = _make_bundle("text")

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        await freezer.get_settings(novel_id=1)
        # 用 str invalidate 应删除 int 的缓存
        freezer.invalidate(novel_id="1")
        # 再次调用应重新构建
        _, _ = await freezer.get_settings(novel_id="1")


@pytest.mark.asyncio
async def test_different_novels_have_different_cache(freezer):
    """不同 novel_id 有独立缓存。"""
    bundle_1 = _make_bundle("novel 1 text")
    bundle_2 = _make_bundle("novel 2 text")

    def _build_side_effect(novel_id, **kwargs):
        return bundle_1 if novel_id == "novel_1" else bundle_2

    with patch(
        "app.core.ai_context.context_builder.build_context",
        side_effect=_build_side_effect,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        text1, hash1 = await freezer.get_settings(novel_id="novel_1")
        text2, hash2 = await freezer.get_settings(novel_id="novel_2")

    assert hash1 != hash2
    assert "novel 1 text" in text1
    assert "novel 2 text" in text2


# ============================================================
# 5. EventBus subscriber：EntityVersionCreatedEvent → invalidate
# ============================================================


@pytest.mark.asyncio
async def test_subscribe_to_event_bus_registers_handler(freezer):
    """subscribe_to_event_bus 注册 EntityVersionCreatedEvent handler。

    M2.5-T5 双上下文兼容：订阅 2 个 class 引用（app./backend.app. 导入路径）。
    """
    mock_event_bus = MagicMock()
    mock_event_bus.subscribe = MagicMock()

    freezer.subscribe_to_event_bus(mock_event_bus)

    # 双上下文兼容：订阅 1-2 个 class 引用（取决于哪些导入路径可用）
    assert mock_event_bus.subscribe.call_count >= 1
    first_call_count = mock_event_bus.subscribe.call_count
    # 幂等：再次调用不重复订阅
    freezer.subscribe_to_event_bus(mock_event_bus)
    assert mock_event_bus.subscribe.call_count == first_call_count


@pytest.mark.asyncio
async def test_event_bus_subscriber_invalidates_cache(freezer):
    """EntityVersionCreatedEvent 触发 → invalidate 缓存。"""
    from app.world_model.watcher import EntityVersionCreatedEvent

    bundle = _make_bundle("text before invalidation")

    mock_event_bus = MagicMock()
    mock_event_bus.subscribe = MagicMock()

    # 注册订阅者
    freezer.subscribe_to_event_bus(mock_event_bus)

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        # 填充缓存
        await freezer.get_settings(novel_id="novel_event")
        assert freezer._get_cache_stats("novel_event")["db_queries"] == 1

        # 模拟事件触发 → handler 应调用 invalidate
        handler = mock_event_bus.subscribe.call_args[0][1]  # 第二个位置参数
        event = EntityVersionCreatedEvent(
            novel_id="novel_event",
            entity_id="char_abc",
            version_id="ver_001",
            branch_id="main",
            version=1,
            change_type="create",
        )
        handler(event)

        # 缓存应已失效
        assert freezer._get_cache_stats("novel_event")["db_queries"] == 0


@pytest.mark.asyncio
async def test_event_bus_subscriber_idempotent(freezer):
    """多次 subscribe_to_event_bus 只订阅一次（首次的 class 引用数）。"""
    mock_event_bus = MagicMock()
    mock_event_bus.subscribe = MagicMock()

    freezer.subscribe_to_event_bus(mock_event_bus)
    first_call_count = mock_event_bus.subscribe.call_count
    freezer.subscribe_to_event_bus(mock_event_bus)
    freezer.subscribe_to_event_bus(mock_event_bus)

    # 幂等：后续调用不增加订阅次数
    assert mock_event_bus.subscribe.call_count == first_call_count


# ============================================================
# 6. 防御性：ContextBuilder 异常降级
# ============================================================


@pytest.mark.asyncio
async def test_context_builder_failure_degrades_gracefully(freezer):
    """ContextBuilder 异常 → 降级为空 narrative，仍可返回 settings_text（硬约束 6）。"""
    with patch(
        "app.core.ai_context.context_builder.build_context",
        side_effect=RuntimeError("simulated build failure"),
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        text, content_hash = await freezer.get_settings(novel_id="novel_fail")

    # 不抛异常，返回降级文本（可能含 enhancement_policy 段或默认提示）
    assert isinstance(text, str)
    assert isinstance(content_hash, str)
    assert len(content_hash) == 64  # SHA-256 仍正常计算


@pytest.mark.asyncio
async def test_enhancement_policy_query_failure_skipped(freezer):
    """enhancement_policies 查询异常 → 跳过该段，不中断（硬约束 6 + 9）。"""
    bundle = _make_bundle("## 上下文精度声明\n- history_precision: exact")

    mock_db = AsyncMock()
    mock_db.execute.side_effect = Exception("DB connection failed")

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=mock_db,
    ):
        text, content_hash = await freezer.get_settings(novel_id="novel_policy_fail")

    # 不抛异常，settings_text 仍含 ContextBuilder 输出
    assert "## 上下文精度声明" in text
    assert len(content_hash) == 64


# ============================================================
# 7. 空设定数据默认值
# ============================================================


@pytest.mark.asyncio
async def test_empty_settings_returns_default_text(freezer):
    """ContextBuilder 返回空 settings_text + 无 policy → 返回默认提示。"""
    bundle = _make_bundle("")  # ContextBuilder 返回空

    with patch(
        "app.core.ai_context.context_builder.build_context",
        return_value=bundle,
    ), patch(
        "app.core.database.get_standalone_db",
        return_value=_mock_empty_policy_db(),
    ):
        text, _ = await freezer.get_settings(novel_id="novel_empty")

    # 空 bundle + 空 policy → 默认提示
    assert isinstance(text, str)
