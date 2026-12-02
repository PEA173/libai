"""
ADOPT-012 外部发现（仅合规公开 API）
- 复用现有 AgentReach 网络层思想 + 现有错误处理，不建重复 ranking/搜索系统
- 只允许：合规公开 API（Open Library 公开搜索、V2EX 公开热榜）
- 禁止：盗版站爬取/反爬绕过/登录绕过/zxtyz/shukuge
- 结果保留来源，处理空/超时/限流，离线可用
"""
import asyncio
import logging
import time
from typing import Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)
HTTP_TIMEOUT = 10.0


async def _fetch_openlibrary(query: str, count: int = 5) -> Dict:
    t0 = time.time()
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=True) as client:
            resp = await client.get("https://openlibrary.org/search.json", params={"q": query, "limit": count})
            if resp.status_code == 429:
                return {"source": "openlibrary", "results": [], "error": "rate_limited", "elapsed_ms": int((time.time()-t0)*1000)}
            resp.raise_for_status()
            data = resp.json()
            docs = data.get("docs", [])[:count]
            results = [{"title": d.get("title", ""), "author": ", ".join(d.get("author_name", []) or []), "year": d.get("first_publish_year"), "source": "openlibrary"} for d in docs]
            return {"source": "openlibrary", "results": results, "error": None, "elapsed_ms": int((time.time()-t0)*1000)}
    except Exception as e:
        return {"source": "openlibrary", "results": [], "error": str(e)[:200], "elapsed_ms": int((time.time()-t0)*1000)}


async def _fetch_v2ex_hot() -> Dict:
    t0 = time.time()
    try:
        # 复用 AgentReach 已有 V2EX 公开 API 思路（公开热榜 JSON，无需登录）
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            resp = await client.get("https://www.v2ex.com/api/topics/hot.json", headers={"User-Agent": "agent-reach/1.0"})
            if resp.status_code == 429:
                return {"source": "v2ex_hot", "results": [], "error": "rate_limited", "elapsed_ms": int((time.time()-t0)*1000)}
            resp.raise_for_status()
            topics = resp.json()[:5]
            results = [{"title": t.get("title", ""), "node": (t.get("node") or {}).get("title", ""), "source": "v2ex_hot"} for t in topics]
            return {"source": "v2ex_hot", "results": results, "error": None, "elapsed_ms": int((time.time()-t0)*1000)}
    except Exception as e:
        return {"source": "v2ex_hot", "results": [], "error": str(e)[:200], "elapsed_ms": int((time.time()-t0)*1000)}


async def external_discover(query: str, sources: Optional[List[str]] = None, count: int = 5) -> Dict:
    query = (query or "").strip()
    if not query:
        return {"query": "", "sources": [], "results": [], "errors": {}, "offline_ok": True}
    allowed = {"openlibrary", "v2ex_hot"}
    if not sources:
        sources = ["openlibrary"] if query else ["v2ex_hot"]
    sources = [s for s in sources if s in allowed]
    if not sources:
        return {"query": query, "sources": [], "results": [], "errors": {"_": "no_allowed_source"}, "offline_ok": True}
    tasks = []
    if "openlibrary" in sources:
        tasks.append(_fetch_openlibrary(query, count))
    if "v2ex_hot" in sources:
        # v2ex_hot 与 query 无关，作为灵感热榜补充
        tasks.append(_fetch_v2ex_hot())
    settled = await asyncio.gather(*tasks)
    results: List[Dict] = []
    errors: Dict[str, str] = {}
    for r in settled:
        if r.get("error"):
            errors[r["source"]] = r["error"]
        results.extend(r.get("results", []))
    return {"query": query, "sources": sources, "results": results, "errors": errors, "offline_ok": True}
