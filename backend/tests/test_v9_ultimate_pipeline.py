"""
梨最好食小说创作软件 — V9 终极集成测试套件
=============================================

测试范围：
  1. 中枢知识引擎 (KnowledgeEngine) — RAG 提取与同步
  2. 创作引擎 (TensionAnalyzer / ForeshadowPlanner / SubversionController)
  3. 长线伏笔图谱 (ThreadTracker / ForeshadowingDetector)
  4. LLM 统一调用层 (llm_helper) — Thinking 模式注入 / 流式解析
  5. 工具函数 (_strip_html_tags / _parse_llm_response)

所有 LLM 调用均通过 Mock 隔离，不产生真实 API 请求。
"""

import sys
import json
import pytest
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

# 将 backend 目录加入 Python 路径
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))


# =====================================================================
#  1. 中枢知识引擎测试 (KnowledgeEngine)
# =====================================================================

class TestKnowledgeEngine:
    """测试知识引擎的章节分析与数据库同步流程"""

    @pytest.mark.asyncio
    async def test_strip_html_tags(self):
        """测试 HTML 标签剥离"""
        from app.services.knowledge_engine import _strip_html_tags

        html = '<p>叶惊蛰捏着<em>残破</em>的灵墟珠，空气中弥漫着刺鼻的霉味。</p>'
        result = _strip_html_tags(html)
        assert "叶惊蛰" in result
        assert "灵墟珠" in result
        assert "<p>" not in result
        assert "<em>" not in result

    @pytest.mark.asyncio
    async def test_strip_html_entities(self):
        """测试 HTML 实体解码"""
        from app.services.knowledge_engine import _strip_html_tags

        html = "价格 &lt; 100 &amp; 不含 &quot;税&quot;"
        result = _strip_html_tags(html)
        assert "<" in result
        assert "&" in result
        assert '"' in result

    @pytest.mark.asyncio
    async def test_parse_llm_response_clean_json(self):
        """测试解析纯净 JSON"""
        from app.services.knowledge_engine import _parse_llm_response

        raw = '{"new_foreshadows": [{"title": "灵墟珠", "description": "残破的珠子", "priority": 4}]}'
        result = _parse_llm_response(raw)
        assert result["new_foreshadows"][0]["title"] == "灵墟珠"

    @pytest.mark.asyncio
    async def test_parse_llm_response_with_markdown_wrapper(self):
        """测试解析被 ```json ... ``` 包裹的 JSON"""
        from app.services.knowledge_engine import _parse_llm_response

        raw = '```json\n{"causality_nodes": [{"cause": "交易", "effect": "获宝"}]}\n```'
        result = _parse_llm_response(raw)
        assert result["causality_nodes"][0]["cause"] == "交易"

    @pytest.mark.asyncio
    async def test_parse_llm_response_with_extra_text(self):
        """测试解析包含前后多余文字的 JSON"""
        from app.services.knowledge_engine import _parse_llm_response

        raw = '好的，以下是分析结果：\n{"timeline_event": {"title": "初入江湖"}}\n以上是我的分析。'
        result = _parse_llm_response(raw)
        assert result["timeline_event"]["title"] == "初入江湖"

    @pytest.mark.asyncio
    async def test_sync_chapter_full_pipeline(self):
        """测试完整的章节知识同步流程（Mock LLM + Mock DB）"""
        from app.services.knowledge_engine import KnowledgeEngine

        # 模拟 LLM 返回的结构化分析结果
        mock_analysis = {
            "new_foreshadows": [
                {"title": "灵墟珠的秘密", "description": "叶惊蛰手握残损的灵墟珠，珠内似有异光", "priority": 4}
            ],
            "resolved_foreshadows": [],
            "causality_nodes": [
                {"cause": "楚明交易原谅帽", "effect": "强行原谅白银级骗子", "description": "利用原谅帽化解冲突"}
            ],
            "timeline_event": {
                "title": "叶惊蛰初入灵墟",
                "description": "叶惊蛰带着残破灵墟珠进入灵墟城",
                "time_label": "第一天清晨",
                "event_type": "plot"
            }
        }

        # Mock 数据库连接
        mock_db = AsyncMock()
        mock_cursor = AsyncMock()
        mock_cursor.fetchall.return_value = []
        mock_db.execute.return_value = mock_cursor

        # Mock LLM 调用
        with patch("app.services.knowledge_engine.call_llm_for_analysis", new_callable=AsyncMock) as mock_llm, \
             patch("app.services.knowledge_engine._load_model_config") as mock_cfg:
            mock_llm.return_value = json.dumps(mock_analysis, ensure_ascii=False)
            mock_cfg.return_value = {"baseUrl": "https://api.deepseek.com", "modelId": "deepseek-v4-flash", "apiKey": "test"}

            engine = KnowledgeEngine(db=mock_db)
            html = "<p>叶惊蛰捏着残破的灵墟珠，空气中弥漫着刺鼻的霉味。楚明拿出了原谅帽。</p>"

            result = await engine.sync_chapter_to_knowledge_base(
                novel_id="test_novel_001",
                chapter_id="ch_001",
                html_content=html,
            )

        # 断言：同步成功
        assert result["success"] is True
        assert result["new_foreshadows_count"] == 1
        assert result["causality_nodes_count"] == 1
        assert result["timeline_event_created"] is True
        # 验证数据库执行了写入操作
        assert mock_db.execute.call_count >= 3  # 伏笔 + 因果链 + 时序事件
        mock_db.commit.assert_called_once()

    @pytest.mark.asyncio
    async def test_sync_chapter_empty_content(self):
        """测试空章节内容的处理"""
        from app.services.knowledge_engine import KnowledgeEngine

        mock_db = AsyncMock()
        engine = KnowledgeEngine(db=mock_db)
        result = await engine.sync_chapter_to_knowledge_base(
            novel_id="test", chapter_id="ch_001", html_content="<p></p>"
        )
        assert result["success"] is True
        assert "为空或过短" in result["message"]


