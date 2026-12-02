"""T-192 浏览数据（登录状态）落点与治理 —— 审计 A5 / C6。

覆盖：落点在软件目录内、禁止备份标记、备份排除清单、一键清除（含被占用时的中性失败）、
「每次关闭即清除」开关、启动回收僵尸槽位、内核进程树收尸、子进程 TMP/TEMP 改道。

反向验证（人工做过的变异）：
  · 把 _launch_direct 里的 ensure_profile_dir() 改回 tempfile.mkdtemp(prefix="lzh_chrome_")
    ⇒ test_a 红（落点不在 paths.browser_profile_dir() 里）；
  · 把 clear_profile_dirs() 改成只删一个目录 ⇒ test_d 红（cleared 与剩余目录数都对不上）。
"""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

import pytest

from app.core import locality as locality_module
from app.core import paths
from app.services import web_browser_service as wbs

REPO_ROOT = Path(wbs.__file__).resolve().parents[3]


@pytest.fixture
def profile_root(tmp_path, monkeypatch):
    """把软件数据目录改道到 tmp：浏览数据必须跟着 DATA_DIR 走，而不是 %TEMP%。"""
    data_dir = tmp_path / "software-data"
    data_dir.mkdir()
    monkeypatch.setattr(paths, "DATA_DIR", data_dir)
    root = data_dir / "browser-profile"
    assert wbs.browser_profile_root() == root
    return root


def _make_slot(root: Path, name: str, size: int = 64) -> Path:
    slot = root / name
    slot.mkdir(parents=True, exist_ok=True)
    (slot / "Cookies").write_bytes(b"x" * size)
    (slot / wbs.DO_NOT_BACKUP_NAME).write_text(wbs.DO_NOT_BACKUP_TEXT, encoding="utf-8")
    return slot


# ---------------------------------------------------------------- a 落点
def test_a_profile_lands_inside_software_dir(profile_root):
    """a. 落点必须在软件目录内（monkeypatch 后断言前缀）并真建出目录。"""
    directory = wbs.ensure_profile_dir("tab-1")

    assert directory.is_dir(), "ensure_profile_dir 必须真的建目录"
    assert directory.parent == paths.browser_profile_dir()
    assert paths.browser_profile_dir() == paths.DATA_DIR / "browser-profile"
    assert paths.browser_profile_dir().is_relative_to(paths.DATA_DIR)
    # 老落点（%TEMP% 下 mkdtemp(prefix="lzh_chrome_")）的痕迹一个都不许留
    assert not directory.name.startswith("lzh_chrome_")
    assert wbs.profile_dir_for("tab-1") == directory


def test_a2_slot_name_cannot_escape_software_dir(profile_root):
    """.a 补：槽位名会被清洗，../ 之类带不出软件目录。"""
    directory = wbs.ensure_profile_dir("../../evil slot")
    assert directory.parent == paths.browser_profile_dir()
    assert ".." not in directory.name and " " not in directory.name


# ---------------------------------------------------------------- b 标记
def test_b_do_not_backup_marker(profile_root):
    """b. 目录内有 DO-NOT-BACKUP.txt，且内容说清「内含登录信息，备份/打包请排除」。"""
    directory = wbs.ensure_profile_dir("default")
    marker = directory / wbs.DO_NOT_BACKUP_NAME

    assert marker.is_file()
    text = marker.read_text(encoding="utf-8")
    assert "禁止备份" in text and "禁止打包" in text
    assert "登录" in text and "Cookie" in text
    assert "backend/data/browser-profile/**" in text  # 给备份脚本照抄的那一行

    # 幂等：内容被改坏会被重新写回，不会被一次误编辑废掉
    marker.write_text("被改坏了", encoding="utf-8")
    wbs.ensure_profile_dir("default")
    assert marker.read_text(encoding="utf-8") == wbs.DO_NOT_BACKUP_TEXT


