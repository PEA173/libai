"""T-323 回归：技能「保存路径」与「读取路径」必须同源。

体检 S1：save_skill 曾写平铺 skills/<name>.md，而 prompt_registry.get_prompt 只读
skills/<name>/SKILL.md —— 界面/zip 保存的技能只能列出来，运行时永远读不到，
并且在 skills/ 根目录生成一批"删了又生"的幽灵 .md。

本文件把这条不变式钉死：save_skill 落盘处 == get_prompt 读取处。
"""
import io
import re
import zipfile
from pathlib import Path

import pytest

import app.core.prompt_registry as prompt_registry
import app.core.skill_curator as skill_curator
import app.api.skill_api as skill_api
from app.core.skill_curator import Skill, SkillCurator

MARKER = "T323_BODY_MARKER_9f3a"
SENTINEL = "SENTINEL_NOT_FOUND"


@pytest.fixture()
def skill_root(tmp_path, monkeypatch):
    """把「保存目录」和「运行时读取目录」一起改道到临时目录。"""
    root = tmp_path / "skills"
    root.mkdir()
    monkeypatch.setattr(skill_curator, "SKILLS_DIR", root)
    monkeypatch.setattr(prompt_registry, "SKILLS_DIR", root)
    prompt_registry._cache.clear()
    yield root
    prompt_registry._cache.clear()


@pytest.fixture()
def curator(skill_root):
    return SkillCurator()


# ── a. 保存后必须读得到（改前必红）─────────────────────────────
def test_save_skill_is_readable_by_get_prompt(curator, skill_root):
    assert curator.save_skill(Skill(
        name="t323_dirform",
        description="T-323 回归技能",
        when_to_use="验证保存路径",
        prompt=f"保存后必须能读到的正文 {MARKER}",
    ))["success"]

    # 落盘位置是目录形态
    assert (skill_root / "t323_dirform" / "SKILL.md").exists()
    # 运行时读取路径读得到同一份正文（改前这里返回 SENTINEL）
    body = prompt_registry.get_prompt("t323_dirform", SENTINEL)
    assert body != SENTINEL
    assert MARKER in body


# ── a'. 不动不变式：save 路径 == get_prompt 读取路径 ─────────────
def test_save_path_equals_runtime_read_path():
    from app.core.paths import SKILLS_ROOT

    path = SkillCurator()._skill_path("any_skill")
    assert path == SKILLS_ROOT / "any_skill" / "SKILL.md"
    # prompt_registry 第 2 层解析的就是 SKILLS_DIR/<name>/SKILL.md
    assert prompt_registry.SKILLS_DIR / "any_skill" / "SKILL.md" == SKILLS_ROOT / "any_skill" / "SKILL.md"


# ── b. frontmatter 6 键保留 ───────────────────────────────────
def test_save_keeps_skill_md_frontmatter_keys(curator, skill_root):
    curator.save_skill(Skill(
        name="t323_frontmatter",
        description="frontmatter 校验",
        when_to_use="验证时，检查时",
        prompt="正文",
    ))
    text = (skill_root / "t323_frontmatter" / "SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\n")
    front = re.match(r"^---\n(.*?)\n---", text, re.DOTALL).group(1)
    keys = [ln.split(":", 1)[0] for ln in front.splitlines() if re.match(r"^\w+:", ln)]
    assert keys == ["name", "description", "type", "version", "enabled", "keywords"]
    assert "name: t323_frontmatter" in front
    assert "type: custom" in front
    assert "enabled: true" in front
    assert "- 验证时" in front and "- 检查时" in front


# ── c. 历史平铺 .md 的迁移 ────────────────────────────────────
def test_flat_skill_migrates_to_dir_on_save(curator, skill_root):
    flat = skill_root / "t323_flat.md"
    flat.write_text(
        "---\nname: t323_flat\ndescription: 旧的平铺技能\nextra_key: keep_me\n---\n\n旧正文\n",
        encoding="utf-8",
    )
    assert not (skill_root / "t323_flat").exists()

    assert curator.save_skill(Skill(name="t323_flat", description="迁移验证", prompt="新正文"))["success"]

    assert not flat.exists(), "平铺文件必须消失（迁移而非并存）"
    target = skill_root / "t323_flat" / "SKILL.md"
    assert target.exists()
    text = target.read_text(encoding="utf-8")
    assert "新正文" in text
    assert "extra_key: keep_me" in text, "迁移保留用户自定义 frontmatter 键"
    assert "T323_flat" not in text
    assert "新正文" in prompt_registry.get_prompt("t323_flat", SENTINEL)

    # 迁移后列表只有一个条目，且没有遗留平铺
    listed = curator.list_skills()
    assert [s["name"] for s in listed["skills"]] == ["t323_flat"]
    assert listed["legacy_flat"] == []


def test_both_layouts_keep_dir_form_and_archive_flat(curator, skill_root):
    """两种形态并存时：目录形态（运行时真源）胜出，平铺文件进留档区，一个字都不丢。"""
    (skill_root / "t323_flat_copy").mkdir()
    (skill_root / "t323_flat_copy" / "SKILL.md").write_text(
        "---\nname: t323_flat_copy\ndescription: 目录形态\n---\n\n目录正文\n", encoding="utf-8"
    )
    flat = skill_root / "t323_flat_copy.md"
    flat.write_text("---\nname: t323_flat_copy\ndescription: 平铺形态\n---\n\n平铺正文\n", encoding="utf-8")
    curator.save_skill(Skill(name="t323_flat_copy", prompt="覆盖正文"))

    # 不丢字：平铺原文留在 .legacy-flat/ 里，且该目录不进列表/索引
    archived = list((skill_root / ".legacy-flat").glob("*.md"))
    assert len(archived) == 1
    assert "平铺正文" in archived[0].read_text(encoding="utf-8")
    assert not flat.exists()
    assert ".legacy-flat" not in [s["name"] for s in curator.list_skills()["skills"]]


