# backend/tests/test_p1_integration.py
"""
P1 全链路集成测试 — 验证 5 轮 Agent 交互中的缓存稳定性。

验证要点:
1. 层 1 + 层 2 在设定未变更时保持 100% 物理一致
2. cache_control 位置和内容一致
3. 动态变量变化不影响层 1+2
4. ContextHashFreezer.invalidate 后层 2 正确刷新

Mock 策略说明（与 P1-1 实现对齐）:
- ContextHashFreezer._build_settings_text 使用方法内局部 import
  (from app.core.database import get_standalone_db)，因此:
  * mock app.core.context_hash_freezer.assemble_context 不生效（该函数不存在）
  * mock app.core.context_hash_freezer.get_standalone_db 不生效（局部 import 绑定源模块）
  * 正确做法: mock app.core.database.get_standalone_db
- PromptLayerAssembler.assemble_layer2_settings 通过 get_context_hash_freezer() 获取全局单例，
  故需 patch app.core.context_hash_freezer.get_context_hash_freezer 使其返回测试 fixture 实例
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from app.core.prompt_layer_assembler import PromptLayerAssembler
from app.core.context_hash_freezer import ContextHashFreezer
from app.core.cache_control_injector import CacheControlInjector


@pytest.fixture
def assembler():
    return PromptLayerAssembler()


@pytest.fixture
def freezer():
    """每个测试用全新实例，避免状态污染"""
    f = ContextHashFreezer()
    f.clear_all()
    return f


@pytest.mark.asyncio
async def test_five_round_consistency_layer1_layer2(assembler, freezer):
    """
    模拟 5 轮 Agent 交互，每轮改变动态变量（轮次/字数/页面）。
    断言: 层 1 和层 2 的内容和哈希在 5 轮中保持完全一致。
    """
    # patch get_context_hash_freezer 使 assembler 使用测试 fixture 的 freezer 实例
    with patch('app.core.context_hash_freezer.get_context_hash_freezer', return_value=freezer):
        with patch('app.core.database.get_standalone_db') as mock_get_db:
            mock_db = AsyncMock()
            mock_cursor = AsyncMock()
            mock_cursor.fetchall.return_value = []
            mock_cursor.fetchone.return_value = None
            mock_db.execute.return_value = mock_cursor
            mock_get_db.return_value = mock_db

            # 模拟 5 轮交互
            layer1_texts = []
            layer2_texts = []
            layer2_hashes = []

            for turn in range(1, 6):
                loop_context = {
                    "novel_id": 1,
                    "turn_count": turn,
                    "max_iterations": 5,
                    "tool_calls_made": turn * 2,
                    "active_goal": f"目标_{turn}",
                }

                with patch('app.core.frontend_state_cache.frontend_state_cache.build_frontend_context_block',
                           return_value=f"页面: /editor/chapter/{turn}"):
                    messages = await assembler.assemble_all(
                        novel_id=1,
                        history=[],
                        loop_context=loop_context,
                        tools_metadata=[],
                    )

                layer1_texts.append(messages[0]["content"])
                layer2_texts.append(messages[1]["content"])

                _, h = await freezer.get_settings(1)
                layer2_hashes.append(h)

    # 层 1: 5 轮完全一致
    for i in range(1, 5):
        assert layer1_texts[i] == layer1_texts[0], f"轮次 {i} 层 1 不一致"

    # 层 2: 5 轮完全一致
    for i in range(1, 5):
        assert layer2_texts[i] == layer2_texts[0], f"轮次 {i} 层 2 不一致"

    # 层 2 哈希: 5 轮完全一致
    for i in range(1, 5):
        assert layer2_hashes[i] == layer2_hashes[0], f"轮次 {i} 哈希不一致"


@pytest.mark.asyncio
async def test_invalidate_changes_layer2(freezer):
    """
    调用 invalidate 后，层 2 内容应发生变化。

    M2.5-T4 数据源迁移后，Layer 2 由 context_builder.build_context() 组装
    （替代旧 SQL 直查 characters/world_settings）。此处 mock build_context
    使两次构建返回不同设定文本，从而验证 invalidate 会强制重新构建。
    """
    call_count = [0]

    class _FakeBundle:
        def __init__(self, text: str):
            self.settings_text = text
            self.timeline = None

    def fake_build_context(novel_id, **kwargs):
        call_count[0] += 1
        return _FakeBundle("角色A" if call_count[0] == 1 else "角色B")

    class _FakeTimelineBuilder:
        async def build_timeline(self, *a, **kw):
            class _EmptyTimeline:
                total_events = 0
            return _EmptyTimeline()

    mock_db = AsyncMock()

    with patch('app.core.ai_context.context_builder.build_context', side_effect=fake_build_context), \
         patch('app.core.ai_context.timeline_builder.get_timeline_builder', return_value=_FakeTimelineBuilder()), \
         patch('app.core.database.get_standalone_db', return_value=mock_db):
        # 第一次获取
        _, hash1 = await freezer.get_settings(1)

        # 失效
        freezer.invalidate(1)

        # 第二次获取（应重新构建）
        _, hash2 = await freezer.get_settings(1)

    assert hash1 != hash2


@pytest.mark.asyncio
async def test_cache_control_injection_stability(assembler, freezer):
    """
    验证 5 轮交互中 Anthropic cache_control 的位置和内容一致。
    """
    injector = CacheControlInjector()

    with patch('app.core.context_hash_freezer.get_context_hash_freezer', return_value=freezer):
        with patch('app.core.database.get_standalone_db') as mock_get_db:
            mock_db = AsyncMock()
            mock_cursor = AsyncMock()
            mock_cursor.fetchall.return_value = []
            mock_cursor.fetchone.return_value = None
            mock_db.execute.return_value = mock_cursor
            mock_get_db.return_value = mock_db

            cache_controls = []

            for turn in range(1, 6):
                loop_context = {
                    "novel_id": 1,
                    "turn_count": turn,
                    "max_iterations": 5,
                    "tool_calls_made": 0,
                    "active_goal": "测试",
                }

                with patch('app.core.frontend_state_cache.frontend_state_cache.build_frontend_context_block',
                           return_value=""):
                    messages = await assembler.assemble_all(1, [], loop_context, [])

                _, layer2_hash = await freezer.get_settings(1)
                injected_messages, _ = injector.inject(
                    messages, "anthropic", novel_id=1, layer2_hash=layer2_hash
                )

                # 提取层 2 的 cache_control
                layer2_content = injected_messages[1]["content"]
                if isinstance(layer2_content, list):
                    last_block = layer2_content[-1]
                    cache_controls.append(last_block.get("cache_control"))

    # 5 轮的 cache_control 应完全一致
    for i in range(1, 5):
        assert cache_controls[i] == cache_controls[0]
        assert cache_controls[i] == {"type": "ephemeral"}


@pytest.mark.asyncio
async def test_db_query_count_in_five_rounds(assembler, freezer):
    """
    验证 5 轮连续调用中，ContextHashFreezer 的底层 DB 查询应只执行 1 次。

    通过 spy _build_settings_text 计数（实现不调用 assemble_context，
    故无法用计划中的 mock assemble_context 方式计数）。
    """
    with patch('app.core.context_hash_freezer.get_context_hash_freezer', return_value=freezer):
        with patch('app.core.database.get_standalone_db') as mock_get_db:
            mock_db = AsyncMock()
            mock_cursor = AsyncMock()
            mock_cursor.fetchall.return_value = []
            mock_cursor.fetchone.return_value = None
            mock_db.execute.return_value = mock_cursor
            mock_get_db.return_value = mock_db

            # Spy on _build_settings_text to count DB query invocations
            original_build = freezer._build_settings_text
            build_call_count = [0]

            async def spy_build(novel_id):
                build_call_count[0] += 1
                return await original_build(novel_id)

            freezer._build_settings_text = spy_build

            for turn in range(1, 6):
                loop_context = {
                    "novel_id": 1,
                    "turn_count": turn,
                    "max_iterations": 5,
                    "tool_calls_made": 0,
                    "active_goal": "测试",
                }

                with patch('app.core.frontend_state_cache.frontend_state_cache.build_frontend_context_block',
                           return_value=""):
                    await assembler.assemble_all(1, [], loop_context, [])

    # _build_settings_text 应只被调用 1 次（由 ContextHashFreezer 缓存保护）
    assert build_call_count[0] == 1


@pytest.mark.asyncio
async def test_bucket_alignment_in_integration(assembler):
    """验证集成环境中历史消息的桶装对齐"""
    history = [
        {"role": "user", "content": "第一轮对话内容"},
        {"role": "assistant", "content": "第一轮回复内容"},
        {"role": "user", "content": "第二轮对话内容"},
    ]

    with patch('app.core.context_hash_freezer.get_context_hash_freezer') as mock_get_fz:
        mock_fz = AsyncMock()
        mock_fz.get_settings.return_value = ("设定", "hash")
        mock_get_fz.return_value = mock_fz

        with patch('app.core.database.get_standalone_db') as mock_get_db:
            mock_db = AsyncMock()
            mock_cursor = AsyncMock()
            mock_cursor.fetchone.return_value = (0, 0, 0)
            mock_db.execute.return_value = mock_cursor
            mock_get_db.return_value = mock_db

            with patch('app.core.frontend_state_cache.frontend_state_cache.build_frontend_context_block',
                       return_value=""):
                messages = await assembler.assemble_all(
                    1, history,
                    {"novel_id": 1, "turn_count": 1, "max_iterations": 5,
                     "tool_calls_made": 0, "active_goal": "测试"},
                    [],
                )

    # 层 3 历史消息总 token 应对齐到 1024 边界
    # 使用与 BucketAligner._estimate_tokens 一致的逐条估算 (len(content) // 2)，
    # 避免 sum(len) // 2 与 sum(len // 2) 在奇数长度内容上的整除偏差
    history_msgs = messages[2:-1]  # 排除层 1, 层 2 system 和层 4 user
    total_tokens = sum(len(m["content"]) // 2 for m in history_msgs)
    assert total_tokens % 1024 == 0, f"历史 token {total_tokens} 未对齐到 1024 边界"


# ============================================================
# I-5: 端到端集成测试 — call_llm → _call_llm_inner 真实链路
# ============================================================

@pytest.mark.asyncio
async def test_anthropic_cache_control_survives_to_payload():
    """
    I-5: 端到端验证 call_llm(skip_auto_injection=True) → _call_llm_inner 链路中
    Anthropic 的 cache_control 是否存活到最终发送的 HTTP payload。

    验证点:
    - payload["system"] 为 content array（list）而非纯字符串
    - 末尾 block 携带 cache_control: {"type": "ephemeral"}
    - payload["messages"] 不含 system 角色（已提取到顶层 system 字段）
    """
    from app.core.llm_helper import call_llm

    # 构造模拟的 PromptLayerAssembler 四层输出
    messages = [
        {"role": "system", "content": "Layer 1: static rules and axioms"},
        {"role": "system", "content": "Layer 2: novel settings and character profiles"},
        {"role": "user", "content": "Write a chapter about the protagonist's awakening."},
    ]

    # Mock HTTP 响应（Anthropic 格式）
    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.json.return_value = {
        "content": [{"type": "text", "text": "Chapter content..."}]
    }
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=mock_response)

    # Mock ContextHashFreezer 返回已知哈希
    mock_freezer = AsyncMock()
    mock_freezer.get_settings.return_value = ("Layer 2 settings", "abcdef1234567890")

    with patch('app.core.llm_helper.get_http_client', return_value=mock_client), \
         patch('app.core.context_hash_freezer.get_context_hash_freezer', return_value=mock_freezer), \
         patch('app.core.llm_helper._record_token_usage', new_callable=AsyncMock), \
         patch('app.api.billing.record_cloud_usage', new_callable=AsyncMock):

        result = await call_llm(
            messages=messages,
            model="claude-3-5-sonnet-20241022",
            provider="anthropic",
            api_key="test_key",
            base_url="https://api.anthropic.com",
            novel_id="1",
            skip_auto_injection=True,
        )

    # 断言响应正确
    assert result == "Chapter content..."

    # 提取发送的 payload
    call_args = mock_client.post.call_args
    payload = call_args.kwargs.get("json")

    # 断言 system 为 content array
    assert "system" in payload, "payload 应包含 system 字段"
    assert isinstance(payload["system"], list), \
        "system 应为 content array 而非纯字符串（C-1 修复点）"

    # 断言末尾 block 携带 cache_control
    last_block = payload["system"][-1]
    assert "cache_control" in last_block, "末尾 system block 应携带 cache_control"
    assert last_block["cache_control"] == {"type": "ephemeral"}, \
        f"cache_control 应为 {{'type': 'ephemeral'}}, 实际: {last_block['cache_control']}"

    # 断言 messages 不含 system 角色（已提取到顶层 system）
    for msg in payload["messages"]:
        assert msg["role"] != "system", "Anthropic messages 不应含 system 角色"


@pytest.mark.asyncio
async def test_openai_prompt_cache_key_in_payload():
    """
    I-5: 端到端验证 call_llm(skip_auto_injection=True) → _call_llm_inner 链路中
    OpenAI 的 prompt_cache_key 是否注入到最终发送的 HTTP payload。

    验证点:
    - payload 中包含 prompt_cache_key
    - prompt_cache_key 格式为 "{novel_id}_{hash前8位}"
    """
    from app.core.llm_helper import call_llm

    messages = [
        {"role": "system", "content": "Layer 1: static rules and axioms"},
        {"role": "system", "content": "Layer 2: novel settings and character profiles"},
        {"role": "user", "content": "Write a chapter about the protagonist's awakening."},
    ]

    # Mock HTTP 响应（OpenAI 格式，不含 usage 以跳过 token tracking）
    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.json.return_value = {
        "choices": [{"message": {"content": "Chapter content..."}}]
    }
    mock_client = AsyncMock()
    mock_client.post = AsyncMock(return_value=mock_response)

    # Mock ContextHashFreezer 返回已知哈希
    mock_freezer = AsyncMock()
    mock_freezer.get_settings.return_value = ("Layer 2 settings", "abcdef1234567890")

    with patch('app.core.llm_helper.get_http_client', return_value=mock_client), \
         patch('app.core.context_hash_freezer.get_context_hash_freezer', return_value=mock_freezer), \
         patch('app.core.llm_helper._record_token_usage', new_callable=AsyncMock), \
         patch('app.api.billing.record_cloud_usage', new_callable=AsyncMock):

        result = await call_llm(
            messages=messages,
            model="gpt-4",
            provider="openai",
            api_key="test_key",
            base_url="https://api.openai.com/v1",
            novel_id="1",
            skip_auto_injection=True,
        )

    assert result == "Chapter content..."

    call_args = mock_client.post.call_args
    payload = call_args.kwargs.get("json")

    # 断言 prompt_cache_key 存在
    assert "prompt_cache_key" in payload, "payload 应包含 prompt_cache_key"

    # 断言格式为 "{novel_id}_{hash前8位}"
    cache_key = payload["prompt_cache_key"]
    assert cache_key.startswith("1_"), \
        f"prompt_cache_key 应以 '1_' 开头, 实际: {cache_key}"
    # hash 前 8 位 = "abcdef12"
    assert "abcdef12" in cache_key, \
        f"prompt_cache_key 应包含 hash 前 8 位 'abcdef12', 实际: {cache_key}"
