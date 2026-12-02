"""
Python 版 Legado 书源规则解析引擎

兼容 Legado 格式书源的全部规则类型：
- XPath（//div[@class="title"]/text()）
- CSS 选择器（div.title::text）
- JSONPath（$.data.list[*].title）
- JavaScript 脚本（@js:result.replace(...)）
- 正则替换（##regex##replacement）
- 多规则分隔（&&  /  ||）

技术选型：
- parsel: XPath + CSS（Scrapy 核心库，对标 Jsoup）
- jsonpath-ng: JSONPath（对标 Jayway JsonPath）
- quickjs: JavaScript 沙箱执行（对标 Rhino/Nashorn）
- re: 正则替换（内置）
"""

import re
import json
import logging
from typing import Any, List, Union, Optional

from parsel import Selector
from jsonpath_ng import parse as jsonpath_parse

logger = logging.getLogger(__name__)

# QuickJS 延迟导入（避免启动开销）
_quickjs_ctx = None


def _get_quickjs():
    global _quickjs_ctx
    if _quickjs_ctx is None:
        try:
            import quickjs
            _quickjs_ctx = quickjs
        except ImportError:
            logger.warning("[LegadoParser] quickjs 未安装，JS 规则将降级为跳过")
    return _quickjs_ctx


class LegadoRuleParser:
    """
    Legado 书源规则统一解析器。

    用法:
        parser = LegadoRuleParser(html_text)
        titles = parser.parse_rule('div.title::text')

        parser = LegadoRuleParser(json_text, is_json=True)
        names = parser.parse_rule('$.data.list[*].book_name')
    """

    def __init__(self, raw_data: str, is_json: bool = False):
        self.is_json = is_json
        self.raw_data = raw_data
        self._selector: Optional[Selector] = None
        self._json_data: Any = None

        if is_json:
            try:
                self._json_data = json.loads(raw_data)
            except (json.JSONDecodeError, TypeError):
                self._json_data = None
        else:
            self._selector = Selector(text=raw_data)

    @property
    def selector(self) -> Optional[Selector]:
        if self._selector is None and not self.is_json:
            self._selector = Selector(text=self.raw_data)
        return self._selector

    def parse_rule(self, rule: str, context_node: Any = None) -> Union[str, List[str]]:
        """
        统一解析入口，兼容 Legado 全部规则格式。

        支持:
        - XPath: '//div[@class="title"]/text()'
        - CSS: 'div.title::text'
        - JSONPath: '$.data.title'
        - JS: '@js:result.replace("a", "b")' 或 '<js>...</js>'
        - 正则替换: '##regex##replacement'
        - 多规则 AND: 'rule1 && rule2'（结果合并）
        - 多规则 OR: 'rule1 || rule2'（第一个有结果的返回）
        - 取第N个: 'rule1 %% N'
        - 替换: 'rule1 ## regex ## replacement'

        Returns:
            单值规则返回 str，多值规则返回 List[str]
        """
        if not rule or not rule.strip():
            return ""

        rule = rule.strip()

        # 1. 多规则 OR（||）：返回第一个有结果的
        if "||" in rule:
            parts = rule.split("||")
            for part in parts:
                result = self.parse_rule(part.strip(), context_node)
                if result and (isinstance(result, str) and result.strip()) or (isinstance(result, list) and len(result) > 0):
                    return result
            return ""

        # 2. 多规则 AND（&&）：合并所有结果
        if " && " in rule:
            parts = rule.split(" && ")
            all_results = []
            for part in parts:
                result = self.parse_rule(part.strip(), context_node)
                if isinstance(result, list):
                    all_results.extend(result)
                elif result:
                    all_results.append(result)
            return all_results

        # 3. 取第N个（%% N）
        index_match = re.search(r'^(.+?)\s*%%\s*(\d+)$', rule)
        if index_match:
            sub_rule = index_match.group(1).strip()
            idx = int(index_match.group(2))
            result = self.parse_rule(sub_rule, context_node)
            if isinstance(result, list) and idx < len(result):
                return result[idx]
            return ""

        # 4. 正则替换（##regex##replacement）
        replace_match = re.search(r'^(.+?)\s*##(.+?)##(.*)$', rule)
        if replace_match:
            sub_rule = replace_match.group(1).strip()
            pattern = replace_match.group(2)
            replacement = replace_match.group(3)
            result = self.parse_rule(sub_rule, context_node)
            if isinstance(result, list):
                return [re.sub(pattern, replacement, r) for r in result]
            elif isinstance(result, str):
                return re.sub(pattern, replacement, result)
            return ""

        # 5. JavaScript 规则
        js_match = re.search(r'(?:@js:|<js>)(.+?)(?:</js>)?$', rule, re.DOTALL)
        if js_match:
            js_code = js_match.group(1).strip()
            return self._execute_js(js_code, context_node)

        # 6. JSONPath（JSON 模式或 $ 开头）
        if self.is_json or rule.startswith("$."):
            return self._parse_jsonpath(rule, context_node)

        # 7. XPath（// 开头或 xpath: 前缀）
        if rule.startswith("//") or rule.startswith("xpath:"):
            clean_rule = rule.replace("xpath:", "").strip()
            return self._parse_xpath(clean_rule, context_node)

        # 8. CSS 选择器（默认）
        return self._parse_css(rule, context_node)

    def parse_first(self, rule: str, context_node: Any = None) -> str:
        """解析规则并返回第一个结果（字符串）"""
        result = self.parse_rule(rule, context_node)
        if isinstance(result, list):
            return result[0] if result else ""
        return result or ""

    def parse_all(self, rule: str, context_node: Any = None) -> List[str]:
        """解析规则并返回所有结果（列表）"""
        result = self.parse_rule(rule, context_node)
        if isinstance(result, list):
            return result
        return [result] if result else []

    def parse_list(self, rule: str, context_node: Any = None) -> List[Any]:
        """解析列表规则，返回原始对象列表（用于 bookList 等）"""
        if self.is_json or (rule and rule.startswith("$.")):
            target = context_node if context_node is not None else self._json_data
            if target is None:
                return []
            try:
                expr = jsonpath_parse(rule)
                matches = expr.find(target)
                return [m.value for m in matches]
            except Exception:
                return []
        else:
            # HTML: 返回 Selector 列表
            sel = context_node if isinstance(context_node, Selector) else self.selector
            if sel is None:
                return []
            try:
                if rule.startswith("//") or rule.startswith("xpath:"):
                    return sel.xpath(rule.replace("xpath:", "").strip())
                else:
                    return sel.css(rule)
            except Exception:
                return []

    # ─── 内部方法 ───────────────────────────────────────────────────────────

    def _parse_xpath(self, rule: str, context_node: Any = None) -> List[str]:
        sel = context_node if isinstance(context_node, Selector) else self.selector
        if sel is None:
            return []
        try:
            return sel.xpath(rule).getall()
        except Exception as e:
            logger.debug(f"[LegadoParser] XPath 失败: {rule} → {e}")
            return []

    def _parse_css(self, rule: str, context_node: Any = None) -> List[str]:
        sel = context_node if isinstance(context_node, Selector) else self.selector
        if sel is None:
            return []
        try:
            return sel.css(rule).getall()
        except Exception as e:
            logger.debug(f"[LegadoParser] CSS 失败: {rule} → {e}")
            return []

    def _parse_jsonpath(self, rule: str, context_node: Any = None) -> List[str]:
        target = context_node if context_node is not None else self._json_data
        if target is None:
            return []
        try:
            expr = jsonpath_parse(rule)
            matches = expr.find(target)
            return [str(m.value) for m in matches]
        except Exception as e:
            logger.debug(f"[LegadoParser] JSONPath 失败: {rule} → {e}")
            return []

    def _execute_js(self, js_code: str, context: Any) -> str:
        qjs = _get_quickjs()
        if qjs is None:
            return ""
        try:
            ctx = qjs.Context()
            # 注入上下文变量
            context_str = context if isinstance(context, str) else json.dumps(context, ensure_ascii=False) if context else self.raw_data
            ctx.set("result", context_str)
            ctx.set("baseUrl", "")
            # 执行 JS
            result = ctx.eval(js_code)
            return str(result) if result is not None else ""
        except Exception as e:
            logger.debug(f"[LegadoParser] JS 执行失败: {e}")
            return ""


