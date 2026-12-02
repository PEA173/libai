"""T-316：视觉引擎只用软件目录内的模型（盘符映射，文件不搬家）。

背景：llama-server 的 mtmd 加载器读不动非 ASCII 路径的 --mmproj（read_at: open failed
… errno=2），T-282 / T-314 因此把 mmproj 复制到 F:\\t282 —— 违反 D-25「数据留在软件根目录
内」。现在启动前把软件根目录 subst 成空闲 ASCII 盘符，argv 里只出现 <L>:\\backend\\data\\…
的纯 ASCII 路径，文件一个都不动。

覆盖：
  a 启动执行 subst <L>: <root>，停止执行 subst <L>: /D
  b 传给 llama-server 的 -m / --mmproj 都是纯 ASCII 且前缀是映射盘符
  c subst 失败 ⇒ 回退原路径一次；两次都失败 ⇒ 中性文案 + 日志有真因
  d 主模型或 mmproj 缺失 ⇒ model_missing，零下载零复制（桩断言）
  e 残留映射复用（上次崩溃遗留）⇒ 不重复 subst 且能启动
  f -c 4096 --parallel 1 -t 3 在参数里
  g 真实启停一次（需 T316_REAL=1，会真起 8090）
  h import app.main → IMPORT_OK

大写字母约定：本文件的 SubstRecorder / SpawnRecorder 全是桩，除 g 外不碰真 subst / 真进程。
"""

from __future__ import annotations

import logging
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import app.services.vision_engine as ve

MODEL_ID = "qwen2.5-vl-3b-instruct"
GGUF_NAME = "Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf"
MMPROJ_NAME = "mmproj-Qwen2.5-VL-3B-Instruct-f16.gguf"


# ============================================================
# 桩
# ============================================================

class FakeProc:
    def __init__(self, pid: int):
        self.pid = pid
        self.terminated = False
        self.killed = False
        self.alive = True
        self.returncode = None

    def terminate(self):
        self.terminated = True
        self.alive = False
        self.returncode = 0

    def kill(self):
        self.killed = True
        self.alive = False
        self.returncode = -9

    async def wait(self):
        return self.returncode or 0


class SpawnRecorder:
    """假 spawn：记录 argv；前 fail_times 次抛错（模拟拉起失败）。"""

    def __init__(self, pids=(4001, 4002, 4003), fail_times: int = 0):
        self.calls = []
        self.procs = []
        self.attempts = 0
        self.fail_times = fail_times
        self._pids = list(pids)

    def __call__(self, argv):
        self.calls.append(list(argv))
        self.attempts += 1
        if self.attempts <= self.fail_times:
            raise OSError(2, "boost::filesystem::read_at: open failed (errno=2)")
        proc = FakeProc(self._pids[min(len(self.calls) - 1, len(self._pids) - 1)])
        self.procs.append(proc)
        return proc


class ProbeStub:
    def __init__(self, ready: bool = False):
        self.ready = ready
        self.calls = 0

    async def __call__(self):
        self.calls += 1
        return self.ready


def _is_delete(args) -> bool:
    return len(args) >= 2 and str(args[1]).upper() in ("/D", "-D")


class SubstRecorder:
    """假 subst：无参数返回 listing；<L>: <t> 建映射；<L> /D 删映射。"""

    def __init__(self, listing: str = "", create_rc: int = 0, delete_rc: int = 0):
        self.calls = []
        self.listing = listing
        self.create_rc = create_rc
        self.delete_rc = delete_rc

    def __call__(self, args):
        self.calls.append(list(args))
        if not args:
            return 0, self.listing
        if _is_delete(args):
            return self.delete_rc, "" if self.delete_rc == 0 else "The system cannot find the drive specified."
        if self.create_rc != 0:
            return self.create_rc, "Access is denied."
        return 0, ""

    @property
    def creates(self):
        return [c for c in self.calls if c and not _is_delete(c)]

    @property
    def deletes(self):
        return [c for c in self.calls if _is_delete(c)]


# ============================================================
# 夹具
# ============================================================

def _make_model_dir(root: Path, *, gguf: bool = True, mmproj: bool = True) -> Path:
    d = root / "models" / "vision" / MODEL_ID
    d.mkdir(parents=True, exist_ok=True)
    if gguf:
        (d / GGUF_NAME).write_bytes(b"gguf")
    if mmproj:
        (d / MMPROJ_NAME).write_bytes(b"mmproj")
    return d


