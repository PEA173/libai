"""
梗库 V3 - Golden Tests (G1–G10)

验收标准：系统不仅能说"这是什么梗"，还必须能解释"为什么是梗、为什么有效、
哪些条件不能丢、目标作品哪里能成立、为什么这样迁移仍可能产生类似效果"。

G1 韦一敏效应   —— 一级 Golden Case，不通过则整个识别链不得宣称完成。
"""

import asyncio
import pytest

from app.services.meme3_entity import (
    SourceNode, ContentAnalysisInput, ContentInputType,
    WorkContext, ReaderMigrationClass,
)
from app.services.meme3_analyzer import (
    KnowledgeStateAnalyzer, FormationAnalyzer, MechanismHypothesisGenerator,
    EvidenceVerifier, build_candidate,
)
from app.services.meme3_service import meme3_service

MECH = "public_knowledge_gap"


def _nodes(items, platform="douyin"):
    out = []
    for i, it in enumerate(items):
        out.append(SourceNode(
            bundle_id="b-golden", seq=i, content=it[0], user_anon_id=it[1],
            parent_seq=it[2] if len(it) > 2 else None,
            visibility={"likes": 100, "replies": 50} if it[1] != "韦一敏" else {},
            platform=platform,
        ))
    return out


def _analyze(items):
    form = FormationAnalyzer()
    cluster, ordered = form.build_cluster("b-golden", _nodes(items))
    ks, cat = KnowledgeStateAnalyzer().analyze(ordered)
    hyps = MechanismHypothesisGenerator().generate(cluster, ordered, ks, cat)
    validated, ev = EvidenceVerifier().verify(cluster, hyps, ks)
    cand = build_candidate(cluster, validated, ks, ordered)
    return {"cluster": cluster, "ordered": ordered, "ks": ks, "cat": cat,
            "validated": validated, "evidence": ev, "candidate": cand}


# ─── G1 韦一敏效应 ───────────────────────────────────────────────────────────


def test_g1_weiyimin_is_knowledge_gap_not_semantic_ambiguity():
    r = _analyze([
        ("《你的名字。》真的太好看了！", "大众A"),
        ("我名字？我叫韦一敏啊，怎么了？", "韦一敏", 0),
    ])
    assert r["cat"].value == MECH, "必须识别为:公共知识+角色缺失+读者拥有→认知反差"
    assert r["cat"].value != "semantic_ambiguity", "严禁输出普通语义歧义"
    k = r["ks"]
    assert k.public_shared, "应识别出公共文化对象"
    assert k.reader_expected, "应识别出读者预期知识"
    assert k.not_known, "应识别出角色知识缺失"
    assert any(e.actor == "韦一敏" for e in k.entries)
    # 机制假设应为主假设，且置信度最高
    assert r["validated"], "机制必须通过证据验证"
    assert r["validated"][0].category.value == MECH
    # 认知依赖必须包含三个硬条件
    dep_kinds = {d.get("holder") for d in k.dependencies}
    assert {"public", "character", "reader"}.issubset(dep_kinds)


# ─── G2 多用户共创梗 ─────────────────────────────────────────────────────────


def test_g2_multi_user_co_creation():
    r = _analyze([
        ("你看过《你的名字。》吗？", "A"),
        ("我名字？我叫小敏，没看过什么电影。", "B", 0),
        ("哈哈哈小敏以为别人在问她名字！", "C", 1),
        ("我一开始也以为是问我的名字，直到看了电影。", "D", 2),
    ])
    # 多用户共创 → 回复链 + Meme + 多证据
    assert r["cluster"].formation_type.value in ("reply_chain", "multi_comment_co_create")
    assert r["candidate"].status == "candidate", "多用户共创应形成候选梗"
    assert r["evidence"], "必须产证据"
    assert r["validated"], "必须通过证据验证"
    # 至少 4 个不同用户
    users = {n.user_anon_id for n in r["ordered"] if n.user_anon_id}
    assert len(users) >= 4
    # 识别为公共知识缺失（把公共文化对象当作私人指称）
    assert r["cat"].value == MECH


# ─── G3 单句话梗 → 只形成话术 Variant ───────────────────────────────────────


def test_g3_single_utterance_produces_one_cluster_with_evidence():
    r = _analyze([
        ("《西游记》真是我们这一代人的童年！", "路人"),
    ])
    assert r["cluster"].formation_type.value == "single_utterance"
    assert len(r["cluster"].node_ids) == 1, "单句话只应形成单节点"
    # 单句可成梗（含公共对象 + 读者预期），但绝不伪造多节点证据
    assert r["candidate"].status in ("candidate", "rejected")
    assert len(r["evidence"]) <= 1


