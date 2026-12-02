# backend/tests/test_incubate_prose_quality.py
"""孵化成品质感评估（第三道门的判分入口）测试。

这条链的存在理由：机械门只查"填没填"，AI 门只查"自不自洽"，
一部 25 处设定腔套话、抽象词是真人正文 5.5 倍的垃圾方案，两道门都给绿灯。
本模块把已有的质感守卫 + 仿写查重合成一份黄牌清单（**只提示，不阻断**——2026-09-24 已定）。
"""
from app.services.incubate_prose_quality import assess_prose_quality

HOLLOW_FIELDS = {
    "书名": "末日供应商：我卖方案给全小区",
    "简介": (
        "末日降临，整个小区被强制传送至诡异废土。资源枯竭，怪物环伺，邻居们为了半瓶矿泉水互相残杀，"
        "人性在绝望中彻底崩塌。就在林默即将被暴民撕碎时，【末日供应商系统】激活。别人求生，他开铺。"
        "在这个吃人的末世，谁掌握方案，谁就是神。"
    ),
    "世界观": (
        "世界认知核心为：知识即权力，方案即生命。林默的供应商身份确立了交易至上的价值观，"
        "将人性博弈量化为可交换的资源，形成了冷酷但高效的秩序。忠诚契约限制了内部背叛，"
        "迫使敌对势力外求或合作，制造阵营博弈机会。主题落点于权力的代价与秩序的冷酷之美。"
    ),
    "核心人设": (
        "林默冷静、利己且擅长布局，从被撕碎的受害者逆转为掌控全小区命运的规则制定者，"
        "满足其掌控欲与安全感，承受无人能平等交易的极致孤独，成为废土主宰。"
    ),
}
SOURCE_TITLES = ["末日生存方案供应商", "天塌了，我带着小区穿越了！", "战争系统在末世"]
SOURCE_BLURBS = [
    "接连遭遇失业与背叛，苏烬在人生最低谷时，误被神秘公司录用。万千世界濒临灭亡，唯有挽救客户才能活下去。",
    "一觉睡醒，疯了！小区强制穿越极端环境，每家一个建设面板，每天一个生存评分，每三十天要和另一个小区进行血腥对决。",
]
HEALTHY_FIELDS = {
    "书名": "井半升",
    "简介": (
        "林默把最后一瓶矿泉水推到柜台上，指尖敲了敲玻璃面。“三枚晶核。”他说，“少一枚都不换。”\n"
        "对面的男人咽了口唾沫，回头看了一眼身后跟着的六个人，又把手伸进怀里摸出个布包。"
        "他数出两枚，剩下的抵在喉结上：“剩下的一枚，我女儿今天能不能进门槛。”"
    ),
    "世界观": (
        "便利店冰柜后的那堵墙能过人是真的，但过去的人身上会沾上灰：沾灰者当天不能碰水，碰了就走不动。"
        "第二周老张把三轮车推进去，回来时车斗里多了半袋盐，从此他见人就洗手。"
    ),
    "核心人设": "林默先量人再报价：谁手上还有晶核、谁能替他去西边取水，他都记在烟盒背面，第三十七天开始换人。",
}


class TestVerdict:
    def test_garbage_blueprint_is_flagged(self):
        r = assess_prose_quality(HOLLOW_FIELDS, SOURCE_BLURBS, SOURCE_TITLES)
        assert r["score"] < 60, r
        by_key = {c["key"]: c for c in r["cards"]}
        assert by_key["cliche_sentence"]["status"] == "fail", by_key["cliche_sentence"]
        assert by_key["prompt_specificity"]["status"] == "fail", by_key["prompt_specificity"]
        # 黄牌必须说人话：给倍数，不给抽象评价
        assert "倍" in by_key["prompt_specificity"]["headline"], by_key["prompt_specificity"]

    def test_concrete_blueprint_gets_no_cards(self):
        r = assess_prose_quality(HEALTHY_FIELDS, SOURCE_BLURBS, SOURCE_TITLES)
        assert r["score"] == 100, r["cards"]
        assert all(c["status"] == "pass" for c in r["cards"]), r["cards"]
        assert r["cards"][0]["evidence"] == []

    def test_evidence_quotes_the_offending_text(self):
        r = assess_prose_quality(HOLLOW_FIELDS, SOURCE_BLURBS, SOURCE_TITLES)
        cliche = next(c for c in r["cards"] if c["key"] == "cliche_sentence")
        assert cliche["evidence"], cliche
        assert any(len(e) <= 60 for e in cliche["evidence"])

    def test_per_label_scores_localize_the_problem(self):
        # 只报全案总分没用，作者要知道是哪一格烂
        r = assess_prose_quality(HOLLOW_FIELDS, SOURCE_BLURBS, SOURCE_TITLES)
        assert r["worst_label"], r
        assert r["worst_label"] in HOLLOW_FIELDS


