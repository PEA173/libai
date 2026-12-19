"""红果官方登录后端单测：加密存储/明文迁移/状态不泄漏/登录服务状态机（mock）。

不打真实上游、不开真实浏览器：verify 与 Playwright context/page 全部 mock。
"""
import asyncio
import json
import logging

import pytest

from app.services.hongguo_login import HongguoLoginService, extract_cookie_str
from app.services.ranking_sources import hongguo

SECRET = "sessionid=TOPSECRETVALUE; passport_csrf_token=ANOTHERSECRET"


@pytest.fixture()
def session_files(tmp_path, monkeypatch):
    session = tmp_path / "shortdramas_session.enc.json"
    legacy = tmp_path / "shortdramas_cookie.txt"
    monkeypatch.setattr(hongguo, "SESSION_FILE", session)
    monkeypatch.setattr(hongguo, "COOKIE_FILE", legacy)
    return session, legacy


# ------------------------------------------------ 加密往返 / 迁移 / 清理

def test_encrypted_roundtrip_no_plaintext(session_files):
    session, legacy = session_files
    hongguo.save_cookie(SECRET, verified=True)

    assert session.is_file() and not legacy.exists()
    raw = session.read_text(encoding="utf-8")
    assert "TOPSECRETVALUE" not in raw and "ANOTHERSECRET" not in raw
    payload = json.loads(raw)
    assert payload["cookie_enc"].startswith("gAAAAA")  # Fernet 密文
    assert payload["saved_at"] and payload["last_verified_at"]
    assert payload["needs_relogin"] is False
    assert hongguo.load_cookie() == SECRET


def test_save_unverified_has_no_last_verified(session_files):
    session, _ = session_files
    hongguo.save_cookie(SECRET)
    payload = json.loads(session.read_text(encoding="utf-8"))
    assert payload["saved_at"] and payload["last_verified_at"] is None
    assert hongguo.load_cookie() == SECRET


def test_legacy_plaintext_migrated_and_deleted(session_files):
    session, legacy = session_files
    legacy.write_text(SECRET, encoding="utf-8")

    assert hongguo.load_cookie() == SECRET
    assert not legacy.exists()  # 明文已删
    assert session.is_file()
    raw = session.read_text(encoding="utf-8")
    assert "TOPSECRETVALUE" not in raw
    payload = json.loads(raw)
    assert payload["saved_at"] and payload["last_verified_at"] is None
    # 迁移后重复读走加密文件
    assert hongguo.load_cookie() == SECRET


def test_legacy_plaintext_deleted_when_session_exists(session_files):
    _, legacy = session_files
    hongguo.save_cookie(SECRET, verified=True)
    legacy.write_text("sessionid=STALEPLAINTEXT", encoding="utf-8")

    assert hongguo.load_cookie() == SECRET  # 加密会话为准
    assert not legacy.exists()


def test_clear_removes_session_and_legacy(session_files):
    session, legacy = session_files
    hongguo.save_cookie(SECRET)
    legacy.write_text(SECRET, encoding="utf-8")
    hongguo.clear_cookie()
    assert not session.exists() and not legacy.exists()
    assert hongguo.load_cookie() == ""


def test_save_empty_clears(session_files):
    session, _ = session_files
    hongguo.save_cookie(SECRET)
    hongguo.save_cookie("   ")
    assert not session.exists()


# ------------------------------------------------ 状态不泄漏 / needs_relogin

def test_auth_status_no_leak(session_files):
    hongguo.save_cookie(SECRET, verified=True)
    status = hongguo.get_auth_status()
    assert status["logged_in"] is True
    assert status["has_session"] is True
    assert status["needs_relogin"] is False
    assert status["saved_at"] and status["last_verified_at"]
    assert status["login_url"] == (
        "https://www.shortdramas.com/page/datacenter/ranking?rank=5"
    )
    assert "cookie_len" not in status and "cookie" not in status
    blob = json.dumps(status)
    assert "TOPSECRETVALUE" not in blob and str(len(SECRET)) not in blob


def test_auth_status_empty(session_files):
    status = hongguo.get_auth_status()
    assert status["logged_in"] is False
    assert status["has_session"] is False
    assert status["needs_relogin"] is False
    assert status["saved_at"] is None and status["last_verified_at"] is None
    assert "cookie_len" not in status


