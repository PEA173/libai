"""
api/web_browser.py — 内置浏览器 API

REST（地址栏动作）:
  POST   /api/browser/sessions            建标签页（可带初始网址）
  GET    /api/browser/sessions/{sid}      查当前网址/标题/前进后退可用性
  POST   /api/browser/sessions/{sid}/navigate   输网址回车
  POST   /api/browser/sessions/{sid}/back
  POST   /api/browser/sessions/{sid}/forward
  POST   /api/browser/sessions/{sid}/reload
  DELETE /api/browser/sessions/{sid}      关标签页
  POST   /api/browser/sessions/{sid}/still 无损静帧 PNG（停顿后顶掉 JPEG 帧）

WebSocket:
  /api/browser/sessions/{sid}/stream      下行：JPEG 帧 + 状态；上行：鼠标/键盘事件

规则 A（同质功能消融）：这是 /api/browser 域，和 AI/创作域无重叠，
但**不新增独立前端 Store** —— 标签身份仍走 useEditorTabsStore。
"""

from __future__ import annotations

import asyncio
import json
import logging
import struct
import httpx

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Response, WebSocket, WebSocketDisconnect

from app.middleware.auth import require_destructive_auth
from pydantic import BaseModel, Field

from app.services.web_browser_service import (
    BrowserUnavailable,
    decode_frame,
    get_web_browser_service,
    normalize_input_url,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/browser", tags=["内置浏览器"])


class CreateSessionRequest(BaseModel):
    session_id: str = Field(..., description="标签页 id（前端标签 key）")
    url: str = Field("", description="初始网址，空则为空白新标签页")
    # 前端容器尺寸：建页时就把视口定好，避免首帧按默认 1440×900 出图后被缩进窄容器。
    # 0 = 前端还没量到，后端退回默认视口，随后由 move_resize 兜底。
    width: int = Field(0, description="前端容器宽（px）")
    height: int = Field(0, description="前端容器高（px）")


class NavigateRequest(BaseModel):
    url: str = Field(..., description="目标网址或搜索词")


class ScreenReportRequest(BaseModel):
    dpr: float = Field(..., description="前端 window.devicePixelRatio")


class InputRequest(BaseModel):
    type: str
    x: float = 0
    y: float = 0
    dx: float = 0
    dy: float = 0
    key: str = ""
    text: str = ""
    count: int = 1
    width: int = 0
    height: int = 0


class ReloadRequest(BaseModel):
    ignore_cache: bool = Field(False, description="是否忽略缓存强制重新加载")


class OpenExternalRequest(BaseModel):
    url: str = Field(..., description="要在系统浏览器中打开的网页地址")


class ClearOnCloseRequest(BaseModel):
    enabled: bool = Field(False, description="关闭软件时是否自动清除浏览数据（默认关）")


class TranslateBatchRequest(BaseModel):
    texts: list[str] = Field(..., description="待翻译的文本片段列表（1~80条）")
    target_lang: str = Field("zh-CN", description="目标语言，默认简体中文")


class DomTranslateItem(BaseModel):
    id: int
    text: str = ""
    translated: str = ""


class DomTranslateRequest(BaseModel):
    action: str = Field(..., description="collect | apply | restore")
    mode: str = Field("replace", description="replace（原地替换）| bilingual（双语对照）")
    max_nodes: int = Field(60, ge=1, le=120)
    items: list[DomTranslateItem] = Field(default_factory=list)


def _err(exc: Exception) -> HTTPException:
    """把引擎异常翻译成用户看得懂的中文（前端直接显示 detail）。"""
    logger.error(f"[WebBrowser] 操作异常: {type(exc).__name__}: {exc}", exc_info=True)
    msg = str(exc).strip() or f"{type(exc).__name__}"
    if isinstance(exc, BrowserUnavailable):
        return HTTPException(status_code=503, detail=msg)
    if isinstance(exc, NotImplementedError):
        return HTTPException(
            status_code=500,
            detail="Windows 事件循环不支持子进程创建，请重启后端服务确保以 ProactorEventLoop 运行",
        )
    return HTTPException(status_code=400, detail=msg)


@router.post("/sessions")
async def create_session(body: CreateSessionRequest):
    svc = get_web_browser_service()
    try:
        sess = await svc.create_session(
            body.session_id, body.url, body.width, body.height
        )
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": sess.public_state()}


@router.get("/sessions/{session_id}")
async def get_session(session_id: str):
    svc = get_web_browser_service()
    sess = await svc.get(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="标签页不存在")
    # 刷新后再返回：不刷新的话 url/title/viewport 都是上一次读取时的旧值
    try:
        await svc.refresh_state(sess)
    except Exception as exc:
        logger.debug("[WebBrowser] GET 状态刷新失败: %s", exc)
    return {"code": 0, "message": "success", "data": sess.public_state()}


@router.post("/sessions/{session_id}/navigate")
async def navigate(session_id: str, body: NavigateRequest):
    svc = get_web_browser_service()
    try:
        state = await svc.navigate(session_id, body.url)
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": state}


@router.post("/sessions/{session_id}/back")
async def go_back(session_id: str):
    svc = get_web_browser_service()
    try:
        state = await svc.go_back(session_id)
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": state}


@router.post("/sessions/{session_id}/forward")
async def go_forward(session_id: str):
    svc = get_web_browser_service()
    try:
        state = await svc.go_forward(session_id)
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": state}


@router.post("/sessions/{session_id}/reload")
async def reload(session_id: str, body: Optional[ReloadRequest] = None):
    svc = get_web_browser_service()
    try:
        ignore_cache = body.ignore_cache if body else False
        state = await svc.reload(session_id, ignore_cache=ignore_cache)
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": state}


@router.post("/sessions/{session_id}/stop")
async def stop(session_id: str):
    svc = get_web_browser_service()
    try:
        state = await svc.stop(session_id)
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": state}


@router.get("/sessions/{session_id}/text")
async def get_page_text(session_id: str, max_chars: int = 15000):
    svc = get_web_browser_service()
    try:
        data = await svc.get_page_text_content(session_id, max_chars=max_chars)
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": data}


@router.get("/sessions/{session_id}/selection")
async def get_page_selection(session_id: str):
    svc = get_web_browser_service()
    try:
        data = await svc.get_selected_text(session_id)
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": data}


@router.get("/sessions/{session_id}/novel-meta")
async def get_page_novel_meta(session_id: str):
    svc = get_web_browser_service()
    try:
        data = await svc.extract_novel_meta(session_id)
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": data}


@router.post("/open-external")
async def open_external(body: OpenExternalRequest):
    import webbrowser
    url = normalize_input_url(body.url) or body.url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="网址不能为空")
    try:
        opened = webbrowser.open(url)
    except Exception as exc:
        raise _err(exc) from exc
    if not opened:
        # webbrowser.open 返回 False = 没找到可用浏览器/没交出去，不许报成功
        raise HTTPException(status_code=500, detail="没找到可用的系统浏览器，网址没有打开")
    return {"code": 0, "message": "success", "data": {"opened": url}}


