# backend/tests/test_texture_quality_guards.py
"""三个"质感守卫"的实现与注册回归测试。

背景：GUARD_REGISTRY 里曾挂着 9 个 texture 守卫，其中 8 个的实现文件根本不存在，
而工厂函数把 ImportError 吞掉后返回 `status=pass, score=100, findings=[]`——
假绿。2026-09-24 用一部被判为垃圾的孵化成品实测：25 个守卫只有 2 个真在跑。

阈值来自本地语料实测（不靠感觉）：
  真人正文 3836 章 / 911.4 万字：抽象词 中位 0.83/千字、p99 3.91/千字
  真人正文 500 章随机样本：设定腔套话 中位 0、p99 0.44/千字、最大 0.86/千字
  被判定为垃圾的孵化成品：抽象词 21.61/千字（p99 的 5.5 倍）、套话 7.94/千字（p99 的 18 倍）
所以 warning 线取"真人正文 p99 的两倍以上"，对设定文体留足余量。
"""
import pytest

from app.services.guards.human_texture_quality import (
    run_cliche_sentence_check,
    run_emotion_summary_check,
    run_prompt_specificity_check,
)


# 一部"典型 AI 孵化腔"样本：全部句子都是可替换的抽象概括，没有任何场景
HOLLOW = (
    "林默的供应商身份确立了交易至上的价值观，将人性博弈量化为可交换的资源，"
    "形成了冷酷但高效的秩序。他通过控制方案供给，将全小区的命运掌握在自己手中，"
    "从被撕碎的受害者逆转为制定规则的操盘手，满足其掌控欲与安全感。"
    "核心冲突是生存方案的垄断权与分配权之争，外部是势力对资源的觊觎与吞并，"
    "内部是居民在契约下的异化与人性挣扎。主题落点于权力的代价与秩序的冷酷之美，"
    "他淡淡一笑，甩出灭世方案碾碎三路围攻，成为新世界的规则制定者。"
)

# 真人正文腔样本：有动作、有物件、有对白，没有抽象概括句
CONCRETE = (
    "林默把最后一瓶矿泉水推到柜台上，指尖敲了敲玻璃面。\n"
    "\u201c三枚晶核。\u201d他说，\u201c少一枚都不换。\u201d\n"
    "对面的男人咽了口唾沫，回头看了一眼身后跟着的六个人，又把手伸进怀里摸出个布包。"
)


def _status(r):
    return r["status"]


class TestClicheSentence:
    def test_flags_setting_tone_cliche(self):
        r = run_cliche_sentence_check(HOLLOW, 1)
        assert r["status"] == "fail", r
        assert r["metrics"]["per_kilo"] > 1.0
        assert any(f["level"] == "error" for f in r["flags"]), r["flags"]
        # 必须给得出证据句，不能只报一个分数
        assert any(f.get("evidence") for f in r["flags"]), r["flags"]

    def test_passes_plain_concrete_prose(self):
        r = run_cliche_sentence_check(CONCRETE, 1)
        assert r["status"] == "pass", r
        assert r["score"] == 100

    def test_empty_text_is_pass_not_crash(self):
        r = run_cliche_sentence_check("", 1)
        assert r["status"] == "pass"
        assert r["metrics"]["per_kilo"] == 0

    def test_warn_and_fail_must_both_exist_and_be_anchored_to_corpus(self):
        # 阈值必须成对（warn < fail），否则中间地带没有任何提示。
        # 2026-09-26 起两档各有物理含义：warn=真人 p99、fail=真人整批最大值，
        # 不再等比——旧断言写死 ×2 只是当时 2.0/4.0 恰好等比的副产品。
        r = run_cliche_sentence_check(HOLLOW, 1)
        warn = r["metrics"]["warn_threshold"]
        fail = r["metrics"]["fail_threshold"]
        assert 0 < warn < fail, (warn, fail)
        assert warn == pytest.approx(r["metrics"]["corpus_p99"]), "警告线必须贴在真人 p99 上"


class TestPromptSpecificity:
    def test_abstract_word_density_over_corpus_p99_fails(self):
        r = run_prompt_specificity_check(HOLLOW, 1)
        assert r["status"] == "fail", r
        assert r["metrics"]["abstract_per_kilo"] > r["metrics"]["fail_threshold"]
        # 报倍数比只报分数更可核查：用户能自己判断"到底比正常高多少"
        assert r["metrics"]["vs_corpus_p99"] > 2

    def test_concrete_prose_within_baseline_passes(self):
        r = run_prompt_specificity_check(CONCRETE, 1)
        assert r["status"] == "pass", r

    def test_reports_hit_words(self):
        r = run_prompt_specificity_check(HOLLOW, 1)
        hits = r["metrics"]["abstract_hits"]
        assert sum(hits.values()) > 0
        # 命中的词必须能列出来，否则用户拿到分数也不知道改哪个字
        assert any(w in hits for w in ("秩序", "人性", "命运", "掌控", "代价")), hits


class TestEmotionSummary:
    def test_reports_empty_summary_ratio(self):
        r = run_emotion_summary_check(HOLLOW, 1)
        assert r["metrics"]["empty_summary_ratio"] >= 0.5
        assert r["status"] != "pass", r

    def test_concrete_prose_not_flagged(self):
        r = run_emotion_summary_check(CONCRETE, 1)
        assert r["metrics"]["empty_summary_ratio"] == 0
        assert r["status"] == "pass"

    def test_ratio_alone_never_hard_fails(self):
        # 真人正文最"爱总结"的章节实测到 29%，所以这项单独定罪会误伤，最多 warning
        r = run_emotion_summary_check(HOLLOW * 6, 1)
        assert r["status"] in ("pass", "warning"), r["status"]


class TestRegistryWiring:
    def test_three_guards_registered_with_real_impl(self):
        from app.services.guards.guard_registry import GUARD_REGISTRY

        for name in (
            "texture_cliche_sentence",
            "texture_emotion_summary",
            "texture_prompt_specificity",
        ):
            assert name in GUARD_REGISTRY, name
            out = GUARD_REGISTRY[name]["runner"](HOLLOW, 1)
            # 假绿的特征就是"未执行"字样 + 0 分，绝不能出现在已登记的实现上
            assert "未执行" not in out["summary"], out

    def test_unimplemented_guards_were_removed(self):
        from app.services.guards.guard_registry import GUARD_REGISTRY

        for gone in (
            "texture_water_density",
            "texture_life_texture",
            "texture_rhythm",
            "texture_voice_diversity",
            "texture_plot_pacing_controller",
            "texture_conflict_pressure",
        ):
            assert gone not in GUARD_REGISTRY, f"{gone} 仍挂着名字但没有实现（假绿源头）"

    def test_no_registered_guard_reports_not_run(self):
        """注册表里不允许存在"登记了但跑不起来"的守卫——那是假绿的制度性来源。"""
        from app.services.guards.guard_registry import GUARD_REGISTRY

        broken = []
        for name, cfg in GUARD_REGISTRY.items():
            if name in ("hallucination", "meme_overuse", "continuity_evidence", "canon_evidence",
                        "scene_delta", "source_overlap", "compliance_selfcheck"):
                continue  # 需要额外上下文（章节状态/梗表/来源），空文本下行为另算
            try:
                out = cfg["runner"](CONCRETE, 1)
            except Exception as e:  # noqa: BLE001
                broken.append(f"{name}: {e.__class__.__name__}")
                continue
            if "未执行" in str(out.get("summary", "")):
                broken.append(name)
        assert broken == [], f"以下守卫登记了但没有可用实现：{broken}"
