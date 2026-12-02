"""方法卡 → Copilot 上下文 的接线守卫（全程免费，不碰开发库、不调模型）。

钉三件事：
1. **只有 confirmed 的卡有资格进提示词**——pending 是模型的摘抄，不该去指导作者的作品；
2. 超预算的卡要**在块里写明丢了几张**，不许静默少注入；
3. Level 1 技能数超上限时，被挤出提示词的那批必须留痕
   （GEPA 自动技能的置信度普遍高于人工沉淀卡，一旦超上限，作者自己的方法卡会无声消失）。
"""
import logging
from pathlib import Path

import aiosqlite
import pytest

from app.core.database import _init_review_cards
from app.services.methodology import context_provider as cp

MAIN_PY = Path(__file__).resolve().parents[1] / "app" / "main.py"


@pytest.fixture()
async def cards_db(tmp_path, monkeypatch):
    path = tmp_path / "app.db"
    seed = await aiosqlite.connect(str(path))
    seed.row_factory = aiosqlite.Row
    await _init_review_cards(seed)
    await seed.commit()
    await seed.close()

    async def fake(name: str = "app"):
        db = await aiosqlite.connect(str(path))
        db.row_factory = aiosqlite.Row
        return db

    # 三处都要打：context_provider / learning_sources 是函数内 import（打 database 才生效），
    # card_distill_service 是模块顶层 import（必须打它自己的名字）。
    # 少打一处，用例就会偷偷读 backend/data/app.db 真库——第一版就是这样"碰巧绿"的。
    monkeypatch.setattr("app.core.database.get_standalone_db", fake)
    from app.services.methodology import card_distill_service as _svc
    monkeypatch.setattr(_svc, "get_standalone_db", fake)
    return path


async def _add(cards_db, title: str, status: str, verified: int = 1, source: str = "矛盾论"):
    db = await aiosqlite.connect(str(cards_db))
    await db.execute(
        "INSERT INTO method_cards(source_id, source_title, title, origin_theme, "
        "novel_translation, apply_scope, check_prompt, training_question, creation_action, "
        "evidence_quote, evidence_verified, chunk_index, status) "
        "VALUES(1,?,?,?,?,?,?,?,?,?,?,0,?)",
        (source, title, "原始主题", f"转译：{title} 要做的那件事", "章节 / 场景",
         f"删掉这条冲突本章还成立吗（{title}）", f"你这章的决定性冲突是哪一条（{title}）",
         "改一处场景", "原文一句", verified, status),
    )
    await db.commit()
    await db.close()


async def _rows(cards_db):
    db = await aiosqlite.connect(str(cards_db))
    db.row_factory = aiosqlite.Row
    rows = await (await db.execute(
        "SELECT id, title, status, usage_count, last_used_at FROM method_cards ORDER BY id"
    )).fetchall()
    await db.close()
    return [dict(r) for r in rows]


async def test_only_confirmed_cards_enter_the_prompt(cards_db):
    await _add(cards_db, "待确认卡", "pending")
    await _add(cards_db, "被驳回卡", "rejected")
    assert await cp._build_method_card_block() is None, "没有一张确认卡就不该注入"

    await _add(cards_db, "主要矛盾分析", "confirmed")
    block = await cp._build_method_card_block()
    assert block and "主要矛盾分析" in block
    assert "待确认卡" not in block and "被驳回卡" not in block
    assert "作者确认过" in block
    assert "来自「矛盾论」第 0 块" in block


async def test_budget_overflow_is_named_not_silent(cards_db, monkeypatch):
    monkeypatch.setattr(cp, "_METHOD_CARD_BUDGET", 260)
    monkeypatch.setattr(cp, "_METHOD_CARD_LIMIT", 6)
    for i in range(9):
        await _add(cards_db, f"方法卡{i}", "confirmed")
    block = await cp._build_method_card_block()
    assert block
    kept = block.count("\n- 【")
    assert 1 <= kept < 9, f"预算内应只装下几张，实际 {kept} 张"
    assert f"另有 {9 - kept} 张已确认方法卡因上下文预算未列出" in block, block[-200:]


