"""T-218：把 DSH home **真正搬进软件目录**（T-194 只改了代码落点）。

覆盖（对应任务书的 a–h）：
  a. dry-run 零写入：目标零新增、旧目录未改名、不动一个字节，且报告出"多少文件 / 多大"；
  b. 临时副本 apply：session 文件数 / storages 文件数 / profiles 目录数 / workspace 文件数
     四项逐项相等，且 node_modules 一个目录都没复制（含"只有 node_modules 的 profile"边界）；
  c. 对账失败（桩把目标 sessions 少报 1）⇒ 中止 + 回滚 + 退出码 1 + 旧目录完好；
  d. 幂等：连跑两次 apply ⇒ 第二次报"已迁移，跳过"，不重复写入；
  e. 旧目录原样保留（不改名、不删）且抽 3 个文件 sha256 不变（铁律：只复制不移动）；
  f. 目标路径落在软件目录内（backend/data/dsh-home），且 --data-dir 可整体改道；
  g. DSH_HOME 环境变量优先于默认落点（消费侧 dsh_bridge 与 paths 同源）；
  h. 回归走 pytest -k "dsh or migrate or locality" + import app.main（命令行验收，不在本文件）。
"""

import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import dsh_bridge
from app.core import paths as lzh_paths
from scripts import migrate_data_inward as mig


# ============================================================
# 夹具：一个"软件目录之外"的旧 DSH home（含 node_modules 的两种形态）
# ============================================================

def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture()
def layers(tmp_path: Path) -> SimpleNamespace:
    old = tmp_path / "outside" / ".dsh-probe" / "dsh-home"
    data_root = tmp_path / "software" / "backend" / "data"
    data_root.mkdir(parents=True, exist_ok=True)

    # sessions：3 个文件（含一级子目录）
    _write(old / "sessions" / "aa" / "s1.jsonl", '{"id":"s1"}\n')
    _write(old / "sessions" / "aa" / "s2.jsonl", '{"id":"s2"}\n')
    _write(old / "sessions" / "s3.jsonl", '{"id":"s3"}\n')
    # storages：2 个文件
    _write(old / "storages" / "st1.json", '{"k":1}\n')
    _write(old / "storages" / "sub" / "st2.json", '{"k":2}\n')
    # workspace：2 个文件
    _write(old / "workspace" / "ws1.md", "工作区一\n")
    _write(old / "workspace" / "sub" / "ws2.md", "工作区二\n")
    # profiles：3 个目录，其中 p2 **只有** node_modules（最容易在对账时被漏掉的边界）
    _write(old / "profiles" / "p1" / "config.json", '{"profile":"p1"}\n')
    _write(old / "profiles" / "p1" / "node_modules" / "dep" / "index.js", "module.exports=1\n")
    _write(old / "profiles" / "p1" / "node_modules" / "dep" / "deep" / "x.js", "// deep\n")
    _write(old / "profiles" / "p2" / "node_modules" / "dep" / "index.js", "// only deps\n")
    _write(old / "profiles" / "p3" / "settings.json", '{"profile":"p3"}\n')

    return SimpleNamespace(
        old=old,
        parent=old.parent,
        data_root=data_root,
        dst=data_root / "dsh-home",
        counts={"sessions": 3, "storages": 2, "profiles": 3, "workspace": 2},
    )


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _tree(root: Path):
    """(文件数, 目录名集合, 文件名集合) —— 用来断言"一个字节都没动"。"""
    files = 0
    dirs = set()
    names = set()
    for dirpath, dirnames, filenames in os.walk(root):
        for d in dirnames:
            dirs.add(os.path.relpath(os.path.join(dirpath, d), root))
        for f in filenames:
            files += 1
            names.add(os.path.relpath(os.path.join(dirpath, f), root))
    return files, dirs, names


def _run(layers: SimpleNamespace, apply: bool, **kwargs) -> int:
    return mig.run(
        target="dsh-home",
        data_dir=layers.data_root,
        dsh_home_src=layers.old,
        apply=apply,
        **kwargs,
    )


