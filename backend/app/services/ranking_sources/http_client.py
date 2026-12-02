"""http_client.py — 榜单适配器共享 HTTP 重试客户端（禁用系统代理 + TLS 断链重试）。"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def fetch_with_retry(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    params: Optional[Dict[str, Any]] = None,
    timeout: float = 20.0,
    retries: int = 3,
    backoff: float = 0.8,
) -> httpx.Response:
    """发起 GET 请求并在瞬态网络/SSL EOF/5xx 时按退避重试。

    第二次起强制附加 ``Connection: close``，避开上游关闭半连接引起的
    ``[SSL: UNEXPECTED_EOF_WHILE_READING]`` 复现。
    """
    attempts = max(1, int(retries))
    last_exc: Optional[BaseException] = None
    last_resp: Optional[httpx.Response] = None

    for attempt in range(1, attempts + 1):
        req_headers = dict(headers or {})
        if attempt >= 2:
            req_headers["Connection"] = "close"
        try:
            with httpx.Client(trust_env=False, timeout=timeout, follow_redirects=True) as client:
                resp = client.get(url, params=params, headers=req_headers)
            if resp.status_code not in _RETRYABLE_STATUS_CODES or attempt == attempts:
                return resp
            last_resp = resp
            logger.warning(
                "[ranking_http] %s 返回状态 %s，第 %d/%d 次重试前退避",
                url, resp.status_code, attempt, attempts,
            )
        except httpx.HTTPError as exc:
            last_exc = exc
            if attempt == attempts:
                raise
            logger.warning(
                "[ranking_http] %s 请求异常（%s），第 %d/%d 次重试前退避",
                url, exc, attempt, attempts,
            )
        time.sleep(backoff * attempt)

    if last_resp is not None:
        return last_resp
    assert last_exc is not None
    raise last_exc