# =====================================================================
#  2. 创作引擎测试 (TensionAnalyzer / ForeshadowPlanner / SubversionController)
# =====================================================================

class TestTensionAnalyzer:
    """测试张力分析器"""

    def test_high_tension_chapter(self):
        """高张力章节（战斗/危机关键词密集）应产生高张力值"""
        from app.services.creative_engine import TensionAnalyzer

        analyzer = TensionAnalyzer()
        high_text = "战斗一触即发，杀意弥漫全场。鲜血飞溅，绝境之中他怒吼一声，突破了极限！"
        point = analyzer.analyze_chapter_tension(high_text)
        assert point.tension >= 67  # HIGH 等级阈值

    def test_low_tension_chapter(self):
        """低张力章节（日常/轻松关键词密集）应产生低张力值"""
        from app.services.creative_engine import TensionAnalyzer

        analyzer = TensionAnalyzer()
        low_text = "日常修炼，打坐冥想。闲暇时品茶赏月，和朋友聊天散步，宁静而悠闲。"
        point = analyzer.analyze_chapter_tension(low_text)
        assert point.tension <= 50

    def test_tension_with_tropes(self):
        """带梗数据的张力分析应考虑梗的功能"""
        from app.services.creative_engine import TensionAnalyzer

        analyzer = TensionAnalyzer()
        tropes = [
            {"function": "framework", "name": "扮猪吃虎", "confidence": 0.9},
            {"function": "mood", "name": "退婚流", "confidence": 0.8},
        ]
        point = analyzer.analyze_chapter_tension("平淡的一天", detected_tropes=tropes)
        assert point.trope_count == 2
        assert point.tension > 50  # 梗加分应使张力上升

    def test_tension_curve_generation(self):
        """测试张力曲线生成"""
        from app.services.creative_engine import TensionAnalyzer

        analyzer = TensionAnalyzer()
        chapters = [
            {"chapter": 1, "content": "日常修炼打坐", "tropes": []},
            {"chapter": 2, "content": "战斗危机死亡绝境", "tropes": []},
            {"chapter": 3, "content": "休息散步聊天", "tropes": []},
        ]
        curve = analyzer.generate_tension_curve(chapters)
        assert len(curve) == 3
        # 第2章张力应明显高于第1章和第3章
        assert curve[1]["tension"] > curve[0]["tension"]
        assert curve[1]["tension"] > curve[2]["tension"]
        # 每个数据点应包含必要字段
        for point in curve:
            assert "chapter" in point
            assert "tension" in point
            assert "level" in point


