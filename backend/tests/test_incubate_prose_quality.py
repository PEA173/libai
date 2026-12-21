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
        # 校准后不给满分：只有简介查重封顶 89，本地启发式不配 100
        assert 80 <= r["score"] <= 89, r["cards"]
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


class TestCalibration:
    """2026-12-20 P0：平庸/流水账不得满分全 pass，优质样本须明显拉开。"""

    BAD = (
        "他是一个很厉害的人。他走在路上，遇到了敌人。敌人很强，但是他更强。"
        "他一招就把敌人打败了。大家都很惊讶，觉得他太厉害了。然后他继续走，"
        "前面又出现了更强的敌人。他又一招打败了。大家更加惊讶了。"
        "最后他成为了最强的人，所有人都佩服他。"
    ) * 3
    FLOW = (
        "早上他起床洗脸刷牙，然后去厨房吃早饭。吃完早饭他出门坐车去公司，到了公司开始上班。"
        "中午他和同事一起吃饭，吃完饭回办公室休息了一会儿。下午他继续工作，开了一个会，写了几份文件。"
        "下班以后他坐车回家，路上买了一些菜。回到家他做饭吃饭，吃完饭看了一会儿电视，然后洗澡睡觉。"
        "第二天他又起床洗脸刷牙，然后去厨房吃早饭。吃完早饭他出门坐车去公司，到了公司开始上班。"
        "中午他和同事一起吃饭，下午继续工作开会写文件。下班坐车回家买菜做饭，看电视洗澡睡觉。"
    )
    GOOD = (
        "林烬被扔出避难所大门，怀里只剩半块发霉的饼。守卫队长周彪把他的通行牌踩进泥里，鞋跟还碾了两下。"
        "妹妹在城外棚屋发烧，退烧药三百块，他口袋里只有十七块，硬币硌着大腿。"
        "他走进辐射残骸堆，靴子陷进灰里。变异鼠从废车底扑出来，牙上挂着血丝，他抓起锈刀捅出去，手腕被震得发麻——"
        "叮，检测到可拆解残骸，拆解获得词条：锋利（白），是否合成？“合成！”锈迹剥落，寒光贴着他的脸闪过去，变异鼠的头滚进泥里。"
        "他喘着气抬头，整片残骸堆在夕阳下反着光。周彪在墙头喊：“天黑前不回来，就别回来了！”他攥紧刀，往更深处走。"
    )

    def test_mediocre_repeat_not_full_marks(self):
        r = assess_prose_quality({"本次生成内容": self.BAD}, [], [])
        assert r["score"] <= 55, r
        by_key = {c["key"]: c for c in r["cards"]}
        assert by_key["repetition"]["status"] == "fail"
        assert by_key["narrative_substance"]["status"] == "fail"
        assert not all(c["status"] == "pass" for c in r["cards"])

    def test_flow_account_not_full_marks(self):
        r = assess_prose_quality({"本次生成内容": self.FLOW}, [], [])
        assert r["score"] <= 55, r
        by_key = {c["key"]: c for c in r["cards"]}
        assert by_key["narrative_substance"]["status"] == "fail"
        assert "流水账" in by_key["narrative_substance"]["headline"]

    def test_good_sample_scores_clearly_higher_but_not_100(self):
        good = assess_prose_quality({"本次生成内容": self.GOOD}, [], [])
        bad = assess_prose_quality({"本次生成内容": self.BAD}, [], [])
        flow = assess_prose_quality({"本次生成内容": self.FLOW}, [], [])
        assert good["score"] >= bad["score"] + 20, (good, bad)
        assert good["score"] >= flow["score"] + 20, (good, flow)
        # 有未检项（查重）时封顶 84：没查的不许默认满分
        assert good["score"] <= 84, good
        assert good["score_cap"] == 84
        assert "不是上榜" in good["score_basis"]

    def test_no_card_or_total_claims_100(self):
        for fields, blurbs, titles in [
            (HEALTHY_FIELDS, SOURCE_BLURBS, SOURCE_TITLES),
            ({"本次生成内容": self.GOOD}, [], []),
        ]:
            r = assess_prose_quality(fields, blurbs, titles)
            assert r["score"] < 100, r
            assert all((c["score"] or 0) < 100 for c in r["cards"]), r["cards"]
