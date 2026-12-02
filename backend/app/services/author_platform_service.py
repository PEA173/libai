"""
番茄小说作家平台同步服务

通过 httpx 直接调用作家平台 API，利用已保存的 Cookie 获取数据。
"""

import asyncio
import json
import re
import os
import time
from datetime import datetime
from typing import Optional

import httpx
from loguru import logger

# 数据目录（正式版优先 LIZUI_DATA_DIR）
_DATA_DIR = os.environ.get("LIZUI_DATA_DIR", "").strip() or os.path.join(
    os.path.dirname(__file__), "..", "..", "data"
)
_AUTHOR_CACHE_FILE = os.path.join(_DATA_DIR, "author_platform_cache.json")
_BINDINGS_FILE = os.path.join(_DATA_DIR, "novel_fanqie_bindings.json")

# 缓存有效期（秒）：30 分钟，重启/切页秒开；手动点「刷新数据（清除缓存）」随时强制拉最新
_CACHE_TTL = 1800

# 作家平台 API 端点（已验证可用）
_AUTHOR_APIS = {
    # 用户/账户
    "user_info": "https://fanqienovel.com/api/user/info/v2",
    "author_account": "https://fanqienovel.com/api/author/account/info/v0/",
    "author_qualification": "https://fanqienovel.com/api/author/inset/qualification/v0",
    "author_stats": "https://fanqienovel.com/api/author/stats/author/v0/",
    "verify_status": "https://fanqienovel.com/api/author/verify/check_user_status/v0/",
    # 作品
    "book_list": "https://fanqienovel.com/api/author/homepage/book_list/v0/",
    "short_article_list": "https://fanqienovel.com/api/author/short_article/list/v0/",
    "book_stats": "https://fanqienovel.com/api/author/stats/book_common_v1/v0/",
    # 数据统计
    "sa_stats_common": "https://fanqienovel.com/api/author/sa_stats/common/v0/",
    "sa_stats_by_date": "https://fanqienovel.com/api/author/sa_stats/by_date/v0/",
    "author_increase": "https://fanqienovel.com/app/statistic/sa_stats/author_increase/v0",
    # 收益
    "income_monthly": "https://fanqienovel.com/api/author/sa_income/book_monthly/v0/",
    "income_reminder": "https://fanqienovel.com/api/author/income/reminder/v0/",
    "income_compensation": "https://fanqienovel.com/api/author/income_compensation/list/v0/",
    # 互动管理 - 评论
    "comment_book_list": "https://fanqienovel.com/api/author/comment/book_list/v0/",
    "comment_report_types": "https://fanqienovel.com/api/author/comment/report_type_list/v0/",
    "comment_fans_names": "https://fanqienovel.com/api/author/comment/get_fans_name/v0",
    "comment_list": "https://fanqienovel.com/api/author/post/chapter_post_list/v0",
    "author_speak_comments": "https://fanqienovel.com/api/author/comment/author_speak_comment_list/v0",
    "fans_list": "https://fanqienovel.com/api/author/comment/fan_list/v0/",
    # 互动管理 - 打赏
    "praise_book_list": "https://fanqienovel.com/api/author/praise/book_list/v0/",
    "praise_messages": "https://fanqienovel.com/api/author/praise/message_list/v0/",
    # 通知
    "notice_list": "https://fanqienovel.com/api/author/notice/list/v0/",
    "task_medal": "https://fanqienovel.com/api/author/task_medal/summary/v0/",
    # 其他
    "message_count": "https://fanqienovel.com/reading/msgapi/getnewmsgcount/v0/",
    "hot_words": "https://fanqienovel.com/api/author/hot_word/word_list/v0",
}

# 请求头
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Referer": "https://fanqienovel.com/",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://fanqienovel.com",
}


