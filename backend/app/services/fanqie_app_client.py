"""
fanqie_app_client.py - 番茄官方 App 协议通信客户端

提供：
1. 本地已存设备身份（fanqie_primary_device.json）与离线缓存互通
2. 番茄小说元数据增强解析（包含备选封面 alt_cover、原书名、在读人数、评分与标签）
3. 官方段评（Idea Comments）接口调用与数据结构化
4. 高速章节正文解析（支持从离线库秒取与网络直拉）
"""

import json
import os
import re
import urllib.parse
from typing import Any, Dict, List, Optional
import httpx
from loguru import logger

ROAMING_DIR = os.path.expandvars(r"%APPDATA%\com.pofl.fanqienoveldownloader")
PRIMARY_DEVICE_FILE = os.path.join(ROAMING_DIR, "fanqie_primary_device.json")
OFFLINE_BOOKS_DIR = os.path.join(ROAMING_DIR, "offline-books")
DEFAULT_DOWNLOAD_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "novels"))


def normalize_cover_url(url: str) -> str:
    """
    将番茄搜索接口返回的 403 bytecdn 封面链接改写为可直连 200 的 byteimg 高清链接。
    例: https://p6-tt.bytecdn.cn/novel-pic/xxx~tplv-shrink:640:0.image
     -> https://p6-novel.byteimg.com/novel-pic/xxx~tplv-noop.image
    """
    if not url:
        return ""
    u = str(url).strip()
    if "bytecdn.cn" in u:
        u = re.sub(r"https?://[^/]*bytecdn\.cn", "https://p6-novel.byteimg.com", u)
        if "~tplv-" in u:
            u = u.split("~tplv-")[0] + "~tplv-noop.image"
    return u

# 默认内置设备（当宿主机未安装独立客户端时兜底使用）
DEFAULT_DEVICE_PROFILE = {
    "device_type": "M2011K2C",
    "device_brand": "Huawei",
    "os_version": "13",
    "os_api": "29",
    "host_abi": "arm64-v8a",
    "resolution": "720*1280",
    "dpi": "240",
    "cdid": "82446342-15e4-4ad6-bac9-0f1fd63530fe",
    "openudid": "a4fca21a312549348295",
    "rom_version": "coloros__71D6.50452.55858668 release-keys",
    "language": "zh",
    "channel": "43536163a",
    "version_code": "74132",
    "version_name": "7.4.1.32",
    "dragon_device_type": "0",
    "is_android_pad_screen": "0"
}