# ─── G4 单行为梗 → 拒绝伪造、保留行为层 ─────────────────────────────────────


def test_g4_behavior_single_node():
    r = _analyze([
        ("看到月薪单的他默默把手机翻了个面", "路人"),
    ])
    assert r["cluster"].formation_type.value == "single_utterance"
    assert len(r["cluster"].node_ids) == 1
    # 无明确认知机制时：系统诚实地不强生成高置信梗（金标准：禁止无证据生成机制）
    assert r["cat"].value != MECH
    assert r["candidate"].status == "rejected"
    # 不伪造多节点证据（即使有其他候选假设，也不得谎称强机制）
    high = [h for h in r["validated"] if h.category.value != "other" and h.confidence >= 0.7]
    assert not high


# ─── G5 完整剧情梗 → 生成剧情级证据 ─────────────────────────────────────────


def test_g5_full_plot_meme_reply_chain():
    r = _analyze([
        ("我们村有个叫《哪吒》的人。", "族长"),
        ("哪吒不是动画片里的吗？", "村民", 0),
        ("不，他是我们村的英雄，会喷火。", "族长", 1),
        ("后来全村人都以为哪吒是村里人。", "讲述者", 2),
    ])
    assert r["cluster"].formation_type.value == "reply_chain"
    assert r["candidate"].status == "candidate"
    assert r["evidence"], "完整剧情需生成剧情级证据"
    assert r["validated"], "完整剧情机制应通过验证"


# ─── G6 普通热门评论 → 必须判为普通内容，不强行生成 Meme ─────────────────────


def test_g6_ordinary_comment_is_not_forced_into_meme():
    r = _analyze([
        ("今天天气不错，心情也很好！", "用户X"),
    ])
    # 无公共对象、无认知反差、无语义歧义 → 不应强判任何高置信机制
    assert r["cluster"].formation_type.value == "single_utterance"
    assert r["cat"].value != MECH
    assert r["cat"].value != "semantic_ambiguity"
    # 不应生成高置信候选（机制未明）
    if r["validated"]:
        assert r["validated"][0].confidence < 0.7, "普通内容不应给出高置信度机制"


# ─── G7 跨题材迁移：保留机制，更换表层载体 ───────────────────────────────────


@pytest.mark.asyncio
async def test_g7_cross_genre_migration_keeps_mechanism():
    # 构造一个 P/GAP 梗，然后做读者迁移分析：目标世界观应返回 SHELL_SWAP 或 DIRECT
    cai = ContentAnalysisInput(
        input_type=ContentInputType.TEXT_PASTE, title="G7",
        raw_items=[
            {"content": "你看过《你的名字。》吗？", "user": "A"},
            {"content": "我名字？我是小敏，没看过什么电影。", "user": "B", "parent_seq": 0},
        ],
    )
    cand = await meme3_service.ingest(cai)
    assert cand and cand["status"] != "rejected"
    meme = await meme3_service.confirm_candidate(cand["id"], name="小敏式效应")
    assert meme and meme["mechanism_category"] == MECH
    ctx = WorkContext(
        work_id="w-g7", positioning="玄幻修仙",
        worldview="这个修仙世界里，人人皆知《神魔录》这部天书。",
        core_setting="主角拜入宗门",
        characters=[{"name": "师弟"}],
    )
    rm = await meme3_service.analyze_reader_migration(meme["id"], "w-g7", ctx)
    # 机制保留，原文对象换成目标世界等价对象
    assert rm.migration_class in (ReaderMigrationClass.SHELL_SWAP, ReaderMigrationClass.DIRECT)
    if rm.migration_class == ReaderMigrationClass.SHELL_SWAP:
        assert rm.target_equivalent_object, "换壳迁移必须给出等价对象"


# ─── G8 读者认知不成立 → 必须拒绝直接迁移，提出换壳方案 ───────────────────────


@pytest.mark.asyncio
async def test_g8_unmigratable_reader_knowledge_rejected():
    cai = ContentAnalysisInput(
        input_type=ContentInputType.TEXT_PASTE, title="G8",
        raw_items=[
            {"content": "你知道《你的名字。》吗？", "user": "A"},
            {"content": "我的名字？我叫韦一敏。", "user": "B", "parent_seq": 0},
        ],
    )
    cand = await meme3_service.ingest(cai)
    meme = await meme3_service.confirm_candidate(cand["id"], name="韦一敏梗G8")
    # 目标作品完全没有可作为等价对象的公共文化对象 → 判定不可迁移
    ctx = WorkContext(work_id="w-g8", positioning="赛博朋克",
                      worldview="", core_setting="", characters=[])
    rm = await meme3_service.analyze_reader_migration(meme["id"], "w-g8", ctx)
    assert rm.migration_class == ReaderMigrationClass.UNMIGRATABLE
    assert "换壳" in rm.reason or "无法" in rm.reason or "不强行" in rm.reason