async def test_unverified_evidence_is_labelled(cards_db):
    await _add(cards_db, "证据没核过的卡", "confirmed", verified=0)
    block = await cp._build_method_card_block()
    assert "原文证据未逐字回查，作者已核" in block


async def test_long_bracketed_source_title_stays_balanced(cards_db):
    """书名本身带《》且很长时，来源那一截不许留下孤括号（模型会读成引用错乱）"""
    await _add(cards_db, "长书名卡", "confirmed",
               source="《对话处理技巧》内容的客观梳理，聚焦网文创作中对话写作的核心逻辑、分类")
    block = await cp._build_method_card_block()
    line = [l for l in block.splitlines() if "长书名卡" in l][0]
    assert "《" not in line and "》" not in line, line
    assert "来自「对话处理技巧内容的客观梳理，聚焦网文…」第 0 块" in line, line
    assert "…」第 0 块" in line, line


async def test_prompt_block_endpoint_matches_copilot_wording(cards_db):
    """编辑器助手走的是这个端点（/api/ai/chat 透传，前端只能贴现成块）。

    钉的是"两处消费同一份口径"：端点返回的块必须和 Copilot 用的那块一字不差，
    否则前后端会各自长出一份'已确认卡怎么用'。
    """
    from app.api.learning_methods import prompt_block

    await _add(cards_db, "主要矛盾分析", "confirmed")
    await _add(cards_db, "还没核过的", "pending")
    data = (await prompt_block())["data"]
    copilot_block = await cp._build_method_card_block()
    assert data["block"] == copilot_block, "端点与 Copilot 两块内容漂移了"
    assert data["cards_used"] == 1 and data["cards_dropped"] == 0
    assert "还没核过的" not in data["block"]

    empty = (await prompt_block())["data"]
    assert empty["cards_used"] == 1, "确认过的卡不会因为取了一次就消失"


async def test_usage_counts_only_real_delivery(cards_db):
    """确认 ≠ 用上。usage 只在"真的随一次对话发出去"时 +1，pending 卡一律不计。"""
    await _add(cards_db, "已确认卡", "confirmed")
    await _add(cards_db, "待确认卡", "pending")
    rows = await _rows(cards_db)
    conf = [r for r in rows if r["status"] == "confirmed"][0]
    pend = [r for r in rows if r["status"] == "pending"][0]

    marked = await cp.mark_cards_used([conf["id"], pend["id"], 999999, "abc"])
    assert marked == 1, "只有确认卡该被记上，未知/非数字 id 要丢掉"
    rows = await _rows(cards_db)
    assert [r for r in rows if r["id"] == conf["id"]][0]["usage_count"] == 1
    assert [r for r in rows if r["id"] == pend["id"]][0]["usage_count"] == 0

    await cp.mark_cards_used([conf["id"]])
    rows = await _rows(cards_db)
    got = [r for r in rows if r["id"] == conf["id"]][0]
    assert got["usage_count"] == 2 and got["last_used_at"], "第二次要累加并留下时间"


async def test_copilot_marks_usage_and_not_when_dropped(cards_db, monkeypatch):
    """预算把方法卡块整块丢掉时，不许记成"用过"。"""
    async def none_block(*a, **kw):
        return None

    async def fat_block(*a, **kw):
        return "矛" * 1500  # 单独就把 1600 预算吃掉大半

    monkeypatch.setattr(cp, "_build_stakeholder_block", none_block)
    monkeypatch.setattr(cp, "_build_cognition_block", none_block)
    monkeypatch.setattr(cp, "_build_strata_block", none_block)
    monkeypatch.setattr(cp, "_build_candidate_block", none_block)
    await _add(cards_db, "会被带上的卡", "confirmed")

    monkeypatch.setattr(cp, "_build_contradiction_block", none_block)
    out = await cp.build_copilot_methodology_context("1", "这章怎么写")
    assert "会被带上的卡" in out
    rows = await _rows(cards_db)
    assert [r for r in rows if r["title"] == "会被带上的卡"][0]["usage_count"] == 1

    # 现在把矛盾块撑满预算：方法卡整块被丢，用量必须停在 1 而不是 2
    monkeypatch.setattr(cp, "_build_contradiction_block", fat_block)
    out2 = await cp.build_copilot_methodology_context("1", "这章怎么写")
    assert "会被带上的卡" not in out2
    rows = await _rows(cards_db)
    assert [r for r in rows if r["title"] == "会被带上的卡"][0]["usage_count"] == 1, \
        "没送进模型却记了一次，等于把计数做假"


