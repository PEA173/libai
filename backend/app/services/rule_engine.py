"""
rule_engine.py - 小说书源规则引擎

借鉴 any-reader 的 AnalyzerManager 架构，实现前缀分发 + 管道式规则链。

规则表达式语法：
  @css:selector@attr    → CSS 选择器（BeautifulSoup + lxml）
  @xpath://expr          → XPath（lxml）
  @json:$.path           → JSONPath（内置轻量实现）
  @js:code               → JavaScript（quickjs 沙箱，可选）
  @regexp:pattern        → 正则提取
  无前缀                 → 自动检测（CSS/XPath/JSONPath）

链式操作符：
  rule1 && rule2         → 合并所有结果
  rule1 || rule2         → 取第一个非空
  rule##regex##replace   → 正则替换

模板变量：
  {{rule}}               → 嵌套规则求值
  $keyword / $page       → URL 变量替换
"""

import re
import json
import logging
from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# 解析器基类
# ═══════════════════════════════════════════════════════════════════════════════

class BaseAnalyzer(ABC):
    """解析器抽象基类"""

    @abstractmethod
    def get_elements(self, rule: str, body: str) -> List[str]:
        """用规则从 body 中提取元素列表"""
        ...

    @abstractmethod
    def get_string(self, rule: str, body: str) -> str:
        """用规则从 body 中提取单个字符串"""
        ...


# ═══════════════════════════════════════════════════════════════════════════════
# CSS 选择器解析器（基于 BeautifulSoup + lxml）
# ═══════════════════════════════════════════════════════════════════════════════

class AnalyzerCSS(BaseAnalyzer):
    """
    CSS 选择器解析器。

    规则格式: selector@suffix
    suffix:
      text      → 全部文本
      textNodes → 子元素文本逐行拼接
      html      → 去标签后的 HTML 文本
      outerHtml → 元素外层 HTML
      href/src/ → 属性提取

    额外支持:
      :eq(N)    → 选择第 N 个元素（jQuery 语法，BeautifulSoup 原生不支持）
      :skip(N)  → 跳过第 N 个元素（Legado !N 语法，N 可为负数表示从末尾算起）
    """

    # :eq(N) 伪选择器匹配
    _EQ_PATTERN = re.compile(r":eq\((\d+)\)")
    # :skip(N) 伪选择器匹配（N 可为负数）
    _SKIP_PATTERN = re.compile(r":skip\((-?\d+)\)")
    # Legado 索引语法: tag.N → tag:eq(N)（N 为纯数字）
    # 例如 a.0 → a:eq(0)，div.2 → div:eq(2)
    _LEGADO_INDEX_PATTERN = re.compile(r'([a-zA-Z][\w-]*)\.(\d+)(?![\w-])')

    def _parse_html(self, body: str):
        from bs4 import BeautifulSoup
        return BeautifulSoup(body, "lxml")

    def _normalize_legado_index(self, selector: str) -> str:
        """
        将 Legado 索引语法 tag.N 转换为 CSS :eq(N) 语法。

        Legado 格式: a.0 → 第0个 a 元素
        CSS 格式:    a:eq(0)

        注意：仅当 . 后面是纯数字时才转换，避免影响 CSS class 选择器。
        """
        if not selector or '.' not in selector:
            return selector
        # 反复替换，处理 tag.0.1 这类多层索引（Legado 偶尔出现）
        prev = selector
        for _ in range(5):
            result = self._LEGADO_INDEX_PATTERN.sub(r'\1:eq(\2)', prev)
            if result == prev:
                break
            prev = result
        return prev

    def _extract_eq_index(self, selector: str) -> Tuple[str, int]:
        """
        从选择器中提取 :eq(N) 索引。

        返回 (清理后的选择器, eq_index)，无 :eq() 时 eq_index = -1
        """
        m = self._EQ_PATTERN.search(selector)
        if m:
            idx = int(m.group(1))
            clean = self._EQ_PATTERN.sub("", selector).strip()
            return clean, idx
        return selector, -1

    def _extract_skip_index(self, selector: str) -> Tuple[str, int]:
        """
        从选择器中提取 :skip(N) 索引。

        返回 (清理后的选择器, skip_index)，无 :skip() 时 skip_index 为 None
        N 可为负数（-1 表示跳过最后一个元素）。
        """
        m = self._SKIP_PATTERN.search(selector)
        if m:
            idx = int(m.group(1))
            clean = self._SKIP_PATTERN.sub("", selector).strip()
            return clean, idx
        return selector, None

    @staticmethod
    def _apply_skip(nodes: list, skip_idx) -> list:
        """对节点列表应用 :skip(N) 过滤，跳过第 N 个元素。"""
        if skip_idx is None or not nodes:
            return nodes
        if skip_idx >= 0:
            if skip_idx < len(nodes):
                return nodes[:skip_idx] + nodes[skip_idx + 1:]
        else:
            abs_idx = len(nodes) + skip_idx
            if 0 <= abs_idx < len(nodes):
                return nodes[:abs_idx] + nodes[abs_idx + 1:]
        return nodes

    def get_elements(self, rule: str, body: str) -> List[str]:
        try:
            soup = self._parse_html(body)
            rule = self._normalize_legado_index(rule)
            selector, eq_idx = self._extract_eq_index(rule)
            selector, skip_idx = self._extract_skip_index(selector)
            nodes = soup.select(selector)
            nodes = self._apply_skip(nodes, skip_idx)
            if eq_idx >= 0:
                if eq_idx < len(nodes):
                    nodes = [nodes[eq_idx]]
                else:
                    nodes = []
            return [str(n) for n in nodes]
        except Exception as e:
            logger.debug(f"[CSS] get_elements 失败: {rule} → {e}")
            return []

    def get_string(self, rule: str, body: str) -> str:
        try:
            soup = self._parse_html(body)
            rule = self._normalize_legado_index(rule)
            selector_part, suffix = self._split_suffix(rule)
            if not selector_part:
                # 纯后缀规则（如 "text"、"href"）→ 直接作用于根元素
                # soup.find() 返回 <html>，需要深入到 body 内的实际内容元素
                root = soup.body.find() if soup.body else soup.find()
                if root:
                    return self._apply_suffix([root], suffix)
                return ""
            selector, eq_idx = self._extract_eq_index(selector_part)
            selector, skip_idx = self._extract_skip_index(selector)
            nodes = soup.select(selector)
            nodes = self._apply_skip(nodes, skip_idx)
            if eq_idx >= 0:
                if eq_idx < len(nodes):
                    nodes = [nodes[eq_idx]]
                else:
                    nodes = []
            if not nodes:
                return ""
            return self._apply_suffix(nodes, suffix)
        except Exception as e:
            logger.debug(f"[CSS] get_string 失败: {rule} → {e}")
            return ""

    def _split_suffix(self, rule: str) -> Tuple[str, str]:
        """
        分离选择器和 @suffix。

        当 rule 不含 @ 时，将整个 rule 作为 suffix（选择器为空）。
        这允许 "text"、"href" 等纯后缀规则直接作用于当前元素。
        """
        if "@" not in rule:
            return "", rule
        idx = rule.rfind("@")
        return rule[:idx], rule[idx + 1:]

    def _apply_suffix(self, nodes, suffix: str) -> str:
        if not nodes:
            return ""
        suffix_lower = suffix.lower() if suffix else "text"
        if suffix_lower == "text":
            return "\n".join(n.get_text() for n in nodes).strip()
        elif suffix_lower == "textnodes":
            parts = []
            for node in nodes:
                for t in node.strings:
                    t = t.strip()
                    if t:
                        parts.append(t)
            return "\n".join(parts)
        elif suffix_lower == "html":
            parts = []
            for node in nodes:
                raw = str(node)
                text = re.sub(r"<[^>]+>", "\n", raw)
                parts.append(text.strip())
            return "\n".join(parts).strip()
        elif suffix_lower == "outerhtml":
            return str(nodes[0])
        else:
            return nodes[0].get(suffix, "")


