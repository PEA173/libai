"""方法卡提炼管线（原文 → 方法卡 → 技能）守卫。

全程免费：LLM 一律 mock，库在 tmp_path，技能文件写在临时目录。

守的是这条链最容易骗过人的四件事：
1. **成本**：同一块重跑不许再烧一次（指纹命中就 SKIP，并且要报出被跳过的块数）；
2. **证据**：卡上摘的"原文"必须在所给片段里逐字找得到，找不到就标 verified=0，
   不许悄悄把模型的改写当成原著；
3. **人工确认这道门**：pending 的卡直接登记为技能必须失败；
4. **计数只报真正生效的量**：块数、进模型的字数、被砍的字数与字数、失败的块号都得点名。
"""
import json
from pathlib import Path

import aiosqlite
import pytest

from app.api.learning_methods import router
from app.core.database import _init_review_cards
from app.services.methodology import card_distill_service as svc

MAIN_PY = Path(__file__).resolve().parents[1] / "app" / "main.py"


# ---------- 测试语料：每段都是一句可逐字引用的原文 ----------
PARA_A = "第一段：捉住主要矛盾，一切问题就迎刃而解。"
PARA_B = "第二段：不调查不发言，先把具体的人和事看清楚。"
PARA_C = "第三段：删掉它故事就不成立的那一条，才是主线。"
SOURCE_TEXT = "\n\n".join([PARA_A, PARA_B, PARA_C])


def _card(title: str, quote: str, **kw) -> dict:
    base = {
        "title": title,
        "origin_theme": "原文这段在讲如何抓重点",
        "novel_translation": "先定主要矛盾再排章节阻力",
        "apply_scope": ["章节", "场景"],
        "check_prompt": "删掉这条冲突，本章还成立吗？",
        "training_question": "你这章真正决定走向的那一条是什么？",
        "creation_action": "把次要冲突压成一句或删掉",
        "evidence_quote": quote,
    }
    base.update(kw)
    return base


def _llm_cards(cards) -> str:
    return json.dumps({"cards": cards}, ensure_ascii=False)


class FakeLLM:
    """按收到的片段真实内容回证据，顺便记录被调用了几次（成本断言用）"""

    def __init__(self, cards_factory=None, fail_on=(), fail_exc=None):
        self.calls = []
        self._cards_factory = cards_factory or (lambda chunk: [_card("抓主要矛盾", PARA_A)])
        self._fail_on = set(fail_on)
        # 真跑实测过的是两种坏法：JSON 解析失败（ValueError）和供应商链耗尽（RuntimeError 等）
        self._fail_exc = fail_exc or ValueError

    async def __call__(self, messages, *, temperature=None, max_tokens=None):
        self.calls.append(messages)
        n = len(self.calls)
        if n in self._fail_on:
            raise self._fail_exc("503: AI 服务暂时不可用 (Provider nvidia timed out after 120s)")
        content = messages[1]["content"]
        # 喂进去的是「抬头 + 原文片段」，证据必须取自真正的原文那一段，
        # 否则逐字回查会因为我们自己拼了前缀而假失败
        chunk = content.split("原文片段：\n", 1)[-1]
        return _llm_cards(self._cards_factory(chunk))