class FanqieAppClient:
    """番茄官方 App 协议客户端"""

    def __init__(self):
        self.device_info = self._load_device_profile()
        self.timeout = 12.0
        self._dir_cache: Dict[str, List[Dict[str, Any]]] = {}

    def _get_app_query_params(self) -> Dict[str, str]:
        profile = self.device_info.get("device_profile", DEFAULT_DEVICE_PROFILE)
        return {
            "aid": "1967",
            "iid": str(self.device_info.get("install_id") or "3972947905088202"),
            "device_id": str(self.device_info.get("device_id") or "3409997951171980"),
            "version_code": str(profile.get("version_code") or "74132"),
            "version_name": str(profile.get("version_name") or "7.4.1.32"),
            "app_name": "novelapp",
            "device_platform": "android",
            "os_version": str(profile.get("os_version") or "13"),
        }

    def _load_device_profile(self) -> Dict[str, Any]:
        """优先加载宿主机已激活的设备凭据"""
        if os.path.exists(PRIMARY_DEVICE_FILE):
            try:
                with open(PRIMARY_DEVICE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    logger.info("[FanqieAppClient] 成功载入宿主机设备配置 (device_id={})", data.get("device_id"))
                    return data
            except Exception as e:
                logger.warning(f"[FanqieAppClient] 读取宿主机设备配置失败: {e}")

        # 兜底返回默认结构
        return {
            "install_id": "3972947905088202",
            "device_id": "3409997951171980",
            "registered": True,
            "device_profile": DEFAULT_DEVICE_PROFILE,
            "content_key": "RurZFCgdGLZAvBYnHf9Cvw==",
        }

    def _get_headers(self) -> Dict[str, str]:
        profile = self.device_info.get("device_profile", DEFAULT_DEVICE_PROFILE)
        ua = (
            f"com.dragon.read/{profile.get('version_name', '7.4.1.32')} "
            f"(Linux; U; Android {profile.get('os_version', '13')}; zh_CN; "
            f"{profile.get('device_type', 'M2011K2C')}; Build/{profile.get('rom_version', '')})"
        )
        return {
            "User-Agent": ua,
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
        }

    # ──────────────────────────────────────────────────────────────────────────
    # 1. 离线缓存感知（秒开已下载书籍）
    # ──────────────────────────────────────────────────────────────────────────

    def get_offline_book_manifest(self, book_id: str) -> Optional[Dict[str, Any]]:
        """检测宿主机是否存在该书的离线缓存目录与元数据"""
        clean_id = str(book_id).replace("fanqie_", "")
        manifest_path = os.path.join(OFFLINE_BOOKS_DIR, clean_id, "manifest.json")
        if os.path.exists(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                logger.warning(f"[FanqieAppClient] 读取离线 manifest 失败: {e}")
        return None

    def get_offline_chapter_content(self, book_id: str, item_id: str) -> Optional[str]:
        """从离线库直接读取指定章节的已解密正文"""
        clean_id = str(book_id).replace("fanqie_", "")
        chap_file = os.path.join(OFFLINE_BOOKS_DIR, clean_id, "chapters", f"{item_id}.json")
        if os.path.exists(chap_file):
            try:
                with open(chap_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data.get("content")
            except Exception as e:
                logger.warning(f"[FanqieAppClient] 读取离线章节文件失败: {e}")
        return None

    def list_all_offline_books(self) -> List[Dict[str, Any]]:
        """扫描并聚合宿主机 offline-books 目录下所有已下载的完整书籍元数据"""
        results: List[Dict[str, Any]] = []
        if not os.path.exists(OFFLINE_BOOKS_DIR):
            return results
        try:
            for item in os.listdir(OFFLINE_BOOKS_DIR):
                item_path = os.path.join(OFFLINE_BOOKS_DIR, item)
                if not os.path.isdir(item_path):
                    continue
                manifest_path = os.path.join(item_path, "manifest.json")
                if os.path.exists(manifest_path):
                    try:
                        with open(manifest_path, "r", encoding="utf-8") as f:
                            manifest = json.load(f)
                            book_info = manifest.get("directory", {}).get("book", {})
                            chapters = manifest.get("directory", {}).get("chapters", [])
                            # 统计已下载章节文件数与所占字节大小
                            chapters_dir = os.path.join(item_path, "chapters")
                            cached_files = 0
                            total_bytes = 0
                            if os.path.exists(chapters_dir):
                                for fname in os.listdir(chapters_dir):
                                    if fname.endswith(".json"):
                                        cached_files += 1
                                        try:
                                            total_bytes += os.path.getsize(os.path.join(chapters_dir, fname))
                                        except OSError as oe:
                                            logger.debug(f"[FanqieAppClient] 获取章节文件大小跳过: {oe}")
                            results.append({
                                "book_id": item,
                                "title": book_info.get("title") or item,
                                "author": book_info.get("author") or "未知作者",
                                "cover_url": book_info.get("cover_url") or "",
                                "alt_cover_url": book_info.get("alt_cover_url") or "",
                                "description": book_info.get("description") or "",
                                "status": book_info.get("status") or "已完结",
                                "category": book_info.get("category") or "",
                                "tags": book_info.get("tags") or ([book_info.get("category")] if book_info.get("category") else []),
                                "total_chapters": len(chapters) or book_info.get("chapter_count", 0),
                                "downloaded_chapters": cached_files,
                                "total_size_bytes": total_bytes,
                                "offline_available": True,
                            })
                    except Exception as e:
                        logger.warning(f"[FanqieAppClient] 读取离线书籍 {item} 失败: {e}")
        except Exception as e:
            logger.error(f"[FanqieAppClient] 扫描离线书库目录失败: {e}")
        return results

    # ──────────────────────────────────────────────────────────────────────────
    # 2. 书籍全量详情获取（支持双封面与扩展元数据）
    # ──────────────────────────────────────────────────────────────────────────

    async def get_book_detail_extended(self, book_id: str) -> Dict[str, Any]:
        """获取包含双版本封面、原书名、最新章节、在读人数的完整书籍元数据"""
        clean_id = str(book_id).replace("fanqie_", "")

        # 优先从本地已有的 manifest.json 提取丰富数据
        manifest = self.get_offline_book_manifest(clean_id)
        if manifest and manifest.get("directory", {}).get("book"):
            book_info = manifest["directory"]["book"]
            try:
                wc = int(book_info.get("word_number") or 0)
            except (ValueError, TypeError):
                wc = 0
            return {
                "book_id": clean_id,
                "title": book_info.get("title", ""),
                "author": book_info.get("author", ""),
                "cover_url": normalize_cover_url(book_info.get("cover_url", "")),
                "alt_cover_url": normalize_cover_url(book_info.get("alt_cover_url", "")),
                "original_title": book_info.get("original_title", ""),
                "description": book_info.get("description", ""),
                "status": book_info.get("status", "连载中"),
                "score": str(book_info.get("score", "9.0")),
                "word_count": wc,
                "read_count_text": book_info.get("read_count_text", ""),
                "chapter_count": book_info.get("chapter_count", 0),
                "last_chapter_title": book_info.get("last_chapter_title", ""),
                "last_chapter_time": book_info.get("last_chapter_first_pass_time", 0),
                "category": book_info.get("category", ""),
                "tags": book_info.get("tags", []),
                "offline_available": True,
            }

        # 本地未命中时，通过官方目录及详情接口实时拉取
        url = f"https://fanqienovel.com/api/reader/directory/detail?bookId={clean_id}"
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            try:
                resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
                if resp.status_code == 200:
                    data = resp.json().get("data", {})
                    book_info = data.get("bookInfo", {}) or {}
                    raw_chapters = data.get("chapterListWithVolume", [])
                    total_chapters = sum(len(vol) for vol in raw_chapters) if raw_chapters else 0

                    last_chapter = ""
                    last_time = 0
                    if raw_chapters and raw_chapters[-1]:
                        last_item = raw_chapters[-1][-1]
                        last_chapter = last_item.get("title", "")
                        last_time = int(last_item.get("firstPassTime", 0))

                    # 尝试构造高画质封面与备用封面
                    thumb = normalize_cover_url(book_info.get("thumb_url") or "")
                    cover = thumb
                    if "~tplv" in thumb:
                        cover = thumb.split("~")[0] + "~tplv-noop.image"

                    try:
                        wc = int(book_info.get("word_number") or 0)
                    except (ValueError, TypeError):
                        wc = 0

                    return {
                        "book_id": clean_id,
                        "title": book_info.get("book_name") or "",
                        "author": book_info.get("author") or "",
                        "cover_url": cover,
                        "alt_cover_url": thumb,  # 备用原封面
                        "original_title": book_info.get("original_book_name") or "",
                        "description": book_info.get("abstract") or "",
                        "status": "已完结" if str(book_info.get("creation_status")) == "0" else "连载中",
                        "score": str(book_info.get("score", "9.0")),
                        "word_count": wc,
                        "read_count_text": f"{round(int(book_info.get('read_count', 0)) / 10000, 1)}万人在读" if book_info.get("read_count") else "",
                        "chapter_count": total_chapters,
                        "last_chapter_title": last_chapter,
                        "last_chapter_time": last_time,
                        "category": book_info.get("category") or "",
                        "tags": [book_info.get("category")] if book_info.get("category") else [],
                        "offline_available": False,
                    }
            except Exception as e:
                logger.warning(f"[FanqieAppClient] 获取在线书籍元数据失败 ({clean_id}): {e}")

        return {
            "book_id": clean_id,
            "title": "",
            "author": "",
            "cover_url": "",
            "alt_cover_url": "",
            "description": "",
            "status": "连载中",
            "score": "",
            "word_count": 0,
            "read_count_text": "",
            "chapter_count": 0,
            "last_chapter_title": "",
            "last_chapter_time": 0,
            "category": "",
            "tags": [],
            "offline_available": False,
        }

    async def get_online_directory(self, book_id: str) -> List[Dict[str, Any]]:
        """拉取在线官方目录并缓存在进程内，返回标准化章节列表（含 item_id）。"""
        clean_id = str(book_id).replace("fanqie_", "")
        if clean_id in self._dir_cache:
            return self._dir_cache[clean_id]
        url = f"https://fanqienovel.com/api/reader/directory/detail?bookId={clean_id}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
                resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            if resp.status_code == 200:
                data = resp.json().get("data") or {}
                raw_vols = data.get("chapterListWithVolume") or []
                chapters: List[Dict[str, Any]] = []
                idx = 0
                for vol in raw_vols:
                    if not isinstance(vol, list):
                        continue
                    for ch in vol:
                        idx += 1
                        item_id = str(ch.get("itemId") or ch.get("item_id") or "")
                        chapters.append({
                            "id": item_id or f"{clean_id}_{idx}",
                            "novel_id": clean_id,
                            "item_id": item_id,
                            "chapter_number": idx,
                            "title": ch.get("title") or f"第{idx}章",
                            "word_count": int(ch.get("chapterWordNumber") or 0),
                            "need_pay": bool(ch.get("needPay") or ch.get("isChapterLock")),
                            "is_locked": bool(ch.get("isChapterLock")),
                        })
                if chapters:
                    self._dir_cache[clean_id] = chapters
                    return chapters
        except Exception as e:
            logger.warning(f"[FanqieAppClient] 拉取在线目录失败 ({clean_id}): {e}")
        return []

    async def resolve_chapter_item_id(self, book_id: str, chapter_number: int) -> str:
        """根据书号与章号解析番茄章节 item_id（优先离线 manifest，其次在线目录）。"""
        clean_id = str(book_id).replace("fanqie_", "")
        manifest = self.get_offline_book_manifest(clean_id)
        if manifest and manifest.get("directory", {}).get("chapters"):
            chaps = manifest["directory"]["chapters"]
            if 1 <= chapter_number <= len(chaps):
                return str(chaps[chapter_number - 1].get("item_id") or "")
        online = await self.get_online_directory(clean_id)
        if online and 1 <= chapter_number <= len(online):
            return str(online[chapter_number - 1].get("item_id") or "")
        return ""

    # ──────────────────────────────────────────────────────────────────────────
    # 3. 官方段评获取（Idea Comments，已真机实测通过）
    # ──────────────────────────────────────────────────────────────────────────

    COMMENT_HOSTS = (
        "https://api5-normal-sinfonlinec.fqnovel.com",
        "https://api5-normal-lf.fqnovel.com",
        "https://reading.snssdk.com",
    )

    async def get_chapter_paragraph_comment_counts(self, item_id: str, book_id: str = "") -> Dict[int, int]:
        """获取章节内各段落的段评数量映射 {para_index: comment_count}"""
        counts, _ok = await self.get_chapter_paragraph_comment_counts_result(item_id, book_id=book_id)
        return counts

    async def get_chapter_paragraph_comment_counts_result(
        self, item_id: str, book_id: str = ""
    ) -> "tuple[Dict[int, int], bool]":
        """同上，但区分「接口成功且无段评」与「全部主机失败」：返回 (counts, ok)。"""
        base_params = self._get_app_query_params()
        params = {
            **base_params,
            "item_id": str(item_id),
            "group_id": str(item_id),
            "item_version": "1",
        }
        if book_id:
            params["book_id"] = str(book_id).replace("fanqie_", "")
        headers = self._get_headers()

        for host in self.COMMENT_HOSTS:
            url = f"{host}/reading/ugc/idea/list/v/"
            try:
                async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
                    resp = await client.get(url, params=params, headers=headers)
                if resp.status_code != 200:
                    continue
                res_json = resp.json() or {}
                data = res_json.get("data") or {}
                idea_data = data.get("idea_data") if isinstance(data, dict) else None
                if not isinstance(idea_data, dict):
                    continue
                counts: Dict[int, int] = {}
                for k, v in idea_data.items():
                    try:
                        p_idx = int(k)
                        cnt = int(v.get("idea_count", 0)) if isinstance(v, dict) else int(v)
                        if cnt > 0:
                            counts[p_idx] = cnt
                    except (ValueError, TypeError) as conv_err:
                        logger.debug(f"[FanqieAppClient] 段评序号转换忽略: {conv_err}")
                return counts, True
            except Exception as e:
                logger.warning(f"[FanqieAppClient] 段评统计主备切换 ({host}, item={item_id}): {e}")
        return {}, False

    async def get_paragraph_comments(
        self,
        item_id: str,
        para_index: int,
        offset: int = 0,
        count: int = 20,
        book_id: str = "",
    ) -> List[Dict[str, Any]]:
        """获取某段落的具体读者段评列表（真机实测 170KB 真实评论流）"""
        comments, _ok = await self.get_paragraph_comments_result(
            item_id, para_index, offset=offset, count=count, book_id=book_id
        )
        return comments

    async def get_paragraph_comments_result(
        self,
        item_id: str,
        para_index: int,
        offset: int = 0,
        count: int = 20,
        book_id: str = "",
    ) -> "tuple[List[Dict[str, Any]], bool]":
        """同上，但区分「成功且无段评」与「全部主机失败」：返回 (comments, ok)。"""
        base_params = self._get_app_query_params()
        params = {
            **base_params,
            "item_id": str(item_id),
            "group_id": str(item_id),
            "item_version": "1",
            "para_index": str(para_index),
            "offset": str(offset),
            "count": str(count),
        }
        if book_id:
            params["book_id"] = str(book_id).replace("fanqie_", "")
        headers = self._get_headers()

        for host in self.COMMENT_HOSTS:
            url = f"{host}/reading/ugc/idea/comment_list/v/"
            try:
                async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
                    resp = await client.get(url, params=params, headers=headers)
                if resp.status_code != 200:
                    continue
                res_json = resp.json() or {}
                if res_json.get("code") not in (0, None):
                    continue
                data = res_json.get("data") or {}
                raw_list = data.get("comments") or res_json.get("comments") or []
                comments: List[Dict[str, Any]] = []
                for c in raw_list:
                    if not isinstance(c, dict):
                        continue
                    user = c.get("user_info") or c.get("user") or {}
                    text = (c.get("text") or c.get("content") or "").strip()
                    if not text:
                        continue
                    digg = int(c.get("digg_count") or c.get("like_count") or 0)
                    ts = int(c.get("create_timestamp") or c.get("create_time") or 0)
                    comments.append({
                        "comment_id": str(c.get("comment_id") or c.get("id") or ""),
                        "user_name": user.get("user_name") or user.get("name") or "书友",
                        "avatar_url": user.get("user_avatar") or user.get("avatar_url") or "",
                        "content": text,
                        "digg_count": digg,
                        "create_time": ts,
                        "reply_count": int(c.get("reply_count") or 0),
                        "has_author_digg": bool(c.get("has_author_digg", False)),
                        "is_hot": bool(c.get("is_hot", False)) or digg >= 50,
                    })
                comments.sort(key=lambda x: x["digg_count"], reverse=True)
                return comments, True
            except Exception as e:
                logger.warning(f"[FanqieAppClient] 获取段落评论主备切换 ({host}, item={item_id}, p={para_index}): {e}")

        return [], False

    async def get_book_reviews_result(
        self, book_id: str, offset: int = 0, count: int = 50
    ) -> "tuple[List[Dict[str, Any]], bool]":
        """获取整本书热门书评（UGC novel_comment 接口），返回 (reviews, ok)。

        与段评同族主机；响应结构多形态兼容解析（data.comments / comment_list /
        list），按点赞降序。ok=False 表示全部主机失败，调用方须明示而非假装无书评。
        """
        clean_id = str(book_id).replace("fanqie_", "").strip()
        if not clean_id.isdigit():
            return [], False
        params = {
            **self._get_app_query_params(),
            "book_id": clean_id,
            "offset": str(max(0, offset)),
            "count": str(max(1, min(100, count))),
        }
        headers = self._get_headers()
        hosts = (
            "https://api3-normal-sinfonlineb.fqnovel.com",
            *self.COMMENT_HOSTS,
        )
        for host in hosts:
            url = f"{host}/reading/ugc/novel_comment/book/v/"
            try:
                async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
                    resp = await client.get(url, params=params, headers=headers)
                if resp.status_code != 200:
                    continue
                res_json = resp.json() or {}
                if res_json.get("code") not in (0, None):
                    continue
                data = res_json.get("data") or {}
                if isinstance(data, list):
                    raw_list = data
                elif isinstance(data, dict):
                    raw_list = (
                        data.get("comments")
                        or data.get("comment_list")
                        or data.get("list")
                        or []
                    )
                else:
                    continue
                if not isinstance(raw_list, list):
                    continue
                reviews: List[Dict[str, Any]] = []
                for c in raw_list:
                    if not isinstance(c, dict):
                        continue
                    user = c.get("user_info") or c.get("user") or {}
                    if not isinstance(user, dict):
                        user = {}
                    text = str(c.get("text") or c.get("content") or "").strip()
                    if not text:
                        continue
                    try:
                        digg = int(c.get("digg_count") or c.get("like_count") or 0)
                    except (TypeError, ValueError):
                        digg = 0
                    reviews.append({
                        "comment_id": str(c.get("comment_id") or c.get("id") or ""),
                        "user_name": user.get("user_name") or user.get("name") or "书友",
                        "content": text,
                        "digg_count": digg,
                    })
                reviews.sort(key=lambda x: x["digg_count"], reverse=True)
                return reviews, True
            except Exception as e:
                logger.warning(f"[FanqieAppClient] 获取书评主备切换 ({host}, book={clean_id}): {e}")
        return [], False

    # ──────────────────────────────────────────────────────────────────────────
    # 3.5 App 端搜索（明文返回，无需无头浏览器 / a_bogus 签名）
    # ──────────────────────────────────────────────────────────────────────────

    SEARCH_ENDPOINTS = (
        "https://novel.snssdk.com/api/novel/channel/homepage/search/search/v1/",
        "https://api-lf.fanqiesdk.com/api/novel/channel/homepage/search/search/v1/",
    )

    async def _search_books_page(self, kw: str, offset: int, limit: int = 10) -> List[Dict[str, Any]]:
        """拉取单页 App 端搜索结果（单页最多 10 条）。"""
        params = {"offset": offset, "aid": 1967, "q": kw, "query": kw, "search_source": 1, "limit": limit}
        headers = self._get_headers()
        for endpoint in self.SEARCH_ENDPOINTS:
            try:
                async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
                    resp = await client.get(endpoint, params=params, headers=headers)
                if resp.status_code != 200:
                    logger.warning(f"[FanqieAppClient] 搜索端点 {endpoint} 状态码 {resp.status_code}")
                    continue
                data = (resp.json() or {}).get("data") or {}
                raw_list = data.get("ret_data") or []
                books: List[Dict[str, Any]] = []
                for it in raw_list:
                    if not isinstance(it, dict) or not it.get("book_id"):
                        continue
                    # 仅保留小说（genre == "0"），过滤有声书(4/6)与漫画(905)
                    if str(it.get("genre", "0")) not in ("0", ""):
                        continue
                    bid = str(it.get("book_id"))
                    item = {
                        "book_id": bid,
                        "title": it.get("title") or it.get("book_name") or "",
                        "author": (it.get("author") or "").strip(),
                        "category": it.get("category") or "",
                        "status": "完本" if str(it.get("creation_status")) == "0" else "连载中",
                        "score": str(it.get("score") or ""),
                        "cover_url": normalize_cover_url(it.get("thumb_url") or ""),
                        "abstract": it.get("abstract") or "",
                        # 搜索接口若下发字数/在读就映射（不同版本字段名不一）；
                        # 没下发保持 0，由搜索层走详情接口补齐，补不到前端明示源站未提供
                        "word_count": int(it.get("word_number") or it.get("word_count") or 0) if str(it.get("word_number") or it.get("word_count") or "").isdigit() else 0,
                        "read_count": int(it.get("read_count") or 0) if str(it.get("read_count") or "").isdigit() else 0,
                        "chapter_count": int(it.get("chapter_count") or 0) if str(it.get("chapter_count") or "").isdigit() else 0,
                        "offline_available": False,
                    }
                    # 若宿主机离线库已缓存该书，顺手补齐精确字数/在读/章数/评分/封面
                    manifest = self.get_offline_book_manifest(bid)
                    if manifest and manifest.get("directory", {}).get("book"):
                        bm = manifest["directory"]["book"]
                        if bm.get("title"):
                            item["title"] = bm["title"]
                        try:
                            item["word_count"] = int(bm.get("word_number") or 0)
                        except (ValueError, TypeError):
                            item["word_count"] = 0
                        try:
                            item["read_count"] = int(bm.get("read_count") or 0)
                        except (ValueError, TypeError):
                            item["read_count"] = 0
                        item["chapter_count"] = int(bm.get("chapter_count") or 0)
                        if bm.get("score"):
                            item["score"] = str(bm["score"])
                        if bm.get("cover_url"):
                            item["cover_url"] = normalize_cover_url(bm["cover_url"])
                        item["offline_available"] = True
                    books.append(item)
                return books
            except Exception as e:
                logger.warning(f"[FanqieAppClient] 搜索端点 {endpoint} 异常: {e}")
        return []

    async def search_books(self, keyword: str, offset: int = 0, limit: int = 20) -> List[Dict[str, Any]]:
        """App 端关键词搜索（书名 / 作者名均可），仅保留小说，并发聚合至 limit 条。"""
        import asyncio
        kw = (keyword or "").strip()
        if not kw:
            return []
        # 因为会过滤有声书/漫画，多拉 1 页确保补满 limit 条纯小说
        pages = max(2, min(4, (limit + 9) // 10 + 1))
        batches = await asyncio.gather(
            *[self._search_books_page(kw, offset=offset + i * 10, limit=10) for i in range(pages)],
            return_exceptions=True,
        )
        seen: set[str] = set()
        merged: List[Dict[str, Any]] = []
        for batch in batches:
            if not isinstance(batch, list):
                continue
            for b in batch:
                bid = b["book_id"]
                if bid not in seen:
                    seen.add(bid)
                    merged.append(b)
                    if len(merged) >= limit:
                        return merged
        return merged

    async def search_by_author(self, author: str, max_pages: int = 3) -> List[Dict[str, Any]]:
        """按作者名精确检索：分页拉取 App 搜索结果，只保留作者名完全匹配的书。"""
        target = (author or "").strip()
        seen: Dict[str, Dict[str, Any]] = {}
        for page in range(max_pages):
            batch = await self.search_books(target, offset=page * 10, limit=10)
            if not batch:
                break
            for b in batch:
                if b["author"] == target:
                    seen.setdefault(b["book_id"], b)
            if len(batch) < 10:
                break
        return list(seen.values())

    # ──────────────────────────────────────────────────────────────────────────
    # 3.6 App 端短故事频道（真实上游：new_category/book_list，gender=1）
    # ──────────────────────────────────────────────────────────────────────────

    SHORT_STORY_LIST_ENDPOINTS = (
        "https://novel.snssdk.com/api/novel/channel/homepage/new_category/book_list/v1/",
        "https://api-lf.fanqiesdk.com/api/novel/channel/homepage/new_category/book_list/v1/",
    )

    async def fetch_short_story_page(
        self, category_id: int, offset: int = 0, limit: int = 30
    ) -> Dict[str, Any]:
        """拉取短故事频道一页（只返回 genre=8 的短故事）。

        实测事实（2026-12-08）：
        - App 短故事频道走 `new_category/book_list/v1`，`gender=1` 是短故事口径，
          与长篇的男/女频（1/0）不是同一套枚举；
        - `category_id` 为短故事真实标签 ID（如 1379 婚姻家庭、1381 男生生活）；
        - 返回条目 `genre=8`，`read_count` 通常为空（平台未下发），不能拿 0 冒充在读；
        - 单页 `limit` 最大实测可到 100。
        """
        params = {
            **self._get_app_query_params(),
            "gender": "1",
            "category_id": str(int(category_id)),
            "offset": str(max(int(offset or 0), 0)),
            "limit": str(max(min(int(limit or 30), 100), 1)),
        }
        headers = self._get_headers()
        last_error: Optional[Exception] = None
        for endpoint in self.SHORT_STORY_LIST_ENDPOINTS:
            try:
                async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
                    resp = await client.get(endpoint, params=params, headers=headers)
                if resp.status_code != 200:
                    last_error = RuntimeError(f"HTTP {resp.status_code}")
                    continue
                payload = resp.json() or {}
                if payload.get("code") not in (0, None):
                    last_error = RuntimeError(str(payload.get("message") or "upstream_error"))
                    continue
                data = payload.get("data") or {}
                raw_items = data.get("data") or []
                items = [
                    it for it in raw_items
                    if isinstance(it, dict) and str(it.get("genre", "")) == "8"
                ]
                return {
                    "items": items,
                    "has_more": bool(data.get("has_more")),
                    "category_desc": str(data.get("category_desc") or ""),
                    "raw_count": len(raw_items),
                }
            except Exception as exc:
                last_error = exc
                logger.warning(f"[FanqieAppClient] 短故事端点 {endpoint} 异常: {exc}")
        logger.warning(
            f"[FanqieAppClient] 短故事频道拉取失败 (category_id={category_id}): {last_error}"
        )
        return {"items": [], "has_more": False, "category_desc": "", "raw_count": 0}

    # ──────────────────────────────────────────────────────────────────────────
    # 4. 正文获取与段落提取
    # ──────────────────────────────────────────────────────────────────────────

    def parse_chapter_paragraphs(self, raw_content: str) -> List[Dict[str, Any]]:
        """将包含 <p idx="0"> 的 XML/HTML 或纯文本解析为结构化段落列表"""
        paragraphs: List[Dict[str, Any]] = []
        if not raw_content:
            return paragraphs

        # 匹配 <p idx="0">段落正文</p>
        p_pattern = re.compile(r'<p\s+idx=["\']?(\d+)["\']?[^>]*>(.*?)</p>', re.DOTALL | re.IGNORECASE)
        matches = list(p_pattern.finditer(raw_content))

        if matches:
            for m in matches:
                idx = int(m.group(1))
                text = m.group(2).strip()
                # 剔除内嵌 html 标签与实体
                text = re.sub(r"<[^>]+>", "", text)
                text = text.replace("&quot;", '"').replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
                if text:
                    paragraphs.append({"index": idx, "text": text})
        else:
            # 纯文本分割兜底
            lines = [line.strip() for line in raw_content.splitlines() if line.strip()]
            for idx, line in enumerate(lines):
                paragraphs.append({"index": idx, "text": line})

        return paragraphs


# 全局单例
fanqie_app_client = FanqieAppClient()
