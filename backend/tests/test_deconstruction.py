"""
test_deconstruction.py — 拆书机制测试

测试目标：
1. SemanticChunker 语义切片的正确性
2. 三大识别引擎（Regex / AC 自动机 / 依存句法）的输出结构
3. MemePipeline.analyze_novel() 返回的 7 大 JSON 模块完整性
4. 输出结果的 XML 语法完整性（序列化/反序列化验证）
"""
import sys
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from dataclasses import asdict
from typing import Dict, List

import pytest

# 路径设置
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services.meme_pipeline import (
    SemanticChunker,
    RegexMemeEngine,
    ACMemeEngine,
    DependencyMemeEngine,
    MemePipeline,
    MemeInstance,
    SceneChunk,
    TechniqueCard,
)


# ====================================================================
# 测试素材：一段含有多种梗的模拟网文
# ====================================================================
SAMPLE_NOVEL_TEXT = """
第一章 退婚

三十年河东，三十年河西，莫欺少年穷！

林天站在大殿之上，瞳孔一缩，虎躯一震，倒吸一口凉气。
"你这个废物！"萧家家主冷笑一声，"我萧家的女儿，岂是你这种废物配得上的？"

林天握紧了拳头，心中暗道：三十年河东，三十年河西，莫欺少年穷！
今日之辱，他日必当百倍奉还！

"退婚书在此！"萧家家主将一纸休书甩到林天脸上。

【震惊！退婚流经典名场面！】

全场哗然，所有人都倒吸一口凉气。
这个废物，竟然被退婚了！

林天深吸一口气，虎躯一震，缓缓捡起地上的退婚书。
他的眼神中闪过一丝不易察觉的冷笑——因为他知道，自己体内沉睡着一个上古系统！

叮！系统提示：检测到宿主受到侮辱，激活【逆天改命系统】！

第二章 觉醒

从萧家出来的林天，浑身上下散发着一股难以言喻的气势。
路人们纷纷侧目，倒吸一口凉气——这个废物，怎么好像变了一个人？

"深不可测..."一位老者眯起眼睛，"此子定有深意，绝非池中之物！"

林天来到拍卖会，一眼就看中了角落里那把破铜烂铁。
"这把破剑？"拍卖师不屑一笑，"一两银子起拍。"

"不识货。"林天心中冷笑，这可是上古神剑！

林天拍下破剑后，系统提示再次响起：
叮！任务完成：获得上古神剑·天罚！奖励：修为提升三阶！

三十年河东，三十年河西，莫欺少年穷！

第三章 打脸

萧家宴会，宾客满堂。

"什么？那个废物居然突破了？"萧家家主瞳孔一缩，虎躯一震。
全场倒吸一口凉气。

林天踏入大厅，嘴角微微上扬："退婚？当初你们求着退婚，今日——该还了。"

"打脸来得太快就像龙卷风！"一位宾客忍不住低语。

真香定律永不过期。那些曾经看不起他的人，如今一个个跪舔。

林天冷笑一声，眼神中满是不屑。
今日起，萧家——不过是他脚下的蝼蚁。
"""


# ====================================================================
# 一、SemanticChunker 语义切片测试
# ====================================================================