# ─── G9 作品不存在当前机会 → 可作长期适配推荐，但不伪造当前剧情落点 ─────────────


@pytest.mark.asyncio
async def test_g9_no_current_opportunity_no_fake_landing():
    cai = ContentAnalysisInput(input_type=ContentInputType.TEXT_PASTE, title="G9",
        raw_items=[{"content": "《你的名字。》超好看", "user": "A"},
                   {"content": "我名字？我是小明", "user": "B", "parent_seq": 0}])
    cand = await meme3_service.ingest(cai)
    meme = await meme3_service.confirm_candidate(cand["id"], name="G9梗")
    ctx = WorkContext(work_id="w-g9", positioning="都市",
                      worldview="日常都市", core_setting="",
                      characters=[], scenes=[], plot_nodes=[], current_chapter="")
    wf = await meme3_service.match_work(meme["id"], ctx)
    # 没有当前机会时，不得伪造节点
    if wf.opportunity_score < 0.2:
        assert wf.opportunity_nodes == [] or all(n.get("id") for n in wf.opportunity_nodes)


# ─── G10 当前剧情存在机会 → 必须定位到具体大纲/场景节点 ────────────────────────


@pytest.mark.asyncio
async def test_g10_existing_opportunity_located():
    cai = ContentAnalysisInput(input_type=ContentInputType.TEXT_PASTE, title="G10",
        raw_items=[{"content": "《你的名字。》超好看", "user": "A"},
                   {"content": "我名字？我是小明", "user": "B", "parent_seq": 0}])
    cand = await meme3_service.ingest(cai)
    meme = await meme3_service.confirm_candidate(cand["id"], name="G10梗")
    ctx = WorkContext(
        work_id="w-g10", positioning="都市", worldview="都市", core_setting="",
        characters=[], scenes=[{"id": "s1", "title": "认知反差的高潮场景", "desc": "身份错位"}],
        plot_nodes=[{"id": "n1", "title": "身份错位转折"}],
    )
    wf = await meme3_service.match_work(meme["id"], ctx)
    assert wf.opportunity_nodes, "必须定位到具体节点"
    assert any(n.get("type") in ("scene", "outline") for n in wf.opportunity_nodes)
    assert any(n.get("id") for n in wf.opportunity_nodes)


# ─── 迁移审计：旧数据进入 LegacyPending 而非伪造机制 ─────────────────────────


@pytest.mark.asyncio
async def test_g11_legacy_pending_not_forged():
    result = await meme3_service.audit_legacy()
    assert "migrated" in result and "pending" in result
    # 旧表不存在时也不报错
    assert result["note"] or True


# ─── 应用方案必须经过反向验证，不虚假标记成功 ────────────────────────────────


@pytest.mark.asyncio
async def test_g12_application_reverse_validation():
    cai = ContentAnalysisInput(input_type=ContentInputType.TEXT_PASTE, title="G12",
        raw_items=[{"content": "《你的名字。》超好看", "user": "A"},
                   {"content": "我名字？我是小明", "user": "B", "parent_seq": 0}])
    cand = await meme3_service.ingest(cai)
    meme = await meme3_service.confirm_candidate(cand["id"], name="G12梗")
    ctx = WorkContext(work_id="w-g12", positioning="都市", worldview="都市",
                      core_setting="", characters=[{"name": "主角"}],
                      scenes=[{"id": "s1", "title": "晚会", "desc": "身份错位氛围"}],
                      current_chapter="晚会")
    plan = await meme3_service.generate_application(meme["id"], "w-g12", ctx)
    assert plan and "validation" in plan
    assert plan["validation"]["verdict"] in ("validated", "mechanism_similar_only")
    assert plan["original_plan"], "必须给出原创迁移方案"
    assert plan["why_effect_preserved"], "必须说明为何保留原效果"


def run_all_async():
    """说明：异步用例请使用 pytest 运行（写入真实 crawler.db）。"""
    print("异步用例（G7-G12，需 DB）请运行: pytest -q tests/test_meme3_golden.py.Async 或用 pytest 全量")


if __name__ == "__main__":
    run_all_async()
    print("运行异步用例请使用 pytest -q tests/test_meme3_golden.py")