"""P0-2：产品技能精选目录（DSH skill-filesystem customSkillDirs）的契约与同步。

钉住：
  ① 清单里的每个技能都真实存在、frontmatter 有 name/description、name 唯一；
  ② 内部提示词模板（系统提示 / JSON 流水线 / 封面生图 / 骨架）不在清单里；
  ③ sync 幂等：只挂清单 ∩ 启用态；停用即移除链接；真实目录一律不删；
  ④ 三份受管 profile 都声明了 customSkillDirs（否则内核根本不会扫描精选目录）；
  ⑤ profile 落盘会触发同步（内核启动前目录已经就绪）。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from app.core import dsh_bridge, dsh_profile, dsh_skill_catalog

REPO = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO / "dsh" / "lzh-plugin"

# 内部提示词模板的代表：它们即便 agent_visible=true 也不该进模型可调用清单
INTERNAL_TEMPLATES = {
    "llm_helper_system",
    "cover_prompt_json",
    "deconstruct_prompt",
    "ai_prose_generation_skeleton",
    "ai_prose_candidate_skeleton",
    "agent_plan_service_system",
    "extract_system",
    "summary_system",
}


def _frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---"), f"缺 frontmatter：{path}"
    _, body, _ = text.split("---", 2)
    data = yaml.safe_load(body)
    assert isinstance(data, dict), f"frontmatter 不是字典：{path}"
    return data


def _make_skill(root: Path, directory: str, name: str) -> None:
    target = root / directory
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: 测试技能 {name}\n---\n正文\n",
        encoding="utf-8",
    )


def _write_catalog(path: Path, ids: list[str]) -> None:
    path.write_text(json.dumps({"ids": ids}, ensure_ascii=False), encoding="utf-8")


def test_清单技能真实存在且_frontmatter_合法():
    data, why = dsh_skill_catalog.load_catalog()
    assert data, why
    ids = [str(item) for item in data["ids"]]
    assert len(ids) >= 20, f"精选技能太少（{len(ids)}），技能页等于空目录"
    assert len(ids) == len(set(ids)), "清单里有重复 id"

    skills_root = dsh_skill_catalog.skills_root()
    names: set[str] = set()
    slugs: set[str] = set()
    for skill_id in ids:
        skill_file = skills_root / skill_id / "SKILL.md"
        assert skill_file.is_file(), f"清单里的技能不存在或缺 SKILL.md：{skill_id}"
        fm = _frontmatter(skill_file)
        name = str(fm.get("name") or "").strip()
        description = str(fm.get("description") or "").strip()
        assert name, f"{skill_id} 缺 name"
        assert description, f"{skill_id} 缺 description"
        assert name not in names, f"技能 name 重复：{name}（{skill_id}）"
        names.add(name)
        slug = dsh_skill_catalog.dsh_slug(name)
        assert slug, f"{skill_id} 的技能名转不出 DSH 合法名：{name!r}"
        assert slug not in slugs, f"DSH 技能名冲突：{slug}（{skill_id}）"
        slugs.add(slug)


def test_内部提示词模板不在清单里():
    data, _ = dsh_skill_catalog.load_catalog()
    ids = {str(item) for item in data["ids"]}
    leaked = ids & INTERNAL_TEMPLATES
    assert not leaked, f"内部提示词模板被暴露给模型：{leaked}"


def test_sync_只挂启用态且幂等(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    # alpha_skill 含下划线 ⇒ 生成单文件；beta-skill 合法 ⇒ junction
    _make_skill(skills, "alpha", "alpha_skill")
    _make_skill(skills, "beta", "beta-skill")
    catalog = tmp_path / "catalog.json"
    _write_catalog(catalog, ["alpha", "beta", "missing"])
    target = tmp_path / "linked"

    ok, why = dsh_skill_catalog.sync(
        ["alpha"], skills_dir=skills, target_dir=target, catalog_path=catalog,
    )
    assert ok, why
    wrapper = target / "alpha-skill.md"
    assert wrapper.is_file(), "下划线技能没有生成 DSH 合法名单文件"
    text = wrapper.read_text(encoding="utf-8")
    assert "name: alpha-skill" in text and "lzh_source: alpha" in text
    assert "正文" in text.split("---", 2)[2], "插件生成时丢了技能正文"
    assert not (target / "beta-skill").exists()

    ok, why = dsh_skill_catalog.sync(
        ["alpha", "beta"], skills_dir=skills, target_dir=target, catalog_path=catalog,
    )
    assert ok, why
    assert wrapper.is_file() and (target / "beta-skill").exists()

    ok, why = dsh_skill_catalog.sync(
        [], skills_dir=skills, target_dir=target, catalog_path=catalog,
    )
    assert ok, why
    assert not wrapper.exists() and not (target / "beta-skill").exists()

    ok, why = dsh_skill_catalog.sync(
        None, skills_dir=skills, target_dir=target, catalog_path=catalog,
    )
    assert ok, why
    assert wrapper.is_file() and (target / "beta-skill").exists()


def test_sync_不删真实目录(tmp_path):
    skills = tmp_path / "skills"
    skills.mkdir()
    _make_skill(skills, "alpha", "alpha_skill")
    catalog = tmp_path / "catalog.json"
    _write_catalog(catalog, ["alpha"])
    target = tmp_path / "linked"
    real = target / "keep-me"
    real.mkdir(parents=True)
    (real / "note.txt").write_text("用户自己的目录", encoding="utf-8")

    ok, why = dsh_skill_catalog.sync(
        None, skills_dir=skills, target_dir=target, catalog_path=catalog,
    )
    assert ok, why
    assert real.is_dir() and (real / "note.txt").is_file(), "真实目录被删了"


@pytest.mark.parametrize("template", ["profile-brain", "profile-brain-rw", "profile-brain-full"])
def test_三份profile都声明了精选技能目录(template):
    text = (PLUGIN_DIR / template / "cordis.patch.yml").read_text(encoding="utf-8")
    assert "- id: skill-filesystem" in text, f"{template} 没有覆盖 skill-filesystem"
    assert "customSkillDirs:" in text, f"{template} 没有 customSkillDirs"
    assert "skills/.dsh_catalog" in text, f"{template} 的精选目录路径不对"


def test_profile落盘会同步技能目录(tmp_path):
    ok, why = dsh_profile.materialize_tier_profile("lzh-brain-full", dsh_home=tmp_path)
    assert ok, why
    catalog_dir = dsh_skill_catalog.catalog_dir()
    assert catalog_dir.is_dir(), "profile 落盘后精选技能目录不存在"
    assert any(catalog_dir.iterdir()), "精选技能目录是空的（内核将看不到任何技能）"


_PROVIDER_HARNESS = """
import { pathToFileURL } from 'node:url'
const { FileSystemSkillProvider } = await import(pathToFileURL(process.argv[2]).href)
const root = process.argv[3]
const ctx = { logger: { warn() {}, debug() {}, info() {} }, get: () => undefined, on() {} }
const control = { invalidate: () => {}, signal: new AbortController().signal }
const provider = new FileSystemSkillProvider(ctx, control, {
  includeDefaultRoots: false,
  dshHome: 'C:/__nonexistent__/.dsh',
  agentsHome: 'C:/__nonexistent__/.agents',
  watch: false,
  customSkillDirs: [root],
})
const out = await provider.list({ cwd: process.cwd() })
const items = Array.isArray(out) ? out : (out && out.candidates) || []
process.stdout.write(JSON.stringify({ count: items.length, names: items.map((item) => item.name) }))
await provider.dispose()
"""


def test_DSH真实技能提供方能看到全部精选技能(tmp_path):
    """不靠猜：直接跑 DSH 的 FileSystemSkillProvider，让它扫我们的精选目录。

    这条用例抓过真 bug：产品技能名用下划线，DSH 的 isSkillName 只认连字符，
    39 个技能里 37 个会被判 invalid skill name 静默忽略。现在下划线技能生成
    单文件（name 改连字符），文件名合法的仍走 junction。
    """
    node = shutil.which("node")
    if not node:
        pytest.skip("本机没有 node，跳过 DSH 技能提供方用例")
    provider_lib = Path(dsh_bridge._cli_entry()).parents[3] / (
        "packages/skill/skill-filesystem/lib/index.js"
    )
    if not provider_lib.is_file():
        pytest.skip(f"DSH 构建产物不存在：{provider_lib}")

    harness = tmp_path / "skill-provider-harness.mjs"
    harness.write_text(_PROVIDER_HARNESS, encoding="utf-8")
    proc = subprocess.run(
        [node, str(harness), str(provider_lib), str(dsh_skill_catalog.catalog_dir())],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    payload = json.loads([line for line in proc.stdout.splitlines() if line.startswith("{")][-1])
    data, _ = dsh_skill_catalog.load_catalog()
    expected = len([item for item in data["ids"]
                    if (dsh_skill_catalog.skills_root() / item / "SKILL.md").is_file()])
    assert payload["count"] == expected, proc.stderr[-2000:]
    assert "review-de-ai" in payload["names"], "下划线技能没有转成 DSH 合法名"
    assert "adapt" in payload["names"] and "deconstruct" in payload["names"]
    assert "ignored" not in proc.stderr, f"DSH 忽略了技能：{proc.stderr[-2000:]}"