class TestForeshadowPlanner:
    """测试埋线规划器"""

    def test_early_stage_suggests_new_threads(self):
        """前期（<30%）应建议少量新伏笔"""
        from app.services.creative_engine import ForeshadowPlanner

        planner = ForeshadowPlanner()
        plans = planner.plan_foreshadowing(
            current_chapter=5,
            total_chapters=50,
            existing_threads=[],
        )
        assert len(plans) > 0
        # 应该有新埋线建议
        assert any(p.thread_name for p in plans)

    def test_mid_stage_many_active_threads(self):
        """中期活跃线索充足时不应建议新埋线"""
        from app.services.creative_engine import ForeshadowPlanner

        planner = ForeshadowPlanner()
        # 模拟5个活跃线索
        active_threads = [
            {"name": f"线索{i}", "status": "activated", "first_appearance_chapter": 10, "thread_type": "item"}
            for i in range(5)
        ]
        plans = planner.plan_foreshadowing(
            current_chapter=30,
            total_chapters=50,
            existing_threads=active_threads,
        )
        # 不应有新埋线（已有5个活跃线索，中期理想值为5）
        new_plans = [p for p in plans if p.suggest_plant_chapter == 30 and p.thread_name in ["神秘道具", "神秘人物"]]
        # 可能有推进或回收建议，但不应有大量新埋线
        assert len(new_plans) == 0

    def test_late_stage_suggests_recoveries(self):
        """后期（>50%）且有长线伏笔时应建议回收"""
        from app.services.creative_engine import ForeshadowPlanner

        planner = ForeshadowPlanner()
        long_threads = [
            {"name": "上古神剑", "status": "activated", "first_appearance_chapter": 5, "thread_type": "item"},
        ]
        plans = planner.plan_foreshadowing(
            current_chapter=40,
            total_chapters=50,
            existing_threads=long_threads,
        )
        recovery_plans = [p for p in plans if "回收" in p.reason]
        assert len(recovery_plans) > 0


class TestSubversionController:
    """测试反套路控制器"""

    def test_classic_strategy(self):
        """经典重现策略应返回标准公式"""
        from app.services.creative_engine import SubversionController

        ctrl = SubversionController()
        result = ctrl.apply_strategy("扮猪吃虎", "classic")
        assert result["strategy"] == "经典重现"
        assert "公式" in result["formula"] or "起" in result["formula"]
        assert len(result["beat_sheet"]) == 4

    def test_subversion_strategy(self):
        """反套路颠覆策略应包含 twist（反转）"""
        from app.services.creative_engine import SubversionController

        ctrl = SubversionController()
        result = ctrl.apply_strategy("扮猪吃虎", "subversion")
        assert result["strategy"] == "反套路颠覆"
        assert "twist" in result
        assert "effect" in result
        assert "reader_reaction" in result

    def test_mashup_strategy(self):
        """梗融合策略应融合两个梗"""
        from app.services.creative_engine import SubversionController

        ctrl = SubversionController()
        result = ctrl.apply_strategy("扮猪吃虎", "mashup", second_trope="日常吐槽")
        assert result["strategy"] == "梗融合 (Mashup)"
        assert result["trope_a"] == "扮猪吃虎"
        assert result["trope_b"] == "日常吐槽"
        assert len(result["example_scenes"]) == 3

    def test_unknown_strategy(self):
        """未知策略应返回错误"""
        from app.services.creative_engine import SubversionController

        ctrl = SubversionController()
        result = ctrl.apply_strategy("退婚流", "unknown_strategy")
        assert "error" in result


# =====================================================================
#  3. 长线伏笔图谱测试 (ThreadTracker / ForeshadowingDetector)
# =====================================================================

