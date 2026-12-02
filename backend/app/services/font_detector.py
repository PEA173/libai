"""
PUA 字体变更检测与自动映射重建服务

核心机制：
1. 字体指纹检测：每次抓取时从榜单页面提取字体文件URL的hash，与上次记录对比
2. 映射健康度检查：统计解密后文本中未映射PUA字符的比例
3. 自动重建映射：检测到变更后，通过OCR识别新字体生成映射
4. 降级策略：OCR不可用时，通过明文API对比生成基础映射

防风控（V22.6）：
- 所有 fanqienovel.com 页面请求必须注入登录 Cookie（cookie_manager）；
  无 Cookie 时跳过并记录，绝不裸请求（裸请求既拿不到完整 SSR，又是风控触发器）。
- 重建对比法（rebuild_via_comparison）请求 16 个分类页 + 详情页，同样走 Cookie
  注入 + 随机间隔，避免固定频率连打。
"""
import asyncio
import hashlib
import json
import logging
import os
import random
import re
import time
from typing import Dict, Optional, Tuple
from datetime import datetime

import httpx

logger = logging.getLogger(__name__)

# PUA 字符范围
PUA_START = 0xE000
PUA_END = 0xF8FF

# V22.6: 小型 UA 池随机选择，避免固定 UA 指纹被识别
_UA_POOL = [
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36',
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
]


def _load_login_cookies() -> Dict[str, str]:
    """V22.6: 加载登录 Cookie。无 Cookie 返回空 dict（调用方应跳过，绝不裸请求）。"""
    try:
        from app.services.cookie_manager import cookie_manager as _cm
        return _cm.load_cookies() or {}
    except Exception:
        return {}


def _pick_ua() -> str:
    """V22.6: 随机选择一个 UA。"""
    return random.choice(_UA_POOL)


