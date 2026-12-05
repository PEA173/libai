"""
T-017b / T-017c 回归测试（全程离线，不联网、不下载模型）

覆盖两条实测暴露的真 bug：
1. 推荐模型的 download_url 是死链 —— 这里只校验「结构」：
   每条推荐都有非空直链、直链由「仓库 + 真实文件名」派生、分片命名符合
   -0000N-of-0000M 且序号连续、分片数 ≥ 2。真实可用性由 Range 0-1024 实测覆盖，
   不放进单测（避免 CI 依赖网络）。
2. 冷启动预热被误判成「端口被占用」—— 这里用桩把三态分支逐一钉死：
   端口无监听 / 端口有监听但接口未就绪且监听者就是本引擎（预热中）/
   监听者确认是别的程序（真冲突），以及「前几次超时、后一次成功」必须判成功。
"""

import asyncio
import os
import re
import time
from typing import Any, Dict, List

import pytest

import app.api.ollama as ollama_api
import app.core.ollama_manager as ollama_manager
from app.services.model_recommend_engine import (
    ANALYSIS_ZONE,
    LEARNING_ZONE,
    WRITING_ZONE,
    build_download_files,
    get_recommendations,
    modelscope_file_url,
    parse_shard,
)

SHARD_NAME_RE = re.compile(r"^(?P<stem>.+)-(?P<index>\d{5})-of-(?P<total>\d{5})\.gguf$", re.IGNORECASE)

ZONE_KEYS = ("writing_zone", "analysis_zone", "learning_zone")


def _all_zone_entries() -> List[Dict[str, Any]]:
    return [*WRITING_ZONE, *ANALYSIS_ZONE, *LEARNING_ZONE]


def _default_recommendations() -> List[Dict[str, Any]]:
    """默认显存档（6GB）下页面看到的推荐列表——实测那次 404 的就是这 8 条。"""
    rec = get_recommendations(vram_gb=6.0)
    return [entry for key in ZONE_KEYS for entry in rec[key]]


# ============================================================
# bug 1：推荐直链结构自检（离线）
# ============================================================

def test_every_recommendation_has_non_empty_download_url():
    for entry in _all_zone_entries():
        assert entry["download_url"], f"{entry['name']} 没有下载直链"
        assert entry["repo_path"], f"{entry['name']} 没有 repo_path"
        assert entry["files"], f"{entry['name']} 没有下载文件清单"


def test_download_url_is_derived_from_repo_and_filename():
    """直链只能由「仓库 + 真实文件名」派生：手写过一次就是 404 的根源。"""
    for entry in _all_zone_entries():
        for item in entry["files"]:
            assert item["filename"], f"{entry['name']} 文件名为空"
            expected = modelscope_file_url(entry["repo_path"], item["filename"])
            assert item["download_url"] == expected
            assert entry["repo_path"] in item["download_url"]
            assert item["filename"] in item["download_url"]


def test_shard_structure_is_explicit():
    """分片模型：分片数 ≥ 2、命名符合 -0000N-of-0000M、序号 1..N 连续、同一 stem。"""
    sharded = 0
    for entry in _all_zone_entries():
        files = entry["files"]
        if len(files) == 1:
            assert parse_shard(files[0]["filename"]) is None, (
                f"{entry['name']} 单文件却按分片命名：{files[0]['filename']}"
            )
            assert entry["is_sharded"] is False
            assert entry["shard_count"] == 1
            continue

        sharded += 1
        assert entry["is_sharded"] is True, f"{entry['name']} 多文件却是 is_sharded=False"
        assert len(files) >= 2
        assert entry["shard_count"] == len(files)

        stems = set()
        for position, item in enumerate(files, start=1):
            match = SHARD_NAME_RE.match(item["filename"])
            assert match, f"{entry['name']} 分片命名不符合 -0000N-of-0000M：{item['filename']}"
            assert int(match.group("index")) == position, (
                f"{entry['name']} 分片序号不连续：{item['filename']}"
            )
            assert int(match.group("total")) == len(files), (
                f"{entry['name']} 分片总数与实际条数不符：{item['filename']}"
            )
            assert item["shard_index"] == position
            assert item["shard_count"] == len(files)
            stems.add(match.group("stem").lower())
        assert len(stems) == 1, f"{entry['name']} 分片 stem 不一致：{sorted(stems)}"

    # 2025/2026 新一代推荐模型多为单文件发布；同时显式校验分片构建器对多片文件的排序与序号识别
    sample_sharded = build_download_files(
        "qwen/Qwen2.5-7B-Instruct-GGUF",
        [
            "qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf",
            "qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf",
        ],
    )
    assert len(sample_sharded) == 2
    assert [f["shard_index"] for f in sample_sharded] == [1, 2]


