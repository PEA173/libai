"""
backend/app/core/remote_access.py — 远程访问的配置与 PIN 真源

职责（与 app/api/mobile_sync.py 分工：本模块管「配置 + PIN + 限流」，
mobile_sync 管「隧道进程 / 局域网监听 / 同屏信令 / REST 端点」；
鉴权中间件只依赖本模块，避免与 mobile_sync 循环导入）：

1. 配置落盘：backend/data/mobile_sync_config.json，含一次性迁移
   - 旧版 PIN 明文 → 只留 PBKDF2 哈希，明文从文件抹除；
   - 旧版 sync/mirror/远控三开关是「隐形默认全开」（界面无入口，用户从未
     显式开启过），迁移时一律关掉，之后由设置页开关显式控制；
   - public_url 拆分：custom_public_url（用户自建域名，隧道状态不得覆盖）
     与 tunnel_url（临时隧道地址），旧 public_url 按是否临时域名归位。
2. PIN：明文只存在于本进程内存（供本机设置页展示与二维码嵌入），
   落盘只有哈希；进程重启后内存明文消失，首次需要展示时自动轮换新 PIN
   （旧二维码随之失效）。停隧道 / 关局域网远程时轮换，旧 PIN 立即失效。
3. PIN 校验限流：同一来源连续失败达阈值后锁定一段时间，锁定期内
   即使 PIN 正确也拒绝，防止在线爆破 6 位 PIN。
4. 远程是否开启的判定（局域网远程 / 隧道活跃 / 自建域名）供鉴权中间件
   决定「PIN 能否放行 HTTP API」：三者皆关时 PIN 一律不放行。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import string
import threading
import time
from collections import deque
from typing import Any, Dict, Optional, Tuple

from app.core.paths import REPO_ROOT, ROOT_DIR

logger = logging.getLogger(__name__)

CONFIG_PATH = os.path.join(str(REPO_ROOT), "backend", "data", "mobile_sync_config.json")
# T-445：旧版本把配置写到了 backend/backend/data/，保留旧路径仅用于一次性并回来。
_LEGACY_CONFIG_PATH = os.path.join(str(ROOT_DIR), "backend", "data", "mobile_sync_config.json")

DEFAULT_FRONTEND_PORT = 5200
# 局域网远程监听的优选端口（与主后端回环端口错开，占用时顺延探测）
DEFAULT_LAN_PORT = 18766

_PIN_ALPHABET = string.ascii_uppercase + string.digits
_PIN_LENGTH = 6
_PBKDF2_ITERATIONS = 60_000

# PIN 限流：窗口内失败次数达阈值 → 锁定
PIN_MAX_FAILURES = 5
PIN_FAILURE_WINDOW = 60.0
PIN_LOCKOUT_SECONDS = 60.0

_lock = threading.Lock()
_current_pin: str = ""  # 明文 PIN 只活在本进程内存，绝不落盘
_failures: Dict[str, deque] = {}
_locked_until: Dict[str, float] = {}


def default_config() -> Dict[str, Any]:
    return {
        # 用户自建穿透域名（固定）；与临时隧道地址分开存，互不覆盖
        "custom_public_url": "",
        # 临时隧道地址（每次开启随机分配，停隧道即清空）
        "tunnel_url": "",
        # 兼容旧字段：镜像 custom_public_url，旧前端/旧代码读它仍能拿到自建域名
        "public_url": "",
        # 局域网远程：默认关，用户在设置页显式开启后才监听局域网
        "lan_remote_enabled": False,
        "lan_port": DEFAULT_LAN_PORT,
        # 同步/镜像/远控：默认关，设置页有开关，运行时真消费
        "sync_enabled": False,
        "screen_mirror_enabled": False,
        "allow_remote_control": False,
        "auto_start_tunnel": False,
        # 隧道进程是否活跃（由隧道管理器维护；启动时复位，防崩溃残留误判）
        "tunnel_active": False,
        # T-445 隧道参数
        "tunnel_target": "auto",
        "tunnel_protocol": "http2",
        "tunnel_ha_connections": 4,
        "tunnel_retries": 5,
        "tunnel_edge_ip_version": "",
        "frontend_port": DEFAULT_FRONTEND_PORT,
        # PIN 只存哈希；pin 明文键迁移后删除
        "pin_hash": "",
        # 配置结构版本标记：>=2 表示已完成「隐形开关默认关 + PIN 哈希」迁移
        "remote_access_v": 2,
    }


def _is_ephemeral_tunnel_url(url: str) -> bool:
    return "trycloudflare.com" in (url or "")


def _migrate(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], bool]:
    """把任意旧配置规范化为当前结构；返回 (配置, 是否需要回写)。"""
    cfg = default_config()
    changed = False
    if not isinstance(raw, dict):
        return cfg, True

    already_v2 = int(raw.get("remote_access_v") or 0) >= 2

    for key, value in raw.items():
        if key in ("pin",):
            continue  # 明文 PIN 不进新结构
        cfg[key] = value

    # --- public_url 拆分 ---
    legacy_public = str(raw.get("public_url") or "").strip()
    if "custom_public_url" not in raw:
        if legacy_public and not _is_ephemeral_tunnel_url(legacy_public):
            cfg["custom_public_url"] = legacy_public
        changed = True
    if "tunnel_url" not in raw:
        if legacy_public and _is_ephemeral_tunnel_url(legacy_public):
            cfg["tunnel_url"] = legacy_public
        changed = True
    cfg["custom_public_url"] = str(cfg.get("custom_public_url") or "").strip()
    cfg["tunnel_url"] = str(cfg.get("tunnel_url") or "").strip()
    # public_url 兼容镜像只跟自建域名走，临时隧道地址不再污染它
    if cfg.get("public_url") != cfg["custom_public_url"]:
        cfg["public_url"] = cfg["custom_public_url"]
        changed = True

    # --- 隐形开关：v2 之前的值是默认全开而非用户选择，一律关 ---
    if not already_v2:
        for key in ("sync_enabled", "screen_mirror_enabled", "allow_remote_control"):
            if cfg.get(key):
                cfg[key] = False
        cfg["remote_access_v"] = 2
        changed = True

    # --- PIN 明文 → 哈希 ---
    legacy_pin = str(raw.get("pin") or "").strip()
    if legacy_pin:
        # 旧明文 PIN 视为已泄露面（曾明文落盘+进二维码截图），迁移时直接轮换：
        # 生成新 PIN 只存哈希，明文进本进程内存供设置页展示。
        global _current_pin
        _current_pin = _generate_pin()
        cfg["pin_hash"] = _hash_pin(_current_pin)
        changed = True
        logger.info("[RemoteAccess] 旧明文 PIN 已轮换并改为哈希存储")
    if "pin" in raw:
        changed = True

    # 类型兜底
    cfg.pop("auto_scroll_sync", None)  # 假开关已下线，存量键直接丢弃
    for key in ("lan_remote_enabled", "sync_enabled", "screen_mirror_enabled",
                "allow_remote_control", "auto_start_tunnel", "tunnel_active"):
        cfg[key] = bool(cfg.get(key))
    try:
        cfg["lan_port"] = int(cfg.get("lan_port") or DEFAULT_LAN_PORT)
    except (TypeError, ValueError):
        cfg["lan_port"] = DEFAULT_LAN_PORT
    return cfg, changed


def load_config() -> Dict[str, Any]:
    if not os.path.exists(CONFIG_PATH) and os.path.exists(_LEGACY_CONFIG_PATH):
        try:
            with open(_LEGACY_CONFIG_PATH, "r", encoding="utf-8") as f:
                legacy = json.load(f)
            save_config(legacy)
            logger.info("[RemoteAccess] 已把历史配置文件迁移到 %s", CONFIG_PATH)
        except Exception as e_migrate:
            logger.debug("[RemoteAccess] 历史配置迁移失败: %s", e_migrate)

    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            cfg, changed = _migrate(raw)
            if changed:
                _write_config(cfg)
            return cfg
        except Exception as e:
            logger.warning("[RemoteAccess] 读取配置文件异常: %s", e)
    return default_config()


def _write_config(cfg: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)
    except Exception as e:
        logger.error("[RemoteAccess] 保存配置文件异常: %s", e)


def save_config(data: Dict[str, Any]) -> Dict[str, Any]:
    cfg, _ = _migrate(data)
    _write_config(cfg)
    return cfg


def update_config(**fields: Any) -> Dict[str, Any]:
    with _lock:
        cfg = load_config()
        cfg.update(fields)
        return save_config(cfg)


# ============================================================
# PIN：生成 / 哈希 / 校验 / 轮换 / 限流
# ============================================================

def _generate_pin() -> str:
    return "".join(secrets.choice(_PIN_ALPHABET) for _ in range(_PIN_LENGTH))


def _hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return "pbkdf2_sha256${}${}${}".format(
        _PBKDF2_ITERATIONS,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    )


def _pin_matches(pin: str, stored_hash: str) -> bool:
    try:
        scheme, iterations, salt_b64, digest_b64 = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, int(iterations))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def ensure_pin() -> str:
    """返回当前 PIN 明文（仅供本机回环展示/二维码）。

    内存里没有（进程刚启动）时轮换一个新 PIN：旧哈希对应的 PIN 无法还原
    展示，继续留着只会让二维码嵌一个展示不出来的值；轮换后旧二维码失效，
    设置页拿到的是能真正用的新 PIN。
    """
    global _current_pin
    with _lock:
        if _current_pin:
            return _current_pin
        _current_pin = _generate_pin()
        cfg = load_config()
        cfg["pin_hash"] = _hash_pin(_current_pin)
        _write_config(cfg)
        return _current_pin


def current_pin_if_known() -> str:
    return _current_pin


def rotate_pin() -> str:
    """轮换 PIN（停隧道/关远程/手动刷新时调用），旧 PIN 立即失效。"""
    global _current_pin
    with _lock:
        _current_pin = _generate_pin()
        cfg = load_config()
        cfg["pin_hash"] = _hash_pin(_current_pin)
        _write_config(cfg)
        return _current_pin


def set_custom_pin(pin: str) -> str:
    global _current_pin
    pin = str(pin or "").strip()
    if not pin:
        return rotate_pin()
    with _lock:
        _current_pin = pin
        cfg = load_config()
        cfg["pin_hash"] = _hash_pin(pin)
        _write_config(cfg)
        return pin


def pin_is_set() -> bool:
    return bool(load_config().get("pin_hash"))


def verify_pin(pin: str, client_key: str = "") -> Tuple[bool, bool]:
    """校验 PIN 并执行限流。返回 (是否通过, 是否因限流锁定被拒)。

    - 锁定中：直接拒绝（不校验），返回 (False, True)。
    - 校验失败：记一次失败，窗口内达阈值即锁定。
    - 校验成功：清空该来源的失败记录。
    空 PIN 不记失败（无凭据请求不该把正常用户锁死），直接不通过。
    """
    supplied = str(pin or "").strip()
    if not supplied:
        return False, False
    key = client_key or "unknown"
    now = time.monotonic()
    with _lock:
        locked_until = _locked_until.get(key, 0.0)
        if locked_until > now:
            return False, True
        # 快路径：与本进程内存中的当前 PIN 一致即通过，免每个静态资源请求都跑 PBKDF2；
        # 内存无明文时（重启后自定义 PIN）才走哈希校验。
        if _current_pin and hmac.compare_digest(supplied, _current_pin):
            _failures.pop(key, None)
            _locked_until.pop(key, None)
            return True, False
        stored = str(load_config().get("pin_hash") or "")
        ok = bool(stored) and _pin_matches(supplied, stored)
        if ok:
            _failures.pop(key, None)
            _locked_until.pop(key, None)
            return True, False
        bucket = _failures.setdefault(key, deque())
        while bucket and now - bucket[0] > PIN_FAILURE_WINDOW:
            bucket.popleft()
        bucket.append(now)
        if len(bucket) >= PIN_MAX_FAILURES:
            _locked_until[key] = now + PIN_LOCKOUT_SECONDS
            bucket.clear()
            logger.warning("[RemoteAccess] PIN 校验连续失败，来源 %s 已锁定 %ss", key, int(PIN_LOCKOUT_SECONDS))
            return False, True
        return False, False


def reset_pin_rate_limit() -> None:
    """测试/运维用：清空限流状态。"""
    with _lock:
        _failures.clear()
        _locked_until.clear()


# ============================================================
# 远程开启判定（鉴权中间件消费）
# ============================================================

def remote_access_enabled(cfg: Optional[Dict[str, Any]] = None) -> bool:
    """PIN 放行 HTTP 的总闸：局域网远程开 / 隧道活跃 / 配了自建域名，任一成立。

    三者皆关时即使 PIN 正确也不放行——远程没开，PIN 就不该是任何入口的钥匙。
    """
    cfg = cfg if cfg is not None else load_config()
    return bool(
        cfg.get("lan_remote_enabled")
        or cfg.get("tunnel_active")
        or str(cfg.get("custom_public_url") or "").strip()
    )