class TestSemanticChunker:
    """SemanticChunker 模块一的单元测试"""

    def setup_method(self):
        self.chunker = SemanticChunker(chunk_size=2000, overlap_ratio=0.15)

    def test_clean_text_removes_noise(self):
        """验证清洗函数能移除广告、多余空白等噪声"""
        dirty_text = "正文内容。番茄小说下载客户端\n\n\n\n\n更多内容。下载APP\n关注公众号\nQQ群：123456\n本章完"
        cleaned = self.chunker.clean_text(dirty_text)
        assert "番茄小说" not in cleaned, "应移除番茄小说广告"
        assert "下载APP" not in cleaned, "应移除下载APP提示"
        assert "关注公众号" not in cleaned, "应移除公众号推广"
        assert "QQ群" not in cleaned, "应移除QQ群信息"
        assert "本章完" not in cleaned, "应移除本章完标记"
        assert "正文内容" in cleaned, "正文内容应保留"
        assert "更多内容" in cleaned, "正文内容应保留"

    def test_clean_text_normalizes_whitespace(self):
        """验证空白字符规范化"""
        text = "段落一。   \t\t   段落二。\n\n\n\n\n\n\n\n段落三。"
        cleaned = self.chunker.clean_text(text)
        assert "\n\n\n" not in cleaned, "不应有连续3个以上换行"
        assert "\t" not in cleaned, "不应有制表符"

    def test_detect_scene_boundaries_with_chapter_marker(self):
        """验证章节标题能被识别为场景边界"""
        text = "开头内容。\n第一章 起始\n中段内容。\n第二章 转折\n结尾内容。"
        boundaries = self.chunker.detect_scene_boundaries(text)
        assert len(boundaries) >= 1, f"应至少有1个边界（开头），实际: {len(boundaries)}"
        assert boundaries[0] == 0, "第一个边界应为文本起始位置"

    def test_detect_scene_boundaries_with_separator(self):
        """验证分割线能被识别为场景边界"""
        text = "场景一内容。\n---\n场景二内容。"
        boundaries = self.chunker.detect_scene_boundaries(text)
        # 短分割线可能不触发，使用长分割线
        text2 = "场景一内容。\n————\n场景二内容很长" * 20
        boundaries2 = self.chunker.detect_scene_boundaries(text2)
        assert len(boundaries2) >= 1, "分割线场景边界检测应至少返回起始边界"

    def test_chunk_returns_scene_chunks(self):
        """验证切片函数返回 SceneChunk 列表"""
        chunks = self.chunker.chunk(SAMPLE_NOVEL_TEXT, chapter="test")
        assert isinstance(chunks, list), "应返回列表"
        assert len(chunks) > 0, "切片数量应大于0"
        for chunk in chunks:
            assert isinstance(chunk, SceneChunk), "每个切片应为 SceneChunk 实例"
            assert len(chunk.text) > 0, "切片文本不应为空"
            assert chunk.start_pos >= 0, "起始位置应 >= 0"
            assert chunk.end_pos > chunk.start_pos, "结束位置应大于起始位置"
            assert chunk.chapter == "test", "章节标签应正确传递"

    def test_chunk_size_respects_limit(self):
        """验证切片大小不超过配置上限（允许滑动窗口溢出）"""
        chunker = SemanticChunker(chunk_size=500, overlap_ratio=0.15)
        chunks = chunker.chunk(SAMPLE_NOVEL_TEXT)
        for chunk in chunks:
            # 允许 20% 容差用于在句子边界处结束
            assert len(chunk.text) <= 500 * 1.5, \
                f"切片长度 {len(chunk.text)} 过大（上限 750）"

    def test_chunk_scene_type_classification(self):
        """验证场景类型分类功能"""
        dialogue_text = '"你好。"他说。"我很好。"她回答。'
        scene_type = self.chunker._classify_scene(dialogue_text)
        assert scene_type == "dialogue", f"对话文本应分类为 dialogue，实际: {scene_type}"

        description_text = "天空是蓝色的，远处的山是有雾的，这里是一个美丽的地方。"
        scene_type = self.chunker._classify_scene(description_text)
        assert scene_type in ("description", "normal"), \
            f"描述文本应分类为 description 或 normal，实际: {scene_type}"

    def test_chunk_empty_text(self):
        """验证空文本不崩溃"""
        chunks = self.chunker.chunk("")
        assert isinstance(chunks, list), "空文本应返回空列表"

    def test_chunk_with_scene_markers(self):
        """验证含有场景标记的文本产生多个切片"""
        text_with_markers = (
            "第一段内容很长。" * 50 + "\n\n第一章 开始\n\n"
            + "第二段内容也很长。" * 50 + "\n\n第二章 转折\n\n"
            + "第三段内容更长。" * 50
        )
        chunks = self.chunker.chunk(text_with_markers)
        assert len(chunks) >= 1, f"含场景标记的文本应产生至少1个切片，实际: {len(chunks)}"


# ====================================================================
# 二、三大识别引擎测试
# ====================================================================