@router.delete("/sessions/{session_id}")
async def close_session(session_id: str):
    svc = get_web_browser_service()
    await svc._close_session(session_id)  # noqa: SLF001 —— 内部方法，路由层直接调省一层壳
    return {"code": 0, "message": "success", "data": {"closed": session_id}}


@router.post("/sessions/{session_id}/still")
async def capture_still(session_id: str):
    """无损静帧（PNG）：前端在输入停顿后取一张，顶掉屏幕流里的 JPEG 帧。

    屏幕流的 JPEG 是滚动时 52fps 的代价，代价是文字锐边上的振铃 —— 分辨率已经
    1:1，读字却仍然发糊。阅读时画面基本静止，所以停顿后补一张无损图即可拿到
    像素级原图（理由与实测数据见 `WebBrowserService.capture_still`）。
    返回裸 PNG 而不是 JSON 信封：走 `responseType: 'blob'`，拦截器原样透传。
    """
    svc = get_web_browser_service()
    try:
        png = await svc.capture_still(session_id)
    except Exception as exc:
        raise _err(exc) from exc
    return Response(content=png, media_type="image/png")


@router.post("/probe")
async def probe(body: NavigateRequest):
    """只判断「这是不是网址」——地址栏自动补全/搜索回退用它，不真开页。"""
    url = normalize_input_url(body.url)
    return {"code": 0, "message": "success", "data": {"is_url": url is not None, "url": url}}


