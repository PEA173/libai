from fastapi import FastAPI
from fastapi.testclient import TestClient
from types import SimpleNamespace

from app.api.plugins import plugins_router
from app.services import cli_connector


def test_discover_local_clis_and_sync_skill(tmp_path, monkeypatch):
    fake_bin = tmp_path / "douyin-open-cli.exe"
    fake_bin.write_text("", encoding="utf-8")

    src_skill = tmp_path / "agent_skills" / "douyin-open-cli"
    src_skill.mkdir(parents=True)
    (src_skill / "SKILL.md").write_text("---\nname: douyin-open-cli\n---\n# Douyin", encoding="utf-8")

    repo_skills = tmp_path / "repo_skills"
    repo_skills.mkdir()
    (repo_skills / ".dsh_catalog.json").write_text('{"version": 1, "ids": []}', encoding="utf-8")

    monkeypatch.setattr(cli_connector, "_resolve_binary", lambda spec: fake_bin if spec["id"] == "douyin-open-cli" else None)
    monkeypatch.setattr(cli_connector, "_probe_version", lambda *args, **kwargs: "douyin-open-cli version 1.0.6")
    monkeypatch.setattr(cli_connector, "_agent_skill_source", lambda sid: src_skill if sid == "douyin-open-cli" else None)
    monkeypatch.setattr(cli_connector.dsh_skill_catalog, "skills_root", lambda: repo_skills)
    monkeypatch.setattr(cli_connector.dsh_skill_catalog, "catalog_file", lambda: repo_skills / ".dsh_catalog.json")
    monkeypatch.setattr(cli_connector.dsh_skill_catalog, "sync_from_settings", lambda force=False: (True, "ok"))

    app = FastAPI()
    app.include_router(plugins_router, prefix="/api")
    client = TestClient(app)

    fake_settings = SimpleNamespace(AUTH_ENABLED=False, AUTH_SECRET_KEY="")
    monkeypatch.setattr("app.middleware.auth.settings", fake_settings)

    r1 = client.get("/api/plugins/cli/status")
    assert r1.status_code == 200
    items = r1.json()["data"]
    assert len(items) == 1
    assert items[0]["id"] == "douyin-open-cli"
    assert items[0]["skill_synced"] is False

    r2 = client.post("/api/plugins/cli/sync-skill", json={"cli_id": "douyin-open-cli"})
    assert r2.status_code == 200
    assert (repo_skills / "douyin-open-cli" / "SKILL.md").is_file()

    r3 = client.get("/api/plugins/cli/status")
    assert r3.json()["data"][0]["skill_synced"] is True