# ============================================================
# a. dry-run：目标零新增、旧目录未改名、不写任何文件
# ============================================================

def test_dry_run_writes_nothing_and_keeps_old_dir(layers, capsys):
    old_before = _tree(layers.old)
    parent_before = sorted(p.name for p in layers.parent.iterdir())

    rc = _run(layers, apply=False)
    out = capsys.readouterr().out

    assert rc == 0
    assert not layers.dst.exists(), "dry-run 不许创建目标目录"
    assert _tree(layers.old) == old_before
    assert sorted(p.name for p in layers.parent.iterdir()) == parent_before, "dry-run 不许给旧目录改名"
    # 报告要能说清"复制什么、多少、多大、目标在哪"
    assert "DRY-RUN" in out
    assert "sessions" in out and "profiles" in out and "workspace" in out
    assert "MB" in out and "合计" in out
    assert str(layers.dst) in out


def test_cli_defaults_to_dry_run(layers, capsys):
    rc = mig.main([
        "--target", "dsh-home",
        "--data-dir", str(layers.data_root),
        "--dsh-home-src", str(layers.old),
    ])
    out = capsys.readouterr().out

    assert rc == 0
    assert "DRY-RUN" in out
    assert not layers.dst.exists()


# ============================================================
# b. 临时副本 apply：四项对账全相等
# ============================================================

def test_apply_reconciles_four_items(layers, capsys):
    before_old = _tree(layers.old)

    rc = _run(layers, apply=True)
    out = capsys.readouterr().out

    assert rc == 0
    assert mig.dsh_home_counts(layers.dst) == layers.counts
    assert mig.dsh_home_counts(layers.dst) == mig.dsh_home_counts(layers.old)
    assert _tree(layers.old) == before_old, "apply 之后旧目录必须原样（只复制不移动）"
    # 内容确实复制过去了（不是只建了空目录）
    assert (layers.dst / "sessions" / "aa" / "s1.jsonl").read_bytes() == (
        layers.old / "sessions" / "aa" / "s1.jsonl"
    ).read_bytes()
    assert "对账通过" in out
    for label in ("sessions 文件数", "storages 文件数", "profiles 目录数", "workspace 文件数"):
        assert label in out
    assert "OK" in out and "MISMATCH" not in out


def test_apply_never_copies_node_modules(layers, capsys):
    rc = _run(layers, apply=True)
    out = capsys.readouterr().out

    assert rc == 0
    leaked = [d for _dp, dn, _fn in os.walk(layers.dst) for d in dn if d == "node_modules"]
    assert leaked == [], f"node_modules 被复制了：{leaked}"
    assert mig._node_modules_count(layers.old) == 2  # p1 + p2
    # 只有 node_modules 的 profile 目录仍然要建出来（否则 profiles 目录数对不上）
    assert (layers.dst / "profiles" / "p2").is_dir()
    assert (layers.dst / "profiles" / "p1" / "config.json").is_file()
    assert "不复制：node_modules" in out


# ============================================================
# c. 对账失败（桩少 1 个 session 文件）⇒ 中止 + 回滚 + 退出码 1 + 旧目录完好
# ============================================================

def test_reconcile_failure_aborts_rolls_back_and_exits_nonzero(layers, capsys):
    real = mig.dsh_home_counts
    dst = layers.dst

    def stub(path):
        counts = dict(real(path))
        if Path(path) == dst:
            counts["sessions"] = max(0, counts["sessions"] - 1)  # 少 1 个 session 文件
        return counts

    before_counts = mig.dsh_home_counts(layers.old)
    before_sha = _sha(layers.old / "sessions" / "s3.jsonl")
    before_tree = _tree(layers.old)

    rc = _run(layers, apply=True, counter=stub)
    out = capsys.readouterr().out

    assert rc == 1, "对账不通过必须退出码非 0"
    assert "MISMATCH" in out
    assert "中止" in out and "已回滚" in out
    # 不留半成品：本次写出的文件被删掉，目标目录不留残余
    assert not dst.exists() or not any(dst.iterdir())
    # 旧目录一个字节都没动
    assert _tree(layers.old) == before_tree
    assert mig.dsh_home_counts(layers.old) == before_counts
    assert _sha(layers.old / "sessions" / "s3.jsonl") == before_sha


