"""V26.8.3: 书源设置 URL 导入增强——识别「书页网址」自动添加站点书源。

用户在书源智能导入框粘贴书籍详情页 URL（如 https://www.shudugu.org/617/）时：
1. 抓页面识别书名/作者/TXT 链路
2. 站点已在内置书源 → 提示「已支持，书籍《X》可下载」
3. 新站点 → 自动加入 txt_sites.json（速读谷同构规则）→ 后续拆书可直接下载
"""
from __future__ import annotations

import re
from typing import Optional

import httpx
from loguru import logger


def is_book_page_url(url: str) -> bool:
    r"""启发式判断：URL 是否像书籍详情页（而非书源配置文件）。

    特征：路径以 /数字/ 或 /数字 结尾；或含 book/\d+、xiaoshuo 等常见书页模式。
    """
    u = url.rstrip("/")
    if re.search(r"/\d+/?$", u):
        return True
    if re.search(r"/(book|xiaoshuo|novel)/\d+", u):
        return True
    if url.endswith((".json", ".txt", ".jsonl", ".eso")):
        return False
    return False


def import_book_page_as_source(url: str) -> dict:
    """书页 URL → 检测站点 → 加入/确认内置书源。同步实现（供 import 流程调用）。"""
    result = {
        "success": False,
        "kind": "book_page",
        "site_added": False,
        "already_supported": False,
        "title": "",
        "author": "",
        "message": "",
    }
    url = url.strip().rstrip("/")
    m_base = re.match(r"(https?://[^/]+)", url)
    if not m_base:
        result["message"] = "网址格式无效"
        return result
    base = m_base.group(1)
    book_path = url[len(base):]  # 如 /617/

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }
    try:
        r = httpx.get(url, headers=headers, timeout=20, follow_redirects=True, trust_env=False)
    except Exception as e:
        result["message"] = f"网址无法访问: {e}"
        return result
    if r.status_code != 200:
        result["message"] = f"网址返回 HTTP {r.status_code}"
        return result
    html = r.text

    # 书名/作者提取
    m_h1 = re.search(r"<h1[^>]*>([^<]+)</h1>", html)
    m_title = re.search(r"<title>([^<]+)</title>", html)
    raw = (m_h1.group(1) if m_h1 else (m_title.group(1) if m_title else "")).strip()
    title = re.sub(r"(TXT下载|最新章节|无错字精校版|-.*?).*$", "", raw).strip(" -_") or raw[:30]
    m_author = re.search(r"作者[：:]\s*([^<\s]{1,20})", html) or re.search(r'"author"\s*:\s*"([^"]+)"', html)
    author = m_author.group(1).strip() if m_author else ""
    result["title"] = title
    result["author"] = author

    # TXT 下载链路验证：详情页里有 txt.html 或 .txt 直链
    has_txt = bool(re.search(r'txt\.html|\.txt["\x27]', html))
    if not has_txt:
        result["message"] = f"页面找到了《{title}》，但未发现 TXT 下载入口，该站暂不支持拆书下载"
        return result

    # 站点是否已在内置书源
    from app.services.txt_site_source import load_sites, save_sites
    sites = load_sites()
    existing = next((s for s in sites if s.get("base_url", "").rstrip("/") == base), None)
    if existing:
        result["success"] = True
        result["already_supported"] = True
        result["message"] = (
            f"站点「{existing.get('name')}」已是书源，书籍《{title}》"
            f"{'（' + author + '）' if author else ''}已可直接拆书下载"
        )
        return result

    # 新站点 → 加入内置书源（速读谷同构：/{id}/ 详情页 + txt.html 分段）
    site_id = re.sub(r"[^a-z0-9]", "", base.split("//", 1)[1].lower())[:20] or "customsite"
    sites.append(
        {
            "id": site_id,
            "name": title or base.split("//", 1)[1],
            "base_url": base,
            "enabled": True,
            "note": f"用户通过书页网址添加（书籍《{title}》{book_path}）",
        }
    )
    save_sites(sites)
    result["success"] = True
    result["site_added"] = True
    result["message"] = (
        f"已添加书源「{base}」，书籍《{title}》（{author or '未知作者'}）已可拆书下载"
    )
    logger.info(f"[TxtSite] 书页网址导入书源: {base}（书籍《{title}》）")
    return result
