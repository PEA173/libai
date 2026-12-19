"""打包漏带批3 门禁单测（D-01/D-04/D-05/D-08/D-09/D-16）。

真打包验证不在此列（UNVERIFIED，须打包机跑 release.ps1）；这里锁住：
合同路径候选链 _MEIPASS 优先、缺失清单留痕、配置损坏备份+登记、
spec 必带 raise/可选警告文本、release 门禁函数在位、依赖清单与
check_deps 映射一致、用户可见文案无 pip 提示。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"


def _seed_contracts(root: Path) -> Path:
    (root / "persona").mkdir(parents=True)
    (root / "domain").mkdir(parents=True)
    (root / "identity.md").write_text("底层规则", encoding="utf-8")
    (root / "persona" / "identity-core.md").write_text(
        "# 底色\n同路人\n\n## 硬边界（任何场景恒适用）\n作者拍板\n", encoding="utf-8")
    (root / "persona" / "mao-method.md").write_text(
        "# 方法\n\n## 硬边界（任何场景恒适用）\n不注入作品\n", encoding="utf-8")
    (root / "author-work.md").write_text("作者作品", encoding="utf-8")
    (root / "memory-index.md").write_text("记忆索引", encoding="utf-8")
    (root / "domain" / "wangwen-cognition.md").write_text("网文认知", encoding="utf-8")
    return root


def test_contracts_dir_meipass_first(tmp_path, monkeypatch):
    """打包态：_MEIPASS/contracts 优先于源码态 parents[3]/contracts。"""
    from app.core import contracts

    bundled = _seed_contracts(tmp_path / "_internal" / "contracts")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "_internal"), raising=False)
    monkeypatch.delenv("LZH_CONTRACTS_DIR", raising=False)
    assert contracts.contracts_dir() == bundled
    block, manifest = contracts.load_contracts("novel")
    assert "底层规则" in block and "网文认知" in block
    assert not any(m.get("missing") for m in manifest)
    assert contracts.missing_contract_files() == []


def test_contracts_missing_manifest_trace(tmp_path):
    """合同缺失必须在清单留痕 missing=True，不许静默跳过（D-01）。"""
    from app.core import contracts

    empty = tmp_path / "contracts"
    empty.mkdir()
    block, manifest = contracts.load_contracts("novel", base_dir=empty)
    assert block == ""
    assert manifest and all(m.get("missing") is True for m in manifest)
    assert {m["file"] for m in manifest} >= {
        "identity.md", "author-work.md", "domain/wangwen-cognition.md"}
    assert set(contracts.missing_contract_files(empty)) == set(
        contracts.REQUIRED_CONTRACT_FILES)


def test_workbench_default_contract_meipass(tmp_path, monkeypatch):
    """底座默认合同打包态走 _MEIPASS/config/contracts（D-01）。"""
    from app.core import workbench_contract as wc

    target = (tmp_path / "_internal" / "config" / "contracts"
              / "assistant_contract.default.md")
    target.parent.mkdir(parents=True)
    target.write_text("底座合同正文", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "_internal"), raising=False)
    monkeypatch.setenv("LIZUI_DATA_DIR", str(tmp_path / "data"))
    assert wc.default_contract_path() == target
    info = wc.load_assistant_contract()
    assert info["source"] == "default" and "底座合同正文" in info["content"]


def test_fusion_cognition_and_skill_candidates(tmp_path, monkeypatch):
    """熔炼技能/认知合同打包态候选链命中 _MEIPASS（D-01）。"""
    from app.core import fusion_context

    cognition = (tmp_path / "_internal" / "contracts" / "domain"
                 / "wangwen-cognition.md")
    cognition.parent.mkdir(parents=True)
    cognition.write_text("## 2. 核心原则\n情绪 a/b\n", encoding="utf-8")
    skill = tmp_path / "_internal" / "skills" / "demo-skill" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("技能正文", encoding="utf-8")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "_internal"), raising=False)
    monkeypatch.delenv("LZH_CONTRACTS_DIR", raising=False)
    monkeypatch.delenv("LIZUI_SKILLS_DIR", raising=False)
    assert "情绪 a/b" in fusion_context._cognition_block()
    assert fusion_context._skill_text("demo-skill") == "技能正文"
    assert fusion_context._skill_text("no-such-skill") == ""


def test_safe_load_json_corrupt_backup_and_event(tmp_path):
    """配置损坏：备份 .corrupt-*.bak + 登记恢复事件 + 回默认（D-16）。"""
    from app.core import paths

    cfg = tmp_path / "model_config.json"
    cfg.write_text("{不是 JSON", encoding="utf-8")
    before = len(paths.config_recovery_events())
    assert paths.safe_load_json(cfg, default={"x": 1}) == {"x": 1}
    backups = list(tmp_path.glob("model_config.json.corrupt-*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{不是 JSON"
    events = paths.config_recovery_events()
    assert len(events) == before + 1
    assert events[-1]["path"] == str(cfg)
    assert events[-1]["backup"] == str(backups[0])
    # 同一损坏文件重复读不刷备份
    paths.safe_load_json(cfg, default={})
    assert len(list(tmp_path.glob("model_config.json.corrupt-*.bak"))) == 1
    # 正常文件不受影响
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps({"a": 2}), encoding="utf-8")
    assert paths.safe_load_json(ok) == {"a": 2}


def test_spec_packaging_gates_text():
    """spec：contracts 进包、必带 raise、可选警告、app 数据收集、node 随包。"""
    spec = (BACKEND / "libai-backend.spec").read_text(encoding="utf-8")
    assert "_require_dir('../contracts', 'contracts'" in spec
    assert "_require_dir('config/contracts', 'config/contracts'" in spec
    assert "raise SystemExit" in spec and "必带" in spec
    assert "collect_data_files('app')" in spec
    assert "models-registry-default.json" in spec
    assert "dsh_acl_sandbox.mjs" in spec
    assert "playwright/driver" in spec  # node 随包落点
    for optional in ("update_public_key.txt", "fq_signer"):
        assert optional in spec
    assert "_warn_missing" in spec
    # 语音段只加警告不改逻辑：asr 四件套门禁仍在（语音线已落地版）
    assert "[ASR] 警告" in spec


def test_release_ps1_gates_text():
    """release.ps1：bin 清单/node/dist 清单/Skip 新鲜度/依赖门禁在位。"""
    ps1 = (REPO_ROOT / "scripts" / "release" / "release.ps1").read_text(
        encoding="utf-8-sig")
    for fn in ("Assert-BinManifest", "Assert-DistContents",
               "Assert-FreshArtifact", "Write-OptionalComponentWarnings"):
        assert f"function {fn}" in ps1
        assert ps1.count(fn) >= 2  # 定义 + 调用
    assert "BIN_MANIFEST" in ps1 and "Get-FileHash" in ps1
    assert "contracts\\identity.md" in ps1
    assert "wangwen-cognition.md" in ps1
    assert "playwright\\driver\\node.exe" in ps1
    assert "check_deps.py" in ps1


def test_requirements_full_covers_imports():
    """全量清单覆盖 AST 第三方 import，check_deps 映射与清单一致（D-08）。"""
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "release"))
    try:
        import check_deps
    finally:
        sys.path.pop(0)
    imports = check_deps.scan_third_party_imports()
    manifest = check_deps.parse_full_requirements()
    assert len(imports) >= 50
    for module in imports:
        assert module in check_deps.MODULE_TO_DIST, f"未登记模块 {module}"
        dist = check_deps.MODULE_TO_DIST[module]
        if dist is not None:
            assert check_deps._norm(dist) in manifest, f"{dist} 未入全量清单"
    # requirements.txt 注释指向全量清单
    req = (BACKEND / "requirements.txt").read_text(encoding="utf-8")
    assert "requirements-full.txt" in req


def test_no_pip_hints_in_user_visible_text():
    """用户可见处禁止 pip 提示，统一组件缺失文案（D-09）。

    例外：locality 日志、web_browser 注释、agent_reach 的 system_install
    工具命令表——都不是给用户的补齐提示。
    """
    allowed = {"core/locality.py", "services/web_browser_service.py",
               "services/agent_reach_bridge.py"}
    offenders = []
    for path in (BACKEND / "app").rglob("*.py"):
        rel = str(path.relative_to(BACKEND / "app"))
        if rel in allowed or "__pycache__" in rel:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        if re.search(r"pip install|playwright install|Install it with", text):
            offenders.append(rel)
    assert offenders == []
    # 统一文案在关键处在位
    for rel in ("api/health.py", "services/fanqie_login.py",
                "llm/adapter/qwen.py", "llm/adapter/local_model.py"):
        text = (BACKEND / "app" / rel).read_text(encoding="utf-8")
        assert "组件缺失，请在设置/健康页补齐或重装" in text, rel
