# backend/tests/test_prompt_migration_iii.py
"""
③ Prompt 治理主线专项测试（ai_prose×2 / incubate×3 / market / ranking + fallback 结构化）

覆盖 ③ 验证项中可机器判定的部分：
  1. 编辑能力链（硬约束①）：设置页编辑 → Registry draft(v2+) → publish → effective
     → load_model_config（后端）/ get_prompt（前端经 GET）同读；重复编辑持续可用；
     unchanged 跳过不产生版本噪声；未携带字段 not_sent 不动 Registry（防陈旧覆盖）。
  2. effective 落盘链：publish → config/prompts/{pid}.md 落盘 → get_prompt 同读。
  3. Coverage Invariant 机器判定：source_mode=canonical_registry（DB 可查询）+
     published≥1 + 文件落盘 + get_prompt 返回 Registry 内容（code default 不为正常路径）。
  4. fallback 隔离：Registry 读取异常才回退 _DEFAULT_*；model_config.json 旧值
     不参与 effective（强制覆盖）。
  5. legacy 导入：用户历史编辑升版本；新/旧代码默认判非编辑；幂等。
  6. 无第二 Store / 第二 effective pipeline 取证（源码级）。
  7. render_skeleton 安全守卫：用户编辑引入裸 `{` 不炸链路。
  8. pending 收敛静态口径：PENDING=2、RETIRED=2；aris_identity v2 保持 draft。
"""
from pathlib import Path

import aiosqlite
import pytest

from app.services import prompt_adoption as pa
from app.services import prompt_versioning as pv


# ============================================================
# 夹具（与 test_prompt_versioning 同款隔离：临时库 + 临时 prompts/model_config）
# ============================================================

@pytest.fixture
async def env(monkeypatch, tmp_path):
    db_path = str(tmp_path / "prompt_migration_iii.db")

    async def fake_standalone(name="app"):
        conn = await aiosqlite.connect(db_path)
        conn.row_factory = aiosqlite.Row
        return conn

    monkeypatch.setattr(pv, "get_standalone_db", fake_standalone)
    from app.services import prompt_evaluation as pe
    monkeypatch.setattr(pe, "get_standalone_db", fake_standalone)

    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    monkeypatch.setattr(pv, "PROMPTS_DIR", prompts_dir)

    from app.core import llm_helper, prompt_registry
    monkeypatch.setattr(prompt_registry, "PROMPTS_DIR", prompts_dir)
    # Skill 迁移（2026-10-22）：隔离内置技能层（config/skills）——本文件断言的是
    # 「Registry 文件缺位 → 代码 default 接管」，技能真源不得穿透测试隔离
    builtin_skills_dir = tmp_path / "skills_builtin"
    builtin_skills_dir.mkdir()
    monkeypatch.setattr(prompt_registry, "SKILLS_DIR", builtin_skills_dir)
    # 发布落盘目标（prompt_versioning.BUILTIN_SKILLS_DIR）也必须隔离：
    # 未 patch 时 publish 会直接写生产 config/skills/<id>/SKILL.md（2026-10-23 实测污染）。
    monkeypatch.setattr(pv, "BUILTIN_SKILLS_DIR", builtin_skills_dir)
    prompt_registry._cache.clear()
    # 必须是 Path：safe_load_json 依赖 path.exists()（patch 成 str 会让
    # load_model_config / legacy 导入静默走 except 分支）
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", tmp_path / "model_config.json")

    yield {"prompts_dir": prompts_dir, "db_path": db_path}

    prompt_registry._cache.clear()


def _read_registry_file(env, pid: str) -> str:
    """落盘内容（清 mtime 缓存读，避免测试内同 tick 发布的缓存抖动）。"""
    from app.core import prompt_registry
    prompt_registry._cache.clear()
    return (env["prompts_dir"] / f"{pid}.md").read_text(encoding="utf-8").strip()


MIGRATED_KEYS = (
    "ai_prose_generation_skeleton",
    "ai_prose_candidate_skeleton",
    "incubate_assistant_chat",
    "incubate_assistant_draft",
    "incubate_ranking_scan",
    "market_analysis_prompt",
    "ranking_analysis_prompt",
)


