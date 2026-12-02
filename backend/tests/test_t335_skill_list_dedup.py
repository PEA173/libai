# backend/tests/test_t335_skill_list_dedup.py
"""T-335：技能列表「每个技能出现两遍」修复的回归测试。

根因：skill_api.list_all_skills() 三个数据源里，数据源 1（skill_curator 目录扫描）
与数据源 3（skills/<id>/SKILL.md 扫描）读的是同一个目录，同 id 被追加两次
（154 个技能 → 306 行），面板 SkillManagerPro 于是渲染出重复行。

覆盖：
  a. GET /api/skills/list 行数 == 去重后 id 数（相等断言）
  b. 每个 id 恰好出现一次，且 id 集合 == 磁盘技能包 ∪ GEPA 台账
  c. 抽 5 个技能逐字段与「修前三源追加形态」对比，除重复行外无差异
  d. legacy_flat == []，storage 统计与列表一致（total == 行数，分区口径不变）
  f. 面板接口层：渲染行数 == 列表长度（key 无碰撞、type 都有中文标签）
  h. sync_from_disk 的 updated 分支 reason：技能资产说「技能正文」，提示词包文案不动
  i. 重叠数据源合并而非重复追加（sources 留痕、目录行带 slug）

e（历史用例 test_skill_api_three_state_semantics 转绿）在
tests/test_agent_security_reproduction.py 里，g（pytest -k "skill" PRE/POST）是命令行验证。
"""
import logging
import re
from pathlib import Path
from unittest.mock import patch

import aiosqlite
import pytest

from app.api.skill_api import (
    _parse_skill_frontmatter,
    _skill_row_richness,
    _skills_root,
    _zh_display_name,
    list_all_skills,
)

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
PANEL_TSX = REPO_ROOT / "ui-frontend" / "src" / "views" / "ai-tools" / "SkillManagerPro.tsx"


@pytest.fixture(autouse=True)
async def isolated_skill_db(tmp_path):
    """隔离 settings 表：不读生产 backend/data/app.db，结果只由磁盘技能与库里一行决定。"""
    test_db = tmp_path / "t335_app.db"
    async with aiosqlite.connect(str(test_db)) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                category TEXT DEFAULT 'skills',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.commit()

    async def get_test_db(db_name="app"):
        return await aiosqlite.connect(str(test_db))

    with patch("app.core.database.get_standalone_db", side_effect=get_test_db):
        yield test_db


async def _rows() -> dict:
    res = await list_all_skills()
    assert res["code"] == 0, res
    return res["data"]


# ── 修前形态：三源各自追加（T-335 之前的实现，用作字段对比基线） ─────────
def _pre_fix_rows() -> list:
    rows = []
    try:
        from app.core.skill_curator import SkillCurator
        for s in SkillCurator().list_skills().get("skills", []):
            rows.append({
                "id": s.get("name", ""),
                "name": _zh_display_name(s, s.get("name", "")),
                "display_name": _zh_display_name(s, s.get("name", "")),
                "description": s.get("description", ""),
                "when_to_use": s.get("when_to_use", ""),
                "type": "curator",
                "source": "人工沉淀",
                "path": s.get("path", ""),
            })
    except Exception as e:  # 源不可用就按空源处理，后面的集合比对会暴露出来
        logger.warning("修前形态：curator 源不可用: %s", e)
    try:
        from app.core.gepa_learner import SkillRepository
        for s in SkillRepository().load_all_skills():
            rows.append({
                "id": s.id,
                "name": _zh_display_name({"name": s.name, "description": s.description}, s.name),
                "display_name": _zh_display_name({"name": s.name, "description": s.description}, s.name),
                "description": s.description,
                "when_to_use": s.trigger_pattern,
                "type": "gepa",
                "source": "自动学习",
            })
    except Exception as e:
        logger.warning("修前形态：GEPA 源不可用: %s", e)
    root = _skills_root()
    for skill_dir in sorted(root.iterdir()):
        if not skill_dir.is_dir() or skill_dir.name == "_learned" or skill_dir.name.startswith("."):
            continue
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            continue
        meta = _parse_skill_frontmatter(skill_md.read_text(encoding="utf-8"))
        keywords = meta.get("keywords") if isinstance(meta.get("keywords"), list) else []
        zh_name = _zh_display_name(meta, skill_dir.name)
        rows.append({
            "id": meta.get("name") or skill_dir.name,
            "name": zh_name,
            "slug": skill_dir.name,
            "display_name": zh_name,
            "description": meta.get("description", ""),
            "when_to_use": "、".join(keywords),
            "keywords": keywords,
            "type": "builtin",
            "source": "内置",
            "agent_visible": bool(meta.get("agent_visible", True)),
            "path": str(skill_md),
        })
    return rows