def test_default_recommendation_list_is_complete():
    """页面默认档位必须拿到至少 8 条，且每条都带可用结构的直链。"""
    items = _default_recommendations()
    assert len(items) >= 8, f"默认档位推荐条数变少了：{len(items)}"
    for entry in items:
        assert entry["download_url"]
        assert entry["files"]
        for item in entry["files"]:
            assert item["download_url"].startswith("https://modelscope.cn/api/v1/models/")


def test_engine_recommendations_vary_by_gpu_tier_and_rank_best_fit_first():
    """不同显存档位必须给出差异化且最适配优先的推荐，覆盖 6GB / 16GB / 24GB。"""
    rec_6g = ollama_api._engine_recommendations(total_vram_gb=6.0, free_vram_gb=3.6)
    rec_16g = ollama_api._engine_recommendations(total_vram_gb=16.0, free_vram_gb=13.5)
    rec_24g = ollama_api._engine_recommendations(total_vram_gb=24.0, free_vram_gb=21.0)

    assert rec_6g and rec_16g and rec_24g
    # 6GB (3.6GB free) 首推应为最新发布的 4B 档（Qwen3.5-4B），且过滤掉 0.5B/1B
    assert rec_6g[0]["size_gb"] >= 2.0
    assert rec_6g[0]["release_date"] >= "2025-05"
    assert all(it["size_gb"] >= 1.0 for it in rec_6g)
    # 16GB (13.5GB free) 首推应为最新发布模型，且过滤掉 <2.5GB 的小模型
    assert rec_16g[0]["release_date"] >= "2026-01"
    assert all(it["size_gb"] >= 2.5 for it in rec_16g)
    # 24GB (21.0GB free) 应包含 27B/32B 旗舰且排在前列
    assert any("27B" in it["name"] or "32B" in it["name"] for it in rec_24g[:4])
    assert rec_6g[0]["name"] != rec_16g[0]["name"]


def test_qwen_repo_filenames_are_lowercase():
    """modelscope 的 qwen/Qwen2.5-* 仓库文件名全小写，写成 Qwen2.5-...-Q4_K_M.gguf 必 404。"""
    for entry in _all_zone_entries():
        if not entry["repo_path"].lower().startswith("qwen/qwen2.5"):
            continue
        for item in entry["files"]:
            assert item["filename"] == item["filename"].lower(), (
                f"{entry['name']} 的 qwen 文件名大小写不对：{item['filename']}"
            )


def test_build_download_files_rejects_broken_shard_lists():
    with pytest.raises(ValueError):
        build_download_files("a/b", [])
    with pytest.raises(ValueError):
        # 分片缺一片
        build_download_files("a/b", ["x-00001-of-00003.gguf", "x-00002-of-00003.gguf"])
    with pytest.raises(ValueError):
        # 分片与单文件混用
        build_download_files("a/b", ["x.gguf", "x-00001-of-00002.gguf"])
    with pytest.raises(ValueError):
        # 序号不连续
        build_download_files("a/b", ["x-00002-of-00002.gguf", "x-00003-of-00002.gguf"])


