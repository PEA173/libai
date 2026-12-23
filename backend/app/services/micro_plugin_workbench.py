"""微插件工作台服务（Micro-App Plugin Workbench，洁净室深度重构版）。

融合 OpenWrite 多文件微应用 + `window.libai` 宿主权限桥接 + Craft-Anything 证据自检理念：
- 每个微插件存储于 `DATA_DIR/micro_plugins/<slug>/`：
  - `manifest.json`（严格白名单字段 + 7 项声明式权限 + 版本号 + 迭代与自检历史）
  - `index.html`（及可选相对路径 `style.css` / `app.js` / 辅助文本文件）
  - `snapshots/<version>.html`（每版真实内容快照，最多保留 20 版，支持一键回滚）
- 首次访问自动初始化 8 个精选内置模板；存量未手改的官方模板自动升级到新版出厂
  （自检失败/权限缺失一并修复），手改过的保留并在 builtin_conflict 明示冲突：
  1. `fanqie-feed-sim`：番茄风向标推荐模拟器（支持绑定当前小说 + `window.libai` 实时预演）
  2. `world-map-sandbox`：互动世界地图与势力沙盘（可拖拽据点、新增节点与持久化保存）
  3. `realm-power-calc`：境界战力与经济账本沙盘（防战力崩坏与金钱算错账）
  4. `word-goal`：字数目标（storage 存目标/今日字数，读 context.stats.read）
  5. `pomodoro`：番茄钟（计时/轮次/storage 持久化）
  6. `character-relations`：人物关系（读 context.characters.read 渲染，无数据明示）
  7. `foreshadow-tracker`：伏笔追踪（真书伏笔库只读展示 + storage 本地增删、标记回收）
  8. `inspiration-dice`：灵感骰子（随机组合题材/冲突/钩子，可复制）
- 分级授权：context.*.read 默认只读；唯一写回 context.chapter.write 须用户逐次确认。
- 并发安全与落盘原子性：全部写操作共用 per-slug `asyncio.Lock`（忙时抛 `BUSY:` -> HTTP 409）+ 临时文件 `os.replace` 原子写。
- HTMLParser + JS 规则双层安全自检：拦截外域脚本/iframe/form/link、内联 `on*` 事件、实体编码 `javascript:`、`data:` 脚本、动态 `import(`、裸 `Function(`、`setTimeout/setInterval` 字符串、`fetch/XHR/WebSocket/sendBeacon` 与截断 HTML。
"""
from __future__ import annotations

import asyncio
import hashlib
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
    "command",
)
_VALID_SLOT_SET = set(VALID_SLOTS)
DEFAULT_SLOTS = ["nav_page"]

# 权限白名单只保留宿主桥（MicroPluginHost）真实实现的能力。
# 历史幽灵权限 fs.write / net.fetch 已移除：宿主从未实现，声明了也只会
# 在运行时回「未知宿主能力」；net 代理还会引入 SSRF 面，不做假权限。
# 旧 manifest 里残留的这两个名字会被 _normalize_permissions 静默剔除。
VALID_PERMISSIONS = (
    "fs.read",
    "ai.chat",
    "storage",
    "ui.toast",
    "clipboard.write",
    "context.book.read",
    "context.chapter.read",
    "context.selection.read",
    "context.characters.read",
    "context.outline.read",
    "context.stats.read",
    "context.foreshadows.read",
    "context.chapter.write",
)

# 只读上下文权限（分级授权的默认档）：只能读，不能改作品任何数据。
READONLY_CONTEXT_PERMISSIONS = (
    "context.book.read",
    "context.chapter.read",
    "context.selection.read",
    "context.characters.read",
    "context.outline.read",
    "context.stats.read",
    "context.foreshadows.read",
)
# 唯一写回权限：仅 editor_panel，且每次落字须用户在确认弹窗里逐次批准。
WRITE_CONTEXT_PERMISSIONS = ("context.chapter.write",)

# 选槽位即明示授予该槽位宿主只读上下文权限（界面文案同步说明）：
# editor_panel / incubation_widget 默认授予全部只读上下文（作品/人物/大纲/统计，
# editor_panel 另含章节与划词）。写回 context.chapter.write 永不槽位隐含：
# 只有代码实际调用 chapter.write 时才进入有效权限（见 _effective_permissions），
# 避免字数目标这类只读模板被标「可写回正文」；落字仍须用户逐次确认。
# nav_page / command 不隐含任何上下文权限，须在 manifest 里显式声明（生成时按代码推断补全）。
SLOT_IMPLIED_PERMISSIONS: Dict[str, Tuple[str, ...]] = {
    "editor_panel": (
        "context.book.read",
        "context.chapter.read",
        "context.selection.read",
        "context.characters.read",
        "context.outline.read",
        "context.stats.read",
        "context.foreshadows.read",
    ),
    "incubation_widget": (
        "context.book.read",
        "context.characters.read",
        "context.outline.read",
        "context.stats.read",
        "context.foreshadows.read",
    ),
}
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


def _validate_slots_input(slots: Any) -> List[str]:
    """用户显式提交的槽位必须全在白名单内，写错直接报错而不是静默回退默认。"""
    if slots is None:
        return list(DEFAULT_SLOTS)
    if isinstance(slots, str):
        slots = [slots]
    if not isinstance(slots, list) or not slots:
        raise ValueError(f"请至少选择一个安装位置（可选：{', '.join(VALID_SLOTS)}）")
    bad = [str(s) for s in slots if str(s or "").strip() not in _VALID_SLOT_SET]
    if bad:
        raise ValueError(f"存在未受支持的槽位名：{', '.join(bad)}（仅支持 {', '.join(VALID_SLOTS)}）")
    return _normalize_slots(slots)