# ============================================================
# d. 幂等：连跑两次 apply ⇒ 第二次"已迁移，跳过"
# ============================================================

def test_apply_is_idempotent(layers, capsys):
    assert _run(layers, apply=True) == 0
    capsys.readouterr()
    first = _tree(layers.dst)

    rc = _run(layers, apply=True)
    out = capsys.readouterr().out

    assert rc == 0
    assert "已迁移，跳过" in out
    assert _tree(layers.dst) == first, "第二次 apply 不许改动目标"


# ============================================================
# e. 旧目录保留且内容未变（抽 3 个文件 sha256）
# ============================================================

def test_old_dir_kept_untouched_by_sha256(layers, capsys):
    samples = [
        layers.old / "sessions" / "aa" / "s1.jsonl",
        layers.old / "storages" / "st1.json",
        layers.old / "profiles" / "p1" / "config.json",
    ]
    before = [_sha(p) for p in samples]
    names_before = sorted(p.name for p in layers.parent.iterdir())

    assert _run(layers, apply=True) == 0

    assert layers.old.is_dir(), "旧目录必须原样在（只复制不移动）"
    assert sorted(p.name for p in layers.parent.iterdir()) == names_before
    assert not any(".migrated-" in p.name for p in layers.parent.iterdir()), "dsh-home 不删/不改名旧目录"
    assert [_sha(p) for p in samples] == before
    out = capsys.readouterr().out
    assert "旧目录" in out and "回滚" in out


# ============================================================
# f. 目标路径断言 = 软件目录内的 backend/data/dsh-home
# ============================================================

def test_target_path_is_inside_software_dir(layers, monkeypatch):
    # 默认落点 = ROOT_DIR(backend)/data/dsh-home —— 也就是软件目录内
    default_home = lzh_paths.ROOT_DIR / "data" / "dsh-home"
    assert default_home == lzh_paths.REPO_ROOT / "backend" / "data" / "dsh-home"
    assert "backend" in default_home.parts and "data" in default_home.parts
    # 生效落点 = DATA_DIR/dsh-home（LIZUI_DATA_DIR 改道时整体跟着走，公式不变）
    home = lzh_paths.dsh_home_dir()
    assert home.name == "dsh-home"
    assert home == lzh_paths.DATA_DIR / "dsh-home"
    # 旧位置仍在软件目录之外（只作迁移的只读源，任何写入路径都不得引用）
    assert lzh_paths.LEGACY_DSH_HOME_DIR != home
    assert lzh_paths.REPO_ROOT not in lzh_paths.LEGACY_DSH_HOME_DIR.parents
    # --data-dir 改道后目标整体跟着走（测试/多实例隔离），dry-run 仍然零写入
    assert mig.run(target="dsh-home", data_dir=layers.data_root,
                   dsh_home_src=layers.old, apply=False) == 0
    assert not (layers.data_root / "dsh-home").exists()


# ============================================================
# g. DSH_HOME 环境变量优先于默认值
# ============================================================

def test_dsh_home_env_var_wins(monkeypatch, tmp_path):
    default_home = lzh_paths.dsh_home_dir()
    monkeypatch.delenv("DSH_HOME", raising=False)
    assert dsh_bridge._dsh_home() == default_home
    assert Path(dsh_bridge.DEFAULT_DSH_HOME) == default_home

    custom = tmp_path / "custom-dsh-home"
    monkeypatch.setenv("DSH_HOME", str(custom))
    assert dsh_bridge._dsh_home() == custom
    # 默认值（未设变量时）落在软件目录内的 DATA_DIR/dsh-home，不是用户目录
    assert default_home == lzh_paths.DATA_DIR / "dsh-home"
    assert lzh_paths.REPO_ROOT in (lzh_paths.ROOT_DIR / "data" / "dsh-home").parents
