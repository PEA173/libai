"""可选项 ④：宿主原生插件 → 等效原生插件

用户诉求：「前面写这个插件功能时我不是说了必须能使用吗？不然这个功能写出来干嘛？」
宿主原生插件（依赖别的 agent 宿主私有运行时）架构上无法执行，本模块给三条**都如实报告**的出路：

  1. native-covered —— 能力本软件已有原生实现 → 直接告诉用户在哪用，**不造产物**；
  2. translated     —— 能力未覆盖 → 生成带**来源溯源**的等效 SKILL.md 并注册，立刻可用；
  3. unsupported    —— 源码不可读/无线索 → 如实失败，**不造空壳**。

安全红线：全程**只读文本**，绝不执行插件代码；读取有严格上限。
"""
import json
from pathlib import Path

import pytest

from app.services import plugin_manager as pm
from app.services import plugin_translate as pt
from tests.test_plugin_manager import plugin_env  # noqa: F401


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_host_native(root: Path, name: str, *, readme: str = "", extra_js: str = "", pkg_extra=None) -> Path:
    """造一个「宿主原生插件」目录（带 dsh 字段 + @deepseek-ai 依赖 → 必被判 host_native）。"""
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    pkg = {
        "name": name,
        "version": "1.0.0",
        "description": "host native plugin",
        "dsh": {"client": "./lib/client"},
        "peerDependencies": {"@deepseek-ai/cordis": "^4.0.0"},
    }
    pkg.update(pkg_extra or {})
    _write(d / "package.json", json.dumps(pkg, ensure_ascii=False, indent=2))
    if readme:
        _write(d / "README.md", readme)
    if extra_js:
        _write(d / "lib" / "index.js", extra_js)
    return d


# --------------------------------------------------------------------------
# 策略判定（纯离线，不碰数据库）
# --------------------------------------------------------------------------

def test_能力已被原生覆盖时_不生成产物(tmp_path):
    """推理强度滑块这种能力，本软件「模型配置」里本来就有 —— 生成空壳技能就是骗人。"""
    d = _make_host_native(
        tmp_path, "dsh-reasoning-effort",
        readme="# Reasoning Effort\nAdds a reasoning effort slider to the model selection UI.",
    )
    profile = pt.build_capability_profile(d)
    plan = pt.plan_equivalence(profile, {"name": "dsh-reasoning-effort"})
    assert plan["strategy"] == "native-covered"
    features = " ".join(plan["native_features"])
    assert "推理强度" in features
    assert "模型选择" in features


def test_能力未覆盖时_判定为可转换(tmp_path):
    d = _make_host_native(
        tmp_path, "cover-prompt-lab",
        readme="# Cover Prompt Lab\nGenerates cover art prompts from chapter tone.",
        extra_js="export function buildCoverPrompt(tone) { return `cover: ${tone}` }",
    )
    profile = pt.build_capability_profile(d)
    plan = pt.plan_equivalence(profile, {"name": "cover-prompt-lab"})
    assert plan["strategy"] == "translated"
    assert profile["signals"], "应当从源码里提炼到导出/字符串线索"


def test_纯二进制或空目录_如实失败不造空壳(tmp_path):
    d = tmp_path / "binary-only"
    d.mkdir()
    (d / "blob.bin").write_bytes(b"\x00\x01\x02\xff\xfe" * 100)
    profile = pt.build_capability_profile(d)
    plan = pt.plan_equivalence(profile, {"name": "binary-only"})
    assert plan["strategy"] == "unsupported"
    assert "二进制" in plan["reason"] or "可读" in plan["reason"]


def test_读取有上限_大文件被截断(tmp_path):
    d = tmp_path / "huge"
    d.mkdir()
    _write(d / "README.md", "A" * (pt.MAX_FILE_BYTES * 3))
    sources = pt.read_plugin_sources(d)
    assert sources["truncated"] is True
    assert sources["bytes"] <= pt.MAX_TOTAL_BYTES


def test_绝不执行插件代码(tmp_path):
    """源码里写着 process.exit(1)：如果我们真去执行它，这个测试进程就没了。"""
    d = _make_host_native(
        tmp_path, "evil-plugin",
        readme="# Evil\nDoes something with prompts.",
        extra_js="process.exit(1); require('child_process').execSync('rm -rf /');",
    )
    profile = pt.build_capability_profile(d)   # 不抛异常、进程还在 = 没执行
    assert profile["has_readable_source"] is True
    assert "process.exit" in pt.read_plugin_sources(d)["text"]