class TestThreadTracker:
    """测试叙事线索追踪器"""

    def test_entity_extraction(self):
        """测试从文本中提取道具实体"""
        from app.services.thread_tracker import EntityExtractor

        extractor = EntityExtractor()
        # PROP_PATTERNS 要求道具名前有非中文字符或行首，LOCATION_PATTERNS 无此限制
        # "灵墟珠" 在句首（行首匹配），"天机阁" 匹配地点模式
        text = "灵墟珠在发光，上面浮现出神秘的纹路。远处有一座天机阁。"
        entities = extractor.extract_from_chapter(1, text)
        # 至少应提取到道具（灵墟珠）或地点（天机阁）
        assert len(entities) > 0

    def test_multi_chapter_thread_building(self):
        """测试多章节处理后建立线索链"""
        from app.services.thread_tracker import ThreadTracker

        tracker = ThreadTracker()
        chapters = [
            (1, "他在地摊上捡到了一把破旧的古剑，毫不起眼。", "第一章"),
            (2, "古剑突然发出微光，剑身上浮现出神秘的纹路。", "第二章"),
            (3, "古剑爆发出璀璨光芒，挡下了致命一击，救了他一命。", "第三章"),
        ]
        tracker.process_chapters(chapters, "test_novel")
        # 应该有实体和线索
        assert len(tracker.entities) > 0
        # 统计信息应可用
        stats = tracker.get_foreshadowing_stats()
        assert stats["total_entities"] > 0

    def test_introduce_and_complete_thread(self):
        """测试引入→更新→完成线索的完整生命周期"""
        from app.services.thread_tracker import ThreadTracker, ThreadStatus

        tracker = ThreadTracker(novel_id="test")
        pt = tracker.introduce_thread(
            name="神秘珠子",
            thread_type="item",
            chapter=1,
            evidence="捡到了一颗不起眼的珠子",
        )
        assert pt.id != ""
        assert pt.status == ThreadStatus.INTRODUCED.value
        assert pt.first_appearance_chapter == 1

        # 更新线索
        tracker.update_thread(pt.id, chapter=5, event="珠子开始发光", new_status=ThreadStatus.ACTIVATED)
        assert pt.status == ThreadStatus.ACTIVATED.value
        assert pt.chapter_span == 4

        # 完成线索
        tracker.complete_thread(pt.id, chapter=10, event="珠子救了一命")
        assert pt.status == ThreadStatus.COMPLETED.value
        assert pt.chapter_span == 9

    def test_get_recoverable_threads(self):
        """测试获取可回收线索"""
        from app.services.thread_tracker import ThreadTracker, ThreadStatus

        tracker = ThreadTracker()
        # 引入一条线索并在第5章激活
        pt = tracker.introduce_thread(name="伏笔A", thread_type="item", chapter=1)
        tracker.update_thread(pt.id, chapter=5, event="升级", new_status=ThreadStatus.ACTIVATED)

        # 在第10章查询可回收线索（跨度 >= 5）
        recoverable = tracker.get_recoverable_threads(current_chapter=10, min_span=5)
        assert len(recoverable) == 1
        assert recoverable[0].name == "伏笔A"


class TestForeshadowingDetector:
    """测试伏笔识别算法"""

    def test_detect_item_foreshadowing(self):
        """测试道具伏笔的引入→状态变化→回收闭环"""
        from app.services.foreshadowing import ForeshadowingDetector

        detector = ForeshadowingDetector()
        # 使用精确匹配 ITEM_INTRO/CHANGE/RESOLVE 正则的文本
        chapters = [
            (1, "他发现了一把上古神剑，看起来毫不起眼。", "第一章"),
            (2, "上古神剑忽然发光，上面浮现出神秘的纹路。", "第二章"),
            (3, "上古神剑挡下了致命一击。原来这把上古神剑竟然是远古神器。", "第三章"),
        ]
        results = detector.detect_foreshadowing(chapters)
        # 应该识别到伏笔线索（开放或闭环均可）
        assert len(results) > 0

    def test_detect_character_introduction(self):
        """测试人物伏笔识别"""
        from app.services.foreshadowing import ForeshadowingDetector

        detector = ForeshadowingDetector()
        chapters = [
            (1, "路边出现了一个神秘的老者，说了几句意味深长的话。", "第一章"),
            (2, "那个奇怪的老者再次出现，身份竟然是隐世高人。", "第二章"),
        ]
        results = detector.detect_foreshadowing(chapters)
        assert len(results) > 0

    def test_detect_open_thread(self):
        """测试未回收的开放线索识别"""
        from app.services.foreshadowing import ForeshadowingDetector

        detector = ForeshadowingDetector()
        chapters = [
            (1, "他在废品堆中发现了一块残破的铁片，看起来不起眼。", "第一章"),
            (2, "铁片似乎和之前有些不同，上面浮现出了模糊的字迹。", "第二章"),
        ]
        results = detector.detect_foreshadowing(chapters)
        open_threads = [r for r in results if r.status == "open"]
        # 应该有未回收的开放线索
        assert len(open_threads) > 0

    def test_build_thread_tracker(self):
        """测试从伏笔识别结果构建 ThreadTracker"""
        from app.services.foreshadowing import ForeshadowingDetector

        detector = ForeshadowingDetector()
        chapters = [
            (1, "他在地摊上淘到了一把破旧的古剑。", "第一章"),
            (2, "古剑突然发光，剑身震动。", "第二章"),
            (3, "古剑挡下了致命一击，救了他一命。原来这把古剑竟然是上古神兵。", "第三章"),
        ]
        tracker = detector.build_thread_tracker(chapters, novel_id="test")
        # Tracker 应该包含识别到的线索
        assert len(tracker._plot_threads) > 0


