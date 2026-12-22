"""内置 GitHub 连接器插件测试：连接状态机 / 令牌加密 / 工具分级 / 错误人话化 / 稿件同步。

全程 mock GitHub API（httpx.MockTransport）+ 构造令牌，零真实网络、零真账号。
"""
import base64
import json

import aiosqlite
import httpx
import pytest

from app.services import github_plugin as ghp

FAKE_TOKEN = "github_pat_" + "example" * 6  # placeholder, not a real token


@pytest.fixture
def gh_env(tmp_path, monkeypatch):
    """状态文件与 DB 全部指向 tmp；gh CLI 探测默认无。"""
    from app.core import database as core_db
    from app.core import paths as core_paths

    monkeypatch.setattr(core_paths, "DATA_DIR", tmp_path)
    db_path = tmp_path / "app.db"

    async def _fake_standalone_db(name: str = "app"):
        db = await aiosqlite.connect(str(db_path))
        db.row_factory = aiosqlite.Row
        return db

    monkeypatch.setattr(core_db, "get_standalone_db", _fake_standalone_db)
    monkeypatch.setattr(ghp, "_TRANSPORT", None)
    monkeypatch.setattr(ghp, "_RATE_LIMIT", {})
    monkeypatch.setattr(ghp, "_GH_CACHE", {"at": 0.0, "value": None})
    monkeypatch.setattr(ghp.shutil, "which", lambda _name: None)
    monkeypatch.delenv("GITHUB_OAUTH_CLIENT_ID", raising=False)
    return {"tmp": tmp_path, "db": db_path}


def _mock_api(handler):
    ghp._TRANSPORT = httpx.MockTransport(handler)


def _user_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/user":
        if request.headers.get("authorization") == f"Bearer {FAKE_TOKEN}":
            return httpx.Response(200, json={
                "login": "octo-author", "name": "Octo", "avatar_url": "",
                "html_url": "https://github.com/octo-author",
            }, headers={"x-ratelimit-limit": "5000", "x-ratelimit-remaining": "4999"})
        return httpx.Response(401, json={"message": "Bad credentials"})
    return httpx.Response(404, json={"message": "Not Found"})


# --------------------------------------------------------------------------
# 状态机：未装 → 已装未连接 → 已连接 → 断开 → 卸载
# --------------------------------------------------------------------------

async def test_状态机_安装连接断开卸载(gh_env):
    _mock_api(_user_handler)
    st = ghp.status()
    assert st["installed"] is False and st["connected"] is False

    st = ghp.install()
    assert st["installed"] is True and st["connected"] is False
    assert st["oauth_configured"] is True  # 内置梨白 OAuth App client_id
    assert st["gh"] == {"available": False, "logged_in": False, "account": ""}

    st = await ghp.connect_pat(FAKE_TOKEN)
    assert st["connected"] is True
    assert st["account"]["login"] == "octo-author"
    assert st["auth_method"] == "pat"
    # 状态里绝不出现令牌明文
    assert FAKE_TOKEN not in json.dumps(st)
    # 落盘的是密文
    raw = ghp._state_path().read_text(encoding="utf-8")
    assert FAKE_TOKEN not in raw
    assert json.loads(raw)["token_enc"].startswith("gAAAAA")

    st = ghp.disconnect()
    assert st["installed"] is True and st["connected"] is False
    assert "token_enc" not in json.loads(ghp._state_path().read_text(encoding="utf-8"))

    await ghp.connect_pat(FAKE_TOKEN)
    st = ghp.uninstall()
    assert st["installed"] is False and st["connected"] is False
    assert "token_enc" not in ghp._state_path().read_text(encoding="utf-8")


async def test_令牌无效_人话报错不假成功(gh_env):
    _mock_api(_user_handler)
    ghp.install()
    with pytest.raises(ghp.GitHubError) as exc:
        await ghp.connect_pat("wrong-token")
    assert exc.value.code == "unauthorized"
    assert "重新连接" in str(exc.value)
    assert ghp.status()["connected"] is False