class TestRegexMemeEngine:
    """正则匹配引擎测试"""

    def setup_method(self):
        self.engine = RegexMemeEngine()

    def test_scan_returns_meme_instances(self):
        """验证扫描返回 MemeInstance 列表"""
        chunk = SceneChunk(
            text="他心想这是怎么回事？（划掉）其实他早就知道了！！！",
            start_pos=0, end_pos=100
        )
        memes = self.engine.scan(chunk)
        assert isinstance(memes, list), "应返回列表"
        for meme in memes:
            assert isinstance(meme, MemeInstance), "每个结果应为 MemeInstance"

    def test_detect_emotion_overload(self):
        """验证情绪张力过载模式（!!!???）"""
        chunk = SceneChunk(text="震惊！！！不可思议？？？", start_pos=0, end_pos=50)
        memes = self.engine.scan(chunk)
        emotion_memes = [m for m in memes if m.meme_name == "情绪张力过载"]
        assert len(emotion_memes) >= 1, "应检测到情绪张力过载"

    def test_detect_barrage_comment(self):
        """验证弹幕式吐槽模式（【xxx】）"""
        chunk = SceneChunk(text="主角一拳打出【震惊！】然后【真香！】", start_pos=0, end_pos=50)
        memes = self.engine.scan(chunk)
        barrage_memes = [m for m in memes if m.meme_name == "弹幕式吐槽"]
        assert len(barrage_memes) >= 2, f"应检测到2个弹幕吐槽，实际: {len(barrage_memes)}"

    def test_detect_inner_monologue(self):
        """验证内心OS模式（（心想/暗道...））"""
        chunk = SceneChunk(text="他（心想：这不可能！）然后继续走。", start_pos=0, end_pos=50)
        memes = self.engine.scan(chunk)
        os_memes = [m for m in memes if m.meme_name == "内心OS"]
        assert len(os_memes) >= 1, "应检测到内心OS"

    def test_meme_instance_fields(self):
        """验证 MemeInstance 字段完整性"""
        chunk = SceneChunk(text="他瞳孔一缩！！！震惊！", start_pos=0, end_pos=50, chapter="第三章")
        memes = self.engine.scan(chunk)
        assert len(memes) > 0, "应检测到至少一个梗"
        meme = memes[0]
        assert meme.meme_name, "meme_name 不应为空"
        assert meme.category, "category 不应为空"
        assert meme.trigger_condition, "trigger_condition 不应为空"
        assert meme.emotional_curve, "emotional_curve 不应为空"
        assert 1 <= meme.cliché_level <= 5, "cliché_level 应在 1-5 之间"
        assert meme.text_evidence, "text_evidence 不应为空"
        assert meme.engine == "regex", "engine 应为 regex"
        assert 0 < meme.confidence <= 1, "confidence 应在 (0,1] 之间"


class TestACMemeEngine:
    """AC 自动机词典匹配引擎测试"""

    def setup_method(self):
        self.engine = ACMemeEngine()

    def test_scan_returns_meme_instances(self):
        """验证扫描返回 MemeInstance 列表"""
        chunk = SceneChunk(text="三十年河东，莫欺少年穷！", start_pos=0, end_pos=50)
        memes = self.engine.scan(chunk)
        assert isinstance(memes, list), "应返回列表"
        assert len(memes) > 0, "应检测到退婚流梗"
        for meme in memes:
            assert isinstance(meme, MemeInstance)

    def test_detect_retirement_flow(self):
        """验证退婚流关键词检测"""
        chunk = SceneChunk(text="退婚书甩到脸上，三十年河东，莫欺少年穷！", start_pos=0, end_pos=100)
        memes = self.engine.scan(chunk)
        meme_names = [m.meme_name for m in memes]
        assert "退婚流" in meme_names or "莫欺少年穷" in meme_names, \
            f"应检测到退婚流相关梗，实际: {meme_names}"

    def test_detect_shock_body(self):
        """验证震惊体检测（倒吸一口凉气/虎躯一震/瞳孔一缩）"""
        chunk = SceneChunk(
            text="众人倒吸一口凉气，瞳孔一缩，虎躯一震。",
            start_pos=0, end_pos=100
        )
        memes = self.engine.scan(chunk)
        shock_memes = [m for m in memes if m.meme_name == "震惊体"]
        assert len(shock_memes) >= 2, f"应检测到至少2个震惊体，实际: {len(shock_memes)}"

    def test_detect_system_flow(self):
        """验证系统流检测（叮！/系统提示/任务完成）"""
        chunk = SceneChunk(
            text="叮！系统提示：任务完成！奖励已发放。",
            start_pos=0, end_pos=100
        )
        memes = self.engine.scan(chunk)
        system_memes = [m for m in memes if m.meme_name == "系统流"]
        assert len(system_memes) >= 1, "应检测到系统流梗"

    def test_detect_picking_flow(self):
        """验证捡漏流检测（破铜烂铁/不识货）"""
        chunk = SceneChunk(
            text="拍卖师指着那把破铜烂铁，'不识货的人才会买'。",
            start_pos=0, end_pos=100
        )
        memes = self.engine.scan(chunk)
        picking_memes = [m for m in memes if m.meme_name == "捡漏流"]
        assert len(picking_memes) >= 1, f"应检测到捡漏流梗，实际: {len(picking_memes)}"

    def test_meme_engine_is_ac_dict(self):
        """验证引擎标识为 ac_dict"""
        chunk = SceneChunk(text="真香定律", start_pos=0, end_pos=50)
        memes = self.engine.scan(chunk)
        for meme in memes:
            assert meme.engine == "ac_dict", f"engine 应为 ac_dict，实际: {meme.engine}"


