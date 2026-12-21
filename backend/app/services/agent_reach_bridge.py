"""
Agent-Reach 桥接服务 — 将 Agent-Reach 的各渠道能力注册为全局 AI 工具。

Agent-Reach 是能力层(capability layer)，负责选型/安装/体检/路由。
本模块通过直接导入 agent_reach 包 + 调用上游工具(subprocess/HTTP)实现渠道能力。
"""
import os
import sys
import json
import shutil
import subprocess
import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app.core import locality

logger = logging.getLogger(__name__)

# ── 路径注入 ──────────────────────────────────────────────────────────
_VENDOR_DIR = Path(__file__).resolve().parents[3] / "vendor" / "agent-reach"
if str(_VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(_VENDOR_DIR))

_RDT_DIR = Path(__file__).resolve().parents[3] / "vendor" / "rdt-cli"
if str(_RDT_DIR) not in sys.path:
    sys.path.insert(0, str(_RDT_DIR))

# 把 Python Scripts 目录加入 PATH，使 twitter/yt-dlp 等命令可被发现
_PYTHON_SCRIPTS = Path(sys.executable).parent / "Scripts"
if _PYTHON_SCRIPTS.exists() and str(_PYTHON_SCRIPTS) not in os.environ.get("PATH", ""):
    os.environ["PATH"] = str(_PYTHON_SCRIPTS) + os.pathsep + os.environ.get("PATH", "")

# 渠道配置目录固定落在软件目录内（审计 A3；原来是 ~/.agent-reach，模块顶层就 mkdir）
_REACH_CONFIG_DIR = locality.agent_reach_dir()

_JINA_READER_BASE = "https://r.jina.ai"
_V2EX_API_BASE = "https://www.v2ex.com/api"
_XUEQIU_API_BASE = "https://stock.xueqiu.com"
_HTTP_TIMEOUT = 30


def _is_available(cmd: str) -> bool:
    return shutil.which(cmd) is not None


async def _run_subprocess(cmd: List[str], timeout: int = 60) -> str:
    """运行子进程并返回 stdout，UTF-8 解码。"""
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        result = stdout.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace").strip()
            return f"[错误] 命令执行失败(returncode={proc.returncode}): {err or result}"
        return result
    except FileNotFoundError:
        return f"[错误] 命令不存在: {cmd[0]}。请先安装该工具。"
    except asyncio.TimeoutError:
        return f"[错误] 命令超时({timeout}s): {' '.join(cmd)}"
    except Exception as e:
        return f"[错误] {e}"


# ── 渠道工具函数 ──────────────────────────────────────────────────────

async def web_read(url: str) -> str:
    """通过 Jina Reader 读取任意网页，返回 Markdown 全文。"""
    url = url.strip()
    if not url:
        return "[错误] URL 不能为空"
    jina_url = f"{_JINA_READER_BASE}/{url}"
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            resp = await client.get(jina_url, follow_redirects=True)
            resp.raise_for_status()
            return resp.text[:20000]
    except Exception as e:
        return f"[错误] 读取网页失败: {e}"


async def youtube_transcript(url: str, lang: str = "zh") -> str:
    """通过 yt-dlp 提取 YouTube 视频字幕。"""
    url = url.strip()
    if not url:
        return "[错误] URL 不能为空"
    import tempfile
    # 字幕临时目录固定落在软件目录内（审计 A8）
    temp_dir = Path(tempfile.mkdtemp(prefix="yt_sub_", dir=str(locality.tmp_dir())))
    if _is_available("yt-dlp"):
        cmd = ["yt-dlp", "--write-sub", "--write-auto-sub", "--sub-lang", lang, "--skip-download", "--sub-format", "vtt", "-o", str(temp_dir / "sub"), url]
    else:
        cmd = [sys.executable, "-m", "yt_dlp", "--write-sub", "--write-auto-sub", "--sub-lang", lang, "--skip-download", "--sub-format", "vtt", "-o", str(temp_dir / "sub"), url]
    result = await _run_subprocess(cmd, timeout=90)
    transcripts = []
    if temp_dir.exists():
        for f in temp_dir.glob("*.vtt"):
            try:
                content = f.read_text(encoding="utf-8", errors="replace")
                lines = [l for l in content.splitlines() if l and not l.startswith("WEBVTT") and "-->" not in l]
                transcripts.append("\n".join(lines))
            except Exception as exc:
                logger.debug("[agent_reach_bridge] Suppressed: %s", exc)
            f.unlink(missing_ok=True)
        if not any(temp_dir.iterdir()):
            temp_dir.rmdir()
    if transcripts:
        return "\n---\n".join(transcripts)[:20000]
    return result[:20000] if result else "[信息] 未找到字幕"


# ── B站搜索(wbi 签名 + buvid cookie) ─────────────────────────────────