async def test_设备码内置client_id默认可用(gh_env):
    # 不自备 client_id 也能发起：内置梨白 OAuth App（公开标识）
    assert ghp.oauth_client_id() == ghp.BUILTIN_OAUTH_CLIENT_ID
    def handler(request: httpx.Request) -> httpx.Response:
        assert ghp.BUILTIN_OAUTH_CLIENT_ID.encode() in request.content
        return httpx.Response(200, json={
            "device_code": "dev-code-secret", "user_code": "WXYZ-9876",
            "verification_uri": "https://github.com/login/device",
            "expires_in": 900, "interval": 5,
        })
    _mock_api(handler)
    ghp.install()
    started = await ghp.device_flow_start()
    assert started["user_code"] == "WXYZ-9876"


async def test_设备码流程_pending到连接成功(gh_env):
    polls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/login/device/code":
            return httpx.Response(200, json={
                "device_code": "dev-code-secret", "user_code": "ABCD-1234",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900, "interval": 5,
            })
        if path == "/login/oauth/access_token":
            polls["n"] += 1
            if polls["n"] == 1:
                return httpx.Response(200, json={"error": "authorization_pending"})
            return httpx.Response(200, json={"access_token": FAKE_TOKEN, "scope": "repo",
                "refresh_token": "refresh-secret-1", "expires_in": 28800,
                "refresh_token_expires_in": 15897600})
        return _user_handler(request)

    _mock_api(handler)
    ghp.install()
    ghp.set_oauth_client_id("Iv1.fakeclientid")
    started = await ghp.device_flow_start()
    assert started["user_code"] == "ABCD-1234"
    # device_code 落盘加密
    assert "dev-code-secret" not in ghp._state_path().read_text(encoding="utf-8")
    assert (await ghp.device_flow_poll())["pending"] is True
    done = await ghp.device_flow_poll()
    assert done["pending"] is False
    assert done["status"]["connected"] is True
    assert done["status"]["auth_method"] == "oauth"
    raw = ghp._state_path().read_text(encoding="utf-8")
    assert "refresh-secret-1" not in raw  # refresh_token 加密落盘
    assert json.loads(raw)["refresh_token_enc"].startswith("gAAAAA")
    assert json.loads(raw)["token_expires_at"] > 0


async def test_gh复用_未登录时降级报错不假成功(gh_env):
    ghp.install()
    with pytest.raises(ghp.GitHubError) as exc:
        await ghp.connect_gh()
    assert exc.value.code == "gh_unavailable"


# --------------------------------------------------------------------------
# 错误人话化：限流 / 权限
# --------------------------------------------------------------------------

async def test_限流与权限错误人话化(gh_env):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user":
            return _user_handler(request)
        if "limited" in request.url.path:
            return httpx.Response(403, json={"message": "API rate limit exceeded"},
                                  headers={"x-ratelimit-remaining": "0",
                                           "x-ratelimit-reset": "1893456000"})
        return httpx.Response(403, json={"message": "Resource not accessible"})

    _mock_api(handler)
    ghp.install()
    await ghp.connect_pat(FAKE_TOKEN)
    result = await ghp.list_issues("octo/limited")
    assert result["success"] is False and result["code"] == "rate_limited"
    assert "限流" in result["error"]
    result = await ghp.create_issue("octo/nope", "标题")
    assert result["success"] is False and result["code"] == "forbidden"
    assert "权限不足" in result["error"]
    # 最近调用有记录（查看页展示）
    calls = ghp.status()["recent_calls"]
    assert calls and calls[0]["tool"] == "github_create_issue" and calls[0]["ok"] is False


async def test_未连接时工具如实报错(gh_env):
    result = await ghp.search_repos("novel")
    assert result["success"] is False and result["code"] == "not_installed"
    ghp.install()
    result = await ghp.search_repos("novel")
    assert result["success"] is False and result["code"] == "not_connected"


# --------------------------------------------------------------------------
# 工具分级与写工具
# --------------------------------------------------------------------------

