"""hongguo.py — 抖音集团短剧版权中心 / 红果短剧创作者中心（shortdramas.com）真实榜单与 IP 池适配器。

数据源（2026-11 实机抓包核验，无需反爬签名，只需创作者本人登录短剧创作者中心后的会话 + 3 个固定头）：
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
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core import paths as _paths
from app.core.crypto import decrypt_api_key, encrypt_api_key
from app.core.paths import DATA_DIR

logger = logging.getLogger(__name__)

BASE_ORIGIN = "https://www.shortdramas.com"
LOGIN_URL = "https://www.shortdramas.com/page/datacenter/ranking?rank=5"
# 会话加密存储：Fernet 密文 + saved_at/last_verified_at/needs_relogin 元数据。
# 旧明文 shortdramas_cookie.txt 仅作一次性迁移来源，迁移后删除明文。
SESSION_FILE = Path(DATA_DIR) / "shortdramas_session.enc.json"
COOKIE_FILE = Path(DATA_DIR) / "shortdramas_cookie.txt"
_DEFAULT_SESSION_FILE = SESSION_FILE
_DEFAULT_COOKIE_FILE = COOKIE_FILE
# 成功请求刷新 last_verified_at 的最小间隔，避免每次榜单请求都写盘。
_VERIFY_TOUCH_INTERVAL_SECONDS = 3600.0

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
    """未登录短剧创作者中心或登录态已过期（过期以 verify/上游鉴权失败为准）。"""


def _session_path() -> Path:
    # monkeypatch 改 SESSION_FILE 时以改后为准；否则调用时取 paths.DATA_DIR，
    # 使 LIZUI_DATA_DIR 改道不被 import 时刻的常量钉死。
    if Path(SESSION_FILE) != _DEFAULT_SESSION_FILE:
        return Path(SESSION_FILE)
    return Path(_paths.DATA_DIR) / "shortdramas_session.enc.json"


def _legacy_cookie_path() -> Path:
    if Path(COOKIE_FILE) != _DEFAULT_COOKIE_FILE:
        return Path(COOKIE_FILE)
    return Path(_paths.DATA_DIR) / "shortdramas_cookie.txt"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_session() -> Optional[Dict[str, Any]]:
    """读加密会话文件原始 dict；不存在/损坏返回 None。绝不返回明文。"""
    path = _session_path()
    try:
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("[Hongguo] 读取登录会话失败: %s", type(exc).__name__)
        return None
    return data if isinstance(data, dict) else None


def _session_cookie(session: Optional[Dict[str, Any]]) -> str:
    if not session:
        return ""
    ciphertext = str(session.get("cookie_enc") or "")
    if not ciphertext:
        return ""
    return decrypt_api_key(ciphertext).strip()


def _write_session(
    cookie: str,
    *,
    saved_at: Optional[str] = None,
    last_verified_at: Optional[str] = None,
    needs_relogin: bool = False,
) -> None:
    """加密写会话（原子替换）。cookie 明文只进 Fernet，不落盘、不进日志。"""
    path = _session_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "cookie_enc": encrypt_api_key(cookie),
        "saved_at": saved_at or _now_iso(),
        "last_verified_at": last_verified_at,
        "needs_relogin": bool(needs_relogin),
    }
    tmp_path = path.with_name(path.name + ".tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(tmp_path, 0o600)
    except OSError:
        pass
    tmp_path.replace(path)


def _update_session_meta(**updates: Any) -> None:
    """只更新元数据（last_verified_at/needs_relogin），保留密文与 saved_at。"""
    session = _read_session()
    if not session or not session.get("cookie_enc"):
        return
    session.update(updates)
    path = _session_path()
    tmp_path = path.with_name(path.name + ".tmp")
    try:
        tmp_path.write_text(json.dumps(session, ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        tmp_path.replace(path)
    except OSError as exc:
        logger.warning("[Hongguo] 更新登录会话状态失败: %s", type(exc).__name__)


def _delete_legacy_plaintext() -> None:
    try:
        legacy = _legacy_cookie_path()
        if legacy.is_file():
            legacy.unlink()
    except OSError as exc:
        logger.warning("[Hongguo] 删除旧明文会话文件失败: %s", type(exc).__name__)


def _migrate_legacy_plaintext() -> None:
    """旧明文 shortdramas_cookie.txt 一次性迁移为加密会话后删除明文。

    已有可用加密会话时明文视为过期副本，直接删除；无会话时先加密落盘并
    回读校验可解密，成功后才删明文，失败保留明文待下次重试（不丢登录态）。
    """
    legacy = _legacy_cookie_path()
    try:
        if not legacy.is_file():
            return
        plaintext = legacy.read_text(encoding="utf-8").strip()
    except OSError as exc:
        logger.warning("[Hongguo] 读取旧明文会话失败: %s", type(exc).__name__)
        return
    if not plaintext:
        _delete_legacy_plaintext()
        return
    if _session_cookie(_read_session()):
        _delete_legacy_plaintext()
        return
    try:
        saved_at = datetime.fromtimestamp(
            legacy.stat().st_mtime, tz=timezone.utc
        ).isoformat()
    except OSError:
        saved_at = _now_iso()
    try:
        _write_session(plaintext, saved_at=saved_at, last_verified_at=None)
    except Exception as exc:  # noqa: BLE001 - 迁移失败保留明文，下次再试
        logger.warning("[Hongguo] 明文会话加密迁移失败: %s", type(exc).__name__)
        return
    if _session_cookie(_read_session()) != plaintext:
        logger.warning("[Hongguo] 明文会话迁移回读校验失败，保留明文待重试")
        return
    _delete_legacy_plaintext()
    logger.info("[Hongguo] 旧明文登录会话已迁移为加密存储")


def load_cookie() -> str:
    """取已保存会话明文（仅供上游请求头使用，不对外回显）。"""
    _migrate_legacy_plaintext()
    session = _read_session()
    cookie = _session_cookie(session)
    if session and session.get("cookie_enc") and not cookie:
        # 密文解不开（密钥变化/文件损坏）：按需重新登录处理，不猜测过期时间。
        if not session.get("needs_relogin"):
            _update_session_meta(needs_relogin=True)
    return cookie


def save_cookie(cookie: str, *, verified: bool = False) -> None:
    """加密保存会话。verified=True 表示刚通过 verify_cookie，记 last_verified_at。"""
    cleaned = str(cookie or "").strip()
    if not cleaned:
        clear_cookie()
        return
    _write_session(
        cleaned,
        saved_at=_now_iso(),
        last_verified_at=_now_iso() if verified else None,
        needs_relogin=False,
    )
    _delete_legacy_plaintext()


def clear_cookie() -> None:
    for path in (_session_path(), _legacy_cookie_path()):
        try:
            if path.is_file():
                path.unlink()
        except OSError as exc:
            logger.warning("[Hongguo] 清理登录会话失败: %s", type(exc).__name__)


def mark_verified() -> None:
    _update_session_meta(last_verified_at=_now_iso(), needs_relogin=False)


def mark_needs_relogin() -> None:
    _update_session_meta(needs_relogin=True)


def _mark_verified_if_stored(cookie: str) -> None:
    if cookie and cookie == load_cookie():
        mark_verified()


def _mark_needs_relogin_if_stored(cookie: str) -> None:
    # 候选会话（登录轮询/手动校验未保存者）失败不能误杀已保存会话。
    if cookie and cookie == load_cookie():
        mark_needs_relogin()


def _touch_verified_if_stale() -> None:
    session = _read_session()
    if not session:
        return
    if session.get("needs_relogin"):
        mark_verified()
        return
    last = session.get("last_verified_at")
    if not last:
        mark_verified()
        return
    try:
        last_dt = datetime.fromisoformat(str(last))
    except ValueError:
        mark_verified()
        return
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=timezone.utc)
    if (datetime.now(timezone.utc) - last_dt).total_seconds() >= _VERIFY_TOUCH_INTERVAL_SECONDS:
        mark_verified()


def get_auth_status() -> Dict[str, Any]:
    """登录状态：只回元数据，绝不回显会话内容或长度。

    logged_in 以「有会话且未被 verify/上游鉴权判过期」为准；
    过期判定不按保存时长猜测，只认 needs_relogin（verify 失败时记录）。
    """
    _migrate_legacy_plaintext()
    session = _read_session()
    has_session = bool(_session_cookie(session))
    needs_relogin = bool(session and session.get("needs_relogin")) or (
        bool(session and session.get("cookie_enc")) and not has_session
    )
    return {
        "logged_in": has_session and not needs_relogin,
        "has_session": has_session,
        "needs_relogin": needs_relogin,
        "saved_at": (session or {}).get("saved_at") if has_session or session else None,
        "last_verified_at": (session or {}).get("last_verified_at") if session else None,
        "login_url": LOGIN_URL,
    }


def _request_json(path: str, params: Dict[str, Any], cookie: Optional[str] = None) -> Dict[str, Any]:
    using_stored = cookie is None
    ck = (cookie if cookie is not None else load_cookie()).strip()
    if not ck:
        raise HongguoAuthRequiredError("请登录短剧创作者中心")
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
        # 过期以 verify/上游鉴权失败为准并记录 needs_relogin，不按时长猜测。
        if using_stored:
            mark_needs_relogin()
        else:
            _mark_needs_relogin_if_stored(ck)
        msg = str(data.get("message") or "登录态已过期")
        raise HongguoAuthRequiredError(f"登录已过期，请登录短剧创作者中心（{msg}）")
    if code not in (0, None):
        raise RuntimeError(f"短剧创作者中心接口返回异常: code={code}, message={data.get('message')}")
    if using_stored:
        _touch_verified_if_stale()
    return data


def verify_cookie(cookie: str) -> Tuple[bool, str, int]:
    """校验 shortdramas.com 登录会话是否有效，返回 (ok, message, sample_count)。

    校验的是已保存会话时，成功记 last_verified_at、鉴权失败记 needs_relogin；
    候选会话（尚未保存）失败不影响已保存会话状态。会话内容不进日志/文案。
    """
    candidate = str(cookie or "").strip()
    if not candidate:
        return False, "请登录短剧创作者中心", 0
    try:
        payload = _request_json(
            "/api/origin/cp/playlet/subject/ranking/list/v:version/",
            {"rank_type": 1, "page_no": 1, "page_size": 10, "image_fmt": "160x214", "aid": 791322},
            cookie=candidate,
        )
        items = (payload.get("data") or {}).get("items") or []
        if not items:
            return False, "登录校验未返回榜单数据，请确认已开通短剧创作者账号", 0
        _mark_verified_if_stored(candidate)
        return True, f"验证成功，已连通短剧创作者中心（检测到 {len(items)} 条题材榜样本）", len(items)
    except HongguoAuthRequiredError as exc:
        _mark_needs_relogin_if_stored(candidate)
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


# 关联原著 / 集数 / 上线日期 / 受众性别：上游字段名未经登录实测逐一核实，
# 按多种常见键名尝试提取，取不到就留空 / unknown，绝不编造、不猜测。
_ORIGINAL_NAME_KEYS = (
    "original_book_name", "origin_book_name", "source_book_name",
    "novel_name", "ip_name", "original_name", "adapted_from_name",
)
_ORIGINAL_ID_KEYS = (
    "original_book_id", "origin_book_id", "source_book_id",
    "novel_id", "ip_book_id", "ip_id",
)
_EPISODE_KEYS = (
    "episode_count", "total_episodes", "episodes", "episode_num",
    "chapter_count", "series_episode_count", "total_chapter_count",
)
_ONLINE_DATE_KEYS = (
    "online_date", "publish_date", "release_date", "launch_date",
    "shelved_date", "online_time", "publish_time", "release_time",
)


def _first_str(info: Dict[str, Any], keys: Tuple[str, ...]) -> str:
    for k in keys:
        v = info.get(k)
        if v not in (None, ""):
            text = str(v).strip()
            if text:
                return text
    return ""


def _extract_original_book(info: Dict[str, Any], title: str) -> Tuple[str, str]:
    """关联原著（书名, id）。嵌套 original_book/original_info 优先，其次平铺键名；
    book_name 仅在与剧名不同时才认定为原著（相同时多半就是剧名本身）。"""
    for nested_key in ("original_book", "original_info", "source_book", "ip_info"):
        nested = info.get(nested_key)
        if isinstance(nested, dict):
            name = _first_str(nested, ("book_name", "name", "title", "ip_name"))
            oid = _first_str(nested, ("book_id", "id", "ip_book_id", "ip_id"))
            if name:
                return name, oid
    name = _first_str(info, _ORIGINAL_NAME_KEYS)
    oid = _first_str(info, _ORIGINAL_ID_KEYS)
    if not name:
        book_name = str(info.get("book_name") or "").strip()
        if book_name and book_name != title:
            name = book_name
    return name, oid


def _extract_episode_count(info: Dict[str, Any]) -> int:
    for k in _EPISODE_KEYS:
        v = _to_int(info.get(k), 0)
        if v > 0:
            return v
    return 0


def _extract_online_date(info: Dict[str, Any]) -> str:
    raw = _first_str(info, _ONLINE_DATE_KEYS)
    if not raw:
        return ""
    # 纯数字按 Unix 时间戳（秒/毫秒）处理
    if raw.isdigit() and len(raw) >= 10:
        try:
            ts = int(raw)
            if ts > 10**12:
                ts //= 1000
            return time.strftime("%Y-%m-%d", time.localtime(ts))
        except (ValueError, OverflowError, OSError):
            return ""
    # "2026-01-02 12:00:00" / "2026/01/02" → 归一为 YYYY-MM-DD，其余原样保留前 10 位
    text = raw.replace("/", "-")
    return text[:10]


def _extract_audience_gender(info: Dict[str, Any]) -> str:
    """受众性别 male/female/unknown。只认明示字段或明显倾斜的性别占比，不猜。"""
    raw = _first_str(info, ("audience_gender", "target_gender", "gender_channel", "channel_gender"))
    low = raw.lower()
    if low in ("male", "man", "男", "男频", "男性", "男生"):
        return "male"
    if low in ("female", "woman", "女", "女频", "女性", "女生"):
        return "female"
    for male_key, female_key in (("male_rate", "female_rate"), ("male_ratio", "female_ratio")):
        m = _to_float(info.get(male_key), -1.0)
        f = _to_float(info.get(female_key), -1.0)
        if m >= 0 and f >= 0:
            if m > 1 or f > 1:  # 百分制
                m, f = m / 100.0, f / 100.0
            if m >= 0.6:
                return "male"
            if f >= 0.6:
                return "female"
            return "unknown"
    return "unknown"


def _fetch_work_ranking(rank_channel: int, rank_type: int, board_name: str, genre_type: int = 0) -> List[Dict[str, Any]]:
    payload = _request_json(
        "/api/origin/cp/playlet/rank/list/v:version/",
        {
            "rank_channel": rank_channel,
            "rank_type": rank_type,
            "genre_type": int(genre_type or 0),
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
            or ""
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
        if not raw_id:
            # 无真 id 时以剧名哈希作 id：位置 id 跨日会把不同剧当同一剧算增速
            import hashlib as _hl
            raw_id = "t" + _hl.sha1(title.encode("utf-8")).hexdigest()[:12]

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
        item_genre_type = _to_int(info.get("genre_type"), int(genre_type or 0))
        original_book_name, original_book_id = _extract_original_book(info, title)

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
            "genre_type": item_genre_type,
            "genre_label": genre_label,
            "original_book_name": original_book_name,
            "original_book_id": original_book_id,
            "episode_count": _extract_episode_count(info),
            "online_date": _extract_online_date(info),
            "audience_gender": _extract_audience_gender(info),
        })
    return books


def fetch_work_ranking(
    rank_channel: int,
    rank_type: int,
    genre_type: int = 0,
    board_name: str = "",
) -> List[Dict[str, Any]]:
    """作品榜公开入口。genre_type: 0 全部 / 1 真人剧 / 2 漫剧 / 3 AI剧。

    未登录短剧创作者中心时抛 HongguoAuthRequiredError（无公开免登录通道，
    2026-12-19 无登录实测上游返回 code=-3 需开通头条号）。
    """
    return _fetch_work_ranking(rank_channel, rank_type, board_name or "红果作品榜", genre_type=genre_type)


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


def fetch_list(list_key: str, genre_type: int = 0) -> List[Dict[str, Any]]:
    cfg = _LIST_CONFIG.get(list_key)
    if not cfg:
        raise ValueError(f"红果短剧不支持的榜单键: {list_key}")
    kind = cfg["kind"]
    if kind == "subject":
        return _fetch_subject_ranking(cfg["rank_type"], cfg["name"])
    if kind == "work":
        return _fetch_work_ranking(cfg["rank_channel"], cfg["rank_type"], cfg["name"], genre_type=genre_type)
    if kind == "ip_pool":
        return _fetch_ip_pool(pages=3)
    return []