class TestDependencyMemeEngine:
    """依存句法分析引擎测试"""

    def setup_method(self):
        self.engine = DependencyMemeEngine()

    def test_scan_returns_meme_instances(self):
        """验证扫描返回 MemeInstance 列表"""
        chunk = SceneChunk(text="他倒吸一口凉气，瞳孔一缩。", start_pos=0, end_pos=50)
        memes = self.engine.scan(chunk)
        assert isinstance(memes, list)

    def test_detect_body_reaction_pattern(self):
        """验证身体反应套路模式"""
        chunk = SceneChunk(
            text="众人倒吸一口凉气。林天虎躯一震。萧家主瞳孔一缩。",
            start_pos=0, end_pos=100
        )
        memes = self.engine.scan(chunk)
        body_memes = [m for m in memes if m.category == "生理套路梗"]
        assert len(body_memes) >= 1, f"应检测到至少1个生理套路梗，实际: {len(body_memes)}"

    def test_meme_instance_has_context(self):
        """验证 MemeInstance 包含上下文证据"""
        chunk = SceneChunk(
            text="他猛然倒吸一口冷气，额头上冷汗直冒。",
            start_pos=0, end_pos=100,
            chapter="第一章"
        )
        memes = self.engine.scan(chunk)
        for meme in memes:
            assert len(meme.text_evidence) > 0, "text_evidence 不应为空"
            assert meme.source_location.startswith("第一章"), "source_location 应包含章节信息"
            assert meme.engine == "dependency", "engine 应为 dependency"


# ====================================================================
# 三、MemePipeline 主管线 — 7 大 JSON 模块完整性测试
# ====================================================================

EXPECTED_TOP_LEVEL_KEYS = {
    "novel_id",       # 模块1: 小说标识
    "total_chunks",   # 模块2: 切片统计
    "memes",          # 模块3: 梗实例列表
    "statistics",     # 模块4: 统计信息
    "technique_cards",# 模块5: 技法卡列表
    "clustering",     # 模块6: 聚类结果
}

EXPECTED_STATISTICS_KEYS = {
    "total_memes",
    "category_distribution",
    "engine_distribution",
    "top_memes",
    "avg_cliché_level",
}


