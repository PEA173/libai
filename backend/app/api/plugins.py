"""插件管理 API（/api/plugins/*）+ 自然语言安装的 Agent 工具。

对标 DeepSeek Harness 的插件页：内置插件配置 / 已安装插件 / 添加插件（npm / GitHub / 本地目录）。
本路由只做编排与鉴权边界，安装与能力适配全部委托给
`app.services.plugin_manager`，不重复实现 MCP / 技能 / 工具注册逻辑。

自然语言安装：register_plugin_agent_tools() 把 5 个工具挂到 AgentToolRegistry，
全局 AI 助手在对话中说「帮我装一下 xxx 插件」即可触发；写操作（装/启/停/卸）
默认 permission_level=WRITE，走既有确认门，不静默执行。
"""
import logging

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Any, Dict, List, Optional
from app.middleware.auth import require_auth

logger = logging.getLogger(__name__)

plugins_router = APIRouter(prefix="/plugins", tags=["插件管理"])


# --------------------------------------------------------------------------
# 请求模型
# --------------------------------------------------------------------------

class InstallPluginRequest(BaseModel):
    source: str = Field(description="npm 包名 / GitHub 仓库 / 本地目录 / 远程清单 URL")
    source_type: str = Field(default="", description="npm|github|local|remote，留空自动识别")
    install_source: str = Field(default="", description="npm registry（留空用默认源）")
    enable: bool = Field(default=True, description="安装后立即启用")


class DetectPluginRequest(BaseModel):
    path: str = Field(description="本地插件目录（用于安装前预览清单）")


class ScaffoldPluginRequest(BaseModel):
    name: str = Field(description="插件名（同时作为目录名与插件 id）")
    kind: str = Field(default="skill", description="skill | mcp | tools | openapi")
    description: str = Field(default="", description="插件描述")
    when_to_use: str = Field(default="", description="使用场景（技能类插件写入 keywords）")
    enable: bool = Field(default=True, description="生成后立即安装并启用")
    overwrite: bool = Field(default=False, description="同名目录已存在时是否覆盖")


# --------------------------------------------------------------------------
# T-021C：真装 DSH 原生插件（PLUGIN_NATIVE 开关控制，默认关闭）
#
# 与下面的 /plugins/* 不同：这一组**真的调用 dsh CLI** 往 profile 里装 npm 包，
# 判定只认脚本回报的三条证据（dump-config 命中 + dependencies + bundles）。
# 开关关闭时返回 409 并说明原因，不返回任何「看起来可用」的乐观结果。
# --------------------------------------------------------------------------

@plugins_router.get("/native/status")
async def native_plugin_status(profile: str = ""):
    """只读：开关状态 + 该 profile 已声明的插件与 bundles。"""
    from app.services import dsh_native_plugins as np
    prof = (profile or "").strip() or np.default_profile()
    err = np.validate_profile(prof)
    if err:
        return JSONResponse(status_code=400,
                            content={"code": 400, "success": False, "message": err, "data": None})
    return {"code": 0, "message": "success", "data": np.status(prof)}


@plugins_router.post("/native/install")
async def native_plugin_install(payload: dict):
    """真装一个 DSH 原生插件到指定 profile（受 PLUGIN_NATIVE 开关保护）。"""
    from app.services import dsh_native_plugins as np
    if not np.native_enabled():
        return JSONResponse(
            status_code=409,
            content={
                "code": 409,
                "success": False,
                "message": "插件原生安装未开启（PLUGIN_NATIVE）：当前只有旧兼容链路，装不出真正生效的插件。",
                "data": {"switch": "PLUGIN_NATIVE", "hint": "设置 PLUGIN_NATIVE=dsh 后重启后端再试"},
            },
        )
    package = str(payload.get("package") or payload.get("name") or "").strip()
    if not package:
        return JSONResponse(status_code=400,
                            content={"code": 400, "success": False, "message": "缺少 package", "data": None})
    prof = str(payload.get("profile") or "").strip() or np.default_profile()
    err = np.validate_profile(prof)
    if err:
        return JSONResponse(status_code=400,
                            content={"code": 400, "success": False, "message": err, "data": None})
    check_only = bool(payload.get("check_only"))
    result = await asyncio.to_thread(np.install, prof, package, check_only)
    ok = bool(result.get("ok"))
    if check_only:
        # 只检查没真装：不登记下载中心，避免「已安装」假成功
        return JSONResponse(
            status_code=200 if ok else 502,
            content={
                "code": 0 if ok else 502,
                "success": ok,
                "message": "检查通过（未安装）" if ok else (result.get("error") or "检查未通过"),
                "data": result,
            },
        )
    try:
        from app.services.download_task_store import record_task as _dl_record
        _dl_record(kind="plugin", ref_id=f"native:{prof}:{package}", title=f"插件 {package}",
                   status="completed" if ok else "failed", percent=100 if ok else 0,
                   message="已安装，重启后生效" if ok else str(result.get("error") or "安装失败"))
    except Exception:
        pass
    return JSONResponse(
        status_code=200 if ok else 502,
        content={
            "code": 0 if ok else 502,
            "success": ok,
            "message": "已安装（三条证据齐全），重启 profile 后生效" if ok else (result.get("error") or "安装失败"),
            "data": result,
        },
    )