def _needs_translation(text: str) -> bool:
    """判断文本片段是否包含需要翻译的外文字符。"""
    s = (text or "").strip()
    if len(s) < 2:
        return False
    cjk_count = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
    alpha_count = sum(1 for ch in s if ch.isalpha() and not ("\u4e00" <= ch <= "\u9fff"))
    if alpha_count < 2:
        return False
    return cjk_count / max(1, cjk_count + alpha_count) < 0.65


def _parse_batch_translations(raw: str, expected_count: int, originals: list[str]) -> list[str]:
    """解析 LLM 返回的批量译文（兼容 JSON 数组及 [0] 编号行回退）。"""
    import re

    cleaned = (raw or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    # 1. 尝试提取 JSON 数组
    start = cleaned.find("[")
    end = cleaned.rfind("]")
    if start != -1 and end != -1 and end > start:
        try:
            arr = json.loads(cleaned[start : end + 1])
            if isinstance(arr, list) and len(arr) > 0:
                result = [str(arr[i]).strip() if i < len(arr) and arr[i] is not None else originals[i] for i in range(expected_count)]
                return result
        except Exception as exc:
            logger.debug("[WebBrowser] 批量译文 JSON 解析回退: %s", exc)

    # 2. 回退：按 [0] / 0. / 按行匹配
    by_idx: dict[int, str] = {}
    for line in cleaned.splitlines():
        m = re.match(r"^\s*(?:\[(\d+)\]|(\d+)[\.\)、:])\s*(.+)$", line.strip())
        if m:
            idx = int(m.group(1) if m.group(1) is not None else m.group(2))
            by_idx[idx] = m.group(3).strip()
    if by_idx:
        return [by_idx.get(i, originals[i]) for i in range(expected_count)]

    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    if len(lines) == expected_count:
        return lines
    if expected_count == 1 and cleaned:
        return [cleaned]
    return list(originals)


async def _translate_via_google_public(
    client: httpx.AsyncClient,
    text: str,
    target_lang: str = "zh-CN",
) -> str:
    resp = await client.get(
        "https://translate.googleapis.com/translate_a/single",
        params={"client": "gtx", "sl": "auto", "tl": target_lang, "dt": "t", "q": text},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
    )
    if resp.status_code != 200:
        return ""
    data = resp.json()
    if isinstance(data, list) and data and isinstance(data[0], list):
        parts = [str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0]]
        return "".join(parts).strip()
    return ""


async def _translate_via_mymemory(
    client: httpx.AsyncClient,
    text: str,
    target_lang: str = "zh-CN",
) -> str:
    # MyMemory 对单次查询限制约 500 字符；超出时按行/句分段
    snippet = text.strip()[:480]
    if not snippet:
        return ""
    resp = await client.get(
        "https://api.mymemory.translated.net/get",
        params={"q": snippet, "langpair": f"autodetect|{target_lang}"},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
    )
    if resp.status_code != 200:
        return ""
    payload = resp.json()
    if payload.get("quotaFinished"):
        return ""
    translated = str((payload.get("responseData") or {}).get("translatedText") or "").strip()
    # MyMemory 无法识别 autodetect 时偶发返回错误提示文本，退回 en|zh-CN 重试一次
    if not translated or "INVALID LANGUAGE PAIR" in translated.upper() or "PLEASE SELECT TWO DISTINCT" in translated.upper():
        resp2 = await client.get(
            "https://api.mymemory.translated.net/get",
            params={"q": snippet, "langpair": f"en|{target_lang}"},
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        )
        if resp2.status_code == 200:
            p2 = resp2.json()
            if not p2.get("quotaFinished"):
                translated = str((p2.get("responseData") or {}).get("translatedText") or "").strip()
    if translated and "MYMEMORY WARNING" not in translated.upper():
        return translated
    return ""


