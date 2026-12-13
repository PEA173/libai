"""6 份共用审读契约的 SKILL.md 必须与单一数据源一致，且判据不破坏输出字段。

review_chief_editor（must_fix/should_fix）与 review_de_ai（10 类毒点 + category）
是独立契约，不在 review_angles.json 里，本文件只守它们「不被误改」。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "skills"
DATA_FILE = ROOT / "scripts" / "skills" / "review_angles.json"
GEN_SCRIPT = ROOT / "scripts" / "skills" / "gen_review_prompts.py"

SHARED_IDS = (
    "review_character", "review_detail", "review_plot",
    "review_prose", "review_reader", "review_continuity",
)
CONTRACT_FIELDS = {
    "score", "status", "findings", "level", "message", "evidence", "suggestion",
}
CRITERION_MARKERS = ("事实性问题", "读感问题", "不凑问题")


def _body(skill_id: str) -> str:
    return (SKILLS / skill_id / "SKILL.md").read_text(encoding="utf-8")


def test_generator_is_idempotent():
    result = subprocess.run(
        [sys.executable, str(GEN_SCRIPT), "--check"],
        cwd=str(ROOT), capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "OK" in result.stdout


def test_shared_contract_fields_and_five_checks():
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    assert [a["id"] for a in data["angles"]] == list(SHARED_IDS)
    for skill_id in SHARED_IDS:
        body = _body(skill_id)
        fields = set(re.findall(r'"([A-Za-z_][A-Za-z0-9_]{2,})"\s*:', body))
        assert fields == CONTRACT_FIELDS, f"{skill_id} 契约字段漂移: {sorted(fields)}"
        assert len(re.findall(r"^\d+\.\s", body, re.MULTILINE)) == 5, f"{skill_id} 检查项不是 5 条"


def test_review_criterion_present_without_contract_change():
    for skill_id in SHARED_IDS:
        body = _body(skill_id)
        for marker in CRITERION_MARKERS:
            assert marker in body, f"{skill_id} 缺审读判据: {marker}"


def test_independent_personas_keep_their_own_contracts():
    data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    ids = {a["id"] for a in data["angles"]}
    assert "review_chief_editor" not in ids
    assert "review_de_ai" not in ids
    chief = _body("review_chief_editor")
    de_ai = _body("review_de_ai")
    for field in ("overall_score", "must_fix", "should_fix", "summary"):
        assert f'"{field}"' in chief
    assert '"category"' in de_ai and '"audit_log"' not in de_ai


def test_service_adds_criterion_without_rewriting_get_prompt_call():
    source = (ROOT / "backend" / "app" / "services" / "unified_review_service.py").read_text(encoding="utf-8")
    for marker in CRITERION_MARKERS:
        assert marker in source, f"统一审稿入口缺判据: {marker}"
    assert 'get_prompt(persona, "")' in source