def test_build_download_files_orders_shards():
    files = build_download_files("a/b", ["y-00002-of-00002.gguf", "y-00001-of-00002.gguf"])
    assert [item["filename"] for item in files] == ["y-00001-of-00002.gguf", "y-00002-of-00002.gguf"]
    assert [item["shard_index"] for item in files] == [1, 2]


# ============================================================
# bug 2：三态探测（端口无监听 / 预热中 / 真冲突）
# ============================================================

def test_classify_engine_state_three_way():
    assert ollama_api._classify_engine_state(False, False, None) == ollama_api.ENGINE_STATE_NOT_LISTENING
    assert ollama_api._classify_engine_state(True, True, None) == ollama_api.ENGINE_STATE_READY
    # 端口有监听、接口没就绪、监听者就是本引擎 → 预热中（修复前这里被误报成「端口被占用」）
    assert ollama_api._classify_engine_state(True, False, True) == ollama_api.ENGINE_STATE_WARMING_UP
    # 监听者确认是别的程序 → 真冲突
    assert ollama_api._classify_engine_state(True, False, False) == ollama_api.ENGINE_STATE_CONFLICT
    # 身份确认不了 → 按预热中处理并继续重试，不冤枉别人
    assert ollama_api._classify_engine_state(True, False, None) == ollama_api.ENGINE_STATE_WARMING_UP


def test_listener_identity_detects_engine_process():
    assert ollama_api._listener_identity("ollama", 100, "ollama.exe") is True
    assert ollama_api._listener_identity("ollama", 100, "chrome.exe") is False
    assert ollama_api._listener_identity("ollama", 100, "") is None
    assert ollama_api._listener_identity("llama_server", 7, "llama-server.exe") is True
    assert ollama_api._listener_identity("ollama", None, "", confirmed_engine=True) is True


async def test_probe_json_retry_survives_cold_start(monkeypatch):
    """前两次超时、第三次就绪：重试预算内必须判成功，而不是一次 2s 超时就判死。"""
    calls = {"n": 0}

    async def fake_probe(url: str, timeout_s: float = 2.0):
        calls["n"] += 1
        if calls["n"] >= 3:
            return True, {"models": []}
        return False, None

    monkeypatch.setattr(ollama_api, "_probe_json", fake_probe)
    ok, payload, attempts = await ollama_api._probe_json_retry(
        "http://127.0.0.1:11434/api/tags", budget_s=2.0, try_timeout_s=0.05, interval_s=0.01
    )
    assert ok is True
    assert attempts == 3
    assert payload == {"models": []}


async def test_probe_json_retry_is_bounded(monkeypatch):
    """一直失败：尝试次数有界，总耗时不越过预算。"""

    async def fake_probe(url: str, timeout_s: float = 2.0):
        await asyncio.sleep(0.02)
        return False, None

    monkeypatch.setattr(ollama_api, "_probe_json", fake_probe)
    started = time.monotonic()
    ok, payload, attempts = await ollama_api._probe_json_retry(
        "http://127.0.0.1:11434/api/tags", budget_s=0.2, try_timeout_s=0.02, interval_s=0.02
    )
    elapsed = time.monotonic() - started
    assert ok is False and payload is None
    assert attempts >= 2, "重试必须真的发生"
    assert elapsed <= 0.6, f"总预算被突破：{elapsed:.2f}s"


class _FakeOllamaManager:
    """桩：只提供 _probe_ollama 读取的字段，不碰真实进程。"""

    def __init__(self, binary_path: str):
        self.base_url = "http://127.0.0.1:11434"
        self.host = "127.0.0.1"
        self.port = 11434
        self.binary_path = binary_path
        self.models_dir = ""
        self.pid_file_path = ""
        self.process = None