# ============================================================
# 1. 编辑能力链（硬约束①）
# ============================================================

async def test_edit_chain_publishes_and_reads_back_both_sides(env):
    """硬约束①：market/ranking 用户编辑链路存在且持续可用（非一次性迁移）。"""
    from app.core import prompt_registry
    from app.api.ai import update_model_config

    r = await pa.register_adopted_prompts(actor="test")
    assert len(r["registered"]) == 25

    # --- 第一次编辑：设置页 PUT → draft+publish ---
    resp = await update_model_config({
        "marketAnalysisPrompt": "用户编辑的市场分析提示词 v2",
        "rankingAnalysisPrompt": "用户编辑的榜单分析提示词 v2",
    })
    assert resp["code"] == 0
    sync = resp["registry_sync"]
    assert sync["market_analysis_prompt"]["synced"] is True
    assert sync["market_analysis_prompt"]["version"] == 2
    assert sync["market_analysis_prompt"]["reason"] == "draft_created_and_published"
    assert sync["ranking_analysis_prompt"]["synced"] is True
    assert sync["ranking_analysis_prompt"]["version"] == 2

    for pid, edited in (
        ("market_analysis_prompt", "用户编辑的市场分析提示词 v2"),
        ("ranking_analysis_prompt", "用户编辑的榜单分析提示词 v2"),
    ):
        entry = await pv.get_prompt_entry(pid)
        assert entry["published_version"] == 2, pid
        # effective 落盘链：Registry published → 文件 → get_prompt 同读
        assert _read_registry_file(env, pid) == edited, pid
        prompt_registry._cache.clear()
        assert prompt_registry.get_prompt(pid, "SENTINEL_CODE_DEFAULT") == edited, pid

    # --- 前后端同读：load_model_config（后端运行时 + GET /model-config 前端来源）---
    cfg = llm_helper_load(env)
    assert cfg["marketAnalysisPrompt"] == "用户编辑的市场分析提示词 v2"
    assert cfg["rankingAnalysisPrompt"] == "用户编辑的榜单分析提示词 v2"

    # --- 第二次编辑仍生效（编辑能力持续存在，不是一次性导入）---
    resp2 = await update_model_config({"rankingAnalysisPrompt": "榜单分析 v3 二次编辑"})
    assert resp2["registry_sync"]["ranking_analysis_prompt"]["synced"] is True
    assert resp2["registry_sync"]["ranking_analysis_prompt"]["version"] == 3
    entry = await pv.get_prompt_entry("ranking_analysis_prompt")
    assert entry["published_version"] == 3
    # market 字段未携带 → not_sent，绝不因另一次编辑被动改动
    assert resp2["registry_sync"]["market_analysis_prompt"] == {
        "synced": False, "reason": "not_sent",
    }
    assert _read_registry_file(env, "market_analysis_prompt") == "用户编辑的市场分析提示词 v2"


async def test_edit_chain_unchanged_skip_and_draft_diff_author(env):
    """unchanged 去噪（全量 PUT 回声不产生版本）+ draft 带 diff 与作者可审。"""
    from app.api.ai import _sync_prompts_to_registry

    await pa.register_adopted_prompts(actor="test")
    entry0 = await pv.get_prompt_entry("market_analysis_prompt")
    v1_content = (await pv.get_version("market_analysis_prompt", 1))["content"]

    # 相同内容 → unchanged，不建版本
    res = await _sync_prompts_to_registry({"marketAnalysisPrompt": v1_content})
    assert res["market_analysis_prompt"] == {"synced": False, "reason": "unchanged"}
    entry = await pv.get_prompt_entry("market_analysis_prompt")
    assert entry["current_version"] == entry0["current_version"] == 1

    # 空值 → 跳过（不以空串覆盖 Registry）
    res = await _sync_prompts_to_registry({"marketAnalysisPrompt": "   "})
    assert res["market_analysis_prompt"]["reason"] == "empty_value_skipped"

    # 编辑产生 v2 draft：作者 settings_user + unified diff 可审
    res = await _sync_prompts_to_registry({"marketAnalysisPrompt": "带 diff 的新内容"})
    assert res["market_analysis_prompt"]["synced"] is True
    v2 = await pv.get_version("market_analysis_prompt", 2)
    assert v2["author"] == "settings_user"
    assert v2["diff_text"], "draft 必须带 unified diff 供审阅"
    assert "+带 diff 的新内容" in v2["diff_text"]