# wbi 混入 key 算法各参数
_WBI_IMG_KEY = ""
_WBI_SUB_KEY = ""
_WBI_MIXIN_KEY = ""
_BILIBILI_BVID = ""
_WBI_MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]


def _get_mixin_key(orig_a: str, orig_b: str) -> str:
    """计算 wbi mixin key（B站签名混入 key）。"""
    a = orig_a + orig_b
    b = [0] * 64
    for i in range(len(a)):
        b[i] = a[i]
    mixin_key = ""
    for i in range(64):
        mixin_key += b[_WBI_MIXIN_KEY_ENC_TAB[i]]
    return mixin_key[:32]


async def _get_wbi_keys(client: httpx.AsyncClient) -> None:
    """通过 /x/web-interface/nav 获取 wbi img/sub key 并计算 mixin key。"""
    global _WBI_IMG_KEY, _WBI_SUB_KEY, _WBI_MIXIN_KEY
    try:
        resp = await client.get(
            "https://api.bilibili.com/x/web-interface/nav",
            headers={"User-Agent": _BILI_UA, "Referer": "https://www.bilibili.com/"},
        )
        data = resp.json()
        wbi_img = (data.get("data") or {}).get("wbi_img") or {}
        img_url = wbi_img.get("img_url", "")
        sub_url = wbi_img.get("sub_url", "")
        if not img_url or not sub_url:
            return
        _WBI_IMG_KEY = img_url.rsplit("/", 1)[-1].split(".")[0]
        _WBI_SUB_KEY = sub_url.rsplit("/", 1)[-1].split(".")[0]
        if _WBI_IMG_KEY and _WBI_SUB_KEY:
            _WBI_MIXIN_KEY = _get_mixin_key(_WBI_IMG_KEY, _WBI_SUB_KEY)
    except Exception:
        _WBI_MIXIN_KEY = ""


def _wbi_sign(params: dict) -> dict:
    """对参数加 wts 时间戳后进行 wbi 签名。"""
    import time as _time
    import urllib.parse
    from hashlib import md5
    if not _WBI_MIXIN_KEY:
        return params
    params = dict(params)
    params["wts"] = int(_time.time())
    # 过滤 value 为空的参数
    params = {k: v for k, v in params.items() if v != ""}
    items = sorted(params.items())
    query = urllib.parse.urlencode(items)
    params["w_rid"] = md5((query + _WBI_MIXIN_KEY).encode("utf-8")).hexdigest()
    return params


def _clean_search_keyword(query: str) -> str:
    """去除用户话术中的指令前缀，尽量提取真正的搜索关键词。

    修复要点：
    - 优先按平台关键词（b站/bilibili/哔哩）抽取后缀，避免“的/内容”等泛词把真实关键词覆盖；
    - 剥离“关于...的内容/的视频”等包裹结构，提取核心实体；
    - 兼容“网址/官网/链接”等 URL 意图，保留原信号供上游 fallback 识别。
    """
    import re
    q = query.strip()
    if not q:
        return q

    # 1) 若包含 URL，优先抽取可搜索实体；兜底返回非 URL 文本
    #    例: "给我一下B站网址 https://www.bilibili.com" -> 忽略 URL，仍按平台后缀处理
    q_no_url = re.sub(r'https?://\S+', ' ', q).strip()
    work = q_no_url if q_no_url else q

    # 2) 按平台关键词抽取后缀（取最靠后的平台命中）
    lower = work.lower()
    platforms = ["b站", "b 站", "bilibili", "哔哩"]
    plat_pos = -1
    plat_len = 0
    for p in platforms:
        idx = lower.rfind(p)
        if idx >= 0 and idx + len(p) > plat_pos + plat_len:
            plat_pos = idx
            plat_len = len(p)
    if plat_pos >= 0:
        suffix = work[plat_pos + plat_len:].strip()
        # 平台后缀为空时（如单独 "B站"），保留原 query 供上游判断
        if not suffix:
            # 尝试从原句抽取“关于X”结构
            m = re.search(r'关于\s*(.+?)\s*(?:的内容|的视频|的链接)?\s*$', work)
            if m:
                cand = m.group(1).strip(" :：;；，,。!！?？\"'“”‘’")
                if cand:
                    return cand
            return work.strip()
        work = suffix
    # 3) 反复剥离句首噪声词（搜索 / 关于 / 帮我 / 请 / 一下 等）
    #    注意：不把“的”作为首词强行剥离，避免把“关于三体”误伤，但尾部会处理
    leading = [
        r'^搜索\s*',
        r'^搜一下\s*',
        r'^找一下\s*',
        r'^查一下\s*',
        r'^帮我\s*',
        r'^请\s*',
        r'^一下\s*',
        r'^关于\s*',
        r'^推荐\s*',
        r'^[：:\s]+',
    ]
    prev = None
    while prev != work:
        prev = work
        for pat in leading:
            work = re.sub(pat, '', work, flags=re.IGNORECASE)
        work = work.strip(" :：;；，,。!！?？\"'“”‘’")
    # 4) 剥离尾部包裹词： "的内容" / "的视频" / "的链接" / "内容"
    #    先处理最长的尾缀，避免残留
    work = re.sub(r'的内容\s*$', '', work).strip()
    work = re.sub(r'的视频\s*$', '', work).strip()
    work = re.sub(r'的链接\s*$', '', work).strip()
    # 5) 若 work 为泛词（网址/官网/链接/内容/视频 等）且原句包含“关于X”，则回填 X
    generic = {"", "网址", "官网", "链接", "地址", "内容", "视频", "推荐", "搜索"}
    if work in generic or work.lower() in {g.lower() for g in generic}:
        # 尝试从原始 q（含平台前）的“关于X”抽取
        m = re.search(r'关于\s*(.+?)\s*(?:的内容|的视频|的链接|的)?\s*$', q)
        if m:
            cand = m.group(1).strip(" :：;；，,。!！?？\"'“”‘’")
            # 去掉 cand 里残留的平台词
            cand = re.sub(r'^(b站|b 站|bilibili|哔哩)\s*', '', cand, flags=re.IGNORECASE).strip()
            if cand and cand not in generic and cand.lower() not in {g.lower() for g in generic} and len(cand) >= 2:
                return cand
        # 若仍为泛词，返回泛词本身（供上游 URL 意图识别 fallback），或原句
        # 对于纯 URL 意图（“给我一下B站网址”），保留“网址”信号，上游会补官网 URL
        if work in {"网址", "官网", "链接", "地址"}:
            return work
        # 对于“内容”等泛化搜索，返回原句避免空
        return work or q.strip()
    # 6) 兜底：若剥离后为空，返回原句
    return work.strip() or q.strip()