@pytest.fixture()
async def db_file(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    seed = await aiosqlite.connect(str(path))
    seed.row_factory = aiosqlite.Row
    await _init_review_cards(seed)  # 真实 DDL：learning_sources 与 method_cards 都在这里
    await seed.commit()
    await seed.close()

    async def fake(name: str = "app"):
        db = await aiosqlite.connect(str(path))
        db.row_factory = aiosqlite.Row
        return db

    # 两处都要打：learning_sources 是在函数体里 import（打 database 模块才生效），
    # card_distill_service 是模块顶层 import（必须打它自己的名字）。
    # 少打一处就会把测试数据写进 backend/data/app.db 真库——第一版就漏在这。
    monkeypatch.setattr("app.core.database.get_standalone_db", fake)
    monkeypatch.setattr(svc, "get_standalone_db", fake)
    return path


async def _add_source(content: str = SOURCE_TEXT, title: str = "矛盾论") -> int:
    from app.api.learning_sources import SourceCreate, create_source
    out = await create_source(SourceCreate(title=title, author="", category="classic", content=content))
    return int(out["data"]["id"])


# ---------- 1. 切块 ----------

def test_split_chunks_respects_budget_and_keeps_paragraphs_whole():
    text = "\n\n".join([("句子" * 40)] * 5)
    chunks = svc.split_chunks(text, chunk_chars=1000)
    assert chunks, "切空了"
    assert all(c["chars"] <= 1000 for c in chunks)
    assert chunks[0]["text"] in text, "块必须是原文的连续子串，否则逐字回查无从谈起"
    assert [c["index"] for c in chunks] == list(range(len(chunks)))


def test_split_chunks_merges_tiny_tail():
    text = "一" * 3000 + "\n\n" + "太短的尾巴"
    chunks = svc.split_chunks(text, chunk_chars=2000)
    assert chunks[-1]["chars"] >= svc.MIN_CHUNK_CHARS or len(chunks) == 1, "尾块该并回上一块"


def test_plan_reports_dropped_chunks_and_chars():
    content = "\n\n".join(["段" * 3000 for _ in range(10)])
    plan = svc.plan_chunks(content, max_chunks=2)
    assert plan["chunks_used"] == 2
    assert plan["chunks_dropped"] == plan["chunks_total"] - 2
    assert plan["dropped_chars"] > 0, "被砍掉的字数必须报出来，不能只说'已处理'"


# ---------- 2. 规范化与逐字回查 ----------

def test_normalize_verifies_evidence_and_flags_fabrication():
    chunk = PARA_A + "\n\n" + PARA_B
    parsed = {"cards": [
        _card("甲", PARA_A),                          # 逐字在块里 → verified
        _card("乙", "原著其实没写过这句话"),           # 编的 → verified=0 但仍保留
    ]}
    cards, unverified = svc._normalize_cards(parsed, chunk)
    assert len(cards) == 2
    assert cards[0]["evidence_verified"] == 1
    assert cards[1]["evidence_verified"] == 0
    assert unverified == 1, "编造的证据必须被数出来"


def test_evidence_matcher_ignores_markup_not_wording():
    """判据要抓"改了词序"，不能冤枉"抄掉了 markdown 装饰"。

    2026-10-03 真跑第一版就是把 **加粗** 和 “” 当差异判失败，
    于是报出"通过率 25%"——那是我的尺读不懂，不是模型没抄。
    """
    chunk = "第一，**名台词的成功**依赖于整体故事背景；第二，通过“对话者的情绪”赋予势能。"
    # 同词序、去掉加粗与引号、把 “” 写成 、 ——算抄对
    ok = svc._normalize_cards({"cards": [
        _card("甲", "名台词的成功依赖于整体故事背景"),
        _card("乙", "通过对话者的情绪，赋予势能"),
    ]}, chunk)
    assert [c["evidence_verified"] for c in ok[0]] == [1, 1], ok
    assert ok[1] == 0
    # 换了词序（概括/拼接）——必须判不出来
    bad = svc._normalize_cards({"cards": [
        _card("丙", "名台词依靠整体背景与读者共情，第二点说明情绪很重要"),
    ]}, chunk)
    assert bad[0][0]["evidence_verified"] == 0
    assert bad[1] == 1


def test_normalize_drops_cards_without_translation_and_caps_count():
    chunk = PARA_A
    parsed = {"cards": [
        _card("只有标题", PARA_A, novel_translation=""),
        _card("灌水甲", PARA_A), _card("灌水乙", PARA_A), _card("灌水丙", PARA_A),
        _card("灌水丁", PARA_A), _card("灌水戊", PARA_A),
    ]}
    cards, _ = svc._normalize_cards(parsed, chunk)
    assert [c["title"] for c in cards] == ["灌水甲", "灌水乙", "灌水丙", "灌水丁"], \
        "没转译的不算卡，且一块最多出 " + str(svc.MAX_CARDS_PER_CHUNK) + " 张"


def test_scope_only_accepts_the_four_granularities():
    assert svc._as_scope(["章节", "世界设定"]) == "章节"
    assert svc._as_scope("作品和场景都要看") == "作品 / 场景"


# ---------- 3. 提炼主流程 ----------

async def test_distill_persists_pending_cards(db_file, monkeypatch):
    sid = await _add_source()
    fake = FakeLLM(lambda chunk: [_card("抓主要矛盾", PARA_A), _card("先看具体的人和事", PARA_B)])
    monkeypatch.setattr(svc, "call_llm", fake)
    out = await svc.distill_method_cards(sid)

    assert out["stats"]["cards_new"] == 2
    assert out["persisted"] is True
    cards = await svc.list_method_cards(source_id=sid)
    assert {c["status"] for c in cards} == {"pending"}, "AI 提炼出来的一律 pending"
    assert cards[0]["source_title"] == "矛盾论"
    assert fake.calls, "真调过模型"


async def test_distill_is_cost_idempotent_on_rerun(db_file, monkeypatch):
    sid = await _add_source()
    fake = FakeLLM()
    monkeypatch.setattr(svc, "call_llm", fake)
    first = await svc.distill_method_cards(sid)
    calls_after_first = len(fake.calls)
    assert calls_after_first >= 1

    second = await svc.distill_method_cards(sid)
    assert len(fake.calls) == calls_after_first, "重跑不许再烧一次 LLM"
    assert second["stats"]["chunks_skipped_cost"] == first["stats"]["chunks_used"]
    assert second["stats"]["cards_new"] == 0
    assert len(await svc.list_method_cards(source_id=sid)) == first["stats"]["cards_new"]


async def test_distill_survives_one_failing_chunk_and_names_it(db_file, monkeypatch):
    """一块被供应商抖坏，不许整批失败、更不许装作跑完"""
    # 两段各 ~3000 字：CHUNK_CHARS=4000 下必然切成两块（一段一世界）
    long_a = "甲" + "甲乙丙丁" * 750
    long_b = "乙" + "乙丙丁甲" * 750
    assert svc.CHUNK_CHARS < len(long_a) + len(long_b) < 2 * svc.CHUNK_CHARS
    sid = await _add_source(content=long_a + "\n\n" + long_b)
    # 证据直接取自"这次真正喂进去的那一块"，才验得出跨块失败后另一半仍能落库
    fake = FakeLLM(lambda chunk: [_card("抓主要矛盾", chunk[:20])], fail_on={1})
    monkeypatch.setattr(svc, "call_llm", fake)
    out = await svc.distill_method_cards(sid, max_chunks=2)

    assert out["stats"]["chunks_used"] == 2
    assert out["stats"]["chunks_failed"] == 1
    assert out["failed_chunks"], "必须点名是哪一块坏了"
    assert out["stats"]["cards_new"] >= 1, "坏一块不拖累另一块的产出"
    assert out["stats"]["cards_unverified"] == 0, "取的是原文子串，逐字回查必须过"


async def test_chunk_returning_no_cards_is_counted_not_silently_ok(db_file, monkeypatch):
    """模型回了合法 JSON 但一张可用卡都没有：这算"空手而归"，不许算成功。

    2026-10-03 真跑就是撞在这上面：3 块调用、1 块失败、0 张卡，而"成功的那两块"
    到底回成什么形状，日志里一个字都没有——排查只能靠猜。
    """
    sid = await _add_source()
    fake = FakeLLM(lambda chunk: [])  # {"cards": []}
    monkeypatch.setattr(svc, "call_llm", fake)
    out = await svc.distill_method_cards(sid)
    assert out["stats"]["chunks_used"] >= 1
    assert out["stats"]["chunks_empty"] == out["stats"]["chunks_used"]
    assert out["stats"]["cards_new"] == 0
    assert out["empty_shapes"], "必须把顶层键报出来"

    class WrongShape:
        async def __call__(self, messages, *, temperature=None, max_tokens=None):
            return json.dumps({"result": "我给你写了段散文，没有 cards"}, ensure_ascii=False)

    monkeypatch.setattr(svc, "call_llm", WrongShape())
    out2 = await svc.distill_method_cards(sid)
    assert out2["stats"]["chunks_empty"] == out2["stats"]["chunks_used"]
    assert any("result" in s for s in out2["empty_shapes"])


async def test_provider_failure_midway_keeps_earlier_spend(db_file, monkeypatch):
    """2026-10-03 真跑炸出来的那条：第 2 块 429→超时（非 ValueError），
    第 1 块已经成功的卡必须已经在库里，不能整批 502 把烧出来的东西丢掉。"""
    long_a = "甲" + "甲乙丙丁" * 750
    long_b = "乙" + "乙丙丁甲" * 750
    sid = await _add_source(content=long_a + "\n\n" + long_b)

    class Boom(Exception):
        """llm_helper 回退链耗尽时抛的就是这种非 ValueError"""

    fake = FakeLLM(lambda chunk: [_card("抓主要矛盾", chunk[:20])], fail_on={2}, fail_exc=Boom)
    monkeypatch.setattr(svc, "call_llm", fake)
    out = await svc.distill_method_cards(sid, max_chunks=2)

    assert out["stats"]["chunks_failed"] == 1
    assert out["stats"]["cards_new"] == 1, "第 1 块的产出要保住"
    assert out["failed_reasons"], "失败原因要点名（供供应商稳定性取数）"
    persisted = await svc.list_method_cards(source_id=sid)
    assert len(persisted) == 1, "已经花的钱已经落库，不是只在返回值里"
    # 重跑：坏掉的那块再试一次，成功的那块不重复付费；同名卡跨轮次也不许再堆
    ok = FakeLLM(lambda chunk: [_card("抓主要矛盾", chunk[:20])])
    monkeypatch.setattr(svc, "call_llm", ok)
    again = await svc.distill_method_cards(sid, max_chunks=2)
    assert again["stats"]["chunks_skipped_cost"] == 1
    assert again["stats"]["chunks_used"] == 1
    assert again["stats"]["cards_deduped"] == 1, "同名卡第二张不该再入库"
    assert again["stats"]["cards_new"] == 0
    assert len(await svc.list_method_cards(source_id=sid)) == 1


async def test_distill_dedupes_same_title_across_chunks(db_file, monkeypatch):
    """模型跨块很爱重复出同一张卡：同名只留第一张，并且要报出被去掉几张"""
    long_a = "甲" + "甲乙丙丁" * 750
    long_b = "乙" + "乙丙丁甲" * 750
    sid = await _add_source(content=long_a + "\n\n" + long_b)
    fake = FakeLLM(lambda chunk: [
        _card("同一个名字", chunk[:20]),
        _card("另一个方法", chunk[-20:]),
    ])
    monkeypatch.setattr(svc, "call_llm", fake)
    out = await svc.distill_method_cards(sid, max_chunks=2)

    assert len(fake.calls) == 2
    # 两块返回的是同名的两张卡（模型跨块复读的典型形状）
    assert out["stats"]["cards_deduped"] == 2, "两块同名的两张卡都应被去掉，只留第一块那份"
    assert out["stats"]["cards_new"] == 2
    titles = [c["title"] for c in await svc.list_method_cards(source_id=sid)]
    assert sorted(titles) == ["另一个方法", "同一个名字"]


async def test_distill_rejects_missing_or_empty_source(db_file, monkeypatch):
    monkeypatch.setattr(svc, "call_llm", FakeLLM())
    with pytest.raises(ValueError):
        await svc.distill_method_cards(9999)


async def test_estimate_costs_zero_tokens(db_file, monkeypatch):
    """预演必须真免费——它是"点开始之前先看一眼"的那一眼"""
    sid = await _add_source()
    fake = FakeLLM()
    monkeypatch.setattr(svc, "call_llm", fake)
    data = await svc.estimate_distill(sid, max_chunks=1)
    assert fake.calls == []
    assert data["chunks_to_call"] == 1
    assert data["total_chars"] == len(SOURCE_TEXT)
    assert data["fed_chars"] <= data["total_chars"]


# ---------- 4. 人工确认这道门 ----------

async def test_only_confirmed_cards_can_become_skills(db_file, monkeypatch, tmp_path):
    sid = await _add_source()
    fake = FakeLLM(lambda chunk: [_card("抓主要矛盾", PARA_A)])
    monkeypatch.setattr(svc, "call_llm", fake)
    out = await svc.distill_method_cards(sid)
    card_id = out["card_ids"][0]

    # 未确认就登记 → 必须挡住
    with pytest.raises(ValueError) as ei:
        await svc.promote_card_to_skill(card_id)
    assert "确认" in str(ei.value)

    skills_dir = tmp_path / "skills"
    import app.core.skill_curator as sc
    monkeypatch.setattr(sc, "SKILLS_DIR", skills_dir)

    card = await svc.resolve_method_card(card_id, "confirmed")
    assert card["status"] == "confirmed"
    promoted = await svc.promote_card_to_skill(card_id)
    assert promoted["skill_name"] == f"method_card_{card_id}"
    # T-323：技能唯一落盘形态是 <name>/SKILL.md（平铺 .md 运行时读不到）
    written = list(skills_dir.glob("method_card_*/SKILL.md"))
    assert len(written) == 1, "确认后要在 skills/ 下真落一份可被运行时读到的 SKILL.md"
    body = written[0].read_text(encoding="utf-8")
    assert PARA_A in body and "抓主要矛盾" in body
    assert "原文证据" in body and "训练题" in body
    again = await svc.get_method_card(card_id)
    assert again["skill_name"] == promoted["skill_name"]


async def test_reject_keeps_the_reason(db_file, monkeypatch):
    sid = await _add_source()
    fake = FakeLLM(lambda chunk: [_card("抓主要矛盾", PARA_A)])
    monkeypatch.setattr(svc, "call_llm", fake)
    out = await svc.distill_method_cards(sid)
    cid = out["card_ids"][0]
    card = await svc.resolve_method_card(cid, "rejected", "这就是摘抄不是方法")
    assert card["status"] == "rejected"
    assert card["reject_reason"] == "这就是摘抄不是方法"
    assert card["resolved_at"]
    with pytest.raises(ValueError):
        await svc.resolve_method_card(cid, "maybe")


async def test_summary_reports_effective_counts(db_file, monkeypatch):
    sid = await _add_source()
    fake = FakeLLM(lambda chunk: [_card("甲卡", PARA_A), _card("乙卡", "查不到的假证据")])
    monkeypatch.setattr(svc, "call_llm", fake)
    out = await svc.distill_method_cards(sid)
    assert out["stats"]["cards_unverified"] == 1
    await svc.resolve_method_card(out["card_ids"][0], "confirmed")

    s = await svc.card_summary(sid)
    assert s["pending"] == 1 and s["confirmed"] == 1
    assert s["evidence_unverified"] == 1, "证据查不到的数量必须单列，不能混在总数里"
    assert s["total"] == 2


# ---------- 5. 反哺：作者驳回要真的影响下一轮 ----------

def test_rejection_feedback_empty_when_nothing_rejected():
    assert svc.rejection_feedback([]) == ("", "")


def test_rejection_feedback_names_titles_and_changes_rev():
    text, rev = svc.rejection_feedback([{"title": "人设素材建库", "reason": "这是摘抄不是方法"}])
    assert "作者已经驳掉的形状" in text
    assert "人设素材建库" in text and "这是摘抄不是方法" in text
    assert rev and rev != svc.rejection_feedback([{"title": "别的", "reason": ""}])[1]
    # 同一批驳回 → 同一个 rev（不该每次都不一样，否则等于永远重烧）
    assert rev == svc.rejection_feedback([{"title": "人设素材建库", "reason": "这是摘抄不是方法"}])[1]


async def test_rejections_reach_the_next_distill_prompt(db_file, monkeypatch):
    """驳回必须真的进下一次提示词，并且让已烧过的块重烧——否则"反哺"只是把理由存起来看。"""
    sid = await _add_source()
    fake = FakeLLM(lambda chunk: [_card("抓主要矛盾", chunk[:20]), _card("人设素材建库", chunk[-20:])])
    monkeypatch.setattr(svc, "call_llm", fake)
    first = await svc.distill_method_cards(sid, max_chunks=1)
    assert first["stats"]["cards_new"] == 2
    assert "作者已经驳掉的形状" not in fake.calls[0][1]["content"]

    ids = first["card_ids"]
    await svc.resolve_method_card(ids[1], "rejected", "这就是摘抄，不是方法")

    # 重跑：没驳回前指纹会全部跳过，驳回后那一块必须重烧
    again = FakeLLM(lambda chunk: [_card("抓主要矛盾", chunk[:20])])
    monkeypatch.setattr(svc, "call_llm", again)
    second = await svc.distill_method_cards(sid, max_chunks=1)
    assert second["stats"]["chunks_skipped_cost"] == 0, "驳过还被指纹全跳过 = 反馈永不生效"
    assert again.calls, "应该真的重烧了这一块"
    prompt = again.calls[0][1]["content"]
    assert "作者已经驳掉的形状" in prompt and "人设素材建库" in prompt
    assert "这就是摘抄，不是方法" in prompt

    est = await svc.estimate_distill(sid, max_chunks=1)
    assert est["author_rejections"] == 1
    assert est["reburn_due_to_feedback"] is True


async def test_no_rejections_means_no_spurious_reburn(db_file, monkeypatch):
    """没驳回过时，重跑必须仍然全部跳过——不能为了"看起来在学"就反复烧钱。"""
    sid = await _add_source()
    fake = FakeLLM(lambda chunk: [_card("抓主要矛盾", chunk[:20])])
    monkeypatch.setattr(svc, "call_llm", fake)
    await svc.distill_method_cards(sid, max_chunks=1)
    calls_after = len(fake.calls)

    again = await svc.distill_method_cards(sid, max_chunks=1)
    assert len(fake.calls) == calls_after
    assert again["stats"]["chunks_skipped_cost"] == 1
    est = await svc.estimate_distill(sid, max_chunks=1)
    assert est["author_rejections"] == 0 and est["reburn_due_to_feedback"] is False


async def test_summary_counts_usage_and_never_used(db_file, monkeypatch):
    """盘点里"确认过但一次都没带上"必须单列——这是这条链最容易假装成功的形状。"""
    sid = await _add_source()
    fake = FakeLLM(lambda chunk: [_card("抓主要矛盾", chunk[:20]), _card("另一个方法", chunk[-20:])])
    monkeypatch.setattr(svc, "call_llm", fake)
    out = await svc.distill_method_cards(sid, max_chunks=1)
    for cid in out["card_ids"]:
        await svc.resolve_method_card(cid, "confirmed")

    s0 = await svc.card_summary(sid)
    assert s0["confirmed"] == 2 and s0["never_used"] == 2 and s0["total_uses"] == 0

    from app.services.methodology.context_provider import mark_cards_used
    await mark_cards_used([out["card_ids"][0]])
    s1 = await svc.card_summary(sid)
    assert s1["never_used"] == 1 and s1["total_uses"] == 1


# ---------- 6. 挂载与路径 ----------

def test_method_router_paths_and_mount():
    paths = {r.path for r in router.routes}
    assert {
        "/api/learning/methods/distill", "/api/learning/methods/estimate",
        "/api/learning/methods/list", "/api/learning/methods/resolve",
        "/api/learning/methods/promote", "/api/learning/methods/summary",
    } <= paths
    assert not any(p.startswith("/api/api/") for p in paths)
    src = MAIN_PY.read_text(encoding="utf-8")
    assert "from app.api.learning_methods import router as learning_methods_router" in src
    assert "app.include_router(learning_methods_router)" in src