class TestNoFakeGreen:
    def test_too_short_text_is_not_scored(self):
        r = assess_prose_quality({"简介": "一句话。"}, [])
        assert r["score"] is None, r
        assert any("不足" in n for n in r["notes"]), r["notes"]

    def test_overlap_without_sources_says_not_checked(self):
        r = assess_prose_quality(HOLLOW_FIELDS, [])
        ov = next(c for c in r["cards"] if c["key"] == "source_overlap")
        assert ov["status"] == "skipped", ov
        assert "不等于通过" in ov["headline"], ov

    def test_overlap_with_sources_reports_per_book(self):
        r = assess_prose_quality(HOLLOW_FIELDS, SOURCE_BLURBS, SOURCE_TITLES)
        ov = next(c for c in r["cards"] if c["key"] == "source_overlap")
        assert ov["status"] in ("pass", "warning", "fail"), ov
        assert ov["metrics"].get("books_compared") == len(SOURCE_BLURBS), ov["metrics"]

    def test_intro_only_sources_cannot_claim_a_clean_check(self):
        """只有榜单简介时，"最长连续相同 0 字"是必然结果，报 pass 等于发假安心。"""
        r = assess_prose_quality(HOLLOW_FIELDS, SOURCE_BLURBS, SOURCE_TITLES, blurb_kind="intro")
        ov = next(c for c in r["cards"] if c["key"] == "source_overlap")
        assert "简介" in ov["headline"], ov["headline"]
        assert any("正文" in n for n in r["notes"]), r["notes"]

    def test_full_text_sources_do_claim_a_real_check(self):
        r = assess_prose_quality(HOLLOW_FIELDS, SOURCE_BLURBS, SOURCE_TITLES, blurb_kind="full")
        ov = next(c for c in r["cards"] if c["key"] == "source_overlap")
        assert "只比对了榜单简介" not in ov["headline"], ov["headline"]

    def test_title_clash_against_source_is_a_card(self):
        # 书名与素材榜首几乎同名（实测 Dice 0.40）必须单独成牌，不能被平均分稀释
        r = assess_prose_quality(
            {"书名": "末日生存方案供应商"},
            [],
            source_titles=["末日生存方案供应商", "天塌了，我带着小区穿越了！"],
        )
        clash = next(c for c in r["cards"] if c["key"] == "title_clash")
        assert clash["status"] == "fail", clash
        assert "末日生存方案供应商" in clash["headline"], clash


class TestShape:
    def test_returns_cards_even_when_llm_free(self):
        # 本函数必须 0 token：只做本地计算，任何时候都能跑
        r = assess_prose_quality(HOLLOW_FIELDS, SOURCE_BLURBS, SOURCE_TITLES)
        assert {c["key"] for c in r["cards"]} >= {
            "cliche_sentence", "prompt_specificity", "emotion_summary", "source_overlap", "title_clash",
        }
        assert set(r) >= {"score", "cards", "notes", "chars", "worst_label"}

    def test_status_strings_are_closed_set(self):
        r = assess_prose_quality(HOLLOW_FIELDS, SOURCE_BLURBS, SOURCE_TITLES)
        assert all(c["status"] in ("pass", "warning", "fail", "skipped") for c in r["cards"]), r
