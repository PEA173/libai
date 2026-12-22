"""内置 GitHub 连接器插件：连接账号 + Agent 工具 + 作品仓库绑定。

形态对标 Muse 插件列表里的 GitHub 卡：软件内置一个 GitHub 连接器，
「安装」= 启用本插件并引导连接账号；卸载只删本地令牌与绑定，不动远程数据。

连接方式（一键优先）：
  1) 本机 gh CLI 已登录 —— 弹窗主按钮一键复用，运行时取 `gh auth token`
     （不落盘、不回显、不进日志）；
  2) 设备码 OAuth —— 内置梨白 OAuth App 的 client_id（公开标识非秘密，
     无 client_secret），主按钮点连接→浏览器输 8 位码授权→自动完成；
     访问令牌 8 小时过期，refresh_token 加密落盘自动刷新；
  3) 令牌粘贴（Fine-grained PAT 按仓库授权）—— 收在高级里，
     给在意权限范围的人，Fernet 加密落盘（复用 app.core.crypto）。

工具权限：只读工具 READ（静默），写工具 WRITE（走既有「先问我」工单确认，
确认卡参数里带仓库全名 / 分支 / 文件路径）。限流 / 401 / 403 一律人话报错，
不假成功。
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

API_BASE = "https://api.github.com"
OAUTH_BASE = "https://github.com/login"
# 设备码 OAuth 申请的 scope：repo（私有仓库读写 + PR/Issue）+ read:user（账号信息）
OAUTH_SCOPE = "repo read:user"
# 梨白 OAuth App 的 client_id（2026-12-22 注册，公开标识不是秘密；
# Device Flow 不需要 client_secret，绝不内置 secret）
BUILTIN_OAUTH_CLIENT_ID = "Ov23liJaEMmmRRakmoT6"
_REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
_RECENT_CALLS_CAP = 30
_READ_FILE_CAP = 100_000

# 测试注入点：httpx.MockTransport；生产为 None（真实网络）
_TRANSPORT: Any = None
# 最近一次 API 响应的限流头（供状态页展示，不额外发请求）
_RATE_LIMIT: Dict[str, Any] = {}
_GH_CACHE: Dict[str, Any] = {"at": 0.0, "value": None}


class GitHubError(RuntimeError):
    """人话错误：message 直接给用户看，code 供前端区分（rate_limited / unauthorized …）。"""

    def __init__(self, message: str, code: str = "github_error"):
        super().__init__(message)
        self.code = code


# --------------------------------------------------------------------------
# 本地状态（安装标记 / 加密令牌 / 账号 / 绑定之外的杂项）
# --------------------------------------------------------------------------

def _state_path() -> Path:
    from app.core.paths import get_data_path

    return get_data_path("github_plugin") / "state.json"


def _load_state() -> Dict[str, Any]:
    p = _state_path()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError) as e:
        logger.warning("[GitHubPlugin] 读取状态失败: %s", type(e).__name__)
        return {}


def _save_state(state: Dict[str, Any]) -> None:
    p = _state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def _record_call(tool: str, repo: str, ok: bool, detail: str = "") -> None:
    state = _load_state()
    calls = state.get("recent_calls") or []
    calls.insert(0, {
        "ts": time.time(), "tool": tool, "repo": repo or "",
        "ok": bool(ok), "detail": (detail or "")[:200],
    })
    state["recent_calls"] = calls[:_RECENT_CALLS_CAP]
    _save_state(state)


def oauth_client_id() -> str:
    return (
        (os.environ.get("GITHUB_OAUTH_CLIENT_ID") or "").strip()
        or str(_load_state().get("oauth_client_id") or "").strip()
        or BUILTIN_OAUTH_CLIENT_ID
    )


def set_oauth_client_id(client_id: str) -> Dict[str, Any]:
    state = _load_state()
    state["oauth_client_id"] = (client_id or "").strip()
    _save_state(state)
    return {"oauth_configured": bool(oauth_client_id())}


# --------------------------------------------------------------------------
# 令牌解析（加密落盘 > gh CLI 复用；明文只在内存里短暂存在）
# --------------------------------------------------------------------------

def _stored_token() -> str:
    enc = str(_load_state().get("token_enc") or "")
    if not enc:
        return ""
    from app.core.crypto import decrypt_api_key

    return decrypt_api_key(enc)


def _stored_refresh_token() -> str:
    enc = str(_load_state().get("refresh_token_enc") or "")
    if not enc:
        return ""
    from app.core.crypto import decrypt_api_key

    return decrypt_api_key(enc)


def _oauth_token_expired(state: Dict[str, Any]) -> bool:
    exp = float(state.get("token_expires_at") or 0)
    return bool(exp) and time.time() >= exp - 60


async def _refresh_oauth_token() -> str:
    """用 refresh_token 换新访问令牌；失败明示重新连接，不静默失效。"""
    refresh = _stored_refresh_token()
    if not refresh:
        raise GitHubError(
            "GitHub 登录已过期，请在插件页重新连接账号。", "unauthorized",
        )
    import httpx

    try:
        async with httpx.AsyncClient(transport=_TRANSPORT, timeout=30.0) as client:
            resp = await client.post(
                f"{OAUTH_BASE}/oauth/access_token",
                data={
                    "client_id": oauth_client_id(),
                    "grant_type": "refresh_token",
                    "refresh_token": refresh,
                },
                headers={"Accept": "application/json"},
            )
            data = resp.json()
    except Exception as e:
        raise GitHubError(
            f"GitHub 登录刷新失败（连不上 GitHub：{type(e).__name__}），请稍后重试或重新连接。",
            "network",
        ) from e
    token = str(data.get("access_token") or "")
    if not token:
        state = _load_state()
        state["needs_reconnect"] = True
        _save_state(state)
        raise GitHubError(
            "GitHub 登录已过期且自动刷新失败，请在插件页重新连接账号。",
            "unauthorized",
        )
    from app.core.crypto import encrypt_api_key

    state = _load_state()
    state["token_enc"] = encrypt_api_key(token)
    if data.get("refresh_token"):
        state["refresh_token_enc"] = encrypt_api_key(str(data["refresh_token"]))
    if data.get("expires_in"):
        state["token_expires_at"] = time.time() + int(data["expires_in"])
    if data.get("refresh_token_expires_in"):
        state["refresh_expires_at"] = time.time() + int(data["refresh_token_expires_in"])
    state.pop("needs_reconnect", None)
    _save_state(state)
    return token


def _gh_cli_status(force: bool = False) -> Dict[str, Any]:
    """探测本机 gh CLI：装了没、登录了没。缺失/未登录都不是错误。"""
    now = time.time()
    if not force and _GH_CACHE["value"] is not None and now - _GH_CACHE["at"] < 60:
        return dict(_GH_CACHE["value"])
    result: Dict[str, Any] = {"available": False, "logged_in": False, "account": ""}
    gh = shutil.which("gh")
    if gh:
        result["available"] = True
        try:
            proc = subprocess.run(
                [gh, "auth", "status"], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=10,
            )
            text = f"{proc.stdout or ''}\n{proc.stderr or ''}"
            if proc.returncode == 0:
                result["logged_in"] = True
                m = re.search(r"account\s+([\w-]+)", text) or re.search(r"Logged in to \S+ as ([\w-]+)", text)
                result["account"] = m.group(1) if m else ""
        except (OSError, subprocess.TimeoutExpired):
            pass
    _GH_CACHE.update(at=now, value=dict(result))
    return result


def _gh_token() -> str:
    gh = shutil.which("gh")
    if not gh:
        return ""
    try:
        proc = subprocess.run(
            [gh, "auth", "token"], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=10,
        )
        return (proc.stdout or "").strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _resolve_token() -> tuple[str, str]:
    """返回 (token, 来源)。来源：oauth / pat / gh / ''（未连接）。"""
    state = _load_state()
    token = _stored_token()
    if token:
        return token, str(state.get("auth_method") or "pat")
    if state.get("auth_method") == "gh" or (state.get("installed") and not state.get("account")):
        gh_token = _gh_token()
        if gh_token:
            return gh_token, "gh"
    return "", ""


# --------------------------------------------------------------------------
# GitHub API 客户端（统一错误人话化 + 限流头记录）
# --------------------------------------------------------------------------

async def _api(
    method: str,
    path: str,
    *,
    token: Optional[str] = None,
    json_body: Optional[Dict[str, Any]] = None,
    params: Optional[Dict[str, Any]] = None,
    base: str = API_BASE,
) -> tuple[Any, Dict[str, str]]:
    import httpx

    _auto_refresh = False
    if token is None:
        token, _src = _resolve_token()
        _state0 = _load_state()
        if _src == "oauth" and _oauth_token_expired(_state0) and _stored_refresh_token():
            token = await _refresh_oauth_token()
        _auto_refresh = _src == "oauth" and bool(_stored_refresh_token())
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "libai-github-plugin",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with httpx.AsyncClient(
            transport=_TRANSPORT, timeout=30.0, follow_redirects=True,
        ) as client:
            resp = await client.request(
                method, f"{base}{path}", headers=headers, json=json_body, params=params,
            )
    except Exception as e:  # 网络层失败：不带令牌、不假成功
        raise GitHubError(
            f"连不上 GitHub（{type(e).__name__}），请检查网络后重试。", "network",
        ) from e

    if "x-ratelimit-remaining" in resp.headers:
        _RATE_LIMIT.update({
            "limit": resp.headers.get("x-ratelimit-limit", ""),
            "remaining": resp.headers.get("x-ratelimit-remaining", ""),
            "reset_at": resp.headers.get("x-ratelimit-reset", ""),
        })
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code < 400:
        return data, dict(resp.headers)

    message = str((data or {}).get("message") or "") if isinstance(data, dict) else ""
    remaining = resp.headers.get("x-ratelimit-remaining", "")
    if resp.status_code == 401 and _auto_refresh:
        # 访问令牌被提前撤销/过期：刷新一次再重试，仍失败才明示重连
        new_token = await _refresh_oauth_token()
        return await _api(method, path, token=new_token, json_body=json_body,
                          params=params, base=base)
    if resp.status_code == 401:
        raise GitHubError(
            "GitHub 令牌无效或已过期，请在插件页重新连接账号。", "unauthorized",
        )
    if resp.status_code in (403, 429) and (remaining == "0" or "rate limit" in message.lower()):
        reset = resp.headers.get("x-ratelimit-reset", "")
        when = ""
        if reset.isdigit():
            when = "，约 " + time.strftime("%H:%M", time.localtime(int(reset))) + " 恢复"
        raise GitHubError(
            f"GitHub 接口限流（未登录每小时 60 次、登录后 5000 次）{when}，请稍后再试。",
            "rate_limited",
        )
    if resp.status_code == 403:
        raise GitHubError(
            "GitHub 拒绝了这次操作：令牌权限不足，或仓库对当前账号不可写。"
            "请检查令牌的仓库权限范围。", "forbidden",
        )
    if resp.status_code == 404:
        raise GitHubError(
            "GitHub 上找不到这个仓库/资源，或当前账号没有访问权限（私有仓库需要令牌授权该仓库）。",
            "not_found",
        )
    if resp.status_code == 422:
        detail = ""
        errors = (data or {}).get("errors") if isinstance(data, dict) else None
        if isinstance(errors, list) and errors:
            detail = "；".join(str(e.get("message") or e.get("code") or "") for e in errors[:3])
        raise GitHubError(f"GitHub 校验未通过：{detail or message or '参数不合法'}。", "validation")
    raise GitHubError(
        f"GitHub 接口报错（HTTP {resp.status_code}）{('：' + message) if message else ''}。",
        "github_error",
    )


def _require_connected() -> tuple[str, str]:
    state = _load_state()
    if not state.get("installed"):
        raise GitHubError("GitHub 插件尚未安装，请先在插件页点「安装」。", "not_installed")
    token, source = _resolve_token()
    if not token:
        raise GitHubError(
            "GitHub 插件已安装但未连接账号，请在插件页点「连接账号」一键连接。",
            "not_connected",
        )
    return token, source


def _check_repo(repo: str) -> str:
    r = (repo or "").strip().removesuffix(".git").strip("/")
    r = re.sub(r"^https?://github\.com/", "", r)
    if not _REPO_RE.match(r):
        raise GitHubError(f"仓库名格式不对：「{repo}」，应为 owner/repo。", "bad_repo")
    return r


# --------------------------------------------------------------------------
# 安装 / 连接 / 断开 / 卸载（状态机）
# --------------------------------------------------------------------------

def install() -> Dict[str, Any]:
    state = _load_state()
    state["installed"] = True
    state.setdefault("installed_at", time.time())
    _save_state(state)
    return status()


def uninstall() -> Dict[str, Any]:
    """卸载：删本地令牌、账号、绑定与调用记录；远程仓库数据不动。"""
    state = _load_state()
    client_id = state.get("oauth_client_id", "")
    _save_state({"oauth_client_id": client_id} if client_id else {})
    return status()


def disconnect() -> Dict[str, Any]:
    """断开账号：只删本地令牌与账号信息，插件保持已安装。"""
    state = _load_state()
    for key in ("token_enc", "refresh_token_enc", "token_expires_at", "refresh_expires_at",
                "needs_reconnect", "account", "auth_method", "scopes", "connected_at", "device_flow"):
        state.pop(key, None)
    _save_state(state)
    return status()


async def _connect_with_token(token: str, method: str, oauth_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    data, headers = await _api("GET", "/user", token=token)
    state = _load_state()
    state["installed"] = True
    from app.core.crypto import encrypt_api_key

    state["token_enc"] = encrypt_api_key(token)
    state["auth_method"] = method
    state["account"] = {
        "login": data.get("login", ""),
        "name": data.get("name") or "",
        "avatar_url": data.get("avatar_url") or "",
        "html_url": data.get("html_url") or "",
    }
    scopes = headers.get("x-oauth-scopes", "")
    state["scopes"] = (
        [s.strip() for s in scopes.split(",") if s.strip()]
        if scopes else ["Fine-grained 令牌（权限范围在 GitHub 令牌设置中查看）"]
        if method == "pat" else []
    )
    state["connected_at"] = time.time()
    state.pop("device_flow", None)
    state.pop("needs_reconnect", None)
    if oauth_data and oauth_data.get("refresh_token"):
        state["refresh_token_enc"] = encrypt_api_key(str(oauth_data["refresh_token"]))
        if oauth_data.get("expires_in"):
            state["token_expires_at"] = time.time() + int(oauth_data["expires_in"])
        if oauth_data.get("refresh_token_expires_in"):
            state["refresh_expires_at"] = time.time() + int(oauth_data["refresh_token_expires_in"])
    else:
        for _k in ("refresh_token_enc", "token_expires_at", "refresh_expires_at"):
            state.pop(_k, None)
    _save_state(state)
    return status()


async def connect_pat(token: str) -> Dict[str, Any]:
    token = (token or "").strip()
    if not token:
        raise GitHubError("请粘贴刚在 GitHub 创建的令牌。", "empty_token")
    return await _connect_with_token(token, "pat")


async def connect_gh() -> Dict[str, Any]:
    """复用本机 gh CLI 登录态：不落盘令牌，只记账号与来源。"""
    token = _gh_token()
    if not token:
        raise GitHubError(
            "本机 gh 未登录，请用「打开 GitHub 创建令牌」连接。", "gh_unavailable",
        )
    data, _headers = await _api("GET", "/user", token=token)
    state = _load_state()
    state["installed"] = True
    state.pop("token_enc", None)
    state["auth_method"] = "gh"
    state["account"] = {
        "login": data.get("login", ""), "name": data.get("name") or "",
        "avatar_url": data.get("avatar_url") or "", "html_url": data.get("html_url") or "",
    }
    state["scopes"] = ["复用本机 gh CLI 登录态（权限以 gh 授权为准）"]
    state["connected_at"] = time.time()
    _save_state(state)
    return status()


async def device_flow_start() -> Dict[str, Any]:
    client_id = oauth_client_id()
    if not client_id:
        raise GitHubError(
            "设备码登录未配置，请在高级连接方式里粘贴令牌连接。", "oauth_not_configured",
        )
    import httpx

    try:
        async with httpx.AsyncClient(transport=_TRANSPORT, timeout=30.0) as client:
            resp = await client.post(
                f"{OAUTH_BASE}/device/code",
                data={"client_id": client_id, "scope": OAUTH_SCOPE},
                headers={"Accept": "application/json"},
            )
            data = resp.json()
    except Exception as e:
        raise GitHubError(f"连不上 GitHub 设备码服务（{type(e).__name__}）。", "network") from e
    if not data.get("device_code"):
        raise GitHubError(
            "GitHub 设备码申请失败：请稍后重试，或在高级连接方式里粘贴令牌连接。",
            "oauth_error",
        )
    from app.core.crypto import encrypt_api_key

    state = _load_state()
    state["device_flow"] = {
        "device_code_enc": encrypt_api_key(str(data["device_code"])),
        "user_code": data.get("user_code", ""),
        "verification_uri": data.get("verification_uri", "https://github.com/login/device"),
        "expires_at": time.time() + int(data.get("expires_in") or 900),
        "interval": int(data.get("interval") or 5),
    }
    _save_state(state)
    flow = state["device_flow"]
    return {
        "user_code": flow["user_code"],
        "verification_uri": flow["verification_uri"],
        "expires_in": int(data.get("expires_in") or 900),
        "interval": flow["interval"],
    }


async def device_flow_poll() -> Dict[str, Any]:
    state = _load_state()
    flow = state.get("device_flow") or {}
    if not flow:
        raise GitHubError("没有进行中的设备码登录，请先点「设备码登录」。", "oauth_error")
    if time.time() > float(flow.get("expires_at") or 0):
        state.pop("device_flow", None)
        _save_state(state)
        raise GitHubError("设备码已过期，请重新发起登录。", "oauth_expired")
    from app.core.crypto import decrypt_api_key
    import httpx

    try:
        async with httpx.AsyncClient(transport=_TRANSPORT, timeout=30.0) as client:
            resp = await client.post(
                f"{OAUTH_BASE}/oauth/access_token",
                data={
                    "client_id": oauth_client_id(),
                    "device_code": decrypt_api_key(str(flow.get("device_code_enc") or "")),
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
                headers={"Accept": "application/json"},
            )
            data = resp.json()
    except Exception as e:
        raise GitHubError(f"连不上 GitHub 设备码服务（{type(e).__name__}）。", "network") from e
    error = str(data.get("error") or "")
    if error == "authorization_pending":
        return {"pending": True, "interval": flow.get("interval", 5)}
    if error == "slow_down":
        return {"pending": True, "interval": int(data.get("interval") or 10)}
    if error:
        state.pop("device_flow", None)
        _save_state(state)
        human = {
            "expired_token": "设备码已过期，请重新发起登录。",
            "access_denied": "你在 GitHub 上拒绝了授权，未连接。",
        }.get(error, f"GitHub 设备码登录失败（{error}）。")
        raise GitHubError(human, "oauth_error")
    token = str(data.get("access_token") or "")
    if not token:
        raise GitHubError("GitHub 未返回访问令牌，请重试。", "oauth_error")
    result = await _connect_with_token(token, "oauth", oauth_data=data)
    return {"pending": False, "status": result}


def status() -> Dict[str, Any]:
    state = _load_state()
    account = state.get("account") or {}
    _token, source = _resolve_token() if state.get("installed") else ("", "")
    gh = _gh_cli_status()
    if source == "gh" and not account.get("login") and gh.get("account"):
        account = {"login": gh["account"], "name": "", "avatar_url": "",
                   "html_url": f"https://github.com/{gh['account']}"}
    connected = bool(source) and bool(account.get("login") or source == "gh")
    return {
        "installed": bool(state.get("installed")),
        "connected": connected,
        "account": account if connected else {},
        "auth_method": source if connected else "",
        "scopes": state.get("scopes") or [],
        "connected_at": state.get("connected_at") or 0,
        "oauth_configured": bool(oauth_client_id()),
        "needs_reconnect": bool(state.get("needs_reconnect")),
        "gh": gh,
        "rate_limit": dict(_RATE_LIMIT),
        "recent_calls": state.get("recent_calls") or [],
    }


# --------------------------------------------------------------------------
# 只读工具
# --------------------------------------------------------------------------

def _repo_brief(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "full_name": item.get("full_name", ""),
        "html_url": item.get("html_url", ""),
        "description": item.get("description") or "",
        "private": bool(item.get("private")),
        "language": item.get("language") or "",
        "stars": item.get("stargazers_count", 0),
        "default_branch": item.get("default_branch", ""),
        "updated_at": item.get("updated_at", ""),
    }


async def _tool(tool: str, repo: str, coro_factory) -> Dict[str, Any]:
    try:
        result = await coro_factory()
        _record_call(tool, repo, True)
        return result
    except GitHubError as e:
        _record_call(tool, repo, False, str(e))
        return {"success": False, "error": str(e), "code": e.code, "repo": repo}


async def search_repos(query: str, limit: int = 10) -> Dict[str, Any]:
    async def _run():
        _require_connected()
        data, _ = await _api("GET", "/search/repositories", params={
            "q": query, "per_page": max(1, min(int(limit or 10), 30)), "sort": "stars",
        })
        return {"success": True, "total": data.get("total_count", 0),
                "repos": [_repo_brief(i) for i in data.get("items") or []]}
    return await _tool("github_search_repos", "", _run)


async def list_my_repos(limit: int = 30) -> Dict[str, Any]:
    async def _run():
        _require_connected()
        data, _ = await _api("GET", "/user/repos", params={
            "per_page": max(1, min(int(limit or 30), 100)), "sort": "updated",
            "affiliation": "owner,collaborator,organization_member",
        })
        return {"success": True, "repos": [_repo_brief(i) for i in data or []]}
    return await _tool("github_list_my_repos", "", _run)


async def get_repo_tree(repo: str, ref: str = "", path: str = "") -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        tree_ref = ref or "HEAD"
        data, _ = await _api("GET", f"/repos/{repo}/git/trees/{quote(tree_ref, safe='')}",
                             params={"recursive": "1"})
        prefix = (path or "").strip("/")
        entries = [
            {"path": e.get("path", ""), "type": e.get("type", ""), "size": e.get("size", 0)}
            for e in data.get("tree") or []
            if not prefix or str(e.get("path", "")).startswith(prefix + "/") or e.get("path") == prefix
        ]
        return {"success": True, "repo": repo, "ref": tree_ref,
                "html_url": f"https://github.com/{repo}/tree/{tree_ref}",
                "truncated": bool(data.get("truncated")), "entries": entries[:500]}
    return await _tool("github_get_repo_tree", repo, _run)


async def read_file(repo: str, path: str, ref: str = "") -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        params = {"ref": ref} if ref else None
        data, _ = await _api(
            "GET", f"/repos/{repo}/contents/{quote(path.strip('/'), safe='/')}", params=params,
        )
        if isinstance(data, list):
            return {"success": True, "repo": repo, "path": path, "is_dir": True,
                    "entries": [{"name": e.get("name", ""), "type": e.get("type", ""),
                                 "path": e.get("path", "")} for e in data]}
        content = ""
        if data.get("encoding") == "base64" and data.get("content"):
            content = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
        truncated = len(content) > _READ_FILE_CAP
        return {"success": True, "repo": repo, "path": path,
                "html_url": data.get("html_url", ""), "sha": data.get("sha", ""),
                "content": content[:_READ_FILE_CAP], "truncated": truncated}
    return await _tool("github_read_file", repo, _run)


def _issue_brief(item: Dict[str, Any], repo: str) -> Dict[str, Any]:
    return {
        "repo": repo, "number": item.get("number"), "title": item.get("title", ""),
        "state": item.get("state", ""), "author": (item.get("user") or {}).get("login", ""),
        "html_url": item.get("html_url", ""), "updated_at": item.get("updated_at", ""),
        "labels": [l.get("name", "") for l in item.get("labels") or [] if isinstance(l, dict)],
    }


async def list_issues(repo: str, state: str = "open", limit: int = 20) -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        data, _ = await _api("GET", f"/repos/{repo}/issues", params={
            "state": state or "open", "per_page": max(1, min(int(limit or 20), 50)),
        })
        # issues 接口混入 PR，剔掉带 pull_request 的
        items = [i for i in data or [] if not i.get("pull_request")]
        return {"success": True, "repo": repo,
                "issues": [_issue_brief(i, repo) for i in items]}
    return await _tool("github_list_issues", repo, _run)


async def get_issue(repo: str, number: int) -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        data, _ = await _api("GET", f"/repos/{repo}/issues/{int(number)}")
        comments, _ = await _api("GET", f"/repos/{repo}/issues/{int(number)}/comments",
                                 params={"per_page": 30})
        return {"success": True, **_issue_brief(data, repo),
                "body": (data.get("body") or "")[:20000],
                "comments": [{"author": (c.get("user") or {}).get("login", ""),
                              "body": (c.get("body") or "")[:5000],
                              "html_url": c.get("html_url", "")} for c in comments or []]}
    return await _tool("github_get_issue", repo, _run)


async def _gh_api_fallback(path: str) -> Optional[Any]:
    """gh CLI 补充通道：API 被限流/无权限时用 gh 的登录态再试一次。"""
    gh = shutil.which("gh")
    if not gh or not _gh_cli_status().get("logged_in"):
        return None
    try:
        proc = await asyncio.to_thread(
            subprocess.run, [gh, "api", path], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
        if proc.returncode != 0:
            return None
        return json.loads(proc.stdout or "null")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


async def list_pulls(repo: str, state: str = "open", limit: int = 20) -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        try:
            data, _ = await _api("GET", f"/repos/{repo}/pulls", params={
                "state": state or "open", "per_page": max(1, min(int(limit or 20), 50)),
            })
            via = "api"
        except GitHubError:
            data = await _gh_api_fallback(f"repos/{repo}/pulls?state={state or 'open'}")
            if data is None:
                raise
            via = "gh"
        return {"success": True, "repo": repo, "via": via, "pulls": [
            {**_issue_brief(i, repo),
             "head": (i.get("head") or {}).get("ref", ""),
             "base": (i.get("base") or {}).get("ref", ""),
             "draft": bool(i.get("draft"))}
            for i in data or []]}
    return await _tool("github_list_pulls", repo, _run)


async def get_pull(repo: str, number: int) -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        data, _ = await _api("GET", f"/repos/{repo}/pulls/{int(number)}")
        return {"success": True, **_issue_brief(data, repo),
                "body": (data.get("body") or "")[:20000],
                "head": (data.get("head") or {}).get("ref", ""),
                "base": (data.get("base") or {}).get("ref", ""),
                "mergeable": data.get("mergeable"), "merged": bool(data.get("merged")),
                "changed_files": data.get("changed_files", 0),
                "additions": data.get("additions", 0), "deletions": data.get("deletions", 0)}
    return await _tool("github_get_pull", repo, _run)


async def list_checks(repo: str, ref: str = "") -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        check_ref = ref or "HEAD"
        try:
            data, _ = await _api(
                "GET", f"/repos/{repo}/commits/{quote(check_ref, safe='')}/check-runs",
                params={"per_page": 50},
            )
            via = "api"
        except GitHubError:
            data = await _gh_api_fallback(f"repos/{repo}/commits/{check_ref}/check-runs")
            if data is None:
                raise
            via = "gh"
        runs = (data or {}).get("check_runs") or []
        return {"success": True, "repo": repo, "ref": check_ref, "via": via,
                "html_url": f"https://github.com/{repo}/actions",
                "checks": [{"name": r.get("name", ""), "status": r.get("status", ""),
                            "conclusion": r.get("conclusion") or "",
                            "html_url": r.get("html_url", "")} for r in runs]}
    return await _tool("github_list_checks", repo, _run)


async def list_releases(repo: str, limit: int = 10) -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        data, _ = await _api("GET", f"/repos/{repo}/releases", params={
            "per_page": max(1, min(int(limit or 10), 30)),
        })
        return {"success": True, "repo": repo, "releases": [
            {"tag": r.get("tag_name", ""), "name": r.get("name") or "",
             "published_at": r.get("published_at", ""), "html_url": r.get("html_url", ""),
             "prerelease": bool(r.get("prerelease"))} for r in data or []]}
    return await _tool("github_list_releases", repo, _run)


# --------------------------------------------------------------------------
# 写工具（全部 WRITE：确认卡参数带仓库 / 分支 / 文件）
# --------------------------------------------------------------------------

async def create_issue(repo: str, title: str, body: str = "") -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        data, _ = await _api("POST", f"/repos/{repo}/issues",
                             json_body={"title": title, "body": body or ""})
        return {"success": True, **_issue_brief(data, repo)}
    return await _tool("github_create_issue", repo, _run)


async def comment_issue(repo: str, number: int, body: str) -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        data, _ = await _api("POST", f"/repos/{repo}/issues/{int(number)}/comments",
                             json_body={"body": body})
        return {"success": True, "repo": repo, "number": int(number),
                "html_url": data.get("html_url", "")}
    return await _tool("github_comment_issue", repo, _run)


async def create_branch(repo: str, branch: str, from_ref: str = "") -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        base_ref = from_ref
        if not base_ref:
            repo_data, _ = await _api("GET", f"/repos/{repo}")
            base_ref = repo_data.get("default_branch") or "main"
        ref_data, _ = await _api(
            "GET", f"/repos/{repo}/git/ref/heads/{quote(base_ref, safe='/')}",
        )
        sha = ((ref_data.get("object") or {}).get("sha") or "")
        data, _ = await _api("POST", f"/repos/{repo}/git/refs",
                             json_body={"ref": f"refs/heads/{branch}", "sha": sha})
        return {"success": True, "repo": repo, "branch": branch, "from_ref": base_ref,
                "sha": sha, "html_url": f"https://github.com/{repo}/tree/{branch}"}
    return await _tool("github_create_branch", repo, _run)


async def _commit_file_raw(repo: str, path: str, content: str, message: str,
                           branch: str = "") -> Dict[str, Any]:
    """Contents API 建/改单个文件（已存在带 sha 更新）。"""
    clean = path.strip("/")
    params = {"ref": branch} if branch else None
    sha = ""
    try:
        existing, _ = await _api(
            "GET", f"/repos/{repo}/contents/{quote(clean, safe='/')}", params=params,
        )
        if isinstance(existing, dict):
            sha = existing.get("sha") or ""
    except GitHubError as e:
        if e.code != "not_found":
            raise
    body: Dict[str, Any] = {
        "message": message or f"更新 {clean}",
        "content": base64.b64encode(content.encode("utf-8")).decode(),
    }
    if sha:
        body["sha"] = sha
    if branch:
        body["branch"] = branch
    data, _ = await _api(
        "PUT", f"/repos/{repo}/contents/{quote(clean, safe='/')}", json_body=body,
    )
    commit = data.get("commit") or {}
    return {"path": clean, "created": not sha, "commit_sha": commit.get("sha", ""),
            "html_url": (data.get("content") or {}).get("html_url", "")}


async def commit_file(repo: str, path: str, content: str, message: str = "",
                      branch: str = "") -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        result = await _commit_file_raw(repo, path, content, message, branch)
        return {"success": True, "repo": repo, "branch": branch or "(默认分支)", **result}
    return await _tool("github_commit_file", repo, _run)


async def create_pull(repo: str, title: str, head: str, base: str = "",
                      body: str = "") -> Dict[str, Any]:
    repo = _check_repo(repo)

    async def _run():
        _require_connected()
        base_ref = base
        if not base_ref:
            repo_data, _ = await _api("GET", f"/repos/{repo}")
            base_ref = repo_data.get("default_branch") or "main"
        data, _ = await _api("POST", f"/repos/{repo}/pulls", json_body={
            "title": title, "head": head, "base": base_ref, "body": body or "",
        })
        return {"success": True, **_issue_brief(data, repo), "head": head, "base": base_ref}
    return await _tool("github_create_pull", repo, _run)


# --------------------------------------------------------------------------
# 作品 ↔ 仓库绑定与稿件同步（不自动推送：同步动作本身走确认）
# --------------------------------------------------------------------------

async def _ensure_binding_table(db) -> None:
    await db.execute("""
        CREATE TABLE IF NOT EXISTS github_bindings (
            novel_id TEXT PRIMARY KEY,
            novel_title TEXT DEFAULT '',
            repo TEXT NOT NULL,
            branch TEXT DEFAULT '',
            path_prefix TEXT DEFAULT '',
            bound_at REAL DEFAULT 0,
            last_sync_at REAL DEFAULT 0,
            last_sync_detail TEXT DEFAULT ''
        )
    """)
    await db.commit()


async def list_bindings() -> List[Dict[str, Any]]:
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        await _ensure_binding_table(db)
        async with db.execute("SELECT * FROM github_bindings ORDER BY bound_at DESC") as cur:
            rows = await cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        await db.close()


async def bind_novel(novel_id: str, repo: str, branch: str = "",
                     path_prefix: str = "") -> Dict[str, Any]:
    repo = _check_repo(repo)
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        await _ensure_binding_table(db)
        title = ""
        try:
            async with db.execute("SELECT title FROM novels WHERE id = ?", (novel_id,)) as cur:
                row = await cur.fetchone()
            title = row[0] if row else ""
        except Exception:
            title = ""
        await db.execute(
            """INSERT INTO github_bindings (novel_id, novel_title, repo, branch, path_prefix, bound_at)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(novel_id) DO UPDATE SET novel_title=excluded.novel_title,
                 repo=excluded.repo, branch=excluded.branch,
                 path_prefix=excluded.path_prefix, bound_at=excluded.bound_at""",
            (novel_id, title, repo, branch or "", (path_prefix or "").strip("/"), time.time()),
        )
        await db.commit()
        return {"novel_id": novel_id, "novel_title": title, "repo": repo,
                "branch": branch or "", "path_prefix": (path_prefix or "").strip("/"),
                "html_url": f"https://github.com/{repo}"}
    finally:
        await db.close()


async def clear_bindings() -> None:
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        await _ensure_binding_table(db)
        await db.execute("DELETE FROM github_bindings")
        await db.commit()
    finally:
        await db.close()


async def unbind_novel(novel_id: str) -> bool:
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        await _ensure_binding_table(db)
        cur = await db.execute("DELETE FROM github_bindings WHERE novel_id = ?", (novel_id,))
        await db.commit()
        return cur.rowcount > 0
    finally:
        await db.close()


async def list_novels_for_binding() -> List[Dict[str, Any]]:
    from app.core.database import get_standalone_db

    db = await get_standalone_db()
    try:
        async with db.execute(
            "SELECT id, title FROM novels ORDER BY updated_at DESC LIMIT 200"
        ) as cur:
            rows = await cur.fetchall()
        return [{"id": r[0], "title": r[1]} for r in rows]
    except Exception:
        return []
    finally:
        await db.close()


def _safe_filename(title: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "_", (title or "").strip()) or "未命名"
    return name[:60]


async def sync_novel(novel_id: str) -> Dict[str, Any]:
    """把绑定作品的稿件（章节 Markdown + 作品说明）提交到绑定仓库。

    每个文件一次 Contents API 提交；不自动推送——本函数只被用户点击
    或 WRITE 确认后的 Agent 工具调用。
    """
    bindings = await list_bindings()
    binding = next((b for b in bindings if b["novel_id"] == novel_id), None)
    if not binding:
        return {"success": False, "error": "这部作品还没有绑定 GitHub 仓库，请先在插件页绑定。",
                "code": "not_bound"}
    repo = binding["repo"]

    async def _run():
        _require_connected()
        from app.core.database import get_standalone_db

        db = await get_standalone_db()
        try:
            async with db.execute(
                "SELECT title, description FROM novels WHERE id = ?", (novel_id,)
            ) as cur:
                novel = await cur.fetchone()
            if not novel:
                raise GitHubError("找不到这部作品（可能已被删除）。", "not_found")
            async with db.execute(
                """SELECT chapter_number, title, content FROM chapters
                   WHERE novel_id = ? ORDER BY chapter_number ASC""", (novel_id,),
            ) as cur:
                chapters = await cur.fetchall()
        finally:
            await db.close()
        prefix = (binding.get("path_prefix") or "").strip("/")
        base = f"{prefix}/" if prefix else ""
        branch = binding.get("branch") or ""
        stamp = time.strftime("%Y-%m-%d %H:%M")
        files: List[Dict[str, Any]] = []
        readme = (f"# {novel[0]}\n\n{novel[1] or ''}\n\n"
                  f"由梨白同步于 {stamp}，共 {len(chapters)} 章。\n")
        files.append(await _commit_file_raw(
            repo, f"{base}README.md", readme, f"同步《{novel[0]}》作品说明（{stamp}）", branch))
        for number, title, content in chapters:
            path = f"{base}chapters/{int(number):04d}-{_safe_filename(title)}.md"
            text = f"# {title}\n\n{content or ''}\n"
            files.append(await _commit_file_raw(
                repo, path, text, f"同步《{novel[0]}》第{number}章（{stamp}）", branch))
        from app.core.database import get_standalone_db as _db2

        db = await _db2()
        try:
            await _ensure_binding_table(db)
            await db.execute(
                "UPDATE github_bindings SET last_sync_at = ?, last_sync_detail = ? WHERE novel_id = ?",
                (time.time(), f"{len(files)} 个文件", novel_id),
            )
            await db.commit()
        finally:
            await db.close()
        return {"success": True, "repo": repo, "branch": branch or "(默认分支)",
                "novel_id": novel_id, "novel_title": novel[0],
                "html_url": f"https://github.com/{repo}",
                "files": files, "file_count": len(files)}
    return await _tool("github_sync_novel", repo, _run)


# --------------------------------------------------------------------------
# Agent 工具注册（只读 READ 静默 / 写 WRITE 先问我工单确认）
# --------------------------------------------------------------------------

_TOOLS_REGISTERED = False

_TOOL_DEFS = [
    # (name, func, level, description, schema properties, required)
    ("github_search_repos", search_repos, "READ",
     "在 GitHub 上搜索仓库（关键词/语言/topic 等 GitHub 搜索语法）。结果带仓库全名与链接。",
     {"query": {"type": "string", "description": "搜索词，如 novel editor language:python"},
      "limit": {"type": "integer", "description": "条数，默认 10"}}, ["query"]),
    ("github_list_my_repos", list_my_repos, "READ",
     "列出当前 GitHub 账号可访问的仓库（自己的 + 协作的），带全名与链接。",
     {"limit": {"type": "integer", "description": "条数，默认 30"}}, []),
    ("github_get_repo_tree", get_repo_tree, "READ",
     "查看 GitHub 仓库目录树（递归）。repo 为 owner/repo。",
     {"repo": {"type": "string"}, "ref": {"type": "string", "description": "分支/标签，留空默认分支"},
      "path": {"type": "string", "description": "只看该子目录"}}, ["repo"]),
    ("github_read_file", read_file, "READ",
     "读取 GitHub 仓库里的文件内容（或列目录）。",
     {"repo": {"type": "string"}, "path": {"type": "string", "description": "文件路径"},
      "ref": {"type": "string", "description": "分支/标签，留空默认分支"}}, ["repo", "path"]),
    ("github_list_issues", list_issues, "READ",
     "列出 GitHub 仓库的 Issues。",
     {"repo": {"type": "string"}, "state": {"type": "string", "description": "open/closed/all"},
      "limit": {"type": "integer"}}, ["repo"]),
    ("github_get_issue", get_issue, "READ",
     "查看某个 Issue 的详情与评论。",
     {"repo": {"type": "string"}, "number": {"type": "integer"}}, ["repo", "number"]),
    ("github_list_pulls", list_pulls, "READ",
     "列出 GitHub 仓库的 Pull Requests。",
     {"repo": {"type": "string"}, "state": {"type": "string", "description": "open/closed/all"},
      "limit": {"type": "integer"}}, ["repo"]),
    ("github_get_pull", get_pull, "READ",
     "查看某个 Pull Request 的详情（分支、改动量、是否可合并）。",
     {"repo": {"type": "string"}, "number": {"type": "integer"}}, ["repo", "number"]),
    ("github_list_checks", list_checks, "READ",
     "查看 GitHub 仓库某分支/提交的 Actions checks 状态。",
     {"repo": {"type": "string"}, "ref": {"type": "string", "description": "分支名或提交 SHA，留空默认分支"}},
     ["repo"]),
    ("github_list_releases", list_releases, "READ",
     "列出 GitHub 仓库的 Releases。",
     {"repo": {"type": "string"}, "limit": {"type": "integer"}}, ["repo"]),
    ("github_create_issue", create_issue, "WRITE",
     "在 GitHub 仓库新建 Issue。执行前经用户确认（确认卡写明仓库）。",
     {"repo": {"type": "string", "description": "owner/repo"},
      "title": {"type": "string"}, "body": {"type": "string"}}, ["repo", "title"]),
    ("github_comment_issue", comment_issue, "WRITE",
     "给 GitHub Issue / PR 发评论。执行前经用户确认（确认卡写明仓库与编号）。",
     {"repo": {"type": "string"}, "number": {"type": "integer"},
      "body": {"type": "string"}}, ["repo", "number", "body"]),
    ("github_create_branch", create_branch, "WRITE",
     "在 GitHub 仓库新建分支。执行前经用户确认（确认卡写明仓库与分支）。",
     {"repo": {"type": "string"}, "branch": {"type": "string", "description": "新分支名"},
      "from_ref": {"type": "string", "description": "源分支，留空默认分支"}}, ["repo", "branch"]),
    ("github_commit_file", commit_file, "WRITE",
     "把文件内容提交到 GitHub 仓库（新建或更新）。执行前经用户确认（确认卡写明仓库/分支/文件）。",
     {"repo": {"type": "string"}, "path": {"type": "string", "description": "仓库内文件路径"},
      "content": {"type": "string", "description": "文件全文"},
      "message": {"type": "string", "description": "提交说明"},
      "branch": {"type": "string", "description": "目标分支，留空默认分支"}},
     ["repo", "path", "content"]),
    ("github_create_pull", create_pull, "WRITE",
     "在 GitHub 仓库开 Pull Request。执行前经用户确认（确认卡写明仓库与分支）。",
     {"repo": {"type": "string"}, "title": {"type": "string"},
      "head": {"type": "string", "description": "源分支"},
      "base": {"type": "string", "description": "目标分支，留空默认分支"},
      "body": {"type": "string"}}, ["repo", "title", "head"]),
    ("github_sync_novel", sync_novel, "WRITE",
     "把已绑定仓库的作品稿件（全部章节 Markdown）同步提交到 GitHub。执行前经用户确认，不会自动推送。",
     {"novel_id": {"type": "string", "description": "作品 id（须已在插件页绑定仓库）"}},
     ["novel_id"]),
]


def register_github_tools() -> None:
    global _TOOLS_REGISTERED
    try:
        from app.core.agent_tool_registry import AgentToolRegistry

        if _TOOLS_REGISTERED and "github_search_repos" in AgentToolRegistry.get_tool_names():
            return
        for name, func, level, description, props, required in _TOOL_DEFS:
            AgentToolRegistry.register_tool(
                name=name,
                description=description + "（需先在插件页安装 GitHub 插件并连接账号）",
                func=func,
                schema={"type": "object", "properties": props, "required": required},
                category="github",
                permission_level=level,
            )
        _TOOLS_REGISTERED = True
        logger.info("[GitHubPlugin] 已注册 %d 个 GitHub Agent 工具（只读 READ / 写 WRITE）",
                    len(_TOOL_DEFS))
    except Exception as e:
        logger.warning("[GitHubPlugin] 注册 Agent 工具失败（插件页仍可用）: %s", type(e).__name__)