def llm_helper_load(env) -> dict:
    from app.core import llm_helper
    return llm_helper.load_model_config()


# ============================================================
# 2. Coverage Invariant 机器判定 + fallback 隔离
# ============================================================

async def test_coverage_invariant_machine_check(env):
    """effective 恒来自 Registry、code default 永不为正常路径（可机器判定）。"""
    from app.core import prompt_registry

    await pa.register_adopted_prompts(actor="test")
    prompts = await pv.list_prompts()
    by_id = {p["prompt_id"]: p for p in prompts}

    for pid in MIGRATED_KEYS:
        p = by_id[pid]
        # ① source_mode 是可查询的 DB 元数据
        assert p["source_mode"] == "canonical_registry", pid
        # ② 生效通道 prompt_file + 已发布
        assert p["activation"] == pv.ACT_PROMPT_FILE, pid
        assert p["published_version"] >= 1, pid
        # ③ 文件已落盘（effective 载体存在）
        assert p["file_exists"] is True, pid
        # ④ get_prompt 返回 Registry 内容，哨兵 default 永不生效
        prompt_registry._cache.clear()
        got = prompt_registry.get_prompt(pid, "SENTINEL_CODE_DEFAULT_NEVER_NORMALLY_USED")
        assert got != "SENTINEL_CODE_DEFAULT_NEVER_NORMALLY_USED", pid
        assert got == _read_registry_file(env, pid), pid


async def test_fallback_only_on_registry_failure(env, monkeypatch):
    """_DEFAULT_* 只在 Registry 读取异常时兜底；正常路径只走 Registry。"""
    from app.core import llm_helper, prompt_registry

    await pa.register_adopted_prompts(actor="test")

    # 正常路径：Registry 内容 ≠ 代码 default（代码 default 不参与正常选择）
    prompt_registry._cache.clear()
    eff = llm_helper._registry_effective(
        "market_analysis_prompt", llm_helper._DEFAULT_MARKET_ANALYSIS_PROMPT
    )
    from app.core.prompt_skeletons import MARKET_ANALYSIS_PROMPT
    assert eff == MARKET_ANALYSIS_PROMPT
    assert eff != ""  # 代码 default 非空且被 Registry 版本取代

    # Registry 读取异常 → 回退代码 default（唯一的 fallback 触发条件）
    def _boom(*a, **k):
        raise RuntimeError("registry down")
    monkeypatch.setattr(prompt_registry, "get_prompt", _boom)
    eff2 = llm_helper._registry_effective(
        "market_analysis_prompt", llm_helper._DEFAULT_MARKET_ANALYSIS_PROMPT
    )
    assert eff2 == llm_helper._DEFAULT_MARKET_ANALYSIS_PROMPT