async def _translate_via_public_fallback(
    texts: list[str],
    target_lang: str = "zh-CN",
) -> list[str]:
    """免配置公共翻译兜底（Google 公开接口优先，失败自动切 MyMemory）。"""
    out = list(texts)
    sem = asyncio.Semaphore(6)
    google_rate_limited = False
    succeeded = 0

    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=6.0), follow_redirects=True) as client:
        async def _one(idx: int, txt: str) -> None:
            nonlocal google_rate_limited, succeeded
            async with sem:
                translated = ""
                if not google_rate_limited:
                    try:
                        translated = await _translate_via_google_public(client, txt, target_lang)
                        if not translated:
                            google_rate_limited = True
                    except Exception:
                        google_rate_limited = True
                if not translated:
                    try:
                        translated = await _translate_via_mymemory(client, txt, target_lang)
                    except Exception as exc:
                        logger.debug("[WebBrowser] MyMemory fallback failed: %s", exc)
                if translated:
                    out[idx] = translated
                    succeeded += 1

        await asyncio.gather(*(_one(i, t) for i, t in enumerate(texts)))

    if succeeded == 0:
        raise RuntimeError("所有免配置公共翻译通道均不可用")
    return out


@router.post("/translate")
async def translate_texts(body: TranslateBatchRequest):
    """内置浏览器网页翻译与划词翻译（AI 网关优先，未配置模型或异常时自动降级免配置公共翻译）。"""
    from app.core.llm_helper import call_llm

    raw_texts = [str(t or "") for t in (body.texts or [])[:80]]
    if not raw_texts:
        return {"code": 0, "message": "success", "data": {"translations": []}}

    # 记录哪些下标真正需要翻译，已是中文或纯数字/符号的原样保留
    todo_indices: list[int] = []
    todo_texts: list[str] = []
    results: list[str] = list(raw_texts)

    for idx, txt in enumerate(raw_texts):
        if _needs_translation(txt):
            todo_indices.append(idx)
            todo_texts.append(txt.strip()[:1200])

    if not todo_texts:
        return {"code": 0, "message": "success", "data": {"translations": results}}

    llm_ok = False
    try:
        if len(todo_texts) == 1:
            # 单条（如划词翻译）：直接返回纯译文，更快更稳
            messages = [
                {
                    "role": "system",
                    "content": "你是精准的网页翻译引擎。请将用户输入的外文准确、自然地翻译为简体中文。只输出译文正文，不要解释或加引号。",
                },
                {"role": "user", "content": todo_texts[0]},
            ]
            reply = await call_llm(
                messages=messages,
                temperature=0.1,
                max_tokens=1500,
                skip_auto_injection=True,
                feature_domain="browser_translate",
            )
            translated_one = (reply if isinstance(reply, str) else str(reply.get("content", ""))).strip()
            if translated_one:
                results[todo_indices[0]] = translated_one
                llm_ok = True
        else:
            # 批量（整页翻译）：分批每组最多 30 条
            batch_size = 30
            for start_i in range(0, len(todo_texts), batch_size):
                chunk_texts = todo_texts[start_i : start_i + batch_size]
                chunk_indices = todo_indices[start_i : start_i + batch_size]
                payload_json = json.dumps(chunk_texts, ensure_ascii=False)
                messages = [
                    {
                        "role": "system",
                        "content": (
                            "你是内置浏览器的网页翻译引擎。用户会提供一个 JSON 字符串数组，"
                            "请将数组中的每一项外文准确、自然、简洁地翻译为简体中文（专有名词/代码标识符可保留）。"
                            "必须严格返回一个等长的 JSON 字符串数组（例如 [\"译文1\", \"译文2\"]），不要输出任何额外说明。"
                        ),
                    },
                    {"role": "user", "content": payload_json},
                ]
                reply = await call_llm(
                    messages=messages,
                    temperature=0.1,
                    max_tokens=3200,
                    skip_auto_injection=True,
                    feature_domain="browser_translate",
                )
                raw_reply = reply if isinstance(reply, str) else str(reply.get("content", ""))
                parsed = _parse_batch_translations(raw_reply, len(chunk_texts), chunk_texts)
                for local_i, global_idx in enumerate(chunk_indices):
                    if local_i < len(parsed) and parsed[local_i]:
                        results[global_idx] = parsed[local_i]
            llm_ok = True
    except Exception as exc:
        logger.info("[WebBrowser] AI 翻译不可用，切换免配置公共翻译兜底: %s", exc)

    if not llm_ok:
        try:
            fallback_translated = await _translate_via_public_fallback(
                todo_texts,
                target_lang=body.target_lang or "zh-CN",
            )
            for local_i, global_idx in enumerate(todo_indices):
                if local_i < len(fallback_translated) and fallback_translated[local_i]:
                    results[global_idx] = fallback_translated[local_i]
        except Exception as fb_exc:
            logger.warning("[WebBrowser] 公共翻译兜底也失败: %s", fb_exc)
            raise HTTPException(
                status_code=503,
                detail="翻译服务暂时不可用，请检查网络连接或模型配置后重试",
            ) from fb_exc

    return {"code": 0, "message": "success", "data": {"translations": results}}