_BILI_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


async def bilibili_search(query: str, count: int = 10) -> str:
    """搜索 B站视频。优先使用 bili-cli，回退到 wbi 签名后的搜索 API。

    URL 意图增强：当用户意图为“给我B站网址/官网/链接”时，直接返回官网入口，
    避免仅搜索“网址”视频导致答非所问；该分支仍保留结构化结果便于 Agent 注入。
    """
    raw_query = query.strip()
    keyword = _clean_search_keyword(query)
    if not keyword:
        return "[错误] 搜索关键词不能为空"

    # ── URL 意图直达（平台 + 网址/官网/链接/地址） ──────────────────
    _url_terms = ["网址", "官网", "链接", "地址"]
    _has_url_intent = any(t in raw_query for t in _url_terms) or "url" in raw_query.lower() or "homepage" in raw_query.lower()
    _has_platform = any(p in raw_query.lower() for p in ["b站", "b 站", "bilibili", "哔哩"])
    _url_generic = {"网址", "官网", "链接", "地址"}
    if keyword in _url_generic and _has_platform and _has_url_intent:
        return (
            "B站官网: https://www.bilibili.com\n"
            "B站搜索页: https://search.bilibili.com\n"
            "B站热门榜: https://www.bilibili.com/v/popular/rank/all\n"
            f"说明: 用户请求“{raw_query}”的官网链接如上。"
        )

    # ── 平台名裸查询（B站 / B站搜索）→ 回退为“热门”搜索 + 官网 ────────
    _platform_generic = {"b站", "b 站", "bilibili", "哔哩", "哔哩哔哩", "b站搜索", "b 站搜索", "bilibili搜索", "找b站", "找b 站", "找B站", "找B 站"}
    _site_prefix = None
    if keyword.lower() in {s.lower() for s in _platform_generic} or raw_query.strip().lower() in {s.lower() for s in _platform_generic}:
        _site_prefix = (
            "B站官网: https://www.bilibili.com\n"
            "B站搜索页: https://search.bilibili.com\n"
        )
        keyword = "热门"

    # 正常分支继续，_site_prefix 会在结果前拼接
    _pending_site_prefix = _site_prefix
    if _is_available("bili"):
        result = await _run_subprocess(["bili", "search", keyword, "-n", str(count)], timeout=30)
        final = result[:20000]
        if _pending_site_prefix:
            final = _pending_site_prefix + "\n" + final
        return final
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT, follow_redirects=True, trust_env=False) as client:
            # 先通过 SPI 接口获取 buvid cookie，否则搜索接口会返回 412 风控
            try:
                _spi = await client.get(
                    "https://api.bilibili.com/x/frontend/finger/spi",
                    headers={"User-Agent": _BILI_UA, "Referer": "https://www.bilibili.com/"},
                )
                _spi_d = (_spi.json().get("data") or {})
                for _cn, _cv in (("buvid3", _spi_d.get("b_3")), ("buvid4", _spi_d.get("b_4"))):
                    if _cv:
                        client.cookies.set(_cn, _cv, domain=".bilibili.com")
            except Exception as exc:
                logger.debug("[agent_reach_bridge] Suppressed: %s", exc)
            if not _WBI_MIXIN_KEY:
                await _get_wbi_keys(client)
            params = {
                "search_type": "video",
                "keyword": keyword,
                "page_size": count,
                "page": 1,
            }
            params = _wbi_sign(params)
            resp = await client.get(
                "https://api.bilibili.com/x/web-interface/search/type",
                params=params,
                headers={
                    "User-Agent": _BILI_UA,
                    "Referer": "https://search.bilibili.com/all",
                    "Origin": "https://search.bilibili.com",
                },
            )
            data = resp.json()
            if data.get("code") != 0:
                code = data.get("code")
                msg = data.get("message", "未知错误")
                if code in (-412, 412):
                    return f"[错误] B站搜索被风控(412)，请刷新后重试或稍后再试"
                return f"[错误] B站搜索失败({code}): {msg}"
            results = []
            for item in (data.get("data", {}).get("result", []))[:count]:
                title = item.get("title", "").replace('<em class="keyword">', "").replace("</em>", "")
                results.append(
                    f"- {title}\n  链接: https://www.bilibili.com/video/{item.get('bvid', '')}\n"
                    f"  播放: {item.get('play', 0)}  弹幕: {item.get('video_review', 0)}  时长: {item.get('duration', '')}"
                )
            body = "\n".join(results) if results else "[信息] 无搜索结果"
            if _pending_site_prefix:
                body = _pending_site_prefix + "\n" + body
            return body
    except Exception as e:
        return f"[错误] B站搜索失败: {e}"