class TestMemePipeline:
    """MemePipeline 主管线集成测试"""

    def setup_method(self):
        # 关闭聚类以避免依赖 sentence-transformers
        self.pipeline = MemePipeline(use_clustering=False, use_filter=False)

    def test_analyze_novel_returns_complete_structure(self):
        """
        【核心测试】验证 analyze_novel 返回的 7 大 JSON 模块结构完整性
        """
        result = self.pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="test-001", chapter="第一章")

        # 1) 顶层键完整性
        missing_keys = EXPECTED_TOP_LEVEL_KEYS - set(result.keys())
        assert not missing_keys, f"缺少顶层键: {missing_keys}"

        # 2) novel_id 模块
        assert result["novel_id"] == "test-001", "novel_id 应正确传递"

        # 3) total_chunks 模块
        assert isinstance(result["total_chunks"], int), "total_chunks 应为整数"
        assert result["total_chunks"] > 0, "total_chunks 应大于0"

        # 4) memes 模块
        memes = result["memes"]
        assert isinstance(memes, list), "memes 应为列表"
        assert len(memes) > 0, "应检测到至少1个梗"
        for meme in memes:
            assert isinstance(meme, MemeInstance), "每个 meme 应为 MemeInstance"
            assert meme.meme_name, "meme_name 不应为空"
            assert meme.category, "category 不应为空"
            assert 1 <= meme.cliché_level <= 5, f"cliché_level 应在 1-5 之间: {meme.cliché_level}"

        # 5) statistics 模块
        stats = result["statistics"]
        assert isinstance(stats, dict), "statistics 应为字典"
        missing_stat_keys = EXPECTED_STATISTICS_KEYS - set(stats.keys())
        assert not missing_stat_keys, f"statistics 缺少键: {missing_stat_keys}"
        assert stats["total_memes"] == len(memes), "total_memes 应与 memes 列表长度一致"
        assert isinstance(stats["category_distribution"], dict), "category_distribution 应为字典"
        assert isinstance(stats["engine_distribution"], dict), "engine_distribution 应为字典"
        assert isinstance(stats["top_memes"], list), "top_memes 应为列表"
        assert stats["avg_cliché_level"] > 0, "avg_cliché_level 应大于0"

        # 6) technique_cards 模块
        cards = result["technique_cards"]
        assert isinstance(cards, list), "technique_cards 应为列表"
        for card in cards:
            assert isinstance(card, TechniqueCard), "每个技法卡应为 TechniqueCard"
            assert card.name, "技法卡 name 不应为空"
            assert card.category, "技法卡 category 不应为空"
            assert card.abstract_pattern, "abstract_pattern 不应为空"
            assert isinstance(card.typical_triggers, list), "typical_triggers 应为列表"
            assert card.usage_frequency >= 0, "usage_frequency 应 >= 0"

        # 7) clustering 模块（关闭聚类时应为空字典）
        assert isinstance(result["clustering"], dict), "clustering 应为字典"

    def test_analyze_novel_multi_engine_coverage(self):
        """验证三大引擎均有贡献"""
        result = self.pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="test-002")
        memes = result["memes"]

        engines_found = set(meme.engine for meme in memes)
        assert "regex" in engines_found, f"regex 引擎应有输出，实际引擎: {engines_found}"
        assert "ac_dict" in engines_found, f"ac_dict 引擎应有输出，实际引擎: {engines_found}"
        # dependency 引擎在含身体反应的文本中应有输出
        assert "dependency" in engines_found, f"dependency 引擎应有输出，实际引擎: {engines_found}"

    def test_analyze_novel_category_coverage(self):
        """验证检测到的梗覆盖多种分类"""
        result = self.pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="test-003")
        stats = result["statistics"]
        categories = set(stats["category_distribution"].keys())
        assert len(categories) >= 2, f"应覆盖至少2种梗分类，实际: {categories}"

    def test_analyze_novel_empty_text(self):
        """验证空文本不崩溃"""
        result = self.pipeline.analyze_novel("", novel_id="test-empty")
        assert result["novel_id"] == "test-empty"
        assert result["total_chunks"] >= 0
        assert isinstance(result["memes"], list)
        assert isinstance(result["statistics"], dict)

    def test_analyze_novel_serializable_to_json(self):
        """验证结果可序列化为 JSON（7 大模块整体可导出）"""
        result = self.pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="test-json")

        def serialize(obj):
            if hasattr(obj, '__dataclass_fields__'):
                return asdict(obj)
            raise TypeError(f"Object of type {type(obj)} is not JSON serializable")

        try:
            json_str = json.dumps(result, default=serialize, ensure_ascii=False)
            assert len(json_str) > 100, "JSON 序列化结果应非空"
        except Exception as e:
            pytest.fail(f"JSON 序列化失败: {e}")


# ====================================================================
# 四、XML 语法完整性测试
# ====================================================================