# --------------------------------------------------------------------------
# 只读
# --------------------------------------------------------------------------

@plugins_router.get("")
async def list_plugins_api():
    """列出已安装插件 + 内置插件目录 + 统计。"""
    from app.services import plugin_manager as pm
    installed = [r.to_dict() for r in await pm.list_plugins()]
    return {
        "code": 0,
        "message": "success",
        "data": {
            "installed": installed,
            "builtins": pm.builtin_plugins(),
            "stats": await pm.plugin_stats(),
            # 当前权限档是否允许在本机起进程：界面据此在启用前如实提示
            "spawn_policy": pm.spawn_policy_snapshot(),
        },
    }

@plugins_router.get("/widgets")
async def list_widgets_api():
    """全局挂件聚合 —— 已下线（T-030 D-2）。

    原实现依赖 dsh_compat 的 Web sidecar（模拟 DSH 宿主 API 来跑插件的 lib/index.js）。
    该链路是「假件」（getBalance 恒 null 等），已随 dsh_compat 一并移除。
    这里保留端点只为让老前端不 404：返回空列表 + 明确说明。
    """
    return {
        "code": 0,
        "message": "success",
        "data": {
            "widgets": [],
            "note": "插件挂件链路已下线（dsh_compat 于 T-030 D-2 移除）；如需挂件请用 DSH 桌面端。",
        },
    }

@plugins_router.get("/widget-code")
async def plugin_widget_code(url: str):
    """同源代理 sidecar 的 widget.js，供宿主页面改写资源为绝对地址后注入。

    只允许 127.0.0.1/localhost 的本地 sidecar，避免变成任意 URL 代理。
    """
    import re
    from urllib.parse import urljoin, urlparse
    import httpx
    from fastapi.responses import PlainTextResponse

    parsed = urlparse(url)
    if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise HTTPException(status_code=400, detail="只允许本地 sidecar URL")
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.get(url)
        text = resp.text
        ctype = resp.headers.get("content-type", "")
    if "html" in ctype or text.lstrip().startswith("<"):
        m = re.search(r'<script[^>]+src=["\']([^"\']+)["\']', text)
        if not m:
            raise HTTPException(status_code=404, detail="插件页面没有脚本入口")
        script_url = urljoin(url, m.group(1))
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get(script_url)
        text = resp.text
    return PlainTextResponse(text, media_type="text/javascript")

@plugins_router.get("/builtins")
async def list_builtin_plugins():
    from app.services import plugin_manager as pm
    return {"code": 0, "message": "success", "data": {"builtins": pm.builtin_plugins()}}


# --------------------------------------------------------------------------
# 微插件工作台（manifest.json + index.html 轻量可视化微应用）
# 注意：静态前缀 /workbench/* 必须挂在 /{plugin_id} 通配之前
# --------------------------------------------------------------------------

class MicroPluginCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    category: str = Field(default="自定义工具", max_length=40)
    template_id: str = Field(default="", max_length=64)
    permissions: Optional[List[str]] = None
    slots: Optional[List[str]] = None


class MicroPluginSlotsRequest(BaseModel):
    slots: List[str] = Field(..., min_length=1, max_length=4)


class MicroPluginInstallRequest(BaseModel):
    slots: Optional[List[str]] = None


class MicroPluginGenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=8000)
    novel_context: Optional[Dict[str, Any]] = None
    reference_images: List[str] = Field(default_factory=list, max_length=2)


class MicroPluginSourceSaveRequest(BaseModel):
    html: str = Field(..., min_length=1, max_length=2_000_000)
    summary: str = Field(default="手动编辑源码", max_length=120)


class MicroPluginFileSaveRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=64)
    content: str = Field(..., max_length=2_000_000)


class MicroPluginRollbackRequest(BaseModel):
    version: str = Field(..., min_length=1, max_length=32)


class MicroPluginBridgeAiRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=8000)
    temperature: Optional[float] = Field(default=0.7, ge=0.0, le=2.0)
    session_key: Optional[str] = Field(default=None, max_length=128)


_BRIDGE_AI_BUDGET_LIMIT = 20
_BRIDGE_AI_TIMEOUT_SEC = 90.0
_BRIDGE_AI_MAX_FAILURES = 3
_BRIDGE_AI_SESSIONS: Dict[str, Dict[str, Any]] = {}


