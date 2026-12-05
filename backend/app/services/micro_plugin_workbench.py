"""微插件工作台服务（Micro-App Plugin Workbench，洁净室深度重构版）。

融合 OpenWrite 多文件微应用 + `window.libai` 宿主权限桥接 + Craft-Anything 证据自检理念：
- 每个微插件存储于 `DATA_DIR/micro_plugins/<slug>/`：
  - `manifest.json`（严格白名单字段 + 7 项声明式权限 + 版本号 + 迭代与自检历史）
  - `index.html`（及可选相对路径 `style.css` / `app.js` / 辅助文本文件）
  - `snapshots/<version>.html`（每版真实内容快照，最多保留 20 版，支持一键回滚）
- 首次访问自动初始化 3 个精选内置模板：
  1. `fanqie-feed-sim`：番茄风向标推荐模拟器（支持绑定当前小说 + `window.libai` 实时预演）
  2. `world-map-sandbox`：互动世界地图与势力沙盘（可拖拽据点、新增节点与持久化保存）
  3. `realm-power-calc`：境界战力与经济账本沙盘（防战力崩坏与金钱算错账）
- 并发安全与落盘原子性：全部写操作共用 per-slug `asyncio.Lock`（忙时抛 `BUSY:` -> HTTP 409）+ 临时文件 `os.replace` 原子写。
- HTMLParser + JS 规则双层安全自检：拦截外域脚本/iframe/form/link、内联 `on*` 事件、实体编码 `javascript:`、`data:` 脚本、动态 `import(`、裸 `Function(`、`setTimeout/setInterval` 字符串、`fetch/XHR/WebSocket/sendBeacon` 与截断 HTML。
"""
from __future__ import annotations

import asyncio
import html as html_lib
import json
import logging
import os
import re
import shutil
import tempfile
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")
_SAFE_REL_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ALLOWED_FILE_EXTS = {".html", ".htm", ".css", ".js", ".json", ".md", ".txt"}

VALID_SLOTS = (
    "nav_page",
    "editor_panel",
    "incubation_widget",
)
_VALID_SLOT_SET = set(VALID_SLOTS)
DEFAULT_SLOTS = ["nav_page"]

VALID_PERMISSIONS = (
    "fs.read",
    "fs.write",
    "ai.chat",
    "storage",
    "ui.toast",
    "clipboard.write",
    "net.fetch",
    "context.book.read",
    "context.chapter.read",
    "context.selection.read",
    "context.chapter.write",
)
_VALID_PERM_SET = set(VALID_PERMISSIONS)

_MAX_HTML_BYTES = 2 * 1024 * 1024  # 2 MB
_MAX_PROMPT_CHARS = 8000
_MAX_NAME_CHARS = 100
_MAX_SNAPSHOTS = 20
_LARGE_HTML_PROMPT_THRESHOLD = 14000
_MAX_EXISTING_HTML_FOR_LLM = 24000

_SLUG_LOCKS: Dict[str, asyncio.Lock] = {}

_EXTERNAL_URL_RE = re.compile(r"^\s*(?:https?:|//|data\s*:)", re.IGNORECASE)
_DANGEROUS_SCHEME_RE = re.compile(r"^\s*(?:(?:javascript|vbscript)\s*:|data\s*:\s*text/html\s*[;,])", re.IGNORECASE)
_CSS_EXTERNAL_RE = re.compile(r"(?:@import\b|url\s*\(\s*['\"]?\s*(?:https?:|//))", re.IGNORECASE)
_OPT_GAP = r"(?:\s|/\*[\s\S]*?\*/)*"
_SAFE_UI_TAGS = r"(?:div|span|p|h[1-6]|ul|li|ol|table|thead|tbody|tr|th|td|strong|small|button|input|label|option|select|a|br|hr)"
_SAFE_SVG_TAGS = r"(?:line|circle|rect|path|g)"
_SAFE_SET_ATTRS = r"(?:x1|x2|y1|y2|stroke|stroke-width|stroke-dasharray|class|id|title|placeholder|alt|aria-label|role|data-[a-z-]+)"
_NETWORK_API_RE = re.compile(
    rf"(?:\bfetch\b|XMLHttpRequest\b|WebSocket\b|EventSource\b|navigator\s*\.\s*sendBeacon\b|\bWorker\b|\bURL\s*\.\s*createObjectURL\b|\bimport{_OPT_GAP}(?:\(|['\"](?:https?:|//)|[\s\S]{{1,120}}\bfrom\s+['\"](?:https?:|//))|\bexport\s+[\s\S]{{1,120}}\bfrom\s+['\"](?:https?:|//)|new\s+Image\b|\bcreateElement\s*\(\s*(?!['\"]{_SAFE_UI_TAGS}['\"])|\bcreateElementNS\s*\(\s*(?!['\"]http://www\.w3\.org/2000/svg['\"],\s*['\"]{_SAFE_SVG_TAGS}['\"])|\.\s*(?:src|href|innerHTML|outerHTML)\s*=|\[\s*['\"](?:src|href|innerHTML|outerHTML|write|createElement|createElementNS)['\"]\s*\]|insertAdjacentHTML\s*\(|\bsetAttribute\s*\(\s*(?!['\"]{_SAFE_SET_ATTRS}['\"])|Object\s*\.\s*assign\b[\s\S]{{0,80}}\b(?:src|href|innerHTML|outerHTML)\b|Reflect\s*\.\s*(?:set|construct)\b|document\s*\.\s*write\b|(?:(?:window|top|self|parent|frames)\s*\.\s*)?location\b|\b(?:window\s*\.\s*)?open{_OPT_GAP}\(|(?:window|self|globalThis|navigator|this|top|parent|frames)\s*\[\s*['\"](?:fetch|XMLHttpRequest|WebSocket|sendBeacon|eval|Function|setTimeout|setInterval))",
    re.IGNORECASE,
)
_DANGEROUS_EXEC_RE = re.compile(
    rf"(?:\beval\b|\bFunction\b|\batob\s*\(|Reflect\s*\.\s*apply\b|\.constructor{_OPT_GAP}(?:\(|`|\.)|String\s*\.\s*from(?:Char)?Code(?:Point)?\b|\bunescape\s*\(|\bdecodeURI(?:Component)?\s*\(|set(?:Timeout|Interval){_OPT_GAP}\(\s*['\"`]|\\u(?:\{{[0-9a-fA-F]+\}}|00[0-9a-fA-F]{{2}})|\\x[0-9a-fA-F]{{2}}|\[\s*[^\]]*\+[^\]]*\]|\[\s*(?:\[[^\]]*\]|[^\]]*)\.(?:concat|join|split)\s*\()"
)


class _SecurityHTMLParser(HTMLParser):
    """基于标准库 HTMLParser 的结构与危险属性审计器（不跨 script/style 边界误剥注释）。"""

    def __init__(self, depth: int = 0) -> None:
        super().__init__(convert_charrefs=False)
        self._depth = depth
        self.has_doc_tag = False
        self.open_scripts = 0
        self.close_scripts = 0
        self.open_styles = 0
        self.close_styles = 0
        self.in_script = False
        self.in_style = False
        self.script_chunks: List[str] = []
        self.style_chunks: List[str] = []
        self.external_refs: List[str] = []
        self.inline_events: List[str] = []
        self.dangerous_urls: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in ("html", "body"):
            self.has_doc_tag = True
        if t == "script":
            self.open_scripts += 1
            self.in_script = True
        elif t == "style":
            self.open_styles += 1
            self.in_style = True

        for k, v in attrs:
            attr = (k or "").lower().strip()
            raw_val = v or ""
            decoded_val = html_lib.unescape(raw_val).strip()
            # 1. 禁止所有内联 on* 事件属性
            if attr.startswith("on") and len(attr) > 2:
                self.inline_events.append(f"<{t} {attr}=...>")
            # 2. 禁止 javascript: / vbscript: / data:text/html（含 HTML 实体编码绕过与 xlink:href）
            if attr in ("href", "xlink:href", "src", "action", "formaction", "data", "poster"):
                compact = re.sub(r"[\s\x00-\x1f]+", "", decoded_val)
                if _DANGEROUS_SCHEME_RE.match(compact):
                    self.dangerous_urls.append(f"<{t} {attr}>")
            if attr == "style" and _CSS_EXTERNAL_RE.search(decoded_val):
                self.external_refs.append(f"<{t} style=external>")
            if attr in ("srcset", "poster", "background") and re.search(r"https?:|//|data:", decoded_val, re.IGNORECASE):
                self.external_refs.append(f"<{t} {attr}>")
            if attr == "ping" and decoded_val:
                self.external_refs.append(f"<{t} ping=...>")
            if attr == "xlink:href" and _EXTERNAL_URL_RE.match(decoded_val):
                self.external_refs.append(f"<{t} xlink:href={decoded_val[:40]}>")
            if attr == "href" and t not in ("a", "area") and _EXTERNAL_URL_RE.match(decoded_val):
                if not (t == "image" and decoded_val.lower().startswith("data:image/")):
                    self.external_refs.append(f"<{t} href={decoded_val[:40]}>")
            # 3. 禁止 <base>、<frameset>、<iframe srcdoc>、以及所有外域资源/表单/导航跳转
            if t in ("base", "frameset"):
                self.external_refs.append(f"<{t}>")
            elif t == "iframe" and attr == "srcdoc" and decoded_val:
                if self._depth >= 2:
                    self.external_refs.append("<iframe srcdoc>")
                else:
                    sub = _SecurityHTMLParser(depth=self._depth + 1)
                    sub.feed(decoded_val)
                    sub.close()
                    self.external_refs.extend(sub.external_refs)
                    self.inline_events.extend(sub.inline_events)
                    self.dangerous_urls.extend(sub.dangerous_urls)
                    self.script_chunks.extend(sub.script_chunks)
                    self.style_chunks.extend(sub.style_chunks)
            elif attr in ("src", "data") and t in ("script", "iframe", "frame", "object", "embed", "img", "audio", "video", "source", "input", "track"):
                if decoded_val and (_EXTERNAL_URL_RE.match(decoded_val) or ".." in decoded_val):
                    # 允许静态小图片 data:image/*，但严禁 data:text/html / data:text/javascript / http(s)
                    if not (t == "img" and decoded_val.lower().startswith("data:image/")):
                        self.external_refs.append(f"<{t} {attr}={decoded_val[:40]}>")
            elif t == "link" and attr == "href" and _EXTERNAL_URL_RE.match(decoded_val):
                self.external_refs.append(f"<link href={decoded_val[:40]}>")
            elif t in ("form", "button", "input") and attr in ("action", "formaction") and _EXTERNAL_URL_RE.match(decoded_val):
                self.external_refs.append(f"<{t} {attr}={decoded_val[:40]}>")
            elif t in ("animate", "set") and attr in ("values", "to", "from", "by"):
                for seg in decoded_val.split(";"):
                    part = seg.strip()
                    if part and _EXTERNAL_URL_RE.match(part) and not part.lower().startswith("data:image/"):
                        self.external_refs.append(f"<{t} {attr}={part[:40]}>")
            elif t == "meta" and attr == "content" and re.search(r"https?:|//|data\s*:", decoded_val, re.IGNORECASE):
                if any((ak or "").lower() == "http-equiv" and (av or "").lower() == "refresh" for ak, av in attrs):
                    self.external_refs.append("<meta refresh>")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "script":
            self.close_scripts += 1
            self.in_script = False
        elif t == "style":
            self.close_styles += 1
            self.in_style = False

    def handle_data(self, data: str) -> None:
        if self.in_script and data:
            self.script_chunks.append(data)
        elif self.in_style and data:
            self.style_chunks.append(data)