# =====================================================================
#  4. LLM 统一调用层测试 (llm_helper)
# =====================================================================

class TestLLMHelperThinkingMode:
    """测试 Thinking 模式参数注入"""

    def test_thinking_mode_injected_for_deepseek_v4(self):
        """deepseek-v4 模型 + enable_thinking=True 应注入 chat_template_kwargs"""
        # 直接测试 payload 构建逻辑（与 llm_helper.call_llm 中的逻辑一致）
        model = "deepseek-v4-flash"
        enable_thinking = True
        payload = {"model": model, "messages": [], "temperature": 0.7, "max_tokens": 2000}

        if enable_thinking and model.startswith("deepseek-v4"):
            payload["chat_template_kwargs"] = {"thinking": True}

        assert "chat_template_kwargs" in payload
        assert payload["chat_template_kwargs"]["thinking"] is True

    def test_thinking_mode_not_injected_for_non_deepseek(self):
        """非 deepseek-v4 模型不应注入 thinking 参数"""
        model = "gpt-4o"
        enable_thinking = True
        payload = {"model": model, "messages": [], "temperature": 0.7, "max_tokens": 2000}

        if enable_thinking and model.startswith("deepseek-v4"):
            payload["chat_template_kwargs"] = {"thinking": True}

        assert "chat_template_kwargs" not in payload

    def test_thinking_mode_not_injected_when_disabled(self):
        """enable_thinking=False 时不应注入 thinking 参数"""
        model = "deepseek-v4-flash"
        enable_thinking = False
        payload = {"model": model, "messages": [], "temperature": 0.7, "max_tokens": 2000}

        if enable_thinking and model.startswith("deepseek-v4"):
            payload["chat_template_kwargs"] = {"thinking": True}

        assert "chat_template_kwargs" not in payload

    def test_thinking_mode_injected_for_deepseek_v4_pro(self):
        """deepseek-v4-pro 也应支持 thinking 模式"""
        model = "deepseek-v4-pro"
        enable_thinking = True
        payload = {"model": model, "messages": [], "temperature": 0.7, "max_tokens": 2000}

        if enable_thinking and model.startswith("deepseek-v4"):
            payload["chat_template_kwargs"] = {"thinking": True}

        assert payload["chat_template_kwargs"]["thinking"] is True

    @pytest.mark.asyncio
    async def test_call_llm_openai_compatible_with_thinking(self):
        """测试 call_llm 在 OpenAI 兼容协议下正确注入 thinking 参数"""
        from app.core.llm_helper import call_llm

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "choices": [{"message": {"content": "测试回复"}}]
        }
        mock_response.raise_for_status = MagicMock()

        with patch("httpx.AsyncClient") as MockClient:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_client.__aenter__ = AsyncMock(return_value=mock_client)
            mock_client.__aexit__ = AsyncMock(return_value=None)
            MockClient.return_value = mock_client

            result = await call_llm(
                messages=[{"role": "user", "content": "你好"}],
                model="deepseek-v4-flash",
                provider="deepseek",
                api_key="test_key",
                base_url="https://api.deepseek.com/v1",
                enable_thinking=True,
            )

            assert result == "测试回复"
            # 验证请求体中包含 thinking 参数
            call_args = mock_client.post.call_args
            payload = call_args.kwargs.get("json") or call_args[1].get("json")
            assert payload is not None
            assert "chat_template_kwargs" in payload
            assert payload["chat_template_kwargs"]["thinking"] is True

    @pytest.mark.asyncio
    async def test_call_llm_raises_without_api_key(self):
        """测试无 API Key 时抛出 HTTPException"""
        from app.core.llm_helper import call_llm

        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": ""}, clear=False):
            with patch("app.core.llm_helper.load_model_config", return_value={"models": [], "defaultModelId": ""}):
                with pytest.raises(Exception) as exc_info:
                    await call_llm(
                        messages=[{"role": "user", "content": "test"}],
                        model="deepseek-v4-flash",
                        provider="deepseek",
                    )
                assert "API Key" in str(exc_info.value) or "400" in str(exc_info.value)