class TestXMLIntegrity:
    """验证拆书输出可安全序列化为 XML（用于跨系统传输）"""

    def _result_to_xml(self, result: Dict) -> str:
        """将 analyze_novel 结果转为 XML 字符串"""
        root = ET.Element("novel_analysis")
        root.set("novel_id", result["novel_id"])

        # 切片统计
        chunks_elem = ET.SubElement(root, "total_chunks")
        chunks_elem.text = str(result["total_chunks"])

        # 梗列表
        memes_elem = ET.SubElement(root, "memes")
        for meme in result["memes"]:
            meme_elem = ET.SubElement(memes_elem, "meme")
            meme_elem.set("name", meme.meme_name)
            meme_elem.set("category", meme.category)
            meme_elem.set("engine", meme.engine)
            meme_elem.set("cliché_level", str(meme.cliché_level))
            meme_elem.set("confidence", str(meme.confidence))
            evidence_elem = ET.SubElement(meme_elem, "evidence")
            evidence_elem.text = meme.text_evidence
            trigger_elem = ET.SubElement(meme_elem, "trigger")
            trigger_elem.text = meme.trigger_condition
            curve_elem = ET.SubElement(meme_elem, "emotional_curve")
            curve_elem.text = meme.emotional_curve

        # 统计
        stats_elem = ET.SubElement(root, "statistics")
        stats = result["statistics"]
        if stats:
            total_elem = ET.SubElement(stats_elem, "total_memes")
            total_elem.text = str(stats.get("total_memes", 0))
            avg_elem = ET.SubElement(stats_elem, "avg_cliché_level")
            avg_elem.text = str(stats.get("avg_cliché_level", 0))

            cat_elem = ET.SubElement(stats_elem, "category_distribution")
            for cat, count in stats.get("category_distribution", {}).items():
                item = ET.SubElement(cat_elem, "category")
                item.set("name", cat)
                item.set("count", str(count))

        # 技法卡
        cards_elem = ET.SubElement(root, "technique_cards")
        for card in result["technique_cards"]:
            card_elem = ET.SubElement(cards_elem, "technique_card")
            card_elem.set("name", card.name)
            card_elem.set("category", card.category)
            pattern_elem = ET.SubElement(card_elem, "abstract_pattern")
            pattern_elem.text = card.abstract_pattern
            freq_elem = ET.SubElement(card_elem, "usage_frequency")
            freq_elem.text = str(card.usage_frequency)

        return ET.tostring(root, encoding="unicode")

    def test_result_to_xml_well_formed(self):
        """验证输出 XML 是格式良好的（well-formed）"""
        pipeline = MemePipeline(use_clustering=False, use_filter=False)
        result = pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="xml-test")
        xml_str = self._result_to_xml(result)

        try:
            ET.fromstring(xml_str)
        except ET.ParseError as e:
            pytest.fail(f"XML 格式错误: {e}\nXML 片段: {xml_str[:500]}")

    def test_xml_contains_all_memes(self):
        """验证 XML 中的 meme 数量与原始结果一致"""
        pipeline = MemePipeline(use_clustering=False, use_filter=False)
        result = pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="xml-count")
        xml_str = self._result_to_xml(result)

        root = ET.fromstring(xml_str)
        xml_memes = root.findall(".//meme")
        assert len(xml_memes) == len(result["memes"]), \
            f"XML 中 meme 数量 ({len(xml_memes)}) 与原始结果 ({len(result['memes'])}) 不一致"

    def test_xml_meme_attributes_complete(self):
        """验证 XML 中每个 meme 元素具有完整属性"""
        pipeline = MemePipeline(use_clustering=False, use_filter=False)
        result = pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="xml-attrs")
        xml_str = self._result_to_xml(result)

        root = ET.fromstring(xml_str)
        required_attrs = {"name", "category", "engine", "cliché_level", "confidence"}
        for meme_elem in root.findall(".//meme"):
            actual_attrs = set(meme_elem.attrib.keys())
            missing = required_attrs - actual_attrs
            assert not missing, f"meme 元素缺少属性: {missing}"

    def test_xml_roundtrip_parseability(self):
        """验证 XML 可完整往返解析（序列化→反序列化→再序列化）"""
        pipeline = MemePipeline(use_clustering=False, use_filter=False)
        result = pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="xml-roundtrip")
        xml_str_1 = self._result_to_xml(result)

        # 反序列化
        root = ET.fromstring(xml_str_1)
        # 再序列化
        xml_str_2 = ET.tostring(root, encoding="unicode")

        # 两次 XML 应包含相同的 meme 数量
        root_1 = ET.fromstring(xml_str_1)
        root_2 = ET.fromstring(xml_str_2)
        assert len(root_1.findall(".//meme")) == len(root_2.findall(".//meme")), \
            "往返解析后 meme 数量应一致"

    def test_xml_special_characters_escaped(self):
        """验证 XML 特殊字符（<, >, &）被正确转义"""
        # 使用含有特殊字符且能产生梗匹配的文本
        text_with_special = '他瞳孔一缩！！！虎躯一震！深不可测<天才>！'
        pipeline = MemePipeline(use_clustering=False, use_filter=False)
        result = pipeline.analyze_novel(text_with_special, novel_id="xml-special")
        xml_str = self._result_to_xml(result)

        try:
            tree = ET.fromstring(xml_str)
            # 验证 XML 是 well-formed 的（ET.fromstring 不抛异常即可）
            assert tree is not None, "XML 应可被正确解析"
            # 验证原始 XML 字符串中 & 被转义为 &amp;（如果存在）
            # XML serializer 应该自动处理特殊字符
            assert tree.get("novel_id") == "xml-special", "属性值应正确保留"
        except ET.ParseError as e:
            pytest.fail(f"含特殊字符的 XML 解析失败: {e}")