def _get_slug_lock(slug: str) -> asyncio.Lock:
    lock = _SLUG_LOCKS.get(slug)
    if lock is None:
        lock = asyncio.Lock()
        _SLUG_LOCKS[slug] = lock
    return lock


def _atomic_write_text(path: Path, content: str) -> None:
    """使用同目录临时文件 + os.replace 原子落盘。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = content.encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp_", suffix=".part", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp_path), str(path))
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except Exception as cleanup_err:
            logger.debug("[MicroPluginWorkbench] 清理临时文件失败: %s", cleanup_err)
        raise


def workbench_root() -> Path:
    from app.core.paths import DATA_DIR

    root = Path(DATA_DIR) / "micro_plugins"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sanitize_slug(raw: str) -> str:
    s = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower()).strip("-_")
    if len(s) < 2:
        s = f"plugin-{int(datetime.now().timestamp()) % 100000}"
    return s[:48]


def _bump_patch_version(ver: str) -> str:
    parts = [int(p) for p in re.findall(r"\d+", ver or "1.0.0")[:3]]
    while len(parts) < 3:
        parts.append(0)
    parts[2] += 1
    return f"{parts[0]}.{parts[1]}.{parts[2]}"


def _normalize_permissions(perms: Any) -> List[str]:
    if not isinstance(perms, list):
        return []
    out: List[str] = []
    for p in perms:
        val = str(p or "").strip()
        if val in _VALID_PERM_SET and val not in out:
            out.append(val)
    return out


def _normalize_slots(slots: Any) -> List[str]:
    if isinstance(slots, str):
        slots = [slots]
    if not isinstance(slots, list):
        return list(DEFAULT_SLOTS)
    out: List[str] = []
    for s in slots:
        val = str(s or "").strip()
        if val in _VALID_SLOT_SET and val not in out:
            out.append(val)
    return out or list(DEFAULT_SLOTS)


def _normalize_nav_order(raw_order: Any) -> int:
    try:
        val = int(raw_order)
    except (TypeError, ValueError):
        return 100
    return max(0, min(9999, val))


def _normalize_icon(raw_icon: Any) -> str:
    val = str(raw_icon or "").strip()[:64]
    if not val or "<" in val or ">" in val or "javascript:" in val.lower() or "data:text/html" in val.lower():
        return ""
    return val


_PERMISSION_CODE_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("fs.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?(?:novels\s*\.\s*list|fs\s*\.\s*(?:read|list|pick))\s*\(")),
    ("fs.write", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?fs\s*\.\s*write\s*\(")),
    ("ai.chat", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?ai\s*\.\s*chat\s*\(")),
    ("storage", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?storage\s*\.\s*(?:get|set|remove)\s*\(")),
    ("ui.toast", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?ui\s*\.\s*toast\s*\(")),
    ("clipboard.write", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?clipboard\s*\.\s*write\s*\(")),
    ("net.fetch", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?net\s*\.\s*fetch\s*\(")),
    ("context.book.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*book\s*\.\s*read\s*\(")),
    ("context.chapter.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*chapter\s*\.\s*read\s*\(")),
    ("context.selection.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*selection\s*\.\s*read\s*\(")),
    ("context.chapter.write", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*chapter\s*\.\s*write\s*\(")),
)


def _infer_required_permissions(code_text: str) -> List[str]:
    text = code_text or ""
    inferred: List[str] = []
    for perm, pat in _PERMISSION_CODE_PATTERNS:
        if pat.search(text) and perm not in inferred:
            inferred.append(perm)
    return inferred


def _static_self_check(html_text: str) -> Dict[str, Any]:
    """HTMLParser + JS 规则双层安全与结构自检（落盘、回滚、导出前强制执行）。"""
    checks: List[Dict[str, Any]] = []
    raw = html_text or ""
    stripped = raw.strip()
    byte_len = len(raw.encode("utf-8", errors="ignore"))

    size_ok = len(stripped) >= 80 and byte_len <= _MAX_HTML_BYTES
    checks.append({
        "name": "体积与非空校验",
        "ok": size_ok,
        "detail": (
            f"源码长度 {len(stripped)} 字符（{round(byte_len / 1024, 1)} KB）"
            if size_ok
            else ("源码过短（不足 80 字符）" if len(stripped) < 80 else "源码超过 2 MB 上限")
        ),
    })

    parser = _SecurityHTMLParser()
    try:
        parser.feed(raw)
        parser.close()
    except Exception as exc:
        logger.debug("[MicroPluginWorkbench] HTMLParser 异常: %s", exc)

    ends_html = stripped.lower().endswith("</html>")
    checks.append({
        "name": "完整 HTML 闭合（防截断）",
        "ok": parser.has_doc_tag and ends_html,
        "detail": (
            "包含完整文档结构并以 </html> 正常收尾"
            if (parser.has_doc_tag and ends_html)
            else "源码缺少完整 HTML 结构或生成被截断（未以 </html> 结尾），请分步迭代"
        ),
    })

    script_balanced = parser.open_scripts == parser.close_scripts
    checks.append({
        "name": "脚本标签配对",
        "ok": script_balanced,
        "detail": (
            f"<script> 标签配对完整（{parser.open_scripts} 对）"
            if script_balanced
            else f"<script> 未正确闭合（开 {parser.open_scripts} / 闭 {parser.close_scripts}）"
        ),
    })

    style_balanced = parser.open_styles == parser.close_styles
    checks.append({
        "name": "样式标签配对",
        "ok": style_balanced,
        "detail": (
            f"<style> 标签配对完整（{parser.open_styles} 对）"
            if style_balanced
            else f"<style> 未正确闭合（开 {parser.open_styles} / 闭 {parser.close_styles}）"
        ),
    })

    all_css = "\n".join(parser.style_chunks)
    ext_ok = len(parser.external_refs) == 0 and not _CSS_EXTERNAL_RE.search(all_css)
    checks.append({
        "name": "零外链脚本与外部跳转",
        "ok": ext_ok,
        "detail": (
            "纯离线内联/本地资源实现，无外域脚本、框架、表单提交或 CSS 外链"
            if ext_ok
            else "检测到禁止的外部引用或 CSS @import/url()"
        ),
    })

    all_script = "\n".join(parser.script_chunks)
    net_hit = bool(_NETWORK_API_RE.search(all_script))
    checks.append({
        "name": "零直连网络外带",
        "ok": not net_hit,
        "detail": (
            "无直连 fetch / XHR / WebSocket / import() / Image.src 外带"
            if not net_hit
            else "检测到直连网络或动态模块外带调用（请改用宿主 window.libai 接口）"
        ),
    })

    exec_ok = (
        not parser.inline_events
        and not parser.dangerous_urls
        and not _DANGEROUS_EXEC_RE.search(all_script)
    )
    checks.append({
        "name": "无高危动态执行与内联事件",
        "ok": exec_ok,
        "detail": (
            "无 eval / Function / javascript: / 内联 on* 事件或字符混淆"
            if exec_ok
            else "检测到 eval / Function / setTimeout字符串 / 内联 on* 事件或编码协议，已拦截"
        ),
    })

    passed = all(c["ok"] for c in checks)
    return {"passed": passed, "checks": checks}


def _safe_load_manifest(mpath: Path, slug: str) -> Tuple[Dict[str, Any], bool]:
    """安全加载并按白名单字段重建 manifest.json，容忍损坏不抛 500。"""
    default_meta: Dict[str, Any] = {
        "id": slug,
        "name": slug[:32],
        "description": "",
        "category": "自定义工具",
        "version": "1.0.0",
        "entry": "index.html",
        "slots": list(DEFAULT_SLOTS),
        "nav_order": 100,
        "icon": "",
        "permissions": [],
        "builtin": slug in _STARTER_MAP,
        "updated_at": "",
        "history": [],
    }
    try:
        raw = json.loads(mpath.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return default_meta, True
    except Exception as exc:
        logger.debug("[MicroPluginWorkbench] manifest %s 解析失败: %s", mpath, exc)
        return default_meta, True

    history_raw = raw.get("history")
    history: List[Dict[str, Any]] = []
    if isinstance(history_raw, list):
        for item in history_raw[-30:]:
            if not isinstance(item, dict):
                continue
            history.append({
                "version": str(item.get("version") or "1.0.0"),
                "prompt": str(item.get("prompt") or ""),
                "summary": str(item.get("summary") or ""),
                "checks": item.get("checks") if isinstance(item.get("checks"), list) else [],
                "passed": bool(item.get("passed", True)),
                "has_snapshot": bool(item.get("has_snapshot", False)),
                "timestamp": str(item.get("timestamp") or ""),
            })

    entry = str(raw.get("entry") or "index.html").strip()
    if not _SAFE_REL_FILE_RE.match(entry):
        entry = "index.html"

    clean = {
        "id": slug,
        "name": str(raw.get("name") or slug)[:32],
        "description": str(raw.get("description") or "")[:500],
        "category": str(raw.get("category") or "自定义工具")[:40],
        "version": str(raw.get("version") or "1.0.0")[:24],
        "entry": entry,
        "slots": _normalize_slots(raw.get("slots")),
        "nav_order": _normalize_nav_order(raw.get("nav_order")),
        "icon": _normalize_icon(raw.get("icon")),
        "permissions": _normalize_permissions(raw.get("permissions")),
        "builtin": bool(raw.get("builtin", slug in _STARTER_MAP)),
        "updated_at": str(raw.get("updated_at") or ""),
        "history": history,
    }
    return clean, False


def _save_snapshot(pdir: Path, version: str, html_text: str) -> bool:
    snap_dir = pdir / "snapshots"
    snap_dir.mkdir(parents=True, exist_ok=True)
    safe_ver = re.sub(r"[^0-9A-Za-z._-]", "_", version or "1.0.0")
    snap_path = snap_dir / f"{safe_ver}.html"
    _atomic_write_text(snap_path, html_text)
    snaps = sorted(snap_dir.glob("*.html"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in snaps[_MAX_SNAPSHOTS:]:
        try:
            old.unlink()
        except Exception as err:
            logger.debug("[MicroPluginWorkbench] 清理旧快照失败 %s: %s", old, err)
    return True


def _list_snapshot_versions(pdir: Path) -> List[str]:
    snap_dir = pdir / "snapshots"
    if not snap_dir.is_dir():
        return []
    return [p.stem for p in sorted(snap_dir.glob("*.html"), key=lambda f: f.stat().st_mtime, reverse=True)]


# ==================== 3 个精选内置模板（支持 window.libai 宿主桥 + 权限声明） ====================

_STARTER_FANQIE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>番茄风向标推荐模拟器</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background: #f5f6f8; color: #1f2329; }
  .app { max-width: 430px; margin: 0 auto; min-height: 100vh; background: #fff; box-shadow: 0 0 24px rgba(0,0,0,.06); display: flex; flex-direction: column; }
  .top { padding: 12px 14px 8px; border-bottom: 1px solid #f0f0f0; position: sticky; top: 0; background: #fff; z-index: 5; }
  .tabs { display: flex; gap: 18px; align-items: center; font-size: 15px; font-weight: 600; color: #646a73; }
  .tabs span.active { color: #ff5a1f; font-size: 17px; }
  .controls { display: flex; gap: 6px; margin-top: 10px; flex-wrap: wrap; }
  .controls input { flex: 1; min-width: 120px; padding: 6px 10px; border: 1px solid #e5e6eb; border-radius: 8px; font-size: 12px; }
  .controls button { padding: 6px 11px; border: none; border-radius: 8px; background: #ff5a1f; color: #fff; font-size: 12px; cursor: pointer; }
  .controls button.ghost { background: #fff3ed; color: #ff5a1f; }
  .grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; padding: 12px; }
  .card { display: flex; gap: 8px; height: 78px; padding: 6px; border-radius: 10px; background: #fafafa; border: 1px solid #f0f1f5; cursor: pointer; overflow: hidden; }
  .card.mine { border-color: #ff5a1f; background: #fff8f5; }
  .cover { width: 48px; height: 64px; border-radius: 6px; flex-shrink: 0; display: flex; align-items: center; justify-content: center; color: #fff; font-size: 11px; font-weight: 700; text-align: center; padding: 4px; }
  .meta { flex: 1; min-width: 0; display: flex; flex-direction: column; justify-content: space-between; }
  .title { font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .desc { font-size: 11px; color: #8f959e; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .tag { font-size: 10px; color: #ff5a1f; background: #fff1eb; padding: 1px 6px; border-radius: 4px; width: fit-content; }
  .reader { display: none; flex-direction: column; flex: 1; padding: 16px; background: #f8f3e8; }
  .reader.show { display: flex; }
  .reader-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; font-size: 12px; }
  .reader-bar button { padding: 4px 10px; border: 1px solid #d9cbb3; background: #fff; border-radius: 6px; cursor: pointer; }
  .reader h2 { font-size: 18px; margin-bottom: 12px; }
  .reader p { font-size: 16px; line-height: 1.9; text-indent: 2em; margin-bottom: 12px; color: #2b261f; }
  .ctx-bar { font-size: 11px; color: #ff5a1f; background: #fff7f2; padding: 6px 12px; border-bottom: 1px solid #ffe4d6; display: none; justify-content: space-between; align-items: center; }
</style>
</head>
<body>
<div class="app">
  <div class="ctx-bar" id="ctxBar"><span id="ctxText"></span><button id="syncBtn" style="border:none;background:#ff5a1f;color:#fff;padding:2px 8px;border-radius:4px;font-size:10px;cursor:pointer;">同步书架</button></div>
  <div class="top">
    <div class="tabs">
      <span class="active">书城</span><span>风向标</span><span>短剧</span><span>听书</span>
    </div>
    <div class="controls">
      <input id="myTitle" placeholder="输入你的书名测试推流截断效果…" />
      <input id="myTag" placeholder="卖点标签（如：反派/修仙）" style="max-width:130px" />
      <button id="injectBtn">投射</button>
      <button class="ghost" id="shuffleBtn">换一批</button>
    </div>
  </div>
  <div id="feedView" class="grid"></div>
  <div id="readerView" class="reader">
    <div class="reader-bar">
      <button id="backBtn">← 返回推荐流</button>
      <div>
        <button id="sizeDownBtn">A-</button>
        <button id="sizeUpBtn">A+</button>
      </div>
    </div>
    <h2 id="rTitle"></h2>
    <div id="rBody"></div>
  </div>
</div>
<script>
  const colors = ["#e65100","#1565c0","#6a1b9a","#2e7d32","#c62828","#00695c","#283593","#4e342e"];
  let fontSize = 16;
  const ctx = window.__LIBAI_CONTEXT__ || null;
  const books = [
    { title: "暗世纪元：开局觉醒禁忌面板", tag: "高武 · 9.4分", desc: "所有人都在逃命，只有我能看到怪物血条。", mine: false, chapters: ["暴雨砸在锈迹斑斑的铁门上，林舟盯着视网膜左上角跳出的猩红倒计时。", "还有三分钟，整栋旧公寓就会被雾区吞没。"] },
    { title: "我用算盘修长生", tag: "仙侠 · 9.2分", desc: "宗门欠我三万灵石，这笔账连本带利怎么算？", mine: false, chapters: ["外门账房里算珠噼啪作响，陈砚抬起眼皮，盯着那张发黄的欠条。"] },
    { title: "退婚当天，女帝求我写休书", tag: "玄幻 · 9.1分", desc: "别问，问就是退婚流反杀。", mine: false, chapters: ["满堂宾客嗤笑声未落，大殿外的龙辇轰然停下。"] },
    { title: "重生2008：从县城小卖部到商业帝国", tag: "都市 · 9.5分", desc: "一张进货单改变一家人的命运。", mine: false, chapters: ["2008年夏天，蝉鸣吵得人心烦，柜台上的诺基亚屏幕亮起。"] },
    { title: "诡异复苏：我的规则比它更离谱", tag: "悬疑 · 9.3分", desc: "规则怪谈里唯一敢改规则的疯子。", mine: false, chapters: ["走廊尽头的404号房门牌，正在一滴一滴往下渗墨汁。"] },
    { title: "全宗门都是卧底，只有我认真修仙", tag: "轻小说 · 9.0分", desc: "师兄是魔教圣子，师姐是皇朝密探。", mine: false, chapters: ["早课钟响三声，演武场上却稀稀拉拉只来了我一个人。"] },
    { title: "大明：从锦衣卫小旗到摄政王", tag: "历史 · 9.4分", desc: "绣春刀出鞘，谁敢言不公。", mine: false, chapters: ["诏狱的油灯跳了一下，案卷上的朱批还未干透。"] },
    { title: "末世囤货：我在安全屋养了一座城", tag: "科幻 · 9.1分", desc: "零下七十度极寒，我屋里吃着火锅。", mine: false, chapters: ["距离极寒降临还有七十二小时，最后一批柴油刚刚入库。"] }
  ];
  if (ctx && ctx.novelTitle) {
    const bar = document.getElementById("ctxBar");
    bar.style.display = "flex";
    document.getElementById("ctxText").textContent = "已实时绑定当前作品：《" + ctx.novelTitle + "》（共 " + (ctx.chaptersCount || 0) + " 章）";
    const paras = String(ctx.firstChapterExcerpt || "").split(/\r?\n/).filter(Boolean);
    books[0] = {
      title: ctx.novelTitle,
      tag: "我的新书 · 实测",
      desc: ctx.novelSummary || "已自动载入当前项目简介",
      mine: true,
      chapters: paras.length ? paras : ["当前作品尚未写入第一章正文，可在编辑器中起草后实时预览。"]
    };
  }
  function render() {
    const el = document.getElementById("feedView");
    el.textContent = "";
    books.forEach((b, i) => {
      const card = document.createElement("div");
      card.className = "card" + (b.mine ? " mine" : "");
      const cover = document.createElement("div");
      cover.className = "cover";
      cover.style.background = colors[i % colors.length];
      cover.textContent = String(b.title || "").slice(0, 6);
      const meta = document.createElement("div");
      meta.className = "meta";
      const t = document.createElement("div");
      t.className = "title";
      t.title = b.title;
      t.textContent = b.title;
      const d = document.createElement("div");
      d.className = "desc";
      d.textContent = b.desc;
      const tag = document.createElement("span");
      tag.className = "tag";
      tag.textContent = b.tag;
      meta.append(t, d, tag);
      card.append(cover, meta);
      card.addEventListener("click", () => openBook(i));
      el.appendChild(card);
    });
  }
  function injectMine() {
    const t = document.getElementById("myTitle").value.trim() || "我的新书：一刀斩断因果";
    const tag = document.getElementById("myTag").value.trim() || "原创 · 9.6分";
    books[0] = { title: t, tag, desc: "已投射到首屏 1 号推荐位，点击可直接预览移动端首章排版。", mine: true, chapters: books[0].chapters };
    render();
    if (window.libai && window.libai.ui) {
      window.libai.ui.toast("已将书名投射到 1 号推荐位").catch(() => {});
    }
  }
  function shuffleBooks() {
    for (let i = books.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [books[i], books[j]] = [books[j], books[i]];
    }
    render();
  }
  function openBook(idx) {
    const b = books[idx];
    document.getElementById("feedView").style.display = "none";
    document.getElementById("readerView").classList.add("show");
    document.getElementById("rTitle").textContent = "第1章 · " + b.title;
    const body = document.getElementById("rBody");
    body.textContent = "";
    b.chapters.forEach((c) => {
      const p = document.createElement("p");
      p.style.fontSize = fontSize + "px";
      p.textContent = c;
      body.appendChild(p);
    });
  }
  document.getElementById("syncBtn").addEventListener("click", async () => {
    if (!window.libai || !window.libai.novels) return;
    try {
      const res = await window.libai.novels.list();
      if (res && Array.isArray(res.novels) && res.novels.length > 0) {
        books[1] = { title: res.novels[0].title || "书架首本", tag: "书架同步", desc: res.novels[0].description || "来自本地书架", mine: true, chapters: ["已通过 window.libai.novels.list() 读取书架作品。"] };
        render();
        window.libai.ui.toast("已同步书架 " + res.novels.length + " 部作品");
      }
    } catch (e) {
      if (window.libai.ui) window.libai.ui.toast(e.message || "读取失败");
    }
  });
  document.getElementById("injectBtn").addEventListener("click", injectMine);
  document.getElementById("shuffleBtn").addEventListener("click", shuffleBooks);
  document.getElementById("backBtn").addEventListener("click", () => {
    document.getElementById("readerView").classList.remove("show");
    document.getElementById("feedView").style.display = "grid";
  });
  document.getElementById("sizeDownBtn").addEventListener("click", () => {
    fontSize = Math.max(13, fontSize - 1);
    document.querySelectorAll("#rBody p").forEach((p) => { p.style.fontSize = fontSize + "px"; });
  });
  document.getElementById("sizeUpBtn").addEventListener("click", () => {
    fontSize = Math.min(22, fontSize + 1);
    document.querySelectorAll("#rBody p").forEach((p) => { p.style.fontSize = fontSize + "px"; });
  });
  render();
</script>
</body>
</html>"""

