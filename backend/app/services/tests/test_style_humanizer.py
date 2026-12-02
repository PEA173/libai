"""
Tests for StyleDrivenHumanizer: style anchor extraction from prose text.
"""
import sys
import pytest
from pathlib import Path
from unittest.mock import MagicMock, patch, AsyncMock

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.core.humanizer import StyleDrivenHumanizer


class TestStyleAnchorExtraction:
    """Test suite for StyleDrivenHumanizer.extract_style_anchors"""

    def _make_humanizer(self, narrative_terms=None):
        mock_llm = MagicMock()
        mock_nt = MagicMock()
        if narrative_terms is not None:
            mock_nt.get_terms_by_novel = MagicMock(return_value=narrative_terms)
        return StyleDrivenHumanizer(llm_helper=mock_llm, narrative_terms_service=mock_nt)

    def test_extract_avg_sentence_len(self):
        text = "他走了。她也走了。他们都走了。"
        h = self._make_humanizer()
        anchors = h.extract_style_anchors(text, novel_id="1")
        assert "avg_sentence_len" in anchors
        # "他走了"=3, "她也走了"=4, "他们都走了"=5 => avg=4
        assert anchors["avg_sentence_len"] == pytest.approx(4.0, abs=0.1)

    def test_extract_punctuation_ratio(self):
        text = "他走了，然后她也走了。他们都走了。"
        h = self._make_humanizer()
        anchors = h.extract_style_anchors(text, novel_id="1")
        assert "comma_period_ratio" in anchors
        # 1 comma, 2 periods => ratio = 0.5
        assert anchors["comma_period_ratio"] == pytest.approx(0.5, abs=0.01)

    def test_detect_xianxia_style(self):
        text = "他拂袖而去，仰望苍穹。这一切皆是造化弄人，他凛然不惧。"
        h = self._make_humanizer()
        anchors = h.extract_style_anchors(text, novel_id="1")
        assert anchors.get("detected_style") == "仙侠/东方玄幻"

    def test_detect_scifi_style(self):
        text = "量子计算机在阶级分化的社会中运行，脑机接口被赛博公司垄断。"
        h = self._make_humanizer()
        anchors = h.extract_style_anchors(text, novel_id="1")
        assert anchors.get("detected_style") == "硬核科幻/社会派克苏鲁"

    def test_detect_baihua_style(self):
        text = "那天下午，阳光很好，我们在公园里散步。"
        h = self._make_humanizer()
        anchors = h.extract_style_anchors(text, novel_id="1")
        assert anchors.get("detected_style") == "白话纪实"

    def test_extract_custom_terms(self):
        term1 = MagicMock()
        term1.name = "灵根"
        term2 = MagicMock()
        term2.name = "筑基"
        h = self._make_humanizer(narrative_terms=[term1, term2])
        anchors = h.extract_style_anchors("他有灵根。", novel_id="1")
        assert "protected_terms" in anchors
        assert "灵根" in anchors["protected_terms"]
        assert "筑基" in anchors["protected_terms"]

    def test_empty_text_anchors(self):
        h = self._make_humanizer(narrative_terms=[])
        anchors = h.extract_style_anchors("", novel_id="1")
        assert anchors["avg_sentence_len"] == 0
        assert anchors["comma_period_ratio"] == 0
        assert anchors["detected_style"] == "白话纪实"
        assert anchors["protected_terms"] == []


class TestStyleRetentionRewrite:
    """Test suite for StyleDrivenHumanizer.humanize_with_style_retention"""

    def _make_humanizer(self, narrative_terms=None, llm_response="重写后的文本"):
        mock_llm = AsyncMock()
        mock_llm.call_llm = AsyncMock(return_value=llm_response)
        mock_nt = MagicMock()
        if narrative_terms is not None:
            mock_nt.get_terms_by_novel = MagicMock(return_value=narrative_terms)
        return StyleDrivenHumanizer(llm_helper=mock_llm, narrative_terms_service=mock_nt)

    @pytest.mark.asyncio
    @patch("app.core.humanizer.detect_24_ai_patterns")
    async def test_no_ai_patterns_returns_original(self, mock_detect):
        mock_detect.return_value = []
        h = self._make_humanizer()
        result = await h.humanize_with_style_retention("原文内容", novel_id="1")
        assert result["humanized_text"] == "原文内容"
        assert result["changed"] is False
        assert result["patterns_found"] == []
        h.llm_helper.call_llm.assert_not_called()

    @pytest.mark.asyncio
    @patch("app.core.humanizer.detect_24_ai_patterns")
    async def test_rewrite_calls_llm_with_anchors(self, mock_detect):
        mock_detect.return_value = [
            {"pattern_class": "AI_EXPLAIN", "slop_text": "这意味着...", "reason": "AI解释腔"}
        ]
        h = self._make_humanizer(llm_response="修正后的文本")
        term = MagicMock()
        term.name = "灵根"
        h.narrative_terms_service.get_terms_by_novel = MagicMock(return_value=[term])

        result = await h.humanize_with_style_retention(
            "这意味着某种变化。", novel_id="1", surrounding_text="他有灵根。"
        )

        assert result["changed"] is True
        assert result["humanized_text"] == "修正后的文本"
        assert len(result["patterns_found"]) == 1
        h.llm_helper.call_llm.assert_called_once()

    @pytest.mark.asyncio
    @patch("app.core.humanizer.detect_24_ai_patterns")
    async def test_llm_temperature_is_low(self, mock_detect):
        mock_detect.return_value = [
            {"pattern_class": "AI_EXPLAIN", "slop_text": "test", "reason": "test"}
        ]
        h = self._make_humanizer()
        await h.humanize_with_style_retention("test", novel_id="1")

        call_kwargs = h.llm_helper.call_llm.call_args
        assert call_kwargs.kwargs.get("temperature") == 0.45