def _make_manager(
    tmp_path: Path,
    *,
    root: Path | None = None,
    model_dir: Path | None = None,
    probe: ProbeStub | None = None,
    spawn: SpawnRecorder | None = None,
    subst: SubstRecorder | None = None,
    warmup_timeout_s: float = 5.0,
    mapping_ok: bool = True,
):
    root = Path(root) if root is not None else tmp_path
    binary = tmp_path / "bin" / "llama-server.exe"
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b"fake-exe")
    mgr = ve.VisionEngineManager(
        binary_path=str(binary),
        model_dir=str(model_dir if model_dir is not None else _make_model_dir(root)),
        root_dir=str(root),
        pid_file=str(tmp_path / "vision_engine.pid"),
        log_file=str(tmp_path / "logs" / "llama-server.log"),
        warmup_timeout_s=warmup_timeout_s,
        poll_interval_s=0.01,
        spawn=spawn or SpawnRecorder(),
        probe=probe or ProbeStub(ready=False),
        port_open=lambda host, port: False,
        subst_run=subst or SubstRecorder(),
        drive_probe=lambda letter: False,      # 所有盘符都空闲 ⇒ 稳定选 Z
    )
    # 桩 subst 不会真的建出盘符，所以「映射是否指向我们的模型」也由桩回答；
    # 真判定（os.path.samefile）由 g 的真实启停覆盖。
    mgr._mapping_matches = lambda letter, files: mapping_ok
    return mgr


def _model_args(argv) -> list:
    """取 -m 与 --mmproj 后面的两个路径。"""
    return [argv[argv.index("-m") + 1], argv[argv.index("--mmproj") + 1]]


def assert_model_args_ascii(argv, letter: str = "Z") -> None:
    for path in _model_args(argv):
        assert path.isascii(), f"模型路径含非 ASCII 字符: {path!r}"
        assert path.upper().startswith(letter.upper() + ":\\"), f"模型路径不在映射盘符上: {path!r}"


# ============================================================
# a. 启动 subst <L>: <root>，停止 subst <L>: /D
# ============================================================

async def test_a_start_maps_root_and_stop_unmaps(tmp_path):
    subst = SubstRecorder()
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, subst=subst, spawn=spawn)

    started = await mgr.start()

    assert started["state"] == ve.STATE_WARMING
    assert subst.creates == [["Z:", str(tmp_path)]], subst.calls
    assert started["drive"] == "Z:"
    assert Path(mgr.subst_file).read_text().strip() == "Z"

    await mgr.stop()

    assert subst.deletes == [["Z:", "/D"]], subst.calls
    assert not os.path.exists(mgr.subst_file)      # 记录也清掉
    assert mgr._drive is None


# ============================================================
# b. -m / --mmproj 都是纯 ASCII 且前缀是映射盘符
# ============================================================

async def test_b_model_args_are_pure_ascii_on_mapped_drive(tmp_path):
    root = tmp_path / "梨最好食"              # 故意让软件根目录本身含中文
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, root=root, spawn=spawn, subst=SubstRecorder())

    await mgr.start()

    argv = spawn.calls[0]
    gguf, mmproj = _model_args(argv)
    assert_model_args_ascii(argv)
    assert gguf.upper().startswith("Z:\\MODELS\\VISION\\"), gguf
    assert mmproj.upper().endswith(MMPROJ_NAME.upper()), mmproj
    # 文件没被搬走：还在软件根目录内
    assert os.path.isfile(str(root / "models" / "vision" / MODEL_ID / MMPROJ_NAME))
    assert not os.path.exists("F:\\t282")


async def test_b2_no_model_path_outside_software_root(tmp_path):
    """启动参数里的模型路径必须落在软件根目录内（映射盘符指回同一个根）。"""
    root = tmp_path / "梨最好食"
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, root=root, spawn=spawn, subst=SubstRecorder())

    await mgr.start()

    mapped_root = _model_args(spawn.calls[0])[0][:3]          # 形如 "Z:\"
    for path in _model_args(spawn.calls[0]):
        assert path.startswith(mapped_root)
        # 挂载点后面的相对段必须与真身相对软件根目录的路径完全一致（映射＝别名，不是副本）
        real = str(root / "models" / "vision" / MODEL_ID / os.path.basename(path))
        assert path[len(mapped_root):].upper() == os.path.relpath(real, str(root)).upper()
        assert os.path.isfile(real)                            # 真身在软件根目录内，仍在
    # 目录里依旧只有那两个文件：没有任何复制
    assert sorted(p.name for p in (root / "models" / "vision" / MODEL_ID).iterdir()) == sorted(
        [GGUF_NAME, MMPROJ_NAME]
    )
    assert mgr.root_dir == str(root)