def _risk_aware_headers(cookies: Dict[str, str], accept: str = 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8') -> Dict[str, str]:
    """V22.6: 构造注入登录 Cookie + 随机 UA 的请求头。"""
    headers = {
        'User-Agent': _pick_ua(),
        'Accept': accept,
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        'Referer': 'https://fanqienovel.com/',
    }
    if cookies:
        headers['Cookie'] = '; '.join(f'{k}={v}' for k, v in cookies.items())
    return headers


class FontChangeDetector:
    """PUA 字体变更检测器"""

    # 字体指纹缓存文件
    FINGERPRINT_FILE = "font_fingerprint.json"

    def __init__(self):
        self._fingerprint_cache_path = self._get_cache_path()
        self._last_fingerprint = self._load_fingerprint()

    def _get_cache_path(self) -> str:
        """获取缓存文件路径"""
        cache_dir = os.path.normpath(
            os.path.join(os.path.dirname(__file__), '..', '..', 'data')
        )
        os.makedirs(cache_dir, exist_ok=True)
        return os.path.join(cache_dir, self.FINGERPRINT_FILE)

    def _load_fingerprint(self) -> dict:
        """加载上次保存的字体指纹"""
        try:
            if os.path.exists(self._fingerprint_cache_path):
                with open(self._fingerprint_cache_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                logger.info(f"已加载字体指纹: {data.get('font_hash', 'N/A')[:16]}..., 检测时间: {data.get('check_time', 'N/A')}")
                return data
        except Exception as e:
            logger.warning(f"加载字体指纹失败: {e}")
        return {}

    def _save_fingerprint(self, fingerprint: dict):
        """保存字体指纹"""
        try:
            with open(self._fingerprint_cache_path, 'w', encoding='utf-8') as f:
                json.dump(fingerprint, f, ensure_ascii=False, indent=2)
            logger.info(f"字体指纹已保存: {fingerprint.get('font_hash', 'N/A')[:16]}...")
        except Exception as e:
            logger.warning(f"保存字体指纹失败: {e}")

    async def extract_font_fingerprint(self, html: str) -> Optional[str]:
        """
        从HTML中提取字体文件的指纹（URL hash）
        番茄小说的字体URL格式: https://lf6-awef.bytetos.com/obj/awesome-font/c/{hash}.woff2
        """
        # 匹配字体URL中的hash
        font_pattern = r'https://[^/]+/obj/awesome-font/c/([a-f0-9]+)\.woff2'
        matches = re.findall(font_pattern, html)

        if matches:
            # 使用所有字体hash的组合作为指纹
            combined = ','.join(sorted(set(matches)))
            fingerprint = hashlib.md5(combined.encode()).hexdigest()
            return fingerprint

        return None

    async def check_font_change(self) -> Dict:
        """
        检查字体是否发生变化

        V22.5: 注入登录 Cookie（cookie_manager）——无登录态的裸请求既拿不到
        完整 SSR（字体 URL 提取不到），又是风控触发器。无 cookie 时跳过检查
        并记录（避免高频裸请求加深风控）。
        V22.6: 成功响应附 html_sample（截断 HTML），供调度器复用做映射健康度
        检查——此前 scheduler 在未变更分支再发一次无 Cookie 裸请求，双倍暴露。

        返回:
            {
                "changed": bool,          # 字体是否变化
                "old_hash": str,           # 旧字体hash
                "new_hash": str,           # 新字体hash
                "font_urls": list,        # 新字体URL列表
                "html_sample": str,       # V22.6: 截断 HTML（健康度复用，<=6000字符）
                "check_time": str,        # 检查时间
            }
        """
        # ===== V22.5: 注入登录 Cookie（无 cookie 时跳过，绝不裸请求） =====
        _cookies = _load_login_cookies()
        if not _cookies:
            logger.warning(
                "[字体检测] 无登录 Cookie，跳过检查（避免裸请求触发风控）"
            )
            return {
                "changed": False,
                "error": "无登录 Cookie，跳过检查",
                "check_time": datetime.now().isoformat(),
            }

        headers = _risk_aware_headers(_cookies)

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                # 从榜单页面获取字体信息
                resp = await client.get(
                    "https://fanqienovel.com/rank/1_2_257?limit=30",
                    headers=headers
                )

                if resp.status_code != 200:
                    return {
                        "changed": False,
                        "error": f"HTTP {resp.status_code}",
                        "check_time": datetime.now().isoformat(),
                    }

                html = resp.text
                new_hash = await self.extract_font_fingerprint(html)

                if not new_hash:
                    return {
                        "changed": False,
                        "error": "未找到字体文件",
                        "check_time": datetime.now().isoformat(),
                    }

                old_hash = self._last_fingerprint.get('font_hash', '')
                changed = old_hash != new_hash and old_hash != ''

                # 提取字体URL列表
                font_urls = re.findall(
                    r'(https://[^/]+/obj/awesome-font/c/[a-f0-9]+\.woff2)',
                    html
                )

                result = {
                    "changed": changed,
                    "old_hash": old_hash,
                    "new_hash": new_hash,
                    "font_urls": list(set(font_urls)),
                    "html_sample": html[:6000],
                    "first_check": old_hash == '',
                    "check_time": datetime.now().isoformat(),
                }

                # 保存新指纹
                self._save_fingerprint({
                    "font_hash": new_hash,
                    "font_urls": list(set(font_urls)),
                    "check_time": result["check_time"],
                })
                self._last_fingerprint = {"font_hash": new_hash}

                if changed:
                    logger.warning(f"⚠️ 检测到PUA字体变更! 旧: {old_hash[:16]}... 新: {new_hash[:16]}...")
                elif old_hash == '':
                    logger.info(f"首次字体检测: {new_hash[:16]}...")
                else:
                    logger.info(f"字体未变化: {new_hash[:16]}...")

                return result

        except Exception as e:
            logger.error(f"字体变更检测失败: {e}")
            return {
                "changed": False,
                "error": str(e),
                "check_time": datetime.now().isoformat(),
            }


class MappingHealthChecker:
    """映射表健康度检查器"""

    @staticmethod
    def check_health(mapping: Dict[str, str], sample_text: str) -> Dict:
        """
        检查映射表的健康度

        参数:
            mapping: 当前映射表
            sample_text: 加密样本文本

        返回:
            {
                "total_pua": int,        # PUA字符总数
                "mapped": int,           # 已映射数
                "unmapped": int,         # 未映射数
                "health_rate": float,    # 健康率 (0-1)
                "unmapped_chars": list,  # 未映射的PUA字符列表
                "is_healthy": bool,      # 是否健康 (>95%)
            }
        """
        pua_chars = [c for c in sample_text if PUA_START <= ord(c) <= PUA_END]
        total = len(pua_chars)

        # 结构体检与映射内容无关，空样本时也要跑——否则「样本恰好没混淆字」
        # 会让健康度报 100%，把真正的错映射藏掉（2026-09-22 的 0→o 就是这么漏的）
        from app.services.glyph_hash_engine import audit_pua_mapping
        audit = audit_pua_mapping(mapping)

        if total == 0:
            return {
                "total_pua": 0,
                "mapped": 0,
                "unmapped": 0,
                # 无样本 ≠ 健康：如实标 0 并给出 sample_empty，由调用方决定怎么播报表述
                "health_rate": 0.0,
                "sample_empty": True,
                "unmapped_chars": [],
                "is_healthy": bool(audit["ok"]),
                "structure": audit,
            }

        mapped = sum(1 for c in pua_chars if c in mapping)
        unmapped = total - mapped
        health_rate = mapped / total

        # 找出未映射的字符
        unmapped_set = list(set(c for c in pua_chars if c not in mapping))

        return {
            "total_pua": total,
            "mapped": mapped,
            "unmapped": unmapped,
            "health_rate": round(health_rate, 4),
            "unmapped_chars": [f"U+{ord(c):04X}" for c in unmapped_set[:20]],
            # 未映射率低但结构异常（同字符多码 / 缺数字）同样是不健康：
            # 错映射比缺映射更坏——缺映射会告警重解，错映射把脏字直接写进正文
            "is_healthy": health_rate >= 0.95 and bool(audit["ok"]),
            "structure": audit,
        }


class MappingRebuilder:
    """映射表自动重建器"""

    def __init__(self):
        self._static_mapping_path = os.path.normpath(
            os.path.join(os.path.dirname(__file__), '..', '..', '..', 'pua_mapping_cache.json')
        )
        self._dynamic_mapping_path = os.path.normpath(
            os.path.join(os.path.dirname(__file__), '..', '..', '..', 'pua_mapping_dynamic.json')
        )

    def _load_static_mapping(self) -> Dict[str, str]:
        """加载静态映射"""
        try:
            with open(self._static_mapping_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            return {}

    def _save_static_mapping(self, mapping: Dict[str, str]):
        """保存静态映射"""
        try:
            with open(self._static_mapping_path, 'w', encoding='utf-8') as f:
                json.dump(mapping, f, ensure_ascii=False, indent=2)
            logger.info(f"静态映射已保存: {len(mapping)} 个")
        except Exception as e:
            logger.warning(f"保存静态映射失败: {e}")

    def _save_dynamic_mapping(self, mapping: Dict[str, str]):
        """保存动态映射"""
        try:
            os.makedirs(os.path.dirname(self._dynamic_mapping_path), exist_ok=True)
            with open(self._dynamic_mapping_path, 'w', encoding='utf-8') as f:
                json.dump(mapping, f, ensure_ascii=False, indent=2)
            logger.info(f"动态映射已保存: {len(mapping)} 个")
        except Exception as e:
            logger.warning(f"保存动态映射失败: {e}")

    async def rebuild_via_comparison(self, max_books: int = 30, force_override: bool = False) -> Dict:
        """
        通过对比加密文本与明文API重建映射（降级方案）

        从多个榜单分类获取加密书名，然后通过详情页获取明文进行对比。

        V22.6: 注入登录 Cookie——对比法依赖 __INITIAL_STATE__（完整 SSR），
        裸请求既拿不到数据又触发风控。无 Cookie 时直接返回失败（不做裸请求）。
        """
        logger.info(f"开始通过对比法重建映射（最多处理 {max_books} 本书）...")

        _cookies = _load_login_cookies()
        if not _cookies:
            logger.warning("[对比法重建] 无登录 Cookie，跳过重建（避免裸请求触发风控）")
            return {
                "success": False,
                "error": "无登录 Cookie，跳过重建",
                "books_processed": 0,
                "new_mappings": 0,
                "mapping": {},
            }

        headers = _risk_aware_headers(_cookies)

        categories = [
            ("1", "2", "257"), ("1", "2", "258"), ("1", "2", "261"), ("1", "2", "262"),
            ("1", "2", "263"), ("1", "2", "273"), ("1", "2", "539"), ("1", "2", "751"),
            ("0", "2", "246"), ("0", "2", "23"), ("0", "2", "267"), ("0", "2", "253"),
            ("1", "1", "257"), ("1", "1", "261"), ("0", "1", "246"), ("0", "1", "267"),
        ]

        new_mapping = {}
        books_processed = 0

        async with httpx.AsyncClient(timeout=30.0) as client:
            for gender, rank_mold, cat_id in categories:
                if books_processed >= max_books:
                    break

                url = f"https://fanqienovel.com/rank/{gender}_{rank_mold}_{cat_id}?limit=30"
                try:
                    resp = await client.get(url, headers=headers)
                    if resp.status_code != 200:
                        continue

                    html = resp.text
                    idx = html.find('__INITIAL_STATE__=')
                    if idx == -1:
                        continue

                    json_start = idx + len('__INITIAL_STATE__=')
                    while json_start < len(html) and html[json_start] in ' \t\n\r':
                        json_start += 1

                    depth = 0
                    in_string = False
                    escape_next = False
                    json_end = json_start
                    for i in range(json_start, len(html)):
                        char = html[i]
                        if escape_next:
                            escape_next = False
                            continue
                        if char == '\\' and in_string:
                            escape_next = True
                            continue
                        if char == '"' and not escape_next:
                            in_string = not in_string
                            continue
                        if in_string:
                            continue
                        if char == '{':
                            depth += 1
                        elif char == '}':
                            depth -= 1
                            if depth == 0:
                                json_end = i + 1
                                break

                    data = json.loads(html[json_start:json_end])
                    book_list = data.get('rank', {}).get('book_list', [])

                    for book in book_list:
                        if books_processed >= max_books:
                            break

                        book_id = book.get('bookId', '')
                        enc_name = book.get('bookName', '')
                        enc_author = book.get('author', '')

                        if not book_id or not enc_name:
                            continue

                        # 检查是否有未映射的PUA字符
                        has_new_pua = any(
                            PUA_START <= ord(c) <= PUA_END and c not in new_mapping
                            for c in enc_name + enc_author
                        )
                        if not has_new_pua:
                            continue

                        try:
                            detail_resp = await client.get(
                                f"https://fanqienovel.com/page/{book_id}",
                                headers=headers,
                                follow_redirects=True,
                                timeout=10
                            )

                            if detail_resp.status_code != 200 or not detail_resp.text:
                                continue

                            detail_html = detail_resp.text

                            # 从 ld+json 提取书名（尝试 name, headline, title 多种字段）
                            plain_name = ''
                            plain_author = ''
                            ld_matches = re.findall(
                                r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>',
                                detail_html, re.DOTALL
                            )
                            for ld_raw in ld_matches:
                                try:
                                    ld_data = json.loads(ld_raw)
                                    if not plain_name:
                                        raw_name = ld_data.get('name', '') or ld_data.get('headline', '') or ld_data.get('title', '')
                                        if raw_name:
                                            plain_name = re.split(r'完整版|在线免费阅读|_番茄', raw_name)[0].strip()
                                    if not plain_author:
                                        authors = ld_data.get('author', [])
                                        if authors and isinstance(authors, list):
                                            if isinstance(authors[0], dict):
                                                plain_author = authors[0].get('name', '')
                                            elif isinstance(authors[0], str):
                                                plain_author = authors[0]
                                except Exception as exc:
                                    logger.debug("[FontDetector] Suppressed: %s", exc)

                            # 降级：从 title 提取书名
                            if not plain_name:
                                title_match = re.search(r'<title>([^<]+)</title>', detail_html)
                                if title_match:
                                    plain_name = re.split(r'完整版|在线免费阅读', title_match.group(1))[0].strip()

                            # 逐字符对比
                            self._compare_and_map(enc_name, plain_name, new_mapping, force_override)
                            if enc_author and plain_author:
                                self._compare_and_map(enc_author, plain_author, new_mapping, force_override)

                            books_processed += 1
                            # V22.6: 随机间隔（0.4-1.2s），避免固定频率连打详情页
                            await asyncio.sleep(random.uniform(0.4, 1.2))

                        except Exception as e:
                            logger.debug(f"获取书籍 {book_id} 明文失败: {e}")
                            continue

                    # V22.6: 分类页间随机间隔（1.2-2.4s）
                    await asyncio.sleep(random.uniform(1.2, 2.4))

                except Exception as e:
                    logger.debug(f"抓取分类 {cat_id} 失败: {e}")
                    continue

        logger.info(f"对比法重建完成: 处理 {books_processed} 本书, 新增 {len(new_mapping)} 个映射")

        # 保存结果
        if new_mapping:
            # 加载已有的静态映射
            static = self._load_static_mapping()
            # 加载已有的动态映射（防止用 new_mapping 覆盖整个文件导致数据丢失）
            dynamic = {}
            try:
                if os.path.exists(self._dynamic_mapping_path):
                    with open(self._dynamic_mapping_path, 'r', encoding='utf-8') as f:
                        dynamic = json.load(f)
            except Exception:
                dynamic = {}

            # V20.1 安全合并：允许非CJK字符（数字/字母/标点）覆盖已有中文字符映射
            # 对比法通过书名/作者名的加密-明文精确对齐，对非CJK字符的识别准确率极高
            # 但中文字符冲突仍需保护（防止对齐偏移导致的错误覆盖）
            new_count = 0
            overridden_count = 0
            for k, v in new_mapping.items():
                existing_static = static.get(k)
                existing_dynamic = dynamic.get(k)
                existing_val = existing_dynamic or existing_static
                
                # 如果新值是数字/字母/标点，且与已有映射不同 → 允许覆盖
                is_new_alnum = v and len(v) == 1 and (v.isdigit() or v.isascii())
                
                # V22.3: 字体轮换（force_override）时旧映射作废，允许新映射覆盖已有汉字映射
                if force_override and existing_val and existing_val != v:
                    logger.warning(
                        f"[对比法重建] 字体轮换覆盖映射 U+{ord(k):04X} "
                        f"'{existing_val}' -> '{v}'"
                    )
                    static[k] = v
                    dynamic[k] = v
                    overridden_count += 1
                    continue
                if is_new_alnum and existing_val and existing_val != v:
                    logger.warning(
                        f"[对比法重建] 覆盖已有映射 U+{ord(k):04X} "
                        f"'{existing_val}' → '{v}'（非CJK字符，对比法可信度高）"
                    )
                    static[k] = v
                    dynamic[k] = v
                    overridden_count += 1
                    continue
                
                # 检查静态映射中是否已有中文字符映射
                if existing_static and len(existing_static) == 1 and '\u4e00' <= existing_static <= '\u9fff':
                    if existing_static != v:
                        logger.debug(f"[对比法重建] 保留静态映射 U+{ord(k):04X} -> '{existing_static}'（拒绝覆盖为'{v}'）")
                    continue
                # 检查动态映射中是否已有中文字符映射
                if existing_dynamic and len(existing_dynamic) == 1 and '\u4e00' <= existing_dynamic <= '\u9fff':
                    if existing_dynamic != v:
                        logger.debug(f"[对比法重建] 保留动态映射 U+{ord(k):04X} -> '{existing_dynamic}'（拒绝覆盖为'{v}'）")
                    continue
                # 安全添加新映射
                static[k] = v
                dynamic[k] = v
                new_count += 1

            self._save_static_mapping(static)
            # 合并保存动态映射，而不是用 new_mapping 覆盖整个文件
            self._save_dynamic_mapping(dynamic)
            logger.info(f"[对比法重建] 安全合并完成: 新增 {new_count} 个 + 覆盖 {overridden_count} 个，静态 {len(static)} 个，动态 {len(dynamic)} 个")

        return {
            "success": True,
            "books_processed": books_processed,
            "new_mappings": new_count if new_mapping else 0,
            "mapping": new_mapping,
        }

    async def rebuild_via_font_ocr(self, font_urls: list, force_override: bool = False) -> Dict:
        """
        通过下载字体文件并用OCR识别来重建映射（高级方案）

        需要安装: pip install fontTools brotli ddddocr Pillow
        """
        logger.info(f"开始通过OCR法重建映射（{len(font_urls)} 个字体文件）...")

        try:
            from fontTools.ttLib import TTFont
            import ddddocr
            from PIL import Image, ImageDraw, ImageFont
            import io
        except ImportError as e:
            logger.warning(f"OCR依赖未安装: {e}, 降级使用对比法")
            return await self.rebuild_via_comparison()

        ocr = ddddocr.DdddOcr(show_ad=False)
        new_mapping = {}

        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        }

        temp_dir = os.path.normpath(
            os.path.join(os.path.dirname(__file__), '..', '..', 'data', 'temp_fonts')
        )
        os.makedirs(temp_dir, exist_ok=True)

        async with httpx.AsyncClient(timeout=60.0) as client:
            for font_url in font_urls[:2]:  # 只处理前2个字体文件
                try:
                    # 下载字体
                    resp = await client.get(font_url, headers=headers)
                    if resp.status_code != 200:
                        continue

                    # 保存字体文件
                    font_filename = os.path.basename(font_url).split('?')[0]
                    font_path = os.path.join(temp_dir, font_filename)
                    with open(font_path, 'wb') as f:
                        f.write(resp.content)

                    # 解析字体
                    font = TTFont(font_path)

                    # 转换为TTF供PIL使用
                    ttf_path = font_path.replace('.woff2', '.ttf').replace('.woff', '.ttf')
                    font.save(ttf_path)

                    pil_font = ImageFont.truetype(ttf_path, 64)

                    # 获取PUA字符列表
                    pua_chars = []
                    for table in font['cmap'].tables:
                        for code, name in table.cmap.items():
                            if PUA_START <= code <= PUA_END:
                                pua_chars.append((code, name))

                    logger.info(f"字体 {font_filename}: {len(pua_chars)} 个PUA字符, 开始OCR...")

                    # OCR识别每个PUA字符
                    for code, name in pua_chars:
                        try:
                            img = Image.new('L', (80, 80), 255)
                            draw = ImageDraw.Draw(img)
                            draw.text((8, 4), chr(code), font=pil_font, fill=0)

                            img_bytes = io.BytesIO()
                            img.save(img_bytes, format='PNG')
                            img_bytes.seek(0)

                            result = await asyncio.to_thread(ocr.classification, img_bytes.read())

                            # 只接受单个CJK字符的结果
                            if result and len(result) == 1 and '\u4e00' <= result <= '\u9fff':
                                new_mapping[chr(code)] = result
                        except Exception as exc:
                            logger.debug("[FontDetector] Suppressed: %s", exc)

                    logger.info(f"字体 {font_filename}: OCR识别 {len(new_mapping)} 个映射")

                    # 清理临时文件
                    try:
                        os.remove(font_path)
                        os.remove(ttf_path)
                    except Exception as exc:
                        logger.debug("[FontDetector] Suppressed: %s", exc)

                except Exception as e:
                    logger.error(f"处理字体 {font_url} 失败: {e}")
                    continue

        # 过滤掉非CJK字符（OCR误识别）
        filtered = {k: v for k, v in new_mapping.items() if '\u4e00' <= v <= '\u9fff' or v.isdigit() or v.isalpha()}
        logger.info(f"OCR原始: {len(new_mapping)}, 过滤后: {len(filtered)}")

        # 保存
        if filtered:
            static = self._load_static_mapping()
            # 加载已有的动态映射（防止覆盖）
            dynamic = {}
            try:
                if os.path.exists(self._dynamic_mapping_path):
                    with open(self._dynamic_mapping_path, 'r', encoding='utf-8') as f:
                        dynamic = json.load(f)
            except Exception:
                dynamic = {}

            # 安全合并：不覆盖已有的中文字符映射（OCR 对相似字形如三/二可能误识别）
            new_count = 0
            overridden_count = 0
            for k, v in filtered.items():
                existing_static = static.get(k)
                # V22.3: 字体轮换（force_override）时允许覆盖已有汉字映射
                if force_override and existing_static and existing_static != v:
                    logger.warning(
                        f"[OCR重建] 字体轮换覆盖映射 U+{ord(k):04X} "
                        f"'{existing_static}' -> '{v}'"
                    )
                    static[k] = v
                    dynamic[k] = v
                    overridden_count += 1
                    continue
                if existing_static and len(existing_static) == 1 and '\u4e00' <= existing_static <= '\u9fff':
                    if existing_static != v:
                        logger.debug(f"[OCR重建] 保留静态映射 U+{ord(k):04X} -> '{existing_static}'（拒绝覆盖为'{v}'）")
                    continue
                existing_dynamic = dynamic.get(k)
                if existing_dynamic and len(existing_dynamic) == 1 and '\u4e00' <= existing_dynamic <= '\u9fff':
                    if existing_dynamic != v:
                        logger.debug(f"[OCR重建] 保留动态映射 U+{ord(k):04X} -> '{existing_dynamic}'（拒绝覆盖为'{v}'）")
                    continue
                static[k] = v
                dynamic[k] = v
                new_count += 1

            self._save_static_mapping(static)
            self._save_dynamic_mapping(dynamic)
            logger.info(f"[OCR重建] 安全合并完成: 新增 {new_count} 个 + 覆盖 {overridden_count} 个，静态 {len(static)} 个，动态 {len(dynamic)} 个")

        return {
            "success": True,
            "method": "ocr",
            "new_mappings": len(filtered),
            "mapping": filtered,
        }

    @staticmethod
    def _compare_and_map(encrypted: str, plain: str, mapping: dict):
        """对比加密文本和明文，建立PUA映射（V19.0 多锚点对齐）"""
        if not encrypted or not plain:
            return

        pua_count = sum(1 for c in encrypted if PUA_START <= ord(c) <= PUA_END)
        if pua_count == 0:
            return

        # 严格对齐（长度相同）
        if len(encrypted) == len(plain):
            enc_idx = 0
            plain_idx = 0
            mismatch_count = 0
            while enc_idx < len(encrypted) and plain_idx < len(plain):
                enc_char = encrypted[enc_idx]
                if PUA_START <= ord(enc_char) <= PUA_END:
                    new_char = plain[plain_idx]
                    existing_val = mapping.get(enc_char)
                    # V22.3: 字体轮换（force_override）时旧映射作废，允许覆盖
                    if force_override and existing_val and existing_val != new_char:
                        mapping[enc_char] = new_char
                        enc_idx += 1
                        plain_idx += 1
                        continue
                    # 安全保护：不覆盖已有的中文字符映射（防止对齐偏移导致错误覆盖）
                    if existing_val and len(existing_val) == 1 and '\u4e00' <= existing_val <= '\u9fff':
                        if existing_val != new_char:
                            logger.debug(f"[对比法-严格] 保留已有映射 U+{ord(enc_char):04X} -> '{existing_val}'（拒绝覆盖为'{new_char}'）")
                    else:
                        mapping[enc_char] = new_char
                    enc_idx += 1
                    plain_idx += 1
                elif enc_char == plain[plain_idx]:
                    enc_idx += 1
                    plain_idx += 1
                    mismatch_count = 0
                else:
                    mismatch_count += 1
                    if mismatch_count >= 2:
                        break
                    enc_idx += 1
                    plain_idx += 1
            return

        # 多锚点对齐（长度不同）
        segments = []
        seg_start = None
        seg_chars = []
        for i, c in enumerate(encrypted):
            if PUA_START <= ord(c) <= PUA_END:
                if seg_chars:
                    segments.append((seg_start, ''.join(seg_chars)))
                    seg_chars = []
                    seg_start = None
            else:
                if seg_start is None:
                    seg_start = i
                seg_chars.append(c)
        if seg_chars:
            segments.append((seg_start, ''.join(seg_chars)))

        long_segs = [(p, t) for p, t in segments if len(t) >= 2]
        use_segs = long_segs if long_segs else [(p, t) for p, t in segments if len(t) >= 1]
        if not use_segs:
            return

        anchors = []
        search_from = 0
        for enc_pos, seg_text in use_segs:
            pos = plain.find(seg_text, search_from)
            if pos != -1:
                anchors.append((enc_pos, pos, len(seg_text)))
                search_from = pos + len(seg_text)

        if not anchors:
            return

        def _map_between(enc_slice: str, plain_slice: str):
            if not enc_slice or not plain_slice:
                return
            pua_in_slice = [c for c in enc_slice if PUA_START <= ord(c) <= PUA_END]
            if not pua_in_slice:
                return
            pi = 0
            for c in enc_slice:
                if pi >= len(plain_slice):
                    break
                if PUA_START <= ord(c) <= PUA_END:
                    new_char = plain_slice[pi]
                    # 安全保护：不覆盖已有的中文字符映射
                    existing_val = mapping.get(c)
                    if existing_val and len(existing_val) == 1 and '\u4e00' <= existing_val <= '\u9fff':
                        if existing_val != new_char:
                            logger.debug(f"[对比法-多锚点] 保留已有映射 U+{ord(c):04X} -> '{existing_val}'（拒绝覆盖为'{new_char}'）")
                    else:
                        mapping[c] = new_char
                    pi += 1
                else:
                    if plain_slice[pi] == c:
                        pi += 1
                    else:
                        found = False
                        for skip in range(1, min(4, len(plain_slice) - pi + 1)):
                            if pi + skip < len(plain_slice) and plain_slice[pi + skip] == c:
                                pi += skip + 1
                                found = True
                                break
                        if not found:
                            pi += 1

        first_enc, first_plain, _ = anchors[0]
        if first_enc > 0 and first_plain > 0:
            _map_between(encrypted[:first_enc], plain[:first_plain])

        for idx in range(len(anchors) - 1):
            a_enc, a_plain, a_len = anchors[idx]
            b_enc, b_plain, _ = anchors[idx + 1]
            _map_between(encrypted[a_enc + a_len: b_enc], plain[a_plain + a_len: b_plain])

        last_enc, last_plain, last_len = anchors[-1]
        enc_after = encrypted[last_enc + last_len:]
        plain_after = plain[last_plain + last_len:]
        if enc_after and plain_after:
            _map_between(enc_after, plain_after)


# 全局实例
font_detector = FontChangeDetector()
health_checker = MappingHealthChecker()
mapping_rebuilder = MappingRebuilder()