async def test_summary_names_never_used_cards(cards_db):
    from app.api.learning_methods import UsedBody, mark_used, prompt_block
    from app.services.methodology.card_distill_service import card_summary

    await _add(cards_db, "从没带上的卡", "confirmed")
    await _add(cards_db, "用过一次的卡", "confirmed")
    data = (await prompt_block())["data"]
    assert len(data["card_ids"]) == 2, "注入块必须把 id 一起给前端，否则用量数不到具体卡"
    target = [r for r in await _rows(cards_db) if r["title"] == "用过一次的卡"][0]
    await mark_used(UsedBody(card_ids=[target["id"]]))

    s = await card_summary()
    assert s["never_used"] == 1 and s["total_uses"] == 1 and s["confirmed"] == 2
    assert s["promoted_to_skill"] == 0


async def test_copilot_context_composes_the_method_block(cards_db, monkeypatch):
    """整条组装链上真的带上它（其余块打桩成空，免得被优先级/预算挤掉看不出接线）"""
    async def none_block(*a, **kw):
        return None

    for fn in ("_build_contradiction_block", "_build_stakeholder_block",
               "_build_cognition_block", "_build_strata_block", "_build_candidate_block"):
        monkeypatch.setattr(cp, fn, none_block)
    await _add(cards_db, "认知循环", "confirmed")

    out = await cp.build_copilot_methodology_context("1", "这章怎么写")
    assert "认知循环" in out
    assert out.startswith("\n\n")


async def test_level1_cap_reports_what_it_drops(monkeypatch, caplog):
    """超出上限时，被挤出的技能必须留痕——不然作者的方法卡是"无声消失"的。

    这里喂 17 个高置信度 GEPA 技能 + 1 个人工卡，逼出截断分支。
    """
    from app.core import prompt_layer_assembler as pl
    import app.core.skill_curator as sc
    import app.core.gepa_learner as gl

    class FakeGepaSkill:
        def __init__(self, i):
            self.id = f"gepa_{i}"
            self.name = f"gepa_{i}"
            self.description = "自动学习"
            self.trigger_pattern = ""
            self.confidence = 0.9

    monkeypatch.setattr(sc.SkillCurator, "list_skills", lambda self: {
        "success": True,
        "skills": [{"name": "method_card_1", "description": "作者确认的方法卡",
                    "when_to_use": "章节"}],
    })
    monkeypatch.setattr(gl.SkillRepository, "load_all_skills",
                        lambda self: [FakeGepaSkill(i) for i in range(pl._LEVEL1_SKILL_CAP + 2)])

    with caplog.at_level(logging.WARNING, logger="app.core.prompt_layer_assembler"):
        meta = pl.SkillContextLoader().load_level1_metadata()

    assert len(meta) == pl._LEVEL1_SKILL_CAP
    assert not any(m["id"] == "method_card_1" for m in meta), "低置信度人工卡被挤出上限（本用例要的就是这个场景）"
    assert "被挤出提示词" in caplog.text, caplog.text
    assert "method_card_1" in caplog.text


def test_method_card_table_ddl_is_in_self_heal_path():
    """表由自愈建出，否则第一次注入就 'no such table'（学习来源库当天就踩过）"""
    src = (MAIN_PY.parent / "core" / "database.py").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS method_cards" in src
    assert "async def _build_method_card_block" in (
        MAIN_PY.parent / "services" / "methodology" / "context_provider.py"
    ).read_text(encoding="utf-8")
