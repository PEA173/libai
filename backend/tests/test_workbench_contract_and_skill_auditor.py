"""验证底座热重载合同、JSONL 轮转审计日志与本地静态技能体检。"""
from __future__ import annotations

import json
from pathlib import Path

from app.core import workbench_contract as wc
from app.services.skill_auditor import audit_skills


def test_contract_default_and_hot_override(tmp_path, monkeypatch):
    monkeypatch.setenv("LIZUI_DATA_DIR", str(tmp_path))
    default_info = wc.load_assistant_contract()
    assert default_info["source"] == "default"
    assert "模式自适应路由" in default_info["content"]
    assert "首轮直达的清晰表达" in default_info["content"]

    override_file = tmp_path / "contracts" / "assistant_contract.md"
    override_file.parent.mkdir(parents=True, exist_ok=True)
    override_file.write_text("# 自定义合同\n规则 A", encoding="utf-8")

    over_info = wc.load_assistant_contract()
    assert over_info["source"] == "override"
    assert "自定义合同" in over_info["content"]


def test_jsonl_audit_append_and_rotation(tmp_path):
    log_file = tmp_path / "workbench_audit.jsonl"
    for i in range(15):
        wc.append_audit_event(
            "task.dispatch",
            actor="leader",
            scope="general",
            detail={"index": i, "payload": "x" * 120},
            log_path=log_file,
            max_bytes=512,
        )
    assert log_file.is_file()
    assert log_file.with_name("workbench_audit.jsonl.1").is_file()
    last_line = log_file.read_text(encoding="utf-8").strip().splitlines()[-1]
    parsed = json.loads(last_line)
    assert parsed["event"] == "task.dispatch"
    assert parsed["scope"] == "general"


def test_skill_auditor_detects_missing_meta_overlap_and_secrets(tmp_path):
    s1 = tmp_path / "alpha"
    s2 = tmp_path / "beta"
    s1.mkdir()
    s2.mkdir()
    (s1 / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: 用于竞品分析和大纲拆解\n---\n这里是 alpha 技能正文，包含完整的执行步骤与验收标准。\n",
        encoding="utf-8",
    )
    (s2 / "SKILL.md").write_text(
        "---\nname: beta\ndescription: 用于竞品分析和报告整理\n---\n这里是 beta 技能正文，引用 [缺失文件](missing.md) 且带有 "
        + "ghp_" + "1234567890abcdefghij123456\n",
        encoding="utf-8",
    )

    report = audit_skills([tmp_path])
    assert report["summary"]["total"] == 2
    assert report["summary"]["error"] == 1
    beta = next(item for item in report["skills"] if item["id"] == "beta")
    codes = {i["code"] for i in beta["issues"]}
    assert "broken_reference" in codes
    assert "secret_github_classic" in codes
    assert any(ov["keyword"] in ("竞品", "竞品分析", "分析") for ov in report["overlaps"])


def test_skill_auditor_real_repo_skills():
    report = audit_skills()
    assert isinstance(report["summary"]["total"], int)
    assert report["summary"]["total"] >= 1


def test_inject_workbench_contract_idempotent_and_leader_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("LIZUI_DATA_DIR", str(tmp_path))
    msgs = [{"role": "user", "content": "帮我整理一下计划"}]
    out_normal = wc.inject_workbench_contract(msgs, leader_mode=False, session_id="s1")
    assert out_normal[0]["role"] == "system"
    assert wc.CONTRACT_MARKER in out_normal[0]["content"]
    assert "红笔揪空话" in out_normal[0]["content"]
    assert wc.LEADER_CONTRACT_MARKER not in out_normal[0]["content"]

    # 幂等：重复注入不会叠两份基础合同；开启 leader_mode 时仅增量追加指挥契约并写审计日志
    out_leader = wc.inject_workbench_contract(out_normal, leader_mode=True, session_id="s1")
    assert out_leader[0]["content"].count(wc.CONTRACT_MARKER) == 1
    assert wc.LEADER_CONTRACT_MARKER in out_leader[0]["content"]
    audit_path = tmp_path / "logs" / "workbench_audit.jsonl"
    assert audit_path.is_file()
    assert "assistant.leader_mode_active" in audit_path.read_text(encoding="utf-8")
