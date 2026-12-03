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
    assert len(res["checks"]) == 8
    assert all(c["layer"] == "L0" for c in res["checks"])