async def _run_probe_ollama(monkeypatch, process_name: str, version_responds: bool, port_open: bool = True):
    binary_path = os.path.abspath(__file__)  # 存在的文件 → binary_present=True，避免干扰文案
    monkeypatch.setattr(ollama_manager, "get_manager", lambda: _FakeOllamaManager(binary_path))
    monkeypatch.setattr(ollama_manager, "is_port_open", lambda host, port: port_open)
    monkeypatch.setattr(ollama_manager, "is_pid_running_as_ollama", lambda pid: False)

    async def fake_retry(url: str, budget_s: float = 8.0, try_timeout_s: float = 2.0, interval_s: float = 0.4):
        return False, None, 4

    async def fake_probe(url: str, timeout_s: float = 2.0):
        if "version" in url:
            return (True, {"version": "0.0.0"}) if version_responds else (False, None)
        return False, None

    monkeypatch.setattr(ollama_api, "_probe_json_retry", fake_retry)
    monkeypatch.setattr(ollama_api, "_probe_json", fake_probe)
    monkeypatch.setattr(ollama_api, "_port_listener_pid", lambda port: 4242)
    monkeypatch.setattr(
        ollama_api, "_process_snapshot",
        lambda pid: {"process_name": process_name, "uptime_seconds": 3},
    )
    return await ollama_api._probe_ollama()


async def test_probe_ollama_warms_up_instead_of_conflict(monkeypatch):
    """bug 2 的复现点：端口通、/api/tags 四次全超时，但监听者就是 ollama → 预热中，不许报冲突。"""
    result = await _run_probe_ollama(monkeypatch, process_name="ollama.exe", version_responds=False)
    assert result["port_open"] is True
    assert result["running"] is False
    assert result["engine_state"] == ollama_api.ENGINE_STATE_WARMING_UP
    assert result["probe_attempts"] == 4
    assert result["error"] is None, "预热中不能给出「端口被占用」错误"


async def test_probe_ollama_flags_real_conflict(monkeypatch):
    """真冲突：监听者是别的程序（chrome.exe）且 /api/version 也不响应 → 报冲突并给出占用者。"""
    result = await _run_probe_ollama(monkeypatch, process_name="chrome.exe", version_responds=False)
    assert result["engine_state"] == ollama_api.ENGINE_STATE_CONFLICT
    assert result["error"] and "chrome.exe" in result["error"]
    assert "已被其他程序占用" in result["error"]


async def test_probe_ollama_version_response_proves_identity(monkeypatch):
    """/api/version 能答就说明监听者是 ollama：即使进程名读不到，也算预热中。"""
    result = await _run_probe_ollama(monkeypatch, process_name="", version_responds=True)
    assert result["engine_state"] == ollama_api.ENGINE_STATE_WARMING_UP
    assert result["listener_is_engine"] is True
    assert result["error"] is None


async def test_probe_ollama_not_listening_is_not_conflict(monkeypatch):
    """端口无监听 → 未启动（不是冲突），且不该白等 HTTP 预算。"""
    result = await _run_probe_ollama(
        monkeypatch, process_name="", version_responds=False, port_open=False
    )
    assert result["port_open"] is False
    assert result["engine_state"] == ollama_api.ENGINE_STATE_NOT_LISTENING
    assert result["probe_attempts"] == 0
    assert result["error"] is None


async def test_probe_llama_server_warms_up(monkeypatch):
    """llama-server 同一条判据：进程是 llama-server 但 /v1/models 未就绪 → 预热中。"""
    monkeypatch.setattr(ollama_manager, "is_port_open", lambda host, port: True)

    async def fake_retry(url: str, budget_s: float = 8.0, try_timeout_s: float = 2.0, interval_s: float = 0.4):
        return False, None, 3

    monkeypatch.setattr(ollama_api, "_probe_json_retry", fake_retry)
    monkeypatch.setattr(ollama_api, "_port_listener_pid", lambda port: 8888)
    monkeypatch.setattr(
        ollama_api, "_process_snapshot",
        lambda pid: {"process_name": "llama-server.exe", "uptime_seconds": 1},
    )
    result = await ollama_api._probe_llama_server({"baseUrl": "http://127.0.0.1:8080", "host": "127.0.0.1", "port": 8080})
    assert result["engine_state"] == ollama_api.ENGINE_STATE_WARMING_UP
    assert result["error"] is None