@router.post("/sessions/{session_id}/dom-translate")
async def dom_translate_session(session_id: str, body: DomTranslateRequest):
    """Playwright 流式模式下的网页 DOM 提取与译文注入/还原。"""
    svc = get_web_browser_service()
    sess = svc.get_session(session_id)
    if not sess or not sess.page:
        raise HTTPException(status_code=404, detail="标签页未就绪")
    try:
        if body.action == "collect":
            nodes = await sess.page.evaluate(
                """(maxNodes) => {
                    const SKIP = new Set(['SCRIPT','STYLE','NOSCRIPT','CODE','PRE','KBD','SAMP','VAR','SVG','MATH','TEXTAREA','INPUT','SELECT','OPTION']);
                    const w = window.__lizuiTxNodes || (window.__lizuiTxNodes = []);
                    const out = [];
                    const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
                    let node;
                    while ((node = walker.nextNode())) {
                        const raw = node.nodeValue || '';
                        const text = raw.replace(/\\s+/g, ' ').trim();
                        if (text.length < 2 || text.length > 900) continue;
                        if (!/[A-Za-z\\u00C0-\\u024F\\u0400-\\u04FF\\u3040-\\u30FF\\uAC00-\\uD7AF]{2,}/.test(text)) continue;
                        const parent = node.parentElement;
                        if (!parent || SKIP.has(parent.tagName)) continue;
                        if (parent.closest('code,pre,script,style,svg,[translate=\"no\"],.notranslate,[data-lizui-bilingual]')) continue;
                        const rect = parent.getBoundingClientRect();
                        if (rect.width === 0 && rect.height === 0) continue;
                        let id = w.findIndex((entry) => entry.node === node);
                        if (id < 0) {
                            id = w.length;
                            w.push({ node, original: raw, text });
                        }
                        const inView = rect.bottom >= -80 && rect.top <= (window.innerHeight || 900) * 2.2;
                        out.push({ id, text: w[id].text, inView, top: rect.top });
                    }
                    out.sort((a, b) => (a.inView === b.inView ? a.top - b.top : a.inView ? -1 : 1));
                    return out.slice(0, maxNodes).map(({ id, text }) => ({ id, text }));
                }""",
                body.max_nodes,
            )
            return {"code": 0, "message": "success", "data": {"items": nodes or []}}
        elif body.action == "apply":
            applied = await sess.page.evaluate(
                """({ items, mode }) => {
                    const w = window.__lizuiTxNodes || [];
                    document.querySelectorAll('[data-lizui-bilingual=\"1\"]').forEach((el) => el.remove());
                    for (const entry of w) {
                        if (entry && entry.node && typeof entry.original === 'string') {
                            entry.node.nodeValue = entry.original;
                        }
                    }
                    let count = 0;
                    for (const item of items) {
                        const entry = w[item.id];
                        if (!entry || !entry.node || !item.translated || item.translated === entry.text) continue;
                        if (mode === 'bilingual') {
                            const parent = entry.node.parentElement;
                            const tag = parent ? parent.tagName : '';
                            const isBlock = ['P','H1','H2','H3','H4','H5','H6','LI','BLOCKQUOTE','DD','DT','FIGCAPTION','TD','TH'].includes(tag);
                            if (parent && isBlock) {
                                const badge = document.createElement('span');
                                badge.setAttribute('data-lizui-bilingual', '1');
                                badge.textContent = item.translated;
                                badge.style.cssText = 'display:block;margin-top:3px;font-size:0.92em;opacity:0.86;font-weight:normal;line-height:1.45;';
                                parent.appendChild(badge);
                            } else {
                                entry.node.nodeValue = entry.text + ' · ' + item.translated;
                            }
                        } else {
                            entry.node.nodeValue = entry.original.replace(entry.original.trim(), item.translated);
                        }
                        count++;
                    }
                    return count;
                }""",
                {"items": [it.model_dump() for it in body.items], "mode": body.mode},
            )
            return {"code": 0, "message": "success", "data": {"applied": applied}}
        elif body.action == "restore":
            restored = await sess.page.evaluate(
                """() => {
                    const w = window.__lizuiTxNodes || [];
                    document.querySelectorAll('[data-lizui-bilingual=\"1\"]').forEach((el) => el.remove());
                    let count = 0;
                    for (const entry of w) {
                        if (entry && entry.node && typeof entry.original === 'string') {
                            entry.node.nodeValue = entry.original;
                            count++;
                        }
                    }
                    return count;
                }"""
            )
            return {"code": 0, "message": "success", "data": {"restored": restored}}
        raise HTTPException(status_code=400, detail="未知的翻译 DOM 动作")
    except HTTPException:
        raise
    except Exception as exc:
        raise _err(exc) from exc