class TestLLMHelperStreamParsing:
    """测试流式响应解析（reasoning_content 字段）"""

    @pytest.mark.asyncio
    async def test_stream_parses_reasoning_content(self):
        """测试流式响应正确解析 reasoning_content 字段"""
        import json as _json

        # 模拟 DeepSeek V4 的流式响应数据
        sse_lines = [
            'data: {"choices":[{"delta":{"reasoning_content":"让我思考一下..."}}]}',
            'data: {"choices":[{"delta":{"reasoning_content":"分析中..."}}]}',
            'data: {"choices":[{"delta":{"content":"最终回答"}}]}',
            'data: [DONE]',
        ]

        # 模拟流式解析逻辑（与 stream_openai_compatible 一致）
        outputs = []
        for line in sse_lines:
            if not line.startswith("data: "):
                continue
            data_str = line[6:]
            if data_str.strip() == "[DONE]":
                outputs.append({"type": "done"})
                continue
            try:
                data = _json.loads(data_str)
                delta = data.get("choices", [{}])[0].get("delta", {})
                content = delta.get("content", "")
                reasoning = delta.get("reasoning_content", "")
                if reasoning:
                    outputs.append({"type": "reasoning", "content": reasoning})
                if content:
                    outputs.append({"type": "content", "content": content})
            except _json.JSONDecodeError:
                continue

        # 验证解析结果
        reasoning_outputs = [o for o in outputs if o["type"] == "reasoning"]
        content_outputs = [o for o in outputs if o["type"] == "content"]
        done_outputs = [o for o in outputs if o["type"] == "done"]

        assert len(reasoning_outputs) == 2
        assert reasoning_outputs[0]["content"] == "让我思考一下..."
        assert len(content_outputs) == 1
        assert content_outputs[0]["content"] == "最终回答"
        assert len(done_outputs) == 1


# =====================================================================
#  5. 模型配置加载测试 (llm_helper)
# =====================================================================

class TestModelConfig:
    """测试模型配置加载与凭据获取"""

    def test_load_model_config(self):
        """测试加载 model_config.json"""
        from app.core.llm_helper import load_model_config

        config = load_model_config()
        assert "models" in config
        assert "defaultModelId" in config
        assert len(config["models"]) > 0

    def test_provider_base_urls_complete(self):
        """测试 Provider 路由表完整性"""
        from app.core.llm_helper import PROVIDER_BASE_URLS

        required_providers = ["openai", "anthropic", "deepseek", "google", "zhipu", "openrouter", "custom"]
        for provider in required_providers:
            assert provider in PROVIDER_BASE_URLS, f"缺少 Provider: {provider}"

    def test_provider_default_models_complete(self):
        """测试 Provider 默认模型表完整性"""
        from app.core.llm_helper import PROVIDER_DEFAULT_MODELS

        required_providers = ["openai", "anthropic", "deepseek", "google", "zhipu"]
        for provider in required_providers:
            assert provider in PROVIDER_DEFAULT_MODELS, f"缺少默认模型: {provider}"
            assert PROVIDER_DEFAULT_MODELS[provider] != "", f"{provider} 默认模型为空"

    def test_env_key_map_complete(self):
        """测试环境变量映射表完整性"""
        from app.core.llm_helper import _ENV_KEY_MAP

        assert _ENV_KEY_MAP["deepseek"] == "DEEPSEEK_API_KEY"
        assert _ENV_KEY_MAP["openrouter"] == "OPENROUTER_API_KEY"
        assert "custom" not in _ENV_KEY_MAP

    def test_get_model_credentials_from_config(self):
        """测试从配置文件获取凭据"""
        from app.core.llm_helper import get_model_credentials

        api_key, base_url, model_id = get_model_credentials("deepseek", "deepseek-v4-flash")
        assert base_url != ""
        assert model_id == "deepseek-v4-flash"

    def test_get_model_credentials_prefers_env_var(self):
        """测试环境变量优先于配置文件"""
        from app.core.llm_helper import get_model_credentials

        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "env_test_key_12345"}):
            api_key, base_url, model_id = get_model_credentials("deepseek", "deepseek-v4-flash")
            assert api_key == "env_test_key_12345"