async def test_load_model_config_forces_registry_over_file_value(env):
    """model_config.json 中 market/ranking 旧值不参与 effective（强制覆盖）。"""
    import json
    from pathlib import Path
    from app.core import llm_helper

    await pa.register_adopted_prompts(actor="test")

    # 文件写入一个「历史镜像」旧值
    Path(llm_helper.MODEL_CONFIG_FILE).write_text(
        json.dumps({
            "models": [],
            "defaultModelId": "",
            "marketAnalysisPrompt": "文件里的陈旧值（不得成为 effective）",
            "rankingAnalysisPrompt": "文件里的陈旧值 2（不得成为 effective）",
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    cfg = llm_helper.load_model_config()
    from app.core.prompt_skeletons import (
        MARKET_ANALYSIS_PROMPT, RANKING_ANALYSIS_PROMPT,
    )
    assert cfg["marketAnalysisPrompt"] == MARKET_ANALYSIS_PROMPT
    assert cfg["rankingAnalysisPrompt"] == RANKING_ANALYSIS_PROMPT


# ============================================================
# 3. legacy 导入（用户历史编辑迁移 + 新旧默认识别 + 幂等）
# ============================================================

async def test_legacy_import_user_edit_vs_known_defaults(env):
    """① 用户历史编辑 → 升为 Registry 版本；② 新/旧代码默认 → 判非编辑不动；③ 幂等。"""
    import json
    from pathlib import Path
    from app.core import llm_helper
    from app.core.prompt_skeletons import RANKING_ANALYSIS_PROMPT

    # 预置 legacy：market = 用户真编辑；ranking = 旧后端默认（509 字形态，非新合并稿）
    Path(llm_helper.MODEL_CONFIG_FILE).write_text(
        json.dumps({
            "marketAnalysisPrompt": "用户当年手改过的市场提示词（legacy）",
            "rankingAnalysisPrompt": llm_helper._DEFAULT_RANKING_ANALYSIS_PROMPT,
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    r1 = await pa.register_adopted_prompts(actor="test")
    legacy = r1["legacy_import"]
    assert legacy["imported"] == ["market_analysis_prompt"]
    assert legacy["skipped"]["ranking_analysis_prompt"] == "legacy_equals_known_default"

    # 用户历史编辑成为 Registry effective（v2 published + 落盘）
    entry = await pv.get_prompt_entry("market_analysis_prompt")
    assert entry["published_version"] == 2
    assert _read_registry_file(env, "market_analysis_prompt") == \
        "用户当年手改过的市场提示词（legacy）"
    # ranking 保持 ③ 合并稿，绝未被旧默认反向覆盖
    assert _read_registry_file(env, "ranking_analysis_prompt") == RANKING_ANALYSIS_PROMPT

    # 幂等：第二次启动 —— runtime 已 ≠ 代码默认 → 一切不动
    r2 = await pa.register_adopted_prompts(actor="test")
    assert r2["legacy_import"]["imported"] == []
    assert r2["legacy_import"]["skipped"]["market_analysis_prompt"] == \
        "runtime_effective_overridden"
    entry = await pv.get_prompt_entry("market_analysis_prompt")
    assert entry["current_version"] == 2, "重复启动不得再建版本"


async def test_legacy_import_blank_config_is_noop(env):
    """生产形态：model_config.json 无该字段/不存在 → legacy_empty，零副作用。"""
    r = await pa.register_adopted_prompts(actor="test")
    assert r["legacy_import"]["imported"] == []
    assert r["legacy_import"]["skipped"]["market_analysis_prompt"] == "legacy_empty"
    assert r["legacy_import"]["skipped"]["ranking_analysis_prompt"] == "legacy_empty"
    for pid in MIGRATED_KEYS:
        entry = await pv.get_prompt_entry(pid)
        assert entry["published_version"] == 1, pid


# ============================================================
# 4. pending 收敛 + aris_identity 不自动发布
# ============================================================

def test_pending_convergence_static_scope():
    """③ 范围静态口径：PENDING=2（DYNAMIC_ASSEMBLER 留账）、RETIRED=2、迁移清单恰 7 条。"""
    pending_ids = {s["prompt_id"] for s in pa._PENDING_SPECS}
    assert pending_ids == {"llm_policy_injection", "sub_agent_skeleton"}
    assert set(pa._RETIRED_PENDING_IDS) == {
        "ai_prose_skeleton", "incubate_assistant_persona",
    }
    migrated = {s["prompt_id"] for s in pa._adopted_prompt_specs() if s.get("sync_file")}
    # ③ 时此断言锁「只迁 7 个 key」；⑤ 物化裁定（2026-10-05 用户裁定「物化全部
    # 18 条」）后扩为 25/25 —— 扩范围已获授权，再次变动仍必须显式改本断言。
    assert migrated == {s["prompt_id"] for s in pa._adopted_prompt_specs()}, (
        "sync_file 必须覆盖全部 adopted（⑤ 物化裁定 25/25）"
    )


async def test_pending_retired_ledger_converged(env):
    """生产库 4 pending 残留 → 退役 2 孤儿、保留 2 真待接入（幂等）。"""
    # 预插生产残留：2 条孤儿 pending（零版本）
    for pid in ("ai_prose_skeleton", "incubate_assistant_persona"):
        await pv.register_prompt(
            pid, feature="creative", title="旧登记", description="③ 前残留",
            activation=pv.ACT_PENDING, actor="legacy")

    r1 = await pa.register_adopted_prompts(actor="test")
    assert sorted(r1["retired"]) == ["ai_prose_skeleton", "incubate_assistant_persona"]
    entries = await pv.list_prompts()
    pending = [e for e in entries if e["activation"] == pv.ACT_PENDING]
    assert sorted(e["prompt_id"] for e in pending) == [
        "llm_policy_injection", "sub_agent_skeleton",
    ]
    # 退役后 audit 留痕：孤儿行不再以 pending 身份复活
    r2 = await pa.register_adopted_prompts(actor="test")
    assert r2["retired"] == [], "退役必须幂等"


async def test_aris_identity_v2_stays_draft(env):
    """禁止因 ③ 测试自动发布 aris_identity v2（身份合并草稿保持 draft）。"""
    await pa.register_adopted_prompts(actor="test")
    entry = await pv.get_prompt_entry("aris_identity")
    assert entry["current_version"] == 2
    assert entry["published_version"] == 1
    v2 = await pv.get_version("aris_identity", 2)
    assert v2["status"] == "draft", "aris_identity v2 必须保持 draft"


# ============================================================
# 5. 无第二 Store / 第二 effective pipeline（源码取证）
# ============================================================

def test_no_second_store_or_pipeline_source_evidence():
    """全仓唯一 effective 链：prompt_registry.get_prompt ← config/prompts/*.md。"""
    backend = Path(__file__).resolve().parents[1]
    frontend = backend.parent / "ui-frontend" / "src"

    ai_src = (backend / "app/api/ai.py").read_text(encoding="utf-8")
    inc_src = (backend / "app/api/incubate.py").read_text(encoding="utf-8")

    # 消费点只从 Registry 取静态骨架 + render_skeleton 填槽
    for pid in ("ai_prose_generation_skeleton", "ai_prose_candidate_skeleton"):
        assert f'get_prompt("{pid}"' in ai_src, pid
    for pid in ("incubate_assistant_chat", "incubate_assistant_draft", "incubate_ranking_scan"):
        assert f'get_prompt("{pid}"' in inc_src, pid
    assert ai_src.count("render_skeleton(") >= 2
    assert inc_src.count("render_skeleton(") >= 3

    # ③ 迁移后无旧硬编码残留（逐行剔除注释行再判）
    forbidden = ("文风禁令", "【对话要求】", "爆款竞品分析师", "你会收到以下上下文")
    for src, name in ((ai_src, "ai.py"), (inc_src, "incubate.py")):
        code_lines = [ln for ln in src.splitlines() if not ln.strip().startswith("#")]
        for marker in forbidden:
            assert not any(marker in ln for ln in code_lines), f"{name} 残留 {marker}"

    # 前端无第二 Prompt Store（market/ranking 只经 useSettingsStore）
    stores = list((frontend / "stores").glob("*.ts"))
    second_stores = [s.name for s in stores
                     if "prompt" in s.name.lower() and s.name != "useSettingsStore.ts"]
    assert second_stores == [], f"出现第二 Prompt Store: {second_stores}"


# ============================================================
# 6. render_skeleton 安全守卫（编辑能力不因裸 `{` 炸链路）
# ============================================================

def test_render_skeleton_never_raises_on_user_edit():
    from app.core.prompt_skeletons import render_skeleton

    default = "默认模板 {a} 段落"
    # 裸 { / 未知占位符 / 缺参 —— 全部回退 code default，不抛异常
    assert render_skeleton("坏模板 裸{括号", default, a="X") == "默认模板 X 段落"
    assert render_skeleton("坏模板 {unknown} {a}", default, a="X") == "默认模板 X 段落"
    assert render_skeleton("坏模板 {a", default, a="X") == "默认模板 X 段落"
    # 正常模板：与 str.format 等价
    assert render_skeleton("模板 {a}", default, a="X") == "模板 X"
    # default 也坏 → 原样返回，链路仍不炸
    assert render_skeleton("坏 {x", "坏 {y", a="X") == "坏 {y"