def _merge_slot_permissions(perms: List[str], slots: List[str]) -> List[str]:
    out = list(perms)
    for slot in slots:
        for perm in SLOT_IMPLIED_PERMISSIONS.get(slot, ()):
            if perm not in out:
                out.append(perm)
    return out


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
    ("fs.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?novels\s*\.\s*list\s*\(")),
    ("ai.chat", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?ai\s*\.\s*chat\s*\(")),
    ("storage", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?storage\s*\.\s*(?:get|set|remove)\s*\(")),
    ("ui.toast", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?ui\s*\.\s*toast\s*\(")),
    ("clipboard.write", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?clipboard\s*\.\s*write\s*\(")),
    ("context.book.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*book\s*\.\s*read\s*\(")),
    ("context.chapter.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*chapter\s*\.\s*read\s*\(")),
    ("context.selection.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*selection\s*\.\s*read\s*\(")),
    ("context.characters.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*characters\s*\.\s*read\s*\(")),
    ("context.outline.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*outline\s*\.\s*read\s*\(")),
    ("context.stats.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*stats\s*\.\s*read\s*\(")),
    ("context.foreshadows.read", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*foreshadows\s*\.\s*read\s*\(")),
    ("context.chapter.write", re.compile(r"\b(?:window\s*\.\s*libai\s*\.\s*)?context\s*\.\s*chapter\s*\.\s*write\s*\(")),
)


def _infer_required_permissions(code_text: str) -> List[str]:
    text = code_text or ""
    inferred: List[str] = []
    for perm, pat in _PERMISSION_CODE_PATTERNS:
        if pat.search(text) and perm not in inferred:
            inferred.append(perm)
    return inferred


def _effective_permissions(perms: List[str], slots: List[str], code_text: str = "") -> List[str]:
    """有效权限 = 声明 + 槽位隐含只读；写回仅当代码实际调用 chapter.write 才保留。

    存量 manifest 里被旧版槽位隐含落盘的 chapter.write，若代码从未调用，
    在此过滤掉（官方只读模板不再误标写回）；真写回插件代码里必有调用，不受影响。
    """
    out = _merge_slot_permissions(_normalize_permissions(perms), slots)
    if "context.chapter.write" in out and "context.chapter.write" not in _infer_required_permissions(code_text):
        out = [x for x in out if x != "context.chapter.write"]
    return out


def _check_project_files(file_contents: Dict[str, str]) -> Optional[str]:
    """附带文件自检（与安装同口径）：返回首个失败原因，全过返回 None。"""
    for fname, content in (file_contents or {}).items():
        low = fname.lower()
        if low in ("index.html", "manifest.json", "plugin.json"):
            continue
        text = str(content)
        if low.endswith((".html", ".htm")) and not _static_self_check(text)["passed"]:
            return f"附带页面 {fname} 未通过安全自检"
        if low.endswith(".css") and _CSS_EXTERNAL_RE.search(text):
            return f"样式文件 {fname} 包含外链 @import/url()"
        if low.endswith(".js") and (_NETWORK_API_RE.search(text) or _DANGEROUS_EXEC_RE.search(text)):
            return f"脚本文件 {fname} 包含禁止语法"
    return None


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
        "template_version": "",
        "template_hash": "",
        "builtin_conflict": "",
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

    slots = _normalize_slots(raw.get("slots"))
    clean = {
        "id": slug,
        "name": str(raw.get("name") or slug)[:32],
        "description": str(raw.get("description") or "")[:500],
        "category": str(raw.get("category") or "自定义工具")[:40],
        "version": str(raw.get("version") or "1.0.0")[:24],
        "entry": entry,
        "slots": slots,
        "nav_order": _normalize_nav_order(raw.get("nav_order")),
        "icon": _normalize_icon(raw.get("icon")),
        # 权限清单完整返回：显式声明 + 槽位隐含合并（旧 manifest 缺新只读权限时在此补齐，
        # 不回写用户文件；下次保存/生成/改槽位时会自然落盘）。
        "permissions": _merge_slot_permissions(_normalize_permissions(raw.get("permissions")), slots),
        "builtin": bool(raw.get("builtin", slug in _STARTER_MAP)),
        "template_version": str(raw.get("template_version") or "")[:24],
        "template_hash": str(raw.get("template_hash") or "")[:80],
        "builtin_conflict": str(raw.get("builtin_conflict") or "")[:500],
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
  :root { --bg:#f5f6f8; --surface:#ffffff; --text:#1f2329; --muted:#646a73; --faint:#8f959e; --border:#e5e6eb; --card:#fafafa; --mine-bg:#fff8f5; --accent-soft:#fff1eb; --reader-bg:#f8f3e8; --reader-text:#2b261f; --ctx-bg:#fff7f2; }
  html[data-theme="dark"] { --bg:#111827; --surface:#1f2937; --text:#f9fafb; --muted:#d1d5db; --faint:#9ca3af; --border:#374151; --card:#243044; --mine-bg:#3a2417; --accent-soft:#431407; --reader-bg:#292524; --reader-text:#e7e5e4; --ctx-bg:#3a2417; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); }
  .app { max-width: 430px; margin: 0 auto; min-height: 100vh; background: var(--surface); box-shadow: 0 0 24px rgba(0,0,0,.06); display: flex; flex-direction: column; }
  .top { padding: 12px 14px 8px; border-bottom: 1px solid var(--border); position: sticky; top: 0; background: var(--surface); z-index: 5; }
  .tabs { display: flex; gap: 18px; align-items: center; font-size: 15px; font-weight: 600; color: var(--muted); }
  .tabs span.active { color: #ff5a1f; font-size: 17px; }
  .controls { display: flex; gap: 6px; margin-top: 10px; flex-wrap: wrap; }
  .controls input { flex: 1; min-width: 120px; padding: 6px 10px; border: 1px solid var(--border); border-radius: 8px; font-size: 12px; }
  .controls button { padding: 6px 11px; border: none; border-radius: 8px; background: #ff5a1f; color: #fff; font-size: 12px; cursor: pointer; }
  .controls button.ghost { background: var(--accent-soft); color: #ff5a1f; }
  .grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; padding: 12px; }
  .card { display: flex; gap: 8px; height: 78px; padding: 6px; border-radius: 10px; background: var(--card); border: 1px solid var(--border); cursor: pointer; overflow: hidden; }
  .card.mine { border-color: #ff5a1f; background: var(--mine-bg); }
  .cover { width: 48px; height: 64px; border-radius: 6px; flex-shrink: 0; display: flex; align-items: center; justify-content: center; color: #fff; font-size: 11px; font-weight: 700; text-align: center; padding: 4px; }
  .meta { flex: 1; min-width: 0; display: flex; flex-direction: column; justify-content: space-between; }
  .title { font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .desc { font-size: 11px; color: var(--faint); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .tag { font-size: 10px; color: #ff5a1f; background: var(--accent-soft); padding: 1px 6px; border-radius: 4px; width: fit-content; }
  .reader { display: none; flex-direction: column; flex: 1; padding: 16px; background: var(--reader-bg); }
  .reader.show { display: flex; }
  .reader-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; font-size: 12px; }
  .reader-bar button { padding: 4px 10px; border: 1px solid var(--border); background: var(--surface); color: var(--text); border-radius: 6px; cursor: pointer; }
  .reader h2 { font-size: 18px; margin-bottom: 12px; }
  .reader p { font-size: 16px; line-height: 1.9; text-indent: 2em; margin-bottom: 12px; color: var(--reader-text); }
  .ctx-bar { font-size: 11px; color: #ff5a1f; background: var(--ctx-bg); padding: 6px 12px; border-bottom: 1px solid var(--border); display: none; justify-content: space-between; align-items: center; }
  input { background: var(--surface); color: var(--text); }
  .sim-note { font-size: 11.5px; line-height: 1.6; color: var(--muted); background: var(--ctx-bg); border: 1px solid var(--border); border-radius: 8px; padding: 7px 10px; margin-top: 10px; }
</style>
</head>
<body>
<div class="app">
  <div class="ctx-bar" id="ctxBar"><span id="ctxText"></span><button id="syncBtn" style="border:none;background:#ff5a1f;color:#fff;padding:2px 8px;border-radius:4px;font-size:10px;cursor:pointer;">同步书架</button></div>
  <div class="top">
    <div class="tabs">
      <span class="active">书城推荐流（本地模拟）</span>
    </div>
    <div class="sim-note">本地模拟预演：下方书单与评分是本机虚构示例，只用来看书名在推荐流里的截断与排版效果，不是番茄小说的真实推荐、流量或风向标数据。</div>
    <div class="controls">
      <input id="myTitle" placeholder="输入你的书名测试推流截断效果…" />
      <input id="myTag" placeholder="卖点标签（如：反派/修仙）" style="max-width:130px" />
      <button id="injectBtn">投射</button>
      <button class="ghost" id="shuffleBtn">换一批</button>
      <button class="ghost" id="clearProjBtn">清除投射</button>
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
  (function () {
    function applyTheme(dark) { document.documentElement.setAttribute("data-theme", dark ? "dark" : "light"); }
    applyTheme(!!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches));
    function syncTheme() {
      if (window.libai && window.libai.ui && window.libai.ui.theme) {
        window.libai.ui.theme().then(function (t) { applyTheme(!!(t && t.dark)); }).catch(function () {});
      }
    }
    syncTheme();
    setInterval(syncTheme, 3000);
  })();
  const colors = ["#e65100","#1565c0","#6a1b9a","#2e7d32","#c62828","#00695c","#283593","#4e342e"];
  let fontSize = 16;
  const ctx = window.__LIBAI_CONTEXT__ || null;
  function cleanTitle(t) { return String(t || "").trim().replace(/^《+/, "").replace(/》+$/, ""); }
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
    document.getElementById("ctxText").textContent = "已实时绑定当前作品：《" + cleanTitle(ctx.novelTitle) + "》（共 " + (ctx.chaptersCount || 0) + " 章）";
    const paras = String(ctx.firstChapterExcerpt || "").split(/\\r?\\n/).filter(Boolean);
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
    if (window.libai && window.libai.storage) {
      window.libai.storage.set("fanqie_feed_projection", { title: t, tag: tag }).catch(function () {});
    }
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
  document.getElementById("clearProjBtn").addEventListener("click", async () => {
    document.getElementById("myTitle").value = "";
    document.getElementById("myTag").value = "";
    if (window.libai && window.libai.storage) {
      try { await window.libai.storage.remove("fanqie_feed_projection"); } catch (e) { /* 无投射记录忽略 */ }
    }
    if (window.libai && window.libai.ui) window.libai.ui.toast("已清除投射记录，刷新后恢复示例书单首位");
  });
  render();
  (async () => {
    if (window.libai && window.libai.storage) {
      try {
        const saved = await window.libai.storage.get("fanqie_feed_projection");
        const data = saved && saved.value && typeof saved.value === "object" ? saved.value : saved;
        if (data && data.title) {
          document.getElementById("myTitle").value = String(data.title);
          document.getElementById("myTag").value = String(data.tag || "");
          books[0] = { title: String(data.title), tag: String(data.tag || "原创"), desc: "已恢复上次投射到首屏 1 号推荐位（本地模拟）。", mine: true, chapters: books[0].chapters };
          render();
        }
      } catch (e) { /* 首次无投射记录忽略 */ }
    }
  })();
</script>
</body>
</html>"""

_STARTER_WORLD_MAP_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>互动世界地图与势力沙盘</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  :root { --bg:#eef2f7; --bar:#ffffff; --text:#0f172a; --muted:#64748b; --border:#cbd5e1; --stage1:#f8fafc; --stage2:#e2e8f0; --node:#ffffff; --node-active:#fffbeb; --info:#ffffff; --line:#94a3b8; --sec:#e2e8f0; --sec-text:#0f172a; --input-bg:#ffffff; }
  html[data-theme="dark"] { --bg:#0f172a; --bar:#1e293b; --text:#e2e8f0; --muted:#94a3b8; --border:#334155; --stage1:#1e293b; --stage2:#0f172a; --node:#1e293b; --node-active:#292524; --info:#111827; --line:#475569; --sec:#334155; --sec-text:#e2e8f0; --input-bg:#1e293b; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); height: 100vh; display: flex; flex-direction: column; }
  .bar { padding: 10px 14px; background: var(--bar); border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; font-size: 13px; gap: 8px; flex-wrap: wrap; }
  .bar button { background: #3b82f6; color: #fff; border: none; border-radius: 6px; padding: 5px 12px; cursor: pointer; font-size: 12px; }
  .bar button.sec { background: var(--sec); color: var(--sec-text); }
  .wrap { flex: 1; display: flex; overflow: hidden; }
  .stage { flex: 1; position: relative; background: radial-gradient(circle at 50% 45%, var(--stage1), var(--stage2)); overflow: hidden; }
  svg { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
  .node { position: absolute; transform: translate(-50%, -50%); padding: 8px 12px; border-radius: 10px; background: var(--node); border: 2px solid #38bdf8; cursor: grab; min-width: 96px; text-align: center; box-shadow: 0 6px 18px rgba(0,0,0,.18); user-select: none; color: var(--text); }
  .node.active { border-color: #f59e0b; background: var(--node-active); }
  .node small { display: block; font-size: 10px; color: var(--muted); margin-top: 2px; }
  .empty { position: absolute; left: 50%; top: 44%; transform: translate(-50%, -50%); max-width: 420px; text-align: center; font-size: 13.5px; line-height: 1.9; color: var(--muted); padding: 0 16px; }
  .info { width: 250px; background: var(--info); border-left: 1px solid var(--border); padding: 14px; font-size: 12.5px; line-height: 1.7; overflow-y: auto; }
  .info h3 { font-size: 13px; margin-bottom: 8px; }
  .info label { display: block; font-size: 12px; color: var(--muted); margin-top: 8px; }
  .info input { width: 100%; padding: 6px 9px; border: 1px solid var(--border); border-radius: 7px; font-size: 12.5px; background: var(--input-bg); color: var(--text); margin-top: 3px; }
  .info .btns { display: flex; gap: 7px; flex-wrap: wrap; margin-top: 12px; }
  .info button { background: #3b82f6; color: #fff; border: none; border-radius: 6px; padding: 5px 11px; cursor: pointer; font-size: 12px; }
  .info button.ghost { background: var(--sec); color: var(--sec-text); }
  .info button.danger { background: #fee2e2; color: #b91c1c; }
  .hint { color: var(--muted); font-size: 12px; margin-top: 10px; line-height: 1.7; }
</style>
</head>
<body>
  <div class="bar">
    <strong id="mapTitle">互动世界地图沙盘（可拖拽据点）</strong>
    <div>
      <button id="saveBtn" class="sec">保存布局</button>
      <button id="addBtn">+ 新增据点</button>
    </div>
  </div>
  <div class="wrap">
    <div class="stage" id="stage">
      <svg id="lines"></svg>
      <div class="empty" id="emptyBox">沙盘是空的：还没有任何据点。点右上角「+ 新增据点」放第一个据点，再拖到合适位置；这里不会拿示例据点冒充你的世界观。</div>
    </div>
    <div class="info" id="info">
      <h3 id="infoTitle">据点详情</h3>
      <div id="infoDesc">点击任意据点查看并编辑；拖动据点可自由布局，松手自动保存。</div>
      <label>据点名称<input id="fName" placeholder="据点名称" /></label>
      <label>所属势力<input id="fFaction" placeholder="如：正道宗门" /></label>
      <label>剧情说明<input id="fDesc" placeholder="这里发生什么剧情" /></label>
      <div class="btns">
        <button id="saveNodeBtn">保存据点</button>
        <button id="delNodeBtn" class="danger">删除据点</button>
      </div>
      <div class="hint">新增据点会自动与当前选中据点连线；据点与连线一起存进插件隔离存储，刷新不丢。</div>
    </div>
  </div>
<script>
  (function () {
    function applyTheme(dark) { document.documentElement.setAttribute("data-theme", dark ? "dark" : "light"); }
    applyTheme(!!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches));
    function syncTheme() {
      if (window.libai && window.libai.ui && window.libai.ui.theme) {
        window.libai.ui.theme().then(function (t) { applyTheme(!!(t && t.dark)); }).catch(function () {});
      }
    }
    syncTheme();
    setInterval(syncTheme, 3000);
  })();
  var nodes = [];
  var edges = [];
  var activeId = null;
  var bookTitle = "";
  var storageKey = "world_map_state";
  function cleanTitle(t) { return String(t || "").trim().replace(/^《+/, "").replace(/》+$/, ""); }
  function toast(msg) {
    if (window.libai && window.libai.ui) { window.libai.ui.toast(msg).catch(function () {}); }
  }
  function bookKeyOf(ctx) {
    if (!ctx) return "world_map_state";
    var id = ctx.novelId || ctx.id || "";
    if (id) return "world_map_state:" + String(id).slice(0, 60);
    var t = cleanTitle(ctx.novelTitle || ctx.title || "");
    return t ? "world_map_state:" + t.slice(0, 40) : "world_map_state";
  }
  function activeNode() {
    var found = null;
    nodes.forEach(function (n) { if (n.id === activeId) found = n; });
    return found;
  }
  async function persist(announce) {
    if (!window.libai || !window.libai.storage) {
      if (announce) toast("当前环境无插件存储，布局只在本次打开期间有效");
      return;
    }
    try {
      await window.libai.storage.set(storageKey, { bookTitle: bookTitle, nodes: nodes, edges: edges });
      if (announce) toast("已保存沙盘布局（据点与连线）到插件隔离存储");
    } catch (e) {
      toast("保存布局失败：" + (e && e.message ? e.message : "未知原因"));
    }
  }
  function showInfo(n) {
    if (!n) {
      document.getElementById("infoTitle").textContent = "据点详情";
      document.getElementById("infoDesc").textContent = "还没有选中据点。新增或点击一个据点后，可在这里改名、改势力、改说明或删除。";
      document.getElementById("fName").value = "";
      document.getElementById("fFaction").value = "";
      document.getElementById("fDesc").value = "";
      return;
    }
    document.getElementById("infoTitle").textContent = n.name + " · " + (n.faction || "未定势力");
    document.getElementById("infoDesc").textContent = n.desc || "暂无剧情说明，可在下方补充。";
    document.getElementById("fName").value = n.name;
    document.getElementById("fFaction").value = n.faction || "";
    document.getElementById("fDesc").value = n.desc || "";
  }
  function render() {
    var stage = document.getElementById("stage");
    stage.querySelectorAll(".node").forEach(function (n) { n.remove(); });
    document.getElementById("emptyBox").style.display = nodes.length === 0 ? "block" : "none";
    var svg = document.getElementById("lines");
    svg.textContent = "";
    edges.forEach(function (pair) {
      var a = pair[0], b = pair[1];
      var na = null, nb = null;
      nodes.forEach(function (n) { if (n.id === a) na = n; if (n.id === b) nb = n; });
      if (!na || !nb) return;
      var line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("x1", na.x + "%");
      line.setAttribute("y1", na.y + "%");
      line.setAttribute("x2", nb.x + "%");
      line.setAttribute("y2", nb.y + "%");
      line.style.stroke = "var(--line)";
      line.setAttribute("stroke-width", "2");
      line.setAttribute("stroke-dasharray", "5,4");
      svg.appendChild(line);
    });
    nodes.forEach(function (n) {
      var el = document.createElement("div");
      el.className = "node" + (n.id === activeId ? " active" : "");
      el.style.left = n.x + "%";
      el.style.top = n.y + "%";
      var s = document.createElement("strong");
      s.textContent = n.name;
      var sm = document.createElement("small");
      sm.textContent = n.faction || "未定势力";
      el.append(s, sm);
      el.addEventListener("mousedown", function () {
        activeId = n.id;
        showInfo(n);
        render();
        var rect = stage.getBoundingClientRect();
        var moved = false;
        var move = function (ev) {
          moved = true;
          n.x = Math.max(8, Math.min(92, ((ev.clientX - rect.left) / rect.width) * 100));
          n.y = Math.max(10, Math.min(90, ((ev.clientY - rect.top) / rect.height) * 100));
          render();
        };
        var up = function () {
          window.removeEventListener("mousemove", move);
          window.removeEventListener("mouseup", up);
          if (moved) persist(false);
        };
        window.addEventListener("mousemove", move);
        window.addEventListener("mouseup", up);
      });
      stage.appendChild(el);
    });
  }
  document.getElementById("addBtn").addEventListener("click", function () {
    var id = Date.now() + Math.floor(Math.random() * 1000);
    var item = {
      id: id,
      name: "新据点",
      faction: "待定势力",
      x: 30 + Math.floor(Math.random() * 40),
      y: 30 + Math.floor(Math.random() * 40),
      desc: ""
    };
    if (activeId !== null && activeNode()) edges.push([activeId, id]);
    nodes.push(item);
    activeId = id;
    showInfo(item);
    render();
    persist(false);
    toast("已新增据点，在右侧改名后点「保存据点」");
  });
  document.getElementById("saveNodeBtn").addEventListener("click", function () {
    var n = activeNode();
    if (!n) { toast("先新增或选中一个据点"); return; }
    var name = document.getElementById("fName").value.trim();
    if (!name) { toast("据点名称不能为空"); return; }
    n.name = name;
    n.faction = document.getElementById("fFaction").value.trim() || "待定势力";
    n.desc = document.getElementById("fDesc").value.trim();
    showInfo(n);
    render();
    persist(false);
    toast("已保存据点：" + n.name);
  });
  document.getElementById("delNodeBtn").addEventListener("click", function () {
    var n = activeNode();
    if (!n) { toast("先选中要删除的据点"); return; }
    nodes = nodes.filter(function (x) { return x.id !== n.id; });
    edges = edges.filter(function (pair) { return pair[0] !== n.id && pair[1] !== n.id; });
    activeId = nodes.length ? nodes[0].id : null;
    showInfo(activeNode());
    render();
    persist(false);
    toast("已删除据点：" + n.name);
  });
  document.getElementById("saveBtn").addEventListener("click", function () { persist(true); });
  (async function init() {
    var ctx = window.__LIBAI_CONTEXT__ || null;
    if ((!ctx || !ctx.novelTitle) && window.libai && window.libai.context && window.libai.context.book) {
      try { ctx = await window.libai.context.book.read(); } catch (e) { ctx = ctx || null; }
    }
    bookTitle = cleanTitle(ctx && (ctx.novelTitle || ctx.title));
    storageKey = bookKeyOf(ctx);
    if (bookTitle) {
      document.getElementById("mapTitle").textContent = "《" + bookTitle + "》势力沙盘（可拖拽据点）";
    }
    if (window.libai && window.libai.storage) {
      try {
        var saved = await window.libai.storage.get(storageKey);
        var data = saved && saved.value && typeof saved.value === "object" ? saved.value : saved;
        if (data && Array.isArray(data.nodes)) {
          nodes = data.nodes.filter(function (n) { return n && typeof n === "object" && n.name; });
          edges = Array.isArray(data.edges) ? data.edges.filter(function (pair) {
            return Array.isArray(pair) && pair.length === 2;
          }) : [];
        } else if (storageKey === "world_map_state") {
          var legacy = await window.libai.storage.get("world_map_nodes");
          var legacyList = legacy && legacy.value && Array.isArray(legacy.value) ? legacy.value : legacy;
          if (Array.isArray(legacyList) && legacyList.length) {
            nodes = legacyList.filter(function (n) { return n && typeof n === "object" && n.name; });
            edges = [];
          }
        }
      } catch (e) { /* 首次无数据忽略 */ }
    }
    activeId = nodes.length ? nodes[0].id : null;
    showInfo(activeNode());
    render();
  })();
</script>
</body>
</html>"""

_STARTER_REALM_CALC_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>境界战力与经济账本沙盘</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  :root { --bg:#f8fafc; --surface:#ffffff; --text:#0f172a; --muted:#64748b; --border:#e2e8f0; --border2:#cbd5e1; --ghost:#e2e8f0; --warn:#dc2626; --ok:#16a34a; }
  html[data-theme="dark"] { --bg:#0f172a; --surface:#1e293b; --text:#e2e8f0; --muted:#94a3b8; --border:#334155; --border2:#475569; --ghost:#334155; --warn:#f87171; --ok:#4ade80; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); padding: 16px; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 14px; margin-bottom: 12px; }
  h2 { font-size: 16px; margin-bottom: 6px; }
  .sub { font-size: 12.5px; color: var(--muted); line-height: 1.7; margin-bottom: 10px; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-bottom: 10px; }
  input, select { padding: 6px 10px; border: 1px solid var(--border2); border-radius: 8px; font-size: 13px; background: var(--surface); color: var(--text); }
  button { padding: 6px 12px; border: none; border-radius: 8px; background: #2563eb; color: #fff; cursor: pointer; font-size: 13px; }
  button.ghost { background: var(--ghost); color: var(--text); }
  button.danger { background: #fee2e2; color: #b91c1c; }
  button.small { padding: 4px 9px; font-size: 12px; margin-right: 6px; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 8px; border-bottom: 1px solid var(--border); text-align: left; }
  .warn { color: var(--warn); font-weight: 600; }
  .ok { color: var(--ok); font-weight: 600; }
  .empty { font-size: 13.5px; color: var(--muted); line-height: 1.8; padding: 14px 4px; }
</style>
</head>
<body>
  <div class="card">
    <h2 id="hdr">境界战力与经济账本沙盘（防数值崩坏）</h2>
    <div class="sub" id="bookLine">正在确认绑定作品…登记的角色会存进本插件隔离存储，刷新不丢。</div>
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
      <button id="cancelEditBtn" class="ghost" style="display:none">取消编辑</button>
    </div>
    <div id="emptyBox" class="empty" style="display:none">账本是空的：还没有登记任何角色。在上方填角色名、境界、加成与灵石，点「登记角色」记第一条；这里不会拿示例角色冒充你的设定。</div>
    <table id="tbl">
      <thead><tr><th>角色</th><th>境界</th><th>基础战力</th><th>总战力</th><th>灵石/资产</th><th>越阶预警</th><th>操作</th></tr></thead>
      <tbody id="tbody"></tbody>
    </table>
  </div>
<script>
  (function () {
    function applyTheme(dark) { document.documentElement.setAttribute("data-theme", dark ? "dark" : "light"); }
    applyTheme(!!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches));
    function syncTheme() {
      if (window.libai && window.libai.ui && window.libai.ui.theme) {
        window.libai.ui.theme().then(function (t) { applyTheme(!!(t && t.dark)); }).catch(function () {});
      }
    }
    syncTheme();
    setInterval(syncTheme, 3000);
  })();
  var rows = [];
  var editingId = "";
  var bookTitle = "";
  var storageKey = "realm_power_rows";
  function cleanTitle(t) { return String(t || "").trim().replace(/^《+/, "").replace(/》+$/, ""); }
  function toast(msg) {
    if (window.libai && window.libai.ui) { window.libai.ui.toast(msg).catch(function () {}); }
  }
  function bookKeyOf(ctx) {
    if (!ctx) return "realm_power_rows";
    var id = ctx.novelId || ctx.id || "";
    if (id) return "realm_power_rows:" + String(id).slice(0, 60);
    var t = cleanTitle(ctx.novelTitle || ctx.title || "");
    return t ? "realm_power_rows:" + t.slice(0, 40) : "realm_power_rows";
  }
  async function persist() {
    if (!window.libai || !window.libai.storage) {
      toast("当前环境无插件存储，账本只在本次打开期间有效");
      return;
    }
    try {
      await window.libai.storage.set(storageKey, { bookTitle: bookTitle, rows: rows });
    } catch (e) {
      toast("保存账本失败：" + (e && e.message ? e.message : "未知原因"));
    }
  }
  function render() {
    var tb = document.getElementById("tbody");
    tb.textContent = "";
    document.getElementById("emptyBox").style.display = rows.length === 0 ? "block" : "none";
    document.getElementById("tbl").style.display = rows.length === 0 ? "none" : "table";
    rows.forEach(function (r) {
      var tr = document.createElement("tr");
      var total = r.base + r.bonus;
      var ratio = r.base > 0 ? total / r.base : 1;
      var cells = [r.name, r.realmLabel || "", String(r.base), String(total), String(r.gold), ratio > 3 ? "加成超 3 倍（注意战力膨胀）" : "数值健康"];
      cells.forEach(function (val, idx) {
        var td = document.createElement("td");
        td.textContent = val;
        if (idx === 5) td.className = ratio > 3 ? "warn" : "ok";
        tr.appendChild(td);
      });
      var ops = document.createElement("td");
      var editBtn = document.createElement("button");
      editBtn.className = "ghost small";
      editBtn.textContent = "编辑";
      editBtn.addEventListener("click", function () { startEdit(r); });
      var delBtn = document.createElement("button");
      delBtn.className = "danger small";
      delBtn.textContent = "删除";
      delBtn.addEventListener("click", function () {
        rows = rows.filter(function (x) { return x.id !== r.id; });
        if (editingId === r.id) cancelEdit();
        persist();
        render();
        toast("已删除角色：" + r.name);
      });
      ops.append(editBtn, delBtn);
      tr.appendChild(ops);
      tb.appendChild(tr);
    });
  }
  function startEdit(r) {
    editingId = r.id;
    document.getElementById("charName").value = r.name;
    var sel = document.getElementById("realm");
    var matched = false;
    for (var i = 0; i < sel.options.length; i++) {
      if (Number(sel.options[i].value) === r.base) { sel.selectedIndex = i; matched = true; }
    }
    if (!matched) sel.selectedIndex = 0;
    document.getElementById("bonus").value = String(r.bonus);
    document.getElementById("gold").value = String(r.gold);
    document.getElementById("addBtn").textContent = "保存修改";
    document.getElementById("cancelEditBtn").style.display = "inline-block";
  }
  function cancelEdit() {
    editingId = "";
    document.getElementById("charName").value = "";
    document.getElementById("bonus").value = "0";
    document.getElementById("gold").value = "1000";
    document.getElementById("addBtn").textContent = "+ 登记角色";
    document.getElementById("cancelEditBtn").style.display = "none";
  }
  document.getElementById("cancelEditBtn").addEventListener("click", cancelEdit);
  document.getElementById("addBtn").addEventListener("click", function () {
    var name = document.getElementById("charName").value.trim();
    if (!name) { toast("先填角色名再登记"); return; }
    var sel = document.getElementById("realm");
    var base = Number(sel.value) || 100;
    var realmLabel = sel.options[sel.selectedIndex] ? sel.options[sel.selectedIndex].textContent : "";
    var bonus = Number(document.getElementById("bonus").value) || 0;
    var gold = Number(document.getElementById("gold").value) || 0;
    if (editingId) {
      rows.forEach(function (r) {
        if (r.id === editingId) { r.name = name; r.base = base; r.realmLabel = realmLabel; r.bonus = bonus; r.gold = gold; }
      });
      toast("已保存修改：" + name);
      cancelEdit();
    } else {
      rows.push({
        id: String(Date.now()) + "-" + Math.floor(Math.random() * 100000),
        name: name, base: base, realmLabel: realmLabel, bonus: bonus, gold: gold
      });
      document.getElementById("charName").value = "";
      toast("已登记角色：" + name);
    }
    persist();
    render();
  });
  (async function init() {
    var ctx = window.__LIBAI_CONTEXT__ || null;
    if ((!ctx || !ctx.novelTitle) && window.libai && window.libai.context && window.libai.context.book) {
      try { ctx = await window.libai.context.book.read(); } catch (e) { ctx = ctx || null; }
    }
    bookTitle = cleanTitle(ctx && (ctx.novelTitle || ctx.title));
    storageKey = bookKeyOf(ctx);
    if (bookTitle) {
      document.getElementById("hdr").textContent = "《" + bookTitle + "》境界战力与经济账本";
      document.getElementById("bookLine").textContent = "已绑定作品《" + bookTitle + "》，账本按这本书单独存进插件隔离存储，刷新不丢。";
    } else {
      document.getElementById("bookLine").textContent = "未绑定作品：账本存在插件的通用隔离存储里；绑定作品后会按书分开存。";
    }
    if (window.libai && window.libai.storage) {
      try {
        var saved = await window.libai.storage.get(storageKey);
        var data = saved && saved.value && typeof saved.value === "object" ? saved.value : saved;
        var list = Array.isArray(data) ? data : (data && Array.isArray(data.rows) ? data.rows : []);
        rows = list.filter(function (r) { return r && typeof r === "object" && r.name; }).map(function (r, i) {
          return {
            id: String(r.id || ("row-" + i)),
            name: String(r.name),
            base: Number(r.base) || 100,
            realmLabel: String(r.realmLabel || ""),
            bonus: Number(r.bonus) || 0,
            gold: Number(r.gold) || 0
          };
        });
      } catch (e) { /* 首次无数据忽略 */ }
    }
    render();
  })();
</script>
</body>
</html>"""

_STARTER_WORD_GOAL_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>字数目标</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  :root { --bg:#f8fafc; --surface:#ffffff; --text:#0f172a; --muted:#64748b; --border:#e2e8f0; --border2:#cbd5e1; --ghost:#e2e8f0; --track:#e2e8f0; --warn-text:#b45309; }
  html[data-theme="dark"] { --bg:#0f172a; --surface:#1e293b; --text:#e2e8f0; --muted:#94a3b8; --border:#334155; --border2:#475569; --ghost:#334155; --track:#334155; --warn-text:#fbbf24; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); padding: 16px; }
  .wrap { max-width: 560px; margin: 0 auto; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin-bottom: 12px; }
  h2 { font-size: 17px; margin-bottom: 6px; }
  .sub { font-size: 12.5px; color: var(--muted); line-height: 1.7; }
  .big { font-size: 34px; font-weight: 800; margin: 10px 0 2px; }
  .big small { font-size: 14px; color: var(--muted); font-weight: 600; }
  .bar { height: 12px; background: var(--ghost); border-radius: 999px; overflow: hidden; margin: 10px 0; }
  .fill { height: 100%; width: 0; background: #2563eb; border-radius: 999px; transition: width .3s; }
  .fill.done { background: #16a34a; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 10px; }
  label { font-size: 13px; color: var(--muted); }
  input { padding: 7px 10px; border: 1px solid var(--border2); border-radius: 8px; font-size: 13px; width: 120px; }
  button { padding: 7px 14px; border: none; border-radius: 8px; background: #2563eb; color: #fff; cursor: pointer; font-size: 13px; }
  button.ghost { background: var(--ghost); color: var(--text); }
  .hint { font-size: 12px; color: var(--warn-text); margin-top: 8px; line-height: 1.6; }
  input, select { background: var(--surface); color: var(--text); }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h2>字数目标</h2>
    <div class="sub" id="sourceText">正在读取今日字数…</div>
    <div class="big"><span id="todayNum">0</span> <small>/ <span id="goalNum">3000</span> 字</small></div>
    <div class="bar"><div class="fill" id="fill"></div></div>
    <div class="sub" id="remainText"></div>
    <div class="sub" id="totalText"></div>
    <div class="hint" id="hintText"></div>
  </div>
  <div class="card">
    <div class="row">
      <label>每日目标（字）</label>
      <input id="goalInput" type="number" min="100" step="100" value="3000" />
    </div>
    <div class="row">
      <label>手动今日字数</label>
      <input id="manualInput" type="number" min="0" step="100" value="0" />
      <span class="sub">读不到作品统计时用这个数，次日自动清零</span>
    </div>
    <div class="row">
      <button id="saveBtn">保存目标</button>
      <button id="refreshBtn" class="ghost">重新读取统计</button>
    </div>
  </div>
</div>
<script>
  (function () {
    function applyTheme(dark) { document.documentElement.setAttribute("data-theme", dark ? "dark" : "light"); }
    applyTheme(!!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches));
    function syncTheme() {
      if (window.libai && window.libai.ui && window.libai.ui.theme) {
        window.libai.ui.theme().then(function (t) { applyTheme(!!(t && t.dark)); }).catch(function () {});
      }
    }
    syncTheme();
    setInterval(syncTheme, 3000);
  })();
  var state = { goal: 3000, manualDate: "", manualWords: 0 };
  var statsToday = null;
  var statsTotal = null;
  function todayKey() {
    var d = new Date();
    var m = String(d.getMonth() + 1).padStart(2, "0");
    var day = String(d.getDate()).padStart(2, "0");
    return d.getFullYear() + "-" + m + "-" + day;
  }
  function toast(msg) {
    if (window.libai && window.libai.ui) { window.libai.ui.toast(msg).catch(function () {}); }
  }
  function pickNum(obj, keys) {
    if (!obj || typeof obj !== "object") return null;
    for (var i = 0; i < keys.length; i++) {
      var v = obj[keys[i]];
      if (typeof v === "number" && isFinite(v)) return v;
      if (typeof v === "string" && v.trim() !== "" && isFinite(Number(v))) return Number(v);
    }
    return null;
  }
  function render() {
    var manual = state.manualDate === todayKey() ? state.manualWords : 0;
    var today = statsToday !== null ? statsToday : manual;
    var goal = state.goal > 0 ? state.goal : 3000;
    var pct = Math.min(100, Math.round(today * 100 / goal));
    document.getElementById("todayNum").textContent = String(today);
    document.getElementById("goalNum").textContent = String(goal);
    var fill = document.getElementById("fill");
    fill.style.width = pct + "%";
    fill.className = "fill" + (today >= goal ? " done" : "");
    document.getElementById("remainText").textContent = today >= goal
      ? "今日目标已达成（" + pct + "%），可以收工或再冲一章。"
      : "已完成 " + pct + "%，还差 " + (goal - today) + " 字。";
    document.getElementById("totalText").textContent = statsTotal !== null
      ? "全书累计约 " + statsTotal + " 字。"
      : "";
    document.getElementById("sourceText").textContent = statsToday !== null
      ? "今日字数来自当前作品统计（只读）。"
      : "未读到作品统计，下方显示的是手动填写的今日字数。";
    document.getElementById("goalInput").value = String(goal);
    document.getElementById("manualInput").value = String(manual);
  }
  async function readStats() {
    statsToday = null;
    statsTotal = null;
    var hint = document.getElementById("hintText");
    hint.textContent = "";
    if (!window.libai || !window.libai.context || !window.libai.context.stats) {
      hint.textContent = "当前环境没有作品统计桥接（请在编辑器扩展面板或绑定作品后打开），先用手动字数。";
      render();
      return;
    }
    try {
      var res = await window.libai.context.stats.read();
      var data = res && res.stats && typeof res.stats === "object" ? res.stats : res;
      statsToday = pickNum(data, ["todayWords", "today_words", "wordsToday", "dailyWords", "today"]);
      statsTotal = pickNum(data, ["totalWords", "totalWordCount", "total_words", "wordCount", "words", "total"]);
      if (statsToday === null) {
        hint.textContent = "已连接作品，但统计里没有今日字数，先用手动字数。";
      }
    } catch (e) {
      hint.textContent = "读取作品统计失败：" + (e && e.message ? e.message : "未知原因") + "。先用手动字数。";
    }
    render();
  }
  async function save() {
    var goal = Number(document.getElementById("goalInput").value) || 3000;
    var manual = Number(document.getElementById("manualInput").value) || 0;
    state.goal = Math.max(100, Math.round(goal));
    state.manualWords = Math.max(0, Math.round(manual));
    state.manualDate = todayKey();
    render();
    if (window.libai && window.libai.storage) {
      try {
        await window.libai.storage.set("word_goal_state", state);
        toast("字数目标已保存");
      } catch (e) {
        toast("保存失败：" + (e && e.message ? e.message : "未知原因"));
      }
    } else {
      toast("当前环境无插件存储，目标只在本次打开期间有效");
    }
  }
  document.getElementById("saveBtn").addEventListener("click", save);
  document.getElementById("refreshBtn").addEventListener("click", readStats);
  (async function init() {
    if (window.libai && window.libai.storage) {
      try {
        var saved = await window.libai.storage.get("word_goal_state");
        var data = saved && saved.value && typeof saved.value === "object" ? saved.value : saved;
        if (data && typeof data === "object") {
          if (Number(data.goal) > 0) state.goal = Number(data.goal);
          state.manualDate = String(data.manualDate || "");
          state.manualWords = Math.max(0, Number(data.manualWords) || 0);
        }
      } catch (e) { /* 首次无数据忽略 */ }
    }
    render();
    readStats();
  })();
</script>
</body>
</html>"""

_STARTER_POMODORO_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>番茄钟</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  :root { --bg:#fff7ed; --surface:#ffffff; --text:#1c1917; --muted:#78716c; --border:#fed7aa; --track:#ffedd5; --ghost:#e7e5e4; --border2:#d6d3d1; }
  html[data-theme="dark"] { --bg:#1c1917; --surface:#292524; --text:#f5f5f4; --muted:#a8a29e; --border:#44403c; --track:#44403c; --ghost:#44403c; --border2:#57534e; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); padding: 16px; }
  .wrap { max-width: 480px; margin: 0 auto; text-align: center; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; padding: 20px 16px; margin-bottom: 12px; }
  h2 { font-size: 17px; }
  .mode { font-size: 14px; font-weight: 700; color: #ea580c; margin-top: 8px; }
  .mode.break { color: #16a34a; }
  .clock { font-size: 64px; font-weight: 800; letter-spacing: 2px; margin: 6px 0; font-variant-numeric: tabular-nums; }
  .bar { height: 10px; background: var(--track); border-radius: 999px; overflow: hidden; margin: 10px 0; }
  .fill { height: 100%; width: 0; background: #f97316; border-radius: 999px; }
  .fill.break { background: #22c55e; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; justify-content: center; align-items: center; margin-top: 12px; }
  button { padding: 8px 16px; border: none; border-radius: 8px; background: #ea580c; color: #fff; cursor: pointer; font-size: 14px; }
  button.ghost { background: var(--ghost); color: var(--text); }
  button.small { padding: 5px 10px; font-size: 12.5px; }
  label { font-size: 13px; color: var(--muted); }
  input { padding: 6px 8px; border: 1px solid var(--border2); border-radius: 8px; font-size: 13px; width: 72px; text-align: center; }
  .sub { font-size: 13px; color: var(--muted); line-height: 1.8; }
  input, select { background: var(--surface); color: var(--text); }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h2>番茄钟</h2>
    <div class="mode" id="modeText">专注写作</div>
    <div class="clock" id="clock">25:00</div>
    <div class="bar"><div class="fill" id="fill"></div></div>
    <div class="row">
      <button id="toggleBtn">开始</button>
      <button id="resetBtn" class="ghost">重置本轮</button>
      <button id="skipBtn" class="ghost">跳过</button>
    </div>
    <div class="sub" id="roundText"></div>
  </div>
  <div class="card">
    <div class="row">
      <label>专注（分钟）</label>
      <input id="focusInput" type="number" min="1" max="180" value="25" />
      <label>休息（分钟）</label>
      <input id="breakInput" type="number" min="1" max="60" value="5" />
      <button id="applyBtn" class="small">应用</button>
    </div>
    <div class="row">
      <button class="ghost small preset" data-focus="25" data-break="5">25 / 5</button>
      <button class="ghost small preset" data-focus="50" data-break="10">50 / 10</button>
      <button class="ghost small preset" data-focus="15" data-break="3">15 / 3 碎片</button>
    </div>
    <div class="sub">一轮专注结束自动记一轮并切到休息，不会自动开下一轮，回来点「开始」即可。</div>
  </div>
</div>
<script>
  (function () {
    function applyTheme(dark) { document.documentElement.setAttribute("data-theme", dark ? "dark" : "light"); }
    applyTheme(!!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches));
    function syncTheme() {
      if (window.libai && window.libai.ui && window.libai.ui.theme) {
        window.libai.ui.theme().then(function (t) { applyTheme(!!(t && t.dark)); }).catch(function () {});
      }
    }
    syncTheme();
    setInterval(syncTheme, 3000);
  })();
  var state = { focusMin: 25, breakMin: 5, date: "", todayRounds: 0, totalRounds: 0, totalFocusMin: 0 };
  var mode = "focus";
  var remaining = 25 * 60;
  var running = false;
  var endAt = 0;
  var timerId = null;
  function todayKey() {
    var d = new Date();
    var m = String(d.getMonth() + 1).padStart(2, "0");
    var day = String(d.getDate()).padStart(2, "0");
    return d.getFullYear() + "-" + m + "-" + day;
  }
  function toast(msg) {
    if (window.libai && window.libai.ui) { window.libai.ui.toast(msg).catch(function () {}); }
  }
  function phaseSeconds() {
    return (mode === "focus" ? state.focusMin : state.breakMin) * 60;
  }
  function render() {
    var mm = String(Math.floor(remaining / 60)).padStart(2, "0");
    var ss = String(remaining % 60).padStart(2, "0");
    document.getElementById("clock").textContent = mm + ":" + ss;
    var modeEl = document.getElementById("modeText");
    modeEl.textContent = mode === "focus" ? "专注写作" : "休息一下";
    modeEl.className = "mode" + (mode === "break" ? " break" : "");
    var total = phaseSeconds();
    var pct = total > 0 ? Math.round((total - remaining) * 100 / total) : 0;
    var fill = document.getElementById("fill");
    fill.style.width = pct + "%";
    fill.className = "fill" + (mode === "break" ? " break" : "");
    document.getElementById("toggleBtn").textContent = running ? "暂停" : (remaining < total ? "继续" : "开始");
    document.getElementById("roundText").textContent =
      "今日已完成 " + state.todayRounds + " 轮 · 累计 " + state.totalRounds + " 轮 · 累计专注 " + state.totalFocusMin + " 分钟";
    document.getElementById("focusInput").value = String(state.focusMin);
    document.getElementById("breakInput").value = String(state.breakMin);
  }
  async function persist() {
    if (window.libai && window.libai.storage) {
      try { await window.libai.storage.set("pomodoro_state", state); } catch (e) { /* 存储失败不打断计时 */ }
    }
  }
  function stopTimer() {
    running = false;
    if (timerId !== null) { clearInterval(timerId); timerId = null; }
  }
  function finishPhase(countIt) {
    stopTimer();
    if (mode === "focus") {
      if (countIt) {
        if (state.date !== todayKey()) { state.date = todayKey(); state.todayRounds = 0; }
        state.todayRounds += 1;
        state.totalRounds += 1;
        state.totalFocusMin += state.focusMin;
        persist();
        toast("专注完成，已记第 " + state.todayRounds + " 轮，休息一下");
      }
      mode = "break";
    } else {
      if (countIt) toast("休息结束，点开始进入下一轮专注");
      mode = "focus";
    }
    remaining = phaseSeconds();
    render();
  }
  function tick() {
    remaining = Math.max(0, Math.ceil((endAt - Date.now()) / 1000));
    if (remaining <= 0) { finishPhase(true); return; }
    render();
  }
  function toggle() {
    if (running) {
      remaining = Math.max(0, Math.ceil((endAt - Date.now()) / 1000));
      stopTimer();
      render();
      return;
    }
    endAt = Date.now() + remaining * 1000;
    running = true;
    timerId = setInterval(tick, 250);
    render();
  }
  function applyDurations(focusMin, breakMin) {
    state.focusMin = Math.max(1, Math.min(180, Math.round(focusMin) || 25));
    state.breakMin = Math.max(1, Math.min(60, Math.round(breakMin) || 5));
    stopTimer();
    mode = "focus";
    remaining = phaseSeconds();
    persist();
    render();
    toast("已应用 " + state.focusMin + " / " + state.breakMin + " 分钟");
  }
  document.getElementById("toggleBtn").addEventListener("click", toggle);
  document.getElementById("resetBtn").addEventListener("click", function () {
    stopTimer();
    remaining = phaseSeconds();
    render();
  });
  document.getElementById("skipBtn").addEventListener("click", function () { finishPhase(false); });
  document.getElementById("applyBtn").addEventListener("click", function () {
    applyDurations(Number(document.getElementById("focusInput").value), Number(document.getElementById("breakInput").value));
  });
  document.querySelectorAll(".preset").forEach(function (btn) {
    btn.addEventListener("click", function () {
      applyDurations(Number(btn.getAttribute("data-focus")), Number(btn.getAttribute("data-break")));
    });
  });
  (async function init() {
    if (window.libai && window.libai.storage) {
      try {
        var saved = await window.libai.storage.get("pomodoro_state");
        var data = saved && saved.value && typeof saved.value === "object" ? saved.value : saved;
        if (data && typeof data === "object") {
          if (Number(data.focusMin) > 0) state.focusMin = Math.min(180, Number(data.focusMin));
          if (Number(data.breakMin) > 0) state.breakMin = Math.min(60, Number(data.breakMin));
          state.date = String(data.date || "");
          state.todayRounds = Math.max(0, Number(data.todayRounds) || 0);
          state.totalRounds = Math.max(0, Number(data.totalRounds) || 0);
          state.totalFocusMin = Math.max(0, Number(data.totalFocusMin) || 0);
        }
      } catch (e) { /* 首次无数据忽略 */ }
    }
    if (state.date !== todayKey()) { state.date = todayKey(); state.todayRounds = 0; }
    remaining = phaseSeconds();
    render();
  })();
</script>
</body>
</html>"""

_STARTER_CHARACTER_RELATIONS_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>人物关系</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  :root { --bg:#f8fafc; --surface:#ffffff; --text:#0f172a; --muted:#64748b; --border:#e2e8f0; --border2:#cbd5e1; --ghost:#e2e8f0; --track:#e2e8f0; --accent-soft:#f5f3ff; }
  html[data-theme="dark"] { --bg:#0f172a; --surface:#1e293b; --text:#e2e8f0; --muted:#94a3b8; --border:#334155; --border2:#475569; --ghost:#334155; --track:#334155; --accent-soft:#2e1065; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); padding: 16px; }
  .wrap { max-width: 720px; margin: 0 auto; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin-bottom: 12px; }
  h2 { font-size: 17px; margin-bottom: 6px; }
  .sub { font-size: 12.5px; color: var(--muted); line-height: 1.7; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 10px; }
  input { flex: 1; min-width: 160px; padding: 7px 10px; border: 1px solid var(--border2); border-radius: 8px; font-size: 13px; }
  button { padding: 7px 14px; border: none; border-radius: 8px; background: #7c3aed; color: #fff; cursor: pointer; font-size: 13px; }
  .person { border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-top: 10px; }
  .pname { font-size: 15px; font-weight: 700; }
  .tag { font-size: 11px; color: #7c3aed; background: var(--accent-soft); padding: 1px 7px; border-radius: 999px; margin-left: 8px; font-weight: 600; }
  .desc { font-size: 13px; color: var(--muted); line-height: 1.7; margin-top: 4px; }
  .rel { font-size: 13px; color: var(--muted); line-height: 1.8; }
  .rel strong { color: #7c3aed; }
  .empty { font-size: 13.5px; color: var(--warn-text); line-height: 1.8; margin-top: 10px; }
  input, select { background: var(--surface); color: var(--text); }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h2>人物关系</h2>
    <div class="sub" id="summary">正在读取当前作品人物…（只读，不会改动人物库）</div>
    <div class="row">
      <input id="searchInput" placeholder="按姓名 / 别名 / 性格 / 背景 / 关系搜索…" />
      <button id="refreshBtn">重新读取</button>
    </div>
    <div id="list"></div>
  </div>
</div>
<script>
  (function () {
    function applyTheme(dark) { document.documentElement.setAttribute("data-theme", dark ? "dark" : "light"); }
    applyTheme(!!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches));
    function syncTheme() {
      if (window.libai && window.libai.ui && window.libai.ui.theme) {
        window.libai.ui.theme().then(function (t) { applyTheme(!!(t && t.dark)); }).catch(function () {});
      }
    }
    syncTheme();
    setInterval(syncTheme, 3000);
  })();
  var people = [];
  var relationCount = null;
  var relationsNote = "";
  var loadError = "";
  function toast(msg) {
    if (window.libai && window.libai.ui) { window.libai.ui.toast(msg).catch(function () {}); }
  }
  function textOf(v) { return v === null || v === undefined ? "" : String(v).trim(); }
  function normalizePeople(res) {
    if (Array.isArray(res)) return res;
    if (!res || typeof res !== "object") return [];
    var keys = ["characters", "items", "list", "data", "people"];
    for (var i = 0; i < keys.length; i++) {
      if (Array.isArray(res[keys[i]])) return res[keys[i]];
    }
    return [];
  }
  function relationsOf(p) {
    var raw = p.relations || p.relationships || p.relationList || [];
    var out = [];
    if (typeof raw === "string" && raw.trim()) out.push({ target: "", label: raw.trim(), note: "" });
    if (Array.isArray(raw)) {
      raw.forEach(function (r) {
        if (typeof r === "string") { out.push({ target: "", label: r, note: "" }); return; }
        if (!r || typeof r !== "object") return;
        out.push({
          target: textOf(r.target || r.targetName || r.name || r.to || r.character || r.other),
          label: textOf(r.relation || r.type || r.label || r.relationship || r.kind),
          note: textOf(r.description || r.note || r.desc)
        });
      });
    }
    var single = textOf(p.relation || p.relationship);
    if (single && out.length === 0) out.push({ target: "", label: single, note: "" });
    return out;
  }
  function render() {
    var list = document.getElementById("list");
    list.textContent = "";
    var summary = document.getElementById("summary");
    if (loadError) {
      summary.textContent = "没有读到人物数据。";
      var e = document.createElement("div");
      e.className = "empty";
      e.textContent = loadError;
      list.appendChild(e);
      return;
    }
    if (people.length === 0) {
      summary.textContent = "当前作品还没有人物数据。";
      var empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "人物库是空的：先到作品的人物页添加人物（姓名、身份、关系），再回来点「重新读取」。这里不会拿示例人物冒充你的设定。";
      list.appendChild(empty);
      return;
    }
    // 汇总用顶层 relationCount（去重边表计数）：每个人物 relations 是双向展开，
    // 按人求和会把同一条关系数两遍。旧宿主没给顶层计数时按无向边去重兜底。
    var totalRel = relationCount;
    if (typeof totalRel !== "number" || !(totalRel >= 0)) {
      var seenRel = {};
      totalRel = 0;
      people.forEach(function (p) {
        relationsOf(p).forEach(function (r) {
          var pair = [textOf(p.name || p.title), r.target].sort().join("|");
          var key = pair + "|" + r.label;
          if (!seenRel[key]) { seenRel[key] = true; totalRel += 1; }
        });
      });
    }
    var kw = document.getElementById("searchInput").value.trim();
    var shown = people.filter(function (p) {
      if (!kw) return true;
      var hay = [p.name, p.title, p.alias, p.role, p.identity, p.type, p.faction,
        p.description, p.desc, p.content, p.personality, p.background].map(textOf).join(" ");
      relationsOf(p).forEach(function (r) { hay += " " + r.target + " " + r.label + " " + r.note; });
      return hay.indexOf(kw) >= 0;
    });
    summary.textContent = "共 " + people.length + " 人 · " + totalRel + " 条关系" + (kw ? " · 搜索命中 " + shown.length + " 人" : "") + "（只读）" + (relationsNote ? " " + relationsNote : "");
    if (shown.length === 0) {
      var none = document.createElement("div");
      none.className = "empty";
      none.textContent = "没有匹配「" + kw + "」的人物，换个关键词试试。";
      list.appendChild(none);
      return;
    }
    shown.forEach(function (p) {
      var card = document.createElement("div");
      card.className = "person";
      var head = document.createElement("div");
      var name = document.createElement("span");
      name.className = "pname";
      name.textContent = textOf(p.name || p.title) || "未命名人物";
      head.appendChild(name);
      var role = textOf(p.role || p.identity || p.type || p.faction);
      if (role) {
        var tag = document.createElement("span");
        tag.className = "tag";
        tag.textContent = role;
        head.appendChild(tag);
      }
      card.appendChild(head);
      var desc = textOf(p.description || p.desc || p.summary || p.profile || p.content);
      if (desc) {
        var d = document.createElement("div");
        d.className = "desc";
        d.textContent = desc;
        card.appendChild(d);
      }
      var extraParts = [];
      if (textOf(p.alias)) extraParts.push("别名：" + textOf(p.alias));
      if (textOf(p.personality)) extraParts.push("性格：" + textOf(p.personality));
      if (textOf(p.background)) extraParts.push("背景：" + textOf(p.background));
      if (extraParts.length) {
        var extra = document.createElement("div");
        extra.className = "desc";
        extra.textContent = extraParts.join(" · ");
        card.appendChild(extra);
      }
      var rels = relationsOf(p);
      if (rels.length === 0) {
        var nr = document.createElement("div");
        nr.className = "desc";
        nr.textContent = "暂无关系记录。";
        card.appendChild(nr);
      } else {
        rels.forEach(function (r) {
          var line = document.createElement("div");
          line.className = "rel";
          var arrow = document.createElement("span");
          arrow.textContent = "→ ";
          line.appendChild(arrow);
          if (r.target) {
            var b = document.createElement("strong");
            b.textContent = r.target;
            line.appendChild(b);
          }
          var rest = document.createElement("span");
          rest.textContent = (r.target && r.label ? "：" : "") + r.label + (r.note ? "（" + r.note + "）" : "");
          line.appendChild(rest);
          card.appendChild(line);
        });
      }
      list.appendChild(card);
    });
  }
  async function load() {
    loadError = "";
    if (!window.libai || !window.libai.context || !window.libai.context.characters) {
      people = [];
      loadError = "当前环境没有人物桥接：请在章节编辑器的「扩展」面板、孵化工作区，或绑定作品后打开本插件。";
      render();
      return;
    }
    try {
      var res = await window.libai.context.characters.read();
      if (res === null || res === undefined) {
        people = [];
        relationCount = null;
        relationsNote = "";
        loadError = "宿主返回为空：可能还没绑定作品，或当前作品没有人物库。绑定作品后再点「重新读取」。";
      } else {
        people = normalizePeople(res).filter(function (p) { return p && typeof p === "object"; });
        relationCount = (res && typeof res.relationCount === "number") ? res.relationCount : null;
        relationsNote = (res && typeof res.relationsNote === "string") ? res.relationsNote : "";
      }
    } catch (e) {
      people = [];
      relationCount = null;
      relationsNote = "";
      loadError = "读取人物失败：" + (e && e.message ? e.message : "未知原因") + "。请确认已绑定作品且插件有「读人物」权限。";
    }
    render();
  }
  document.getElementById("refreshBtn").addEventListener("click", function () { load(); toast("已重新读取人物"); });
  document.getElementById("searchInput").addEventListener("input", render);
  load();
</script>
</body>
</html>"""

_STARTER_FORESHADOW_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>伏笔追踪</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  :root { --bg:#f8fafc; --surface:#ffffff; --text:#0f172a; --muted:#64748b; --border:#e2e8f0; --border2:#cbd5e1; --ghost:#e2e8f0; --track:#e2e8f0; --warn-text:#b45309; }
  html[data-theme="dark"] { --bg:#0f172a; --surface:#1e293b; --text:#e2e8f0; --muted:#94a3b8; --border:#334155; --border2:#475569; --ghost:#334155; --track:#334155; --warn-text:#fbbf24; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); padding: 16px; }
  .wrap { max-width: 720px; margin: 0 auto; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin-bottom: 12px; }
  h2 { font-size: 17px; margin-bottom: 6px; }
  .sub { font-size: 12.5px; color: var(--muted); line-height: 1.7; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 10px; }
  input { padding: 7px 10px; border: 1px solid var(--border2); border-radius: 8px; font-size: 13px; }
  input.wide { flex: 1; min-width: 200px; }
  input.mid { width: 150px; }
  button { padding: 7px 13px; border: none; border-radius: 8px; background: #0f766e; color: #fff; cursor: pointer; font-size: 13px; }
  button.ghost { background: var(--ghost); color: var(--text); }
  button.danger { background: #fee2e2; color: #b91c1c; }
  button.on { background: #0f766e; color: #fff; }
  .item { display: flex; gap: 10px; align-items: flex-start; border: 1px solid var(--border); border-radius: 10px; padding: 12px; margin-top: 10px; }
  .item.done { opacity: .62; }
  .main { flex: 1; min-width: 0; }
  .title { font-size: 14.5px; font-weight: 700; }
  .item.done .title { text-decoration: line-through; }
  .meta { font-size: 12.5px; color: var(--muted); line-height: 1.7; margin-top: 2px; }
  .badge { font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 999px; margin-left: 8px; }
  .badge.open { color: #b45309; background: #fef3c7; }
  .badge.done { color: #15803d; background: #dcfce7; }
  .empty { font-size: 13.5px; color: var(--muted); line-height: 1.8; margin-top: 10px; }
  input, select { background: var(--surface); color: var(--text); }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h2>伏笔追踪</h2>
    <div class="sub" id="summary">埋了别忘回收。下方本地记录只存在本插件的隔离存储里，不等于真书伏笔库。</div>
    <div class="row">
      <input id="titleInput" class="wide" placeholder="伏笔内容（如：主角左手腕的旧伤疤）" />
    </div>
    <div class="row">
      <input id="plantedInput" class="mid" placeholder="埋设章节（如：第3章）" />
      <input id="payoffInput" class="mid" placeholder="计划回收（如：第40章）" />
      <input id="noteInput" class="wide" placeholder="备注（回收方式 / 关联人物，可空）" />
      <button id="addBtn">+ 记一条</button>
    </div>
  </div>
  <div class="card">
    <h2 style="font-size:15px">真书伏笔库（只读）</h2>
    <div class="sub" id="bookForeshadowText">正在确认宿主是否提供真书伏笔通道…</div>
    <div id="bookForeshadowList"></div>
  </div>
  <div class="card">
    <h2 style="font-size:15px">本插件本地记录</h2>
    <div class="row" style="margin-top:0">
      <button class="ghost filter on" data-filter="all">全部</button>
      <button class="ghost filter" data-filter="open">未回收</button>
      <button class="ghost filter" data-filter="done">已回收</button>
    </div>
    <div id="list"></div>
  </div>
</div>
<script>
  (function () {
    function applyTheme(dark) { document.documentElement.setAttribute("data-theme", dark ? "dark" : "light"); }
    applyTheme(!!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches));
    function syncTheme() {
      if (window.libai && window.libai.ui && window.libai.ui.theme) {
        window.libai.ui.theme().then(function (t) { applyTheme(!!(t && t.dark)); }).catch(function () {});
      }
    }
    syncTheme();
    setInterval(syncTheme, 3000);
  })();
  var items = [];
  var filter = "all";
  function toast(msg) {
    if (window.libai && window.libai.ui) { window.libai.ui.toast(msg).catch(function () {}); }
  }
  async function persist() {
    if (window.libai && window.libai.storage) {
      try { await window.libai.storage.set("foreshadow_items", items); }
      catch (e) { toast("保存失败：" + (e && e.message ? e.message : "未知原因")); }
    }
  }
  function render() {
    var openCount = items.filter(function (it) { return !it.done; }).length;
    document.getElementById("summary").textContent =
      "本地记录共 " + items.length + " 条 · 未回收 " + openCount + " 条 · 已回收 " + (items.length - openCount) + " 条，只存在本插件隔离存储里，与下方真书伏笔库分开、不回写。";
    document.querySelectorAll(".filter").forEach(function (btn) {
      btn.className = "ghost filter" + (btn.getAttribute("data-filter") === filter ? " on" : "");
    });
    var list = document.getElementById("list");
    list.textContent = "";
    var shown = items.filter(function (it) {
      if (filter === "open") return !it.done;
      if (filter === "done") return !!it.done;
      return true;
    });
    if (shown.length === 0) {
      var empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = items.length === 0
        ? "还没有记录。写到埋伏笔的地方，顺手在上方记一条，免得后面忘了回收。"
        : "这个筛选下没有伏笔。";
      list.appendChild(empty);
      return;
    }
    shown.forEach(function (it) {
      var row = document.createElement("div");
      row.className = "item" + (it.done ? " done" : "");
      var main = document.createElement("div");
      main.className = "main";
      var head = document.createElement("div");
      var title = document.createElement("span");
      title.className = "title";
      title.textContent = it.title;
      var badge = document.createElement("span");
      badge.className = "badge " + (it.done ? "done" : "open");
      badge.textContent = it.done ? "已回收" : "未回收";
      head.append(title, badge);
      main.appendChild(head);
      var metaParts = [];
      if (it.planted) metaParts.push("埋设：" + it.planted);
      if (it.payoff) metaParts.push("计划回收：" + it.payoff);
      if (it.note) metaParts.push(it.note);
      if (metaParts.length) {
        var meta = document.createElement("div");
        meta.className = "meta";
        meta.textContent = metaParts.join(" · ");
        main.appendChild(meta);
      }
      row.appendChild(main);
      var toggleBtn = document.createElement("button");
      toggleBtn.className = it.done ? "ghost" : "";
      toggleBtn.textContent = it.done ? "恢复未回收" : "标记回收";
      toggleBtn.addEventListener("click", function () {
        it.done = !it.done;
        persist();
        render();
        toast(it.done ? "已标记回收：" + it.title : "已恢复未回收：" + it.title);
      });
      var delBtn = document.createElement("button");
      delBtn.className = "danger";
      delBtn.textContent = "删除";
      delBtn.addEventListener("click", function () {
        items = items.filter(function (x) { return x.id !== it.id; });
        persist();
        render();
        toast("已删除伏笔：" + it.title);
      });
      row.append(toggleBtn, delBtn);
      list.appendChild(row);
    });
  }
  function addItem() {
    var title = document.getElementById("titleInput").value.trim();
    if (!title) { toast("先写伏笔内容再记"); return; }
    items.unshift({
      id: String(Date.now()) + "-" + Math.floor(Math.random() * 100000),
      title: title,
      planted: document.getElementById("plantedInput").value.trim(),
      payoff: document.getElementById("payoffInput").value.trim(),
      note: document.getElementById("noteInput").value.trim(),
      done: false
    });
    document.getElementById("titleInput").value = "";
    document.getElementById("noteInput").value = "";
    persist();
    render();
    toast("已记下伏笔：" + title);
  }
  document.getElementById("addBtn").addEventListener("click", addItem);
  document.getElementById("titleInput").addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") addItem();
  });
  document.querySelectorAll(".filter").forEach(function (btn) {
    btn.addEventListener("click", function () {
      filter = btn.getAttribute("data-filter") || "all";
      render();
    });
  });
  async function loadBookForeshadows() {
    var box = document.getElementById("bookForeshadowText");
    var list = document.getElementById("bookForeshadowList");
    list.textContent = "";
    if (!window.libai || !window.libai.context || !window.libai.context.foreshadows
        || typeof window.libai.context.foreshadows.read !== "function") {
      box.textContent = "当前宿主没有提供真书伏笔通道，这里读不到作品伏笔库，也不会拿本地记录冒充。下方是本插件自己的本地记录。";
      return;
    }
    try {
      var res = await window.libai.context.foreshadows.read();
      var bookItems = Array.isArray(res) ? res
        : (res && Array.isArray(res.foreshadows) ? res.foreshadows
        : (res && Array.isArray(res.items) ? res.items : []));
      var total = (res && typeof res.count === "number") ? res.count : bookItems.length;
      if (!bookItems.length) {
        box.textContent = "真书伏笔库当前为空（只读展示，未做任何修改）。本地记录在下方，与真书库分开。";
        return;
      }
      box.textContent = "真书伏笔库共 " + total + " 条（只读展示，修改请到作品伏笔页）"
        + (res && res.truncated ? "，这里只显示前 " + bookItems.length + " 条" : "")
        + "。下方本地记录与真书库分开，不回写。";
      bookItems.forEach(function (it) {
        if (!it || typeof it !== "object") return;
        var row = document.createElement("div");
        row.className = "item" + (it.done || it.resolved ? " done" : "");
        var main = document.createElement("div");
        main.className = "main";
        var head = document.createElement("div");
        var title = document.createElement("span");
        title.className = "title";
        title.textContent = String(it.title || it.name || "未命名伏笔");
        var badge = document.createElement("span");
        var isDone = !!(it.done || it.resolved);
        badge.className = "badge " + (isDone ? "done" : "open");
        badge.textContent = isDone ? "已回收" : "未回收";
        head.append(title, badge);
        main.appendChild(head);
        var desc = String(it.description || it.content || "");
        if (desc && desc !== title.textContent) {
          var d = document.createElement("div");
          d.className = "meta";
          d.textContent = desc;
          main.appendChild(d);
        }
        var parts = [];
        var planted = it.planted || it.plantChapter || it.plant_chapter || it.chapter;
        var payoff = it.payoff || it.resolveChapter || it.resolve_chapter || it.planned || it.payoffChapter;
        if (planted) parts.push("埋设：" + String(planted));
        if (payoff) parts.push("计划回收：" + String(payoff));
        if (it.category) parts.push("分类：" + String(it.category));
        if (it.status) parts.push("状态：" + String(it.status));
        if (parts.length) {
          var meta = document.createElement("div");
          meta.className = "meta";
          meta.textContent = parts.join(" · ");
          main.appendChild(meta);
        }
        row.appendChild(main);
        list.appendChild(row);
      });
    } catch (e) {
      box.textContent = "读取真书伏笔库失败：" + (e && e.message ? e.message : "未知原因")
        + "。请确认已绑定作品且插件有「只读伏笔」权限；下方本地记录不受影响。";
    }
  }
  loadBookForeshadows();
  (async function init() {
    if (window.libai && window.libai.storage) {
      try {
        var saved = await window.libai.storage.get("foreshadow_items");
        var data = saved && saved.value && Array.isArray(saved.value) ? saved.value : saved;
        if (Array.isArray(data)) {
          items = data.filter(function (it) { return it && typeof it === "object" && it.title; });
        }
      } catch (e) { /* 首次无数据忽略 */ }
    }
    render();
  })();
</script>
</body>
</html>"""

_STARTER_INSPIRATION_DICE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>灵感骰子</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  :root { --bg:#fdf4ff; --surface:#ffffff; --text:#1e1b2e; --muted:#6b7280; --border:#f0abfc; --die-bg:#faf5ff; --die-border:#e9d5ff; --pitch-bg:#fdf4ff; --ghost:#f3e8ff; --ghost-text:#6b21a8; }
  html[data-theme="dark"] { --bg:#1e1b2e; --surface:#2a2438; --text:#f3e8ff; --muted:#c4b5fd; --border:#6b21a8; --die-bg:#332b45; --die-border:#7e22ce; --pitch-bg:#241e33; --ghost:#3b0764; --ghost-text:#e9d5ff; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; background: var(--bg); color: var(--text); padding: 16px; }
  .wrap { max-width: 680px; margin: 0 auto; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 16px; margin-bottom: 12px; }
  h2 { font-size: 17px; margin-bottom: 6px; }
  .sub { font-size: 12.5px; color: var(--muted); line-height: 1.7; }
  .dice { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-top: 12px; }
  .die { border: 2px solid var(--die-border); border-radius: 12px; padding: 12px; cursor: pointer; background: var(--die-bg); min-height: 96px; }
  .die:hover { border-color: #a855f7; }
  .die .k { font-size: 11px; font-weight: 700; color: #9333ea; letter-spacing: 1px; }
  .die .v { font-size: 15.5px; font-weight: 700; line-height: 1.55; margin-top: 5px; }
  .die .tip { font-size: 11px; color: var(--muted); margin-top: 5px; }
  .pitch { font-size: 15px; line-height: 1.9; background: var(--pitch-bg); border: 1px dashed var(--die-border); border-radius: 10px; padding: 12px; margin-top: 12px; }
  .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 12px; }
  button { padding: 8px 15px; border: none; border-radius: 8px; background: #9333ea; color: #fff; cursor: pointer; font-size: 13.5px; }
  button.ghost { background: var(--ghost); color: var(--ghost-text); }
  button.danger { background: #fee2e2; color: #b91c1c; padding: 4px 10px; font-size: 12px; }
  input { flex: 1; min-width: 220px; padding: 8px 10px; border: 1px solid var(--die-border); border-radius: 8px; font-size: 13px; }
  .fav { display: flex; gap: 10px; align-items: flex-start; border-top: 1px solid var(--die-border); padding: 10px 0; }
  .fav .t { flex: 1; font-size: 13.5px; line-height: 1.7; }
  .empty { font-size: 13px; color: var(--muted); line-height: 1.8; margin-top: 8px; }
  @media (max-width: 560px) { .dice { grid-template-columns: 1fr; } }
  input, select { background: var(--surface); color: var(--text); }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h2>灵感骰子</h2>
    <div class="sub">题材 × 冲突 × 钩子随机组合，卡文时摇一把。点任意一颗骰子只重摇那一颗。</div>
    <div class="dice">
      <div class="die" id="dieGenre"><div class="k">题材</div><div class="v" id="vGenre">？</div><div class="tip">点击重摇</div></div>
      <div class="die" id="dieConflict"><div class="k">冲突</div><div class="v" id="vConflict">？</div><div class="tip">点击重摇</div></div>
      <div class="die" id="dieHook"><div class="k">钩子 / 金手指</div><div class="v" id="vHook">？</div><div class="tip">点击重摇</div></div>
    </div>
    <div class="pitch" id="pitch">点「摇一把」生成一句选题。</div>
    <div class="row">
      <button id="rollBtn">摇一把</button>
      <button id="copyBtn" class="ghost">复制这句</button>
      <button id="favBtn" class="ghost">收藏</button>
    </div>
    <div class="row">
      <input id="copyInput" readonly placeholder="复制失败时可选中这里的文字手动复制" />
    </div>
    <div class="sub" id="copyHint"></div>
  </div>
  <div class="card">
    <h2 style="font-size:15px">我的收藏</h2>
    <div id="favList"></div>
  </div>
</div>
<script>
  (function () {
    function applyTheme(dark) { document.documentElement.setAttribute("data-theme", dark ? "dark" : "light"); }
    applyTheme(!!(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches));
    function syncTheme() {
      if (window.libai && window.libai.ui && window.libai.ui.theme) {
        window.libai.ui.theme().then(function (t) { applyTheme(!!(t && t.dark)); }).catch(function () {});
      }
    }
    syncTheme();
    setInterval(syncTheme, 3000);
  })();
  var GENRES = ["都市重生", "玄幻升级", "仙侠宗门", "末世囤货", "悬疑规则怪谈", "历史权谋", "星际机甲", "校园日常", "武侠江湖", "科幻废土", "种田经营", "无限副本"];
  var CONFLICTS = ["开局被退婚并当众羞辱", "只剩三天寿命必须续命", "全宗门只有主角是正常人", "欠下天价债务被全城追讨", "身份曝光会被满门抄斩", "最信任的人其实是卧底", "资源断供、势力即将崩盘", "被迫接手一个烂摊子", "对手提前知道了主角的底牌", "每升一级就失去一段记忆", "救的人转头就要杀主角", "规则每天都在变、错一步就死"];
  var HOOKS = ["能看见所有人的剩余寿命", "签到就送失传功法", "把废品合成出神器", "听得懂动物和器物的心声", "死亡后回到当天清晨", "账本上记谁谁倒霉", "梦里修炼、醒来同步修为", "能复制别人的天赋但要付代价", "直播间观众能打赏真实道具", "每救一人就多一条命", "地图上能看到隐藏机缘", "说谎的人在他面前会发光"];
  var current = { genre: "", conflict: "", hook: "", pitch: "" };
  var favorites = [];
  function toast(msg) {
    if (window.libai && window.libai.ui) { window.libai.ui.toast(msg).catch(function () {}); }
  }
  function pick(pool, avoid) {
    var v = pool[Math.floor(Math.random() * pool.length)];
    var guard = 0;
    while (pool.length > 1 && v === avoid && guard < 8) {
      v = pool[Math.floor(Math.random() * pool.length)];
      guard += 1;
    }
    return v;
  }
  function render() {
    document.getElementById("vGenre").textContent = current.genre || "？";
    document.getElementById("vConflict").textContent = current.conflict || "？";
    document.getElementById("vHook").textContent = current.hook || "？";
    document.getElementById("pitch").textContent = current.pitch || "点「摇一把」生成一句选题。";
    document.getElementById("copyInput").value = current.pitch;
    var list = document.getElementById("favList");
    list.textContent = "";
    if (favorites.length === 0) {
      var empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = "还没有收藏。摇到顺眼的组合点「收藏」，会存在本插件存储里。";
      list.appendChild(empty);
      return;
    }
    favorites.forEach(function (fav) {
      var row = document.createElement("div");
      row.className = "fav";
      var t = document.createElement("div");
      t.className = "t";
      t.textContent = fav;
      var del = document.createElement("button");
      del.className = "danger";
      del.textContent = "删除";
      del.addEventListener("click", function () {
        favorites = favorites.filter(function (x) { return x !== fav; });
        persistFavs();
        render();
      });
      row.append(t, del);
      list.appendChild(row);
    });
  }
  function compose() {
    current.pitch = "【" + current.genre + "】主角" + current.conflict + "，却意外获得能力：" + current.hook + "。";
  }
  function rollAll() {
    current.genre = pick(GENRES, current.genre);
    current.conflict = pick(CONFLICTS, current.conflict);
    current.hook = pick(HOOKS, current.hook);
    compose();
    document.getElementById("copyHint").textContent = "";
    render();
  }
  function rollOne(kind) {
    if (!current.genre) { rollAll(); return; }
    if (kind === "genre") current.genre = pick(GENRES, current.genre);
    if (kind === "conflict") current.conflict = pick(CONFLICTS, current.conflict);
    if (kind === "hook") current.hook = pick(HOOKS, current.hook);
    compose();
    render();
  }
  async function persistFavs() {
    if (window.libai && window.libai.storage) {
      try { await window.libai.storage.set("inspiration_favorites", favorites); } catch (e) { /* 收藏保存失败不打断摇骰 */ }
    }
  }
  async function copyPitch() {
    if (!current.pitch) { toast("先摇一把再复制"); return; }
    var hint = document.getElementById("copyHint");
    if (window.libai && window.libai.clipboard && window.libai.clipboard.write) {
      try {
        await window.libai.clipboard.write(current.pitch);
        hint.textContent = "";
        toast("已复制到剪贴板");
        return;
      } catch (e) {
        hint.textContent = "宿主复制失败（" + (e && e.message ? e.message : "未知原因") + "），请选中下方输入框文字手动复制。";
      }
    } else {
      hint.textContent = "当前环境没有剪贴板桥接（需 clipboard.write 权限），请选中下方输入框文字手动复制。";
    }
    var input = document.getElementById("copyInput");
    input.focus();
    input.select();
  }
  document.getElementById("rollBtn").addEventListener("click", rollAll);
  document.getElementById("copyBtn").addEventListener("click", copyPitch);
  document.getElementById("favBtn").addEventListener("click", function () {
    if (!current.pitch) { toast("先摇一把再收藏"); return; }
    if (favorites.indexOf(current.pitch) >= 0) { toast("这句已经收藏过了"); return; }
    favorites.unshift(current.pitch);
    favorites = favorites.slice(0, 50);
    persistFavs();
    render();
    toast("已收藏");
  });
  document.getElementById("dieGenre").addEventListener("click", function () { rollOne("genre"); });
  document.getElementById("dieConflict").addEventListener("click", function () { rollOne("conflict"); });
  document.getElementById("dieHook").addEventListener("click", function () { rollOne("hook"); });
  (async function init() {
    if (window.libai && window.libai.storage) {
      try {
        var saved = await window.libai.storage.get("inspiration_favorites");
        var data = saved && saved.value && Array.isArray(saved.value) ? saved.value : saved;
        if (Array.isArray(data)) favorites = data.filter(function (x) { return typeof x === "string"; });
      } catch (e) { /* 首次无数据忽略 */ }
    }
    rollAll();
  })();
</script>
</body>
</html>"""

STARTER_TEMPLATES: List[Dict[str, Any]] = [
    {
        "slug": "fanqie-feed-sim",
        "name": "番茄风向标推荐模拟器",
        "description": "本地模拟预演（非番茄真实推荐数据）：将书名、标签与第一章投射到移动端书城 2×4 推荐流看截断排版，投射记录存插件隔离存储。",
        "category": "发布预演",
        "slots": ["nav_page"],
        "permissions": ["fs.read", "storage", "ui.toast", "context.book.read", "context.chapter.read"],
        "legacy_names": ["网文推流与手机阅读预演器"],
        "html": _STARTER_FANQIE_HTML,
    },
    {
        "slug": "world-map-sandbox",
        "name": "互动世界地图与势力沙盘",
        "description": "可视化拖拽据点、展示势力关系连线与节点剧情；据点与连线一起按绑定作品存插件隔离存储，可编辑/删除，空沙盘明示不拿示例冒充。",
        "category": "世界观工具",
        "slots": ["nav_page"],
        "permissions": ["storage", "ui.toast", "context.book.read"],
        "html": _STARTER_WORLD_MAP_HTML,
    },
    {
        "slug": "realm-power-calc",
        "name": "境界战力与经济账本沙盘",
        "description": "按绑定作品追踪角色境界基础战力、法宝加成越阶预警与灵石/资产，登记/编辑/删除都存插件隔离存储，空账本明示不拿示例冒充。",
        "category": "防崩工具",
        "slots": ["nav_page"],
        "permissions": ["storage", "ui.toast", "context.book.read"],
        "html": _STARTER_REALM_CALC_HTML,
    },
    {
        "slug": "word-goal",
        "name": "字数目标",
        "description": "设定每日字数目标，读取当前作品今日字数统计看进度；读不到统计时可手动填写，目标与手动字数存插件隔离存储。",
        "category": "写作工具",
        "slots": ["editor_panel", "nav_page"],
        "permissions": ["storage", "ui.toast", "context.stats.read"],
        "html": _STARTER_WORD_GOAL_HTML,
    },
    {
        "slug": "pomodoro",
        "name": "番茄钟",
        "description": "专注/休息计时与轮次统计，时长可调（25/5、50/10、15/3），今日轮次与累计专注分钟存插件隔离存储。",
        "category": "写作工具",
        "slots": ["nav_page", "command"],
        "permissions": ["storage", "ui.toast"],
        "html": _STARTER_POMODORO_HTML,
    },
    {
        "slug": "character-relations",
        "name": "人物关系",
        "description": "只读当前作品人物库，渲染人物列表与关系并可搜索；未绑定作品或人物库为空时明示原因，不拿示例数据冒充。",
        "category": "写作工具",
        "slots": ["editor_panel", "nav_page"],
        "permissions": ["ui.toast", "context.book.read", "context.characters.read"],
        "html": _STARTER_CHARACTER_RELATIONS_HTML,
    },
    {
        "slug": "foreshadow-tracker",
        "name": "伏笔追踪",
        "description": "真书伏笔库只读展示（读当前作品伏笔，状态/埋设/计划回收）+ 本地记录：埋设/计划回收章节、标记回收/恢复、删除与筛选；本地数据存插件隔离存储，与真书库分开、不回写。",
        "category": "写作工具",
        "slots": ["editor_panel", "nav_page"],
        "permissions": ["storage", "ui.toast", "context.book.read", "context.foreshadows.read"],
        "html": _STARTER_FORESHADOW_HTML,
    },
    {
        "slug": "inspiration-dice",
        "name": "灵感骰子",
        "description": "随机组合题材、冲突与钩子/金手指生成一句选题，可单颗重摇、复制（需剪贴板权限，失败可手动复制）与收藏。",
        "category": "写作工具",
        "slots": ["nav_page", "command"],
        "permissions": ["storage", "ui.toast", "clipboard.write"],
        "html": _STARTER_INSPIRATION_DICE_HTML,
    },
]

_STARTER_MAP: Dict[str, Dict[str, Any]] = {tpl["slug"]: tpl for tpl in STARTER_TEMPLATES}


# 官方模板当前出厂版本：存量目录与此版本/哈希不一致且未被用户手改时自动升级。
_STARTER_TEMPLATE_VERSION = "2.0.0"
# 历史初始化/恢复类 history prompt：出现这些不算用户手改。
_STARTER_CLEAN_HISTORY_MARKERS = ("内置精选模板初始化", "官方模板自动升级", "恢复内置模板出厂默认")


def _template_hash(html_text: str) -> str:
    return hashlib.sha256((html_text or "").encode("utf-8")).hexdigest()


def _starter_user_modified(pdir: Path, tpl: Dict[str, Any], meta: Dict[str, Any],
                           raw_meta: Dict[str, Any], html_text: str) -> Tuple[bool, str]:
    """判定存量官方模板是否被用户手改过。返回 (是否手改, 判定依据)。

    有 template_hash（新版落盘时写入）时以哈希为准：与出厂哈希、新版模板
    都不一致即手改。无哈希的存量老目录用组合信号判定：显式 builtin=false、
    名称不是官方名/历史官方名、version 已被保存流程 bump、history 里有
    编辑/AI 迭代/回滚记录、或目录里多出附带工程文件，任一命中即手改。
    直接在磁盘上改文件且不留任何痕迹的老目录无法与旧版出厂区分，升级前
    会先把旧源码存进 snapshots/ 备份，不静默丢失。
    """
    new_hash = _template_hash(tpl["html"])
    cur_hash = _template_hash(html_text)
    stored_hash = str(meta.get("template_hash") or "")
    if cur_hash == new_hash:
        return False, "已是新版出厂源码"
    if stored_hash:
        if cur_hash == stored_hash:
            return False, "源码与上次出厂哈希一致"
        return True, "源码与出厂哈希不一致（用户改过）"
    if raw_meta.get("builtin") is False:
        return True, "manifest 显式标记非官方模板"
    known_names = {tpl["name"]} | set(tpl.get("legacy_names") or [])
    if str(meta.get("name") or "") not in known_names:
        return True, "名称不是官方模板名"
    version = str(meta.get("version") or "1.0.0")
    if version not in ("1.0.0", _STARTER_TEMPLATE_VERSION):
        return True, f"版本 {version} 已被保存流程改动"
    for h in meta.get("history") or []:
        prompt = str(h.get("prompt") or "")
        summary = str(h.get("summary") or "")
        if not prompt:
            continue
        if any(m in prompt or m in summary for m in _STARTER_CLEAN_HISTORY_MARKERS):
            continue
        return True, f"history 含用户迭代记录：{prompt[:40]}"
    extra = [
        f.name for f in pdir.iterdir()
        if f.is_file() and f.name not in ("index.html", "manifest.json")
        and not f.name.startswith(".")
    ] if pdir.is_dir() else []
    if extra:
        return True, f"目录含附带工程文件：{', '.join(sorted(extra)[:4])}"
    return False, "存量老目录无手改痕迹"


def _starter_required_permissions(tpl: Dict[str, Any], slots: List[str]) -> List[str]:
    return _effective_permissions(
        list(tpl.get("permissions") or []) + _infer_required_permissions(tpl["html"]),
        slots, tpl["html"],
    )


def _sync_installed_starter_copy(slug: str, tpl: Dict[str, Any], old_html: str,
                                 permissions: List[str], version: str) -> None:
    """官方模板升级时同步未被手改的已安装副本，免用户再点一次重装才生效。

    只动三重对上的已安装副本：plugin.json 自称同一 slug、已装 index.html
    与升级前工作台源码逐字一致（证明没被单独改过）。登记库（plugin_manager
    DB）里的清单不在此同步，runtime 以 plugin.json 为准；下次安装/改槽位
    时登记库自然刷新。同步失败只记日志，不阻断工作台升级。
    """
    try:
        from app.core.paths import DATA_DIR

        install_dir = Path(DATA_DIR) / "plugins" / slug
        pj = install_dir / "plugin.json"
        entry_path = install_dir / "index.html"
        if not pj.is_file() or not entry_path.is_file():
            return
        raw_pj = json.loads(pj.read_text(encoding="utf-8"))
        if not isinstance(raw_pj, dict) or raw_pj.get("micro_workbench_slug") != slug:
            return
        if entry_path.read_text(encoding="utf-8", errors="replace") != old_html:
            return
        _atomic_write_text(entry_path, tpl["html"])
        raw_pj["name"] = tpl["name"]
        raw_pj["displayName"] = tpl["name"]
        raw_pj["description"] = tpl["description"]
        raw_pj["version"] = version
        raw_pj["permissions"] = _effective_permissions(
            list(raw_pj.get("permissions") or []) + [x for x in permissions if x not in (raw_pj.get("permissions") or [])],
            _normalize_slots(raw_pj.get("slots")), tpl["html"],
        )
        _atomic_write_text(pj, json.dumps(raw_pj, ensure_ascii=False, indent=2))
        logger.info("[MicroPluginWorkbench] 官方模板 %s 已安装副本已同步升级", slug)
    except Exception as err:
        logger.warning("[MicroPluginWorkbench] 同步已安装副本 %s 失败（工作台已升级，可手动重装）: %s", slug, err)


def ensure_starter_plugins() -> None:
    """初始化/升级内置模板。

    - 缺失：按新版出厂落盘（源码先过自检，不过不落盘）。
    - 存量未手改：自动升级到新版出厂（源码/名称/说明/权限清单一并修复；
      自检失败、权限缺失的旧版由此解死锁），保留用户选的槽位/nav_order/icon，
      旧源码先备份进 snapshots/，已安装副本未被手改时一并同步。
    - 存量已手改：绝不覆盖源码；只补齐 manifest 缺失的权限（不丢用户代码），
      并在 manifest.builtin_conflict 明示有新版出厂可用、如何恢复，不静默。
    """
    root = workbench_root()
    now = datetime.now().isoformat(timespec="seconds")
    for tpl in STARTER_TEMPLATES:
        slug = tpl["slug"]
        pdir = root / slug
        mpath = pdir / "manifest.json"
        hpath = pdir / "index.html"
        check_res = _static_self_check(tpl["html"])
        if not check_res["passed"]:
            logger.error(
                "[MicroPluginWorkbench] 内置模板 %s 未通过安全自检，已跳过初始化: %s",
                slug,
                [c["detail"] for c in check_res["checks"] if not c["ok"]],
            )
            continue
        new_hash = _template_hash(tpl["html"])

        if not hpath.is_file() and not mpath.is_file():
            pdir.mkdir(parents=True, exist_ok=True)
            slots = _normalize_slots(tpl.get("slots"))
            _atomic_write_text(hpath, tpl["html"])
            _save_snapshot(pdir, _STARTER_TEMPLATE_VERSION, tpl["html"])
            meta = {
                "id": slug,
                "name": tpl["name"][:32],
                "description": tpl["description"],
                "category": tpl["category"],
                "version": _STARTER_TEMPLATE_VERSION,
                "entry": "index.html",
                "slots": slots,
                "nav_order": 100,
                "icon": "",
                "permissions": _starter_required_permissions(tpl, slots),
                "builtin": True,
                "template_version": _STARTER_TEMPLATE_VERSION,
                "template_hash": new_hash,
                "builtin_conflict": "",
                "updated_at": now,
                "history": [
                    {
                        "version": _STARTER_TEMPLATE_VERSION,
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
            continue

        # ---- 存量目录：判定手改与否，决定升级还是保留+明示冲突 ----
        raw_meta: Dict[str, Any] = {}
        if mpath.is_file():
            try:
                parsed = json.loads(mpath.read_text(encoding="utf-8"))
                raw_meta = parsed if isinstance(parsed, dict) else {}
            except Exception:
                raw_meta = {}
        meta, corrupted = _safe_load_manifest(mpath, slug) if mpath.is_file() else ({
            "id": slug, "name": slug[:32], "description": "", "category": "自定义工具",
            "version": "1.0.0", "entry": "index.html", "slots": _normalize_slots(tpl.get("slots")),
            "nav_order": 100, "icon": "", "permissions": [], "builtin": True,
            "template_version": "", "template_hash": "", "builtin_conflict": "",
            "updated_at": "", "history": [],
        }, True)
        old_html = hpath.read_text(encoding="utf-8", errors="replace") if hpath.is_file() else ""
        slots = _normalize_slots(meta.get("slots")) if raw_meta.get("slots") else _normalize_slots(tpl.get("slots"))
        required_perms = _starter_required_permissions(tpl, slots)
        missing_perms = [x for x in required_perms if x not in _normalize_permissions(raw_meta.get("permissions"))]
        modified, reason = _starter_user_modified(pdir, tpl, meta, raw_meta, old_html)
        old_check = _static_self_check(old_html) if old_html else {"passed": False, "checks": []}

        if modified:
            # 保留用户源码；权限缺失只补清单（代码实际调用的权限），冲突明示。
            conflict = (
                f"官方模板已有新版出厂 v{_STARTER_TEMPLATE_VERSION}，但你的版本改过（{reason}），"
                "已保留你的源码未覆盖。想用新版：先复制为我的插件留底，再恢复出厂默认；"
                + ("当前源码未通过安全自检，安装/运行会被拦截，恢复出厂可修复。" if not old_check["passed"] else "")
            )
            merged_perms = _effective_permissions(
                _normalize_permissions(raw_meta.get("permissions"))
                + [x for x in _infer_required_permissions(old_html) if x not in _normalize_permissions(raw_meta.get("permissions"))],
                slots, old_html,
            )
            if meta.get("builtin_conflict") != conflict or set(merged_perms) != set(_normalize_permissions(raw_meta.get("permissions"))):
                meta["permissions"] = merged_perms
                meta["builtin"] = True
                meta["builtin_conflict"] = conflict
                meta["updated_at"] = now
                _atomic_write_text(mpath, json.dumps(meta, ensure_ascii=False, indent=2))
            continue

        # 未手改：与新版完全一致且清单完整则不动盘（幂等，避免每次 list 都写）。
        up_to_date = (
            old_html == tpl["html"]
            and not corrupted
            and meta.get("template_hash") == new_hash
            and meta.get("template_version") == _STARTER_TEMPLATE_VERSION
            and meta.get("name") == tpl["name"][:32]
            and not missing_perms
            and not meta.get("builtin_conflict")
        )
        if up_to_date:
            continue

        reasons = []
        if not old_html:
            reasons.append("源码缺失补建")
        elif old_html != tpl["html"]:
            reasons.append("源码升级到新版出厂")
        if old_html and not old_check["passed"]:
            reasons.append("旧版未通过安全自检已修复")
        if missing_perms:
            reasons.append(f"补齐缺失权限 {', '.join(missing_perms)}")
        if corrupted:
            reasons.append("manifest 损坏已重建")
        if meta.get("name") != tpl["name"][:32]:
            reasons.append("名称同步官方新名")

        if old_html and old_html != tpl["html"]:
            _save_snapshot(pdir, f"{meta.get('version') or '1.0.0'}-preupgrade", old_html)
        pdir.mkdir(parents=True, exist_ok=True)
        if old_html != tpl["html"]:
            _atomic_write_text(hpath, tpl["html"])
        _save_snapshot(pdir, _STARTER_TEMPLATE_VERSION, tpl["html"])
        history = list(meta.get("history") or [])
        history.append({
            "version": _STARTER_TEMPLATE_VERSION,
            "prompt": "官方模板自动升级",
            "summary": "；".join(reasons) or "同步新版出厂模板",
            "checks": check_res["checks"],
            "passed": True,
            "has_snapshot": True,
            "timestamp": now,
        })
        meta.update({
            "id": slug,
            "name": tpl["name"][:32],
            "description": tpl["description"],
            "category": tpl["category"],
            "version": _STARTER_TEMPLATE_VERSION,
            "entry": "index.html",
            "slots": slots,
            "permissions": _effective_permissions(
                _normalize_permissions(raw_meta.get("permissions"))
                + [x for x in required_perms if x not in _normalize_permissions(raw_meta.get("permissions"))],
                slots, tpl["html"],
            ),
            "builtin": True,
            "template_version": _STARTER_TEMPLATE_VERSION,
            "template_hash": new_hash,
            "builtin_conflict": "",
            "updated_at": now,
            "history": history[-30:],
        })
        _atomic_write_text(mpath, json.dumps(meta, ensure_ascii=False, indent=2))
        if old_html and old_html != tpl["html"]:
            _sync_installed_starter_copy(slug, tpl, old_html, meta["permissions"], _STARTER_TEMPLATE_VERSION)
        logger.info("[MicroPluginWorkbench] 官方模板 %s 自动升级: %s", slug, "；".join(reasons))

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
        _code = ""
        if hpath.is_file():
            try:
                _code = hpath.read_text(encoding="utf-8", errors="replace")
            except Exception:
                _code = ""
        items.append({
            "id": meta["id"],
            "name": meta["name"],
            "description": meta["description"],
            "category": meta["category"],
            "version": meta["version"],
            "permissions": _effective_permissions(meta["permissions"], _normalize_slots(meta.get("slots")), _code),
            "slots": _normalize_slots(meta.get("slots")),
            "builtin": meta["builtin"],
            "builtin_conflict": str(meta.get("builtin_conflict") or ""),
            "builtin_update_available": bool(meta.get("builtin_conflict")),
            "template_version": str(meta.get("template_version") or ""),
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

    meta["permissions"] = _effective_permissions(
        meta.get("permissions") or [],
        _normalize_slots(meta.get("slots")),
        "\n".join(str(v) for v in file_contents.values()),
    )
    return {
        **meta,
        "id": slug,
        "builtin_update_available": bool(meta.get("builtin_conflict")),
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
    slots: Optional[List[str]] = None,
) -> Dict[str, Any]:
    clean_slots = _validate_slots_input(slots)
    ensure_starter_plugins()
    clean_name = (name or "").strip()[:32]
    clean_desc = (description or "").strip()[:500]
    clean_cat = (category or "自定义工具").strip()[:40] or "自定义工具"
    if not clean_name:
        raise ValueError("微插件名称不能为空")
    slug = _sanitize_slug(clean_name if re.search(r"[a-zA-Z0-9]", clean_name) else f"plugin-{int(datetime.now().timestamp())}")
    pdir = workbench_root() / slug
    _suffix = 0
    while pdir.exists():
        # 同秒连建/同名连建必须换唯一 slug，绝不覆盖已有插件目录
        _suffix += 1
        slug = f"{slug[:36]}-{int(datetime.now().timestamp()) % 100000}-{_suffix}"
        pdir = workbench_root() / slug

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
        tpl = _STARTER_MAP[template_id]
        base_html = tpl["html"]
        perms = list(tpl["permissions"])
        if slots is None:
            # 从官方模板新建且用户没选槽位时，沿用模板的推荐槽位
            clean_slots = _normalize_slots(tpl.get("slots"))
    perms = _merge_slot_permissions(perms, clean_slots)

    now = datetime.now().isoformat(timespec="seconds")
    check_res = _static_self_check(base_html)
    if not check_res["passed"]:
        failed = [c["detail"] for c in check_res["checks"] if not c["ok"]]
        raise ValueError("初始源码未通过安全/结构自检（未落盘）：" + "；".join(failed))
    pdir.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": slug,
        "name": clean_name,
        "description": clean_desc,
        "category": clean_cat,
        "version": "1.0.0",
        "entry": "index.html",
        "slots": clean_slots,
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


def duplicate_micro_plugin(slug: str) -> Dict[str, Any]:
    """复制任意微插件（含内置模板）为一份可自由改的「我的插件」。

    源源码与附带文件先过与安装相同的自检，未通过不复制、不落盘
    （防止磁盘上被篡改的坏代码借复制洗白）。
    """
    source = get_micro_plugin(slug)
    if not source.get("html"):
        raise ValueError("源微插件缺少 index.html，无法复制")
    src_check = _static_self_check(str(source["html"]))
    if not src_check["passed"]:
        failed = [c["detail"] for c in src_check["checks"] if not c["ok"]]
        raise ValueError("源微插件未通过安全/结构自检，禁止复制：" + "；".join(failed))
    for fname, content in (source.get("file_contents") or {}).items():
        if fname in ("index.html", "manifest.json"):
            continue
        low = fname.lower()
        text = str(content)
        if low.endswith((".html", ".htm")) and not _static_self_check(text)["passed"]:
            raise ValueError(f"附带页面 {fname} 未通过安全自检，禁止复制")
        if low.endswith(".css") and _CSS_EXTERNAL_RE.search(text):
            raise ValueError(f"样式文件 {fname} 包含外链 @import/url()，禁止复制")
        if low.endswith(".js") and (_NETWORK_API_RE.search(text) or _DANGEROUS_EXEC_RE.search(text)):
            raise ValueError(f"脚本文件 {fname} 包含禁止语法，禁止复制")
    copy = create_micro_plugin(
        name=f"{source.get('name') or slug} 副本"[:32],
        description=str(source.get("description") or ""),
        category=str(source.get("category") or "自定义工具"),
        permissions=list(source.get("permissions") or []),
        slots=_normalize_slots(source.get("slots")),
    )
    pdir = workbench_root() / copy["id"]
    for fname, content in (source.get("file_contents") or {}).items():
        if fname in ("index.html", "manifest.json"):
            continue
        if _SAFE_REL_FILE_RE.match(fname) and Path(fname).suffix.lower() in _ALLOWED_FILE_EXTS:
            _atomic_write_text(pdir / fname, str(content))
    _atomic_write_text(pdir / "index.html", str(source["html"]))
    _save_snapshot(pdir, "1.0.0", str(source["html"]))
    return get_micro_plugin(copy["id"])


async def update_micro_plugin_slots(slug: str, slots: Any) -> Dict[str, Any]:
    """改安装位置（槽位）：校验白名单、补齐槽位上下文权限；已安装的自动同步已装副本。

    已装副本（DATA_DIR/plugins/<slug>/plugin.json + plugin_manager 库内 manifest）
    一并更新并重新登记（保留原启用状态），改完即生效，不再要求用户重新安装。
    同步失败如实抛错（工作台位置已保存），绝不假报已生效。
    """
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    clean_slots = _validate_slots_input(slots)
    lock = _get_slug_lock(slug)
    if lock.locked():
        raise RuntimeError("BUSY:该微插件正在处理中，请稍候再改安装位置")
    async with lock:
        pdir = workbench_root() / slug
        mpath = pdir / "manifest.json"
        if not pdir.is_dir():
            raise FileNotFoundError(f"未找到微插件：{slug}")
        meta, _ = _safe_load_manifest(mpath, slug) if mpath.is_file() else ({
            "id": slug, "name": slug[:32], "description": "", "category": "自定义工具",
            "version": "1.0.0", "entry": "index.html", "slots": list(DEFAULT_SLOTS),
            "nav_order": 100, "icon": "", "permissions": [],
            "builtin": slug in _STARTER_MAP, "updated_at": "", "history": [],
        }, True)
        meta["slots"] = clean_slots
        meta["permissions"] = _merge_slot_permissions(
            _normalize_permissions(meta.get("permissions")), clean_slots
        )
        meta["updated_at"] = datetime.now().isoformat(timespec="seconds")
        _atomic_write_text(mpath, json.dumps(meta, ensure_ascii=False, indent=2))
        detail = get_micro_plugin(slug)
        detail["installed_synced"] = await _sync_installed_slots(slug, clean_slots, meta["permissions"])
        return detail


async def _sync_installed_slots(slug: str, clean_slots: List[str], permissions: List[str]) -> bool:
    """把新槽位同步到已安装副本并重新登记；未安装返回 False，同步失败抛 ValueError。"""
    from app.core.paths import DATA_DIR
    from app.services import plugin_manager as pm

    install_dir = Path(DATA_DIR) / "plugins" / slug
    pj = install_dir / "plugin.json"
    if not pj.is_file():
        return False
    try:
        manifest = json.loads(pj.read_text(encoding="utf-8"))
    except Exception:
        return False
    if not isinstance(manifest, dict) or manifest.get("micro_workbench_slug") != slug:
        return False
    records = await pm.list_plugins()
    rec = next(
        (r for r in records
         if isinstance(r.manifest, dict) and r.manifest.get("micro_workbench_slug") == slug),
        None,
    )
    if rec is None:
        return False
    manifest["slots"] = clean_slots
    manifest["permissions"] = _effective_permissions(
        permissions, clean_slots, _installed_code_text(slug)
    )
    _atomic_write_text(pj, json.dumps(manifest, ensure_ascii=False, indent=2))
    reg = await pm.install_plugin(
        source=str(install_dir), source_type=pm.SOURCE_LOCAL, enable=bool(rec.enabled)
    )
    if not isinstance(reg, dict) or not reg.get("success"):
        raise ValueError(
            "安装位置已保存，但同步到已安装版本失败："
            + str((reg or {}).get("message") or (reg or {}).get("error") or "重新登记未成功")
            + "；请点一次「安装」手动同步"
        )
    return True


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
        # 手改源码加了新宿主 API 调用时按代码补权限（与 AI 生成同口径），
        # 否则运行时必被拒绝且界面无处改权限；未再调用的写回权限同步回收。
        _inferred = _infer_required_permissions(html_text)
        meta["permissions"] = _effective_permissions(
            list(meta.get("permissions") or []) + [x for x in _inferred if x not in (meta.get("permissions") or [])],
            _normalize_slots(meta.get("slots")),
            html_text,
        )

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
            if "slots" in parsed:
                parsed["slots"] = _validate_slots_input(parsed.get("slots"))
                parsed["permissions"] = _merge_slot_permissions(
                    _normalize_permissions(raw_perms), parsed["slots"]
                )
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
    """将内置模板恢复为出厂默认：源码 + manifest 清单整套回 STARTER_TEMPLATES。

    口径：恢复默认 = 回出厂清单。name/description/category/slots/permissions/
    version/nav_order/icon 全部重置为出厂值（已安装时前端按恢复后的出厂槽位
    重新安装同步，不保留手改的槽位选择；想保留改动先「复制为我的插件」）。
    附带工程文件（app.js/style.css 等）一并清掉，否则坏附带文件仍会拦 runtime，
    恢复就修不好。保留：history（追加一条恢复记录）、snapshots/ 快照、
    插件本地存档（localStorage，不在此处）。builtin_conflict 清空，
    template_version/template_hash 回出厂，之后 ensure 不再误判手改。
    """
    if slug not in _STARTER_MAP:
        raise ValueError("仅内置精选模板支持恢复默认")
    tpl = _STARTER_MAP[slug]
    lock = _get_slug_lock(slug)
    if lock.locked():
        raise RuntimeError("BUSY:该微插件正在处理中，请稍候再恢复默认")
    async with lock:
        check_res = _static_self_check(tpl["html"])
        if not check_res["passed"]:
            failed = [c["detail"] for c in check_res["checks"] if not c["ok"]]
            raise ValueError("出厂模板未通过安全自检，已拒绝恢复：" + "；".join(failed))
        pdir = workbench_root() / slug
        pdir.mkdir(parents=True, exist_ok=True)
        mpath = pdir / "manifest.json"
        meta, _ = _safe_load_manifest(mpath, slug) if mpath.is_file() else ({}, True)
        history = list(meta.get("history") or [])
        now = datetime.now().isoformat(timespec="seconds")
        slots = _normalize_slots(tpl.get("slots"))
        # 清附带工程文件（只清插件目录顶层的已知工程文件类型，不动 snapshots/）
        for child in list(pdir.iterdir()):
            if (
                child.is_file()
                and child.name not in ("index.html", "manifest.json")
                and child.suffix.lower() in _ALLOWED_FILE_EXTS
                and not child.name.startswith(".")
            ):
                child.unlink()
        _atomic_write_text(pdir / "index.html", tpl["html"])
        _save_snapshot(pdir, _STARTER_TEMPLATE_VERSION, tpl["html"])
        history.append({
            "version": _STARTER_TEMPLATE_VERSION,
            "prompt": "恢复内置模板出厂默认",
            "summary": "源码与清单（名称/权限/安装位置）已重置为出厂默认，附带工程文件已清除",
            "checks": check_res["checks"],
            "passed": True,
            "has_snapshot": True,
            "timestamp": now,
        })
        factory_meta = {
            "id": slug,
            "name": tpl["name"][:32],
            "description": tpl["description"],
            "category": tpl["category"],
            "version": _STARTER_TEMPLATE_VERSION,
            "entry": "index.html",
            "slots": slots,
            "nav_order": 100,
            "icon": "",
            "permissions": _starter_required_permissions(tpl, slots),
            "builtin": True,
            "template_version": _STARTER_TEMPLATE_VERSION,
            "template_hash": _template_hash(tpl["html"]),
            "builtin_conflict": "",
            "updated_at": now,
            "history": history[-30:],
        }
        _atomic_write_text(mpath, json.dumps(factory_meta, ensure_ascii=False, indent=2))
        return get_micro_plugin(slug)


async def delete_micro_plugin(slug: str) -> bool:
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    if slug in _STARTER_MAP:
        raise ValueError("官方模板不能删除（删了也会自动恢复）；不用可不安装，想改请先复制为我的插件")
    lock = _get_slug_lock(slug)
    if lock.locked():
        raise RuntimeError("BUSY:该微插件正在生成或保存中，请先停止后再删除")
    async with lock:
        pdir = workbench_root() / slug
        existed = pdir.exists()
        # 同步卸载已安装副本，否则删了源插件仍在四槽位继续运行
        try:
            from app.core.paths import DATA_DIR
            from app.services import plugin_manager as pm

            for rec in await pm.list_plugins():
                manifest = rec.manifest if isinstance(rec.manifest, dict) else {}
                if str(manifest.get("micro_workbench_slug") or "") == slug:
                    await pm.uninstall_plugin(rec.id)
            install_dir = Path(DATA_DIR) / "plugins" / slug
            pj = install_dir / "plugin.json"
            if pj.is_file():
                try:
                    raw_pj = json.loads(pj.read_text(encoding="utf-8"))
                except Exception:
                    raw_pj = {}
                if isinstance(raw_pj, dict) and raw_pj.get("micro_workbench_slug") == slug:
                    shutil.rmtree(install_dir, ignore_errors=True)
        except Exception as err:
            logger.warning("[MicroPluginWorkbench] 删除 %s 时卸载已安装副本失败: %s", slug, err)
        if not existed:
            return False
        shutil.rmtree(pdir)
        return True


async def install_micro_plugin_to_libai(
    slug: str, *, enable: bool = False, slots: Optional[List[str]] = None
) -> Dict[str, Any]:
    """将工作台通过自检的微插件正式安装到梨白插件目录（`DATA_DIR/plugins/<slug>`）。"""
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    lock = _get_slug_lock(slug)
    if lock.locked():
        raise RuntimeError("BUSY:该微插件正在处理中，请稍候再安装")

    async with lock:
        # 先自检再落槽位：安装失败不能顺带改掉工作台槽位/权限
        plugin = get_micro_plugin(slug)
        if not plugin.get("checks", {}).get("passed"):
            raise ValueError("当前微插件未通过安全与结构自检，禁止安装")
        _bad_file = _check_project_files(plugin.get("file_contents") or {})
        if _bad_file:
            raise ValueError(_bad_file + "，禁止安装")
        if slots is not None:
            clean_slots = _validate_slots_input(slots)
            mpath = workbench_root() / slug / "manifest.json"
            meta, _ = _safe_load_manifest(mpath, slug) if mpath.is_file() else ({}, True)
            if meta:
                meta["slots"] = clean_slots
                meta["permissions"] = _effective_permissions(
                    meta.get("permissions") or [], clean_slots,
                    "\n".join(str(v) for v in (plugin.get("file_contents") or {}).values()),
                )
                meta["updated_at"] = datetime.now().isoformat(timespec="seconds")
                _atomic_write_text(mpath, json.dumps(meta, ensure_ascii=False, indent=2))
            plugin = get_micro_plugin(slug)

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

        _had_prior_install = existing_pj.is_file()
        install_dir.mkdir(parents=True, exist_ok=True)
        for fname in plugin.get("files", []):
            src_file = src_dir / fname
            if src_file.is_file():
                shutil.copy2(str(src_file), str(install_dir / fname))
        # 清理上一版残留文件：工程里已删的旧 js/css 不能继续被内联执行
        _keep = set(plugin.get("files", [])) | {"plugin.json"}
        for _old in install_dir.iterdir():
            if _old.is_file() and _old.name not in _keep:
                try:
                    _old.unlink()
                except Exception as err:
                    logger.debug("[MicroPluginWorkbench] 清理旧安装文件 %s 失败: %s", _old, err)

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
            if not _had_prior_install:
                # 首次安装登记失败：清掉半成品目录，runtime 不能跑未登记插件
                shutil.rmtree(install_dir, ignore_errors=True)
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


def _installed_code_text(slug: str) -> str:
    try:
        from app.core.paths import DATA_DIR

        entry = Path(DATA_DIR) / "plugins" / slug / "index.html"
        return entry.read_text(encoding="utf-8", errors="replace") if entry.is_file() else ""
    except Exception:
        return ""


# 测试探针插件（slot-probe 四槽位探针，category=测试）是开发验证件，
# 不许出现在生产界面（编辑器扩展/导航/孵化/命令槽位）；插件工作台管理
# 列表仍能看到它以便删除。开发验证时 LIBAI_ALLOW_TEST_PLUGINS=1 放行。
_TEST_PLUGIN_SLUGS = {"slot-probe"}


def _is_test_plugin(slug: str, manifest: Dict[str, Any]) -> bool:
    if os.environ.get("LIBAI_ALLOW_TEST_PLUGINS") == "1":
        return False
    if slug in _TEST_PLUGIN_SLUGS:
        return True
    return str(manifest.get("category") or "").strip() == "测试" and slug.endswith("-probe")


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
        if _is_test_plugin(slug, manifest):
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
            "permissions": _effective_permissions(
                manifest.get("permissions") or [], slots, _installed_code_text(slug)
            ),
            "installed_at": rec.created_at or 0,
        })
    items.sort(key=lambda x: (x["nav_order"], x["installed_at"], x["slug"]))
    return items


def get_micro_plugin_runtime(
    slug: str, slot: Optional[str] = None, *, preview: bool = False
) -> Dict[str, Any]:
    """加载微插件运行时产物与清单（供公共宿主安全渲染）。

    preview=False（默认，正式运行）：只认已安装副本；未安装/已卸载直接
    报明确错误，绝不回退工作台源码——卸载后直链不能再跑。
    preview=True（工作台试用预览）：读工作台最新源码（未安装也可试用），
    仍强制安全自检。工作台预览界面走详情接口取源码，此参数供需要
    runtime 口径的预览调用方显式区分。
    """
    if not _SLUG_RE.match(slug or ""):
        raise ValueError("非法的微插件标识")
    if _is_test_plugin(slug, {}):
        raise ValueError(f"测试插件 {slug} 不在生产界面运行（插件工作台中可查看/删除）")
    from app.core.paths import DATA_DIR

    install_dir = Path(DATA_DIR) / "plugins" / slug
    pj = install_dir / "plugin.json"
    if preview:
        plugin = get_micro_plugin(slug)
        if not plugin.get("checks", {}).get("passed"):
            failed = [c["detail"] for c in plugin.get("checks", {}).get("checks", []) if not c["ok"]]
            raise ValueError(f"微插件 {slug} 未通过安全自检，已阻止执行：" + "；".join(failed))
        _bad = _check_project_files(plugin.get("file_contents") or {})
        if _bad:
            raise ValueError(f"微插件 {slug} {_bad}，已阻止执行")
        if slot and slot not in _normalize_slots(plugin.get("slots")):
            raise ValueError(f"微插件 {slug} 未安装到该位置（{slot}），已阻止在此运行")
        return {**plugin, "slug": slug, "preview": True}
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
        # 执行入口再验一次：磁盘上被篡改/旧版坏代码未过自检不下发执行
        # （工作台 get 仍可查看源码修复，runtime 只负责「能跑的才给」）。
        runtime_check = _static_self_check(html)
        if not runtime_check["passed"]:
            failed = [c["detail"] for c in runtime_check["checks"] if not c["ok"]]
            raise ValueError(f"微插件 {slug} 未通过安全自检，已阻止执行：" + "；".join(failed))
        _bad = _check_project_files(file_contents)
        if _bad:
            raise ValueError(f"微插件 {slug} {_bad}，已阻止执行")
        runtime_slots = _normalize_slots(raw_pj.get("slots"))
        if slot and slot not in runtime_slots:
            raise ValueError(f"微插件 {slug} 未安装到该位置（{slot}），已阻止在此运行")
        return {
            "slug": slug,
            "name": str(raw_pj.get("displayName") or raw_pj.get("name") or slug),
            "description": str(raw_pj.get("description") or ""),
            "version": str(raw_pj.get("version") or "1.0.0"),
            "entry": entry,
            "slots": runtime_slots,
            "nav_order": _normalize_nav_order(raw_pj.get("nav_order")),
            "icon": _normalize_icon(raw_pj.get("icon")),
            "permissions": _effective_permissions(
                raw_pj.get("permissions") or [], runtime_slots,
                "\n".join(str(v) for v in file_contents.values()),
            ),
            "html": html,
            "file_contents": file_contents,
        }
    raise FileNotFoundError(
        f"微插件 {slug} 未安装（或已卸载），不能直接运行：请先在插件工作台安装后再打开；"
        "工作台里的试用预览不受影响"
    )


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
            "5. 可调用宿主注入的 Promise 接口 window.libai（全部接口如下，没有 fs.write / net.fetch，不要臆造）：\n"
            "   - novels.list() -> {novels:[{id,title,description}]}（需 fs.read 权限）\n"
            "   - storage.get(key) / storage.set(key, value) / storage.remove(key)（需 storage）\n"
            "   - ai.chat({prompt}) -> {text}（需 ai.chat）\n"
            "   - ui.toast(msg)（需 ui.toast）；ui.theme() -> {dark}；clipboard.write(txt)（需 clipboard.write）\n"
            "   - window.libai.context.book.read() -> 当前作品/孵化项目信息或 null（需 context.book.read；编辑器、孵化、绑定作品时可用）\n"
            "   - window.libai.context.chapter.read({offset, limit}) -> {chapterTitle, content, totalLength, truncated}（需 context.chapter.read；仅编辑器扩展槽位 editor_panel 有章节上下文，其他槽位会拒绝，必须做降级提示）\n"
            "   - window.libai.context.selection.read() -> {text, from, to}（需 context.selection.read；仅 editor_panel）\n"
            "   - window.libai.context.characters.read() -> 当前作品人物列表（含姓名/身份/关系）或空/null（需 context.characters.read；editor_panel 与 incubation_widget 默认授予，绑定作品时可用；无人物或未绑定时必须明示，禁止编造示例人物冒充）\n"
            "   - window.libai.context.outline.read() -> 当前作品大纲（卷/章结构与要点）或空/null（需 context.outline.read；editor_panel 与 incubation_widget 默认授予；无大纲时明示降级）\n"
            "   - window.libai.context.stats.read() -> 当前作品字数统计（今日字数/全书累计等）或 null（需 context.stats.read；editor_panel 与 incubation_widget 默认授予；读不到时明示并提供手动填写等降级）\n"
            "   - window.libai.context.foreshadows.read() -> {foreshadows:[{title,description,status,done,planted,resolveChapter}],count} 当前作品真书伏笔库只读（需 context.foreshadows.read；editor_panel 与 incubation_widget 默认授予，绑定作品时可用；插件本地记录用 storage 存并与真书库分开明示，禁止回写或拿本地冒充真书）\n"
            "   - window.libai.context.chapter.write({mode:'replace_selection'|'replace_text'|'insert_cursor'|'append', targetText, replacementText, reason}) -> {applied}（需 context.chapter.write；仅 editor_panel，且每次都要用户在确认弹窗里批准后才落字，必须由按钮点击触发并处理 applied=false）\n"
            "   分级授权：以上 context.*.read 全部是默认只读权限，只能读取、不能改动作品任何数据；唯一写回通道是 context.chapter.write，且须用户逐次确认后才落字。不要臆造 characters.write / outline.write 等不存在的写接口；插件自己的数据用 storage 存。\n"
            "   另有只读 window.__LIBAI_CONTEXT__（绑定作品/项目信息，可能为 null）。\n"
            "6. 安装槽位决定插件出现在哪：nav_page=左侧导航独立页；editor_panel=章节编辑器「扩展」面板（带章节读/划词/人物/大纲/统计/伏笔只读，代码调用 chapter.write 后系统自动补写回权限且落字须用户逐次确认，界面要紧凑）；incubation_widget=孵化项目工作区小部件（带作品/人物/大纲/统计/伏笔只读上下文，无章节写回；未关联正式作品时伏笔如实报错）；command=命令面板（Ctrl+Shift+P）触发的弹窗工具。nav_page/command 不隐含上下文权限，用到 context 接口时靠 manifest 声明（生成后系统会按代码自动补全权限清单）。按用户需求里提到的槽位设计界面密度与上下文用法，没提到的槽位不要假设有章节上下文。\n"
            "7. 页面需适配桌面宽屏与 390px 手机端预览，确保零 JS 报错且交互顺滑。\n"
            "8. 严禁在 setInterval / setTimeout / requestAnimationFrame 或页面加载时循环自动调用 window.libai.ai.chat()；所有 AI 调用必须由用户明确点击按钮触发，并展示进度、支持停止与报错提示。"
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
            f"安装槽位：{', '.join(_normalize_slots(plugin.get('slots')))}\n"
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

        reference_image_fallback = False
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
            reference_image_fallback = True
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
        merged_perms = _merge_slot_permissions(
            existing_perms + [p for p in inferred_perms if p not in existing_perms],
            _normalize_slots(meta.get("slots")),
        )
        added_perms = [p for p in merged_perms if p not in existing_perms]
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
            "reference_images_used": bool(valid_imgs) and not reference_image_fallback,
            "reference_image_fallback": reference_image_fallback,
        }
