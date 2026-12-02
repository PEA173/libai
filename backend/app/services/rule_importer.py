"""
rule_importer.py - 小说书源导入系统

支持三种导入格式：
1. 原生 JSON 格式 —— NovelRule 直接序列化
2. Legado 格式 —— 阅读 APP 书源 JSON（自动转换为 NovelRule）
3. ESO 压缩格式 —— eso://author:name@base64(gzip(json))

存储：
- 规则持久化到 data/novel_rules.json
- 每条规则通过 Pydantic 强校验后存储
"""

import json
import gzip
import base64
import os
import re
import uuid
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from .novel_rule import NovelRule, NovelRuleImportResult

logger = logging.getLogger(__name__)

# 规则存储路径
_RULES_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "data",
    "novel_rules.json",
)


# ═══════════════════════════════════════════════════════════════════════════════
# 规则持久化管理
# ═══════════════════════════════════════════════════════════════════════════════

class RuleStore:
    """
    书源规则持久化存储。

    使用 JSON 文件存储，支持 CRUD 操作。
    所有写入均通过 Pydantic 校验。
    """

    def __init__(self, filepath: str = _RULES_FILE):
        self._filepath = filepath
        self._rules: Dict[str, NovelRule] = {}
        self._load()

    def _load(self):
        """从文件加载所有规则"""
        if not os.path.exists(self._filepath):
            self._rules = {}
            return
        try:
            with open(self._filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                data = []
            for item in data:
                try:
                    rule = NovelRule(**item) if isinstance(item, dict) else None
                    if rule and rule.id:
                        self._rules[rule.id] = rule
                except (ValidationError, Exception) as e:
                    logger.warning(f"[RuleStore] 跳过无效规则: {e}")
            logger.info(f"[RuleStore] 加载 {len(self._rules)} 条书源规则")
        except Exception as e:
            logger.error(f"[RuleStore] 加载规则文件失败: {e}")
            self._rules = {}

    def _save(self):
        """持久化到文件"""
        os.makedirs(os.path.dirname(self._filepath), exist_ok=True)
        data = [rule.model_dump() for rule in self._rules.values()]
        with open(self._filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def add(self, rule: NovelRule) -> str:
        """
        添加规则，自动按 host 去重。

        如果已存在相同 host 的规则，则更新已有规则（保留旧 ID），不重复添加。
        返回 rule_id。
        """
        if not rule.id:
            rule.id = str(uuid.uuid4())[:12]

        # 去重：检查是否已有相同 host + 相同 name 的规则（精确匹配才覆盖）
        if rule.host and rule.name:
            normalized_host = self._normalize_host(rule.host)
            for existing_id, existing_rule in list(self._rules.items()):
                if (self._normalize_host(existing_rule.host) == normalized_host
                        and existing_rule.name == rule.name):
                    # 同 host 且同名 → 更新已有规则（保留旧 ID）
                    logger.info(
                        f"[RuleStore] 去重: '{rule.name}' (host={rule.host}) "
                        f"与已有规则同名同站点，执行更新"
                    )
                    rule.id = existing_id
                    rule.create_time = existing_rule.create_time or datetime.now().isoformat()
                    rule.update_time = datetime.now().isoformat()
                    self._rules[existing_id] = rule
                    self._save()
                    return existing_id

        if not rule.create_time:
            rule.create_time = datetime.now().isoformat()
        rule.update_time = datetime.now().isoformat()
        self._rules[rule.id] = rule
        self._save()
        return rule.id

    def add_batch(self, rules: list) -> list:
        """
        批量添加规则，只保存一次文件（高性能）。

        自动按 host+name 去重，返回 rule_id 列表。
        """
        rule_ids = []
        now = datetime.now().isoformat()
        for rule in rules:
            if not rule.id:
                rule.id = str(uuid.uuid4())[:12]

            # 去重：检查是否已有相同 host + 相同 name 的规则
            if rule.host and rule.name:
                normalized_host = self._normalize_host(rule.host)
                found = False
                for existing_id, existing_rule in list(self._rules.items()):
                    if (self._normalize_host(existing_rule.host) == normalized_host
                            and existing_rule.name == rule.name):
                        rule.id = existing_id
                        rule.create_time = existing_rule.create_time or now
                        rule.update_time = now
                        self._rules[existing_id] = rule
                        rule_ids.append(existing_id)
                        found = True
                        break
                if found:
                    continue

            if not rule.create_time:
                rule.create_time = now
            rule.update_time = now
            self._rules[rule.id] = rule
            rule_ids.append(rule.id)

        self._save()  # 只保存一次
        return rule_ids

    @staticmethod
    def _normalize_host(host: str) -> str:
        """标准化 host：去协议、去 www、去尾部斜杠、转小写"""
        if not host:
            return ""
        h = host.strip().lower()
        h = h.rstrip("/")
        for prefix in ("https://", "http://"):
            if h.startswith(prefix):
                h = h[len(prefix):]
                break
        if h.startswith("www."):
            h = h[4:]
        return h

    def update(self, rule_id: str, rule: NovelRule) -> bool:
        """更新规则"""
        if rule_id not in self._rules:
            return False
        rule.id = rule_id
        rule.update_time = datetime.now().isoformat()
        self._rules[rule_id] = rule
        self._save()
        return True

    def delete(self, rule_id: str) -> bool:
        """删除规则"""
        if rule_id in self._rules:
            del self._rules[rule_id]
            self._save()
            return True
        return False

    def get(self, rule_id: str) -> Optional[NovelRule]:
        """获取单条规则"""
        return self._rules.get(rule_id)

    def list_all(self, group: str = "", enabled_only: bool = False) -> List[NovelRule]:
        """列出所有规则"""
        rules = list(self._rules.values())
        if group:
            rules = [r for r in rules if r.group == group]
        if enabled_only:
            rules = [r for r in rules if r.enabled]
        rules.sort(key=lambda r: r.sort_order)
        return rules

    def find_by_host(self, host: str) -> Optional[NovelRule]:
        """根据 URL 匹配书源（按 host 前缀匹配）"""
        for rule in self._rules.values():
            if not rule.enabled or not rule.host:
                continue
            if host.startswith(rule.host) or rule.host in host:
                return rule
        return None

    def get_groups(self) -> List[str]:
        """获取所有分组名"""
        groups = set()
        for rule in self._rules.values():
            groups.add(rule.group)
        return sorted(groups)

    def count(self) -> int:
        return len(self._rules)


# ═══════════════════════════════════════════════════════════════════════════════
# 格式导入器
# ═══════════════════════════════════════════════════════════════════════════════

def import_from_text(text: str) -> NovelRuleImportResult:
    """
    统一导入入口 —— 自动检测格式并导入。

    支持：
    - 原生 JSON（单条或数组）
    - Legado JSON（单条或数组）
    - ESO 压缩字符串
    - URL（远程获取）
    """
    result = NovelRuleImportResult(success=False)

    if not text or not text.strip():
        result.errors.append("导入内容为空")
        return result

    text = text.strip()

    # 0. V26.5: API 密钥格式（单把或多把，每行/逗号分隔一个 32+ 位十六进制）
    # 多把 key 以逗号合并写入 API 书源（下载管线支持多 key 轮换，叠加每日限额）
    _key_re = re.compile(r"^[a-fA-F0-9]{32,}$")
    key_lines = [ln.strip() for ln in text.splitlines() if ln.strip() and _key_re.match(ln.strip())]
    if key_lines:
        return _import_api_keys(key_lines)

    # 1. ESO 压缩格式
    if text.startswith("eso://"):
        return _import_eso(text)

    # 2. URL 远程导入
    if text.startswith(("http://", "https://")):
        return _import_from_url(text)

    # 3. JSON 格式
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # 可能是多行 JSON（每行一条）
        return _import_jsonl(text)

    # 4. 判断是数组还是单条
    if isinstance(data, list):
        return _import_json_array(data)
    elif isinstance(data, dict):
        return _import_single_dict(data)
    else:
        result.errors.append(f"不支持的数据类型: {type(data).__name__}")
        return result


def _import_single_dict(data: dict) -> NovelRuleImportResult:
    """导入单条 JSON 字典（自动检测原生/Legado 格式）"""
    result = NovelRuleImportResult(success=False, total=1)

    # 检测是否为 Legado 格式
    if _is_legado_format(data):
        rule = convert_legado_to_novel_rule(data)
    else:
        # 原生格式
        try:
            rule = NovelRule(**data)
        except ValidationError as e:
            result.errors.append(f"Pydantic 校验失败: {e}")
            return result

    if not rule.id:
        rule.id = str(uuid.uuid4())[:12]

    # 存储
    store = RuleStore()
    try:
        rule_id = store.add(rule)
        result.success = True
        result.imported = 1
        result.rule_ids = [rule_id]
    except Exception as e:
        result.errors.append(f"存储失败: {e}")

    return result


def _import_json_array(data: list) -> NovelRuleImportResult:
    """导入 JSON 数组"""
    result = NovelRuleImportResult(success=True, total=len(data))
    store = RuleStore()

    for i, item in enumerate(data):
        try:
            if isinstance(item, str) and item.startswith("eso://"):
                # ESO 字符串
                rule = _decode_eso(item)
                if rule:
                    rule_id = store.add(rule)
                    result.imported += 1
                    result.rule_ids.append(rule_id)
                else:
                    result.failed += 1
                    result.errors.append(f"第 {i + 1} 条: ESO 解码失败")
            elif isinstance(item, dict):
                if _is_legado_format(item):
                    rule = convert_legado_to_novel_rule(item)
                else:
                    rule = NovelRule(**item)
                if not rule.id:
                    rule.id = str(uuid.uuid4())[:12]
                rule_id = store.add(rule)
                result.imported += 1
                result.rule_ids.append(rule_id)
            else:
                result.failed += 1
                result.errors.append(f"第 {i + 1} 条: 不支持的数据类型")
        except (ValidationError, Exception) as e:
            result.failed += 1
            result.errors.append(f"第 {i + 1} 条: {str(e)[:100]}")

    result.success = result.imported > 0
    return result


def _import_eso(text: str) -> NovelRuleImportResult:
    """导入 ESO 压缩格式"""
    result = NovelRuleImportResult(success=False, total=1)

    rule = _decode_eso(text)
    if not rule:
        result.errors.append("ESO 解码失败")
        return result

    store = RuleStore()
    try:
        rule_id = store.add(rule)
        result.success = True
        result.imported = 1
        result.rule_ids = [rule_id]
    except Exception as e:
        result.errors.append(f"存储失败: {e}")

    return result


def _import_from_url(url: str) -> NovelRuleImportResult:
    """从远程 URL 导入（V26.8.3: 书页网址自动识别为站点书源）"""
    from app.services.book_page_importer import is_book_page_url, import_book_page_as_source
    if is_book_page_url(url):
        bp = import_book_page_as_source(url)
        result = NovelRuleImportResult(success=bool(bp.get("success")), total=1 if bp.get("success") else 0)
        # site_added=True（新站点）计为导入 1 个；already_supported 导入 0 个但 success=True
        result.imported = 1 if (bp.get("success") and bp.get("site_added")) else 0
        if not bp.get("success"):
            result.errors = [bp.get("message", "书页导入失败")]
        return result
    import httpx
    result = NovelRuleImportResult(success=False, total=0)

    try:
        resp = httpx.get(url, timeout=15.0, follow_redirects=True)
        resp.raise_for_status()
        text = resp.text
    except Exception as e:
        result.errors.append(f"远程获取失败: {e}")
        return result

    return import_from_text(text)


def _import_jsonl(text: str) -> NovelRuleImportResult:
    """导入 JSONL 格式（每行一条 JSON）"""
    result = NovelRuleImportResult(success=True, total=0)
    store = RuleStore()

    for line_no, line in enumerate(text.strip().split("\n"), 1):
        line = line.strip()
        if not line:
            continue
        result.total += 1
        try:
            data = json.loads(line)
            if isinstance(data, dict):
                if _is_legado_format(data):
                    rule = convert_legado_to_novel_rule(data)
                else:
                    rule = NovelRule(**data)
                if not rule.id:
                    rule.id = str(uuid.uuid4())[:12]
                rule_id = store.add(rule)
                result.imported += 1
                result.rule_ids.append(rule_id)
            else:
                result.failed += 1
                result.errors.append(f"第 {line_no} 行: 非字典类型")
        except (json.JSONDecodeError, ValidationError, Exception) as e:
            result.failed += 1
            result.errors.append(f"第 {line_no} 行: {str(e)[:100]}")

    result.success = result.imported > 0
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# ESO 压缩格式
# ═══════════════════════════════════════════════════════════════════════════════

def _decode_eso(text: str) -> Optional[NovelRule]:
    """
    解码 ESO 压缩格式。

    格式: eso://author:name@base64(gzip(json))
    """
    try:
        if not text.startswith("eso://"):
            return None

        payload = text[6:]  # 去掉 "eso://"
        last_at = payload.rfind("@")
        if last_at < 0:
            logger.warning("[ESO] 缺少 @ 分隔符")
            return None

        b64_data = payload[last_at + 1:]

        # Base64 解码
        raw_bytes = base64.b64decode(b64_data)

        # Gzip 解压
        json_str = gzip.decompress(raw_bytes).decode("utf-8")

        # JSON 解析
        data = json.loads(json_str)

        # 判断格式
        if _is_legado_format(data):
            rule = convert_legado_to_novel_rule(data)
        else:
            rule = NovelRule(**data)

        if not rule.id:
            rule.id = str(uuid.uuid4())[:12]

        return rule

    except Exception as e:
        logger.error(f"[ESO] 解码失败: {e}")
        return None


def encode_eso(rule: NovelRule) -> str:
    """
    编码为 ESO 压缩格式。

    返回: eso://author:name@base64(gzip(json))
    """
    data = rule.model_dump()
    json_str = json.dumps(data, ensure_ascii=False)
    raw_bytes = gzip.compress(json_str.encode("utf-8"))
    b64_data = base64.b64encode(raw_bytes).decode("ascii")
    author = rule.author or "unknown"
    name = rule.name or "unnamed"
    return f"eso://{author}:{name}@{b64_data}"


# ═══════════════════════════════════════════════════════════════════════════════
# Legado 格式转换
# ═══════════════════════════════════════════════════════════════════════════════

def _is_legado_format(data: dict) -> bool:
    """
    检测是否为 Legado 格式书源。

    Legado 特征字段：bookSourceUrl, ruleSearch, ruleToc, ruleContent
    """
    legado_keys = {"bookSourceUrl", "ruleSearch", "ruleToc", "ruleContent", "bookSourceName"}
    return bool(legado_keys & set(data.keys()))


def convert_legado_to_novel_rule(legado: dict) -> NovelRule:
    """
    将 Legado 书源格式转换为 NovelRule。

    Legado 格式字段映射：
    - bookSourceUrl → host
    - bookSourceName → name
    - searchUrl → search_url
    - ruleSearch.bookList → search_list
    - ruleSearch.name → search_name
    - ruleSearch.author → search_author
    - ruleBookInfo.name → book_name
    - ruleBookInfo.author → book_author
    - ruleBookInfo.tocUrl → toc_url
    - ruleToc.chapterList → toc_list
    - ruleToc.chapterName → toc_name
    - ruleToc.chapterUrl → toc_chapter_url
    - ruleContent.content → content_items
    """
    rule_search = legado.get("ruleSearch") or legado.get("searchRule") or {}
    rule_book_info = legado.get("ruleBookInfo") or legado.get("bookInfoRule") or {}
    rule_toc = legado.get("ruleToc") or legado.get("tocRule") or {}
    rule_content = legado.get("ruleContent") or legado.get("contentRule") or {}

    # 处理请求头
    headers_raw = legado.get("headers", {})
    if isinstance(headers_raw, str):
        try:
            headers_raw = json.loads(headers_raw)
        except (json.JSONDecodeError, TypeError):
            headers_raw = {}
    user_agent = ""
    if isinstance(headers_raw, dict):
        for key in ("User-Agent", "user-agent"):
            if key in headers_raw:
                user_agent = headers_raw.pop(key)
                break

    # 转换 Legado 规则语法为原生语法
    # Legado 的 @@ 前缀 = @css:
    # Legado 的 @XPath: 前缀 = @xpath:
    # Legado 的 @Json: 前缀 = @json:
    # Legado 的 @js: 前缀 = @js:（相同）
    def _convert_rule(rule_str: str) -> str:
        if not rule_str or not isinstance(rule_str, str):
            return ""
        s = rule_str.strip()
        # @@ → @css:
        if s.startswith("@@"):
            s = "@css:" + s[2:]
        # @XPath: → @xpath:
        elif s.lower().startswith("@xpath:"):
            s = "@xpath:" + s[7:]
        # @Json: → @json:
        elif s.lower().startswith("@json:"):
            s = "@json:" + s[6:]
        return s

    def _convert_nested_rules(obj: dict) -> dict:
        """递归转换字典中所有字符串值为原生规则语法"""
        result = {}
        for k, v in obj.items():
            if isinstance(v, str):
                result[k] = _convert_rule(v)
            else:
                result[k] = v
        return result

    rule_search = _convert_nested_rules(rule_search)
    rule_book_info = _convert_nested_rules(rule_book_info)
    rule_toc = _convert_nested_rules(rule_toc)
    rule_content = _convert_nested_rules(rule_content)

    # 构建 NovelRule
    rule = NovelRule(
        id=legado.get("key", "") or str(uuid.uuid4())[:12],
        name=legado.get("bookSourceName", "") or legado.get("name", ""),
        host=legado.get("bookSourceUrl", "") or legado.get("url", ""),
        group=legado.get("bookSourceGroup", "") or "Legado导入",
        author=legado.get("bookSourceComment", ""),
        enabled=legado.get("enabled", True),
        user_agent=user_agent,
        headers=json.dumps(headers_raw, ensure_ascii=False) if headers_raw else "{}",
        encoding="",
        # 搜索
        enable_search=bool(legado.get("enabled", True)),
        search_url=legado.get("searchUrl", ""),
        search_list=rule_search.get("bookList", ""),
        search_name=rule_search.get("name", ""),
        search_author=rule_search.get("author", ""),
        search_cover=rule_search.get("coverUrl", ""),
        search_intro=rule_search.get("intro", ""),
        search_chapter=rule_search.get("lastChapter", ""),
        search_book_url=rule_search.get("bookUrl", ""),
        # 书籍信息
        book_name=rule_book_info.get("name", ""),
        book_author=rule_book_info.get("author", ""),
        book_cover=rule_book_info.get("coverUrl", ""),
        book_intro=rule_book_info.get("intro", ""),
        toc_url=rule_book_info.get("tocUrl", ""),
        # 目录
        toc_list=rule_toc.get("chapterList", ""),
        toc_name=rule_toc.get("chapterName", ""),
        toc_chapter_url=rule_toc.get("chapterUrl", ""),
        # 正文
        content_items=rule_content.get("content", ""),
        content_replace=rule_content.get("replaceRegex", ""),
        # 元数据
        create_time=datetime.now().isoformat(),
    )

    return rule


# ═══════════════════════════════════════════════════════════════════════════════
# 导出
# ═══════════════════════════════════════════════════════════════════════════════

def export_rules_as_json(rule_ids: Optional[List[str]] = None) -> str:
    """导出规则为 JSON 字符串"""
    store = RuleStore()
    if rule_ids:
        rules = [store.get(rid) for rid in rule_ids if store.get(rid)]
    else:
        rules = store.list_all()
    data = [r.model_dump() for r in rules if r]
    return json.dumps(data, ensure_ascii=False, indent=2)


def export_rules_as_eso(rule_ids: Optional[List[str]] = None) -> str:
    """导出规则为 ESO 压缩格式（每行一条）"""
    store = RuleStore()
    if rule_ids:
        rules = [store.get(rid) for rid in rule_ids if store.get(rid)]
    else:
        rules = store.list_all()
    lines = [encode_eso(r) for r in rules if r]
    return "\n".join(lines)


def export_as_legado(rule: NovelRule) -> dict:
    """将 NovelRule 导出为 Legado 格式"""
    return {
        "bookSourceType": 0,
        "bookSourceUrl": rule.host,
        "bookSourceName": rule.name,
        "bookSourceGroup": rule.group,
        "enabled": rule.enabled,
        "searchUrl": rule.search_url,
        "ruleSearch": {
            "bookList": rule.search_list,
            "name": rule.search_name,
            "author": rule.search_author,
            "coverUrl": rule.search_cover,
            "intro": rule.search_intro,
            "bookUrl": rule.search_book_url,
        },
        "ruleBookInfo": {
            "name": rule.book_name,
            "author": rule.book_author,
            "coverUrl": rule.book_cover,
            "intro": rule.book_intro,
            "tocUrl": rule.toc_url,
        },
        "ruleToc": {
            "chapterList": rule.toc_list,
            "chapterName": rule.toc_name,
            "chapterUrl": rule.toc_chapter_url,
        },
        "ruleContent": {
            "content": rule.content_items,
            "replaceRegex": rule.content_replace,
        },
        "headers": rule.headers,
        "key": rule.id,
    }


# ═══════════════════════════════════════════════════════════════════════════════
# 高性能：只解析不存储
# ═══════════════════════════════════════════════════════════════════════════════

def parse_rules_from_text(text: str) -> Tuple[List[NovelRule], List[str], int]:
    """
    只解析不存储 —— 将文本解析为 NovelRule 对象列表。

    用于导入前预检测：先解析所有书源，检测可用性后只存储可用的。
    避免了"先全部存储再删除不可用"的重复文件写入。

    返回: (rules, errors, total)
    """
    rules: List[NovelRule] = []
    errors: List[str] = []
    total = 0

    if not text or not text.strip():
        errors.append("导入内容为空")
        return rules, errors, total

    text = text.strip()

    # 1. ESO 压缩格式
    if text.startswith("eso://"):
        total = 1
        rule = _decode_eso(text)
        if rule:
            if not rule.id:
                rule.id = str(uuid.uuid4())[:12]
            rules.append(rule)
        else:
            errors.append("ESO 解码失败")
        return rules, errors, total

    # 1.5 API Key 格式（32+ 位十六进制 → 创建 API 书源）
    import re
    if re.match(r'^[a-fA-F0-9]{32,}$', text):
        total = 1
        rule = _create_api_book_source(text)
        if rule:
            rules.append(rule)
        else:
            errors.append("API Key 书源创建失败")
        return rules, errors, total

    # 2. URL 远程导入
    if text.startswith(("http://", "https://")):
        import httpx
        try:
            resp = httpx.get(url=text, timeout=15.0, follow_redirects=True)
            resp.raise_for_status()
            text = resp.text
        except Exception as e:
            errors.append(f"远程获取失败: {e}")
            return rules, errors, total

    # 3. JSON 格式
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # 多行 JSONL
        for line_no, line in enumerate(text.strip().split("\n"), 1):
            line = line.strip()
            if not line:
                continue
            total += 1
            try:
                line_data = json.loads(line)
                if isinstance(line_data, dict):
                    if _is_legado_format(line_data):
                        rule = convert_legado_to_novel_rule(line_data)
                    else:
                        rule = NovelRule(**line_data)
                    if not rule.id:
                        rule.id = str(uuid.uuid4())[:12]
                    rules.append(rule)
                else:
                    errors.append(f"第 {line_no} 行: 非字典类型")
            except (json.JSONDecodeError, ValidationError, Exception) as e:
                errors.append(f"第 {line_no} 行: {str(e)[:100]}")
        return rules, errors, total

    # 4. 数组或单条
    if isinstance(data, list):
        total = len(data)
        for i, item in enumerate(data):
            rule, err = _parse_single_item(item, i)
            if rule:
                rules.append(rule)
            if err:
                errors.append(err)
    elif isinstance(data, dict):
        total = 1
        rule, err = _parse_single_item(data, 0)
        if rule:
            rules.append(rule)
        if err:
            errors.append(err)
    else:
        errors.append(f"不支持的数据类型: {type(data).__name__}")

    return rules, errors, total


def _parse_single_item(item, index: int) -> Tuple[Optional[NovelRule], Optional[str]]:
    """解析单个条目为 NovelRule（不存储）"""
    if isinstance(item, str) and item.startswith("eso://"):
        rule = _decode_eso(item)
        if rule:
            if not rule.id:
                rule.id = str(uuid.uuid4())[:12]
            return (rule, None)
        return (None, f"第 {index + 1} 条: ESO 解码失败")
    elif isinstance(item, dict):
        try:
            if _is_legado_format(item):
                rule = convert_legado_to_novel_rule(item)
            else:
                rule = NovelRule(**item)
            if not rule.id:
                rule.id = str(uuid.uuid4())[:12]
            return (rule, None)
        except (ValidationError, Exception) as e:
            return (None, f"第 {index + 1} 条: {str(e)[:100]}")
    else:
        return (None, f"第 {index + 1} 条: 不支持的数据类型")


def _import_api_keys(keys: list) -> NovelRuleImportResult:
    """V26.5: 导入 API 密钥（支持多把，逗号/换行分隔）。

    - 已有 API 类型书源：新 key 去重后**追加**进该规则的 key 池（下载管线多 key 轮换，
      不同账号每日限额叠加）
    - 无 API 书源：创建「Rain API V3」书源（host 强制 https，避开 301）
    """
    result = NovelRuleImportResult(success=False, total=len(keys))
    seen: set = set()
    uniq: list = []
    for k in keys:
        k = k.strip()
        if k and k not in seen:
            seen.add(k)
            uniq.append(k)
    if not uniq:
        result.errors.append("未解析到有效密钥")
        return result
    joined = ",".join(uniq)

    store = RuleStore()
    api_rules = [r for r in store.list_all() if r.source_type == "api"]
    target = next(
        (r for r in api_rules if "rain" in (r.host or "").lower()),
        api_rules[0] if api_rules else None,
    )
    now = datetime.now().isoformat()

    if target is not None:
        existing = [
            k.strip()
            for k in re.split(r"[,;\n\r]+", target.api_key or "")
            if k.strip()
        ]
        merged = existing + [k for k in uniq if k not in existing]
        target.api_key = ",".join(merged)
        target.enabled = True
        if (target.host or "").startswith("http://"):
            target.host = target.host.replace("http://", "https://", 1)
        target.update_time = now
        store.update(target.id, target)
        result.success = True
        result.imported = len(uniq)
        result.rule_ids = [target.id]
        logger.info(
            f"[RuleImporter] API 密钥并入 {target.name}: 现有 {len(existing)} + 新增 {len(uniq)} = {len(merged)} 把"
        )
        return result

    rule = _create_api_book_source(joined)
    rule.host = "https://v3.rain.ink/api/content.php"  # 强制 https（http 会 301）
    rule_id = store.add(rule)
    result.success = True
    result.imported = len(uniq)
    result.rule_ids = [rule_id]
    return result


def _create_api_book_source(api_key: str) -> Optional[NovelRule]:
    """
    从 API Key 创建 API 类型书源。

    API 书源是一种特殊书源，通过第三方解密网关获取小说章节明文。
    与规则书源不同，API 书源不需要搜索规则和 CSS 选择器，
    而是通过 item_id 直接调用网关 API 获取已解密内容。

    导入后作为普通书源存储在 novel_rules.json 中，走书源通道下载。
    """
    now = datetime.now().isoformat()
    # 网关地址（V26.5: 强制 https——http 会 301 且多一次往返）
    api_url = "https://v3.rain.ink/api/content.php"

    rule = NovelRule(
        id=str(uuid.uuid4())[:12],
        name=f"Rain API 书源",
        host=api_url,
        group="API 书源",
        enabled=True,
        source_type="api",
        api_key=api_key.strip(),
        # API 书源不需要搜索/目录/正文规则，留空即可
        enable_search=False,
        search_url="",
        create_time=now,
        update_time=now,
        last_check_time=now,
        check_status="ok",
    )
    logger.info(f"[RuleImporter] 创建 API 书源: key={api_key[:8]}***, id={rule.id}")
    return rule
