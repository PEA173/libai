"""
Unit tests for terminal execution security boundaries and lifecycle management:
1. Default allow_terminal = False (fail-closed)
2. Strict workdir validation (no silent redirection outside boundaries)
3. Timeout handling terminating child processes (proc.kill() + await proc.wait())
4. Output truncation with head/tail preservation
"""

import asyncio
import json
import os
import sqlite3
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.creative_crud_tools import terminal_execute


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    """Ensure tests run isolated from production database and vaults."""
    fake_db = tmp_path / "test_app.db"
    fake_vaults = tmp_path / "test_vaults"
    fake_vaults.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATABASE_PATH", str(fake_db))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("E2E_ISOLATED", "1")
    with patch("app.core.paths.DATABASE_PATH", fake_db):
        yield fake_db


@pytest.mark.asyncio
async def test_terminal_disabled_by_default(isolated_env):
    """When allow_terminal is False or not explicitly enabled, command execution is rejected."""
    res = await terminal_execute("echo hello")
    assert res["success"] is False
    assert "禁用" in res["stderr"]
    assert res.get("blocked") is True


@pytest.mark.asyncio
async def test_terminal_strict_workdir_outside_project_rejected(isolated_env):
    """When workdir is outside the allowed project/data roots, it must fail closed and NOT silently redirect."""
    # Write allow_terminal = True to isolated database
    with sqlite3.connect(str(isolated_env)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('agent_security_policy', ?)",
            (json.dumps({"allow_terminal": True}),)
        )

    forbidden_dir = "C:\\Windows\\System32" if os.name == "nt" else "/etc"
    res = await terminal_execute("echo 1", workdir=forbidden_dir)
    assert res["success"] is False
    assert res.get("blocked") is True
    assert "超出允许的项目边界" in res.get("stderr", "")


@pytest.mark.asyncio
async def test_terminal_timeout_kills_and_reclaims_process(isolated_env):
    """When a command times out, proc.kill() and proc.wait() must be called to reclaim runaway processes."""
    with sqlite3.connect(str(isolated_env)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('agent_security_policy', ?)",
            (json.dumps({"allow_terminal": True}),)
        )

    stdout_reader = asyncio.StreamReader()
    stderr_reader = asyncio.StreamReader()
    mock_proc = MagicMock()
    mock_proc.pid = 99999
    mock_proc.kill = MagicMock()
    mock_proc.wait = AsyncMock(side_effect=asyncio.TimeoutError())
    mock_proc.stdout = stdout_reader
    mock_proc.stderr = stderr_reader

    with patch("asyncio.create_subprocess_shell", return_value=mock_proc):
        res = await terminal_execute("sleep 100", timeout=5)
        assert res["success"] is False
        assert res.get("timeout") is True
        assert res.get("side_effect_uncertain") is True
        mock_proc.kill.assert_called_once()


@pytest.mark.asyncio
async def test_terminal_output_truncation(isolated_env):
    """Very large command output must be safely truncated preserving head and tail."""
    with sqlite3.connect(str(isolated_env)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('agent_security_policy', ?)",
            (json.dumps({"allow_terminal": True}),)
        )

    huge_output = ("A" * 6000 + "\n" + "B" * 6000).encode("utf-8")
    stdout_reader = asyncio.StreamReader()
    stdout_reader.feed_data(huge_output)
    stdout_reader.feed_eof()
    stderr_reader = asyncio.StreamReader()
    stderr_reader.feed_eof()

    mock_proc = MagicMock()
    mock_proc.pid = 88888
    mock_proc.stdout = stdout_reader
    mock_proc.stderr = stderr_reader
    mock_proc.wait = AsyncMock(return_value=0)
    mock_proc.returncode = 0

    with patch("asyncio.create_subprocess_shell", return_value=mock_proc):
        res = await terminal_execute("echo huge")
        assert res["success"] is True
        assert res.get("truncated") is True
        assert len(res["stdout"]) <= 11000
        assert "A" in res["stdout"][:100]
        assert "B" in res["stdout"][-100:]


@pytest.mark.asyncio
async def test_terminal_realtime_streaming_incremental_output(isolated_env):
    """Verify that stdout and stderr chunks are delivered to on_chunk in real time while command is running."""
    import sys
    import time

    with sqlite3.connect(str(isolated_env)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES ('agent_security_policy', ?)",
            (json.dumps({"allow_terminal": True}),)
        )

    received_chunks = []
    chunk_times = []
    t_start = time.monotonic()

    async def _on_chunk(stream_name: str, chunk: str):
        received_chunks.append((stream_name, chunk))
        chunk_times.append(time.monotonic())

    # Run Python command producing chunk 1, sleeping 0.3s, then producing chunk 2
    py_cmd = (
        f'"{sys.executable}" -c "import sys, time; '
        'sys.stdout.write(\'CHUNK_1\\n\'); sys.stdout.flush(); '
        'time.sleep(0.3); '
        'sys.stdout.write(\'CHUNK_2\\n\'); sys.stdout.flush()"'
    )

    res = await terminal_execute(py_cmd, timeout=10, on_chunk=_on_chunk)
    assert res["success"] is True
    assert res["returncode"] == 0
    assert "CHUNK_1" in res["stdout"]
    assert "CHUNK_2" in res["stdout"]

    # Verify that at least 2 distinct chunks were received incrementally
    assert len(received_chunks) >= 2
    stdout_chunks = [c[1] for c in received_chunks if c[0] == "stdout"]
    assert any("CHUNK_1" in c for c in stdout_chunks)
    assert any("CHUNK_2" in c for c in stdout_chunks)

    # Prove temporal gap: chunk 1 arrived before chunk 2 with sleep duration between them
    assert chunk_times[-1] - chunk_times[0] >= 0.2

