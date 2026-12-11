"""多平台账号身份与登录态（会员通道的前置层）。

原则：
1. 只保存用户自己在本机登录后产生的 Cookie，不内置、不猜测、不共享任何账号；
2. 身份检测必须区分「未登录 / 已登录 / 已登录但会员状态未知」，禁止把“有 Cookie”
   直接说成“有会员”；
3. 会员正文是否可取，由各平台自己的接口决定；本模块只提供登录态与身份事实，
   不伪造会员权限，也不绕过购买/订阅校验。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

import httpx

from app.core.paths import DATA_DIR, safe_load_json, safe_save_json
from loguru import logger

_AUTH_FILE = DATA_DIR / "platform_auth.json"

# platform → 登录入口 / Cookie 归属域 / 判定登录的关键 Cookie / 身份探测方式
PLATFORM_AUTH_SPECS: Dict[str, Dict[str, Any]] = {
    "fanqie": {
        "label": "番茄小说",
        "login_url": "https://fanqienovel.com/",
        "cookie_domains": ["fanqienovel.com"],
        "auth_cookies": ["sessionid", "sid_tt", "passport_csrf_token"],
        "probe": "presence",
        "vip_hint": "番茄会员正文由官方阅读接口下发，登录后仍以官方返回为准。",
    },
    "zhihu_yanyan": {
        "label": "知乎盐言故事",
        "login_url": "https://www.zhihu.com/signin",
        "cookie_domains": ["zhihu.com"],
        "auth_cookies": ["z_c0"],
        "probe": "zhihu",
        "vip_hint": "盐言会员（盐选）与知乎账号互通；登录后仍需已购买该节才能读全文。",
    },
    "jjwxc": {
        "label": "晋江文学城",
        "login_url": "https://my.jjwxc.net/login.php",
        "cookie_domains": ["jjwxc.net", "jjwxc.com"],
        "auth_cookies": ["token", "userid", "jjwxc"],
        "probe": "presence",
        "vip_hint": "晋江 VIP 章节按账号购买记录放行，登录只代表身份已确认。",
    },
    "qidian": {
        "label": "起点中文网",
        "login_url": "https://passport.qidian.com/",
        "cookie_domains": ["qidian.com"],
        "auth_cookies": ["ywguid", "ywkey"],
        "probe": "presence",
        "vip_hint": "起点订阅章节需要账号已购买对应章节。",
    },
    "qimao": {
        "label": "七猫中文网",
        "login_url": "https://www.qimao.com/",
        "cookie_domains": ["qimao.com"],
        "auth_cookies": ["token", "qm_token", "user_id"],
        "probe": "presence",
        "vip_hint": "七猫付费章节以官方账号权限为准。",
    },
    "faloo": {
        "label": "飞卢小说",
        "login_url": "https://b.faloo.com/",
        "cookie_domains": ["faloo.com"],
        "auth_cookies": ["_user", "f_token", "userid"],
        "probe": "presence",
        "vip_hint": "飞卢 VIP 章节以官方账号购买记录为准。",
    },
}

_PROBE_TIMEOUT = 12.0


def _load_store() -> Dict[str, Any]:
    data = safe_load_json(_AUTH_FILE, default={}) or {}
    platforms = data.get("platforms")
    return platforms if isinstance(platforms, dict) else {}


def _save_store(platforms: Dict[str, Any]) -> None:
    safe_save_json(_AUTH_FILE, {"platforms": platforms, "updated_at": datetime.now().isoformat(timespec="seconds")})


def list_specs() -> Dict[str, Dict[str, Any]]:
    return {
        pid: {
            "label": spec["label"],
            "login_url": spec["login_url"],
            "cookie_domains": spec["cookie_domains"],
            "vip_hint": spec.get("vip_hint", ""),
        }
        for pid, spec in PLATFORM_AUTH_SPECS.items()
    }


def get_cookie(platform: str) -> str:
    entry = _load_store().get(platform) or {}
    return str(entry.get("cookie") or "").strip()


def _cookie_dict(cookie: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for part in str(cookie or "").split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip()
        if k:
            out[k] = v.strip()
    return out


def _presence_identity(platform: str, cookie: str) -> Dict[str, Any]:
    spec = PLATFORM_AUTH_SPECS[platform]
    jar = _cookie_dict(cookie)
    required = [k for k in spec.get("auth_cookies", []) if k in jar]
    logged_in = bool(cookie) and (bool(required) or len(jar) >= 3)
    return {
        "loggedIn": logged_in,
        "nickname": "",
        "vip": None,
        "vipKnown": False,
        "matchedCookies": required,
        "reason": "" if logged_in else "还没有检测到该平台的登录 Cookie",
    }


async def _zhihu_identity(cookie: str) -> Dict[str, Any]:
    """知乎有公开的 me 接口：能真实验证登录态与昵称；会员字段缺失时如实标未知。"""
    base = _presence_identity("zhihu_yanyan", cookie)
    if not base["loggedIn"]:
        return base
    headers = {
        "Cookie": cookie,
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.zhihu.com/",
    }
    try:
        async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT, follow_redirects=True, headers=headers) as client:
            resp = await client.get("https://www.zhihu.com/api/v4/me")
        if resp.status_code == 200:
            data = resp.json() if isinstance(resp.json(), dict) else {}
            name = str(data.get("name") or data.get("nickname") or "").strip()
            url_token = str(data.get("url_token") or "").strip()
            vip = data.get("is_vip")
            return {
                **base,
                "loggedIn": True,
                "nickname": name,
                "urlToken": url_token,
                "vip": bool(vip) if isinstance(vip, bool) else None,
                "vipKnown": isinstance(vip, bool),
                "reason": "",
            }
        if resp.status_code in (401, 403):
            return {
                **base,
                "loggedIn": False,
                "reason": "知乎登录态已失效，请重新登录",
            }
        return {**base, "reason": f"身份接口返回 HTTP {resp.status_code}，登录态按本机 Cookie 判断"}
    except Exception as exc:
        logger.info("[PlatformAuth] 知乎身份探测失败: {}", type(exc).__name__)
        return {**base, "reason": "身份接口暂时不可用，登录态按本机 Cookie 判断"}


async def detect_identity(platform: str, cookie: Optional[str] = None) -> Dict[str, Any]:
    pid = str(platform or "").strip()
    if pid not in PLATFORM_AUTH_SPECS:
        raise ValueError(f"未登记的平台: {pid}")
    raw_cookie = cookie if cookie is not None else get_cookie(pid)
    raw_cookie = str(raw_cookie or "").strip()
    if not raw_cookie:
        result = {
            "platform": pid,
            "loggedIn": False,
            "nickname": "",
            "vip": None,
            "vipKnown": False,
            "reason": "未连接：还没有保存该平台的登录态",
            "checkedAt": datetime.now().isoformat(timespec="seconds"),
        }
        return result
    if PLATFORM_AUTH_SPECS[pid].get("probe") == "zhihu":
        identity = await _zhihu_identity(raw_cookie)
    else:
        identity = _presence_identity(pid, raw_cookie)
    return {
        "platform": pid,
        "label": PLATFORM_AUTH_SPECS[pid]["label"],
        **identity,
        "checkedAt": datetime.now().isoformat(timespec="seconds"),
    }


async def save_cookie(platform: str, cookie: str) -> Dict[str, Any]:
    pid = str(platform or "").strip()
    if pid not in PLATFORM_AUTH_SPECS:
        raise ValueError(f"未登记的平台: {pid}")
    cookie = str(cookie or "").strip()
    if not cookie:
        raise ValueError("登录态为空：请先在应用内浏览器完成登录")
    identity = await detect_identity(pid, cookie)
    if not identity.get("loggedIn"):
        raise ValueError(identity.get("reason") or "没有检测到有效登录态，请完成登录后再试")
    store = _load_store()
    store[pid] = {
        "cookie": cookie,
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "identity": identity,
    }
    _save_store(store)
    return identity


def clear_cookie(platform: str) -> bool:
    pid = str(platform or "").strip()
    store = _load_store()
    if pid not in store:
        return False
    store.pop(pid, None)
    _save_store(store)
    return True


def get_saved_identity(platform: str) -> Dict[str, Any]:
    entry = _load_store().get(str(platform or "").strip()) or {}
    identity = entry.get("identity")
    return identity if isinstance(identity, dict) else {}