# ============================================================
# c. subst 不可用 / 拉起失败
# ============================================================

async def test_c1_subst_failure_falls_back_to_original_path_once(tmp_path, caplog):
    subst = SubstRecorder(create_rc=1)
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, subst=subst, spawn=spawn)

    with caplog.at_level(logging.WARNING, logger="app.services.vision_engine"):
        started = await mgr.start()

    # 映射失败 ⇒ 回退原路径，只拉起一次
    assert started["state"] == ve.STATE_WARMING
    assert len(spawn.calls) == 1
    plain_gguf, plain_mmproj = ve.VisionEngineManager.model_files(mgr)
    argv = spawn.calls[0]
    assert _model_args(argv) == [plain_gguf, plain_mmproj]      # 原路径，没有盘符前缀
    assert "drive" not in started
    # 真因进日志（对外仍是中性文案）
    assert any("subst" in r.getMessage() and "映射失败" in r.getMessage() for r in caplog.records)


async def test_c2_both_attempts_fail_neutral_message_real_cause_in_log(tmp_path, caplog):
    subst = SubstRecorder()
    spawn = SpawnRecorder(fail_times=2)
    mgr = _make_manager(tmp_path, subst=subst, spawn=spawn)

    with caplog.at_level(logging.WARNING, logger="app.services.vision_engine"):
        started = await mgr.start()

    assert started["state"] == ve.STATE_FAILED
    assert started["error"] == ve.MSG_START_FAILED
    for leak in ("8090", "127.0.0.1", "llama", ".exe", "gguf", str(tmp_path), "errno"):
        assert leak not in started["error"]
    # 两次：先映射路径，再原路径
    assert len(spawn.calls) == 2
    mmproj_args = _model_args(spawn.calls[1])
    assert not mmproj_args[1].upper().startswith("Z:\\")          # 第二次是原路径
    # 真因进日志
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "拉起失败" in joined and "errno=2" in joined
    # 失败也要把映射收掉，不留残影
    assert subst.deletes == [["Z:", "/D"]]


async def test_c3_subst_failed_and_spawn_failed_is_neutral_with_reason(tmp_path, caplog):
    subst = SubstRecorder(create_rc=5)
    spawn = SpawnRecorder(fail_times=9)
    mgr = _make_manager(tmp_path, subst=subst, spawn=spawn)

    with caplog.at_level(logging.WARNING, logger="app.services.vision_engine"):
        started = await mgr.start()

    assert started["state"] == ve.STATE_FAILED
    assert started["error"] == ve.MSG_START_FAILED
    assert len(spawn.calls) == 1                     # 原路径只再试一次
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "映射失败" in joined and "Access is denied." in joined


# ============================================================
# d. 模型缺失 ⇒ model_missing，零下载零复制
# ============================================================

async def test_d_model_missing_no_spawn_no_subst_no_copy(tmp_path):
    empty = tmp_path / "empty_vision"
    empty.mkdir()
    subst = SubstRecorder()
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, model_dir=empty, subst=subst, spawn=spawn)

    started = await mgr.start()

    assert started["state"] == ve.STATE_MODEL_MISSING
    assert started["error"] == ve.MSG_MODEL_MISSING
    assert spawn.calls == []
    assert subst.calls == []                          # 连 subst 都不碰
    assert list(empty.iterdir()) == []                # 不下载、不复制
    assert not os.path.exists(mgr.subst_file)


async def test_d2_mmproj_missing_is_model_missing(tmp_path):
    root = tmp_path / "梨最好食"
    partial = _make_model_dir(root, gguf=True, mmproj=False)
    subst = SubstRecorder()
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, root=root, model_dir=partial, subst=subst, spawn=spawn)

    started = await mgr.start()

    assert started["state"] == ve.STATE_MODEL_MISSING
    assert spawn.calls == []
    assert subst.calls == []
    assert sorted(p.name for p in partial.iterdir()) == [GGUF_NAME]


# ============================================================
# e. 残留映射复用
# ============================================================

async def test_e_stale_mapping_is_reused_without_new_subst(tmp_path):
    subst = SubstRecorder(listing=f"Y:\\: => {tmp_path}\n")
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, subst=subst, spawn=spawn)
    Path(mgr.subst_file).write_text("Y")                       # 上次崩溃留下的记录
    mgr._mapping_matches = lambda letter, files: letter == "Y"  # 真机上由 samefile 判定

    started = await mgr.start()

    assert started["state"] == ve.STATE_WARMING
    assert subst.creates == []                                 # 不重复 subst
    assert all(c == [] for c in subst.calls)                   # 只读过列表
    assert spawn.calls and _model_args(spawn.calls[0])[0].upper().startswith("Y:\\")
    assert started["drive"] == "Y:"