# ═══════════════════════════════════════════════════════════════════════════════
# XPath 解析器（基于 lxml）
# ═══════════════════════════════════════════════════════════════════════════════

class AnalyzerXPath(BaseAnalyzer):
    """XPath 表达式解析器（基于 lxml）"""

    def _parse_html(self, body: str):
        from lxml import etree
        try:
            return etree.HTML(body)
        except Exception:
            return etree.fromstring(body, parser=etree.HTMLParser())

    def get_elements(self, rule: str, body: str) -> List[str]:
        try:
            tree = self._parse_html(body)
            results = tree.xpath(rule)
            out = []
            for r in results:
                if hasattr(r, "tag"):
                    from lxml import etree
                    out.append(etree.tostring(r, encoding="unicode", method="html"))
                else:
                    out.append(str(r))
            return out
        except Exception as e:
            logger.debug(f"[XPath] get_elements 失败: {rule} → {e}")
            return []

    def get_string(self, rule: str, body: str) -> str:
        try:
            tree = self._parse_html(body)
            results = tree.xpath(rule)
            if not results:
                return ""
            parts = []
            for r in results:
                if hasattr(r, "tag"):
                    from lxml import etree
                    parts.append(etree.tostring(r, encoding="unicode", method="html"))
                else:
                    parts.append(str(r))
            return "\n".join(parts).strip()
        except Exception as e:
            logger.debug(f"[XPath] get_string 失败: {rule} → {e}")
            return ""


# ═══════════════════════════════════════════════════════════════════════════════
# JSONPath 解析器（内置轻量实现）
# ═══════════════════════════════════════════════════════════════════════════════