# ------------------------------------------------------------------ 浏览数据
#
# 内置浏览器的登录状态（番茄/起点等站点的 cookie）落在软件目录里，所以设置页要能
# 看到它占了多少、能一键清掉（T-192）。文案纪律：界面上只说「浏览数据」「登录状态」，
# 不出现内核名字——用户关心的是「我的登录信息存在哪、占多少、怎么删」。


@router.get("/data")
async def get_browser_data():
    """浏览数据占用（真实数字）+「关闭即清除」开关状态。"""
    svc = get_web_browser_service()
    return {
        "code": 0,
        "message": "success",
        "data": {
            "stats": svc.data_stats(),
            "clear_on_close": await svc.clear_on_close_enabled(),
            "active_sessions": len(svc._sessions),  # noqa: SLF001 —— 只读计数
        },
    }


@router.post("/data/clear", dependencies=[Depends(require_destructive_auth)])
async def clear_browser_data():
    """一键清除：先收内核再删目录，返回真实清掉的处数与释放的 MB。"""
    svc = get_web_browser_service()
    try:
        data = await svc.clear_browser_data()
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": data}


@router.put("/data/clear-on-close")
async def set_clear_on_close(body: ClearOnCloseRequest):
    """「每次关闭即清除」开关。存不住就明确失败，不让界面假装保存成功。"""
    svc = get_web_browser_service()
    ok = await svc.set_clear_on_close(body.enabled)
    if not ok:
        raise HTTPException(status_code=500, detail="设置没保存上，请稍后再试")
    return {"code": 0, "message": "success", "data": {"enabled": body.enabled}}


# ---------------------------------------------------------------- 渲染密度
#
# 密度没有用户开关（画质设置已于 2026-10-07 从设置页删除）：值 = 屏幕 DPR，
# 而 DPR 只有前端窗口知道（后端跑在无头 Chromium 里量不到宿主屏幕），
# 所以这条链路只剩「上报 DPR」和「只读状态」，没有可切换的偏好。


@router.get("/render-scale")
async def get_render_scale():
    """当前渲染密度状态（只读诊断）：生效值 / 屏幕 DPR / 是否待重启。"""
    return {
        "code": 0,
        "message": "success",
        "data": get_web_browser_service().scale_status(),
    }


@router.post("/screen")
async def report_screen(body: ScreenReportRequest):
    """前端上报屏幕 DPR。后端把密度定成 DPR 本身：没有标签页时直接静默重启内核。"""
    svc = get_web_browser_service()
    try:
        data = await svc.report_screen(body.dpr)
    except Exception as exc:
        raise _err(exc) from exc
    return {"code": 0, "message": "success", "data": data}