_STARTER_WORLD_MAP_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<title>互动世界地图与势力沙盘</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: -apple-system, "PingFang SC", sans-serif; background: #0f172a; color: #e2e8f0; height: 100vh; display: flex; flex-direction: column; }
  .bar { padding: 10px 14px; background: #1e293b; border-bottom: 1px solid #334155; display: flex; justify-content: space-between; align-items: center; font-size: 13px; gap: 8px; }
  .bar button { background: #3b82f6; color: #fff; border: none; border-radius: 6px; padding: 5px 12px; cursor: pointer; font-size: 12px; }
  .bar button.sec { background: #334155; }
  .wrap { flex: 1; display: flex; overflow: hidden; }
  .stage { flex: 1; position: relative; background: radial-gradient(circle at 50% 45%, #1e293b, #0f172a); overflow: hidden; }
  svg { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  .node { position: absolute; transform: translate(-50%, -50%); padding: 8px 12px; border-radius: 10px; background: #1e293b; border: 2px solid #38bdf8; cursor: grab; min-width: 96px; text-align: center; box-shadow: 0 6px 18px rgba(0,0,0,.35); user-select: none; }
  .node.active { border-color: #f59e0b; background: #292524; }
  .node small { display: block; font-size: 10px; color: #94a3b8; margin-top: 2px; }
  .info { width: 220px; background: #111827; border-left: 1px solid #334155; padding: 14px; font-size: 12.5px; line-height: 1.7; }
</style>
</head>
<body>
  <div class="bar">
    <strong id="mapTitle">互动世界地图沙盘（可拖拽节点）</strong>
    <div>
      <button id="saveBtn" class="sec">保存布局</button>
      <button id="addBtn">+ 新增据点</button>
    </div>
  </div>
  <div class="wrap">
    <div class="stage" id="stage"><svg id="lines"></svg></div>
    <div class="info" id="info">点击任意据点查看势力与剧情事件；拖动据点可自由布局。</div>
  </div>
<script>
  const ctx = window.__LIBAI_CONTEXT__ || null;
  if (ctx && ctx.novelTitle) {
    document.getElementById("mapTitle").textContent = "《" + ctx.novelTitle + "》势力沙盘（可拖拽）";
  }
  const nodes = [
    { id: 1, name: "青云外门", faction: "正道宗门", x: 25, y: 35, desc: "主角开局试毒之地，灵气稀薄但暗藏古丹炉。" },
    { id: 2, name: "黑风坊市", faction: "散修黑市", x: 60, y: 28, desc: "销赃与换取秘籍的核心中转站，暗线密布。" },
    { id: 3, name: "赤炎秘境", faction: "三百年一开", x: 70, y: 72, desc: "第一卷高潮副本，金手指第一次越阶反杀。" },
    { id: 4, name: "天机阁", faction: "中立情报", x: 30, y: 74, desc: "掌握各大势力悬赏与古籍线索。" }
  ];
  const edges = [[1,2],[2,3],[1,4],[4,3]];
  let activeId = 1;
  function showInfo(n) {
    const info = document.getElementById("info");
    info.textContent = "";
    const h = document.createElement("div");
    h.style.fontWeight = "700";
    h.style.marginBottom = "6px";
    h.textContent = n.name + " · " + n.faction;
    const p = document.createElement("div");
    p.style.color = "#cbd5e1";
    p.textContent = n.desc;
    info.append(h, p);
  }
  function render() {
    const stage = document.getElementById("stage");
    stage.querySelectorAll(".node").forEach((n) => n.remove());
    const svg = document.getElementById("lines");
    svg.textContent = "";
    edges.forEach(([a, b]) => {
      const na = nodes.find((n) => n.id === a), nb = nodes.find((n) => n.id === b);
      if (!na || !nb) return;
      const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("x1", na.x + "%");
      line.setAttribute("y1", na.y + "%");
      line.setAttribute("x2", nb.x + "%");
      line.setAttribute("y2", nb.y + "%");
      line.setAttribute("stroke", "#475569");
      line.setAttribute("stroke-width", "2");
      line.setAttribute("stroke-dasharray", "5,4");
      svg.appendChild(line);
    });
    nodes.forEach((n) => {
      const el = document.createElement("div");
      el.className = "node" + (n.id === activeId ? " active" : "");
      el.style.left = n.x + "%";
      el.style.top = n.y + "%";
      const s = document.createElement("strong");
      s.textContent = n.name;
      const sm = document.createElement("small");
      sm.textContent = n.faction;
      el.append(s, sm);
      el.addEventListener("mousedown", () => {
        activeId = n.id; showInfo(n);
        const rect = stage.getBoundingClientRect();
        const move = (ev) => {
          n.x = Math.max(8, Math.min(92, ((ev.clientX - rect.left) / rect.width) * 100));
          n.y = Math.max(10, Math.min(90, ((ev.clientY - rect.top) / rect.height) * 100));
          render();
        };
        const up = () => { window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up); };
        window.addEventListener("mousemove", move); window.addEventListener("mouseup", up);
      });
      stage.appendChild(el);
    });
  }
  document.getElementById("addBtn").addEventListener("click", () => {
    const id = nodes.length + 1;
    const item = { id, name: "新据点 #" + id, faction: "待定势力", x: 50, y: 50, desc: "拖动到合适位置并在 AI 迭代栏补充势力设定。" };
    nodes.push(item);
    edges.push([activeId, id]);
    activeId = id;
    showInfo(item);
    render();
  });
  document.getElementById("saveBtn").addEventListener("click", async () => {
    if (!window.libai || !window.libai.storage) return;
    try {
      await window.libai.storage.set("world_map_nodes", nodes);
      window.libai.ui.toast("已保存沙盘布局到插件隔离存储");
    } catch (e) {
      window.libai.ui.toast(e.message || "保存失败");
    }
  });
  (async () => {
    if (window.libai && window.libai.storage) {
      try {
        const saved = await window.libai.storage.get("world_map_nodes");
        if (Array.isArray(saved) && saved.length > 0) {
          nodes.splice(0, nodes.length, ...saved);
        }
      } catch (e) { /* 首次无数据忽略 */ }
    }
    showInfo(nodes[0]);
    render();
  })();
</script>
</body>
</html>"""

_STARTER_REALM_CALC_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<title>境界战力与经济账本沙盘</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: -apple-system, "PingFang SC", sans-serif; background: #f8fafc; color: #0f172a; padding: 16px; }
  .card { background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 14px; margin-bottom: 12px; }
  h2 { font-size: 16px; margin-bottom: 10px; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 10px; }
  input, select { padding: 6px 10px; border: 1px solid #cbd5e1; border-radius: 8px; font-size: 13px; }
  button { padding: 6px 12px; border: none; border-radius: 8px; background: #2563eb; color: #fff; cursor: pointer; font-size: 13px; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 8px; border-bottom: 1px solid #f1f5f9; text-align: left; }
  .warn { color: #dc2626; font-weight: 600; }
  .ok { color: #16a34a; font-weight: 600; }
</style>
</head>
<body>
  <div class="card">
    <h2 id="hdr">境界战力与经济账本沙盘（防数值崩坏）</h2>
    <div class="row">
      <input id="charName" placeholder="角色名（如：林舟）" />
      <select id="realm">
        <option value="100">炼气期 (100)</option>
        <option value="500">筑基期 (500)</option>
        <option value="2500">金丹期 (2500)</option>
        <option value="12000">元婴期 (12000)</option>
      </select>
      <input id="bonus" type="number" value="0" placeholder="金手指/法宝加成" style="width:130px" />
      <input id="gold" type="number" value="1000" placeholder="灵石/存款" style="width:110px" />
      <button id="addBtn">+ 登记角色</button>
    </div>
    <table>
      <thead><tr><th>角色</th><th>基础战力</th><th>总战力</th><th>灵石/资产</th><th>越阶预警</th></tr></thead>
      <tbody id="tbody"></tbody>
    </table>
  </div>
<script>
  const ctx = window.__LIBAI_CONTEXT__ || null;
  if (ctx && ctx.novelTitle) {
    document.getElementById("hdr").textContent = "《" + ctx.novelTitle + "》境界战力与经济账本";
  }
  const rows = [
    { name: "主角 · 炼气九层", base: 100, bonus: 180, gold: 3200 },
    { name: "内门大师兄 · 筑基初期", base: 500, bonus: 80, gold: 15000 }
  ];
  function render() {
    const tb = document.getElementById("tbody");
    tb.textContent = "";
    rows.forEach((r) => {
      const tr = document.createElement("tr");
      const total = r.base + r.bonus;
      const ratio = r.base > 0 ? total / r.base : 1;
      const cells = [r.name, String(r.base), String(total), String(r.gold), ratio > 3 ? "加成超 3 倍（注意战力膨胀）" : "数值健康"];
      cells.forEach((val, idx) => {
        const td = document.createElement("td");
        td.textContent = val;
        if (idx === 4) td.className = ratio > 3 ? "warn" : "ok";
        tr.appendChild(td);
      });
      tb.appendChild(tr);
    });
  }
  document.getElementById("addBtn").addEventListener("click", () => {
    const name = document.getElementById("charName").value.trim() || "新角色";
    const base = Number(document.getElementById("realm").value) || 100;
    const bonus = Number(document.getElementById("bonus").value) || 0;
    const gold = Number(document.getElementById("gold").value) || 0;
    rows.push({ name, base, bonus, gold });
    document.getElementById("charName").value = "";
    render();
  });
  render();
</script>
</body>
</html>"""

STARTER_TEMPLATES: List[Dict[str, Any]] = [
    {
        "slug": "fanqie-feed-sim",
        "name": "番茄风向标推荐模拟器",
        "description": "将书名、标签与第一章投射到移动端书城 2×4 推荐流，支持绑定当前作品与调用 window.libai 实时预演。",
        "category": "发布预演",
        "permissions": ["fs.read", "ui.toast"],
        "html": _STARTER_FANQIE_HTML,
    },
    {
        "slug": "world-map-sandbox",
        "name": "互动世界地图与势力沙盘",
        "description": "可视化拖拽据点、展示势力关系连线与节点剧情，支持通过 window.libai.storage 持久保存布局。",
        "category": "世界观工具",
        "permissions": ["storage", "ui.toast"],
        "html": _STARTER_WORLD_MAP_HTML,
    },
    {
        "slug": "realm-power-calc",
        "name": "境界战力与经济账本沙盘",
        "description": "追踪角色境界基础战力、法宝加成越阶预警与灵石/金钱流水，防止长篇战力膨胀与算错账。",
        "category": "防崩工具",
        "permissions": ["storage", "ui.toast"],
        "html": _STARTER_REALM_CALC_HTML,
    },
]

_STARTER_MAP: Dict[str, Dict[str, Any]] = {tpl["slug"]: tpl for tpl in STARTER_TEMPLATES}


def ensure_starter_plugins() -> None:
    root = workbench_root()
    now = datetime.now().isoformat(timespec="seconds")
    for tpl in STARTER_TEMPLATES:
        pdir = root / tpl["slug"]
        mpath = pdir / "manifest.json"
        hpath = pdir / "index.html"
        if not pdir.exists():
            pdir.mkdir(parents=True, exist_ok=True)
        if not hpath.is_file():
            _atomic_write_text(hpath, tpl["html"])
            _save_snapshot(pdir, "1.0.0", tpl["html"])
        if not mpath.is_file():
            check_res = _static_self_check(tpl["html"])
            meta = {
                "id": tpl["slug"],
                "name": tpl["name"][:32],
                "description": tpl["description"],
                "category": tpl["category"],
                "version": "1.0.0",
                "entry": "index.html",
                "permissions": tpl["permissions"],
                "builtin": True,
                "updated_at": now,
                "history": [
                    {
                        "version": "1.0.0",
                        "prompt": "内置精选模板初始化",
                        "summary": tpl["description"],
                        "checks": check_res["checks"],
                        "passed": check_res["passed"],
                        "has_snapshot": True,
                        "timestamp": now,
                    }
                ],
            }
            _atomic_write_text(mpath, json.dumps(meta, ensure_ascii=False, indent=2))


def _list_project_files(pdir: Path) -> List[str]:
    out: List[str] = []
    for f in sorted(pdir.iterdir()):
        if f.is_file() and f.suffix.lower() in _ALLOWED_FILE_EXTS and not f.name.startswith("."):
            out.append(f.name)
    return out


def list_micro_plugins() -> List[Dict[str, Any]]:
    ensure_starter_plugins()
    root = workbench_root()
    items: List[Dict[str, Any]] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or not _SLUG_RE.match(child.name):
            continue
        mpath = child / "manifest.json"
        hpath = child / "index.html"
        if not mpath.is_file() and not hpath.is_file():
            continue
        meta, corrupted = _safe_load_manifest(mpath, child.name) if mpath.is_file() else ({
            "id": child.name, "name": child.name[:32], "description": "", "category": "自定义工具",
            "version": "1.0.0", "entry": "index.html", "permissions": [],
            "builtin": child.name in _STARTER_MAP, "updated_at": "", "history": [],
        }, True)
        files = _list_project_files(child)
        items.append({
            "id": meta["id"],
            "name": meta["name"],
            "description": meta["description"],
            "category": meta["category"],
            "version": meta["version"],
            "permissions": meta["permissions"],
            "builtin": meta["builtin"],
            "corrupted": corrupted,
            "file_count": len(files),
            "has_html": hpath.is_file(),
            "updated_at": meta["updated_at"],
        })
    return items


def get_micro_plugin(slug: str) -> Dict[str, Any]:
    ensure_starter_plugins()
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    pdir = workbench_root() / slug
    mpath = pdir / "manifest.json"
    hpath = pdir / "index.html"
    if not pdir.is_dir() or (not mpath.is_file() and not hpath.is_file()):
        raise FileNotFoundError(f"未找到微插件：{slug}")
    meta, corrupted = _safe_load_manifest(mpath, slug) if mpath.is_file() else ({
        "id": slug, "name": slug[:32], "description": "", "category": "自定义工具",
        "version": "1.0.0", "entry": "index.html", "permissions": [],
        "builtin": slug in _STARTER_MAP, "updated_at": "", "history": [],
    }, True)
    html_text = hpath.read_text(encoding="utf-8", errors="replace") if hpath.is_file() else ""
    snap_versions = set(_list_snapshot_versions(pdir))
    for h in meta.get("history", []):
        safe_ver = re.sub(r"[^0-9A-Za-z._-]", "_", str(h.get("version") or ""))
        h["has_snapshot"] = safe_ver in snap_versions
    check_res = _static_self_check(html_text) if html_text else {"passed": False, "checks": []}

    file_names = _list_project_files(pdir)
    file_contents: Dict[str, str] = {}
    for fname in file_names:
        fpath = pdir / fname
        try:
            file_contents[fname] = fpath.read_text(encoding="utf-8", errors="replace")[:500_000]
        except Exception as err:
            logger.debug("[MicroPluginWorkbench] 读取文件 %s 失败: %s", fname, err)

    return {
        **meta,
        "id": slug,
        "corrupted": corrupted,
        "html": html_text,
        "checks": check_res,
        "snapshots": sorted(snap_versions, reverse=True),
        "files": file_names,
        "file_contents": file_contents,
    }


def create_micro_plugin(
    name: str,
    description: str = "",
    category: str = "自定义工具",
    template_id: str = "",
    permissions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    ensure_starter_plugins()
    clean_name = (name or "").strip()[:32]
    clean_desc = (description or "").strip()[:500]
    clean_cat = (category or "自定义工具").strip()[:40] or "自定义工具"
    if not clean_name:
        raise ValueError("微插件名称不能为空")
    slug = _sanitize_slug(clean_name if re.search(r"[a-zA-Z0-9]", clean_name) else f"plugin-{int(datetime.now().timestamp())}")
    pdir = workbench_root() / slug
    if pdir.exists():
        slug = f"{slug[:38]}-{int(datetime.now().timestamp()) % 10000}"
        pdir = workbench_root() / slug
    pdir.mkdir(parents=True, exist_ok=True)

    escaped_name = html_lib.escape(clean_name, quote=True)
    escaped_desc = html_lib.escape(clean_desc or "在中间对话栏输入你的创意或附带参考图，AI 将自动生成可交互界面。", quote=True)

    base_html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<title>{escaped_name}</title>
<style>
  body {{ font-family: -apple-system, "PingFang SC", sans-serif; padding: 24px; background: #f8fafc; color: #0f172a; }}
  .box {{ max-width: 560px; margin: 24px auto; background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 20px; }}
  h2 {{ font-size: 18px; margin-bottom: 8px; }}
  p {{ font-size: 13px; color: #475569; line-height: 1.7; }}
</style>
</head>
<body>
  <div class="box">
    <h2>{escaped_name}</h2>
    <p>{escaped_desc}</p>
  </div>
</body>
</html>"""
    perms = _normalize_permissions(permissions if permissions is not None else ["storage", "ui.toast"])
    if template_id and template_id in _STARTER_MAP:
        base_html = _STARTER_MAP[template_id]["html"]
        perms = list(_STARTER_MAP[template_id]["permissions"])

    now = datetime.now().isoformat(timespec="seconds")
    check_res = _static_self_check(base_html)
    meta = {
        "id": slug,
        "name": clean_name,
        "description": clean_desc,
        "category": clean_cat,
        "version": "1.0.0",
        "entry": "index.html",
        "slots": list(DEFAULT_SLOTS),
        "nav_order": 100,
        "icon": "",
        "permissions": perms,
        "builtin": False,
        "updated_at": now,
        "history": [
            {
                "version": "1.0.0",
                "prompt": "新建微插件",
                "summary": "初始化 manifest.json 与 index.html",
                "checks": check_res["checks"],
                "passed": check_res["passed"],
                "has_snapshot": True,
                "timestamp": now,
            }
        ],
    }
    _atomic_write_text(pdir / "index.html", base_html)
    _save_snapshot(pdir, "1.0.0", base_html)
    _atomic_write_text(pdir / "manifest.json", json.dumps(meta, ensure_ascii=False, indent=2))
    return get_micro_plugin(slug)


async def save_micro_plugin_source(slug: str, html_text: str, summary: str = "手动编辑源码") -> Dict[str, Any]:
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    lock = _get_slug_lock(slug)
    if lock.locked():
        raise RuntimeError("BUSY:该微插件正在处理中，请稍候再保存")

    async with lock:
        pdir = workbench_root() / slug
        mpath = pdir / "manifest.json"
        if not pdir.is_dir():
            raise FileNotFoundError(f"未找到微插件：{slug}")
        check_res = _static_self_check(html_text)
        if not check_res["passed"]:
            failed = [c["detail"] for c in check_res["checks"] if not c["ok"]]
            raise ValueError("安全/结构自检未通过：" + "；".join(failed))

        meta, _ = _safe_load_manifest(mpath, slug) if mpath.is_file() else ({
            "id": slug, "name": slug[:32], "description": "", "category": "自定义工具",
            "version": "1.0.0", "entry": "index.html", "permissions": [],
            "builtin": slug in _STARTER_MAP, "updated_at": "", "history": [],
        }, True)
        now = datetime.now().isoformat(timespec="seconds")
        new_ver = _bump_patch_version(meta.get("version", "1.0.0"))
        history = list(meta.get("history") or [])
        history.append({
            "version": new_ver,
            "prompt": "源码编辑",
            "summary": summary[:120],
            "checks": check_res["checks"],
            "passed": True,
            "has_snapshot": True,
            "timestamp": now,
        })
        meta["version"] = new_ver
        meta["updated_at"] = now
        meta["history"] = history[-30:]

        _atomic_write_text(pdir / "index.html", html_text)
        _save_snapshot(pdir, new_ver, html_text)
        _atomic_write_text(mpath, json.dumps(meta, ensure_ascii=False, indent=2))
        return get_micro_plugin(slug)


async def save_micro_plugin_file(slug: str, filename: str, content: str) -> Dict[str, Any]:
    """多文件微插件工程：安全保存工程内的 CSS / JS / manifest.json / HTML 文件。"""
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    fname = (filename or "").strip()
    if not _SAFE_REL_FILE_RE.match(fname):
        raise ValueError("非法的文件名，仅支持同目录字母数字文件")
    ext = Path(fname).suffix.lower()
    if ext not in _ALLOWED_FILE_EXTS:
        raise ValueError(f"不支持的文件类型：{ext}")
    if len(content.encode("utf-8", errors="ignore")) > _MAX_HTML_BYTES:
        raise ValueError("单个文件不能超过 2 MB")

    fname_lower = fname.lower()
    if fname_lower == "index.html":
        return await save_micro_plugin_source(slug, content, summary="编辑 index.html")

    lock = _get_slug_lock(slug)
    if lock.locked():
        raise RuntimeError("BUSY:该微插件正在处理中，请稍候再保存")

    async with lock:
        pdir = workbench_root() / slug
        if not pdir.is_dir():
            raise FileNotFoundError(f"未找到微插件：{slug}")

        if fname_lower == "manifest.json":
            try:
                parsed = json.loads(content)
                if not isinstance(parsed, dict):
                    raise ValueError("manifest.json 必须是 JSON 对象")
            except json.JSONDecodeError as exc:
                raise ValueError(f"manifest.json 格式错误：{exc.msg}")
            raw_perms = parsed.get("permissions", [])
            if not isinstance(raw_perms, list):
                raise ValueError("manifest.json 中的 permissions 必须是数组")
            bad_perms = [str(p) for p in raw_perms if str(p) not in _VALID_PERM_SET]
            if bad_perms:
                raise ValueError(f"存在未受支持的权限名：{', '.join(bad_perms)}（仅支持 {', '.join(VALID_PERMISSIONS)}）")
            _atomic_write_text(pdir / "manifest.json", json.dumps(parsed, ensure_ascii=False, indent=2))
            return get_micro_plugin(slug)

        # 所有附带 HTML 页面同样走完整 HTMLParser + JS 安全自检
        if ext in (".html", ".htm"):
            check_res = _static_self_check(content)
            if not check_res["passed"]:
                failed = [c["detail"] for c in check_res["checks"] if not c["ok"]]
                raise ValueError("HTML 文件安全自检未通过：" + "；".join(failed))

        if ext == ".css" and _CSS_EXTERNAL_RE.search(content):
            raise ValueError("CSS 文件禁止使用 @import 或外域 url()")

        if ext == ".js" and (_NETWORK_API_RE.search(content) or _DANGEROUS_EXEC_RE.search(content)):
            raise ValueError("JS 文件包含被禁止的网络外联或动态执行语法（请改用 window.libai）")

        _atomic_write_text(pdir / fname, content)
        return get_micro_plugin(slug)


async def rollback_micro_plugin(slug: str, target_version: str) -> Dict[str, Any]:
    """一键回滚到历史快照版本（同样强制执行安全自检门禁）。"""
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    lock = _get_slug_lock(slug)
    if lock.locked():
        raise RuntimeError("BUSY:该微插件正在处理中，请稍候再回滚")

    async with lock:
        pdir = workbench_root() / slug
        mpath = pdir / "manifest.json"
        if not pdir.is_dir():
            raise FileNotFoundError(f"未找到微插件：{slug}")
        safe_ver = re.sub(r"[^0-9A-Za-z._-]", "_", (target_version or "").strip())
        snap_path = pdir / "snapshots" / f"{safe_ver}.html"
        if not snap_path.is_file():
            raise FileNotFoundError(f"未找到版本 {target_version} 的快照")

        html_text = snap_path.read_text(encoding="utf-8")
        check_res = _static_self_check(html_text)
        if not check_res["passed"]:
            failed = [c["detail"] for c in check_res["checks"] if not c["ok"]]
            raise ValueError("目标快照未通过当前安全自检（已阻止不安全回滚）：" + "；".join(failed))

        meta, _ = _safe_load_manifest(mpath, slug) if mpath.is_file() else ({
            "id": slug, "name": slug[:32], "description": "", "category": "自定义工具",
            "version": "1.0.0", "entry": "index.html", "permissions": [],
            "builtin": slug in _STARTER_MAP, "updated_at": "", "history": [],
        }, True)
        now = datetime.now().isoformat(timespec="seconds")
        new_ver = _bump_patch_version(meta.get("version", "1.0.0"))
        history = list(meta.get("history") or [])
        history.append({
            "version": new_ver,
            "prompt": f"回滚到 v{target_version}",
            "summary": f"已从历史快照 v{target_version} 恢复（当前版本 v{new_ver}）",
            "checks": check_res["checks"],
            "passed": True,
            "has_snapshot": True,
            "timestamp": now,
        })
        meta["version"] = new_ver
        meta["updated_at"] = now
        meta["history"] = history[-30:]

        _atomic_write_text(pdir / "index.html", html_text)
        _save_snapshot(pdir, new_ver, html_text)
        _atomic_write_text(mpath, json.dumps(meta, ensure_ascii=False, indent=2))
        return get_micro_plugin(slug)


async def restore_builtin_plugin(slug: str) -> Dict[str, Any]:
    """将内置模板恢复为出厂默认源码，同时保留历史记录。"""
    if slug not in _STARTER_MAP:
        raise ValueError("仅内置精选模板支持恢复默认")
    tpl = _STARTER_MAP[slug]
    return await save_micro_plugin_source(slug, tpl["html"], summary="恢复内置模板出厂默认版本")


async def delete_micro_plugin(slug: str) -> bool:
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    lock = _get_slug_lock(slug)
    if lock.locked():
        raise RuntimeError("BUSY:该微插件正在生成或保存中，请先停止后再删除")
    async with lock:
        pdir = workbench_root() / slug
        if not pdir.exists():
            return False
        shutil.rmtree(pdir)
        return True


async def install_micro_plugin_to_libai(slug: str, *, enable: bool = False) -> Dict[str, Any]:
    """将工作台通过自检的微插件正式安装到梨白插件目录（`DATA_DIR/plugins/<slug>`）。"""
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    lock = _get_slug_lock(slug)
    if lock.locked():
        raise RuntimeError("BUSY:该微插件正在处理中，请稍候再安装")

    async with lock:
        plugin = get_micro_plugin(slug)
        if not plugin.get("checks", {}).get("passed"):
            raise ValueError("当前微插件未通过安全与结构自检，禁止安装")

        # 安装前对磁盘上完整工程文件逐一执行安全检查（不截断）
        src_dir = workbench_root() / slug
        for fname in plugin.get("files", []):
            src_file = src_dir / fname
            if not src_file.is_file():
                continue
            low = fname.lower()
            if low == "index.html":
                continue
            ftext = src_file.read_text(encoding="utf-8", errors="replace")
            if low.endswith((".html", ".htm")):
                sub_chk = _static_self_check(ftext)
                if not sub_chk["passed"]:
                    raise ValueError(f"附带页面 {fname} 未通过安全自检，禁止安装")
            elif low.endswith(".css") and _CSS_EXTERNAL_RE.search(ftext):
                raise ValueError(f"样式文件 {fname} 包含外链 @import/url()，禁止安装")
            elif low.endswith(".js") and (_NETWORK_API_RE.search(ftext) or _DANGEROUS_EXEC_RE.search(ftext)):
                raise ValueError(f"脚本文件 {fname} 包含禁止语法，禁止安装")

        from app.core.paths import DATA_DIR

        install_dir = Path(DATA_DIR) / "plugins" / slug
        existing_pj = install_dir / "plugin.json"
        if install_dir.exists():
            if not install_dir.is_dir():
                raise ValueError(f"目标路径 plugins/{slug} 不是有效目录，已拒绝安装")
            if any(install_dir.iterdir()):
                is_workbench_dir = False
                if existing_pj.is_file():
                    try:
                        old_pj = json.loads(existing_pj.read_text(encoding="utf-8"))
                        is_workbench_dir = isinstance(old_pj, dict) and old_pj.get("micro_workbench_slug") == slug
                    except Exception as err:
                        logger.debug("[MicroPluginWorkbench] 读取已有 plugin.json 失败: %s", err)
                if not is_workbench_dir:
                    raise ValueError(f"目标目录 plugins/{slug} 已被其他非工作台插件占用，为避免覆盖已拒绝安装")

        install_dir.mkdir(parents=True, exist_ok=True)
        for fname in plugin.get("files", []):
            src_file = src_dir / fname
            if src_file.is_file():
                shutil.copy2(str(src_file), str(install_dir / fname))

        # 使用 plugin_manager 支持的合法 kind="package" 写入 plugin.json，并严格校验入库结果
        slots = _normalize_slots(plugin.get("slots"))
        nav_order = _normalize_nav_order(plugin.get("nav_order"))
        icon = _normalize_icon(plugin.get("icon"))
        libai_manifest = {
            "id": slug,
            "name": plugin.get("name") or slug,
            "displayName": plugin.get("name") or slug,
            "version": plugin.get("version") or "1.0.0",
            "description": plugin.get("description") or "工作台自制微应用插件",
            "kind": "package",
            "entry": plugin.get("entry") or "index.html",
            "slots": slots,
            "nav_order": nav_order,
            "icon": icon,
            "permissions": plugin.get("permissions") or [],
            "micro_workbench_slug": slug,
        }
        _atomic_write_text(existing_pj, json.dumps(libai_manifest, ensure_ascii=False, indent=2))
        from app.services import plugin_manager as pm
        reg = await pm.install_plugin(source=str(install_dir), source_type=pm.SOURCE_LOCAL, enable=enable)
        if not isinstance(reg, dict) or not reg.get("success"):
            raise ValueError(str((reg or {}).get("message") or "微插件入库登记失败"))
        return {
            "slug": slug,
            "name": libai_manifest["name"],
            "version": libai_manifest["version"],
            "status": "registered",
            "install_path": str(install_dir),
            "slots": slots,
            "nav_order": nav_order,
            "icon": icon,
            "permissions": libai_manifest["permissions"],
        }


async def list_installed_micro_plugins(slot: Optional[str] = None) -> List[Dict[str, Any]]:
    """查询已登记并启用的微应用插件列表（可选按槽位过滤），按 (nav_order, installed_at) 排序。"""
    from app.services import plugin_manager as pm

    records = await pm.list_plugins()
    clean_slot = (slot or "").strip()
    items: List[Dict[str, Any]] = []
    for rec in records:
        manifest = rec.manifest if isinstance(rec.manifest, dict) else {}
        slug = str(manifest.get("micro_workbench_slug") or "").strip()
        if not slug or not _SLUG_RE.match(slug):
            continue
        if not rec.enabled:
            continue
        slots = _normalize_slots(manifest.get("slots"))
        if clean_slot and clean_slot not in slots:
            continue
        items.append({
            "plugin_id": rec.id,
            "slug": slug,
            "name": rec.display_name or manifest.get("displayName") or manifest.get("name") or slug,
            "description": str(manifest.get("description") or ""),
            "version": rec.version or str(manifest.get("version") or "1.0.0"),
            "entry": str(manifest.get("entry") or "index.html"),
            "slots": slots,
            "nav_order": _normalize_nav_order(manifest.get("nav_order")),
            "icon": _normalize_icon(manifest.get("icon")),
            "permissions": _normalize_permissions(manifest.get("permissions")),
            "installed_at": rec.installed_at or "",
        })
    items.sort(key=lambda x: (x["nav_order"], x["installed_at"], x["slug"]))
    return items


def get_micro_plugin_runtime(slug: str) -> Dict[str, Any]:
    """加载已安装（优先）或工作台中的微插件运行时产物与清单（供公共宿主安全渲染）。"""
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    from app.core.paths import DATA_DIR

    install_dir = Path(DATA_DIR) / "plugins" / slug
    pj = install_dir / "plugin.json"
    if install_dir.is_dir():
        if not pj.is_file():
            raise ValueError(f"已安装微插件 {slug} 缺少 plugin.json")
        raw_pj = json.loads(pj.read_text(encoding="utf-8"))
        if not isinstance(raw_pj, dict) or raw_pj.get("micro_workbench_slug") != slug:
            raise ValueError(f"已安装微插件 {slug} 的 plugin.json 清单无效")
        entry = str(raw_pj.get("entry") or "index.html").strip()
        if not _SAFE_REL_FILE_RE.match(entry):
            entry = "index.html"
        file_contents: Dict[str, str] = {}
        for child in sorted(install_dir.iterdir()):
            if (
                child.is_file()
                and child.name != "plugin.json"
                and child.suffix.lower() in _ALLOWED_FILE_EXTS
                and _SAFE_REL_FILE_RE.match(child.name)
                and child.stat().st_size <= _MAX_HTML_BYTES
            ):
                file_contents[child.name] = child.read_text(encoding="utf-8", errors="replace")
        html = file_contents.get(entry) or file_contents.get("index.html") or ""
        if not html:
            raise ValueError(f"已安装微插件 {slug} 缺少有效入口文件")
        return {
            "slug": slug,
            "name": str(raw_pj.get("displayName") or raw_pj.get("name") or slug),
            "description": str(raw_pj.get("description") or ""),
            "version": str(raw_pj.get("version") or "1.0.0"),
            "entry": entry,
            "slots": _normalize_slots(raw_pj.get("slots")),
            "nav_order": _normalize_nav_order(raw_pj.get("nav_order")),
            "icon": _normalize_icon(raw_pj.get("icon")),
            "permissions": _normalize_permissions(raw_pj.get("permissions")),
            "html": html,
            "file_contents": file_contents,
        }
    return get_micro_plugin(slug)


def _extract_html_from_llm(raw_text: str) -> str:
    text = (raw_text or "").strip()
    m = re.search(r"```(?:html)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if m:
        text = m.group(1).strip()
    idx = text.lower().find("<!doctype")
    if idx < 0:
        idx = text.lower().find("<html")
    if idx >= 0:
        text = text[idx:]
    end_idx = text.lower().rfind("</html>")
    if end_idx >= 0:
        text = text[: end_idx + len("</html>")]
    return text.strip()


async def ai_generate_micro_plugin(
    slug: str,
    prompt: str,
    *,
    novel_context: Optional[Dict[str, Any]] = None,
    reference_images: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """基于需求 + 多模态参考图 + 现有源码，调用统一 LLM 网关迭代微插件并强制通过安全与结构自检。"""
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ValueError("请输入你的插件需求描述")
    if len(clean_prompt) > _MAX_PROMPT_CHARS:
        raise ValueError(f"需求描述不能超过 {_MAX_PROMPT_CHARS} 字符")

    lock = _get_slug_lock(slug)
    if lock.locked():
        raise RuntimeError("BUSY:该微插件正在生成中，请等待当前迭代完成")

    async with lock:
        plugin = get_micro_plugin(slug)
        existing_html = plugin.get("html") or ""
        truncated_ctx_warn = len(existing_html) > _LARGE_HTML_PROMPT_THRESHOLD

        from app.core.llm_helper import call_llm

        system_prompt = (
            "你是资深前端微应用架构师，专精为网文作家构建离线、高颜值、单文件 HTML5 交互式微插件。\n"
            "必须严格遵守以下安全与工程规则：\n"
            "1. 输出完整的单个 HTML5 文件（以 <!DOCTYPE html> 开头，以 </html> 结尾），不要附带多余解释。\n"
            "2. 所有 CSS 与 JavaScript 必须内联在当前 HTML 内，禁止引用任何外部 CDN / 外域脚本 / 外域 iframe。\n"
            "3. 禁止使用 fetch / XMLHttpRequest / WebSocket / navigator.sendBeacon / import() / eval / Function() / on* 内联事件 / javascript: 协议。\n"
            "4. 优先使用 addEventListener 与 textContent 安全渲染，避免 innerHTML 拼接原始用户输入。\n"
            "5. 可调用宿主注入的 Promise 接口 window.libai（含 novels.list(), storage.get/set(), ai.chat({prompt}), ui.toast(msg), clipboard.write(txt)）与只读 window.__LIBAI_CONTEXT__。\n"
            "6. 页面需适配桌面宽屏与 390px 手机端预览，确保零 JS 报错且交互顺滑。\n"
            "7. 严禁在 setInterval / setTimeout / requestAnimationFrame 或页面加载时循环自动调用 window.libai.ai.chat()；所有 AI 调用必须由用户明确点击按钮触发，并展示进度、支持停止与报错提示。"
        )

        ctx_block = ""
        if novel_context and novel_context.get("novelTitle"):
            ctx_block = (
                f"\n\n【当前绑定作品上下文（可联动展示）】\n"
                f"书名：{str(novel_context.get('novelTitle'))[:80]}\n"
                f"简介：{str(novel_context.get('novelSummary') or '')[:300]}\n"
            )

        valid_imgs = [
            img for img in (reference_images or [])[:2]
            if isinstance(img, str) and img.startswith("data:image/") and len(img) < 6_000_000
        ]

        user_prompt = (
            f"微插件名称：{plugin.get('name')}\n"
            f"当前版本：{plugin.get('version')}\n"
            f"已声明权限：{', '.join(plugin.get('permissions') or []) or '无'}\n"
            f"用户迭代需求：{clean_prompt}"
            f"{ctx_block}\n\n"
            f"当前已有源码（请在此基础上迭代升级，保留核心可用交互）：\n"
            f"```html\n{existing_html[:_MAX_EXISTING_HTML_FOR_LLM]}\n```"
        )

        user_content: Any = user_prompt
        if valid_imgs:
            user_content = [{"type": "text", "text": user_prompt + "\n\n请重点参考附带的界面截图还原布局结构、配色层次与组件密度。"}]
            for img_url in valid_imgs:
                user_content.append({"type": "image_url", "image_url": {"url": img_url}})

        try:
            raw = await call_llm(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                temperature=0.5,
                max_tokens=4096,
            )
        except Exception as img_err:
            if not valid_imgs:
                raise
            logger.info("[MicroPluginWorkbench] 当前模型可能不支持图片输入，回退纯文本重试: %s", img_err)
            raw = await call_llm(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt + "\n\n（注：用户附带了参考图，但当前模型为纯文本模式，请按文字描述精准还原排版。）"},
                ],
                temperature=0.5,
                max_tokens=4096,
            )

        new_html = _extract_html_from_llm(raw if isinstance(raw, str) else str(raw))
        check_res = _static_self_check(new_html)
        if not check_res["passed"]:
            failed = [c["detail"] for c in check_res["checks"] if not c["ok"]]
            raise ValueError("AI 生成产物未通过安全/结构自检（未覆盖原版本）：" + "；".join(failed))

        pdir = workbench_root() / slug
        mpath = pdir / "manifest.json"
        meta, _ = _safe_load_manifest(mpath, slug) if mpath.is_file() else ({
            "id": slug, "name": slug[:32], "description": "", "category": "自定义工具",
            "version": "1.0.0", "entry": "index.html", "permissions": [],
            "builtin": slug in _STARTER_MAP, "updated_at": "", "history": [],
        }, True)
        existing_perms = _normalize_permissions(meta.get("permissions"))
        inferred_perms = _infer_required_permissions(new_html)
        added_perms = [p for p in inferred_perms if p not in existing_perms]
        merged_perms = existing_perms + added_perms
        meta["permissions"] = merged_perms

        now = datetime.now().isoformat(timespec="seconds")
        new_ver = _bump_patch_version(meta.get("version", "1.0.0"))
        history = list(meta.get("history") or [])
        perm_note = f"；自动补全权限：{', '.join(added_perms)}" if added_perms else ""
        history.append({
            "version": new_ver,
            "prompt": clean_prompt[:300],
            "summary": f"AI 迭代升级（{len(new_html)} 字符，全部安全与结构自检通过{perm_note}）",
            "checks": check_res["checks"],
            "passed": True,
            "has_snapshot": True,
            "timestamp": now,
        })
        meta["version"] = new_ver
        meta["updated_at"] = now
        meta["history"] = history[-30:]

        _atomic_write_text(pdir / "index.html", new_html)
        _save_snapshot(pdir, new_ver, new_html)
        _atomic_write_text(mpath, json.dumps(meta, ensure_ascii=False, indent=2))
        return {
            "plugin": get_micro_plugin(slug),
            "checks": check_res,
            "truncated_context_warning": truncated_ctx_warn,
        }
