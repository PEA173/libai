"""CORS 白名单测试：只允许回环地址上的明确 origin。

背景：插件界面跑在内核 origin（默认 http://127.0.0.1:3080）里，要跨域调后端 /api。
这里用真实 app 的 CORS 中间件验证三件事：
  1) 内核 origin 能过预检（OPTIONS 200 + 回显 origin）；
  2) 邻近端口（3081）与外部 origin 必须被拒（400、无 allow-origin 头）；
  3) 白名单里永远没有通配符（allow_credentials=True 时通配符既不合规也不安全）。
"""
import pytest
from fastapi.testclient import TestClient

from app.main import _cors_allow_origins, _cors_normalize_origin, app

client = TestClient(app)


def _preflight(origin: str):
    """发一次真实的 CORS 预检。"""
    return client.options(
        "/api/novel/list",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "content-type",
        },
    )


def test_preflight_allows_kernel_origin_3080():
    """内核 origin 的预检必须通过，并回显该 origin。"""
    response = _preflight("http://127.0.0.1:3080")
    assert response.status_code == 200, response.text
    assert response.headers.get("access-control-allow-origin") == "http://127.0.0.1:3080"
    assert response.headers.get("access-control-allow-credentials") == "true"


def test_preflight_allows_localhost_3080():
    """localhost 与 127.0.0.1 是两条不同的 origin，都要放行。"""
    response = _preflight("http://localhost:3080")
    assert response.status_code == 200, response.text
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3080"


def test_preflight_rejects_neighbour_port_3081():
    """邻近端口 3081 不在白名单里：预检必须被拒。"""
    response = _preflight("http://127.0.0.1:3081")
    assert response.status_code == 400, response.text
    assert "access-control-allow-origin" not in response.headers


def test_preflight_rejects_external_origin():
    """外部 origin 必须被拒（不能因为"回环开发"顺手放开公网）。"""
    response = _preflight("https://example.com")
    assert response.status_code == 400, response.text
    assert "access-control-allow-origin" not in response.headers


def test_actual_response_carries_kernel_origin_header():
    """非预检的真实请求也要带 allow-origin 头（否则浏览器拿到响应也读不到）。"""
    # 用非 /api 路径探针：/api 的 404 在启动窗口里会被既有中间件改写成 503（丢 CORS 头），
    # 那是启动闸门的既有行为，与本用例要证的事无关。
    response = client.get("/__cors_probe__", headers={"Origin": "http://127.0.0.1:3080"})
    assert response.status_code == 404, response.text
    assert response.headers.get("access-control-allow-origin") == "http://127.0.0.1:3080"


def test_allowlist_has_no_wildcard():
    """白名单永远是明确 origin，不带通配符。"""
    origins = _cors_allow_origins()
    assert origins, "白名单不能为空（留空等于把前端全拦下）"
    assert all("*" not in origin for origin in origins)
    assert "http://127.0.0.1:3080" in origins
    assert "http://localhost:5200" in origins


def test_origin_ports_are_configurable(monkeypatch):
    """端口来自环境变量：内核端口变了不用改代码。"""
    monkeypatch.setenv("LZH_CORS_ORIGIN_PORTS", "5200, 3080,4090")
    monkeypatch.delenv("LZH_CORS_ORIGINS", raising=False)
    origins = _cors_allow_origins()
    assert "http://127.0.0.1:4090" in origins
    assert "http://localhost:4090" in origins
    assert "http://127.0.0.1:3080" in origins
    # 空白与重复项不会产生重复 origin
    assert len(origins) == len(set(origins))


def test_extra_origins_only_loopback(monkeypatch):
    """LZH_CORS_ORIGINS 只收 http/https + 回环主机；通配符与外部 origin 一律丢弃。"""
    monkeypatch.setenv("LZH_CORS_ORIGIN_PORTS", "5200")
    monkeypatch.setenv(
        "LZH_CORS_ORIGINS",
        "http://127.0.0.1:9999,https://evil.example.com,*,http://localhost:8080/nested",
    )
    origins = _cors_allow_origins()
    assert "http://127.0.0.1:9999" in origins
    assert all("evil.example.com" not in origin for origin in origins)
    assert all("*" not in origin for origin in origins)


@pytest.mark.parametrize(
    "raw",
    ["*", "https://example.com", "http://10.0.0.5:3080", "ftp://127.0.0.1:3080", "http://127.0.0.1:3080/api", ""],
)
def test_normalize_origin_rejects_non_loopback(raw):
    """规范化函数对任何非回环输入都返回 None。"""
    assert _cors_normalize_origin(raw) is None


def test_normalize_origin_accepts_loopback_with_trailing_slash():
    """末尾斜杠会被规范化掉；显式端口保留。"""
    assert _cors_normalize_origin("http://127.0.0.1:3080/") == "http://127.0.0.1:3080"
    assert _cors_normalize_origin("http://localhost:3080") == "http://localhost:3080"
