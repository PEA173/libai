"""T-235：判定服务就地化（D-25）、profile 加层与回滚的棘轮。

钉住四件事：
  ① 权重 / venv / 服务源码全部落在 backend/data/router-laya 下，且**不在** ~/.dsh；
     判定服务自己报的 model 路径也必须在软件目录内（运行期证据，不是配置声明）；
  ② 自动映射：本机全部模型逐个过一遍，任何模型都不会被塞一个它不支持的值；
  ③ 三个 profile 模板都挂上了该插件的层，且默认不干预（mode: manual / autoStart: false）；
  ④ 加层与回滚可逆：还原后 cordis.patch.yml 与备份**逐字**相同。
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "backend" / "scripts" / "router_laya_setup.py"
TEMPLATES = [
    REPO / "dsh" / "lzh-plugin" / "profile-brain" / "cordis.patch.yml",
    REPO / "dsh" / "lzh-plugin" / "profile-brain-rw" / "cordis.patch.yml",
    REPO / "dsh" / "lzh-plugin" / "profile-brain-full" / "cordis.patch.yml",
]
ROW_MARKER = "# ---- T-235 router-laya"
LEGACY_ROOT = Path.home() / ".dsh"


@pytest.fixture(scope="module")
def setup_mod():
    spec = importlib.util.spec_from_file_location("router_laya_setup", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _inside_data_dir(path: Path, data_root: Path) -> bool:
    """路径是否在软件目录内（resolve 后比较，避免 .. 与短路径绕过）"""
    try:
        resolved = path.resolve()
        root = data_root.resolve()
    except OSError:
        return False
    return resolved == root or root in resolved.parents


# ---------------------------------------------------------------- ① 数据就地
def test_a_权重与venv都在软件目录内(setup_mod):
    paths = setup_mod.paths()
    data_root = Path(paths["data_root"])
    assert data_root == REPO / "backend" / "data" / "router-laya"
    for key in ("weights", "venv", "python", "service_entry", "service_source"):
        path = Path(paths[key])
        assert _inside_data_dir(path, data_root), f"{key} 不在软件目录内：{path}"
        assert LEGACY_ROOT not in path.resolve().parents, f"{key} 仍指向用户目录：{path}"
        assert path.exists(), f"{key} 不存在：{path}"


def test_a_反向验证_旧路径必须被判为不合格():
    """把权重指回 ~/.dsh 时，上面那条断言必须红 —— 这里钉住判据本身。"""
    data_root = REPO / "backend" / "data" / "router-laya"
    old_weights = LEGACY_ROOT / "profiles" / "desktop" / "node_modules" / "dsh-router-laya" / "weights" / "model"
    assert _inside_data_dir(old_weights, data_root) is False
    assert _inside_data_dir(data_root / "weights" / "model", data_root) is True


def test_a_运行期证据_判定服务报的模型路径也在软件目录内(setup_mod):
    info = setup_mod.health()
    if not info:
        pytest.skip("判定服务没在跑（先 python backend/scripts/router_laya_setup.py start）")
    served = Path(str(info.get("model") or ""))
    assert served, "判定服务没有报 model 路径"
    assert _inside_data_dir(served, REPO / "backend" / "data" / "router-laya"), f"服务仍在使用 {served}"
    assert info.get("protocol") == "finetuned"


def test_a_启动壳用环境变量把权重指到软件目录(setup_mod):
    source = setup_mod.ensure_service_entry().read_text(encoding="utf-8")
    assert "LAYA_MODEL" in source
    assert "weights" in source and "model" in source
    # 插件包内代码一行没改：服务源码仍是插件的只读镜像
    mirrored = Path(setup_mod.paths()["service_source"]).read_text(encoding="utf-8")
    assert "LAYAA" not in mirrored
    assert "laya.load" in mirrored or "def http_serve" in mirrored


# ---------------------------------------------------------------- ② 自动映射
def test_自动映射对每个模型都给出合法值或不参与(setup_mod):
    rows = setup_mod.models_report()
    assert rows, "model_config.json 里没有模型"
    for row in rows:
        for tier in ("low", "high", "max"):
            mapping = row["auto_mapping"][tier]
            effort = mapping["effort"]
            if effort == "":
                assert not row["participates"], f"{row['id']} 不参与自动却给了空档"
            else:
                assert effort in row["supported"], f"{row['id']} 被塞了不支持的 {effort}"
        if row["participates"]:
            assert row["auto_mapping"]["max"]["note"], f"{row['id']} 回落没有给原因"


def test_静态映射器不会返回不支持的值(setup_mod):
    cases = [
        (["low", "medium", "high"], "max", "high"),
        (["high"], "low", "high"),
        (["medium"], "max", "medium"),
        ([], "high", ""),
    ]
    for supported, tier, expected in cases:
        effort, _note = setup_mod.map_tier(tier, supported)
        assert effort == expected
        if effort:
            assert effort in supported


# ---------------------------------------------------------------- ③ profile 加层
@pytest.mark.parametrize("template", TEMPLATES, ids=lambda p: p.parent.name)
def test_c_三个profile模板都挂上了这层且默认不干预(template):
    text = template.read_text(encoding="utf-8")
    assert ROW_MARKER in text, f"{template} 没有加层"
    block = text.split(ROW_MARKER, 1)[1]
    assert "name: 'dsh-router-laya'" in block
    assert "mode: manual" in block, "默认必须 manual：没选「自动」时一个字都不许改请求"
    assert "autoStart: false" in block, "807MB 权重不能挂在 DSH 启动上"
    assert "global: false" in block
    # 同一 id 声明两次会打架：bundles 挂的 @lzh/lzh-plugin 不许在 patch 里再写一次
    # （按行判断，注释里提到这个 id 不算声明）
    declared_ids = [line.strip() for line in text.splitlines() if line.strip().startswith("- id:")]
    assert "- id: lzh-plugin" not in declared_ids


def test_c_权限与思考强度是两个轴(setup_mod):
    """profile 里这层只碰思考强度；权限三档的文案来自 agent_access_mode。"""
    from app.core.agent_access_mode import ACCESS_MODE_LABELS

    labels = set(ACCESS_MODE_LABELS.values())
    assert labels == {"仅可查看", "工作区内修改", "完全权限"}
    for template in TEMPLATES:
        text = template.read_text(encoding="utf-8")
        block = text.split(ROW_MARKER, 1)[1] if ROW_MARKER in text else ""
        for label in labels:
            assert label not in block, f"思考强度那层里出现了权限用词：{label}"


# ---------------------------------------------------------------- ④ 回滚
def test_h_回滚把profile还原成改动前的逐字状态(setup_mod, tmp_path, monkeypatch):
    home = tmp_path / "home"
    profile_dir = home / "profiles" / "lzh-brain"
    profile_dir.mkdir(parents=True)
    original = TEMPLATES[0].read_text(encoding="utf-8").replace(ROW_MARKER, "# (removed for test)")
    target = profile_dir / "cordis.patch.yml"
    target.write_text(original, encoding="utf-8")
    monkeypatch.setenv("DSH_HOME", str(home))

    assert setup_mod.install_profile("lzh-brain") == 0
    assert target.read_text(encoding="utf-8") != original
    assert ROW_MARKER in target.read_text(encoding="utf-8")
    backup = Path(str(target) + ".bak-t235")
    assert backup.is_file()

    assert setup_mod.rollback_profile("lzh-brain") == 0
    assert target.read_bytes() == backup.read_bytes()
    assert target.read_text(encoding="utf-8") == original


def test_回滚脚本可用于真实部署的三个profile(setup_mod, tmp_path, monkeypatch):
    """部署目录里的三个 profile：备份存在 → 回滚后逐字等于备份。"""
    home = tmp_path / "home2"
    monkeypatch.setenv("DSH_HOME", str(home))
    for name in ("lzh-brain", "lzh-brain-rw", "lzh-brain-full"):
        profile_dir = home / "profiles" / name
        profile_dir.mkdir(parents=True)
        (profile_dir / "cordis.patch.yml").write_text("base\n", encoding="utf-8")
        assert setup_mod.install_profile(name) == 0
        assert setup_mod.rollback_profile(name) == 0
        assert (profile_dir / "cordis.patch.yml").read_text(encoding="utf-8") == "base\n"