# ---------------------------------------------------------------- c 排除清单
def test_c_backup_exclusion_manifest(profile_root):
    """c. 排除清单静态断言：备份脚本与 .gitignore 里真有 browser-profile 的排除。"""
    backup_src = (REPO_ROOT / "backup_data.py").read_text(encoding="utf-8")
    assert "browser-profile" in backup_src
    assert "EXCLUDE_DIRS" in backup_src and "is_excluded" in backup_src
    assert backup_src.count("is_excluded(") >= 3, "两处拷贝循环 + 定义，都必须真挡"

    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "backend/data/browser-profile/" in gitignore

    doc = REPO_ROOT / "docs" / "audit" / "t192-browser-data-locality.md"
    assert doc.is_file(), "排除清单必须落成文件，供打包时照抄"
    doc_text = doc.read_text(encoding="utf-8")
    assert "backend/data/browser-profile/**" in doc_text
    # 现在根本没有打包配置 -> 必须明写「交付前必须补这条排除」
    assert "交付前必须补" in doc_text

    # 真跳过：把节点目录当参数喂给备份脚本自己的判定
    sys.path.insert(0, str(REPO_ROOT))
    try:
        import backup_data  # noqa: PLC0415 —— 顶层脚本，只在断言里用到
    finally:
        sys.path.pop(0)
    assert backup_data.is_excluded(backup_data.DATA / "browser-profile")
    assert backup_data.is_excluded(backup_data.DATA / "browser-profile" / "default" / "Cookies")
    assert "backend/data/browser-profile/**" in backup_data.EXCLUDE_RELATIVE
    # 反向：正常数据不能被误排除
    assert not backup_data.is_excluded(backup_data.DATA / "novels" / "a.txt")


# ---------------------------------------------------------------- d 一键清除
def test_d_clear_removes_every_slot_and_reports_real_numbers(profile_root):
    """d. 造 3 个槽位 ⇒ 清后 0 个，返回的处数与释放字节数与实际一致。"""
    for name in ("default", "slot-a", "slot-b"):
        _make_slot(profile_root, name, size=1024)

    before = wbs.browser_data_stats()
    assert before["sessions"] == 3
    real_bytes = sum(
        f.stat().st_size for f in profile_root.rglob("*") if f.is_file()
    )

    result = wbs.clear_profile_dirs()

    assert result["ok"] is True and result["failed"] == []
    assert result["cleared"] == 3 == before["sessions"]
    assert result["freed_bytes"] == real_bytes == before["bytes"]
    assert result["freed_mb"] == round(real_bytes / 1048576, 2)
    assert wbs.profile_slot_dirs() == []
    assert wbs.browser_data_stats() == {"sessions": 0, "bytes": 0, "mb": 0.0}


@pytest.mark.asyncio
async def test_d2_service_clear_kills_browser_then_wipes(profile_root):
    """d. 服务层一键清除：先收内核，再删干净，返回真实数字。"""
    for name in ("default", "slot-a", "slot-b"):
        _make_slot(profile_root, name, size=2048)
    svc = wbs.WebBrowserService()
    expected_bytes = sum(f.stat().st_size for f in profile_root.rglob("*") if f.is_file())
    order: list[str] = []
    killed: list[str] = []

    class _FakeProc:
        pid = 4321

        def poll(self):
            return None

    svc._chrome_proc = _FakeProc()  # 模拟「内核还开着」
    real_kill = wbs._kill_proc

    def _spy_kill(proc):
        killed.append("kill")
        order.append("kill")
        return real_kill(type("P", (), {"pid": 0, "poll": lambda s: 0, "terminate": lambda s: None})())

    monkey_def_kill = _spy_kill
    mp = pytest.MonkeyPatch()
    mp.setattr(wbs, "_kill_proc", monkey_def_kill)
    try:
        result = await svc.clear_browser_data()
    finally:
        mp.undo()

    assert killed and order[0] == "kill", "必须先结束我们起的浏览器进程再删目录"
    assert result["killed_browser"] is True
    assert result["cleared"] == 3 and result["ok"] is True
    assert result["freed_bytes"] == expected_bytes
    assert wbs.profile_slot_dirs() == []
    assert svc._chrome_proc is None


# ---------------------------------------------------------------- e 被占用
@pytest.mark.asyncio
async def test_e_locked_dir_reports_neutral_failure(profile_root, monkeypatch):
    """e. 目录仍被占用 ⇒ 先杀我们的进程，再返回中性失败（不崩、不假成功）。"""
    _make_slot(profile_root, "default")
    _make_slot(profile_root, "stuck")
    svc = wbs.WebBrowserService()
    calls: list[str] = []

    monkeypatch.setattr(wbs, "_kill_proc", lambda proc: calls.append("kill-proc"))
    monkeypatch.setattr(
        wbs, "_remove_tree", lambda path: calls.append(f"rmtree:{path.name}") or False
    )
    svc._chrome_proc = type("P", (), {"pid": 1, "poll": lambda s: None})()

    result = await svc.clear_browser_data()  # 不允许抛

    assert calls[0] == "kill-proc", "杀进程必须排在删目录之前"
    assert result["ok"] is False
    assert result["cleared"] == 0 and result["freed_bytes"] == 0
    assert {f["name"] for f in result["failed"]} == {"default", "stuck"}
    assert all(f["mb"] >= 0 for f in result["failed"])
    # 中性失败：目录还在，没有任何东西被假装清掉
    assert len(wbs.profile_slot_dirs()) == 2


