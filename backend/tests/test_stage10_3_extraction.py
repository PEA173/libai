"""
阶段 10-3 提取层根修复测试

覆盖三个问题：
1. _SURNAMES 缺少小说常见姓氏（"萧"等）+ 复姓支持
2. jieba 词典外人物名识别不足 → 对话归属/n-gram 规则层候选发现
3. freq>=2 硬门槛漏掉只出现一次的重要实体 → 置信度判定管线
   （规则层候选发现 → 置信度判定 → 必要时 LLM → Proposal → Validation）
"""
import pytest

from app.services.world_incremental_extractor import (
    _COMPOUND_SURNAMES,
    _CONF_DIALOGUE,
    _CONF_JIEBA_FREQ1,
    _CONF_NGRAM_FREQ1,
    _DIALOGUE_RE,
    _discover_entity_candidates,
    _find_unknown_proper_nouns,
    _is_valid_entity_name,
    _local_rule_extract,
    _should_call_llm,
    _starts_with_surname,
)
from app.services.entity_pre_scanner import _scan_chapter


# ═══════════════════════════════════════════════════════════════
# 问题 1：姓氏覆盖（"萧"等缺失 + 复姓）
# ═══════════════════════════════════════════════════════════════

class TestSurnameCoverage:
    def test_xiao_surname_recognized(self):
        """核心回归：'萧'不在旧姓氏集，萧峰/萧炎/萧景琰全部漏检。"""
        assert _starts_with_surname("萧炎")
        assert _starts_with_surname("萧峰")

    def test_new_surnames_recognized(self):
        for name in ("楚留香", "洛冰河", "祁连山主", "燕南天", "凌波", "慕青鸾"):
            assert _starts_with_surname(name), name

    def test_compound_surname_recognized(self):
        """复姓按前两字判定（慕容复/上官婉儿/欧阳锋）。"""
        assert _starts_with_surname("慕容复")
        assert _starts_with_surname("上官婉儿")
        assert _starts_with_surname("欧阳锋")
        assert "慕容" in _COMPOUND_SURNAMES

    def test_non_surname_rejected(self):
        assert not _starts_with_surname("清楚")
        assert not _starts_with_surname("炎")

    def test_is_valid_character_name_compound(self):
        """_is_valid_entity_name 复姓角色放行（旧逻辑只查首字会拒'慕容复'）。"""
        assert _is_valid_entity_name("慕容复", "character")
        assert _is_valid_entity_name("萧炎", "character")


# ═══════════════════════════════════════════════════════════════
# 问题 3：freq>=2 硬门槛 → 置信度判定管线
# ═══════════════════════════════════════════════════════════════

class TestConfidencePipeline:
    def test_dialogue_once_is_strong_signal(self):
        """核心诉求：'萧炎说'只出现一次（freq=1）→ 强信号直接进 proposals（>=0.7）。"""
        results, low_conf = _discover_entity_candidates('萧炎说："来了。"')
        entry = next((e for e in results if e["name"] == "萧炎"), None)
        assert entry is not None, "freq=1 对话归属候选必须进 results"
        assert entry["confidence"] >= 0.7

    def test_jieba_freq1_goes_low_conf(self):
        """jieba nr 单次标注（freq=1）→ low_conf（0.68），不再被 freq>=2 硬丢。"""
        results, low_conf = _discover_entity_candidates("萧峰纵马狂奔，扬尘而去。")
        names = [e["name"] for e in results] + [e["name"] for e in low_conf]
        assert "萧峰" in names
        assert all(e["name"] != "萧峰" for e in results)  # 未达 0.7，不进 proposals 强路径

    def test_ngram_freq1_low_conf(self):
        """纯 n-gram freq=1 → 0.55 low_conf（仅作 LLM 触发信号，不直接进 proposals）。

        用 jieba 不认识且 HMM 不标 nr 的构造（"走向丹塔"→"向丹塔"），确保走纯 n-gram 路径。
        """
        _, low_conf = _discover_entity_candidates("他走向丹塔，抬头仰望。")
        entry = next((e for e in low_conf if e["name"] == "向丹塔"), None)
        assert entry is not None
        assert entry["confidence"] == _CONF_NGRAM_FREQ1
        assert entry["source"] == "ngram"

    def test_ngram_freq2_below_downgrade_threshold(self):
        """n-gram freq=2 → 0.58 < 0.6 降级门槛：无 LLM 时不进 proposals（防'走向丹塔'类误报）。"""
        _, low_conf = _discover_entity_candidates("他走向丹塔，又走向丹塔。")
        entry = next((e for e in low_conf if e["name"] == "向丹塔"), None)
        assert entry is not None
        assert entry["confidence"] == 0.58

    def test_multi_signal_boosts_confidence(self):
        """对话归属 + jieba nr 双信号 → 置信度叠加。"""
        results, _ = _discover_entity_candidates('萧炎说："来了。"')
        entry = next(e for e in results if e["name"] == "萧炎")
        assert entry["confidence"] > _CONF_DIALOGUE


# ═══════════════════════════════════════════════════════════════
# 问题 2：规则层候选发现质量（词典外人名 / 误报拦截）
# ═══════════════════════════════════════════════════════════════