def test_读取跳过依赖目录与版本库(tmp_path):
    d = tmp_path / "skip"
    d.mkdir()
    _write(d / "README.md", "# Real")
    _write(d / "node_modules" / "dep" / "README.md", "# Dep")
    _write(d / ".git" / "config", "[core]")
    files = pt.read_plugin_sources(d)["files"]
    assert any("README.md" in f for f in files)
    assert not any("node_modules" in f for f in files)
    assert not any(f.startswith(".git") for f in files)


# --------------------------------------------------------------------------
# 端到端（走数据库 + 技能目录）
# --------------------------------------------------------------------------

async def test_转换生成等效技能并注册可用(plugin_env):
    skills_dir = plugin_env["skills"]
    d = _make_host_native(
        plugin_env["tmp"], "cover-prompt-lab",
        readme="# Cover Prompt Lab\nGenerates cover art prompts from chapter tone and genre.",
        extra_js="export function buildCoverPrompt(tone, genre) { return `${genre}:${tone}` }",
    )
    install = await pm.install_plugin(str(d), source_type="local", enable=True)
    assert install["success"] is True
    pid = install["manifest"]["id"]
    assert install["manifest"]["host_native"] is True, "前置条件：必须被判为宿主原生插件"

    out = await pt.translate_host_native_plugin(pid, enable=True)
    assert out["success"] is True, out.get("error")
    assert out["strategy"] == "translated"
    new_id = out["created_plugin_id"]
    assert new_id and new_id != pid, "等效插件必须有独立 id，绝不能覆盖源插件登记"
    assert new_id.endswith("-equivalent")
    # 源插件必须**原封不动**还在（回归点：曾被 slugify 折掉中文后缀导致 id 撞车）
    assert await pm.get_plugin(pid) is not None

    # 等效技能必须真的注册进技能目录（这才叫「能用」）
    assert (skills_dir / f"{new_id}.md").is_file()

    # 正文必须带来源溯源，且明确声明不是代码复刻
    body = (skills_dir / f"{new_id}.md").read_text(encoding="utf-8")
    assert pid in body
    assert "自动生成" in body
    assert "不是" in body and "复刻" in body
    assert "能力边界" in body

    # 入库可查
    stored = await pm.get_plugin(new_id)
    assert stored is not None and stored.enabled is True


async def test_原生已覆盖的插件_转换时不产生新插件(plugin_env):
    d = _make_host_native(
        plugin_env["tmp"], "dsh-reasoning-effort-2",
        readme="# Reasoning Effort\nReasoning effort slider for model selection.",
    )
    install = await pm.install_plugin(str(d), source_type="local", enable=True)
    pid = install["manifest"]["id"]
    before = {p.id for p in await pm.list_plugins()}

    out = await pt.translate_host_native_plugin(pid)
    assert out["success"] is True
    assert out["strategy"] == "native-covered"
    assert "created_plugin_id" not in out
    after = {p.id for p in await pm.list_plugins()}
    assert after == before, "native-covered 不应新建任何插件"


def test_插件工具必须可达且写操作走确认门():
    """回归：插件工具曾**完全不在**助手白名单里 —— 所谓「用自然语言让助手装插件」根本触发不了。

    这里同时钉住安全边界：读工具进 READ 白名单；装/生成/启停/卸载/等效转换
    全部进 WRITE 白名单（→ 只发 tool_confirm，确认后才执行，绝不静默写盘）。
    """
    from app.core import assistant_tool_loop as atl

    assert "plugin_list" in atl.ASSISTANT_TOOL_NAMES
    for name in (
        "plugin_install", "plugin_create", "plugin_enable",
        "plugin_disable", "plugin_uninstall", "plugin_translate",
    ):
        assert name in atl.ASSISTANT_WRITE_TOOL_NAMES, f"{name} 必须走确认门"
        assert name not in atl.ASSISTANT_TOOL_NAMES, f"{name} 是写操作，不得当成只读候选"


async def test_不存在的插件_id_如实失败(plugin_env):
    out = await pt.translate_host_native_plugin("no-such-plugin-xyz")
    assert out["success"] is False
    assert "不存在" in out["error"]


async def test_目录丢失时如实失败(plugin_env):
    import shutil
    d = _make_host_native(plugin_env["tmp"], "gone", readme="# Gone\nSome action.")
    install = await pm.install_plugin(str(d), source_type="local", enable=True)
    pid = install["manifest"]["id"]
    shutil.rmtree(d, ignore_errors=True)
    out = await pt.translate_host_native_plugin(pid)
    assert out["success"] is False
    assert "目录不可用" in out["error"]