def _disk_skill_ids() -> set:
    root = _skills_root()
    ids = set()
    for skill_dir in sorted(root.iterdir()):
        if not skill_dir.is_dir() or skill_dir.name == "_learned" or skill_dir.name.startswith("."):
            continue
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            continue
        meta = _parse_skill_frontmatter(skill_md.read_text(encoding="utf-8"))
        ids.add(str(meta.get("name") or skill_dir.name))
    return ids


def _gepa_skill_ids() -> set:
    from app.core.gepa_learner import SkillRepository
    return {s.id for s in SkillRepository().load_all_skills()}


# ── a. 行数 == 去重后 id 数（真发 HTTP 一次） ───────────────────────
@pytest.mark.asyncio
async def test_a_http_list_rows_equal_unique_ids():
    httpx = pytest.importorskip("httpx")
    from app.main import app
    if not any(str(getattr(r, "path", "")).startswith("/api/skills") for r in app.routes):
        from app.main import _mount_deferred_routers
        await _mount_deferred_routers()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t335") as ac:
        resp = await ac.get("/api/skills/list")
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["code"] == 0, payload
    skills = payload["data"]["skills"]
    ids = [s["id"] for s in skills]
    assert len(ids) == len(set(ids)), f"行数 {len(ids)} != 去重 id 数 {len(set(ids))}"
    assert payload["data"]["total"] == len(skills)


# ── b. 每个 id 恰好一次，且集合 == 磁盘技能包 ∪ GEPA ────────────────
@pytest.mark.asyncio
async def test_b_every_skill_id_appears_exactly_once():
    data = await _rows()
    skills = data["skills"]
    ids = [s["id"] for s in skills]
    assert len(ids) == len(set(ids)), f"重复 id: {[i for i in set(ids) if ids.count(i) > 1]}"
    assert set(ids) == _disk_skill_ids() | _gepa_skill_ids()

    expected = _disk_skill_ids() | _gepa_skill_ids()
    assert len(expected) > 100, "真实技能数异常（环境不对？）"
    for sid in sorted(expected):
        assert ids.count(sid) == 1, f"{sid} 出现 {ids.count(sid)} 次"