# ── d. 列表不再返回"读不进去"的条目 ───────────────────────────
def test_list_only_returns_runtime_readable_entries(curator, skill_root):
    (skill_root / "t323_legacy.md").write_text(
        "---\nname: t323_legacy\ndescription: 平铺幽灵\n---\n\n旧正文\n", encoding="utf-8"
    )
    curator.save_skill(Skill(name="t323_ok", prompt=f"正文 {MARKER}"))

    listed = curator.list_skills()
    names = [s["name"] for s in listed["skills"]]
    assert names == ["t323_ok"], "平铺技能不再出现在列表里"
    assert listed["legacy_flat"] == ["t323_legacy.md"], "平铺文件如实上报，不静默吞掉"
    assert listed["count"] == 1
    # 不变式：列出来的每一条都读得进去
    for s in listed["skills"]:
        assert prompt_registry.get_prompt(s["name"], SENTINEL) != SENTINEL


@pytest.mark.asyncio
async def test_skill_api_list_reports_legacy_flat(skill_root, monkeypatch):
    (skill_root / "t323_legacy.md").write_text("---\nname: x\n---\n正文\n", encoding="utf-8")
    monkeypatch.setattr(skill_api, "_skills_root", lambda: skill_root)

    res = await skill_api.skill_storage_info()
    assert res["code"] == 0
    assert res["data"]["legacy_flat"] == ["t323_legacy.md"]
    assert res["data"]["stats"]["custom"] == 1


# ── e. zip 导入走同一保存路径 ─────────────────────────────────
@pytest.mark.asyncio
async def test_zip_import_writes_dir_form_and_is_readable(skill_root, monkeypatch):
    from app.services import prompt_versioning

    async def _noop_sync(*args, **kwargs):
        return {"success": True}

    monkeypatch.setattr(prompt_versioning, "sync_after_skill_write", _noop_sync)
    monkeypatch.setattr(skill_api, "_skills_root", lambda: skill_root)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("SKILL.md", "---\nname: t323_imported\ndescription: 导入技能\n---\n\n导入正文 {m}\n".format(m=MARKER))
    buf.seek(0)

    class FakeUpload:
        filename = "t323.zip"

        async def read(self):
            return buf.getvalue()

    res = await skill_api.import_skill(file=FakeUpload(), force=False)
    assert res["code"] == 0, res
    target = skill_root / "t323_imported" / "SKILL.md"
    assert target.exists()
    assert not (skill_root / "t323_imported.md").exists()
    assert MARKER in prompt_registry.get_prompt("t323_imported", SENTINEL)


# ── f. 端到端：真发 HTTP 一次 ─────────────────────────────────
@pytest.mark.asyncio
async def test_http_post_save_then_list_then_get_prompt(skill_root, monkeypatch):
    httpx = pytest.importorskip("httpx")
    from app.services import prompt_versioning

    async def _noop_sync(*args, **kwargs):
        return {"success": True}

    monkeypatch.setattr(prompt_versioning, "sync_after_skill_write", _noop_sync)
    monkeypatch.setattr(skill_api, "_skills_root", lambda: skill_root)

    from app.core.database import init_db
    await init_db()

    from app.main import app
    if not any(str(getattr(r, "path", "")).startswith("/api/skills") for r in app.routes):
        from app.main import _mount_deferred_routers
        await _mount_deferred_routers()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t323") as ac:
        resp = await ac.post("/api/skills/save", json={
            "name": "t323_http",
            "description": "HTTP 保存回归",
            "when_to_use": "端到端",
            "prompt": f"HTTP 正文 {MARKER}",
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["code"] == 0, resp.text

        listed = await ac.get("/api/skills/list")
        assert listed.status_code == 200
        payload = listed.json()
        assert payload["code"] == 0, payload
        ids = [s["id"] for s in payload["data"]["skills"]]
        assert "t323_http" in ids

    assert (skill_root / "t323_http" / "SKILL.md").exists()
    body = prompt_registry.get_prompt("t323_http", SENTINEL)
    assert body != SENTINEL and MARKER in body


# ── g. 既有技能一个不受影响 ───────────────────────────────────
def test_existing_dir_skills_still_readable_from_same_source():
    from app.core.paths import SKILLS_ROOT
    from app.core.prompt_registry import _read_skill_body

    dirs = sorted(d for d in SKILLS_ROOT.iterdir()
                  if d.is_dir() and (d / "SKILL.md").exists() and not d.name.startswith("."))
    assert len(dirs) >= 5
    for d in dirs[:5]:
        expected = _read_skill_body(d / "SKILL.md")
        got = prompt_registry.get_prompt(d.name, SENTINEL)
        assert got == expected, f"{d.name} 的 get_prompt 结果变了"


# ── 反向验证：把保存路径改回平铺 ⇒ 「保存后能读到」必然红 ─────────
def test_reverse_flat_write_breaks_runtime_read(skill_root, monkeypatch):
    """复现改前形态：save 写平铺 .md ⇒ get_prompt 读不到（这条红过，证明 a 有效）。"""
    monkeypatch.setattr(
        SkillCurator, "_skill_path",
        lambda self, name: self._skills_dir / f"{self._sanitize_name(name)}.md",
    )
    prompt_registry._cache.clear()
    SkillCurator().save_skill(Skill(name="t323_reverse", prompt=f"正文 {MARKER}"))
    assert (skill_root / "t323_reverse.md").exists()
    assert prompt_registry.get_prompt("t323_reverse", SENTINEL) == SENTINEL
