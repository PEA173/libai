# backend/tests/test_deconstruct_skill_convergence.py
"""T-227：拆书「一个技能 + 两个阶段」收敛不变式。

背景：拆书曾有三份并列配置（deconstruct_prompt 旧统一入口 / l1_system / l2_system）。
两阶段输入差几十倍、输出结构也不同 ⇒ 不能合成一段 prompt；该收敛的是**配置与呈现**：
  skills/deconstruct/{SKILL.md 入口, shared.md 公共规则, stage1.md, stage2.md, meta.json}

本文件盯死这些不变式：
  a. 新结构元信息齐全（名称/阶段名/触发/输入）
  b. 旧键 get_prompt 仍能逐字读到（兼容期不丢用户改动）
  c. 改 shared.md ⇒ 两次调用的 system prompt 都带新内容
  d. 迁移脚本 dry-run 不动文件；apply 后 stage 正文 = 旧正文（逐字），旧目录仍在
  e. 注册表只剩一个 deconstruct（带两个阶段），不再三键并列
  f. 调用行为未变：两次调用、输入分别是「简介+分类」/「正文样本」
  g. 新结构优先于旧键
  h. 缺 stage2.md ⇒ 明确警告 + 降级内置默认，绝不静默空跑
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.core import deconstruct_skill as ds
from app.core.prompt_registry import _read_skill_body, get_prompt

REPO_ROOT = Path(__file__).resolve().parents[2]
REPO_SKILLS = REPO_ROOT / "skills"
MIGRATE_SCRIPT = REPO_ROOT / "backend" / "scripts" / "migrate_deconstruct_skill.py"
LEGACY_KEYS = ("l1_system", "l2_system", "deconstruct_prompt")


def _copy_deconstruct(tmp_path: Path) -> Path:
    """把仓库里的 skills/deconstruct 复制到临时技能根，返回该根。"""
    root = tmp_path / "skills"
    root.mkdir()
    shutil.copytree(REPO_SKILLS / "deconstruct", root / "deconstruct")
    return root


def _copy_legacy(tmp_path: Path) -> Path:
    """只复制三份旧配置（模拟 T-227 之前的状态）。"""
    root = tmp_path / "skills"
    root.mkdir()
    for key in LEGACY_KEYS:
        shutil.copytree(REPO_SKILLS / key, root / key)
    return root


# ── a. 新结构元信息 ─────────────────────────────────────────

def test_a_meta_json_declares_name_and_two_stages():
    meta = ds.load_meta()
    assert meta["name"] == "deconstruct"
    assert meta["display_name"] and "拆书" in meta["display_name"]
    stages = meta["stages"]
    assert [s["id"] for s in stages] == ["stage1", "stage2"]
    for item in stages:
        assert item["name"], item
        assert item["when"], item
        assert item["input"], item
        assert item["output"], item
        assert (REPO_SKILLS / "deconstruct" / item["file"]).exists(), item["file"]
    assert meta["shared"] == "shared.md"
    assert meta["entry"] == "SKILL.md"


def test_a_stage_files_and_shared_are_non_empty():
    for name in ("SKILL.md", "shared.md", "stage1.md", "stage2.md"):
        body = _read_skill_body(REPO_SKILLS / "deconstruct" / name)
        assert body and len(body) > 50, name
    # 阶段名可用中文取到（注册表/前端展示用）
    assert ds.STAGE_NAMES == {"stage1": "判断商业结构", "stage2": "拆到章节"}


# ── b. 旧键兼容（逐字相等） ─────────────────────────────────

@pytest.mark.parametrize("key", LEGACY_KEYS)
def test_b_legacy_keys_still_readable_verbatim(key):
    expected = _read_skill_body(REPO_SKILLS / key / "SKILL.md").strip()
    assert expected, f"旧配置 {key} 正文丢了"
    assert get_prompt(key, "") == expected


def test_b_legacy_stage_files_equal_old_bodies():
    """仓库里已迁移：stage1/stage2 正文必须与 l1_system/l2_system 旧正文逐字相同。"""
    for stage, key in (("stage1", "l1_system"), ("stage2", "l2_system")):
        old = _read_skill_body(REPO_SKILLS / key / "SKILL.md").strip()
        new = (REPO_SKILLS / "deconstruct" / f"{stage}.md").read_text(encoding="utf-8").strip()
        assert old == new, f"{stage}.md 与旧 {key} 正文不一致（迁移必须逐字保真）"


# ── c. 共享片段真的共享 ─────────────────────────────────────

def test_c_shared_edit_reaches_both_stage_prompts(tmp_path):
    root = _copy_deconstruct(tmp_path)
    marker = "【T227-SHARED-MARKER】公共规则新增一条：每条结论必须带证据。"
    shared = root / "deconstruct" / "shared.md"
    shared.write_text(shared.read_text(encoding="utf-8") + "\n" + marker + "\n", encoding="utf-8")

    s1 = ds.resolve_stage_prompt("stage1", "", skills_root_override=root)
    s2 = ds.resolve_stage_prompt("stage2", "", skills_root_override=root)
    assert marker in s1
    assert marker in s2


def test_c_reverse_removing_shared_drops_marker_from_both(tmp_path):
    """反向验证的机制层：shared.md 不在组装链里 ⇒ 两段都拿不到它（对应 c 变红）。"""
    root = _copy_deconstruct(tmp_path)
    marker = "【T227-SHARED-MARKER】只存在于 shared.md 的规则"
    shared = root / "deconstruct" / "shared.md"
    shared.write_text(shared.read_text(encoding="utf-8") + "\n" + marker + "\n", encoding="utf-8")
    (root / "deconstruct" / "shared.md").unlink()

    assert marker not in ds.resolve_stage_prompt("stage1", "", skills_root_override=root)
    assert marker not in ds.resolve_stage_prompt("stage2", "", skills_root_override=root)


# ── d. 迁移脚本 ─────────────────────────────────────────────

def _run_script(root: Path, *extra) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(MIGRATE_SCRIPT), "--skills-root", str(root), *extra],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )


def test_d_migration_dry_run_writes_nothing_then_apply_is_verbatim(tmp_path):
    root = _copy_legacy(tmp_path)
    before = {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()}

    dry = _run_script(root)
    assert dry.returncode == 0, dry.stderr
    assert not (root / "deconstruct").exists(), "dry-run 不许创建目录"
    assert {p: p.stat().st_mtime_ns for p in root.rglob("*") if p.is_file()} == before

    applied = _run_script(root, "--apply")
    assert applied.returncode == 0, applied.stderr
    for stage, key in (("stage1", "l1_system"), ("stage2", "l2_system")):
        old = _read_skill_body(root / key / "SKILL.md").strip()
        new = (root / "deconstruct" / f"{stage}.md").read_text(encoding="utf-8").strip()
        assert old == new, f"{stage}.md 与旧正文不逐字相等"
    meta = json.loads((root / "deconstruct" / "meta.json").read_text(encoding="utf-8"))
    assert [s["id"] for s in meta["stages"]] == ["stage1", "stage2"]
    for key in LEGACY_KEYS:  # 旧目录必须还在
        assert (root / key / "SKILL.md").exists(), f"旧目录被删了: {key}"


# ── e. 注册表收敛 ───────────────────────────────────────────

def test_e_registry_has_one_deconstruct_with_two_stages():
    from app.api.skill_api import PROMPT_PANEL_ITEMS, SKILL_USAGE_MAP

    market = next(item for item in SKILL_USAGE_MAP if item["key"] == "market")
    ids = market["skills"]
    assert ids.count("deconstruct") == 1
    for legacy in LEGACY_KEYS:
        assert legacy not in ids, f"旧键仍在并列注册: {legacy}"

    stages = market["skill_stages"]["deconstruct"]
    assert [s["id"] for s in stages] == ["stage1", "stage2"]
    assert [s["name"] for s in stages] == ["判断商业结构", "拆到章节"]
    for item in stages:
        assert (REPO_SKILLS / "deconstruct" / item["file"]).exists()

    # 提示词面板改的是生效中的技能入口正文（不是已失效的旧键）
    panel = next(i for i in PROMPT_PANEL_ITEMS if i["key"] == "deconstruct")
    assert panel["skill_id"] == "deconstruct"


# ── f. 调用行为未变（两次调用 / 两次输入） ──────────────────

@pytest.mark.asyncio
async def test_f_two_calls_with_unchanged_inputs(monkeypatch, tmp_path):
    from app.core import llm_helper
    from app.services import deconstruct_engine as de

    monkeypatch.setattr(llm_helper, "load_model_config", lambda *a, **k: {})
    monkeypatch.setattr(de.DeconstructEngine, "_call_l2_stream", _l2_stream_capture, raising=True)
    captured = _L2_CALLS
    captured.clear()

    l1_calls = []

    async def fake_call_llm(messages, **kwargs):
        l1_calls.append({"messages": messages, "kwargs": kwargs})
        return json.dumps({"trope_tags": [{"tag": "装逼打脸", "evidence": "第1章", "strength": 0.8}]})

    monkeypatch.setattr(de, "call_llm", fake_call_llm)

    engine = de.DeconstructEngine()
    shared_marker = "不复述剧情"
    await engine.deconstruct(
        book_name="测试书", author="测试作者", category="都市异能",
        description="【L1-简介-UNIQUE】主角重生回到高中，靠记忆改写命运。",
    )

    body_marker = "【L2-正文-UNIQUE】"
    await engine.deconstruct_full_text(
        book_name="测试书", author="测试作者", category="都市异能",
        full_text=body_marker + "第一章 觉醒\n" + "正文内容。" * 50,
        mode="head", force_refresh=True,
    )

    assert len(l1_calls) == 1, "L1 阶段应当只发一次调用"
    assert len(captured) == 1, "L2(head) 阶段应当只发一次调用"
    l1_sys = l1_calls[0]["messages"][0]["content"]
    l1_user = l1_calls[0]["messages"][1]["content"]
    l2_sys, l2_user = captured[0]

    # 输入各自正确：L1 = 简介+分类，L2 = 正文样本
    assert "【L1-简介-UNIQUE】" in l1_user and "都市异能" in l1_user
    assert body_marker not in l1_user
    assert body_marker in l2_user
    assert "【L1-简介-UNIQUE】" not in l2_user

    # system prompt 各自对应自己的阶段，且都带公共规则
    stage1 = _read_skill_body(REPO_SKILLS / "deconstruct" / "stage1.md")
    stage2 = _read_skill_body(REPO_SKILLS / "deconstruct" / "stage2.md")
    assert stage1.splitlines()[0] in l1_sys and stage2.splitlines()[0] not in l1_sys
    assert stage2.splitlines()[0] in l2_sys and stage1.splitlines()[0] not in l2_sys
    assert shared_marker in l1_sys and shared_marker in l2_sys
    # 调用参数未变
    assert l1_calls[0]["kwargs"]["temperature"] == 0.3
    assert l1_calls[0]["kwargs"]["max_tokens"] == 4096


_L2_CALLS: list = []


async def _l2_stream_capture(self, system_prompt, user_prompt, on_thinking=None):
    _L2_CALLS.append((system_prompt, user_prompt))
    return json.dumps({"report": {}, "chapter_breakdown": []})


# ── g. 新结构优先于旧键 ─────────────────────────────────────

def test_g_new_structure_wins_over_legacy(tmp_path):
    root = _copy_deconstruct(tmp_path)
    shutil.copytree(REPO_SKILLS / "l1_system", root / "l1_system")
    legacy_body = _read_skill_body(root / "l1_system" / "SKILL.md")
    (root / "deconstruct" / "stage1.md").write_text(
        "【NEW-STAGE1】新结构里的阶段一规则\n", encoding="utf-8"
    )

    text, source = ds.compose_stage_prompt("stage1", "", skills_root_override=root)
    assert source == "stage:stage1"
    assert "【NEW-STAGE1】" in text
    assert legacy_body.splitlines()[0] not in text, "旧键正文不许再拼进新结构"


def test_g_legacy_used_only_when_stage_file_missing(tmp_path):
    root = _copy_legacy(tmp_path)
    (root / "deconstruct").mkdir()
    (root / "deconstruct" / "SKILL.md").write_text("# 入口\n", encoding="utf-8")

    text, source = ds.compose_stage_prompt("stage1", "", skills_root_override=root)
    assert source == "legacy:l1_system"
    assert text == _read_skill_body(root / "l1_system" / "SKILL.md").strip()


# ── h. 缺 stage2.md 必须显式降级，不许空跑 ──────────────────

def test_h_missing_stage2_logs_and_degrades_to_builtin(tmp_path, caplog):
    root = _copy_deconstruct(tmp_path)
    (root / "deconstruct" / "stage2.md").unlink()

    with caplog.at_level("WARNING"):
        text, source = ds.compose_stage_prompt("stage2", "【BUILTIN-L2】内置默认", skills_root_override=root)
    assert source == "builtin"
    assert text == "【BUILTIN-L2】内置默认"
    assert any("stage2.md" in rec.message for rec in caplog.records), "缺文件必须留警告"


def test_h_missing_stage2_with_no_fallback_raises(tmp_path):
    root = _copy_deconstruct(tmp_path)
    (root / "deconstruct" / "stage2.md").unlink()
    with pytest.raises(ds.DeconstructSkillError):
        ds.resolve_stage_prompt("stage2", "", skills_root_override=root)


def test_h_unknown_stage_rejected():
    with pytest.raises(ds.DeconstructSkillError):
        ds.compose_stage_prompt("stage9", "x")


def test_a_describe_reports_live_sources():
    """诊断快照：仓库里两个阶段都必须取自新结构（不是旧键/内置默认）。"""
    snap = ds.describe()
    assert snap["exists"] is True
    assert snap["display_name"]
    assert snap["stages"]["stage1"]["source"] == "stage:stage1"
    assert snap["stages"]["stage2"]["source"] == "stage:stage2"


# ── i. 回归冒烟 ─────────────────────────────────────────────

def test_i_app_imports_and_skill_api_registry_intact():
    import app.main  # noqa: F401  —— 导入即证明路由装配没被改坏
    from app.api import skill_api

    keys = [item["key"] for item in skill_api.SKILL_USAGE_MAP]
    assert len(keys) == len(set(keys)), "功能 key 重复"
    assert "market" in keys