def test_verify_failure_marks_needs_relogin_only_for_stored(session_files, monkeypatch):
    hongguo.save_cookie(SECRET, verified=True)

    def auth_fail(path, params, cookie=None):
        raise hongguo.HongguoAuthRequiredError("登录已过期，请登录短剧创作者中心")

    monkeypatch.setattr(hongguo, "_request_json", auth_fail)
    # 候选会话失败不误杀已保存会话
    ok, _, _ = hongguo.verify_cookie("sessionid=CANDIDATE")
    assert ok is False
    assert hongguo.get_auth_status()["needs_relogin"] is False
    assert hongguo.get_auth_status()["logged_in"] is True
    # 已保存会话 verify 失败 → needs_relogin，logged_in 转 False（不按时长猜）
    ok, msg, _ = hongguo.verify_cookie(SECRET)
    assert ok is False and "请登录短剧创作者中心" in msg
    status = hongguo.get_auth_status()
    assert status["needs_relogin"] is True
    assert status["logged_in"] is False
    assert status["has_session"] is True and status["saved_at"]


def test_verify_success_marks_last_verified(session_files, monkeypatch):
    hongguo.save_cookie(SECRET)  # 未 verified
    monkeypatch.setattr(
        hongguo, "_request_json",
        lambda path, params, cookie=None: {"code": 0, "data": {"items": [{"x": 1}]}},
    )
    ok, _, count = hongguo.verify_cookie(SECRET)
    assert ok is True and count == 1
    status = hongguo.get_auth_status()
    assert status["last_verified_at"] and status["needs_relogin"] is False
    assert status["logged_in"] is True


def test_no_session_error_wording(session_files):
    with pytest.raises(hongguo.HongguoAuthRequiredError) as exc:
        hongguo._request_json("/api/x", {})
    assert "请登录短剧创作者中心" in str(exc.value)
    assert "配置" not in str(exc.value) and "Cookie" not in str(exc.value)


def test_upstream_auth_code_marks_needs_relogin(session_files, monkeypatch):
    hongguo.save_cookie(SECRET, verified=True)

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"code": -3, "message": "需开通头条号"}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, params=None, headers=None):
            assert headers["Cookie"] == SECRET
            return FakeResp()

    monkeypatch.setattr(hongguo.httpx, "Client", FakeClient)
    with pytest.raises(hongguo.HongguoAuthRequiredError) as exc:
        hongguo._request_json("/api/x", {})
    assert "请登录短剧创作者中心" in str(exc.value)
    assert "配置" not in str(exc.value)
    assert hongguo.get_auth_status()["needs_relogin"] is True


def test_corrupt_ciphertext_needs_relogin(session_files):
    session, _ = session_files
    session.write_text(json.dumps({
        "version": 1, "cookie_enc": "gAAAAAcorrupted",
        "saved_at": "2026-12-19T00:00:00+00:00",
        "last_verified_at": None, "needs_relogin": False,
    }), encoding="utf-8")
    assert hongguo.load_cookie() == ""
    status = hongguo.get_auth_status()
    assert status["logged_in"] is False and status["needs_relogin"] is True
    assert "cookie_len" not in status


# ------------------------------------------------ 登录服务状态机（mock）

class FakePage:
    def __init__(self, closed=False):
        self._closed = closed
        self.url = hongguo.LOGIN_URL

    def is_closed(self):
        return self._closed


class FakeContext:
    """cookies() 按脚本逐轮返回；耗尽后重复最后一轮。"""

    def __init__(self, rounds):
        self._rounds = list(rounds)
        self.calls = 0

    def cookies(self):
        self.calls += 1
        if len(self._rounds) > 1:
            return self._rounds.pop(0)
        return self._rounds[0]


def _cookie(name, value, domain=".shortdramas.com"):
    return {"name": name, "value": value, "domain": domain}


def _make_service(verify_results, **kw):
    saved, verified_with = [], []
    results = list(verify_results)

    def verify_fn(candidate):
        verified_with.append(candidate)
        return results.pop(0) if len(results) > 1 else results[0]

    clock_state = {"now": 0.0}

    def sleep_fn(seconds):
        clock_state["now"] += seconds

    service = HongguoLoginService(
        verify_fn=verify_fn,
        save_fn=saved.append,
        poll_interval=2.0,
        verify_interval=0.0,
        timeout_seconds=kw.pop("timeout_seconds", 300.0),
        sleep_fn=sleep_fn,
        clock=lambda: clock_state["now"],
        **kw,
    )
    service._status = {"status": "waiting", "message": ""}
    return service, saved, verified_with


def test_extract_cookie_str_filters_domain():
    cookies = [
        _cookie("sessionid", "abc"),
        _cookie("other", "xyz", domain=".example.com"),
        _cookie("csrf", "tok", domain="www.shortdramas.com"),
        {"name": "empty", "value": "", "domain": ".shortdramas.com"},
    ]
    assert extract_cookie_str(cookies) == "sessionid=abc; csrf=tok"


