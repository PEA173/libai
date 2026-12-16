"""路径迁移自愈回归：旧盘符绝对路径（.env / harness.json / profile package.json）启动期幂等重映射。"""
import json
from pathlib import Path

from app.core import paths


def _make_tree(tmp_path: Path):
    repo_root = tmp_path / "repo"
    root_dir = repo_root / "backend"
    data_dir = root_dir / "data"
    config_dir = root_dir / "config"
    for d in (
        data_dir / "plugins" / "github-x",
        data_dir / "dsh-home" / "profiles" / "lzh-brain-full",
        data_dir / "dsh-home" / "profiles" / "lzh-probe",
        repo_root / "dsh" / "lzh-plugin",
        config_dir,
    ):
        d.mkdir(parents=True, exist_ok=True)
    return repo_root, root_dir, data_dir, config_dir


def test_heal_stale_paths_rewrites_known_configs_and_is_idempotent(tmp_path: Path):
    repo_root, root_dir, data_dir, config_dir = _make_tree(tmp_path)
    old_root = r"G:\梨最好食\梨最好食小说创作软件开发项目\梨最好食小说创作"
    old_root_fwd = "G:/梨最好食/梨最好食小说创作软件开发项目/梨最好食小说创作"

    env_file = root_dir / ".env"
    env_file.write_text(
        "# comment DSH_HOME=" + old_root + r"\backend\data\dsh-home" + "\n"
        "DSH_HOME=" + old_root + r"\backend\data\dsh-home" + "\n"
        "API_PORT=8000\n",
        encoding="utf-8",
    )

    harness = config_dir / "harness.json"
    harness.write_text(
        json.dumps(
            {
                "patch": [
                    {
                        "id": "a",
                        "config": {
                            "install_path": old_root + r"\backend\data\plugins\github-x",
                            "keep": "https://github.com/x/y.git",
                        },
                    }
                ]
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    good_pkg = data_dir / "dsh-home" / "profiles" / "lzh-brain-full" / "package.json"
    good_pkg.write_text(
        json.dumps(
            {"dependencies": {"@lzh/lzh-plugin": "file:" + old_root_fwd + "/dsh/lzh-plugin"}},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    stale_pkg = data_dir / "dsh-home" / "profiles" / "lzh-probe" / "package.json"
    stale_raw = json.dumps(
        {"dependencies": {"@spike/x": "file:G:/梨最好食/.dsh-probe/spike2/plugin"}},
        ensure_ascii=False,
        indent=2,
    ) + "\n"
    stale_pkg.write_text(stale_raw, encoding="utf-8")

    kwargs = dict(
        root_dir=root_dir,
        repo_root=repo_root,
        data_dir=data_dir,
        config_dir=config_dir,
        env_file=env_file,
    )
    touched = paths.heal_stale_project_paths(**kwargs)
    assert str(env_file) in touched
    assert str(harness) in touched
    assert str(good_pkg) in touched
    assert str(stale_pkg) not in touched

    env_text = env_file.read_text(encoding="utf-8")
    assert "# comment DSH_HOME=" + old_root in env_text
    assert "DSH_HOME=" + str(data_dir / "dsh-home") in env_text
    assert "API_PORT=8000" in env_text

    harness_data = json.loads(harness.read_text(encoding="utf-8"))
    cfg = harness_data["patch"][0]["config"]
    assert cfg["install_path"] == str(data_dir / "plugins" / "github-x")
    assert cfg["keep"] == "https://github.com/x/y.git"

    pkg_data = json.loads(good_pkg.read_text(encoding="utf-8"))
    expected_dep = "file:" + (repo_root / "dsh" / "lzh-plugin").as_posix()
    assert pkg_data["dependencies"]["@lzh/lzh-plugin"] == expected_dep
    assert stale_pkg.read_text(encoding="utf-8") == stale_raw

    # 第二次执行必须零改动（幂等）
    assert paths.heal_stale_project_paths(**kwargs) == []