class TestCandidateQuality:
    def test_dialogue_long_suffix_not_cut(self):
        """'萧炎沉声道'不得被贪婪量词截成'萧炎沉声'（非贪婪 + 长后缀优先）。"""
        m = _DIALOGUE_RE.search('萧炎沉声道："好。"')
        assert m and m.group(1) == "萧炎"

    def test_cross_window_pruned(self):
        """'萧炎抬起头''慕容复负手'类名字+动词跨词窗口不得成为候选。"""
        results, low_conf = _discover_entity_candidates("慕容复负手而立。慕容复笑道：\"表妹。\"")
        names = [e["name"] for e in results] + [e["name"] for e in low_conf]
        assert "慕容复" in names
        assert "慕容复负" not in names
        assert "慕容" not in names  # 复姓本身不是完整名字

    def test_fragment_pruned(self):
        """'萧炎深'⊂'萧炎深吸'类更长候选前缀必须回剪。"""
        _, low_conf = _discover_entity_candidates("萧炎深吸一口气。萧炎深吸一口气。")
        names = [e["name"] for e in low_conf]
        assert all(n != "萧炎深" for n in names)

    def test_adjective_tail_rejected(self):
        """jieba HMM 把'风姿卓绝'标 nr → '绝'尾拦截（freq 再高也拦）。"""
        content = "风姿卓绝，气度不凡。" * 3
        results, low_conf = _discover_entity_candidates(content)
        names = [e["name"] for e in results] + [e["name"] for e in low_conf]
        assert all(n != "卓绝" for n in names)

    def test_location_suffix_type(self):
        """末字地点后缀 → location 而非 character（'锦城''青云山'）。"""
        results, low_conf = _discover_entity_candidates("锦城繁华，青云山高耸。")
        names = [e for e in results + low_conf if e["name"] == "锦城"]
        assert names and names[0]["type"] == "location"
        results2, _ = _discover_entity_candidates("锦城繁华。锦城说：\"好。\"")
        entry = next((e for e in results2 if e["name"] == "锦城"), None)
        assert entry is not None and entry["type"] == "location"


# ═══════════════════════════════════════════════════════════════
# LLM 触发精准化（避免普通词误触发）
# ═══════════════════════════════════════════════════════════════

class TestLlmTrigger:
    def test_low_conf_candidates_trigger_llm(self):
        """低置信候选 >= 2 → 触发 LLM 确认（而非简单放宽过滤）。"""
        assert _should_call_llm("x" * 100, {}, [], [], "incremental", [{"name": "a"}, {"name": "b"}])

    def test_single_low_conf_does_not_trigger(self):
        assert not _should_call_llm("x" * 100, {}, [], [], "incremental", [{"name": "a"}])

    def test_force_mode_triggers(self):
        assert _should_call_llm("短文本", {}, [], [], "force", None)

    def test_unknown_proper_nouns_surname_constraint(self):
        """LLM 触发信号姓氏约束：'萧炎'×2 触发，普通词'怎么去'不触发。"""
        unk = _find_unknown_proper_nouns("萧炎走了。萧炎回来了。怎么去不知道。", set())
        assert "萧炎" in unk
        assert all(w != "怎么去" for w in unk)


# ═══════════════════════════════════════════════════════════════
# _local_rule_extract 三元组契约
# ═══════════════════════════════════════════════════════════════

class TestLocalRuleExtractContract:
    def test_returns_triple(self):
        entities, relations, low_conf = _local_rule_extract('萧炎说："来了。"', 1, {})
        assert isinstance(entities, list)
        assert isinstance(relations, list)
        assert isinstance(low_conf, list)

    def test_strong_signal_in_entities(self):
        entities, _, _ = _local_rule_extract('萧炎说："来了。"', 1, {})
        assert any(e["name"] == "萧炎" and e["confidence"] >= 0.9 for e in entities)

    def test_weak_signal_in_low_conf(self):
        _, _, low_conf = _local_rule_extract("楚留香在旁微笑。", 1, {})
        assert any(e["name"] == "楚留香" for e in low_conf)


# ═══════════════════════════════════════════════════════════════
# entity_pre_scanner 同步（全书级预扫描）
# ═══════════════════════════════════════════════════════════════

class TestPreScannerSync:
    def test_scan_chapter_xiao_dialogue(self):
        """预扫描：'萧炎说' → character 候选（对话归属 + 萧姓）。"""
        cands = _scan_chapter("萧炎说：\"来了。\"", 1)
        assert "萧炎" in cands
        assert cands["萧炎"]["type"] == "character"

    def test_scan_chapter_compound_surname(self):
        cands = _scan_chapter("慕容复负手而立。", 1)
        assert any(name == "慕容复" for name in cands)

    def test_scan_chapter_zhu_bajie_regression(self):
        """v4.1 #15 回归：猪八戒对话归属不因姓氏重构回退。"""
        cands = _scan_chapter("猪八戒说：\"师父！\"", 1)
        assert "猪八戒" in cands

    def test_scan_chapter_dialogue_long_suffix(self):
        cands = _scan_chapter("萧炎沉声道：\"好。\"", 1)
        assert "萧炎" in cands
        assert "萧炎沉声" not in cands