# ---------------------------------------------------------------- WebSocket


@router.websocket("/sessions/{session_id}/stream")
async def stream(websocket: WebSocket, session_id: str):
    """
    双向：一头推 JPEG 帧 + 状态，一头收鼠标/键盘。

    帧是 base64 JPEG（CDP screencast），前端画到 canvas 上。
    上行事件格式：{"type":"move|down|up|click|wheel|key|type|move_resize", ...}
    """
    await websocket.accept()
    svc = get_web_browser_service()

    send_lock = asyncio.Lock()
    is_sending_frame = False
    pending_frame_data: tuple[str, dict] | None = None

    async def send_json(payload: dict) -> None:
        async with send_lock:
            await websocket.send_text(json.dumps(payload, ensure_ascii=False))

    async def _send_frame_loop(initial_data_url: str, initial_meta: dict) -> None:
        nonlocal is_sending_frame, pending_frame_data
        data_url, meta = initial_data_url, initial_meta
        try:
            while True:
                try:
                    jpeg = decode_frame(data_url)
                    w = int((meta or {}).get("deviceWidth") or 0)
                    h = int((meta or {}).get("deviceHeight") or 0)
                    async with send_lock:
                        await websocket.send_bytes(struct.pack(">II", w, h) + jpeg)
                except Exception as exc:
                    logger.debug("[WebBrowser] 帧发送失败: %s", exc)
                    break
                # 检查在发送期间是否有更新的帧到达：如果有，取最新的一张继续发，中间帧已在 on_frame 丢弃
                if pending_frame_data is not None:
                    data_url, meta = pending_frame_data
                    pending_frame_data = None
                else:
                    break
        finally:
            is_sending_frame = False

    async def on_frame(data_url: str, meta: dict) -> None:
        # 帧走**二进制**而不是 JSON+base64：
        #   base64 让体积涨 33%，且前端要把 390KB 字符串 atob 回字节（主线程开销）。
        #   二进制消息 = 8 字节头（uint32 宽、uint32 高，大端）+ JPEG 原始字节，
        #   前端能直接 createImageBitmap 在工作线程解码。
        # 头里的宽高是**页面 CSS 视口**（metadata.deviceWidth），前端用它换算鼠标坐标。
        nonlocal is_sending_frame, pending_frame_data
        if is_sending_frame:
            # 正在向 WebSocket 发送上一帧时：中间到达的帧只保留最新一张，丢弃陈旧帧，消除背压与操作延迟
            pending_frame_data = (data_url, meta)
            return
        is_sending_frame = True
        asyncio.create_task(_send_frame_loop(data_url, meta))

    async def on_state(state: dict) -> None:
        await send_json({"t": "state", **state})

    try:
        await svc.start_stream(session_id, on_frame, on_state)
    except BrowserUnavailable as exc:
        await send_json({"t": "error", "message": str(exc)})
        await websocket.close(code=1011, reason="browser unavailable")
        return
    except Exception as exc:
        logger.exception("[WebBrowser] 建流失败: %s", exc)
        await send_json({"t": "error", "message": f"浏览器启动失败：{exc}"})
        await websocket.close(code=1011, reason="stream failed")
        return

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                ev = json.loads(raw)
            except json.JSONDecodeError:
                continue
            # 单条消息大小护栏（与主.py 的 WS 同口径）
            if len(raw) > 16 * 1024:
                continue
            await svc.input_event(session_id, ev)
    except WebSocketDisconnect:
        logger.info("[WebBrowser] 标签页流断开: %s", session_id)
    except Exception as exc:
        logger.warning("[WebBrowser] 标签页流出错: %s", exc)
    finally:
        # 只退订，不关 page：用户可能只是刷新了前端（关掉页面会丢浏览历史）。
        # 必须带上自己的回调，让服务端知道「只是我这一条连接走了」——
        # 直接 stopStream 会把重连后的新连接画面一起掐掉（实测 bug）。
        await svc.stop_stream(session_id, on_frame, on_state)