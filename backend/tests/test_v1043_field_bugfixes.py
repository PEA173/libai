"""v1.0.43 实机测试反馈 3 项后端问题回归测试。"""

from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.ollama import router as ollama_router
from app.core.dsh_bridge import _compute_final_delta
from app.services.answer_quality.enforcement import EnforcementResult, merge_guard_result


def test_compute_final_delta_avoids_duplicate_full_text_on_prefix_match():
    prefix = "### 故事构思与大纲\n\n李默的工作室在老城区的地下室。他正在制造"
    full = prefix + "新的痛苦，直到天亮。（全文完）"
    assert _compute_final_delta(prefix, full, "正在制造") == "新的痛苦，直到天亮。（全文完）"


def test_compute_final_delta_returns_empty_when_already_emitted():
    full = "### 故事构思与大纲\n\n完整的短篇故事正文内容已经全部输出完毕。"
    assert _compute_final_delta(full, full, full) == ""
    assert _compute_final_delta(full + "结尾补充", full, "结尾补充") == ""
    assert _compute_final_delta("前缀" + full, full, "尾") == ""


def test_compute_final_delta_handles_empty_joined_and_minor_divergence():
    full = "### 要点梳理\n\n第一段正文内容非常完整而且很长，用于验证无流式分片场景。"
    assert _compute_final_delta("", full, "") == full

    joined = "### 要点梳理\n\n第一段正文内容非常完整而且很长，末尾少了句号"
    final_diff = "### 要点梳理\n\n第一段正文内容非常完整而且很长，末尾补齐了句号与结局。"
    delta = _compute_final_delta(joined, final_diff, "少了句号")
    assert not delta.startswith("### 要点梳理")
    assert delta == "补齐了句号与结局。"


def test_merge_guard_result_hides_internal_module_name():
    base = EnforcementResult(
        decision="PASS",
        allow_commit=True,
        commit_action="commit",
        disclaimer="",
        block_reason="",
        blocker_count=0,
        major_count=0,
        minor_count=0,
        severe=False,
        issues=[],
        gate_decision="PASS",
    )
    out = merge_guard_result(
        base,
        {
            "available": True,
            "status": "fail",
            "guards_run": 5,
            "findings": [{"message": "单章破折号偏多"}],
        },
    )
    assert "ProseForge" not in out.disclaimer
    assert "[质量提醒]" not in out.disclaimer
    assert "单章破折号偏多" not in out.disclaimer
    assert "提示" in out.disclaimer


def test_ollama_test_endpoint_accepts_model_name_without_gguf_path():
    app = FastAPI()
    app.include_router(ollama_router, prefix="/api")
    client = TestClient(app)

    fake_mgr = MagicMock()
    fake_mgr.start_service = AsyncMock(return_value=True)

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)
    fake_client.post = AsyncMock(return_value=fake_resp)

    with (
        patch("app.core.ollama_manager.get_manager", return_value=fake_mgr),
        patch("app.api.ollama.httpx.AsyncClient", return_value=fake_client),
    ):
        resp = client.post("/api/ollama/test", json={"model_name": "qwen3.5:9b"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert body["code"] == 0

        # 空参数返回 400 业务错误而非 422 gguf_path 校验失败
        empty_resp = client.post("/api/ollama/test", json={})
        assert empty_resp.status_code == 200
        assert empty_resp.json()["success"] is False
        assert empty_resp.json()["code"] == 400

        # 上游 500 失败态
        fake_resp.status_code = 500
        err_resp = client.post("/api/ollama/test", json={"model_name": "qwen3.5:9b"})
        assert err_resp.status_code == 200
        assert err_resp.json()["success"] is False
        assert err_resp.json()["code"] == 500


def test_auto_web_wanted_does_not_misfire_on_writing_or_coding():
    from app.api.ai import _auto_web_wanted

    # 写作/编程/日常词不应误触发自动联网乱搜
    assert _auto_web_wanted("随便写一个两千字的现实题材短文，描写今天的服饰", False) is False
    assert _auto_web_wanted("给我写一个连接微信的mcp，能读取指定微信群聊的聊天记录", False) is False
    assert _auto_web_wanted("这个角色的资料来源是什么", True) is False

    # 显式联网、含 URL 或明确实时新闻查询应放行
    assert _auto_web_wanted("联网查一下 2026 年最新显卡天梯图", False) is True
    assert _auto_web_wanted("帮我读一下 https://example.com/news", False) is True
    assert _auto_web_wanted("今天最新新闻热搜有什么", False) is True


def test_creation_trend_titles_strictly_within_15_chars():
    from app.services.creation_trend_service import _clamp_title_15, _normalize_inspirations

    assert len(_clamp_title_15("《西方奇幻：开局把种族战争反过来用》")) <= 15
    assert _clamp_title_15("我把西幻职业存成了永久账户") == "我把西幻职业存成了永久账户"
    out = _normalize_inspirations(
        {
            "inspirations": [
                {
                    "title": "西方奇幻：开局把种族战争反过来用而且还特别长的标题",
                    "hook": "卖点",
                    "coreSetting": "设定",
                    "protagonist": "主角",
                    "goldenFinger": "机制",
                }
            ]
        },
        [],
    )
    assert len(out) == 1
    assert len(out[0]["title"]) <= 15


def test_fanqie_feed_sim_template_regex_has_no_raw_newline():
    from app.services.micro_plugin_workbench import STARTER_TEMPLATES

    tpl = next(t for t in STARTER_TEMPLATES if t["slug"] == "fanqie-feed-sim")
    html = tpl["html"]
    assert r"split(/\r?\n/)" in html


def test_text_retract_resets_delta_assembler_and_prevents_retry_duplication():
    from app.core.dsh.events import DshDeltaAssembler, _assemble_stream_event, parse_dsh_event

    asm = DshDeltaAssembler()
    answer_parts: list[str] = []
    step_start = 0

    # 1. 第 1 次尝试中途吐出旧分片
    for raw in (
        {"type": "status", "phase": "step_start", "step": 1},
        {"type": "text_delta", "text": "旧尝试前半句", "step": 1},
    ):
        for parsed in parse_dsh_event(raw):
            if parsed["type"] == "status" and parsed.get("phase") == "step_start":
                step_start = len(answer_parts)
            elif parsed["type"] == "content":
                ev = _assemble_stream_event(parsed, asm)
                if ev:
                    answer_parts.append(ev["content"])
    assert "".join(answer_parts) == "旧尝试前半句"

    # 2. 同一步内重试发出 text_retract，复位账本并回滚本步未提交正文
    for parsed in parse_dsh_event({"type": "text_retract", "step": 1}):
        assert parsed["type"] == "text_retract"
        _assemble_stream_event(parsed, asm)
        del answer_parts[step_start:]
    assert answer_parts == []

    # 3. 重试后吐出新分片 + 提交整段 text(streamed=True)，最终无任何重复
    for raw in (
        {"type": "text_delta", "text": "重试后的完整正文。", "step": 1},
        {"type": "text", "text": "重试后的完整正文。", "streamed": True},
    ):
        for parsed in parse_dsh_event(raw):
            ev = _assemble_stream_event(parsed, asm)
            if ev and ev["type"] == "content":
                answer_parts.append(ev["content"])
    assert "".join(answer_parts) == "重试后的完整正文。"


def test_p09_patch_script_check_passes():
    import subprocess
    import sys
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "scripts" / "release" / "patch_dsh_json_stream.py"
    res = subprocess.run([sys.executable, str(script), "--check"], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr + res.stdout