class AnalyzerJSON(BaseAnalyzer):
    """
    JSONPath 解析器（内置轻量实现）。

    支持语法：
    - $.key              → 根对象属性
    - $.key1.key2        → 嵌套属性
    - $.arr[0]           → 数组索引
    - $.arr[*]           → 数组所有元素
    - $.arr[*].key       → 数组元素的属性
    - $..key             → 递归搜索
    """

    def get_elements(self, rule: str, body: str) -> List[str]:
        data = self._parse_json(body)
        if data is None:
            return []
        results = self._query(rule, data)
        return [str(r) for r in results]

    def get_string(self, rule: str, body: str) -> str:
        results = self.get_elements(rule, body)
        return results[0] if results else ""

    def query_from_object(self, rule: str, data: Any) -> List[str]:
        results = self._query(rule, data)
        return [str(r) for r in results]

    def query_string_from_object(self, rule: str, data: Any) -> str:
        results = self.query_from_object(rule, data)
        return results[0] if results else ""

    def _parse_json(self, body: str) -> Any:
        if isinstance(body, (dict, list)):
            return body
        try:
            return json.loads(body)
        except (json.JSONDecodeError, TypeError):
            return None

    def _query(self, path: str, data: Any) -> List[Any]:
        """轻量 JSONPath 查询"""
        if not path or data is None:
            return []

        # 去掉开头的 $
        if path.startswith("$"):
            path = path[1:]

        # 去掉开头的 .
        if path.startswith("."):
            path = path[1:]

        if not path:
            return [data]

        tokens = self._tokenize(path)
        return self._resolve(tokens, data)

    def _tokenize(self, path: str) -> List[str]:
        """将 JSONPath 字符串拆分为 token 列表"""
        tokens = []
        i = 0
        while i < len(path):
            if path[i] == ".":
                i += 1
                if i < len(path) and path[i] == ".":
                    # 递归搜索 ..
                    i += 1
                    key, i = self._read_key(path, i)
                    tokens.append(f"..{key}")
                else:
                    key, i = self._read_key(path, i)
                    if key:
                        tokens.append(key)
            elif path[i] == "[":
                j = path.index("]", i)
                idx_str = path[i + 1:j]
                tokens.append(f"[{idx_str}]")
                i = j + 1
            else:
                key, i = self._read_key(path, i)
                if key:
                    tokens.append(key)
        return tokens

    def _read_key(self, path: str, start: int) -> Tuple[str, int]:
        """读取一个 key 名"""
        i = start
        while i < len(path) and path[i] not in (".", "["):
            i += 1
        return path[start:i], i

    def _resolve(self, tokens: List[str], data: Any) -> List[Any]:
        """递归解析 token 链"""
        current = [data]

        for token in tokens:
            next_level = []

            if token.startswith(".."):
                # 递归搜索
                key = token[2:]
                for item in current:
                    next_level.extend(self._recursive_find(item, key))
            elif token.startswith("[") and token.endswith("]"):
                idx_str = token[1:-1]
                for item in current:
                    if isinstance(item, list):
                        if idx_str == "*":
                            next_level.extend(item)
                        else:
                            try:
                                idx = int(idx_str)
                                if -len(item) <= idx < len(item):
                                    next_level.append(item[idx])
                            except (ValueError, IndexError) as exc:
                                logger.debug("[rule_engine] Suppressed: %s", exc)
                    elif isinstance(item, dict) and idx_str in item:
                        next_level.append(item[idx_str])
            else:
                # 普通 key
                for item in current:
                    if isinstance(item, dict) and token in item:
                        next_level.append(item[token])

            current = next_level

        return current

    def _recursive_find(self, data: Any, key: str) -> List[Any]:
        """递归搜索所有层级的 key"""
        results = []
        if isinstance(data, dict):
            if key in data:
                results.append(data[key])
            for v in data.values():
                results.extend(self._recursive_find(v, key))
        elif isinstance(data, list):
            for item in data:
                results.extend(self._recursive_find(item, key))
        return results


# ═══════════════════════════════════════════════════════════════════════════════
# JavaScript 解析器（基于 quickjs 沙箱，可选）
# ═══════════════════════════════════════════════════════════════════════════════

class AnalyzerJS(BaseAnalyzer):
    """JavaScript 脚本解析器（quickjs 沙箱执行，可选依赖）"""

    def get_elements(self, rule: str, body: str) -> List[str]:
        result = self._execute(rule, body)
        if not result:
            return []
        try:
            parsed = json.loads(result)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
        except (json.JSONDecodeError, TypeError) as exc:
            logger.debug("[rule_engine] Suppressed: %s", exc)
        return [result] if result else []

    def get_string(self, rule: str, body: str) -> str:
        return self._execute(rule, body)

    def _execute(self, js_code: str, body: str) -> str:
        try:
            import quickjs
        except ImportError:
            logger.debug("[JS] quickjs 未安装，JS 规则降级为跳过")
            return ""
        try:
            ctx = quickjs.Context()
            ctx.set("result", body if isinstance(body, str) else json.dumps(body, ensure_ascii=False))
            ctx.set("baseUrl", "")
            ctx.set("src", body if isinstance(body, str) else "")
            output = ctx.eval(js_code)
            return str(output) if output is not None else ""
        except Exception as e:
            logger.debug(f"[JS] 执行失败: {e}")
            return ""


# ═══════════════════════════════════════════════════════════════════════════════
# 正则解析器
# ═══════════════════════════════════════════════════════════════════════════════

class AnalyzerRegExp(BaseAnalyzer):
    """正则表达式提取解析器"""

    def get_elements(self, rule: str, body: str) -> List[str]:
        try:
            pattern = re.compile(rule)
            matches = pattern.findall(body)
            results = []
            for m in matches:
                if isinstance(m, tuple):
                    results.append(m[0] if m else "")
                else:
                    results.append(m)
            return results
        except Exception as e:
            logger.debug(f"[RegExp] 失败: {rule} → {e}")
            return []

    def get_string(self, rule: str, body: str) -> str:
        results = self.get_elements(rule, body)
        return results[0] if results else ""


