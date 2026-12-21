"""代理环境变量清洗：httpx 解析不了的 NO_PROXY 条目不得拖死整组路由/云端连接池。

实证（2026-12-20 沙箱）：NO_PROXY 含 ``[::1]``（curl 合法写法）时，
httpx.AsyncClient(trust_env=True) 在构造期抛 InvalidURL: Invalid port: ':1]'。
后果不是"某个请求失败"，而是：
- 模块级建 client 的 crawler_simple 导入失败 ⇒ ranking / ranking_search
  两组路由整组没挂上（health degraded）；
- llm_helper 云端连接池后台升级失败 ⇒ 云端模型悄悄退回直连。

清洗口径：只剔除 httpx 无法解析的方括号 IPv6 条目（``[::1]`` / ``[fd8b::1]``），
其余条目逐字保留；``::1`` 裸写 httpx 能解析，保留。改的是本进程 os.environ，
子进程继承清洗后的值（本机回环本来就该直连，剔除不改变实际路由：
localhost/127.0.0.1 条目仍在）。
"""

from __future__ import annotations

import os


def sanitize_no_proxy_value(value: str) -> str:
    """剔除方括号 IPv6 条目，其余原样保留（顺序不变）。"""
    parts = [p.strip() for p in str(value or "").split(",")]
    kept = [p for p in parts if p and not (p.startswith("[") and "]" in p)]
    return ",".join(kept)


def sanitize_no_proxy_env() -> bool:
    """清洗本进程 NO_PROXY/no_proxy；有改动返回 True。幂等。"""
    changed = False
    for key in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(key)
        if raw is None:
            continue
        cleaned = sanitize_no_proxy_value(raw)
        if cleaned != raw:
            os.environ[key] = cleaned
            changed = True
    return changed