async def test_e2_unrecorded_stale_mapping_is_adopted_and_released(tmp_path):
    """记录丢了但映射还在（手 kill 掉整个进程）⇒ 认领复用，停止时一并解除。"""
    subst = SubstRecorder(listing=f"W:\\: => {tmp_path}\n")
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, subst=subst, spawn=spawn)
    mgr._mapping_matches = lambda letter, files: letter == "W"

    await mgr.start()
    assert subst.creates == []
    assert Path(mgr.subst_file).read_text().strip() == "W"

    await mgr.stop()
    assert ["W:", "/D"] in subst.deletes


# ============================================================
# f. 实测参数
# ============================================================

async def test_f_measured_flags_present(tmp_path):
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, subst=SubstRecorder(), spawn=spawn)

    await mgr.start()

    argv = spawn.calls[0]
    assert argv[argv.index("-c") + 1] == "4096"
    assert argv[argv.index("--parallel") + 1] == "1"
    assert argv[argv.index("-t") + 1] == "3"
    assert "--mmproj" in argv and "-ngl" in argv


# ============================================================
# 反向验证：把 ASCII 路径改回中文路径 ⇒ b 必须红
# ============================================================

async def test_reverse_plain_chinese_path_breaks_ascii_check(tmp_path):
    """同一套断言，给到「没有映射、回退原路径」的 argv 时必须不通过。"""
    root = tmp_path / "梨最好食"
    spawn = SpawnRecorder()
    mgr = _make_manager(tmp_path, root=root, subst=SubstRecorder(create_rc=1), spawn=spawn)

    await mgr.start()                        # subst 失败 ⇒ 回退原路径（就是 T-316 要消灭的形态）

    argv = spawn.calls[0]
    with pytest.raises(AssertionError):
        assert_model_args_ascii(argv)         # b 的正向断言在这里必然红
    assert not all(p.isascii() for p in _model_args(argv))


# ============================================================
# h. import app.main
# ============================================================

def test_h_import_app_main_ok():
    import app.main

    assert app.main.app is not None
    print("IMPORT_OK")


# ============================================================
# g. 真实启停一次（需 T316_REAL=1；会真起 8090 上的 llama-server）
# ============================================================

def _health(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0


@pytest.mark.skipif(os.environ.get("T316_REAL") != "1", reason="需要 T316_REAL=1（真起 8090）")
def test_g_real_start_ready_health_then_stop():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api import ai as ai_module

    app = FastAPI()
    app.include_router(ai_module.router, prefix="/api")
    client = TestClient(app)

    t0 = time.monotonic()
    started = client.post("/api/ai/engines/vision/start").json()["data"]
    print("START:", started)

    deadline = time.monotonic() + 240
    data = started
    while time.monotonic() < deadline:
        data = client.get("/api/ai/engines/vision/status").json()["data"]
        if data["state"] in (ve.STATE_READY, ve.STATE_FAILED, ve.STATE_MODEL_MISSING):
            break
        time.sleep(3)
    ready_ms = int((time.monotonic() - t0) * 1000)
    print("STATUS:", data, "ready_ms=", ready_ms)

    assert data["state"] == ve.STATE_READY, data
    code = _health("http://127.0.0.1:8090/health")
    print("HEALTH:", code)
    assert code == 200

    mgr = ve.get_manager()
    rc, listing = ve.run_subst([])
    print("SUBST LIST while running:", repr(listing))
    print("DRIVE:", mgr._drive, "ROOT:", mgr.root_dir)
    gguf, mmproj = mgr.model_files()
    for real in (gguf, mmproj):
        mapped = mgr._mapped_path(real, mgr._drive)
        print("MAPPED:", mapped, "| ascii =", mapped.isascii())
        assert mapped.isascii()
        assert os.path.samefile(mapped, real)      # 同一个文件，不是副本
    assert listing.strip() != ""

    t1 = time.monotonic()
    stopped = client.post("/api/ai/engines/vision/stop").json()["data"]
    print("STOP:", stopped, "stop_ms=", int((time.monotonic() - t1) * 1000))
    assert stopped["state"] == ve.STATE_STOPPED

    assert _health("http://127.0.0.1:8090/health") == 0
    rc, out = ve.run_subst([])
    print("SUBST LIST after stop:", repr(out))
    assert out.strip() == ""