# ── c. 抽 5 个技能逐字段对比（除重复行外无差异） ─────────────────────
@pytest.mark.asyncio
async def test_c_fields_preserved_against_pre_fix_rows():
    data = await _rows()
    merged = {s["id"]: s for s in data["skills"]}
    pre = _pre_fix_rows()
    # 修前形态必须是「每个目录技能两行」——否则这条对比没有意义
    assert len(pre) > len(merged), f"修前 {len(pre)} 行应多于修后 {len(merged)} 行"

    sample = sorted(merged)[:2] + sorted(merged)[len(merged) // 2: len(merged) // 2 + 2] + sorted(merged)[-1:]
    for sid in sample:
        pre_rows = [r for r in pre if r.get("id") == sid]
        assert pre_rows, f"抽到的 {sid} 在修前形态里不存在"
        row = merged[sid]
        # 保留下来的那一条（信息最全）逐字段必须原样出现在合并结果里
        kept = max(pre_rows, key=_skill_row_richness)
        for key, val in kept.items():
            assert key in row, f"{sid} 丢字段 {key}"
            if key in ("type", "source", "sources"):
                continue  # 标注按主行 frontmatter 归一（sources 是新增的来源留痕）
            assert row[key] == val, f"{sid}.{key} 与保留行不一致: {row[key]!r} != {val!r}"
        # 被丢弃的重复行独有的字段也不能丢：要么保留原值，要么是非空默认
        for key in {k for r in pre_rows for k in r} - set(kept):
            values = [r.get(key) for r in pre_rows if key in r]
            assert key in row, f"{sid} 丢字段 {key}"
            assert row[key] in values or row[key] in ("", None, [], {}), f"{sid}.{key}={row[key]!r} 凭空造值"
        # 必备字段一个不能少
        for key in ("id", "name", "display_name", "description", "when_to_use", "type", "source", "active", "path"):
            assert key in row, f"{sid} 缺必备字段 {key}"


# ── d. legacy_flat 为空；storage 统计与列表一致 ─────────────────────
@pytest.mark.asyncio
async def test_d_legacy_flat_empty_and_stats_consistent():
    data = await _rows()
    skills = data["skills"]
    assert data["legacy_flat"] == []
    stats = data["stats"]
    assert stats["total"] == len(skills)
    # 分区口径不变，且与列表的 type 分区逐一对上
    assert stats["builtin_total"] == stats["builtin"]
    assert stats["custom_total"] == stats["custom"]
    assert stats["learned_total"] == stats["learned"]
    by_type = {"builtin": 0, "curator": 0, "gepa": 0}
    for s in skills:
        by_type[s["type"]] = by_type.get(s["type"], 0) + 1
    assert by_type["builtin"] == stats["builtin_total"]
    assert by_type["curator"] == stats["custom_total"]
    assert by_type["gepa"] == stats["learned_total"]
    assert sum(by_type.values()) == len(skills)
    # 来源留痕：每个技能都能说清是哪个数据源看到的；「只在根目录扫描里出现」的孤儿为 0
    for s in skills:
        assert s["sources"] and set(s["sources"]) <= {"builtin", "curator", "gepa"}, s
        assert "_source" not in s, "内部来源标记泄漏进返回结构"
    assert not [s for s in skills if s["sources"] == ["builtin"]], "存在只在根目录扫描出现的孤儿技能"
    assert all("builtin" in s["sources"] for s in skills if s["type"] != "gepa")


# ── f. 面板接口层：渲染行数 == 列表长度 ─────────────────────────────
@pytest.mark.asyncio
async def test_f_panel_rows_equal_list_length():
    assert PANEL_TSX.exists(), f"面板源码不见了: {PANEL_TSX}"
    src = PANEL_TSX.read_text(encoding="utf-8")
    # 面板按 `${s.type}:${s.id}` 作 React key 逐条渲染 ⇒ key 无碰撞即行数 == 列表长度
    assert 'key={`${s.type}:${s.id}`}' in src, "面板渲染 key 变了，本条断言需同步"
    meta_block = re.search(r"const SOURCE_META[^{]*\{(.*?)\n\};", src, re.S)
    assert meta_block, "找不到 SOURCE_META"
    types = set(re.findall(r"^\s*(\w+):\s*\{", meta_block.group(1), re.M))
    assert {"builtin", "curator", "gepa"} <= types

    data = await _rows()
    skills = data["skills"]
    keys = [f"{s['type']}:{s['id']}" for s in skills]
    assert len(keys) == len(set(keys)), "面板 key 碰撞 ⇒ 会渲染重复行"
    assert len(keys) == data["total"] == len(skills)
    for s in skills:
        assert s["type"] in types, f"{s['id']} 的 type={s['type']} 面板没有中文标签"


# ── h. sync_from_disk 的 updated 文案：技能资产说「技能正文」 ────────
@pytest.fixture
async def versioning_env(monkeypatch, tmp_path):
    from app.services import prompt_versioning as pv

    db_path = str(tmp_path / "t335_pv.db")

    async def fake_standalone(name="app"):
        conn = await aiosqlite.connect(db_path)
        conn.row_factory = aiosqlite.Row
        return conn

    monkeypatch.setattr(pv, "get_standalone_db", fake_standalone)
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir()
    skills_dir = tmp_path / "skills"
    skills_dir.mkdir()
    monkeypatch.setattr(pv, "PROMPTS_DIR", prompts_dir)
    monkeypatch.setattr(pv, "SKILLS_DIR", skills_dir)
    monkeypatch.setattr(pv, "BUILTIN_SKILLS_DIR", skills_dir)
    from app.core import llm_helper, prompt_registry
    monkeypatch.setattr(llm_helper, "MODEL_CONFIG_FILE", tmp_path / "model_config.json")
    monkeypatch.setattr(prompt_registry, "PROMPTS_DIR", prompts_dir)
    monkeypatch.setattr(prompt_registry, "SKILLS_DIR", skills_dir)
    return {"pv": pv, "prompts_dir": prompts_dir, "skills_dir": skills_dir}


@pytest.mark.asyncio
async def test_h_sync_reason_text_for_skill_asset_vs_prompt_package(versioning_env):
    pv = versioning_env["pv"]
    prompts_dir = versioning_env["prompts_dir"]
    skills_dir = versioning_env["skills_dir"]

    (prompts_dir / "t335_func.md").write_text("函数提示词 v1", encoding="utf-8")
    asset = skills_dir / "t335_asset"
    asset.mkdir()
    (asset / "SKILL.md").write_text(
        "---\nname: t335_asset\ntype: custom\n---\n技能正文 v1\n", encoding="utf-8"
    )

    first = await pv.sync_from_disk()
    assert first["registered"] == 2, first

    (prompts_dir / "t335_func.md").write_text("函数提示词 v2", encoding="utf-8")
    (asset / "SKILL.md").write_text(
        "---\nname: t335_asset\ntype: custom\n---\n技能正文 v2\n", encoding="utf-8"
    )
    second = await pv.sync_from_disk()
    assert second["updated"] == 2, second

    skill_v = await pv.get_version("skill.t335_asset", 2)
    assert "技能正文被" in skill_v["reason"], skill_v["reason"]
    assert "config 文件" not in skill_v["reason"]
    func_v = await pv.get_version("t335_func", 2)
    assert func_v["reason"] == "config 文件被外部修改，同步登记为新发布版本"

    skill_audit = await pv.audit_log(prompt_id="skill.t335_asset", limit=5)
    func_audit = await pv.audit_log(prompt_id="t335_func", limit=5)
    assert any("技能正文被" in (a.get("reason") or "") for a in skill_audit), skill_audit
    assert any((a.get("reason") or "") == "外部文件修改" for a in func_audit), func_audit


# ── i. 重叠数据源被合并而非重复追加（来源留痕） ────────────────────
@pytest.mark.asyncio
async def test_i_overlapping_sources_are_merged_not_appended():
    data = await _rows()
    skills = data["skills"]
    dir_rows = [s for s in skills if s["type"] != "gepa"]
    assert dir_rows, "没有目录技能？环境异常"
    for s in dir_rows:
        # 目录技能同时被「curator 扫描」与「SKILL.md 扫描」看到 —— 但只出一行
        assert set(s["sources"]) >= {"builtin", "curator"}, s
        assert s["path"].endswith("SKILL.md")
        assert s["slug"], "目录扫描出的行必须带 slug（目录名 = get_prompt 认的 id）"
    for s in [x for x in skills if x["type"] == "gepa"]:
        assert "gepa" in s["sources"]
        assert s.get("confidence") is not None