# ---------------------------------------------------------------- f 关闭即清除
@pytest.mark.asyncio
async def test_f_clear_on_close_toggle(profile_root, monkeypatch):
    """f. 开关开 ⇒ 关闭后为空；开关关 ⇒ 保留（登录状态不丢）。"""
    svc = wbs.WebBrowserService()
    wbs.ensure_profile_dir("default")
    assert len(wbs.profile_slot_dirs()) == 1

    async def _off(key):
        return "0"

    monkeypatch.setattr(svc, "_read_setting", _off)
    await svc.shutdown()
    assert len(wbs.profile_slot_dirs()) == 1, "默认关：关闭软件必须保留登录状态"

    async def _on(key):
        return "1"

    monkeypatch.setattr(svc, "_read_setting", _on)
    await svc.shutdown()
    assert wbs.profile_slot_dirs() == [], "开关开着时关闭即清除"


@pytest.mark.asyncio
async def test_f2_clear_on_close_defaults_to_off(profile_root):
    """f. 没配置过 = 关（默认不清，登录状态不丢）。"""
    svc = wbs.WebBrowserService()
    assert await svc.clear_on_close_enabled() is False


# ---------------------------------------------------------------- g 僵尸回收
def test_g_zombie_profiles_reclaimed_on_startup(profile_root, caplog):
    """g. 30 天前的槽位在启动时被回收，且日志里有记录。"""
    zombie = _make_slot(profile_root, "zombie-slot")
    fresh = wbs.ensure_profile_dir("default")
    old_stamp = time.time() - 31 * 86400
    for target in (zombie / "Cookies", zombie / wbs.DO_NOT_BACKUP_NAME, zombie):
        os.utime(target, (old_stamp, old_stamp))

    with caplog.at_level(logging.INFO, logger=wbs.__name__):
        svc = wbs.WebBrowserService()  # 单例 = 启动；__init__ 里做回收

    assert not zombie.exists(), "超过 N 天未用的槽位必须被回收"
    assert fresh.exists(), "当前槽位永远不回收"
    assert svc.startup_sweep["removed"] == ["zombie-slot"]
    assert svc.startup_sweep["freed_bytes"] > 0
    assert "回收僵尸浏览数据目录" in caplog.text
    assert "zombie-slot" in caplog.text


# ---------------------------------------------------------------- h 内核收尸 + TMP 改道
def test_h_kill_proc_kills_whole_tree_on_windows(monkeypatch):
    """h. 收尸必须整棵树（只 terminate 父进程会留下握着句柄的子进程）。"""
    recorded: list[list[str]] = []
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(
        wbs.subprocess, "run", lambda argv, **kw: recorded.append(argv)
    )

    class _FakeProc:
        pid = 987654

        def poll(self):
            return None

        def terminate(self):
            raise AssertionError("taskkill /T 之后不该再 terminate")

        def wait(self, timeout=None):  # pragma: no cover - 兜底
            return 0

    wbs._kill_proc(_FakeProc())

    assert recorded and recorded[0][:4] == ["taskkill", "/T", "/F", "/PID"]
    assert recorded[0][4] == "987654"


def test_h2_child_tmp_is_redirected_into_software_dir(profile_root, monkeypatch):
    """h. 内核子进程的 TMP/TEMP 必须指向软件目录内（审计 C6 只能靠这三个变量）。"""
    tmp_dir = paths.DATA_DIR / "tmp"
    monkeypatch.setattr(paths, "TMP_DIR", tmp_dir)

    env = locality_module.child_env()

    for key in ("TMP", "TEMP", "TMPDIR"):
        assert Path(env[key]) == tmp_dir
    assert Path(env[key]).is_relative_to(paths.DATA_DIR)

    # 拉起内核的两条路都要把这个 env 传下去，否则只是"改了变量没人用"
    src = Path(wbs.__file__).read_text(encoding="utf-8")
    assert "env=child_env" in src
    assert "env=child_env," in src.replace("env=child_env)", "env=child_env,")
    assert src.count("_locality.child_env()") >= 2