def test_工具注册_只读READ写WRITE(gh_env, monkeypatch):
    from app.core.agent_tool_registry import AgentToolRegistry

    monkeypatch.setattr(ghp, "_TOOLS_REGISTERED", False)
    ghp.register_github_tools()
    meta = {m["name"]: m for m in AgentToolRegistry.get_all_tools_metadata()}
    for name in ("github_search_repos", "github_list_my_repos", "github_get_repo_tree",
                 "github_read_file", "github_list_issues", "github_get_issue",
                 "github_list_pulls", "github_get_pull", "github_list_checks",
                 "github_list_releases"):
        assert meta[name]["permission_level"] == "READ", name
    for name in ("github_create_issue", "github_comment_issue", "github_create_branch",
                 "github_commit_file", "github_create_pull", "github_sync_novel"):
        assert meta[name]["permission_level"] == "WRITE", name
    # 写工具 schema 带仓库参数（确认卡能写明仓库/分支/文件）
    assert "repo" in meta["github_commit_file"]["parameters"]["properties"]
    assert "path" in meta["github_commit_file"]["parameters"]["properties"]
    assert "branch" in meta["github_commit_file"]["parameters"]["properties"]


async def test_提交文件_新建与更新带sha(gh_env):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user":
            return _user_handler(request)
        if request.method == "GET" and "/contents/" in request.url.path:
            if "new.md" in request.url.path:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json={"sha": "abc123", "type": "file"})
        if request.method == "PUT":
            body = json.loads(request.content)
            seen.append(body)
            return httpx.Response(201, json={
                "content": {"html_url": "https://github.com/octo/book/blob/main/x.md"},
                "commit": {"sha": "deadbeef"},
            })
        return httpx.Response(404, json={"message": "Not Found"})

    _mock_api(handler)
    ghp.install()
    await ghp.connect_pat(FAKE_TOKEN)
    created = await ghp.commit_file("octo/book", "new.md", "你好", "新增", "draft")
    assert created["success"] is True and created["created"] is True
    assert created["repo"] == "octo/book" and created["branch"] == "draft"
    assert "sha" not in seen[0] and seen[0]["branch"] == "draft"
    assert base64.b64decode(seen[0]["content"]).decode() == "你好"

    updated = await ghp.commit_file("octo/book", "old.md", "改", "更新")
    assert updated["created"] is False and seen[1]["sha"] == "abc123"


async def test_只读工具_结果带仓库全名与链接(gh_env):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user":
            return _user_handler(request)
        if request.url.path == "/search/repositories":
            return httpx.Response(200, json={"total_count": 1, "items": [{
                "full_name": "octo/book", "html_url": "https://github.com/octo/book",
                "description": "小说", "private": True, "language": "Python",
                "stargazers_count": 3, "default_branch": "main", "updated_at": "2026-12-19",
            }]})
        if request.url.path.endswith("/issues"):
            return httpx.Response(200, json=[
                {"number": 1, "title": "真 Issue", "state": "open",
                 "user": {"login": "octo"}, "html_url": "https://github.com/octo/book/issues/1",
                 "labels": []},
                {"number": 2, "title": "混入的 PR", "state": "open",
                 "user": {"login": "octo"}, "html_url": "u", "labels": [],
                 "pull_request": {"url": "x"}},
            ])
        return httpx.Response(404, json={"message": "Not Found"})

    _mock_api(handler)
    ghp.install()
    await ghp.connect_pat(FAKE_TOKEN)
    found = await ghp.search_repos("book")
    assert found["repos"][0]["full_name"] == "octo/book"
    assert found["repos"][0]["html_url"].startswith("https://github.com/")
    issues = await ghp.list_issues("octo/book")
    assert [i["number"] for i in issues["issues"]] == [1]  # PR 被剔除


# --------------------------------------------------------------------------
# 作品绑定与稿件同步
# --------------------------------------------------------------------------