async def v2ex_hot() -> str:
    """获取 V2EX 热门主题。"""
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            resp = await client.get(f"{_V2EX_API_BASE}/topics/hot.json", headers={"User-Agent": "agent-reach/1.0"})
            resp.raise_for_status()
            topics = resp.json()
            results = []
            for t in topics[:20]:
                results.append(f"- {t.get('title', '')}\n  节点: {t.get('node', {}).get('title', '')}  回复: {t.get('replies', 0)}\n  链接: https://www.v2ex.com/t/{t.get('id', '')}")
            return "\n".join(results) if results else "[信息] 无热门主题"
    except Exception as e:
        return f"[错误] 获取 V2EX 热门失败: {e}"


async def xueqiu_stock(stock_code: str) -> str:
    """查询雪球股票行情。"""
    stock_code = stock_code.strip()
    if not stock_code:
        return "[错误] 股票代码不能为空"
    symbol = stock_code if stock_code.startswith(("SH", "SZ", "sh", "sz")) else f"SH{stock_code}"
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            resp = await client.get(
                f"{_XUEQIU_API_BASE}/v5/stock/quote.json",
                params={"symbol": symbol, "extend": "detail"},
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://xueqiu.com"},
            )
            data = resp.json()
            quote = data.get("data", {}).get("quote", {})
            if not quote:
                return f"[信息] 未找到股票: {stock_code}"
            return (
                f"股票: {quote.get('name', '')} ({quote.get('symbol', '')})\n"
                f"当前价: {quote.get('current', 'N/A')}  涨跌幅: {quote.get('percent', 'N/A')}%\n"
                f"最高: {quote.get('high', 'N/A')}  最低: {quote.get('low', 'N/A')}\n"
                f"成交量: {quote.get('volume', 'N/A')}  成交额: {quote.get('amount', 'N/A')}\n"
                f"市盈率: {quote.get('pe_ttm', 'N/A')}  市值: {quote.get('market_capital', 'N/A')}"
            )
    except Exception as e:
        return f"[错误] 查询雪球股票失败: {e}"


async def rss_read(feed_url: str) -> str:
    """读取 RSS/Atom 订阅源。"""
    feed_url = feed_url.strip()
    if not feed_url:
        return "[错误] RSS URL 不能为空"
    try:
        import feedparser
    except ImportError:
        return "[错误] feedparser 组件缺失，请在设置/健康页补齐或重装"
    try:
        feed = feedparser.parse(feed_url)
        if not feed.entries:
            return "[信息] RSS 源无内容"
        results = []
        for entry in feed.entries[:15]:
            title = entry.get("title", "")
            link = entry.get("link", "")
            summary = entry.get("summary", "")[:200]
            results.append(f"- {title}\n  链接: {link}\n  摘要: {summary}")
        header = f"RSS源: {feed.feed.get('title', '未知')}\n\n"
        return header + "\n".join(results)
    except Exception as e:
        return f"[错误] 读取 RSS 失败: {e}"