# ═══════════════════════════════════════════════════════════════════════════════
# 规则管理器（核心调度引擎）
# ═══════════════════════════════════════════════════════════════════════════════

class _SingleRule:
    """拆分后的单条规则"""
    __slots__ = ("analyzer", "rule", "replace")

    def __init__(self, analyzer: BaseAnalyzer, rule: str, replace: str = ""):
        self.analyzer = analyzer
        self.rule = rule
        self.replace = replace


class AnalyzerManager:
    """
    规则引擎核心 —— 前缀分发 + 管道执行 + 链式操作。

    用法:
        am = AnalyzerManager()
        # 提取列表
        items = am.get_elements("@css:.book-item", html)
        # 提取字符串
        title = am.get_string("@css:h1@text", html)
        # 链式规则
        result = am.get_string("@css:.info@html##<[^>]+>##", html)
        # OR 规则
        result = am.get_string("@css:.title@text||@xpath://h1/text()", html)
    """

    # 前缀匹配模式（按优先级排序）
    _PREFIX_PATTERNS = [
        ("css", re.compile(r"@css:", re.I)),
        ("xpath", re.compile(r"@xpath:", re.I)),
        ("json", re.compile(r"@json:", re.I)),
        ("js", re.compile(r"@js:", re.I)),
        ("regexp", re.compile(r"@regexp:", re.I)),
    ]

    # Legado <js>...</js> 标签匹配
    _JS_TAG_PATTERN = re.compile(r"^<js>([\s\S]*?)</js>\s*", re.I)

    def __init__(self):
        self._analyzers: Dict[str, BaseAnalyzer] = {
            "css": AnalyzerCSS(),
            "xpath": AnalyzerXPath(),
            "json": AnalyzerJSON(),
            "js": AnalyzerJS(),
            "regexp": AnalyzerRegExp(),
        }

    # ── 前缀检测 ──

    def _detect_prefix(self, rule: str) -> Tuple[str, str]:
        """
        检测规则前缀，返回 (解析器名, 去前缀后的规则)。

        支持：
        - @css: / @xpath: / @json: / @js: / @regexp: 前缀
        - <js>code</js> Legado 标签格式
        - 自动检测（$. → JSON, // → XPath, 其他 → CSS）
        """
        # 先检查 <js>...</js> Legado 标签
        m = self._JS_TAG_PATTERN.match(rule)
        if m:
            return "js", m.group(1)

        # 再检查标准前缀
        for name, pattern in self._PREFIX_PATTERNS:
            m = pattern.match(rule)
            if m:
                return name, rule[m.end():]
        return self._auto_detect(rule), rule

    def _auto_detect(self, rule: str) -> str:
        """根据规则内容自动推断解析器类型"""
        stripped = rule.strip()
        if stripped.startswith("$.") or stripped.startswith("$["):
            return "json"
        if stripped.startswith("//"):
            return "xpath"
        return "css"

    # ── Legado 选择器翻译 ──

    @staticmethod
    def _is_legado_selector(rule: str) -> bool:
        """检测是否为 Legado 原生选择器格式"""
        # 去掉 ## 替换部分
        rule_part = rule.split("##")[0].strip()
        # 去掉 @css: / @xpath: 等前缀（已有前缀的不是 Legado 格式）
        if rule_part.startswith(("@css:", "@xpath:", "@json:", "@js:", "@regexp:")):
            return False
        if rule_part.startswith("<js>"):
            return False
        # 检测 Legado 特征：class. / tag. / #id@tag. / #id@class.
        if rule_part.startswith("class.") or rule_part.startswith("tag."):
            return True
        if rule_part.startswith("#") and ("@tag." in rule_part or "@class." in rule_part or "@tbody" in rule_part or "@tr" in rule_part):
            return True
        if "@tag." in rule_part or "@class." in rule_part:
            return True
        # 检测 #id@tagname 格式（如 #author@tbody@tr!0）
        if rule_part.startswith("#") and "@" in rule_part:
            # 检查 @ 后面是否是纯标签名（如 tbody, tr, li, a 等）
            segs = rule_part.split("@")
            for seg in segs[1:]:
                seg_clean = seg.split("!")[0].split(".")[0].strip()
                if seg_clean and seg_clean.isalpha():
                    return True
        # 检测 a.0@href 格式（标签名.数字）
        import re as _re
        if _re.match(r'^[a-zA-Z][a-zA-Z0-9]*\.\d+[@#]', rule_part):
            return True
        # 检测 .classname.N@suffix 格式（Legado 简写，如 .odd.0@text, .even.1@text）
        if _re.match(r'^\.\w+\.\d+([@#]|$)', rule_part):
            return True
        # 检测 .classname.!N@suffix 格式（如 .odd.!0@text, .p.!-1@html）
        if _re.match(r'^\.\w+\.!-?\d+([@#]|$)', rule_part):
            return True
        return False

    @staticmethod
    def _translate_legado_selector(rule: str) -> str:
        """
        将 Legado 原生选择器翻译为标准 CSS 选择器。

        Legado 格式:
        - class.xxx       → .xxx
        - class.xxx.0     → .xxx:eq(0)
        - tag.xxx         → xxx
        - tag.xxx.0       → xxx:eq(0)
        - #id             → #id
        - @               → 后代选择器（空格）
        - !N              → :skip(N)（跳过第 N 个元素，N 可为负数）
        - @tbody/thead    → 跳过（HTML 隐式标签，BeautifulSoup 不自动创建）
        - @text           → @text（CSS 后缀，保持不变）
        - @href           → @href（CSS 后缀，保持不变）
        - ##regex##replace → 正则替换（保持不变）
        """
        # 先分离 ## 替换部分
        parts = rule.split("##")
        selector_part = parts[0]
        replace_part = "##".join(parts[1:]) if len(parts) > 1 else ""

        # 处理 @onclick@js:... 这类复合规则
        # 分离最后的 @suffix（如 @text, @href, @src, @onclick）
        # 注意：Legado 用 @ 分隔层级，但也用 @ 作为属性后缀
        # 策略：从右往左找最后一个 @xxx，如果是 text/href/src/html/onclick 等属性则作为后缀
        suffix = ""
        segs = selector_part.split("@")
        # 检查最后一个段是否是属性后缀
        attr_suffixes = {"text", "textnodes", "html", "outerhtml", "href", "src",
                         "onclick", "alt", "title", "content", "value", "class",
                         "id", "data-src", "data-href", "data-bid"}
        if len(segs) > 1 and segs[-1].lower().split(".")[0] in attr_suffixes:
            suffix = "@" + segs[-1]
            segs = segs[:-1]
            selector_part = "@".join(segs)

        # 翻译每一段
        css_segs = []
        for seg in segs:
            seg = seg.strip()
            if not seg:
                continue
            css_seg = AnalyzerManager._translate_legado_segment(seg)
            if css_seg:
                css_segs.append(css_seg)

        css_selector = " ".join(css_segs)

        # 重新组合
        result = css_selector + suffix
        if replace_part:
            result += "##" + replace_part

        return result

    @staticmethod
    def _translate_legado_segment(seg: str) -> str:
        """翻译单个 Legado 选择器段"""
        if not seg:
            return ""

        # tbody/thead/tfoot 在 HTML 中通常是隐式的（浏览器自动创建），
        # 但 BeautifulSoup/lxml 不会自动添加，跳过以避免匹配失败
        if seg.lower() in ("tbody", "thead", "tfoot"):
            return ""

        # #id 格式
        if seg.startswith("#") and "." not in seg and "!" not in seg:
            return seg

        # class.xxx[.N] 格式
        if seg.startswith("class."):
            parts = seg.split(".")
            # parts[0] = "class", parts[1] = class_name, parts[2] = optional index
            if len(parts) >= 2:
                class_name = parts[1]
                css = f".{class_name}"
                if len(parts) >= 3 and parts[2].isdigit():
                    css += f":eq({parts[2]})"
                elif len(parts) >= 3 and parts[2].startswith("!"):
                    # !0 表示跳过第0个
                    bang_val = parts[2][1:]
                    if bang_val.lstrip("-").isdigit():
                        css += f":skip({bang_val})"
                    else:
                        css += ":skip(0)"
                return css

        # tag.xxx[.N] 格式
        if seg.startswith("tag."):
            parts = seg.split(".")
            # parts[0] = "tag", parts[1] = tag_name, parts[2] = optional index
            if len(parts) >= 2:
                tag_name = parts[1]
                css = tag_name
                if len(parts) >= 3 and parts[2].isdigit():
                    css += f":eq({parts[2]})"
                elif len(parts) >= 3 and parts[2].startswith("!"):
                    bang_val = parts[2][1:]
                    if bang_val.lstrip("-").isdigit():
                        css += f":skip({bang_val})"
                    else:
                        css += ":skip(0)"
                return css

        # #id 格式（可能带 .N）
        if seg.startswith("#"):
            return seg

        # 纯标签名带 !N 后缀（如 tr!0 → tr:skip(0), p!-1 → p:skip(-1)）
        if "!" in seg and seg.split("!")[0].isalpha():
            tag = seg.split("!")[0]
            bang_val = seg.split("!")[1]
            if bang_val.lstrip("-").isdigit():
                return f"{tag}:skip({bang_val})"
            return f"{tag}:skip(0)"

        # 标签名.数字 格式（如 a.0 → a:eq(0)）
        parts = seg.split(".")
        if len(parts) == 2 and parts[0].isalpha() and parts[1].isdigit():
            return f"{parts[0]}:eq({parts[1]})"

        # .classname.N 格式（CSS 类名 + Legado 索引，如 .odd.0 → .odd:eq(0), .even.!-1 → .even:skip(-1)）
        if seg.startswith(".") and "." in seg[1:]:
            parts = seg.split(".")
            if len(parts) >= 3:
                last = parts[-1]
                if last.isdigit():
                    class_part = ".".join(parts[:-1])
                    return f"{class_part}:eq({last})"
                elif last.startswith("!"):
                    bang_val = last[1:]
                    if bang_val.lstrip("-").isdigit():
                        class_part = ".".join(parts[:-1])
                        return f"{class_part}:skip({bang_val})"
                    class_part = ".".join(parts[:-1])
                    return f"{class_part}:skip(0)"
            return seg

        # 已经是 CSS 格式（如 .v-list-item）
        if seg.startswith(".") or seg.startswith(":"):
            return seg

        # 带属性选择器的 CSS
        if "[" in seg or ">" in seg:
            return seg

        # 默认：当作标签名
        return seg

    # ── 规则拆分 ──

    def _split_rule(self, rule: str) -> List[_SingleRule]:
        """拆分复合规则字符串为 SingleRule 列表"""
        main_rule, replace = self._split_replace(rule)

        # 检测并翻译 Legado 原生选择器
        if self._is_legado_selector(main_rule):
            main_rule = self._translate_legado_selector(main_rule)

        prefix_name, clean_rule = self._detect_prefix(main_rule)
        analyzer = self._analyzers.get(prefix_name, self._analyzers["css"])
        return [_SingleRule(analyzer, clean_rule.strip(), replace)]

    def _split_replace(self, rule: str) -> Tuple[str, str]:
        """分离规则主体和 ## 正则替换部分"""
        parts = self._smart_split(rule, "##")
        if len(parts) == 1:
            return parts[0], ""
        main_rule = parts[0]
        replace = "##".join(parts[1:])
        return main_rule, replace

    # ── 核心执行方法 ──

    def get_elements(self, rule: str, body: str) -> List[str]:
        """规则 → 元素列表。支持 && (合并) 和 || (短路或) 链式操作。"""
        if not rule or not body:
            return []

        rule = rule.strip()

        # OR 链：取第一个非空结果
        if "||" in rule:
            parts = self._smart_split(rule, "||")
            if len(parts) > 1:
                for part in parts:
                    result = self.get_elements(part.strip(), body)
                    if result:
                        return result
                return []

        # AND 链：合并所有结果
        if "&&" in rule:
            parts = self._smart_split(rule, "&&")
            if len(parts) > 1:
                all_results: List[str] = []
                for part in parts:
                    result = self.get_elements(part.strip(), body)
                    all_results.extend(result)
                return all_results

        # 单条规则：管道执行
        single_rules = self._split_rule(rule)
        temp: Any = body
        for sr in single_rules:
            if isinstance(temp, list):
                temp = "\n".join(temp)
            results = sr.analyzer.get_elements(sr.rule, str(temp))
            if sr.replace:
                results = [self._apply_replace(r, sr.replace) for r in results]
            temp = results

        return temp if isinstance(temp, list) else [temp] if temp else []

    def get_string(self, rule: str, body: str) -> str:
        """规则 → 单个字符串。支持 ||、{{}} 模板变量、## 正则替换。"""
        if not rule or not body:
            return ""

        rule = rule.strip()

        # OR 链
        if "||" in rule:
            parts = self._smart_split(rule, "||")
            if len(parts) > 1:
                for part in parts:
                    result = self.get_string(part.strip(), body)
                    if result:
                        return result
                return ""

        # AND 链（取第一个结果）
        if "&&" in rule:
            parts = self._smart_split(rule, "&&")
            if len(parts) > 1:
                for part in parts:
                    result = self.get_string(part.strip(), body)
                    if result:
                        return result
                return ""

        # 模板变量 {{rule}}
        if "{{" in rule and "}}" in rule:
            return self._resolve_template(rule, body)

        # Legado @js: 管道规则（如 @onclick@js:result.match(...))
        if "@js:" in rule:
            pipeline_result = self._try_js_pipeline(rule, body)
            if pipeline_result is not None:
                return pipeline_result

        # 单条规则
        single_rules = self._split_rule(rule)
        temp: Any = body
        for sr in single_rules:
            if isinstance(temp, list):
                temp = "\n".join(temp)
            result = sr.analyzer.get_string(sr.rule, str(temp))
            if sr.replace:
                result = self._apply_replace(result, sr.replace)
            temp = result

        return str(temp) if temp else ""

    # ── Legado @js: 管道处理 ──

    def _try_js_pipeline(self, rule: str, body: str) -> Optional[str]:
        """
        处理 Legado @js: 管道规则。

        支持格式：
        - @attr@js:code              → 从根元素提取属性，执行 JS
        - selector@attr@js:code      → 选择元素，提取属性，执行 JS
        - @js:code                   → 直接对 body 执行 JS

        JS 代码中的 `result` 变量为前一步提取的值。

        返回 None 表示规则不匹配此模式，交给后续逻辑处理。
        """
        idx = rule.find("@js:")
        if idx == -1:
            return None

        before_js = rule[:idx]
        js_code = rule[idx + 4:].strip()

        # 解析 before_js 获取 CSS 选择器和属性名
        selector = ""
        attr_name = ""

        if before_js:
            if before_js.startswith("@"):
                # 格式: @attr@js:code
                attr_name = before_js[1:]
            elif "@" in before_js:
                # 格式: selector@attr@js:code
                at_idx = before_js.rfind("@")
                selector = before_js[:at_idx]
                attr_name = before_js[at_idx + 1:]
            else:
                # 只有选择器，无属性 → 对选中元素的文本执行 JS
                selector = before_js
        # else: 只有 @js:code，对 body 执行

        # 提取操作值
        result_value = ""

        if attr_name or selector:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(body, "lxml")

            # 如果选择器是 Legado 格式，翻译为 CSS
            if selector and self._is_legado_selector(selector):
                selector = self._translate_legado_selector(selector)

            # 处理 :eq(N) 和 :skip(N) 伪选择器（BeautifulSoup 原生不支持）
            eq_idx = -1
            skip_idx = None
            if selector:
                eq_match = re.search(r":eq\((\d+)\)", selector)
                if eq_match:
                    eq_idx = int(eq_match.group(1))
                    selector = re.sub(r":eq\(\d+\)", "", selector).strip()
                skip_match = re.search(r":skip\((-?\d+)\)", selector)
                if skip_match:
                    skip_idx = int(skip_match.group(1))
                    selector = re.sub(r":skip\(-?\d+\)", "", selector).strip()

            if selector:
                nodes = soup.select(selector)
                # 先应用 skip 过滤
                if skip_idx is not None and nodes:
                    if skip_idx >= 0:
                        if skip_idx < len(nodes):
                            nodes = nodes[:skip_idx] + nodes[skip_idx + 1:]
                    else:
                        abs_idx = len(nodes) + skip_idx
                        if 0 <= abs_idx < len(nodes):
                            nodes = nodes[:abs_idx] + nodes[abs_idx + 1:]
                # 再应用 eq 选择
                if eq_idx >= 0:
                    elem = nodes[eq_idx] if eq_idx < len(nodes) else None
                else:
                    elem = nodes[0] if nodes else None
            elif attr_name:
                # 无选择器 → 查找第一个拥有该属性的元素（跳过 lxml 的 html/body 包装）
                elem = soup.find(attrs={attr_name: True})
            else:
                # 无选择器无属性 → 使用第一个有意义的元素
                elem = soup.find() if soup.find() else None
                if elem and elem.name in ("html", "body"):
                    elem = elem.find() if elem else None

            if elem:
                if attr_name:
                    result_value = elem.get(attr_name, "") or ""
                else:
                    result_value = elem.get_text(strip=True)
        else:
            result_value = body

        if not result_value:
            return ""

        # 执行 JS 代码
        return self._execute_js_on_result(js_code, result_value)

    @staticmethod
    def _execute_js_on_result(js_code: str, result: str) -> str:
        """
        执行简化版 JS 代码，操作 `result` 变量。

        支持的模式：
        - result.match(/pattern/)[group]      → 正则匹配
        - result.match(/pattern/flags)[group]  → 带标志位的正则匹配
        - 'prefix' + result + 'suffix'        → 字符串拼接
        - 'prefix' + result                   → 前缀拼接
        - result + 'suffix'                   → 后缀拼接
        - result=book.origin+result;result;   → 前置 host（等价于 URL 补全）
        - result                               → 原样返回
        - 'literal'                            → 字面量返回
        """
        js_code = js_code.strip()

        # 模式0: result=book.origin+result;result;  → 返回 result（URL 补全由上层处理）
        if "book.origin" in js_code:
            return result

        # 模式1: result.match(/pattern/flags)[group]
        # 使用非贪婪 (.+?) 确保不吞掉闭合 / 分隔符
        m = re.match(r'result\.match\(/(.+?)/([gimuy]*)\)(?:\[(\d+)\])?', js_code)
        if m:
            pattern_str = m.group(1)
            flags_str = m.group(2) or ""
            group_idx = int(m.group(3)) if m.group(3) else 0

            py_flags = 0
            if "i" in flags_str:
                py_flags |= re.IGNORECASE
            if "m" in flags_str:
                py_flags |= re.MULTILINE
            if "s" in flags_str:
                py_flags |= re.DOTALL

            try:
                match = re.search(pattern_str, result, py_flags)
                if match:
                    if group_idx == 0:
                        return match.group(0)
                    if group_idx <= len(match.groups()):
                        return match.group(group_idx) or ""
            except re.error as e:
                logger.debug(f"[JS管道] 正则失败: {pattern_str} → {e}")
            return ""

        # 模式2: 'prefix' + result + 'suffix'
        m = re.match(r"'([^']*)'\s*\+\s*result\s*\+\s*'([^']*)'", js_code)
        if m:
            return m.group(1) + result + m.group(2)

        # 模式3: 'prefix' + result
        m = re.match(r"'([^']*)'\s*\+\s*result\b", js_code)
        if m:
            return m.group(1) + result

        # 模式4: result + 'suffix'
        m = re.match(r"result\s*\+\s*'([^']*)'", js_code)
        if m:
            return result + m.group(1)

        # 模式5: result 原样返回
        if js_code == "result":
            return result

        # 模式6: 字符串字面量
        m = re.match(r"^'([^']*)'$", js_code)
        if m:
            return m.group(1)

        logger.debug(f"[JS管道] 无法解析 JS 代码: {js_code[:80]}")
        return ""

    def get_string_list(self, rule: str, body: str) -> List[str]:
        """规则 → 字符串列表"""
        results = self.get_elements(rule, body)
        return [str(r) for r in results if r]

    # ── 列表元素解析 ──

    def parse_list_items(
        self,
        list_rule: str,
        body: str,
        field_rules: Dict[str, str],
        host: str = "",
    ) -> List[Dict[str, str]]:
        """
        解析列表：先用 list_rule 提取元素，再用 field_rules 从每个元素中提取字段。

        Args:
            list_rule: 列表元素选择器（如 "@css:.book-item"）
            body: HTML/JSON 文本
            field_rules: 字段名 → 提取规则的映射
            host: 用于补全相对 URL 的域名

        Returns:
            [{"field1": "value1", "field2": "value2", ...}, ...]
        """
        elements = self.get_elements(list_rule, body)
        if not elements:
            return []

        results = []
        for elem in elements:
            item: Dict[str, str] = {}
            for field_name, field_rule in field_rules.items():
                if not field_rule:
                    item[field_name] = ""
                    continue
                value = self.get_string(field_rule, elem)
                # 对 URL 字段补全相对路径
                if field_name in ("url", "cover", "book_url", "chapter_url") and value:
                    if not value.startswith(("http://", "https://", "//")) and host:
                        value = urljoin(host, value)
                    elif value.startswith("//"):
                        value = "https:" + value
                item[field_name] = value
            results.append(item)

        return results

    # ── 智能正则替换 ──

    def _apply_replace(self, text: str, replace_spec: str) -> str:
        """应用 replaceSmart 替换。格式: regex##replacement 或 regex（删除匹配）"""
        if not replace_spec or not text:
            return text

        parts = replace_spec.split("##", 1)
        pattern = parts[0].strip()
        replacement = parts[1] if len(parts) > 1 else ""

        if not pattern:
            return text

        try:
            return re.sub(pattern, replacement, text)
        except re.error as e:
            logger.debug(f"[Replace] 正则失败: {pattern} → {e}")
            return text

    # ── 模板变量解析 ──

    def _resolve_template(self, template: str, body: str) -> str:
        """解析 {{rule}} 模板表达式"""
        pattern = re.compile(r"\{\{([\s\S]*?)\}\}")

        def replacer(m):
            sub_rule = m.group(1).strip()
            return self.get_string(sub_rule, body)

        return pattern.sub(replacer, template)

    # ── URL 变量替换 ──

    def parse_url(self, url_template: str, variables: Dict[str, str]) -> str:
        """
        替换 URL 模板中的变量。支持 $keyword, $page, $host, $result 等。

        所有含中文的关键词变量都会被 URL 编码，避免乱码。
        """
        from urllib.parse import quote

        result = url_template

        # 先处理 {{key}} / {{keyword}} / {{page}} — Legado 格式
        keyword_raw = variables.get("keyword", "")
        keyword_encoded = quote(keyword_raw, safe="")
        result = result.replace("{{key}}", keyword_encoded)
        result = result.replace("{{keyword}}", keyword_encoded)
        result = result.replace("{{page}}", variables.get("page", "1"))

        # 再处理 $keyword / $page / $host — 旧格式
        # $keyword 也要 URL 编码，否则中文会直接进入 URL 导致乱码
        for key, value in variables.items():
            if key == "keyword":
                result = result.replace(f"${key}", keyword_encoded)
            else:
                result = result.replace(f"${key}", value)

        return result

    # ── 工具方法 ──

    @staticmethod
    def _smart_split(text: str, separator: str) -> List[str]:
        """按分隔符拆分，但跳过括号/引号内的分隔符。支持 \\ 转义。"""
        parts: List[str] = []
        current: List[str] = []
        i = 0
        depth_paren = 0
        depth_bracket = 0
        in_quote: Optional[str] = None
        sep_len = len(separator)

        while i < len(text):
            ch = text[i]

            # 转义字符
            if ch == "\\" and i + 1 < len(text):
                current.append(ch)
                current.append(text[i + 1])
                i += 2
                continue

            # 引号状态
            if in_quote:
                current.append(ch)
                if ch == in_quote:
                    in_quote = None
                i += 1
                continue

            if ch in ('"', "'"):
                in_quote = ch
                current.append(ch)
                i += 1
                continue

            # 括号深度
            if ch == "(":
                depth_paren += 1
            elif ch == ")" and depth_paren > 0:
                depth_paren -= 1
            elif ch == "[":
                depth_bracket += 1
            elif ch == "]" and depth_bracket > 0:
                depth_bracket -= 1

            # 分隔符检测（仅在括号/引号外层）
            if (
                depth_paren == 0
                and depth_bracket == 0
                and text[i : i + sep_len] == separator
            ):
                parts.append("".join(current))
                current = []
                i += sep_len
                continue

            current.append(ch)
            i += 1

        if current:
            parts.append("".join(current))

        return parts

    @staticmethod
    def apply_content_replace(text: str, replace_rules: str) -> str:
        """
        应用正文替换规则（每行一条: regex##replacement）。

        Args:
            text: 原始正文
            replace_rules: 多行替换规则

        Returns:
            替换后的正文
        """
        if not replace_rules or not text:
            return text
        for line in replace_rules.strip().split("\n"):
            line = line.strip()
            if not line:
                continue
            parts = line.split("##", 1)
            pattern = parts[0].strip()
            replacement = parts[1] if len(parts) > 1 else ""
            if pattern:
                try:
                    text = re.sub(pattern, replacement, text)
                except re.error:
                    continue
        return text