async def test_绑定与同步稿件(gh_env):
    puts = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user":
            return _user_handler(request)
        if request.method == "GET" and "/contents/" in request.url.path:
            return httpx.Response(404, json={"message": "Not Found"})
        if request.method == "PUT":
            puts.append(request.url.path)
            return httpx.Response(201, json={"content": {"html_url": "u"},
                                             "commit": {"sha": "s"}})
        return httpx.Response(404, json={"message": "Not Found"})

    _mock_api(handler)
    ghp.install()
    await ghp.connect_pat(FAKE_TOKEN)

    # 造作品与章节
    db = await aiosqlite.connect(str(gh_env["db"]))
    await db.execute("CREATE TABLE novels (id TEXT PRIMARY KEY, title TEXT, description TEXT, updated_at TEXT)")
    await db.execute("""CREATE TABLE chapters (id TEXT PRIMARY KEY, novel_id TEXT, title TEXT,
                        content TEXT, chapter_number INTEGER)""")
    await db.execute("INSERT INTO novels VALUES ('n1', '雾桥', '简介', '2026-12-19')")
    await db.execute("INSERT INTO chapters VALUES ('c1', 'n1', '第一章 雾起', '正文一', 1)")
    await db.execute("INSERT INTO chapters VALUES ('c2', 'n1', '第二章', '正文二', 2)")
    await db.commit()
    await db.close()

    # 未绑定同步如实报错
    result = await ghp.sync_novel("n1")
    assert result["success"] is False and result["code"] == "not_bound"

    binding = await ghp.bind_novel("n1", "https://github.com/octo/wuqiao.git", "", "manuscript")
    assert binding["repo"] == "octo/wuqiao" and binding["novel_title"] == "雾桥"

    result = await ghp.sync_novel("n1")
    assert result["success"] is True and result["file_count"] == 3
    assert any(p.endswith("manuscript/README.md") for p in puts)
    assert any("manuscript/chapters/0001-" in p for p in puts)
    bindings = await ghp.list_bindings()
    assert bindings[0]["last_sync_at"] > 0

    assert await ghp.unbind_novel("n1") is True
    assert await ghp.list_bindings() == []


async def test_访问令牌过期自动刷新(gh_env):
    """过期后调 API 自动用 refresh_token 换新，不打扰用户。"""
    import time as _time
    calls = {"refresh": 0}
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login/oauth/access_token":
            calls["refresh"] += 1
            assert b"grant_type=refresh_token" in request.content
            return httpx.Response(200, json={
                "access_token": FAKE_TOKEN, "refresh_token": "refresh-secret-2",
                "expires_in": 28800, "refresh_token_expires_in": 15897600})
        return _user_handler(request)
    _mock_api(handler)
    ghp.install()
    # 构造已过期 oauth 连接
    from app.core.crypto import encrypt_api_key
    state = ghp._load_state()
    state.update({"token_enc": encrypt_api_key("expired-token"), "auth_method": "oauth",
                  "refresh_token_enc": encrypt_api_key("refresh-secret-1"),
                  "token_expires_at": _time.time() - 10,
                  "account": {"login": "octo-author"}})
    ghp._save_state(state)
    data, _h = await ghp._api("GET", "/user")
    assert data["login"] == "octo-author"
    assert calls["refresh"] == 1
    assert ghp._stored_token() == FAKE_TOKEN


async def test_刷新失败明示重新连接(gh_env):
    import time as _time
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login/oauth/access_token":
            return httpx.Response(200, json={"error": "bad_refresh_token"})
        return _user_handler(request)
    _mock_api(handler)
    ghp.install()
    from app.core.crypto import encrypt_api_key
    state = ghp._load_state()
    state.update({"token_enc": encrypt_api_key("expired-token"), "auth_method": "oauth",
                  "refresh_token_enc": encrypt_api_key("dead-refresh"),
                  "token_expires_at": _time.time() - 10,
                  "account": {"login": "octo-author"}})
    ghp._save_state(state)
    with pytest.raises(ghp.GitHubError) as exc:
        await ghp._api("GET", "/user")
    assert "重新连接" in str(exc.value)
    assert ghp.status()["needs_reconnect"] is True
