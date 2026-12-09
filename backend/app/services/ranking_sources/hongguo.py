"""hongguo.py — 抖音集团短剧版权中心 / 红果短剧创作者中心（shortdramas.com）真实榜单与 IP 池适配器。

数据源（2026-11 实机抓包核验，无需反爬签名，只需创作者本人登录态 Cookie + 3 个固定头）：
1. 题材排行榜（GET /api/origin/cp/playlet/subject/ranking/list/v:version/）
   - subject_composite: 题材综合榜 (rank_type=1)
   - subject_supply:    题材供需榜 (rank_type=2)
   - subject_surge:     题材飙升榜 (rank_type=3)
2. 作品排行榜（GET /api/origin/cp/playlet/rank/list/v:version/）
   - hg_hot:     红果热播榜 (rank_channel=1, rank_type=1)
   - hg_good:    红果好评榜 (rank_channel=1, rank_type=2)
   - hg_reserve: 红果预约榜 (rank_channel=1, rank_type=3)
   - dy_hot:     抖音热播榜 (rank_channel=2, rank_type=1)
3. 番茄短剧 IP 申请池（GET /api/origin/cp/playlet/ip/list/v:version/）
   - ip_pool:    番茄短剧IP池（含中/老/青读者占比、IP 挑选次数、已上架短剧数、番茄原著 ID）
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.paths import DATA_DIR

logger = logging.getLogger(__name__)

BASE_ORIGIN = "https://www.shortdramas.com"
COOKIE_FILE = Path(DATA_DIR) / "shortdramas_cookie.txt"

_BASE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    ),
    "agw-js-conv": "str",
    "playlet-author-type": "2",
    "playlet-role-type": "1",
    "Referer": "https://www.shortdramas.com/page/datacenter/ranking?rank=5",
}

_GENRE_TYPE_MAP = {
    1: "真人剧",
    2: "漫剧",
    3: "AI剧",
    "1": "真人剧",
    "2": "漫剧",
    "3": "AI剧",
}

_LIST_CONFIG: Dict[str, Dict[str, Any]] = {
    "subject_composite": {"kind": "subject", "rank_type": 1, "name": "题材综合榜"},
    "subject_supply": {"kind": "subject", "rank_type": 2, "name": "题材供需榜"},
    "subject_surge": {"kind": "subject", "rank_type": 3, "name": "题材飙升榜"},
    "hg_hot": {"kind": "work", "rank_channel": 1, "rank_type": 1, "name": "红果热播榜"},
    "hg_good": {"kind": "work", "rank_channel": 1, "rank_type": 2, "name": "红果好评榜"},
    "hg_reserve": {"kind": "work", "rank_channel": 1, "rank_type": 3, "name": "红果预约榜"},
    "dy_hot": {"kind": "work", "rank_channel": 2, "rank_type": 1, "name": "抖音热播榜"},
    "ip_pool": {"kind": "ip_pool", "name": "番茄短剧IP池"},
}


class HongguoAuthRequiredError(RuntimeError):
    """未配置短剧创作者中心 Cookie 或登录态已过期"""


def load_cookie() -> str:
    try:
        if COOKIE_FILE.is_file():
            return COOKIE_FILE.read_text(encoding="utf-8").strip()
    except OSError as exc:
        logger.warning("[Hongguo] 读取 Cookie 失败: %s", exc)
    return ""


def save_cookie(cookie: str) -> None:
    cleaned = str(cookie or "").strip()
    COOKIE_FILE.parent.mkdir(parents=True, exist_ok=True)
    COOKIE_FILE.write_text(cleaned, encoding="utf-8")


def clear_cookie() -> None:
    try:
        if COOKIE_FILE.is_file():
            COOKIE_FILE.unlink()
    except OSError as exc:
        logger.warning("[Hongguo] 清理 Cookie 失败: %s", exc)


def get_auth_status() -> Dict[str, Any]:
    ck = load_cookie()
    return {
        "logged_in": bool(ck),
        "cookie_len": len(ck),
        "login_url": "https://www.shortdramas.com/page/datacenter/ranking?rank=5",
    }


def _request_json(path: str, params: Dict[str, Any], cookie: Optional[str] = None) -> Dict[str, Any]:
    ck = (cookie if cookie is not None else load_cookie()).strip()
    if not ck:
        raise HongguoAuthRequiredError("请先在「红果短剧」面板配置短剧创作者中心（shortdramas.com）登录 Cookie")
    headers = {**_BASE_HEADERS, "Cookie": ck}
    url = f"{BASE_ORIGIN}{path}"
    # 上游偶发 code=-100「服务器开小差了」/网络抖动：重试一次再判失败，
    # 避免一个榜单的瞬时抖动把整轮同步记成失败（2026-12-09 实测 dy_hot）。
    data: Any = None
    last_error: Optional[Exception] = None
    for attempt in range(2):
        try:
            with httpx.Client(timeout=httpx.Timeout(20.0, connect=10.0), trust_env=False) as client:
                resp = client.get(url, params=params, headers=headers)
                resp.raise_for_status()
                data = resp.json()
        except Exception as exc:  # noqa: BLE001 - 统一在下面按重试次数判失败
            last_error = exc
            data = None
        if isinstance(data, dict):
            if data.get("code") == -100 and attempt == 0:
                time.sleep(0.8)
                continue
            break
        if attempt == 0:
            time.sleep(0.8)
            continue
        break
    if not isinstance(data, dict):
        raise RuntimeError(f"短剧创作者中心请求失败: {last_error}")
    code = data.get("code")
    if code in (-3, -2, 401, 403, 10001):
        msg = str(data.get("message") or "登录态已过期")
        raise HongguoAuthRequiredError(f"短剧创作者中心未登录或 Cookie 已过期（{msg}），请重新登录后更新 Cookie")
    if code not in (0, None):
        raise RuntimeError(f"短剧创作者中心接口返回异常: code={code}, message={data.get('message')}")
    return data


def verify_cookie(cookie: str) -> Tuple[bool, str, int]:
    """校验用户传入的 shortdramas.com Cookie 是否有效，返回 (ok, message, sample_count)。"""
    try:
        payload = _request_json(
            "/api/origin/cp/playlet/subject/ranking/list/v:version/",
            {"rank_type": 1, "page_no": 1, "page_size": 10, "image_fmt": "160x214", "aid": 791322},
            cookie=cookie,
        )
        items = (payload.get("data") or {}).get("items") or []
        if not items:
            return False, "Cookie 校验未返回榜单数据，请确认已开通短剧创作者账号", 0
        return True, f"验证成功，已连通短剧创作者中心（检测到 {len(items)} 条题材榜样本）", len(items)
    except HongguoAuthRequiredError as exc:
        return False, str(exc), 0
    except Exception as exc:
        return False, f"连接短剧创作者中心失败：{exc}", 0


def _to_int(val: Any, default: int = 0) -> int:
    try:
        if val is None or val == "":
            return default
        if isinstance(val, (int, float)):
            return int(val)
        s = str(val).strip().replace(",", "")
        if s.endswith("万"):
            return int(float(s[:-1]) * 10000)
        if s.endswith("亿"):
            return int(float(s[:-1]) * 100000000)
        return int(float(s))
    except (ValueError, TypeError):
        return default


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val) if val not in (None, "") else default
    except (ValueError, TypeError):
        return default


def _fetch_subject_ranking(rank_type: int, board_name: str) -> List[Dict[str, Any]]:
    payload = _request_json(
        "/api/origin/cp/playlet/subject/ranking/list/v:version/",
        {"rank_type": rank_type, "page_no": 1, "page_size": 24, "image_fmt": "160x214", "aid": 791322},
    )
    items = (payload.get("data") or {}).get("items") or []
    books: List[Dict[str, Any]] = []
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            continue
        subj = str(item.get("subject_name") or "").strip()
        if not subj:
            continue
        rank = _to_int(item.get("ranking"), idx)
        heat = _to_int(item.get("metric_value"), 0)
        gimmicks = [str(g).strip() for g in (item.get("core_gimmicks") or []) if str(g).strip()]
        new_text = str(item.get("new_book_count_text") or "").strip()
        top_books = item.get("top_books") or []
        top_names = [
            f"《{tb.get('book_name')}》"
            for tb in top_books[:3]
            if isinstance(tb, dict) and tb.get("book_name")
        ]
        cover_url = ""
        if top_books and isinstance(top_books[0], dict):
            cover_url = str(top_books[0].get("thumb_url") or "").strip()

        trend_brief = ""
        raw_trend = item.get("metric_trend_info")
        if isinstance(raw_trend, str) and raw_trend.startswith("{"):
            try:
                td = json.loads(raw_trend)
                if isinstance(td, dict) and td:
                    keys = sorted(td.keys())
                    if len(keys) >= 2:
                        first_v = _to_int(td[keys[0]])
                        last_v = _to_int(td[keys[-1]])
                        if first_v > 0:
                            pct = round((last_v - first_v) / first_v * 100)
                            sign = "+" if pct >= 0 else ""
                            trend_brief = f"近半年趋势 {sign}{pct}%"
            except json.JSONDecodeError as exc:
                logger.debug("[Hongguo] 解析题材趋势 JSON 失败: %s", exc)

        desc_parts = []
        if new_text:
            desc_parts.append(new_text)
        if gimmicks:
            desc_parts.append(f"核心创意：{'、'.join(gimmicks)}")
        if top_names:
            desc_parts.append(f"代表热播剧：{' '.join(top_names)}")
        if trend_brief:
            desc_parts.append(trend_brief)

        change_type = _to_int(item.get("rank_change_type"), 3)
        change_val = _to_int(item.get("rank_change"), 0)
        heat_trend = "up" if change_type == 1 else ("down" if change_type == 2 else "stable")
        rank_diff = change_val if change_type == 1 else (-change_val if change_type == 2 else 0)

        books.append({
            "book_id": f"hongguo_subj_{rank_type}_{subj}",
            "rank": rank,
            "name": subj,
            "author": new_text or "红果题材榜",
            "category": board_name,
            "sub_category": gimmicks[0] if gimmicks else board_name,
            "words": 0,
            "status": "题材榜",
            "heat": heat,
            "heat_trend": heat_trend,
            "rank_pos_diff": rank_diff,
            "rating": 0.0,
            "tags": gimmicks[:6],
            "description": " | ".join(desc_parts),
            "cover_url": cover_url,
            "source": "hongguo_api",
        })
    return books


def _extract_work_items(data_obj: Any) -> List[Dict[str, Any]]:
    if isinstance(data_obj, list):
        return [x for x in data_obj if isinstance(x, dict)]
    if isinstance(data_obj, dict):
        for key in ("items", "rank_list", "list", "series_list", "book_list", "playlet_list", "data"):
            val = data_obj.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
    return []


def _fetch_work_ranking(rank_channel: int, rank_type: int, board_name: str) -> List[Dict[str, Any]]:
    payload = _request_json(
        "/api/origin/cp/playlet/rank/list/v:version/",
        {
            "rank_channel": rank_channel,
            "rank_type": rank_type,
            "genre_type": 0,
            "count": 100,
            "aid": 791322,
        },
    )
    items = _extract_work_items(payload.get("data"))
    books: List[Dict[str, Any]] = []
    for idx, item in enumerate(items, start=1):
        # 兼容嵌套在 book_info / series_info / item 里的结构
        info = item
        for nested_key in ("series_info", "book_info", "playlet_info", "work_info"):
            if isinstance(item.get(nested_key), dict):
                info = {**item, **item[nested_key]}
                break

        raw_id = str(
            info.get("series_id")
            or info.get("book_id")
            or info.get("playlet_id")
            or info.get("id")
            or f"r{rank_channel}_{rank_type}_{idx}"
        ).strip()
        title = str(
            info.get("series_name")
            or info.get("book_name")
            or info.get("title")
            or info.get("name")
            or ""
        ).strip()
        if not title:
            continue

        rank = _to_int(info.get("ranking") or info.get("rank") or info.get("rank_num"), idx)
        genre_label = (
            str(info.get("genre_name") or info.get("genre_type_name") or "").strip()
            or _GENRE_TYPE_MAP.get(info.get("genre_type"), "")
            or "短剧"
        )
        producer = str(
            info.get("producer")
            or info.get("company_name")
            or info.get("cp_name")
            or info.get("author_name")
            or info.get("author")
            or ""
        ).strip()
        category = str(
            info.get("subject_name")
            or info.get("category_name")
            or info.get("category")
            or genre_label
        ).strip()
        heat = _to_int(
            info.get("hot_value")
            or info.get("metric_value")
            or info.get("heat")
            or info.get("expect_value")
            or info.get("reserve_count")
            or info.get("value"),
            0,
        )
        rating = _to_float(info.get("score") or info.get("rating") or info.get("book_score"), 0.0)
        desc = str(
            info.get("abstract")
            or info.get("intro")
            or info.get("book_desc")
            or info.get("description")
            or ""
        ).strip()
        cover_url = str(
            info.get("thumb_url")
            or info.get("cover_url")
            or info.get("poster_url")
            or ""
        ).strip()
        raw_tags = info.get("tags") or info.get("tag_list") or info.get("category_list") or []
        if isinstance(raw_tags, str):
            tags = [t.strip() for t in raw_tags.replace("，", ",").split(",") if t.strip()]
        elif isinstance(raw_tags, list):
            tags = [str(t).strip() for t in raw_tags if str(t).strip()]
        else:
            tags = []
        if genre_label and genre_label not in tags:
            tags.insert(0, genre_label)

        books.append({
            "book_id": f"hongguo_work_{raw_id}",
            "rank": rank,
            "name": title,
            "author": producer or genre_label,
            "category": category or genre_label,
            "sub_category": genre_label,
            "words": 0,
            "status": genre_label,
            "heat": heat,
            "heat_trend": "stable",
            "rating": rating,
            "tags": tags[:6],
            "description": desc,
            "cover_url": cover_url,
            "source": "hongguo_api",
        })
    return books


def _fetch_ip_pool(pages: int = 3) -> List[Dict[str, Any]]:
    books: List[Dict[str, Any]] = []
    rank_idx = 0
    for page_no in range(1, pages + 1):
        payload = _request_json(
            "/api/origin/cp/playlet/ip/list/v:version/",
            {
                "page_no": page_no,
                "page_count": 12,
                "image_fmt": "180x240",
                "op_channel": 1,
                "ip_source": 1,
                "ip_adaptation_type": 2,
                "sort_type": 1,
                "aid": 791322,
            },
        )
        data_obj = payload.get("data") or {}
        ip_list = data_obj.get("ip_list") or []
        if not ip_list:
            break
        for item in ip_list:
            if not isinstance(item, dict):
                continue
            name = str(item.get("ip_name") or "").strip()
            if not name:
                continue
            rank_idx += 1
            ip_book_id = str(item.get("ip_book_id") or item.get("ip_id") or rank_idx).strip()
            author = str(item.get("author_name") or "").strip()
            score = _to_float(item.get("book_score"), 0.0)
            read_14d = _to_int(item.get("read_listen_dcnt_14d"), 0)
            selected_cnt = _to_int(item.get("ip_selected_count"), 0)
            shelved_cnt = _to_int(item.get("ip_shelved_count"), 0)
            mid_rate = round(_to_float(item.get("middle_read_duration_rate"), 0.0) * 100, 1)
            old_rate = round(_to_float(item.get("old_read_duration_rate"), 0.0) * 100, 1)
            youth_rate = max(0.0, round(100.0 - mid_rate - old_rate, 1))
            raw_cats = str(item.get("category_list") or "").strip()
            cats = [c.strip() for c in raw_cats.replace("，", ",").split(",") if c.strip()]
            main_cat = cats[0] if cats else "番茄精品IP"
            rank_badges = [str(r).strip() for r in (item.get("ip_current_ranking_list") or []) if str(r).strip()]
            book_desc = str(item.get("book_desc") or "").strip()
            cover_url = str(item.get("thumb_url") or item.get("cover_url") or "").strip()

            meta_prefix = (
                f"【挑选{selected_cnt}次 · 已上架{shelved_cnt}部 · "
                f"中年{mid_rate}% / 老年{old_rate}% / 青年{youth_rate}%】"
            )
            tags = [f"挑选{selected_cnt}次", f"已上架{shelved_cnt}部"]
            if mid_rate + old_rate >= 50:
                tags.append(f"中老年{round(mid_rate + old_rate)}%")
            else:
                tags.append(f"青年{round(youth_rate)}%")
            for c in cats[:3]:
                if c not in tags:
                    tags.append(c)
            for rb in rank_badges[:2]:
                if rb not in tags:
                    tags.append(rb)

            books.append({
                "book_id": f"hongguo_ip_{ip_book_id}",
                "rank": rank_idx,
                "name": name,
                "author": author or "番茄作者",
                "category": main_cat,
                "sub_category": cats[1] if len(cats) > 1 else main_cat,
                "words": _to_int(item.get("word_number") or item.get("words"), 0),
                "status": "精品IP" if item.get("high_value_ip") else "短剧IP",
                "heat": read_14d,
                "heat_trend": "up" if selected_cnt >= 15 else "stable",
                "rating": score,
                "tags": tags[:6],
                "description": f"{meta_prefix} {book_desc}".strip(),
                "cover_url": cover_url,
                "source": "hongguo_api",
            })
        if not data_obj.get("has_more"):
            break
    return books


def fetch_list(list_key: str) -> List[Dict[str, Any]]:
    cfg = _LIST_CONFIG.get(list_key)
    if not cfg:
        raise ValueError(f"红果短剧不支持的榜单键: {list_key}")
    kind = cfg["kind"]
    if kind == "subject":
        return _fetch_subject_ranking(cfg["rank_type"], cfg["name"])
    if kind == "work":
        return _fetch_work_ranking(cfg["rank_channel"], cfg["rank_type"], cfg["name"])
    if kind == "ip_pool":
        return _fetch_ip_pool(pages=3)
    return []
