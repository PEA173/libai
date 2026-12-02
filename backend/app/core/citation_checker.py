"""C-12（T-400）：回答里的引用逐条回查 —— 文件路径 / URL。

背景（T-390 真机实测）：一次「检索 DeepSeek Harness 是什么」的回答给了 5 条来源路径，
4 条真、1 条假（`backend\ags\agents.md` 并不存在）。既有的 `unverified_claims`
只查「本轮有没有工具调用」这一层 —— **有工具调用 ≠ 引用都对**。本模块补上最后一层。

三条纪律（都是被实测逼出来的）：

1. **抽取保守**：只有当它出现在引用位（反引号 / 代码块 / 链接目标 / 「来源：」之后）
   才算引用。普通句子里的斜杠（he/she、a/b、2024/10/25、and/or）一律不当路径 ——
   宁可不查，也不要把正文里的普通斜杠说成"引用没找到"。
2. **回查不抛错**：连不上 / 超时 / 4xx / 5xx 一律归类，失败是结论，不是异常。
3. **有预算**：并发 ≤ 5、总预算 8 秒；超预算的条目按「没能核对上」归类
   （绝不猜它是"真的" —— 那是另一种撒谎）。

对外只给结论与短列表（total / verified / missing / unreachable），**不回传正文**。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

# 并发上限 / 总预算（硬指标：并发 5、预算 8 秒）
CITATION_CONCURRENCY = 5
CITATION_BUDGET_S = 8.0
# 单条 URL 的探活超时（HEAD，或对方不认 HEAD 时的 GET + Range 小请求）
CITATION_URL_TIMEOUT_S = 10.0
# 单次回答最多回查多少条：再多也是同一条结论，别让一份回答撑爆 done 事件
CITATION_MAX_ITEMS = 30

BUCKET_OK = "ok"
BUCKET_MISSING = "missing"
BUCKET_UNREACHABLE = "unreachable"

# ------------------------------------------------------------------ 抽取规则

# 代码块（三反引号围起来的块）：块内**整行就是一条路径 / URL** 才算引用
_FENCE_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
# 行内反引号：`backend/app/api/ai.py`
_INLINE_CODE_RE = re.compile(r"`([^`\n]{1,300})`")
# Markdown 链接目标：[来源](https://example.com/a)
_MD_LINK_RE = re.compile(r"\]\(\s*([^)\s]{1,300})\s*\)")
# 「来源：/ 路径：/ 文件：/ 详见：」之后的那一个 token
_MARKER_RE = re.compile(
    r"(?:来源|出处|路径|文件|位置|参见|参考|详见|source|file|path)\s*[:：]\s*([^\s]{1,300})",
    re.I,
)
# 裸 URL：http(s):// 本身就是强信号，正文任何位置都认（尾部标点后面统一剥掉）
_BARE_URL_RE = re.compile(r"https?://\S+")
# T-462：正文里裸写的路径（不在反引号 / 链接 / 「来源：」之后）。
# T-400 的保守口径不松动 —— 只在**扩展名落在源码 / 配置白名单**时才认：
# he/she、a/b、2024/10/25、and/or、HTTP 404/500 这些没有白名单扩展名，仍然一条都不抽。
# 为什么必须补这一条：真机 done 帧 citations={total:1,verified:1,missing:[]} 而回答点名的
# 两条路径里有一条是假的 —— 假的那条裸写在正文里，于是 missing=[]，界面不出「引用没找到」。
_CITATION_PATH_EXTS = frozenset({
    "py", "pyi", "ts", "tsx", "js", "jsx", "mjs", "cjs", "vue", "json", "jsonl",
    "md", "markdown", "yaml", "yml", "toml", "ini", "cfg", "conf", "txt", "csv",
    "log", "sql", "db", "html", "css", "scss", "less", "sh", "ps1", "bat", "cmd",
    "go", "rs", "java", "kt", "c", "h", "cpp", "hpp", "cs", "rb", "php", "xml", "lock", "env",
})
# 候选 token：允许汉字（本仓库真有 backend/app/不存在的模块.ts 这种路径）
_BARE_PATH_RE = re.compile(r"[A-Za-z0-9_.\-/\u4e00-\u9fff]{3,260}")
# 贴着 token 两端的汉字是句子，不是路径（"在backend/app/x.ts里" ⇒ "backend/app/x.ts"）
_CJK_EDGE_RE = re.compile(r"^[\u4e00-\u9fff]+|[\u4e00-\u9fff]+$")
# 两条路径被汉字连写（"backend/app/x.ts和ui-frontend/src/App.tsx"）：在后一条处切断，
# 只认前一条。判据是「汉字之后还有带 / 的 ASCII」——同一个路径段里的汉字
# （backend/app/不存在的模块.ts）后面没有 /，因此不会被切。
_CJK_JOIN_RE = re.compile(r"[\u4e00-\u9fff]+(?=[A-Za-z0-9_.\-/]*/)")
# 两端要剥掉的包裹字符（引号 / 反引号 / 句读 / 括号）
_TRAILING_JUNK = " \t`'\".,:;!?，。；：！？、）)】」》>]"


def _strip_wrapping(value: str) -> str:
    """去掉两端包裹的引号、反引号与标点（不碰中间：路径里的分隔符原样保留）。"""
    return (value or "").strip().strip(_TRAILING_JUNK).strip()


def looks_like_file_path(value: str) -> bool:
    """这段文字看起来是不是**文件路径**（保守判定，宁可错杀）。

    必须同时满足：有路径分隔符、最后一段带文件扩展名、没有空白、没有协议头、
    没有除盘符以外的冒号。于是 `he/she`、`a/b`、日期 `2024/10/25`、
    `and/or` 都不会被当成路径。
    """
    tok = _strip_wrapping(value)
    if not tok or len(tok) < 5 or len(tok) > 260:
        return False
    if "://" in tok or " " in tok or "\t" in tok:
        return False
    if "/" not in tok and "\\" not in tok:
        return False
    norm = tok.replace("\\", "/")
    if norm.startswith("//"):
        return False  # UNC / 协议相对链接，不当成本地路径
    if ":" in norm and not (len(norm) > 2 and norm[1] == ":" and norm[0].isalpha()):
        return False  # 冒号只允许出现在盘符上（C:/...）
    if any(ch in norm for ch in '*?"<>|,'):
        return False
    segments = [seg for seg in norm.split("/") if seg not in ("", ".")]
    if len(segments) < 2:
        return False
    last = segments[-1]
    if last.startswith("."):
        return False
    stem, dot, ext = last.rpartition(".")
    if not dot or not stem or not (1 <= len(ext) <= 8) or not ext.isalnum():
        return False  # 没有扩展名 ⇒ 不像文件（src/views、a/b 这类都不算）
    return True


def _push(items: List[Dict[str, str]], seen: set, kind: str, raw: str) -> None:
    """收一条引用（按 kind 校验、去重、保序、封顶）。"""
    if len(items) >= CITATION_MAX_ITEMS:
        return
    value = _strip_wrapping(raw)
    if not value:
        return
    if kind == "url":
        if not value.lower().startswith(("http://", "https://")) or len(value) > 300:
            return
        key = ("url", value)
    else:
        if not looks_like_file_path(value):
            return
        # 同一个文件的 / 与 \ 写法视为同一条（只回查一次）
        key = ("path", value.replace("\\", "/"))
    if key in seen:
        return
    seen.add(key)
    items.append({"kind": kind, "value": value})


def bare_path_citation(token: str) -> str:
    """正文里的一个 token 若「像源码 / 配置文件的路径」就返回它，否则空串（T-462）。

    三道闸门都不放松：① `looks_like_file_path` 的全套判定；② 扩展名必须落在白名单；
    ③ 不以 `/` 或 `.` 开头（那是绝对路径残片或省略号，不是正文里点名的引用）。
    """
    tok = _strip_cjk_edges(_strip_wrapping(token))
    join = _CJK_JOIN_RE.search(tok)
    if join:
        tok = _strip_cjk_edges(tok[: join.start()])
    if not tok or tok[0] in "/.":
        return ""
    if not looks_like_file_path(tok):
        return ""
    ext = tok.rsplit(".", 1)[-1]
    if not ext.isascii() or ext.lower() not in _CITATION_PATH_EXTS:
        return ""
    return tok


def _strip_cjk_edges(value: str) -> str:
    """剥掉贴着两端的汉字（"在backend/app/x.ts里" ⇒ "backend/app/x.ts"）。"""
    out = value or ""
    prev = None
    while prev != out:
        prev = out
        out = _CJK_EDGE_RE.sub("", out)
    return out


def extract_citations(answer: str) -> List[Dict[str, str]]:
    """从回答正文里抽出**看起来确实是引用**的路径与 URL（去重、保序、有上限）。

    返回 [{"kind": "path"|"url", "value": "..."}]，最多 CITATION_MAX_ITEMS 条。
    """
    text = answer or ""
    if not text.strip():
        return []

    items: List[Dict[str, str]] = []
    seen: set = set()

    # ① 代码块：整行就是一条路径 / URL（夹在代码中间的 token 不算 —— 那是代码不是引用）
    for fence in _FENCE_RE.finditer(text):
        for line in fence.group(1).splitlines():
            token = line.strip()
            if not token or " " in token:
                continue
            _push(items, seen, "url", token)
            _push(items, seen, "path", token)

    prose = _FENCE_RE.sub(" ", text)

    # ② 行内反引号
    for m in _INLINE_CODE_RE.finditer(prose):
        _push(items, seen, "url", m.group(1))
        _push(items, seen, "path", m.group(1))

    # ③ Markdown 链接目标
    for m in _MD_LINK_RE.finditer(prose):
        _push(items, seen, "url", m.group(1))
        _push(items, seen, "path", m.group(1))

    # ④ 「来源：」这类引用位之后的那一个 token
    for m in _MARKER_RE.finditer(prose):
        _push(items, seen, "url", m.group(1))
        _push(items, seen, "path", m.group(1))

    # ⑤ 裸 URL（http(s):// 本身就是强信号）
    for m in _BARE_URL_RE.finditer(prose):
        _push(items, seen, "url", m.group(0))

    # ⑥ 正文里裸写的路径（T-462）：只认白名单扩展名，普通斜杠照样一条不抽
    for m in _BARE_PATH_RE.finditer(prose):
        _push(items, seen, "path", bare_path_citation(m.group(0)))

    return items


# ------------------------------------------------------------------ 回查

def default_roots() -> List[Path]:
    """路径解析根：仓库根 → backend（工作区根）→ 数据目录 → 当前工作目录。"""
    roots: List[Path] = []
    try:
        from app.core import paths as _paths

        for candidate in (_paths.REPO_ROOT, _paths.ROOT_DIR, _paths.DATA_DIR):
            if candidate:
                roots.append(Path(candidate))
    except Exception as e:  # noqa: BLE001 - 拿不到工作区根也要能跑（退到 cwd）
        logger.warning("[citations] 取工作区根失败，退到当前目录: %s", e)
    try:
        roots.append(Path(os.getcwd()))
    except OSError as e:
        logger.debug("[citations] 当前目录不可用，跳过: %s", e)
    out: List[Path] = []
    for root in roots:
        try:
            resolved = root.resolve()
        except OSError:
            continue
        if resolved not in out:
            out.append(resolved)
    return out


def resolve_candidates(value: str, roots: Sequence[Path]) -> List[Path]:
    """一条路径可能在哪些位置找（绝对路径就是它自己）。"""
    raw = (value or "").strip()
    if not raw:
        return []
    try:
        direct = Path(raw.replace("\\", os.sep))
    except (OSError, ValueError):
        return []
    if direct.is_absolute():
        return [direct]
    return [Path(root) / direct for root in roots]


def _path_exists(value: str, roots: Sequence[Path]) -> bool:
    for candidate in resolve_candidates(value, roots):
        try:
            if os.path.exists(str(candidate)):
                return True
        except OSError:
            continue
    return False


async def _probe_url(url: str, timeout_s: float) -> Optional[str]:
    """URL 探活：可达返回 None，否则返回原因串（**绝不抛错**）。

    HEAD 优先（省流量）；对方不认 HEAD（405/501）或直接断连时，退到
    GET + Range: bytes=0-0 的小请求。
    """
    import httpx

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_s, connect=min(timeout_s, 5.0)),
            follow_redirects=True,
        ) as client:
            try:
                resp = await client.head(url)
                if resp.status_code in (405, 501):
                    resp = await client.get(url, headers={"Range": "bytes=0-0"})
            except httpx.HTTPError:
                resp = await client.get(url, headers={"Range": "bytes=0-0"})
            if 200 <= resp.status_code < 400:
                return None
            return "http_%d" % resp.status_code
    except Exception as e:  # noqa: BLE001 - 连不上 / 解析失败都是「不可达」
        logger.info("[citations] URL 探活失败: %s (%s)", url[:120], type(e).__name__)
        return "connect_error"


def empty_report() -> Dict[str, Any]:
    """没有任何引用时的结论（结构不变，前端不必判空）。"""
    return {"total": 0, "verified": 0, "missing": [], "unreachable": []}


async def check_citations(
    answer: str,
    *,
    roots: Optional[Sequence[Path]] = None,
    budget_s: float = CITATION_BUDGET_S,
    concurrency: int = CITATION_CONCURRENCY,
    url_timeout_s: float = CITATION_URL_TIMEOUT_S,
    url_probe: Optional[Callable[[str, float], Awaitable[Optional[str]]]] = None,
    exists_probe: Optional[Callable[[str, Sequence[Path]], bool]] = None,
) -> Dict[str, Any]:
    """抽取 + 逐条回查，返回 done 事件里的 citations 结论。

    结构恒为 {"total", "verified", "missing": [], "unreachable": []}；
    任何失败都归进 missing / unreachable，**不抛错、不打断回答**。
    """
    try:
        items = extract_citations(answer)
    except Exception as e:  # noqa: BLE001 - 抽取是旁路
        logger.warning("[citations] 抽取异常（按无引用处理）: %s", e)
        return empty_report()
    if not items:
        return empty_report()

    resolve_roots = list(roots) if roots is not None else default_roots()
    probe = url_probe or _probe_url
    exists = exists_probe or _path_exists
    budget = max(0.0, float(budget_s))
    # 截止时刻必须在第一次 await 之前取：预算算的是这一整段回查的墙钟时间
    deadline = time.monotonic() + budget
    sem = asyncio.Semaphore(max(1, int(concurrency)))
    results: Dict[int, str] = {}

    async def _one(idx: int, item: Dict[str, str]) -> None:
        async with sem:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                results[idx] = BUCKET_UNREACHABLE  # 超预算 ⇒ 没能核对上，不猜它真
                return
            try:
                if item["kind"] == "path":
                    ok = await asyncio.to_thread(exists, item["value"], resolve_roots)
                    results[idx] = BUCKET_OK if ok else BUCKET_MISSING
                else:
                    reason = await probe(item["value"], min(url_timeout_s, remaining))
                    results[idx] = BUCKET_OK if reason is None else BUCKET_UNREACHABLE
            except asyncio.CancelledError:
                results.setdefault(idx, BUCKET_UNREACHABLE)
                raise
            except Exception as e:  # noqa: BLE001 - 单条失败也只是结论
                logger.info(
                    "[citations] 回查异常: %s (%s)", item["value"][:120], type(e).__name__
                )
                results[idx] = (
                    BUCKET_MISSING if item["kind"] == "path" else BUCKET_UNREACHABLE
                )

    tasks = [asyncio.ensure_future(_one(idx, item)) for idx, item in enumerate(items)]
    try:
        # 第二层保险：整体也不许超过预算（每条内部已按截止时刻自我了断）
        await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True), timeout=budget + 0.5
        )
    except asyncio.TimeoutError:
        logger.warning("[citations] 回查超出预算 %.1fs，未完成的按「没能核对上」归类", budget)
        for task in tasks:
            if not task.done():
                task.cancel()

    missing: List[str] = []
    unreachable: List[str] = []
    verified = 0
    for idx, item in enumerate(items):
        bucket = results.get(idx, BUCKET_UNREACHABLE)
        if bucket == BUCKET_OK:
            verified += 1
        elif bucket == BUCKET_MISSING:
            missing.append(item["value"])
        else:
            unreachable.append(item["value"])
    return {
        "total": len(items),
        "verified": verified,
        "missing": missing,
        "unreachable": unreachable,
    }