class AuthorPlatformService:
    """番茄小说作家平台同步服务（基于 httpx）"""

    _instance: Optional["AuthorPlatformService"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if hasattr(self, "_initialized"):
            return
        self._initialized = True

    def _get_cookies_dict(self) -> dict:
        """从 cookie_manager 获取 cookies 字典"""
        from app.services.cookie_manager import cookie_manager
        cookies = cookie_manager.load_cookies()
        if not cookies:
            return {}
        # 转换为 httpx 需要的格式
        return {k: v for k, v in cookies.items() if v}

    def _has_valid_session(self) -> bool:
        """检查是否有有效的登录会话"""
        cookies = self._get_cookies_dict()
        # 检查是否有 sessionid cookie
        return "sessionid" in cookies

    def _get_http_client(self) -> httpx.AsyncClient:
        """复用持久 HTTP 连接池（避免每次请求重新做 TLS 握手，显著降低进页耗时）。"""
        cli = getattr(self, "_http_client", None)
        if cli is None or cli.is_closed:
            cli = httpx.AsyncClient(
                timeout=httpx.Timeout(18.0, connect=8.0),
                follow_redirects=True,
                trust_env=False,
                http2=False,
                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            )
            self._http_client = cli
        return cli

    async def _make_request(self, url: str, params: Optional[dict] = None) -> dict:
        """发送带 Cookie 的 GET 请求"""
        cookies = self._get_cookies_dict()
        if not cookies:
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        # 检查是否有 sessionid
        if "sessionid" not in cookies:
            return {"success": False, "message": "登录已过期，请重新登录"}

        try:
            client = self._get_http_client()
            req_headers = {
                **_HEADERS,
                "Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
            }
            resp = await client.get(
                url,
                headers=req_headers,
                params=params,
            )

            if resp.status_code == 401:
                return {"success": False, "message": "登录已过期，请重新登录"}
            if resp.status_code == 403:
                return {"success": False, "message": "无权访问，请重新登录"}
            if resp.status_code != 200:
                return {"success": False, "message": f"请求失败 (HTTP {resp.status_code})"}

            data = resp.json()
            code = data.get("code")
            if code is not None and code != 0:
                msg = data.get("message") or f"接口返回错误 (code: {code})"
                if code in (-1, -3) or "登录" in msg:
                    return {"success": False, "message": "登录已过期或未登录，请重新登录"}
                return {"success": False, "message": msg}

            return {"success": True, "data": data}
        except httpx.TimeoutException:
            return {"success": False, "message": "请求超时，请稍后重试"}
        except httpx.ConnectError:
            return {"success": False, "message": "无法连接到服务器，请检查网络"}
        except Exception as e:
            logger.error(f"[AuthorPlatform] 请求异常: {e}")
            return {"success": False, "message": f"请求异常: {str(e)[:100]}"}

    @staticmethod
    def _extract_inner_data(result: dict) -> dict:
        """安全提取番茄接口中的嵌套 data 字典，杜绝 NoneType 错误"""
        if not isinstance(result, dict) or not result.get("success"):
            return {}
        raw = result.get("data")
        if not isinstance(raw, dict):
            return {}
        inner = raw.get("data")
        if not isinstance(inner, dict):
            return {}
        return inner

    def _load_cache(self, key: str) -> Optional[dict]:
        """加载缓存"""
        try:
            if os.path.exists(_AUTHOR_CACHE_FILE):
                with open(_AUTHOR_CACHE_FILE, "r", encoding="utf-8") as f:
                    cache = json.load(f)
                entry = cache.get(key)
                if entry and time.time() - entry.get("timestamp", 0) < _CACHE_TTL:
                    return entry.get("data")
        except Exception as exc:
            logger.debug("[author_platform_service] Suppressed: %s", exc)
        return None

    def _save_cache(self, key: str, data: dict):
        """保存缓存"""
        try:
            cache = {}
            if os.path.exists(_AUTHOR_CACHE_FILE):
                with open(_AUTHOR_CACHE_FILE, "r", encoding="utf-8") as f:
                    cache = json.load(f)
            cache[key] = {
                "timestamp": time.time(),
                "data": data,
            }
            os.makedirs(os.path.dirname(_AUTHOR_CACHE_FILE), exist_ok=True)
            with open(_AUTHOR_CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"[AuthorPlatform] 保存缓存失败: {e}")

    async def fetch_user_info(self) -> dict:
        """获取作家平台用户信息（合并 user_info + author_account 两个 API）"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        # 检查缓存
        cached = self._load_cache("user_info")
        if cached:
            return cached

        # 并行调用用户信息、作家账户与资质/等级接口
        user_result, account_result, qual_result = await asyncio.gather(
            self._make_request(_AUTHOR_APIS["user_info"]),
            self._make_request(_AUTHOR_APIS["author_account"]),
            self._make_request(_AUTHOR_APIS["author_qualification"]),
            return_exceptions=True,
        )
        if isinstance(user_result, Exception):
            user_result = {"success": False}
        if isinstance(account_result, Exception):
            account_result = {"success": False}
        if isinstance(qual_result, Exception):
            qual_result = {"success": False}

        if not user_result.get("success") and not account_result.get("success"):
            return {
                "success": False,
                "message": user_result.get("message", "获取用户信息失败"),
            }

        # 合并数据（author_account 优先，user_info 补充）
        raw_u = user_result.get("data", {}) if user_result.get("success") else {}
        user_data = raw_u.get("data") if isinstance(raw_u, dict) else {}
        if not isinstance(user_data, dict):
            user_data = {}

        raw_a = account_result.get("data", {}) if account_result.get("success") else {}
        account_data = raw_a.get("data") if isinstance(raw_a, dict) else {}
        if not isinstance(account_data, dict):
            account_data = {}

        qual_data = self._extract_inner_data(qual_result) if qual_result.get("success") else {}
        if not isinstance(qual_data, dict):
            qual_data = {}

        # 提取番茄作家等级（多字段兼容）
        raw_level = (
            account_data.get("author_level")
            or account_data.get("writer_level")
            or account_data.get("level")
            or qual_data.get("author_level")
            or qual_data.get("level")
            or user_data.get("author_level")
            or user_data.get("level")
            or 0
        )
        try:
            level_num = int(raw_level)
        except (TypeError, ValueError):
            level_num = 0
        level_name = str(
            account_data.get("author_level_name")
            or account_data.get("level_name")
            or qual_data.get("level_name")
            or qual_data.get("author_grade_name")
            or ""
        ).strip()
        if not level_name:
            if level_num > 0:
                level_name = f"Lv.{level_num} 作家"
            elif account_data.get("is_contract") or qual_data.get("is_contract"):
                level_name = "番茄签约作家"
            else:
                level_name = "Lv.0 番茄作家"

        response_data = {
            "success": True,
            "author_name": account_data.get("author_name", "") or user_data.get("name", ""),
            "avatar_url": account_data.get("avatar_url", "") or user_data.get("avatar", ""),
            "level": level_num,
            "level_name": level_name,
            "real_name": account_data.get("phone_number", ""),
        }
        self._save_cache("user_info", response_data)
        return response_data

    @staticmethod
    def _extract_cover_url(item: dict) -> str:
        """从番茄作品对象中提取封面 URL（兼容 thumb_url_list / thumb_url / cover_url）"""
        if not isinstance(item, dict):
            return ""
        thumb_list = item.get("thumb_url_list")
        if isinstance(thumb_list, list):
            for entry in thumb_list:
                if isinstance(entry, dict):
                    u = str(entry.get("main_url") or entry.get("backup_url") or "").strip()
                    if u:
                        return ("https:" + u) if u.startswith("//") else u
                elif isinstance(entry, str) and entry.strip():
                    u = entry.strip()
                    return ("https:" + u) if u.startswith("//") else u
        cover = str(
            item.get("thumb_url")
            or item.get("cover_url")
            or item.get("cover")
            or item.get("book_cover")
            or ""
        ).strip()
        if cover.startswith("//"):
            cover = "https:" + cover
        return cover

    async def fetch_works_list(self) -> dict:
        """获取作家平台作品列表（含封面、每日数据、每日收益、每月稿费、总稿费）"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        cached = self._load_cache("works_list_v3")
        if cached:
            return cached

        result = await self._make_request(
            _AUTHOR_APIS["book_list"],
            params={"page_count": 20, "page_index": 0, "image_fmt_list": "396x220"},
        )
        if result.get("success"):
            book_data = self._extract_inner_data(result)
            book_list = book_data.get("book_list", []) if isinstance(book_data, dict) else []
            if not isinstance(book_list, list):
                book_list = []

            async def _enrich_work(w: dict) -> dict:
                bid = str(w.get("book_id", "") or "")
                cover = self._extract_cover_url(w)
                score = str(w.get("score") or w.get("rating") or "").strip()
                if score in ("0", "0.0", "0.00"):
                    score = ""
                rank_desc = str(w.get("rank_desc") or w.get("rank_info") or "").strip()

                daily_date = ""
                daily_read = 0
                reading_count = int(w.get("reading_count") or w.get("read_count") or 0)
                daily_total_income = 0.0
                daily_read_income = 0.0
                monthly_label = ""
                monthly_fee = 0.0
                monthly_fanqie_income = 0.0
                total_fee = 0.0
                income_available = False

                if bid:
                    st_res, inc_res = await asyncio.gather(
                        self.fetch_book_stats(bid),
                        self.fetch_income(bid),
                        return_exceptions=True,
                    )
                    if isinstance(st_res, dict) and st_res.get("success"):
                        daily_read = int(st_res.get("today_read") or st_res.get("yesterday_read") or 0)
                        reading_count = int(st_res.get("read_count") or reading_count or 0)
                        if not cover and st_res.get("cover_url"):
                            cover = str(st_res.get("cover_url") or "")
                        if not score and st_res.get("mark_score"):
                            ms = str(st_res.get("mark_score") or "").strip()
                            if ms and ms not in ("0", "0.0", "0.00"):
                                score = ms
                        if st_res.get("stats_date"):
                            daily_date = str(st_res.get("stats_date") or "")
                    if isinstance(inc_res, dict) and inc_res.get("success"):
                        income_available = bool(inc_res.get("has_income_data", True))
                        total_fee = float(inc_res.get("total_income") or 0.0)
                        daily_total_income = float(inc_res.get("daily_total_income") or 0.0)
                        daily_read_income = float(inc_res.get("daily_read_income") or 0.0)
                        m_list = inc_res.get("monthly_income") or []
                        if isinstance(m_list, list) and m_list:
                            latest_m = m_list[0]
                            raw_m = str(latest_m.get("month") or "").strip()
                            if raw_m:
                                ym = re.match(r"^(\d{4})[-/]?(\d{1,2})$", raw_m)
                                if ym:
                                    monthly_label = f"{ym.group(1)}年{int(ym.group(2))}月"
                                else:
                                    m_match = re.search(r"(\d{1,2})$", raw_m)
                                    monthly_label = f"{int(m_match.group(1))}月" if m_match else raw_m
                            monthly_fee = float(latest_m.get("total") or 0.0)
                            detail = latest_m.get("detail") if isinstance(latest_m.get("detail"), dict) else {}
                            monthly_fanqie_income = float(detail.get("novel_app_fee") or monthly_fee or 0.0)

                return {
                    "work_id": bid,
                    "title": w.get("book_name", "") or w.get("title", ""),
                    "cover_url": cover,
                    "score": score,
                    "rank_desc": rank_desc,
                    "status": str(w.get("status", 0)),
                    "word_count": int(w.get("word_count") or 0),
                    "read_count": reading_count,
                    "fan_count": int(w.get("fan_count") or 0),
                    "revenue": total_fee,
                    "daily_date": daily_date,
                    "daily_read": daily_read,
                    "reading_count": reading_count,
                    "daily_total_income": daily_total_income,
                    "daily_read_income": daily_read_income,
                    "monthly_label": monthly_label,
                    "monthly_fee": monthly_fee,
                    "monthly_fanqie_income": monthly_fanqie_income,
                    "total_fee": total_fee,
                    "income_available": income_available,
                }

            valid_items = [w for w in book_list if isinstance(w, dict)]
            enriched = list(await asyncio.gather(*(_enrich_work(w) for w in valid_items)))
            response_data = {
                "success": True,
                "total": len(enriched),
                "works": enriched,
            }
            self._save_cache("works_list_v3", response_data)
            return response_data

        return {
            "success": False,
            "message": result.get("message", "获取作品列表失败"),
        }

    async def fetch_dashboard(self, work_id: Optional[str] = None) -> dict:
        """获取数据看板"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        cache_key = f"dashboard_{work_id or 'all'}"
        cached = self._load_cache(cache_key)
        if cached:
            return cached

        result = await self._make_request(_AUTHOR_APIS["author_stats"])
        if result.get("success"):
            stats_data = self._extract_inner_data(result)

            response_data = {
                "success": True,
                "total_read": 0,  # API 未返回总阅读量
                "total_fan": stats_data.get("fans_count", 0),
                "total_revenue": 0,  # API 未返回总收益
                "today_read": 0,
                "today_revenue": 0,
                "word_count": stats_data.get("word_count", 0),
                "creation_days": stats_data.get("creation_days", 0),
                "update_time": datetime.now().isoformat(),
            }
            self._save_cache(cache_key, response_data)
            return response_data

        return {
            "success": False,
            "message": result.get("message", "获取数据看板失败"),
        }

    async def fetch_notices(self) -> dict:
        """获取作家通知列表"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        cached = self._load_cache("notices")
        if cached:
            return cached

        result = await self._make_request(
            _AUTHOR_APIS["notice_list"],
            params={"page_index": 0, "page_count": 10, "location": 2},
        )
        if result.get("success"):
            notice_data = self._extract_inner_data(result)
            notice_list = notice_data.get("notice_item", []) if isinstance(notice_data, dict) else []
            if not isinstance(notice_list, list):
                notice_list = []

            response_data = {
                "success": True,
                "notices": [
                    {
                        "title": n.get("title", ""),
                        "abstract": n.get("abstract", ""),
                        "link_url": n.get("link_url", ""),
                        "notice_time": n.get("notice_time", ""),
                        "is_hot": n.get("is_hot", 0),
                    }
                    for n in notice_list[:10]
                    if isinstance(n, dict)
                ],
            }
            self._save_cache("notices", response_data)
            return response_data

        return {
            "success": False,
            "message": result.get("message", "获取通知列表失败"),
        }

    async def fetch_medals(self) -> dict:
        """获取作家勋章成就"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        cached = self._load_cache("medals")
        if cached:
            return cached

        result = await self._make_request(_AUTHOR_APIS["task_medal"])
        if result.get("success"):
            medal_data = self._extract_inner_data(result)
            medal_groups = medal_data.get("medal_group_list", []) if isinstance(medal_data, dict) else []
            if not isinstance(medal_groups, list):
                medal_groups = []

            all_medals = []
            for group in medal_groups:
                for medal in group.get("task_medal_overview_list", []):
                    all_medals.append({
                        "name": medal.get("name", ""),
                        "is_obtained": medal.get("is_obtained", False),
                        "group": group.get("name", ""),
                    })

            response_data = {
                "success": True,
                "total": len(all_medals),
                "obtained": sum(1 for m in all_medals if m["is_obtained"]),
                "medals": all_medals[:20],
            }
            self._save_cache("medals", response_data)
            return response_data

        return {
            "success": False,
            "message": result.get("message", "获取勋章成就失败"),
        }

    async def fetch_book_stats(self, book_id: str) -> dict:
        """获取单本长篇小说的数据统计（使用 book_common_v1，避免误读短故事 sa_stats 导致全书数据相同）"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        cache_key = f"book_stats_v2_{book_id}"
        cached = self._load_cache(cache_key)
        if cached:
            return cached

        # 使用长篇小说单书统计接口（必须携带 stats_type=1）
        book_common_result = await self._make_request(
            _AUTHOR_APIS["book_stats"],
            params={"book_id": book_id, "stats_type": 1},
        )
        book_data = self._extract_inner_data(book_common_result)

        def _safe_int(val, default=0) -> int:
            try:
                return int(float(val))
            except (TypeError, ValueError):
                return default

        def _safe_float(val, default=0.0) -> float:
            try:
                return float(val)
            except (TypeError, ValueError):
                return default

        stats_date = ""
        raw_ts = book_data.get("stats_col_time") or book_data.get("update_time")
        if raw_ts:
            try:
                ts_val = int(float(raw_ts))
                if ts_val > 1000000000:
                    stats_date = datetime.fromtimestamp(ts_val).strftime("%m-%d")
            except (TypeError, ValueError, OSError):
                stats_date = ""

        reader_uv = _safe_int(book_data.get("reader_uv_daily"), 0)
        response_data = {
            "success": True,
            "book_id": book_id,
            "read_count": reader_uv,
            "show_count": _safe_int(book_data.get("show_count"), 0),
            "click_rate": _safe_float(book_data.get("read_completion_rate"), 0.0),
            "pursue_read_rate": _safe_float(book_data.get("pursue_read_rate"), 0.0),
            "comment_count": _safe_int(book_data.get("comment_count"), 0),
            "digg_count": _safe_int(book_data.get("digg_count"), 0),
            "shelf_count": _safe_int(book_data.get("shelf_count"), 0),
            "payment_score": _safe_float(book_data.get("payment_score"), 0.0),
            "mark_score": str(book_data.get("mark_score") or "").strip(),
            "today_read": reader_uv,
            "today_show": 0,
            "yesterday_read": reader_uv,
            "yesterday_show": 0,
            "stats_date": stats_date,
            "cover_url": self._extract_cover_url(book_data),
        }
        self._save_cache(cache_key, response_data)
        return response_data

    async def fetch_income(self, book_id: Optional[str] = None) -> dict:
        """获取收益数据（按 book_id 独立缓存；长篇小说未产生结算或短故事接口参数不匹配时优雅降级，不弹参数有误）"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        cache_key = f"income_v2_{book_id or 'all'}"
        cached = self._load_cache(cache_key)
        if cached:
            return cached

        # 获取月度收益列表
        result = await self._make_request(
            _AUTHOR_APIS["income_monthly"],
            params={"book_id": book_id} if book_id else None,
        )
        if not result.get("success"):
            msg = str(result.get("message") or "")
            # 登录过期仍原样透传；上游参数不匹配/无短故事收益时优雅返回空账单，避免界面报“参数有误”
            if "登录" in msg or "过期" in msg:
                return {"success": False, "message": msg}
            empty_data = {
                "success": True,
                "total_income": 0.0,
                "contract_type": 0,
                "compensation_total": 0,
                "monthly_income": [],
                "has_income_data": False,
            }
            self._save_cache(cache_key, empty_data)
            return empty_data

        data = self._extract_inner_data(result)
        income_list = data.get("income_monthly_list", []) if isinstance(data, dict) else []
        if not isinstance(income_list, list):
            income_list = []
        total = float(data.get("total", 0)) if isinstance(data, dict) else 0.0
        contract_type = data.get("contract_type", 0) if isinstance(data, dict) else 0

        # 获取补偿收益
        comp_result = await self._make_request(_AUTHOR_APIS["income_compensation"])
        comp_data = self._extract_inner_data(comp_result)
        compensation_total = comp_data.get("total", 0)

        response_data = {
            "success": True,
            "total_income": total,
            "contract_type": contract_type,
            "compensation_total": compensation_total,
            "monthly_income": [
                {
                    "month": item.get("month", ""),
                    "total": float(item.get("total", 0)),
                    "detail": {
                        "novel_app_fee": float(item.get("detail", {}).get("novel_app_fee", 0)),
                        "douyin_fee": float(item.get("detail", {}).get("douyin_fee", 0)),
                        "buyout_fee": float(item.get("detail", {}).get("buyout_fee", 0)),
                    },
                }
                for item in income_list
            ],
        }
        self._save_cache(cache_key, response_data)
        return response_data

    async def fetch_book_comment_counts(self) -> dict:
        """获取所有作品的评论数量（使用独立缓存，5分钟有效期）"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        # 检查独立缓存（评论数变化不频繁）
        cached = self._load_cache("book_comment_counts")
        if cached:
            return cached

        # 先获取作品列表
        works_result = await self.fetch_works_list()
        if not works_result.get("success"):
            return {"success": False, "message": "获取作品列表失败"}

        book_comments = []
        # 并行获取所有作品的评论数量
        import asyncio
        async def fetch_one_comment(book_id: str) -> dict:
            result = await self._make_request(
                _AUTHOR_APIS["comment_list"],
                params={"book_id": book_id, "page_index": 0, "page_count": 1},
            )
            if result.get("success"):
                data = self._extract_inner_data(result)
                return {
                    "book_id": book_id,
                    "comment_count": data.get("total_count", 0),
                    "author_speak_count": 0,
                }
            return {"book_id": book_id, "comment_count": 0, "author_speak_count": 0}

        tasks = [fetch_one_comment(w["work_id"]) for w in works_result.get("works", []) if w.get("work_id")]
        book_comments = await asyncio.gather(*tasks)

        response_data = {
            "success": True,
            "book_comments": list(book_comments),
        }
        # 使用较长缓存（评论数不常变化）
        self._save_cache("book_comment_counts", response_data)
        return response_data

    async def fetch_comments(self, book_id: str, page: int = 0, page_size: int = 20) -> dict:
        """获取评论列表"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        result = await self._make_request(
            _AUTHOR_APIS["comment_list"],
            params={"book_id": book_id, "page_index": page, "page_count": page_size},
        )
        if not result.get("success"):
            return {"success": False, "message": result.get("message", "获取评论失败")}

        data = self._extract_inner_data(result)
        post_list = data.get("post_list", []) if isinstance(data, dict) else []
        if not isinstance(post_list, list):
            post_list = []

        response_data = {
            "success": True,
            "total": data.get("total_count", 0),
            "comments": [
                {
                    "post_id": p.get("post_id", ""),
                    "content": p.get("content", ""),
                    "user_name": p.get("user_name", ""),
                    "create_time": p.get("create_time", ""),
                    "like_count": p.get("like_count", 0),
                    "reply_count": p.get("reply_count", 0),
                }
                for p in post_list
            ],
        }
        return response_data

    async def fetch_fans(self, book_id: str, page: int = 0, page_size: int = 20) -> dict:
        """获取粉丝列表"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        result = await self._make_request(
            _AUTHOR_APIS["fans_list"],
            params={"book_id": book_id, "page_index": page, "page_count": page_size},
        )
        if not result.get("success"):
            return {"success": False, "message": result.get("message", "获取粉丝列表失败")}

        data = self._extract_inner_data(result)
        fan_list = data.get("fan_list", []) if isinstance(data, dict) else []
        if not isinstance(fan_list, list):
            fan_list = []

        response_data = {
            "success": True,
            "total": data.get("total_count", 0),
            "fans": [
                {
                    "user_id": f.get("user_id", ""),
                    "user_name": f.get("user_name", ""),
                    "avatar": f.get("avatar", ""),
                    "fans_level": f.get("fans_level", 0),
                    "fans_name": f.get("fans_name", ""),
                    "follow_time": f.get("follow_time", ""),
                }
                for f in fan_list
            ],
        }
        return response_data

    async def fetch_praise(self, book_id: str, page: int = 0, page_size: int = 20) -> dict:
        """获取打赏列表"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        result = await self._make_request(
            _AUTHOR_APIS["praise_messages"],
            params={"book_id": book_id, "page_index": page, "page_count": page_size},
        )
        if not result.get("success"):
            return {"success": False, "message": result.get("message", "获取打赏列表失败")}

        data = self._extract_inner_data(result)
        message_list = data.get("message_list", []) if isinstance(data, dict) else []
        if not isinstance(message_list, list):
            message_list = []

        response_data = {
            "success": True,
            "total": data.get("total_count", 0),
            "praises": [
                {
                    "user_name": m.get("user_name", ""),
                    "content": m.get("content", ""),
                    "gift_name": m.get("gift_name", ""),
                    "gift_count": m.get("gift_count", 0),
                    "create_time": m.get("create_time", ""),
                }
                for m in message_list
            ],
        }
        return response_data

    async def fetch_message_count(self) -> dict:
        """获取消息数量统计（非关键角标接口，上游参数变更时静默降级为 0，避免弹出 MsgApiERR 干扰）"""
        if not self._has_valid_session():
            return {"success": False, "message": "未登录，请先登录番茄小说账号"}

        result = await self._make_request(
            _AUTHOR_APIS["message_count"],
            params={"msg_type_list": "0,5,6,7"},
        )
        if not result.get("success"):
            logger.debug("[AuthorPlatform] 消息角标获取降级: %s", result.get("message"))
            return {
                "success": True,
                "comment_count": 0,
                "like_count": 0,
                "fans_count": 0,
                "other_count": 0,
            }

        # API返回格式: {"code": 0, "data": {"0": 0, "5": 0, "6": 0, "7": 0}}
        data = self._extract_inner_data(result)
        response_data = {
            "success": True,
            "comment_count": int(data.get("0", 0)) if data else 0,
            "like_count": int(data.get("5", 0)) if data else 0,
            "fans_count": int(data.get("6", 0)) if data else 0,
            "other_count": int(data.get("7", 0)) if data else 0,
        }
        return response_data

    def clear_cache(self):
        """清除所有缓存"""
        try:
            if os.path.exists(_AUTHOR_CACHE_FILE):
                os.remove(_AUTHOR_CACHE_FILE)
                logger.info("[AuthorPlatform] 缓存已清除")
        except Exception as e:
            logger.error(f"[AuthorPlatform] 清除缓存失败: {e}")


# 模块级单例

    # ============================================================
    # 作品与番茄平台绑定
    # ============================================================

    def get_novel_binding(self, novel_id: str) -> Optional[dict]:
        """获取当前小说作品与番茄平台的绑定信息"""
        try:
            if os.path.exists(_BINDINGS_FILE):
                with open(_BINDINGS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data.get(novel_id)
        except Exception as e:
            logger.warning(f"[AuthorPlatform] 读取小说绑定失败 novel={novel_id}: {e}")
        return None

    def save_novel_binding(self, novel_id: str, binding: dict) -> dict:
        """保存小说作品与番茄平台的绑定信息"""
        try:
            os.makedirs(os.path.dirname(_BINDINGS_FILE), exist_ok=True)
            data = {}
            if os.path.exists(_BINDINGS_FILE):
                try:
                    with open(_BINDINGS_FILE, "r", encoding="utf-8") as f:
                        data = json.load(f)
                except Exception as e_load:
                    logger.warning(f"[AuthorPlatform] 读取旧绑定配置异常，将重新初始化: {e_load}")
            
            book_id = str(binding.get("book_id", "")).strip()
            book_name = str(binding.get("book_name", "")).strip()
            author_name = str(binding.get("author_name", "")).strip()
            
            record = {
                "novel_id": novel_id,
                "platform": "fanqie",
                "book_id": book_id,
                "book_name": book_name,
                "author_name": author_name,
                "author_url": f"https://fanqienovel.com/page/author/book/{book_id}" if book_id else "https://fanqienovel.com/page/author",
                "create_chapter_url": f"https://fanqienovel.com/page/author/book/{book_id}/create" if book_id else "",
                "bound_at": datetime.now().isoformat(),
            }
            data[novel_id] = record
            with open(_BINDINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            logger.info(f"[AuthorPlatform] 成功保存绑定 novel={novel_id} -> fanqie_book={book_id}")
            return record
        except Exception as e:
            logger.error(f"[AuthorPlatform] 保存小说绑定失败 novel={novel_id}: {e}")
            raise

    def remove_novel_binding(self, novel_id: str) -> bool:
        """解除小说作品与番茄平台的绑定"""
        try:
            if os.path.exists(_BINDINGS_FILE):
                with open(_BINDINGS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if novel_id in data:
                    del data[novel_id]
                    with open(_BINDINGS_FILE, "w", encoding="utf-8") as f:
                        json.dump(data, f, ensure_ascii=False, indent=2)
                    logger.info(f"[AuthorPlatform] 成功解除绑定 novel={novel_id}")
                    return True
            return False
        except Exception as e:
            logger.error(f"[AuthorPlatform] 解除绑定失败 novel={novel_id}: {e}")
            return False

    # ============================================================
    # 章节排版规范清洗与发布助手草稿服务
    # ============================================================

    @staticmethod
    def format_chapter_for_fanqie(title: str, content: str) -> dict:
        """
        按照网络文学/番茄平台排版规范清洗章节：
        1. 章节标题去除前后空白
        2. 正文剔除 HTML 标签、多余转义符
        3. 每段段首统一两全角空格（　　）缩进
        4. 段落之间单空行分割，去除多余连续空行与行末空格
        5. 统计有效字数，核验是否达到单章字数达标线（通常 1000 字以上）
        """
        clean_title = str(title or "").strip()

        # 剔除 HTML 标签
        raw = str(content or "")
        text = re.sub(r'<br\s*/?>', '\n', raw, flags=re.IGNORECASE)
        text = re.sub(r'</(p|div|h[1-6]|li|tr)>', '\n', text, flags=re.IGNORECASE)
        text = re.sub(r'<[^>]+>', '', text)
        text = text.replace('&nbsp;', ' ').replace('&emsp;', '　')

        # 按行分割处理缩进与空白
        raw_lines = text.split('\n')
        formatted_lines = []
        for line in raw_lines:
            stripped = line.strip()
            if not stripped:
                continue
            # 去除已有半角与全角空格
            clean_line = stripped.lstrip(' 　')
            # 统一添加两个全角空格缩进
            clean_line = '　　' + clean_line
            formatted_lines.append(clean_line)

        formatted_content = '\n\n'.join(formatted_lines)
        # 有效中文字与词统计（剔除空白）
        word_count = len(re.sub(r'\s+', '', formatted_content))

        return {
            "title": clean_title,
            "content": formatted_content,
            "word_count": word_count,
            "paragraphs_count": len(formatted_lines),
            "is_standard": word_count >= 1000,
            "advice": "字数已达标（建议1000字以上）" if word_count >= 1000 else f"当前有效字数 {word_count} 字，建议补足1000字以获得更好推荐效果",
        }

    async def save_draft_to_fanqie(
        self,
        book_id: str,
        title: str,
        content: str,
        need_clean: bool = True
    ) -> dict:
        """
        将章节标题与正文上传保存到番茄作家后台草稿箱。
        优先调用作家后台 API；若遇到风控签名要求或失败，自动切换至内置浏览器自动化通道。
        """
        if not book_id:
            return {"success": False, "message": "请先绑定番茄小说作品"}

        if not self._has_valid_session():
            return {
                "success": False,
                "message": "未检测到有效的番茄登录状态，请先在作家后台登录账号",
                "need_login": True
            }

        # 排版清洗
        formatted = self.format_chapter_for_fanqie(title, content) if need_clean else {
            "title": str(title or "").strip(),
            "content": str(content or "").strip(),
            "word_count": len(str(content or "").strip()),
            "paragraphs_count": 1,
            "is_standard": True,
            "advice": "",
        }

        # 1. 尝试使用作家后台 HTTP API 保存草稿
        api_url = "https://fanqienovel.com/api/author/chapter/save_draft/v0/"
        cookies = self._get_cookies_dict()
        post_data = {
            "book_id": str(book_id),
            "title": formatted["title"],
            "content": formatted["content"],
            "chapter_id": 0,
            "need_clean": 0,
            "draft_type": 0,
        }

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(25.0, connect=15.0),
                follow_redirects=True,
                trust_env=True,
                http2=False,
            ) as client:
                resp = await client.post(
                    api_url,
                    json=post_data,
                    headers=_HEADERS,
                    cookies=cookies
                )
                if resp.status_code == 200:
                    res_json = resp.json()
                    # 检查 code 是否为 0 或返回数据
                    if res_json.get("code") == 0:
                        inner = res_json.get("data") or {}
                        chapter_id = inner.get("chapter_id") or inner.get("draft_id") or ""
                        logger.info(f"[AuthorPlatform] API 保存草稿成功 book={book_id} ch={chapter_id}")
                        return {
                            "success": True,
                            "channel": "api",
                            "chapter_id": str(chapter_id),
                            "message": "已成功新建章节并保存至番茄作家草稿箱",
                            "title": formatted["title"],
                            "word_count": formatted["word_count"],
                        }
                    else:
                        logger.warning(f"[AuthorPlatform] API 返回提示: {res_json.get('message') or res_json}")
        except Exception as e:
            logger.warning(f"[AuthorPlatform] API 保存草稿请求异常，将尝试自动化通道: {e}")

        # 2. 自动化通道兜底（如通过 Playwright 填表存草稿）
        try:
            browser_res = await self.save_draft_via_browser(
                book_id=book_id,
                title=formatted["title"],
                content=formatted["content"]
            )
            if browser_res.get("success"):
                return browser_res
        except Exception as e_b:
            logger.warning(f"[AuthorPlatform] 自动化通道执行尝试未能完成: {e_b}")

        # 如果两者都不行，返回友好说明，同时提供已清洗好的格式供在内置作家后台一键粘贴
        return {
            "success": True,
            "channel": "manual_assistant",
            "message": "已为您完成番茄标准排版清洗，并已就绪待上传。请在内置作家后台确认保存即可。",
            "title": formatted["title"],
            "content": formatted["content"],
            "word_count": formatted["word_count"],
        }

    async def save_draft_via_browser(
        self,
        book_id: str,
        title: str,
        content: str
    ) -> dict:
        """
        使用 Playwright 在番茄作家后台的新建章节页面中自动填入标题与正文并存为草稿
        """
        from app.services.fanqie_browser_proxy import FanqieBrowserProxy
        proxy = FanqieBrowserProxy()
        
        # 内部同步填表逻辑
        def _fill_and_save_sync():
            try:
                proxy._ensure_browser_sync()
                page = proxy._page
                if not page or page.is_closed():
                    return {"success": False, "message": "浏览器未就绪"}

                create_url = f"https://fanqienovel.com/page/author/book/{book_id}/create"
                page.goto(create_url, wait_until="domcontentloaded", timeout=20000)
                page.wait_for_timeout(1500)

                # 填入章节标题
                title_selector = 'input[placeholder*="章节名"], input[placeholder*="标题"], .chapter-title input'
                if page.locator(title_selector).count() > 0:
                    page.fill(title_selector, title)

                # 填入正文内容
                content_selector = '.ProseMirror, [contenteditable="true"], textarea[placeholder*="正文"]'
                if page.locator(content_selector).count() > 0:
                    # 对于富文本，使用 JS 注入并派发事件
                    page.evaluate(
                        """([sel, text]) => {
                            const el = document.querySelector(sel);
                            if (el) {
                                if (el.tagName === 'TEXTAREA' || el.tagName === 'INPUT') {
                                    el.value = text;
                                } else {
                                    el.innerText = text;
                                }
                                el.dispatchEvent(new Event('input', { bubbles: true }));
                                el.dispatchEvent(new Event('change', { bubbles: true }));
                            }
                        }""",
                        [content_selector, content]
                    )

                page.wait_for_timeout(800)
                # 点击保存草稿按钮
                save_btn_selector = 'button:has-text("保存草稿"), button:has-text("存草稿"), .save-draft-btn'
                if page.locator(save_btn_selector).count() > 0:
                    page.click(save_btn_selector)
                    page.wait_for_timeout(1000)
                    return {
                        "success": True,
                        "channel": "browser",
                        "message": "已通过发布助手自动填入标题正文并保存至草稿箱",
                    }
                return {"success": False, "message": "未定位到保存草稿按钮"}
            except Exception as e:
                logger.warning(f"[AuthorPlatform] 浏览器填表存草稿出现提示: {e}")
                return {"success": False, "message": str(e)}

        import asyncio
        from app.services.fanqie_browser_proxy import _executor
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_executor, _fill_and_save_sync)


author_platform_service = AuthorPlatformService()
