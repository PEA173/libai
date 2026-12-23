"""补丁点击重启：后端自重启端点门禁（开发版拒绝/远程拒绝/安装版本机退出）。"""
import asyncio
import threading

from app.api import settings


class _Client:
    def __init__(self, host):
        self.host = host


class _Req:
    def __init__(self, host):
        self.client = _Client(host)


def _run(host):
    return asyncio.run(settings.restart_backend_for_hot_patch(_Req(host)))


def test_dev_backend_refuses(monkeypatch):
    monkeypatch.delenv("LIZUI_PACKAGED", raising=False)
    monkeypatch.setattr(settings.sys, "frozen", False, raising=False)
    res = _run("127.0.0.1")
    assert res["success"] is False
    assert "手动重启" in res["message"]


def test_remote_refuses(monkeypatch):
    monkeypatch.setenv("LIZUI_PACKAGED", "1")
    res = _run("192.168.1.5")
    assert res["success"] is False


def test_packaged_loopback_exits_for_watchdog(monkeypatch):
    monkeypatch.setenv("LIZUI_PACKAGED", "1")
    exited = threading.Event()
    codes = []
    monkeypatch.setattr(settings.os, "_exit",
                        lambda code: (codes.append(code), exited.set()))
    res = _run("127.0.0.1")
    assert res["success"] is True
    assert exited.wait(3), "后端应在响应后退出，等桌面壳看门狗拉起"
    assert codes == [0]