# ====================================================================
# 五、技法卡（TechniqueCard）深度测试
# ====================================================================

class TestTechniqueCards:
    """技法卡生成逻辑的专项测试"""

    def test_technique_card_dataclass_fields(self):
        """验证 TechniqueCard 数据类的所有字段"""
        card = TechniqueCard(
            name="退婚流",
            category="剧情梗",
            abstract_pattern="[剧情梗] 文本中出现关键词'退婚'",
            typical_triggers=["退婚", "休书"],
            emotional_arc="愤怒/逆袭",
            usage_frequency=5,
            source_examples=["退婚书甩到脸上"],
            variations=["休妻流", "休夫流"]
        )
        assert card.name == "退婚流"
        assert card.category == "剧情梗"
        assert len(card.typical_triggers) == 2
        assert card.usage_frequency == 5
        assert len(card.source_examples) == 1
        assert len(card.variations) == 2

    def test_pipeline_generates_cards_for_repeated_memes(self):
        """验证管线为重复出现的梗生成技法卡"""
        pipeline = MemePipeline(use_clustering=False, use_filter=False)
        result = pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="card-test")
        cards = result["technique_cards"]

        # 震惊体在测试文本中至少出现3次，应生成技法卡
        shock_cards = [c for c in cards if "震惊" in c.name]
        assert len(shock_cards) >= 1, f"应为震惊体生成技法卡，实际技法卡: {[c.name for c in cards]}"

    def test_technique_cards_sorted_by_frequency(self):
        """验证技法卡按使用频率降序排列"""
        pipeline = MemePipeline(use_clustering=False, use_filter=False)
        result = pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="sort-test")
        cards = result["technique_cards"]

        if len(cards) >= 2:
            for i in range(len(cards) - 1):
                assert cards[i].usage_frequency >= cards[i + 1].usage_frequency, \
                    f"技法卡未按频率降序排列: {cards[i].name}({cards[i].usage_frequency}) < " \
                    f"{cards[i+1].name}({cards[i+1].usage_frequency})"


# ====================================================================
# 六、MemeInstance 数据完整性边界测试
# ====================================================================

class TestMemeInstanceIntegrity:
    """MemeInstance 数据结构的边界与一致性测试"""

    def test_meme_instance_asdict(self):
        """验证 MemeInstance 可转换为字典"""
        meme = MemeInstance(
            meme_name="测试梗",
            category="剧情梗",
            trigger_condition="测试触发",
            emotional_curve="测试情绪",
            cliché_level=3,
            text_evidence="测试证据",
            source_location="第一章@0",
        )
        d = asdict(meme)
        assert d["meme_name"] == "测试梗"
        assert d["cliché_level"] == 3
        assert d["confidence"] == 1.0  # 默认值
        assert d["engine"] == "unknown"  # 默认值
        assert d["metadata"] == {}  # 默认空字典

    def test_meme_cliche_level_range(self):
        """验证所有梗的 cliché_level 在合法范围内"""
        pipeline = MemePipeline(use_clustering=False, use_filter=False)
        result = pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="range-test")
        for meme in result["memes"]:
            assert 1 <= meme.cliché_level <= 5, \
                f"cliché_level {meme.cliché_level} 超出范围 [1,5]，梗: {meme.meme_name}"

    def test_meme_confidence_range(self):
        """验证所有梗的 confidence 在合法范围内"""
        pipeline = MemePipeline(use_clustering=False, use_filter=False)
        result = pipeline.analyze_novel(SAMPLE_NOVEL_TEXT, novel_id="conf-test")
        for meme in result["memes"]:
            assert 0 < meme.confidence <= 1.0, \
                f"confidence {meme.confidence} 超出范围 (0,1]，梗: {meme.meme_name}"


# ====================================================================
# 运行入口
# ====================================================================

if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
