"""P2-2 技能治理：越权拒绝、重叠检出、分类分离、未声明标注。"""
from app.core import skill_governance as sg


def _seed(tmp_path):
    def write(name, front):
        d = tmp_path / name
        d.mkdir()
        (d / "SKILL.md").write_text(f"---\n{front}\n---\n正文", encoding="utf-8")
    write("outline", "name: outline\ndescription: 大纲\nagent_visible: true\n"
                     "triggers: [大纲, 细纲]\nallowed_tools: [read_file, grep]")
    write("deconstruct", "name: deconstruct\ndescription: 拆书\nagent_visible: true\n"
                         "triggers: [拆书, 细纲]\nallowed_tools: [read_file]")
    write("agent_system", "name: agent_system\ndescription: 内部\nagent_visible: false")
    write("legacy", "name: legacy\ndescription: 旧技能\nagent_visible: true")
    return tmp_path


def test_overreach_denied(tmp_path):
    root = _seed(tmp_path)
    ok, _ = sg.check_tool_allowed("outline", "read_file", base_dir=root)
    assert ok
    ok, reason = sg.check_tool_allowed("outline", "write_file", base_dir=root)
    assert not ok and "allowed-tools" in reason


def test_undeclared_not_narrowed_but_marked(tmp_path):
    root = _seed(tmp_path)
    ok, reason = sg.check_tool_allowed("legacy", "write_file", base_dir=root)
    assert ok and "未声明" in reason


def test_health_overlap_and_categories(tmp_path):
    root = _seed(tmp_path)
    report = sg.health_report(root)
    assert report["total"] == 4
    assert "agent_system" in report["internal"]
    assert "outline" in report["author"] and "agent_system" not in report["author"]
    overlaps = {o["trigger"]: o["skills"] for o in report["trigger_overlaps"]}
    assert set(overlaps["细纲"]) == {"outline", "deconstruct"}
    issues = {(i["skill"], i["issue"]) for i in report["issues"]}
    assert ("legacy", "allowed_tools_undeclared") in issues
    assert ("legacy", "missing_triggers") in issues
