import io
import zipfile
from pathlib import Path

from app.services.github_skill_installer import (
    _extract_skill_from_zip_bytes,
    parse_github_skill_url,
)


def _make_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def test_parse_github_skill_url():
    assert parse_github_skill_url("https://github.com/txga01Lwz/shendeng") == ("txga01Lwz", "shendeng", "HEAD", "")
    assert parse_github_skill_url("https://github.com/owner/repo.git") == ("owner", "repo", "HEAD", "")
    assert parse_github_skill_url("https://github.com/owner/repo/tree/main/skills/demo") == ("owner", "repo", "main", "skills/demo")
    assert parse_github_skill_url("owner/repo") == ("owner", "repo", "HEAD", "")
    assert parse_github_skill_url("https://evil.example.com/owner/repo") is None


def test_extract_skill_and_references(tmp_path: Path):
    raw = _make_zip({
        "demo-main/SKILL.md": "---\nname: demo_skill\ndescription: Demo\n---\n\n# Demo Skill\nUse this cleanly.",
        "demo-main/references/guide.md": "# Guide\nStep 1: Listen.",
        "demo-main/ignored.exe": "binary",
    })
    res = _extract_skill_from_zip_bytes(raw, "owner/demo", skills_dir=tmp_path)
    assert res["success"] is True
    assert res["skill_id"] == "demo_skill"
    assert "SKILL.md" in res["files_written"]
    assert "references/guide.md" in res["files_written"]
    assert (tmp_path / "demo_skill" / "SKILL.md").is_file()
    assert (tmp_path / "demo_skill" / "references" / "guide.md").is_file()
    assert "type: custom" in (tmp_path / "demo_skill" / "SKILL.md").read_text(encoding="utf-8")


def test_extract_blocks_path_traversal_and_unsafe_script(tmp_path: Path):
    bad_path = _make_zip({"../evil/SKILL.md": "# bad"})
    res1 = _extract_skill_from_zip_bytes(bad_path, "owner/bad", skills_dir=tmp_path)
    assert res1["success"] is False

    bad_script = _make_zip({"repo-main/SKILL.md": "# bad\n<script>alert(1)</script>"})
    res2 = _extract_skill_from_zip_bytes(bad_script, "owner/bad2", skills_dir=tmp_path)
    assert res2["success"] is False