def _get_bridge_ai_state(slug: str, session_key: Optional[str]) -> Dict[str, Any]:
    key = f"{slug}:{(session_key or 'default').strip() or 'default'}"
    state = _BRIDGE_AI_SESSIONS.get(key)
    if state is None:
        # 会话字典设上限防无限增长（每次挂载一个新 session_key）
        while len(_BRIDGE_AI_SESSIONS) >= 200:
            _BRIDGE_AI_SESSIONS.pop(next(iter(_BRIDGE_AI_SESSIONS)), None)
        state = {"active": False, "calls": 0, "failures": 0}
        _BRIDGE_AI_SESSIONS[key] = state
    return state


def _raise_workbench_error(err: Exception) -> None:
    if isinstance(err, RuntimeError) and str(err).startswith("BUSY:"):
        raise HTTPException(status_code=409, detail=str(err)[5:])
    if isinstance(err, (ValueError, FileNotFoundError)):
        raise HTTPException(status_code=400, detail=str(err))
    raise err


@plugins_router.get("/workbench/list")
async def list_micro_plugins_api(_auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    return {"code": 0, "data": mpw.list_micro_plugins()}


@plugins_router.get("/workbench/installed")
async def list_installed_micro_plugins_api(slot: Optional[str] = None, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    items = await mpw.list_installed_micro_plugins(slot=slot)
    return {"code": 0, "data": items}


@plugins_router.get("/workbench/{slug}/runtime")
async def get_micro_plugin_runtime_api(slug: str, slot: Optional[str] = None, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    try:
        return {"code": 0, "data": mpw.get_micro_plugin_runtime(slug, slot=slot)}
    except FileNotFoundError as err:
        raise HTTPException(status_code=404, detail=str(err))
    except ValueError as err:
        # 非法标识 / 清单无效 / 未过安全自检阻止执行：400 + 可读原因，不伪装成不存在
        raise HTTPException(status_code=400, detail=str(err))


@plugins_router.post("/workbench/create")
async def create_micro_plugin_api(req: MicroPluginCreateRequest, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    try:
        item = mpw.create_micro_plugin(
            name=req.name,
            description=req.description,
            category=req.category,
            template_id=req.template_id,
            permissions=req.permissions,
            slots=req.slots,
        )
        return {"code": 0, "message": "已创建微插件", "data": item}
    except Exception as err:
        _raise_workbench_error(err)


@plugins_router.get("/workbench/{slug}")
async def get_micro_plugin_api(slug: str, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    try:
        return {"code": 0, "data": mpw.get_micro_plugin(slug)}
    except (ValueError, FileNotFoundError) as err:
        raise HTTPException(status_code=404, detail=str(err))


@plugins_router.post("/workbench/{slug}/generate")
async def generate_micro_plugin_api(slug: str, req: MicroPluginGenerateRequest, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    try:
        res = await mpw.ai_generate_micro_plugin(
            slug=slug,
            prompt=req.prompt,
            novel_context=req.novel_context,
            reference_images=req.reference_images[:2],
        )
        return {"code": 0, "message": "微插件生成完成并通过安全与结构自检", "data": res}
    except Exception as err:
        _raise_workbench_error(err)


@plugins_router.put("/workbench/{slug}/source")
async def save_micro_plugin_source_api(slug: str, req: MicroPluginSourceSaveRequest, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    try:
        item = await mpw.save_micro_plugin_source(slug=slug, html_text=req.html, summary=req.summary)
        return {"code": 0, "message": "源码已保存并通过安全自检", "data": item}
    except Exception as err:
        _raise_workbench_error(err)


@plugins_router.put("/workbench/{slug}/file")
async def save_micro_plugin_file_api(slug: str, req: MicroPluginFileSaveRequest, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    try:
        item = await mpw.save_micro_plugin_file(slug=slug, filename=req.filename, content=req.content)
        return {"code": 0, "message": f"文件 {req.filename} 已保存", "data": item}
    except Exception as err:
        _raise_workbench_error(err)


@plugins_router.post("/workbench/{slug}/rollback")
async def rollback_micro_plugin_api(slug: str, req: MicroPluginRollbackRequest, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    try:
        item = await mpw.rollback_micro_plugin(slug=slug, target_version=req.version)
        return {"code": 0, "message": f"已回滚至快照 v{req.version}（当前 v{item['version']}）", "data": item}
    except Exception as err:
        _raise_workbench_error(err)


@plugins_router.post("/workbench/{slug}/restore")
async def restore_builtin_plugin_api(slug: str, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    try:
        item = await mpw.restore_builtin_plugin(slug=slug)
        return {"code": 0, "message": "已恢复内置模板默认版本", "data": item}
    except Exception as err:
        _raise_workbench_error(err)


@plugins_router.post("/workbench/{slug}/install")
async def install_micro_plugin_api(
    slug: str,
    req: Optional[MicroPluginInstallRequest] = None,
    _auth: None = Depends(require_auth),
):
    from app.services import micro_plugin_workbench as mpw
    try:
        info = await mpw.install_micro_plugin_to_libai(
            slug=slug, enable=True, slots=(req.slots if req else None)
        )
        try:
            from app.services.download_task_store import record_task as _dl_record
            _dl_record(kind="plugin", ref_id=f"micro:{slug}",
                       title=f"插件 {info.get('name') or slug} v{info.get('version') or ''}".strip(),
                       status="completed", percent=100, message="已安装到插件库")
        except Exception:
            pass
        return {"code": 0, "message": f"已登记到梨白插件库（{info['name']} v{info['version']}，可在工作台继续预览、编辑或导出）", "data": info}
    except Exception as err:
        try:
            from app.services.download_task_store import record_task as _dl_record
            _dl_record(kind="plugin", ref_id=f"micro:{slug}", title=f"插件 {slug}",
                       status="failed", percent=0, message=f"安装失败：{err}")
        except Exception:
            pass
        _raise_workbench_error(err)


@plugins_router.put("/workbench/{slug}/slots")
async def update_micro_plugin_slots_api(
    slug: str, req: MicroPluginSlotsRequest, _auth: None = Depends(require_auth)
):
    from app.services import micro_plugin_workbench as mpw
    try:
        item = await mpw.update_micro_plugin_slots(slug, req.slots)
        return {"code": 0, "message": "已更新安装位置", "data": item}
    except Exception as err:
        _raise_workbench_error(err)


@plugins_router.post("/workbench/{slug}/duplicate")
async def duplicate_micro_plugin_api(slug: str, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    try:
        item = mpw.duplicate_micro_plugin(slug)
        return {"code": 0, "message": "已复制为我的插件", "data": item}
    except Exception as err:
        _raise_workbench_error(err)


@plugins_router.post("/workbench/{slug}/bridge/ai")
async def micro_plugin_bridge_ai_api(slug: str, req: MicroPluginBridgeAiRequest, _auth: None = Depends(require_auth)):
    import asyncio
    from app.services import micro_plugin_workbench as mpw
    from app.core.llm_helper import call_llm
    try:
        plugin = mpw.get_micro_plugin_runtime(slug)
    except (ValueError, FileNotFoundError) as err:
        raise HTTPException(status_code=404, detail=str(err))
    if "ai.chat" not in (plugin.get("permissions") or []):
        raise HTTPException(status_code=403, detail="当前插件未在 manifest.json 中声明 ai.chat 权限")

    state = _get_bridge_ai_state(slug, req.session_key)
    if state["active"]:
        raise HTTPException(status_code=429, detail="当前插件已有 AI 请求正在运行，请等待完成")
    if state["failures"] >= _BRIDGE_AI_MAX_FAILURES:
        raise HTTPException(status_code=429, detail="AI 调用连续失败 3 次已自动熔断，请检查模型配置后重新挂载")
    if state["calls"] >= _BRIDGE_AI_BUDGET_LIMIT:
        raise HTTPException(status_code=429, detail=f"已达到单次挂载 AI 调用预算上限（{_BRIDGE_AI_BUDGET_LIMIT} 次）")

    state["active"] = True
    state["calls"] += 1
    try:
        text = await asyncio.wait_for(
            call_llm(
                messages=[{"role": "user", "content": req.prompt}],
                temperature=req.temperature if req.temperature is not None else 0.7,
                max_tokens=1500,
            ),
            timeout=_BRIDGE_AI_TIMEOUT_SEC,
        )
        state["failures"] = 0
        return {
            "code": 0,
            "data": {
                "text": text if isinstance(text, str) else str(text),
                "budget_used": state["calls"],
                "budget_limit": _BRIDGE_AI_BUDGET_LIMIT,
            },
        }
    except asyncio.TimeoutError:
        state["failures"] += 1
        raise HTTPException(status_code=504, detail="插件 AI 调用超时（90s），已中止以保护额度")
    except Exception:
        state["failures"] += 1
        raise
    finally:
        state["active"] = False


@plugins_router.delete("/workbench/{slug}")
async def delete_micro_plugin_api(slug: str, _auth: None = Depends(require_auth)):
    from app.services import micro_plugin_workbench as mpw
    try:
        deleted = await mpw.delete_micro_plugin(slug)
        return {"code": 0, "message": "已删除" if deleted else "不存在", "data": {"deleted": deleted}}
    except Exception as err:
        _raise_workbench_error(err)


class CliSyncSkillRequest(BaseModel):
    cli_id: str = Field(..., min_length=1, max_length=64)


@plugins_router.get("/cli/status")
async def get_cli_tools_status_api(_auth: None = Depends(require_auth)):
    from app.services import cli_connector
    items = await asyncio.to_thread(cli_connector.discover_local_clis)
    return {"code": 0, "data": items}


@plugins_router.post("/cli/sync-skill")
async def sync_cli_skill_api(req: CliSyncSkillRequest, _auth: None = Depends(require_auth)):
    from app.services import cli_connector
    try:
        res = await asyncio.to_thread(cli_connector.sync_cli_skill, req.cli_id)
        return {"code": 0, "message": "已同步配套技能到梨白", "data": res}
    except Exception as err:
        _raise_workbench_error(err)


# --------------------------------------------------------------------------
# 内置 GitHub 连接器插件（安装 = 启用 + 引导连接账号；令牌只进加密存储）
# 注意：静态前缀 /github/* 必须挂在 /{plugin_id} 通配之前
# --------------------------------------------------------------------------

class GitHubPatRequest(BaseModel):
    token: str = Field(..., min_length=1, max_length=512)


class GitHubOAuthConfigRequest(BaseModel):
    client_id: str = Field(default="", max_length=128)


class GitHubBindingRequest(BaseModel):
    novel_id: str = Field(..., min_length=1, max_length=128)
    repo: str = Field(..., min_length=3, max_length=200)
    branch: str = Field(default="", max_length=200)
    path_prefix: str = Field(default="", max_length=200)


def _github_error_response(err: Exception) -> JSONResponse:
    from app.services.github_plugin import GitHubError

    if isinstance(err, GitHubError):
        status = {"unauthorized": 401, "rate_limited": 429, "forbidden": 403,
                  "not_found": 404}.get(err.code, 400)
        return JSONResponse(status_code=status, content={
            "code": status, "success": False, "message": str(err),
            "data": {"error_code": err.code},
        })
    raise err


@plugins_router.get("/github/status")
async def github_status_api():
    from app.services import github_plugin as ghp
    data = ghp.status()
    data["bindings"] = await ghp.list_bindings()
    return {"code": 0, "message": "success", "data": data}


@plugins_router.post("/github/install")
async def github_install_api(_auth: None = Depends(require_auth)):
    from app.services import github_plugin as ghp
    data = ghp.install()
    data["bindings"] = await ghp.list_bindings()
    return {"code": 0, "message": "GitHub 插件已安装，请连接账号", "data": data}


@plugins_router.post("/github/uninstall")
async def github_uninstall_api(_auth: None = Depends(require_auth)):
    """卸载只删本地令牌/账号/绑定，不动 GitHub 上的远程数据。"""
    from app.services import github_plugin as ghp
    await ghp.clear_bindings()
    data = ghp.uninstall()
    data["bindings"] = []
    return {"code": 0, "message": "GitHub 插件已卸载（远程数据未动）", "data": data}


@plugins_router.post("/github/disconnect")
async def github_disconnect_api(_auth: None = Depends(require_auth)):
    from app.services import github_plugin as ghp
    data = ghp.disconnect()
    data["bindings"] = await ghp.list_bindings()
    return {"code": 0, "message": "已断开 GitHub 账号，本地令牌已删除", "data": data}


@plugins_router.post("/github/connect/pat")
async def github_connect_pat_api(req: GitHubPatRequest, _auth: None = Depends(require_auth)):
    from app.services import github_plugin as ghp
    try:
        data = await ghp.connect_pat(req.token)
    except Exception as err:
        return _github_error_response(err)
    data["bindings"] = await ghp.list_bindings()
    return {"code": 0, "message": "GitHub 账号已连接", "data": data}


@plugins_router.post("/github/connect/gh")
async def github_connect_gh_api(_auth: None = Depends(require_auth)):
    from app.services import github_plugin as ghp
    try:
        data = await ghp.connect_gh()
    except Exception as err:
        return _github_error_response(err)
    data["bindings"] = await ghp.list_bindings()
    return {"code": 0, "message": "已复用本机 gh 登录态连接", "data": data}


@plugins_router.post("/github/oauth/config")
async def github_oauth_config_api(req: GitHubOAuthConfigRequest,
                                  _auth: None = Depends(require_auth)):
    from app.services import github_plugin as ghp
    return {"code": 0, "message": "success", "data": ghp.set_oauth_client_id(req.client_id)}


@plugins_router.post("/github/oauth/device/start")
async def github_device_start_api(_auth: None = Depends(require_auth)):
    from app.services import github_plugin as ghp
    try:
        return {"code": 0, "message": "success", "data": await ghp.device_flow_start()}
    except Exception as err:
        return _github_error_response(err)


@plugins_router.post("/github/oauth/device/poll")
async def github_device_poll_api(_auth: None = Depends(require_auth)):
    from app.services import github_plugin as ghp
    try:
        data = await ghp.device_flow_poll()
    except Exception as err:
        return _github_error_response(err)
    if data.get("status"):
        data["status"]["bindings"] = await ghp.list_bindings()
    return {"code": 0, "message": "success", "data": data}


@plugins_router.get("/github/novels")
async def github_novels_api():
    from app.services import github_plugin as ghp
    return {"code": 0, "message": "success", "data": await ghp.list_novels_for_binding()}


@plugins_router.post("/github/bindings")
async def github_bind_api(req: GitHubBindingRequest, _auth: None = Depends(require_auth)):
    from app.services import github_plugin as ghp
    try:
        data = await ghp.bind_novel(req.novel_id, req.repo, req.branch, req.path_prefix)
    except Exception as err:
        return _github_error_response(err)
    return {"code": 0, "message": "作品已绑定仓库", "data": data}


@plugins_router.delete("/github/bindings/{novel_id}")
async def github_unbind_api(novel_id: str, _auth: None = Depends(require_auth)):
    from app.services import github_plugin as ghp
    removed = await ghp.unbind_novel(novel_id)
    return {"code": 0, "message": "已解除绑定" if removed else "没有这个绑定",
            "data": {"removed": removed}}


@plugins_router.post("/github/bindings/{novel_id}/sync")
async def github_sync_api(novel_id: str, _auth: None = Depends(require_auth)):
    """用户点击即确认：把稿件提交到绑定仓库（不自动推送）。"""
    from app.services import github_plugin as ghp
    result = await ghp.sync_novel(novel_id)
    if not result.get("success"):
        return {"code": 1, "message": result.get("error") or "同步失败", "data": result}
    return {"code": 0, "message": f"已同步 {result.get('file_count', 0)} 个文件到 {result.get('repo')}",
            "data": result}


@plugins_router.get("/{plugin_id}")
async def get_plugin_api(plugin_id: str):
    from app.services import plugin_manager as pm
    rec = await pm.get_plugin(plugin_id)
    if not rec:
        raise HTTPException(status_code=404, detail=f"插件不存在: {plugin_id}")
    return {
        "code": 0,
        "message": "success",
        "data": {"plugin": rec.to_dict(), "spawn_policy": pm.spawn_policy_snapshot()},
    }


# --------------------------------------------------------------------------
# 安装 / 启停 / 卸载
# --------------------------------------------------------------------------

@plugins_router.post("/detect")
async def detect_plugin_api(req: DetectPluginRequest):
    """安装前预览：只解析本地目录清单，不落库、不激活。"""
    from pathlib import Path
    from app.services import plugin_manager as pm

    base = Path(req.path).expanduser()
    if not base.is_dir():
        raise HTTPException(status_code=400, detail=f"本地路径不存在或不是目录: {req.path}")
    manifest = pm.detect_manifest(base, source_ref=req.path)
    return {
        "code": 0,
        "message": "success",
        # 安装前预览：清单里将会执行的命令 + 当前权限档是否允许（前端直接在确认框里列出）
        "data": {"manifest": manifest.to_dict(), "spawn_policy": pm.spawn_policy_snapshot()},
    }


@plugins_router.post("/install")
async def install_plugin_api(req: InstallPluginRequest):
    from app.services import plugin_manager as pm
    result = await pm.install_plugin(
        source=req.source,
        source_type=req.source_type,
        install_source=req.install_source,
        enable=req.enable,
    )
    if not result.get("success"):
        # 安装失败不是 5xx：业务失败用 200 + code!=0，前端按消息展示
        return {"code": 1, "message": result.get("error") or "安装失败", "data": result}
    return {"code": 0, "message": "插件安装成功", "data": result}


@plugins_router.post("/scaffold")
async def scaffold_plugin_api(req: ScaffoldPluginRequest):
    """生成插件骨架并立即按「本地目录」安装 —— 「让 Agent 创建插件」的落地接口。"""
    from app.services import plugin_manager as pm
    result = await pm.create_and_install_plugin(
        name=req.name,
        kind=req.kind,
        description=req.description,
        when_to_use=req.when_to_use,
        enable=req.enable,
        overwrite=req.overwrite,
    )
    if not result.get("success"):
        return {"code": 1, "message": result.get("error") or "创建插件失败", "data": result}
    return {"code": 0, "message": "插件已创建", "data": result}

@plugins_router.get("/{plugin_id}/widget-url")
async def plugin_widget_url_api(plugin_id: str):
    """插件挂件地址 —— 已下线（T-030 D-2）：返回 410 而不是假地址。"""
    return JSONResponse(
        status_code=410,
        content={
            "code": 410,
            "success": False,
            "message": "插件挂件链路已下线（dsh_compat 于 T-030 D-2 移除）：挂件需要模拟 DSH 宿主 API，本软件不再提供。",
            "data": {"plugin_id": plugin_id},
        },
    )

@plugins_router.post("/{plugin_id}/enable")
async def enable_plugin_api(plugin_id: str):
    from app.services import plugin_manager as pm
    result = await pm.enable_plugin(plugin_id)
    if not result.get("success"):
        if result.get("reason") == "spawn_denied":
            # 受限权限档：插件声明的本地命令不允许启动。显式 409 + 可读原因，
            # 绝不回 code=0「已启用」让用户以为它在工作（进程其实一个都没起）。
            reason_text = result.get("error") or "这个插件需要运行本地命令，当前权限档不允许"
            return JSONResponse(
                status_code=409,
                content={
                    "code": 409,
                    "success": False,
                    "reason": "spawn_denied",
                    "message": reason_text,
                    "detail": reason_text,
                    "data": result,
                },
            )
        # code=2：不是错误，而是「已登记但无可用能力」（原生宿主插件）——前端用 info 提示
        if result.get("reason") == "no_capability":
            return {"code": 2, "message": result.get("error") or "该插件未声明可接入的能力", "data": result}
        return {"code": 1, "message": result.get("error") or "启用失败", "data": result}
    return {"code": 0, "message": "插件已启用", "data": result}


@plugins_router.post("/{plugin_id}/disable")
async def disable_plugin_api(plugin_id: str):
    from app.services import plugin_manager as pm
    result = await pm.disable_plugin(plugin_id)
    if not result.get("success"):
        return {"code": 1, "message": result.get("error") or "停用失败", "data": result}
    return {"code": 0, "message": "插件已停用", "data": result}


@plugins_router.post("/{plugin_id}/translate")
async def translate_plugin_api(plugin_id: str):
    """把宿主原生插件转换成等效原生插件（可选项 ④）。

    三种结果都用 `data.strategy` 区分，前端据此给不同提示：
      native-covered —— 能力本软件已有原生实现（data.native_features 给出位置），不生成产物；
      translated     —— 已生成并注册等效技能（data.created_plugin_id）；
      unsupported    —— 无法等效（data.error 说明原因），未生成任何产物。
    """
    from app.services import plugin_translate as ptr
    result = await ptr.translate_host_native_plugin(plugin_id)
    if result.get("strategy") == "native-covered":
        return {"code": 0, "message": "该能力本软件已有原生实现，无需转换", "data": result}
    if not result.get("success"):
        return {"code": 1, "message": result.get("error") or "无法生成等效插件", "data": result}
    return {"code": 0, "message": "已生成等效插件", "data": result}


@plugins_router.delete("/{plugin_id}")
async def uninstall_plugin_api(plugin_id: str):
    from app.services import plugin_manager as pm
    result = await pm.uninstall_plugin(plugin_id)
    if not result.get("success"):
        return {"code": 1, "message": result.get("error") or "卸载失败", "data": result}
    return {"code": 0, "message": "插件已卸载", "data": result}


# --------------------------------------------------------------------------
# 自然语言安装：Agent 工具注册
# --------------------------------------------------------------------------

_PLUGIN_TOOLS_REGISTERED = False


def register_plugin_agent_tools() -> None:
    """把插件管理能力挂到 Agent 工具总线（幂等）。

    权限边界：list/detect 只读（READ，静默）；install/enable/disable/uninstall
    都会改变运行时能力，标 WRITE 走确认门。
    """
    global _PLUGIN_TOOLS_REGISTERED
    try:
        from app.core.agent_tool_registry import AgentToolRegistry
        if _PLUGIN_TOOLS_REGISTERED and "plugin_list" in AgentToolRegistry.get_tool_names():
            return
        from app.services import plugin_manager as pm

        async def _plugin_list() -> dict:
            installed = [r.to_dict() for r in await pm.list_plugins()]
            return {
                "installed": installed,
                "builtins": pm.builtin_plugins(),
                "stats": await pm.plugin_stats(),
            }

        async def _plugin_install(source: str, source_type: str = "", install_source: str = "", enable: bool = True) -> dict:
            return await pm.install_plugin(
                source=source, source_type=source_type, install_source=install_source, enable=enable,
            )

        async def _plugin_enable(plugin_id: str) -> dict:
            return await pm.enable_plugin(plugin_id)

        async def _plugin_disable(plugin_id: str) -> dict:
            return await pm.disable_plugin(plugin_id)

        async def _plugin_uninstall(plugin_id: str) -> dict:
            return await pm.uninstall_plugin(plugin_id)

        async def _plugin_create(
            name: str,
            kind: str = "skill",
            description: str = "",
            when_to_use: str = "",
            enable: bool = True,
        ) -> dict:
            return await pm.create_and_install_plugin(
                name=name, kind=kind, description=description,
                when_to_use=when_to_use, enable=enable,
            )

        async def _plugin_translate(plugin_id: str) -> dict:
            from app.services import plugin_translate as ptr
            return await ptr.translate_host_native_plugin(plugin_id)

        AgentToolRegistry.register_tool(
            name="plugin_list",
            description="列出已安装插件与内置插件目录（只读）。",
            func=_plugin_list,
            schema={"type": "object", "properties": {}},
            category="plugin",
            permission_level="READ",
        )
        AgentToolRegistry.register_tool(
            name="plugin_translate",
            description=(
                "把「宿主原生插件」转换成等效原生插件（无副作用只读分析 + 生成一个技能）。"
                "当某个插件只能登记、无法启用（依赖 @deepseek-ai/* 等其它宿主的私有运行时）时使用。"
                "返回 strategy："
                "native-covered=该能力本软件已有原生实现（按 native_features 指路即可，不要造插件）；"
                "translated=已生成并注册等效技能（回报 created_plugin_id，并说明界面形态无法移植）；"
                "unsupported=无法等效（如实告知原因，不要假装转换过）。"
            ),
            func=_plugin_translate,
            schema={
                "type": "object",
                "properties": {
                    "plugin_id": {"type": "string", "description": "已安装插件的 id"},
                },
                "required": ["plugin_id"],
            },
            category="plugin",
            permission_level="WRITE",
        )
        AgentToolRegistry.register_tool(
            name="plugin_install",
            description=(
                "安装插件。source 支持 npm 包名（如 dsh-plugin-foo）、GitHub 仓库"
                "（owner/repo 或 URL）、本地目录绝对路径、远程清单 URL。"
                "安装后默认启用；插件可提供 MCP 服务器 / SKILL.md 技能 / 工具清单 / OpenAPI 文档。"
                "⚠️ 关键：若返回 usable=false（通常是其它 agent 宿主的原生插件 —— 依赖 "
                "@deepseek-ai/* 等私有运行时、且没有 MCP/Skill/tools 声明），它在本软件里"
                "**永远无法启用**。此时必须如实告知用户，并用 plugin_create 生成等效的 "
                "MCP / SKILL 插件来复刻功能；绝不能只说一句「已安装」就当作完成。"
            ),
            func=_plugin_install,
            schema={
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": "npm 包名 / GitHub 仓库 / 本地目录 / 远程清单 URL"},
                    "source_type": {"type": "string", "enum": ["npm", "github", "local", "remote", ""], "description": "留空自动识别"},
                    "install_source": {"type": "string", "description": "npm registry 地址，留空用默认源"},
                    "enable": {"type": "boolean", "description": "是否安装后立即启用，默认 true"},
                },
                "required": ["source"],
            },
            category="plugin",
            permission_level="WRITE",
        )
        AgentToolRegistry.register_tool(
            name="plugin_enable",
            description="启用已安装插件（激活其 MCP / 技能 / 工具能力）。",
            func=_plugin_enable,
            schema={"type": "object", "properties": {"plugin_id": {"type": "string"}}, "required": ["plugin_id"]},
            category="plugin",
            permission_level="WRITE",
        )
        AgentToolRegistry.register_tool(
            name="plugin_disable",
            description="停用插件（撤销其已激活的能力，保留安装记录）。",
            func=_plugin_disable,
            schema={"type": "object", "properties": {"plugin_id": {"type": "string"}}, "required": ["plugin_id"]},
            category="plugin",
            permission_level="WRITE",
        )
        AgentToolRegistry.register_tool(
            name="plugin_create",
            description=(
                "创建一个新插件骨架并立即安装启用（「造插件」）。"
                "kind=skill 生成 SKILL.md 技能（助手会自动按场景调用）；"
                "kind=mcp 生成 MCP 服务器声明骨架；kind=tools 生成 JSON-Schema 工具清单骨架；"
                "kind=openapi 生成 OpenAPI 文档骨架。生成位置 data/plugins/<name>/，属本地目录安装源。"
            ),
            func=_plugin_create,
            schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "插件名（同时作为目录名与插件 id）"},
                    "kind": {"type": "string", "enum": ["skill", "mcp", "tools", "openapi"], "description": "插件形态，默认 skill"},
                    "description": {"type": "string", "description": "插件描述"},
                    "when_to_use": {"type": "string", "description": "使用场景（技能类写入 keywords，逗号分隔）"},
                    "enable": {"type": "boolean", "description": "生成后立即启用，默认 true"},
                },
                "required": ["name"],
            },
            category="plugin",
            permission_level="WRITE",
        )
        AgentToolRegistry.register_tool(
            name="plugin_uninstall",
            description="卸载插件（撤销能力并删除安装记录）。",
            func=_plugin_uninstall,
            schema={"type": "object", "properties": {"plugin_id": {"type": "string"}}, "required": ["plugin_id"]},
            category="plugin",
            permission_level="WRITE",
        )
        _PLUGIN_TOOLS_REGISTERED = True
        from app.services.github_plugin import register_github_tools
        register_github_tools()
        logger.info("[Plugins] 已注册 6 个插件管理 Agent 工具（list/install/create/enable/disable/uninstall）")
    except Exception as e:
        logger.warning("[Plugins] 注册 Agent 工具失败（插件页仍可用）: %s", e)