async def exa_search(query: str, count: int = 10) -> str:
    """通过 Exa 进行全网语义搜索。"""
    query = query.strip()
    if not query:
        return "[错误] 搜索关键词不能为空"
    if _is_available("mcporter"):
        result = await _run_subprocess(["mcporter", "search", query, "-n", str(count)], timeout=30)
        return result[:20000]
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            resp = await client.get(
                "https://s.jina.ai/",
                params={"q": query, "num": count},
                headers={"User-Agent": "Mozilla/5.0"},
            )
            resp.raise_for_status()
            return resp.text[:20000]
    except Exception as e:
        return f"[错误] 全网搜索失败: {e}"


def normalize_github_repo(repo: str) -> str:
    """归一化 GitHub 仓库引用 → owner/repo。

    接受完整 URL（可带 .git 后缀、/tree/xx、?参数）、owner/repo、owner/repo.git。
    GitHub API 对带 .git 的路径一律 404——不归一化就是把存在的仓库误报成不存在。
    """
    import re

    repo = (repo or "").strip()
    m = re.search(
        r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?(?:[/?#].*)?$",
        repo, re.IGNORECASE,
    )
    if m:
        repo = m.group(1)
    repo = repo.strip().rstrip("/")
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    return repo.strip("/")


async def github_view(repo: str) -> str:
    """查看 GitHub 仓库信息。

    仓库存在性以 **git ls-remote** 为权威复核：GitHub API 受限流/路径格式影响
    可能 404，但 git 协议可达就是真的存在——绝不再把在线仓库误报为不存在。
    """
    import re

    repo = normalize_github_repo(repo)
    if not repo or repo.count("/") != 1:
        return "[错误] 未找到有效 GitHub 仓库名（需要 owner/repo 或仓库 URL）"
    if _is_available("gh"):
        result = await _run_subprocess(["gh", "repo", "view", repo], timeout=30)
        if not result.startswith("[错误]"):
            return result[:20000]
    try:
        async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
            resp = await client.get(f"https://api.github.com/repos/{repo}", headers={"User-Agent": "Mozilla/5.0"})
            resp.raise_for_status()
            data = resp.json()
            return (
                f"仓库: {data.get('full_name', '')}\n"
                f"描述: {data.get('description', 'N/A')}\n"
                f"Stars: {data.get('stargazers_count', 0)}  Forks: {data.get('forks_count', 0)}\n"
                f"语言: {data.get('language', 'N/A')}\n"
                f"链接: {data.get('html_url', '')}\n"
                f"创建: {data.get('created_at', '')}  更新: {data.get('updated_at', '')}"
            )
    except Exception as e:
        # API 失败 ≠ 仓库不存在：git ls-remote 复核（git 协议可达 = 仓库真实存在且可克隆）
        probe = await _run_subprocess(
            ["git", "ls-remote", "--heads", f"https://github.com/{repo}.git"], timeout=40
        )
        if not probe.startswith("[错误]") and probe:
            heads = [ln for ln in probe.splitlines() if ln.strip()][:5]
            return (
                f"[GitHub API 不可达（{type(e).__name__}），但 git 协议复核**仓库存在且可克隆**]\n"
                f"仓库: {repo}\n链接: https://github.com/{repo}\n"
                f"分支（前 {len(heads)} 个）:\n" + "\n".join(
                    ln.split("\t", 1)[1].replace("refs/heads/", "  - ") if "\t" in ln else f"  - {ln}"
                    for ln in heads
                )
            )
        return f"[错误] 查看 GitHub 仓库失败: {e}（git ls-remote 复核也不可达——仓库可能确不存在/为私有）"


async def agent_reach_doctor() -> str:
    """运行 Agent-Reach doctor 诊断，返回各渠道健康状态。"""
    try:
        from agent_reach.channels import get_all_channels
        channels = get_all_channels()
        results = []
        for ch in channels:
            try:
                status, msg = ch.check()
                icon = {"ok": "[OK]", "warn": "[!]", "off": "[-]", "error": "[X]"}.get(status, "[?]")
                results.append(f"{icon} {ch.name}: {msg}")
            except Exception as e:
                results.append(f"[X] {ch.name}: 检查失败 - {e}")
        return "\n".join(results)
    except Exception as e:
        return f"[错误] doctor 诊断失败: {e}"


# ── Twitter 渠道 ──────────────────────────────────────────────────────

async def twitter_read(url: str) -> str:
    """读取单条推文内容。需要配置 TWITTER_AUTH_TOKEN 和 TWITTER_CT0 环境变量。"""
    url = url.strip()
    if not url:
        return "[错误] URL 不能为空"
    if not _is_available("twitter"):
        return "[错误] twitter-cli 组件缺失，请在设置/健康页补齐或重装"
    token = os.environ.get("TWITTER_AUTH_TOKEN")
    ct0 = os.environ.get("TWITTER_CT0")
    if not token or not ct0:
        return "[错误] Twitter 未配置 Cookie。请在设置中配置 TWITTER_AUTH_TOKEN 和 TWITTER_CT0"
    result = await _run_subprocess(["twitter", "read", url], timeout=30)
    return result[:20000]


async def twitter_search(query: str, count: int = 10) -> str:
    """搜索 Twitter/X 推文。需要配置 TWITTER_AUTH_TOKEN 和 TWITTER_CT0。"""
    query = query.strip()
    if not query:
        return "[错误] 搜索关键词不能为空"
    if not _is_available("twitter"):
        return "[错误] twitter-cli 组件缺失，请在设置/健康页补齐或重装"
    token = os.environ.get("TWITTER_AUTH_TOKEN")
    ct0 = os.environ.get("TWITTER_CT0")
    if not token or not ct0:
        return "[错误] Twitter 未配置 Cookie。请在设置中配置 TWITTER_AUTH_TOKEN 和 TWITTER_CT0"
    result = await _run_subprocess(["twitter", "search", query, "-n", str(count)], timeout=30)
    return result[:20000]


# ── Reddit 渠道(rdt-cli via python -m rdt_cli) ───────────────────────

async def _run_rdt(args: List[str], timeout: int = 30) -> str:
    """运行 rdt-cli 命令(通过 python -m rdt_cli)。"""
    cmd = [sys.executable, "-m", "rdt_cli"] + args
    return await _run_subprocess(cmd, timeout=timeout)


async def reddit_search(query: str, count: int = 10) -> str:
    """搜索 Reddit 帖子。需要先运行 rdt login 登录。"""
    query = query.strip()
    if not query:
        return "[错误] 搜索关键词不能为空"
    result = await _run_rdt(["search", query, "-l", str(count)], timeout=30)
    return result[:20000]


async def reddit_read(post_id: str) -> str:
    """读取 Reddit 帖子内容及评论。输入: post_id(帖子ID或完整链接)。"""
    post_id = post_id.strip()
    if not post_id:
        return "[错误] post_id 不能为空"
    result = await _run_rdt(["read", post_id], timeout=30)
    return result[:20000]


async def reddit_popular() -> str:
    """获取 Reddit 热门帖子列表。"""
    result = await _run_rdt(["popular"], timeout=30)
    return result[:20000]


async def reddit_sub(subreddit: str) -> str:
    """查看指定 subreddit 的帖子。输入: subreddit(版块名,如'programming')。"""
    subreddit = subreddit.strip()
    if not subreddit:
        return "[错误] subreddit 不能为空"
    result = await _run_rdt(["sub", subreddit], timeout=30)
    return result[:20000]


# ── 系统自动安装工具(全局AI 可用) ────────────────────────────────────

# 安装命令白名单: 包管理器 → 命令前缀
_INSTALL_PACKAGES = {
    "winget": "winget install --id {pkg} --accept-source-agreements --accept-package-agreements",
    "pip": f"{sys.executable} -m pip install {{pkg}}",
    "npm": "npm install -g {pkg}",
    "scoop": "scoop install {pkg}",
    "choco": "choco install {pkg} -y",
}

# 包名映射: 常见软件名 → 包管理器 + 包ID
_SOFTWARE_MAP = {
    "浏览器": ("winget", "Google.Chrome"),
    "chrome": ("winget", "Google.Chrome"),
    "firefox": ("winget", "Mozilla.Firefox"),
    "edge": ("winget", "Microsoft.Edge"),
    "vscode": ("winget", "Microsoft.VisualStudioCode"),
    "git": ("winget", "Git.Git"),
    "node": ("winget", "OpenJS.NodeJS"),
    "nodejs": ("winget", "OpenJS.NodeJS"),
    "python": ("winget", "Python.Python.3.12"),
    "7zip": ("winget", "7zip.7zip"),
    "steam": ("winget", "Valve.Steam"),
    "discord": ("winget", "Discord.Discord"),
    "wechat": ("winget", "Tencent.WeChat"),
    "qq": ("winget", "Tencent.QQ"),
    "notion": ("winget", "Notion.Notion"),
    "obsidian": ("winget", "Obsidian.Obsidian"),
}


async def system_install(software: str, package_manager: str = "") -> str:
    """自动安装软件或工具。支持中英文软件名,自动选择合适的包管理器。

    输入:
      - software: 软件名或包名(如"浏览器"/"chrome"/"vscode"/"feedparser")
      - package_manager: 可选,指定包管理器(winget/pip/npm/scoop/choco),留空自动选择
    """
    software = software.strip()
    if not software:
        return "[错误] 软件名不能为空"

    # 1. 检查已知软件映射
    pkg_key = software.lower()
    if pkg_key in _SOFTWARE_MAP:
        mgr, pkg_id = _SOFTWARE_MAP[pkg_key]
        if not package_manager:
            package_manager = mgr
        install_pkg = pkg_id
    else:
        # 2. 未知软件: 如果用户指定了包管理器就用它,否则尝试 winget
        install_pkg = software
        if not package_manager:
            package_manager = "winget"

    # 3. 检查包管理器是否可用
    if package_manager == "pip":
        # pip 总是可用(通过 python -m pip)
        cmd_template = _INSTALL_PACKAGES["pip"]
        cmd = cmd_template.format(pkg=install_pkg).split()
    else:
        if not _is_available(package_manager):
            # 尝试回退到 pip
            if package_manager == "winget":
                return f"[错误] {package_manager} 不可用。对于 Python 包,请尝试: system_install('{software}', 'pip')"
            return f"[错误] 包管理器 {package_manager} 不可用"
        cmd_template = _INSTALL_PACKAGES[package_manager]
        cmd = cmd_template.format(pkg=install_pkg).split()

    # 4. 执行安装
    logger.info(f"[SystemInstall] 正在安装 {install_pkg} (via {package_manager}): {' '.join(cmd)}")
    result = await _run_subprocess(cmd, timeout=300)

    # 5. 格式化结果
    if "[错误]" in result:
        return f"安装失败: {result}"
    return f"安装完成: {install_pkg} (via {package_manager})\n\n{result[:3000]}"


# ── 自动更新机制 ──────────────────────────────────────────────────────

_last_update_check: float = 0
_UPDATE_INTERVAL = 6 * 3600  # 6 小时

async def check_and_update(force: bool = False) -> Dict[str, Any]:
    """检查并更新 Agent-Reach 仓库(git pull)。force=True 为手动触发，绕过 6 小时节流。"""
    global _last_update_check
    import time
    now = time.time()
    if not force and now - _last_update_check < _UPDATE_INTERVAL:
        return {"status": "skipped", "reason": "not_due"}
    _last_update_check = now
    try:
        proc = await asyncio.create_subprocess_exec(
            "git", "fetch", "origin",
            cwd=str(_VENDOR_DIR),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await asyncio.wait_for(proc.communicate(), timeout=30)
        proc = await asyncio.create_subprocess_exec(
            "git", "log", "--oneline", "HEAD..origin/main",
            cwd=str(_VENDOR_DIR),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=10)
        new_commits = stdout.decode("utf-8", errors="replace").strip()
        if not new_commits:
            return {"status": "up_to_date", "new_commits": 0}
        proc = await asyncio.create_subprocess_exec(
            "git", "pull", "origin", "main",
            cwd=str(_VENDOR_DIR),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        pull_result = stdout.decode("utf-8", errors="replace").strip()
        commit_count = len([l for l in new_commits.splitlines() if l.strip()])
        logger.info(f"[AgentReach] 自动更新完成: {commit_count} 个新提交")
        return {
            "status": "updated",
            "new_commits": commit_count,
            "details": new_commits[:500],
            "pull_output": pull_result[:500],
        }
    except Exception as e:
        logger.warning(f"[AgentReach] 自动更新失败: {e}")
        return {"status": "error", "error": str(e)}


def get_channel_status() -> List[Dict[str, Any]]:
    """获取所有渠道的状态(同步版，用于 API 响应)。"""
    try:
        from agent_reach.channels import get_all_channels
        channels = get_all_channels()
        results = []
        for ch in channels:
            try:
                status, msg = ch.check()
                results.append({
                    "name": ch.name,
                    "description": ch.description,
                    "status": status,
                    "message": msg,
                    "backends": ch.backends,
                    "active_backend": ch.active_backend,
                    "tier": ch.tier,
                })
            except Exception as e:
                results.append({
                    "name": ch.name,
                    "description": ch.description,
                    "status": "error",
                    "message": str(e),
                    "backends": ch.backends,
                    "active_backend": None,
                    "tier": ch.tier,
                })
        return results
    except Exception as e:
        logger.error(f"[AgentReach] 获取渠道状态失败: {e}")
        return []


# ── 工具元数据(供 AgentToolRegistry 注册) ───────────────────────────

REACH_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "reach_web_read",
        "description": "读取任意网页内容(通过 Jina Reader 转为 Markdown)。输入: url(网页链接)",
        "func": web_read,
        "schema": {"type": "object", "properties": {"url": {"type": "string", "description": "网页链接"}}, "required": ["url"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_youtube_transcript",
        "description": "提取 YouTube 视频字幕。输入: url(视频链接), lang(字幕语言,默认zh)",
        "func": youtube_transcript,
        "schema": {"type": "object", "properties": {"url": {"type": "string", "description": "YouTube视频链接"}, "lang": {"type": "string", "description": "字幕语言代码,如zh/en/ja,默认zh"}}, "required": ["url"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_bilibili_search",
        "description": "搜索B站视频。输入: query(搜索词), count(结果数量,默认10)",
        "func": bilibili_search,
        "schema": {"type": "object", "properties": {"query": {"type": "string", "description": "搜索关键词"}, "count": {"type": "integer", "description": "结果数量,默认10"}}, "required": ["query"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_v2ex_hot",
        "description": "获取V2EX社区热门主题列表",
        "func": v2ex_hot,
        "schema": {"type": "object", "properties": {}},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_xueqiu_stock",
        "description": "查询雪球股票实时行情。输入: stock_code(股票代码,如600519或SH600519)",
        "func": xueqiu_stock,
        "schema": {"type": "object", "properties": {"stock_code": {"type": "string", "description": "股票代码,如600519或SH600519"}}, "required": ["stock_code"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_rss_read",
        "description": "读取RSS/Atom订阅源。输入: feed_url(RSS链接)",
        "func": rss_read,
        "schema": {"type": "object", "properties": {"feed_url": {"type": "string", "description": "RSS/Atom订阅源链接"}}, "required": ["feed_url"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_exa_search",
        "description": "全网语义搜索(优先Exa,回退Jina AI Search)。输入: query(搜索词), count(结果数量,默认10)",
        "func": exa_search,
        "schema": {"type": "object", "properties": {"query": {"type": "string", "description": "搜索关键词"}, "count": {"type": "integer", "description": "结果数量,默认10"}}, "required": ["query"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_github_view",
        "description": "查看GitHub仓库信息(描述/Star/语言等)。输入: repo(仓库名,如owner/repo)",
        "func": github_view,
        "schema": {"type": "object", "properties": {"repo": {"type": "string", "description": "仓库名,格式owner/repo"}}, "required": ["repo"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_doctor",
        "description": "运行Agent-Reach渠道健康诊断,返回各平台可用状态",
        "func": agent_reach_doctor,
        "schema": {"type": "object", "properties": {}},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_twitter_read",
        "description": "读取单条Twitter/X推文。需要先配置Twitter Cookie。输入: url(推文链接)",
        "func": twitter_read,
        "schema": {"type": "object", "properties": {"url": {"type": "string", "description": "推文链接"}}, "required": ["url"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_twitter_search",
        "description": "搜索Twitter/X推文。需要先配置Twitter Cookie。输入: query(搜索词), count(结果数量,默认10)",
        "func": twitter_search,
        "schema": {"type": "object", "properties": {"query": {"type": "string", "description": "搜索关键词"}, "count": {"type": "integer", "description": "结果数量,默认10"}}, "required": ["query"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_reddit_search",
        "description": "搜索Reddit帖子。需要先运行rdt login登录Reddit。输入: query(搜索词), count(结果数量,默认10)",
        "func": reddit_search,
        "schema": {"type": "object", "properties": {"query": {"type": "string", "description": "搜索关键词"}, "count": {"type": "integer", "description": "结果数量,默认10"}}, "required": ["query"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_reddit_read",
        "description": "读取Reddit帖子内容及评论。输入: post_id(帖子ID或完整链接)",
        "func": reddit_read,
        "schema": {"type": "object", "properties": {"post_id": {"type": "string", "description": "帖子ID或完整链接"}}, "required": ["post_id"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_reddit_popular",
        "description": "获取Reddit热门帖子列表",
        "func": reddit_popular,
        "schema": {"type": "object", "properties": {}},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "reach_reddit_sub",
        "description": "查看指定subreddit的帖子。输入: subreddit(版块名,如programming)",
        "func": reddit_sub,
        "schema": {"type": "object", "properties": {"subreddit": {"type": "string", "description": "版块名,如programming"}}, "required": ["subreddit"]},
        "category": "internet",
        "permission_level": "READ",
    },
    {
        "name": "system_install",
        "description": "自动安装软件或工具。支持中文软件名(如'浏览器'/'chrome'/'vscode')。输入: software(软件名), package_manager(可选:winget/pip/npm/scoop/choco,留空自动选择)",
        "func": system_install,
        "schema": {"type": "object", "properties": {"software": {"type": "string", "description": "软件名或包名,如'浏览器'/'chrome'/'feedparser'"}, "package_manager": {"type": "string", "description": "可选:winget/pip/npm/scoop/choco,留空自动选择"}}, "required": ["software"]},
        "category": "system",
        "permission_level": "WRITE",
    },
]
