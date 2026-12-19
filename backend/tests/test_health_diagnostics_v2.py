import asyncio
from unittest.mock import patch

from app.services import health_diagnostics_v2 as hv2


def test_run_probe_marks_exception_and_timeout_as_incomplete():
    async def boom():
        raise RuntimeError("boom")

    async def slow():
        await asyncio.sleep(2.0)
        return "ok", "ok", []

    rec_err, issues_err = asyncio.run(hv2._run_probe("t_err", "测试异常", "L0", boom, 1.0))
    assert rec_err["status"] == "incomplete"
    assert len(issues_err) == 1 and issues_err[0]["level"] == "incomplete"

    rec_to, issues_to = asyncio.run(hv2._run_probe("t_to", "测试超时", "L0", slow, 0.05))
    assert rec_to["status"] == "incomplete"
    assert len(issues_to) == 1 and issues_to[0]["level"] == "incomplete"


def test_dangling_default_model_and_empty_provider_detected():
    fake_cfg = {
        "defaultModelId": "deleted-model-id",
        "featureModelMapping": {"cover": "ghost-cover-model"},
        "models": [{"id": "m1", "name": "Good", "provider": "agnes", "providerId": "agnes", "enabled": True}],
        "providers": [
            {"id": "agnes", "name": "Agnes", "apiKeys": [{"key": "enc:xxx"}]},
            {"id": "DeepSeek", "name": "DeepSeek", "apiKeys": []},
            {"id": "deepseek", "name": "DeepSeek", "apiKeys": []},
        ],
    }
    with patch("app.core.llm_helper.load_model_config", return_value=fake_cfg):
        st1, _, issues1 = asyncio.run(hv2._check_model_default_and_mapping())
        assert st1 == "error"
        ids1 = {i["id"] for i in issues1}
        assert "default_model_dangling" in ids1
        assert "feature_mapping_dangling" in ids1

        st2, _, issues2 = asyncio.run(hv2._check_provider_ledger_consistency())
        assert st2 == "warning"
        ids2 = {i["id"] for i in issues2}
        assert "provider_duplicate_case_id" in ids2
        assert "provider_empty_shells" in ids2


def test_fast_mode_returns_four_state_summary():
    res = asyncio.run(hv2.run_health_diagnostics_v2(mode="fast"))
    assert res["success"] is True
    assert res["mode"] == "fast"
    assert set(res["summary"].keys()) == {"ok", "warning", "error", "incomplete"}
    # 13 + 打包漏带批3 新增「产品合同与配置完整性」L0 探针 = 14
    assert len(res["checks"]) == 14
    assert any(c["id"] == "contracts_and_config" for c in res["checks"])
    assert all(c["layer"] == "L0" for c in res["checks"])


def test_startup_routes_canary_degraded_and_stuck():
    with patch("app.core.startup_state.snapshot", return_value={"phase": "degraded", "routes_ready": False, "elapsed_seconds": 12.0}):
        status, _, issues = asyncio.run(hv2._check_startup_routes_canary())
        assert status == "error"
        assert len(issues) == 1 and issues[0]["id"] == "startup_routes_degraded"
        assert issues[0]["level"] == "error"

    with patch("app.core.startup_state.snapshot", return_value={"phase": "warming", "routes_ready": False, "elapsed_seconds": 75.0}):
        status2, _, issues2 = asyncio.run(hv2._check_startup_routes_canary())
        assert status2 == "error"
        assert len(issues2) == 1 and issues2[0]["id"] == "startup_routes_stuck"
        assert issues2[0]["level"] == "error"


def test_secondary_databases_corrupt_returns_warning(tmp_path):
    bad_db = tmp_path / "novel_assistant.db"
    bad_db.write_bytes(b"not-a-valid-sqlite-database")
    with patch("app.core.paths.DATA_DIR", tmp_path):
        status, _, issues = asyncio.run(hv2._check_secondary_databases())
        assert status == "warning"
        assert len(issues) == 1 and issues[0]["id"] == "secondary_db_corrupt"
        assert issues[0]["level"] == "warning"


def test_embedded_ollama_missing_respects_local_model_config():
    with patch("pathlib.Path.is_file", return_value=False):
        with patch("app.core.llm_helper.load_model_config", return_value={"models": [{"id": "ds", "provider": "deepseek", "enabled": True}]}):
            st_cloud, _, issues_cloud = asyncio.run(hv2._check_embedded_ollama_binary())
            assert st_cloud == "ok" and issues_cloud == []

        with patch("app.core.llm_helper.load_model_config", return_value={"models": [{"id": "qwen", "provider": "ollama", "enabled": True}]}):
            st_local, _, issues_local = asyncio.run(hv2._check_embedded_ollama_binary())
            assert st_local == "error"
            assert len(issues_local) == 1 and issues_local[0]["id"] == "embedded_ollama_missing"


def test_mcp_probe_reads_dataclass_server_status():
    from types import SimpleNamespace

    fake_servers = [
        SimpleNamespace(name="ok-srv", state="connected", last_error=""),
        SimpleNamespace(name="bad-srv", state="error", last_error="handshake timeout"),
    ]
    fake_mgr = SimpleNamespace(list_servers=lambda: fake_servers)
    with patch("app.core.mcp_manager.mcp_manager", fake_mgr):
        status, summary, issues = asyncio.run(hv2._check_mcp_and_plugins())
        assert status == "warning"
        assert "bad-srv" in summary
        assert len(issues) == 1 and issues[0]["id"] == "mcp_servers_error"
        assert "handshake timeout" in issues[0]["evidence"]