def test_login_poll_success_saves_only_after_verify(caplog):
    service, saved, verified_with = _make_service([
        (False, "请登录短剧创作者中心", 0),
        (True, "验证成功", 3),
    ])
    context = FakeContext([
        [_cookie("anon", "a1")],
        [_cookie("sessionid", "TOPSECRETVALUE"), _cookie("x", "y", ".example.com")],
    ])
    with caplog.at_level(logging.DEBUG, logger="app.services.hongguo_login"):
        assert service._poll_until_login(context, FakePage()) is True
    assert service.get_status()["status"] == "success"
    # 只保存 shortdramas.com 域会话，且 verify 通过后才保存
    assert saved == ["sessionid=TOPSECRETVALUE"]
    assert verified_with == ["anon=a1", "sessionid=TOPSECRETVALUE"]
    assert "TOPSECRETVALUE" not in caplog.text
    assert "TOPSECRETVALUE" not in json.dumps(service.get_status())


def test_login_poll_timeout_no_save():
    service, saved, _ = _make_service(
        [(False, "请登录短剧创作者中心", 0)], timeout_seconds=5.0
    )
    context = FakeContext([[_cookie("anon", "a1")]])
    assert service._poll_until_login(context, FakePage()) is False
    assert service.get_status()["status"] == "timeout"
    assert "请登录短剧创作者中心" in service.get_status()["message"]
    assert saved == []


def test_login_poll_cancelled_no_save():
    service, saved, verified_with = _make_service([(True, "ok", 1)])
    service._status = {"status": "cancelled", "message": "登录流程已取消"}
    context = FakeContext([[_cookie("sessionid", "abc")]])
    assert service._poll_until_login(context, FakePage()) is False
    assert service.get_status()["status"] == "cancelled"
    assert saved == [] and verified_with == []


def test_login_poll_window_closed():
    service, saved, _ = _make_service([(True, "ok", 1)])
    context = FakeContext([[_cookie("sessionid", "abc")]])
    assert service._poll_until_login(context, FakePage(closed=True)) is False
    assert service.get_status()["status"] == "cancelled"
    assert "请登录短剧创作者中心" in service.get_status()["message"]
    assert saved == []


def test_login_start_idempotent_and_cancel():
    async def run():
        service, saved, _ = _make_service([(True, "ok", 1)])
        release = asyncio.Event()

        async def fake_login_task():
            await release.wait()

        service._login_task = fake_login_task  # mock：不开真实浏览器
        first = await service.start_login()
        second = await service.start_login()
        assert first["status"] == second["status"] == "waiting"
        assert "短剧创作者中心" in first["message"]
        release.set()
        cancelled = await service.cancel()
        assert cancelled["status"] == "cancelled"
        assert saved == []

    asyncio.run(run())


def test_login_service_default_save_encrypts(session_files, monkeypatch):
    """默认 save_fn 走 hongguo.save_cookie(verified=True) 加密落盘。"""
    session, legacy = session_files
    service = HongguoLoginService(
        verify_fn=lambda c: (True, "ok", 1),
        poll_interval=0.0, verify_interval=0.0,
        sleep_fn=lambda s: None, clock=lambda: 0.0,
    )
    service._status = {"status": "waiting", "message": ""}
    context = FakeContext([[_cookie("sessionid", "TOPSECRETVALUE")]])
    assert service._poll_until_login(context, FakePage()) is True
    assert session.is_file() and not legacy.exists()
    assert "TOPSECRETVALUE" not in session.read_text(encoding="utf-8")
    status = hongguo.get_auth_status()
    assert status["logged_in"] is True and status["last_verified_at"]


# ------------------------------------------------ 路由注册

def test_login_routes_registered_before_catchall(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    from app.api import ranking

    routes = {(r.path, m) for r in ranking.router.routes
              for m in (getattr(r, "methods", None) or set())}
    assert ("/ranking/hongguo-auth/status", "GET") in routes
    assert ("/ranking/hongguo-auth/login/start", "POST") in routes
    assert ("/ranking/hongguo-auth/login/status", "GET") in routes
    assert ("/ranking/hongguo-auth/login/cancel", "POST") in routes
    assert ("/ranking/hongguo-auth/cookie", "POST") in routes
    assert ("/ranking/hongguo-auth/cookie", "DELETE") in routes
    # 多段路径不会被单段 /ranking/{platform} 吞掉：实请求验证可达
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(ranking.router)
    client = TestClient(app)
    resp = client.get("/ranking/hongguo-auth/login/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True and "auth" in body
    assert "cookie_len" not in json.dumps(body)
    assert client.get("/ranking/hongguo-auth/status").status_code == 200
    assert client.post("/ranking/hongguo-auth/login/cancel").status_code == 200