class LegadoBookSource:
    """
    Legado 书源配置解析器。

    将 Legado JSON 书源配置解析为结构化的搜索/目录/正文规则，
    并通过 LegadoRuleParser 执行实际解析。
    """

    def __init__(self, config: dict):
        self.config = config
        self.name = config.get("bookSourceName") or config.get("name", "")
        self.base_url = config.get("bookSourceUrl") or config.get("url", "")
        self.source_type = config.get("bookSourceType", "text")

        # 搜索规则
        self.search_url = config.get("searchUrl", "")
        rule_search = config.get("ruleSearch", {})
        self.search_book_list = rule_search.get("bookList", "")
        self.search_name = rule_search.get("name", "")
        self.search_author = rule_search.get("author", "")
        self.search_url_field = rule_search.get("bookUrl", "")
        self.search_cover = rule_search.get("coverUrl", "")
        self.search_intro = rule_search.get("intro", "")
        self.search_word_count = rule_search.get("wordCount", "")
        self.search_last_chapter = rule_search.get("lastChapter", "")

        # 目录规则
        rule_toc = config.get("ruleToc", {})
        self.toc_chapter_list = rule_toc.get("chapterList", "")
        self.toc_chapter_name = rule_toc.get("chapterName", "")
        self.toc_chapter_url = rule_toc.get("chapterUrl", "")

        # 正文规则
        rule_content = config.get("ruleContent", {})
        self.content_rule = rule_content.get("content", "")
        self.content_replace = rule_content.get("replaceRegex", "")

        # 请求头
        self.headers = config.get("headers", {})
        if isinstance(self.headers, str):
            try:
                self.headers = json.loads(self.headers)
            except (json.JSONDecodeError, TypeError):
                self.headers = {}

    def build_search_url(self, keyword: str, page: int = 1) -> str:
        """构建搜索 URL（替换 {{key}} 和 {{page}} 占位符）"""
        import urllib.parse
        url = self.search_url
        url = url.replace("{{key}}", urllib.parse.quote(keyword))
        url = url.replace("{{page}}", str(page))
        # 处理搜索页 URL 前缀
        if not url.startswith("http"):
            url = self.base_url.rstrip("/") + "/" + url.lstrip("/")
        return url

    def parse_search_results(self, response_text: str, is_json: bool = False) -> List[dict]:
        """解析搜索结果"""
        parser = LegadoRuleParser(response_text, is_json=is_json)
        book_items = parser.parse_list(self.search_book_list)

        results = []
        for item in book_items:
            name = parser.parse_first(self.search_name, item)
            author = parser.parse_first(self.search_author, item)
            book_url = parser.parse_first(self.search_url_field, item)
            cover = parser.parse_first(self.search_cover, item)
            intro = parser.parse_first(self.search_intro, item)

            if not name:
                continue

            # 补全相对 URL
            if book_url and not book_url.startswith("http"):
                book_url = self.base_url.rstrip("/") + book_url

            results.append({
                "source_name": self.name,
                "title": name,
                "author": author,
                "url": book_url,
                "cover": cover,
                "intro": intro,
            })

        return results

    def parse_toc(self, response_text: str, is_json: bool = False) -> List[dict]:
        """解析目录"""
        parser = LegadoRuleParser(response_text, is_json=is_json)
        chapter_items = parser.parse_list(self.toc_chapter_list)

        chapters = []
        for item in chapter_items:
            name = parser.parse_first(self.toc_chapter_name, item)
            url = parser.parse_first(self.toc_chapter_url, item)
            if not name:
                continue
            if url and not url.startswith("http"):
                url = self.base_url.rstrip("/") + url
            chapters.append({"title": name, "url": url})

        return chapters

    def parse_content(self, response_text: str, is_json: bool = False) -> str:
        """解析正文"""
        parser = LegadoRuleParser(response_text, is_json=is_json)
        content = parser.parse_first(self.content_rule)

        # 应用替换规则
        if self.content_replace and content:
            for replace_rule in self.content_replace.split("\n"):
                if "##" in replace_rule:
                    parts = replace_rule.split("##")
                    if len(parts) >= 2:
                        content = re.sub(parts[0], parts[1] if len(parts) > 1 else "", content)

        return content
