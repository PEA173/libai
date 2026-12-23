"""
梨最好食小说创作软件 - 系统设置路由

提供开机自启管理、生命周期状态查询等系统级配置接口。

V12.0 修复：winreg 跨平台防御性导入，防止非 Windows 环境下模块缺失导致 500 崩溃。
"""
import logging
import os
import sys

# V12.0 物理防线：优雅防御非 Windows 环境下的 winreg 模块缺失错误
try:
    import winreg
except ImportError:
    winreg = None

from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.paths import ROOT_DIR
from app.core.database import get_standalone_db
from app.middleware.auth import require_auth, require_destructive_auth
from app.core import agent_tier
from app.core import agent_access_mode

logger = logging.getLogger(__name__)

router = APIRouter(tags=["系统设置"])

# 敏感 key 前缀——响应中自动 mask
_SENSITIVE_PREFIXES = ("api_key", "api_keys_pool", "secret")

# Windows 注册表启动项名称
AUTOSTART_REG_NAME = "LiZuiHaoShiNovelOS"
AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


class AutostartToggleRequest(BaseModel):
    enabled: bool = True


# ============================================================
# 全局设置读取
# ============================================================

def _mask_value(key: str, value: str) -> str:
    """对敏感字段做脱敏处理，保留前后各 4 字符。"""
    if any(p in key for p in _SENSITIVE_PREFIXES) and len(value) > 12:
        return value[:4] + "***" + value[-4:]
    return value


@router.get("/api/settings")
async def get_all_settings():
    """
    读取 settings 表全部键值，按 category 分组返回。

    敏感字段（含 api_key / secret）自动脱敏。
    """
    try:
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                "SELECT key, value, category FROM settings ORDER BY category, key"
            )
            rows = await cursor.fetchall()
        finally:
            await db.close()

        grouped: dict = {}
        for key, value, category in rows:
            grouped.setdefault(category, {})[key] = _mask_value(key, value or "")

        return {"success": True, "data": grouped}
    except Exception as e:
        logger.error(f"[Settings] 全局设置读取失败: {e}")
        return {"success": False, "data": {}, "msg": str(e)}


# ============================================================
# 开机自启管理
# ============================================================

def _detect_desktop_exe() -> Optional[str]:
    """探测桌面端主程序 .exe 路径（打包版优先，避免注册表指向不存在的 start_silent.vbs）。"""
    env_exe = (os.environ.get("LIBAI_DESKTOP_EXE") or "").strip().strip('"')
    if env_exe and os.path.isfile(env_exe):
        return env_exe
    if getattr(sys, "frozen", False):
        try:
            exe_path = Path(sys.executable).resolve()
            # 打包目录结构：<install_dir>/resources/backend/libai-backend.exe
            if len(exe_path.parents) >= 3:
                install_dir = exe_path.parents[2]
                if install_dir.is_dir():
                    candidates = sorted(
                        p for p in install_dir.glob("*.exe")
                        if not p.name.lower().startswith(("uninstall", "unins", "elevate"))
                    )
                    if candidates:
                        return str(candidates[0])
        except Exception as exc:
            logger.debug("[Settings] 探测桌面端主程序失败: %s", exc)
    return None


@router.get("/api/settings/autostart")
async def get_autostart_status():
    """
    获取当前开机自启状态。

    通过读取 Windows 注册表 HKCU\\...\\Run 目录下的启动项判断；
    若检测到旧版指向已失效的 start_silent.vbs 且当前为打包桌面端，则自动自愈修正为桌面主程序。
    """
    # V12.0: 使用模块级 winreg 变量，非 Windows 或限制环境下自动为 None
    if sys.platform != "win32" or winreg is None:
        return {"success": True, "enabled": False, "supported": False}

    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ
        )
        try:
            value, _ = winreg.QueryValueEx(key, AUTOSTART_REG_NAME)
            winreg.CloseKey(key)
            if isinstance(value, str) and "start_silent.vbs" in value.lower():
                desktop_exe = _detect_desktop_exe()
                if desktop_exe:
                    try:
                        wkey = winreg.OpenKey(
                            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_WRITE
                        )
                        repaired = f'"{desktop_exe}"'
                        winreg.SetValueEx(wkey, AUTOSTART_REG_NAME, 0, winreg.REG_SZ, repaired)
                        winreg.CloseKey(wkey)
                        value = repaired
                        logger.info(f"[Settings] 已自动修复旧版 VBS 开机自启项 → {repaired}")
                    except Exception as repair_err:
                        logger.warning("[Settings] 自动修复旧版开机自启项失败: %s", repair_err)
            return {"success": True, "enabled": True, "supported": True, "target": value}
        except FileNotFoundError:
            winreg.CloseKey(key)
            return {"success": True, "enabled": False, "supported": True}
    except Exception as e:
        logger.error(f"[Settings] 读取注册表失败: {e}")
        return {"success": False, "enabled": False, "supported": True, "msg": str(e)}


@router.post("/api/settings/autostart")
async def toggle_autostart(req: AutostartToggleRequest, auth: None = Depends(require_auth)):
    """
    设置或取消开机自启。

    打包桌面端直接指向桌面主程序 .exe（无需 VBS/BAT，软件升级后不会丢失）；
    开发源码环境回退使用 start_silent.vbs 静默托管。
    """
    if sys.platform != "win32" or winreg is None:
        return {"success": False, "msg": "该功能仅在 Windows 系统下支持"}

    target_cmd = ""
    if req.enabled:
        desktop_exe = _detect_desktop_exe()
        if desktop_exe:
            target_cmd = f'"{desktop_exe}"'
        else:
            vbs_path = str(ROOT_DIR / "start_silent.vbs")
            bat_path = str(ROOT_DIR / "start_silent.bat")
            if not os.path.exists(vbs_path):
                _create_silent_vbs(vbs_path)
            if not os.path.exists(bat_path):
                _create_silent_bat(bat_path)
            target_cmd = f'wscript.exe "{vbs_path}"'

    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_WRITE
        )
        if req.enabled:
            winreg.SetValueEx(
                key, AUTOSTART_REG_NAME, 0, winreg.REG_SZ,
                target_cmd
            )
            logger.info(f"[Settings] 开机自启已启用 → {target_cmd}")
        else:
            try:
                winreg.DeleteValue(key, AUTOSTART_REG_NAME)
            except FileNotFoundError as exc:
                logger.debug("[settings] Suppressed: %s", exc)
            logger.info("[Settings] 开机自启已取消")
        winreg.CloseKey(key)
        return {"success": True, "enabled": req.enabled, "target": target_cmd if req.enabled else ""}
    except Exception as e:
        logger.error(f"[Settings] 注册表写入失败: {e}")
        return {"success": False, "msg": f"注册表写入失败: {e}"}


def _create_silent_vbs(vbs_path: str):
    """创建 VBS 静默桥接脚本（通过 Windows Script Host 零窗口启动）"""
    content = """' 梨最好食小说创作软件 - VBS 静默启动桥接器
' 通过 Windows Script Host 静默托管 start.bat，消除 CMD 黑窗闪烁
Set WshShell = CreateObject("WScript.Shell")
WshShell.Run "cmd.exe /c start_silent.bat", 0, false
"""
    try:
        with open(vbs_path, "w", encoding="utf-8") as f:
            f.write(content)
        logger.info(f"[Settings] VBS 静默桥接脚本已创建: {vbs_path}")
    except Exception as e:
        logger.error(f"[Settings] 创建 VBS 脚本失败: {e}")


def _create_silent_bat(bat_path: str):
    """创建静默后台启动脚本（不弹出控制台窗口）"""
    content = """@echo off
REM 梨最好食小说创作软件 - V10.4 静默后台启动脚本
REM 被 VBS 桥接器通过 Windows 注册表开机自启调用
REM Redis 与 Celery Worker 由 FastAPI startup_event 自动静默拉起，无需在此手动启动

cd /d "%~dp0"

REM 启动 FastAPI 后端（静默模式，无窗口）
start "" /b pythonw -m uvicorn app.main:app --host 127.0.0.1 --port 8000
"""
    try:
        with open(bat_path, "w", encoding="utf-8") as f:
            f.write(content)
        logger.info(f"[Settings] 静默启动脚本已创建: {bat_path}")
    except Exception as e:
        logger.error(f"[Settings] 创建静默脚本失败: {e}")


# ============================================================
# V10.5 爆款策略日报
# ============================================================

@router.get("/api/settings/daily-strategy")
async def get_daily_strategy_endpoint(novel_id: str):
    """
    V10.5 新增：获取今日唯一的爆款策略卡片（Next Best Action）
    """
    from app.services.daily_strategy_planner import DailyStrategyPlanner
    parsed_nid = int(novel_id) if str(novel_id).isdigit() else novel_id
    return await DailyStrategyPlanner.generate_daily_strategy(parsed_nid)


# ============================================================
# 生命周期状态查询
# ============================================================

@router.get("/api/settings/lifecycle")
async def get_lifecycle_status():
    """
    获取 AI 助手生命周期状态。

    返回上次活跃时间、关闭性质（优雅/猝死）、时间断层等信息。
    """
    try:
        from app.core.database import get_standalone_db
        import aiosqlite

        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = 'last_active_heartbeat'"
            )
            row = await cursor.fetchone()
            last_heartbeat = row[0] if row else None

            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = 'clean_shutdown'"
            )
            row = await cursor.fetchone()
            clean_shutdown = row[0] if row else None

            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = 'last_temporal_gap_hours'"
            )
            row = await cursor.fetchone()
            last_gap_hours = float(row[0]) if row else 0.0

            return {
                "success": True,
                "data": {
                    "last_heartbeat": last_heartbeat,
                    "clean_shutdown": clean_shutdown == "true",
                    "last_temporal_gap_hours": last_gap_hours,
                },
            }
        finally:
            await db.close()
    except Exception as e:
        logger.error(f"[Settings] 生命周期状态查询失败: {e}")
        return {"success": False, "msg": str(e)}


# ============================================================
# 智能体安全与权限策略
# ============================================================

class AgentSecurityPolicyRequest(BaseModel):
    mutation_gate_mode: str = "always_ask"  # read_only | always_ask | auto | autonomous_whitelist
    plan_approval_enforced: bool = True
    audit_logging_enabled: bool = True
    allow_terminal: bool = False
    autonomous_whitelist: List[str] = Field(default_factory=list)
    # 扩展能力预留（computer_use / browser_control / app_launch）：
    # 开启后 AI 仍需逐次人工确认才能执行，任何权限档位下均不豁免
    capabilities: Dict[str, bool] = Field(default_factory=dict)
    # 旧场景字段（global|incubation|creative）：权限已统一一套，服务端忽略该字段，
    # 仅为兼容旧客户端保留接收，不再按场景分行存储。
    tier: Optional[str] = None
    # 权限选择器（read_only | workspace_write | full）。None = 保持既有值：
    # 老客户端不传该字段时既不会被静默收紧，也不会被静默放开。
    access_mode: Optional[str] = None
    # 工作区目录（文件层围栏根）；空串 = 未设置 → 该档位下文件类工具一律拒
    workspace_root: Optional[str] = None
    # 作品范围（数据层围栏）：非空时，带 novel_id 参数的工具必须与它一致
    workspace_novel_id: Optional[str] = None


# 4 档权限白名单（对标 Claude Code plan/default/acceptEdits/bypassPermissions）
_VALID_MUTATION_GATE_MODES = {"read_only", "always_ask", "auto", "autonomous_whitelist"}
# 合法扩展能力键（未知键一律丢弃，防注入提权）
_VALID_CAPABILITY_KEYS = set(agent_tier.CAPABILITY_KEYS)  # 唯一真源：agent_tier
# 默认扩展能力开关（未配置的一律视为关闭，Fail-Closed）
_DEFAULT_CAPABILITIES: Dict[str, bool] = {
    "computer_use": False,
    "browser_control": False,
    "app_launch": False,
}


# ============================================================
# 统一权限策略：存储键 / 审计
# ============================================================
# 权限只有一套（放手程度 + 只看不改 + 工单确认），不再分全局/孵化/创作场景：
# 所有读写都落同一行 agent_security_policy。旧的场景行（::incubation / ::creative）
# 只在统一行缺失时做一次迁移来源（见 _load_agent_policy_with_source）。
_AGENT_POLICY_KEY = agent_access_mode.POLICY_STORAGE_KEY  # 唯一真源键（agent_access_mode）
_AGENT_POLICY_AUDIT_KEY = "agent_policy_audit_log"
_AGENT_POLICY_AUDIT_LIMIT = 100
_POLICY_SCALAR_FIELDS = (
    "mutation_gate_mode",
    "plan_approval_enforced",
    "audit_logging_enabled",
    "allow_terminal",
    "autonomous_whitelist",
    # T-035 权限选择器 + 工作区两层（变更逐字段进审计流水）
    "access_mode",
    "workspace_root",
    "workspace_novel_id",
    # 永久允许工具清单（撤销时逐条进变更记录；策略行本身不存这个字段，
    # before/after 由撤销端点显式构造，diff 时两边都缺失则无变化）
    "permanent_allowed_tools",
)


def _agent_policy_storage_key(tier: "agent_tier.AgentTier" = None) -> str:
    """统一权限策略的唯一存储键（旧场景参数忽略，永远同一行）。"""
    return _AGENT_POLICY_KEY


def _default_agent_policy(tier: "agent_tier.AgentTier" = None) -> Dict[str, Any]:
    """统一策略行的基座。缺行 = 用户没配过，access_mode 取统一默认（直接干，
    与对话面板默认一致）；危险操作仍由工单确认与安全保护层兜底。"""
    return {
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "audit_logging_enabled": True,
        "allow_terminal": False,
        "autonomous_whitelist": [],
        "capabilities": dict(_DEFAULT_CAPABILITIES),
        "access_mode": agent_access_mode.ACCESS_MODE_FULL,
        # 默认工作区目录（backend/data/ai-workspace，首次使用时创建）
        "workspace_root": agent_access_mode.default_workspace_root(),
        "workspace_novel_id": "",
    }


async def _load_agent_policy_with_source(
    storage_key: str, tier: "agent_tier.AgentTier" = None
) -> tuple[Dict[str, Any], bool]:
    """读取某档已存策略 → (策略, 是否真有一行)。

    capabilities 深合并：未配置的能力键一律视为关闭（Fail-Closed）。
    "是否真有一行"只用于把"这个值是内置默认"如实告诉设置页，不参与判定。
    """
    default_policy = _default_agent_policy(tier)
    loaded = False
    try:
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = ?", (storage_key,)
            )
            row = await cursor.fetchone()
            if row and row[0]:
                import json
                policy = json.loads(row[0])
                saved_caps = policy.pop("capabilities", None)
                default_policy.update(policy)
                merged_caps = dict(_DEFAULT_CAPABILITIES)
                if isinstance(saved_caps, dict):
                    for k, v in saved_caps.items():
                        if k in _DEFAULT_CAPABILITIES:
                            merged_caps[k] = bool(v)
                default_policy["capabilities"] = merged_caps
                loaded = True
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[Settings] 读取智能体策略失败({storage_key}): {e}")
    if not loaded:
        # 旧场景行迁移：统一行缺失但旧孵化/创作行有用户选过的放手程度时，
        # 取更窄的一档迁入统一行并写回，不丢已选档位、也不静默放宽。
        try:
            import json as _json

            legacy_rows = []
            db = await get_standalone_db("app")
            try:
                for legacy_key in (f"{_AGENT_POLICY_KEY}::incubation", f"{_AGENT_POLICY_KEY}::creative"):
                    cursor = await db.execute(
                        "SELECT value FROM settings WHERE key = ?", (legacy_key,)
                    )
                    row = await cursor.fetchone()
                    if row and row[0]:
                        parsed = _json.loads(row[0])
                        if isinstance(parsed, dict):
                            legacy_rows.append(parsed)
                if legacy_rows:
                    rank = {"read_only": 0, "workspace_write": 1, "auto": 2, "full": 3}
                    legacy_rows.sort(
                        key=lambda r: rank.get(str(r.get("access_mode") or "full"), 3)
                    )
                    chosen = dict(legacy_rows[0])
                    merged_caps = dict(_DEFAULT_CAPABILITIES)
                    for legacy in legacy_rows:
                        caps = legacy.get("capabilities")
                        if isinstance(caps, dict):
                            for k, v in caps.items():
                                if k in merged_caps:
                                    merged_caps[k] = merged_caps[k] or bool(v)
                    chosen.pop("capabilities", None)
                    default_policy.update(chosen)
                    default_policy["capabilities"] = merged_caps
                    loaded = True
                    await db.execute(
                        "INSERT INTO settings (key, value, category) VALUES (?, ?, 'agent') "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (_AGENT_POLICY_KEY, _json.dumps(default_policy, ensure_ascii=False)),
                    )
                    await db.commit()
                    logger.info("[Settings] 旧场景权限行已迁移为统一策略 access_mode=%s", default_policy.get("access_mode"))
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[Settings] 旧场景权限行迁移失败（按统一默认）: {e}")
    # T-346 围栏统一：老库里存着旧默认 backend/data/ai-workspace 时，读出来就是软件根
    # （与 DSH 内核 cwd / 写门禁同一个值）。设置页显示、以及之后任何一次保存落库的都是这个值。
    default_policy["workspace_root"] = (
        agent_access_mode.resolve_workspace_root(default_policy.get("workspace_root")) or ""
    )
    return default_policy, loaded


async def _load_agent_policy(
    storage_key: str, tier: "agent_tier.AgentTier" = None
) -> Dict[str, Any]:
    """读取某档已存策略（策略行缺失 → 该档内置默认，见 _default_agent_policy）。"""
    policy, _loaded = await _load_agent_policy_with_source(storage_key, tier)
    return policy


def _resolve_operator(http_request: Optional[Request]) -> str:
    """审计流水里的 who：优先显式操作者请求头，其次本机调用地址（单机桌面端无登录体系）"""
    if http_request is not None:
        for header in ("X-Agent-Operator", "X-Operator"):
            value = http_request.headers.get(header)
            if value:
                return value.strip()[:64]
        client = getattr(http_request, "client", None)
        host = getattr(client, "host", "") if client else ""
        if host:
            return f"local:{host}"
    return "local-user"


def _diff_agent_policy(before: Dict[str, Any], after: Dict[str, Any]) -> List[Dict[str, Any]]:
    """逐字段 from→to 差异（capabilities 拆到键级，前端可直读展示）"""
    changes: List[Dict[str, Any]] = []
    for field in _POLICY_SCALAR_FIELDS:
        old_val = before.get(field)
        new_val = after.get(field)
        if old_val != new_val:
            changes.append({"field": field, "from": old_val, "to": new_val})
    old_caps = before.get("capabilities") or {}
    new_caps = after.get("capabilities") or {}
    for key in sorted(set(old_caps) | set(new_caps)):
        if bool(old_caps.get(key)) != bool(new_caps.get(key)):
            changes.append({
                "field": f"capabilities.{key}",
                "from": bool(old_caps.get(key)),
                "to": bool(new_caps.get(key)),
            })
    return changes


async def _append_agent_policy_audit(
    tier: "agent_tier.AgentTier",
    who: str,
    before: Dict[str, Any],
    after: Dict[str, Any],
) -> None:
    """把一次策略变更追加进审计流水（复用 settings 表，不新建数据库表）"""
    import datetime
    import json

    changes = _diff_agent_policy(before, after)
    if not changes:
        return
    entry = {
        "who": who,
        "when": datetime.datetime.now().isoformat(timespec="seconds"),
        "tier": tier.value,
        "tier_label": agent_tier.TIER_LABELS[tier],
        "changes": changes,
    }
    try:
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = ?", (_AGENT_POLICY_AUDIT_KEY,)
            )
            row = await cursor.fetchone()
            entries: List[Dict[str, Any]] = []
            if row and row[0]:
                try:
                    parsed = json.loads(row[0])
                    if isinstance(parsed, list):
                        entries = parsed
                except Exception:
                    entries = []
            entries.append(entry)
            entries = entries[-_AGENT_POLICY_AUDIT_LIMIT:]
            await db.execute(
                "INSERT INTO settings (key, value, category) VALUES (?, ?, 'agent') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (_AGENT_POLICY_AUDIT_KEY, json.dumps(entries, ensure_ascii=False)),
            )
            await db.commit()
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[Settings] 记录智能体策略审计失败: {e}")


@router.get("/api/settings/agent-policy")
async def get_agent_security_policy(tier: Optional[str] = None):
    """获取统一权限策略（旧 tier 参数忽略，永远同一套）。

    返回统一策略 + 工作区默认值等字段；不再返回场景 ceiling / 预设。
    """
    policy, policy_saved = await _load_agent_policy_with_source(_AGENT_POLICY_KEY)
    data: Dict[str, Any] = dict(policy)
    data["workspace_root_default"] = agent_access_mode.default_workspace_root()
    data["storage_key"] = _AGENT_POLICY_KEY
    data["access_mode_default"] = agent_access_mode.ACCESS_MODE_FULL
    data["access_mode_source"] = (
        "saved"
        if policy_saved and agent_access_mode.is_valid_access_mode(policy.get("access_mode"))
        else "builtin_default"
    )
    return {"code": 0, "success": True, "data": data}


@router.get("/api/settings/agent-policy/audit")
async def get_agent_policy_audit(limit: int = 20, tier: Optional[str] = None):
    """读取策略变更审计流水（who / when / from→to），最新在前；旧 tier 过滤参数忽略。"""
    import json

    entries: List[Dict[str, Any]] = []
    try:
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = ?", (_AGENT_POLICY_AUDIT_KEY,)
            )
            row = await cursor.fetchone()
            if row and row[0]:
                parsed = json.loads(row[0])
                if isinstance(parsed, list):
                    entries = [item for item in parsed if isinstance(item, dict)]
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[Settings] 读取智能体策略审计失败: {e}")
    entries = list(reversed(entries))
    try:
        safe_limit = max(1, min(int(limit or 20), 200))
    except (TypeError, ValueError):
        safe_limit = 20
    return {
        "code": 0,
        "success": True,
        "data": {"entries": entries[:safe_limit], "total": len(entries)},
    }


@router.post("/api/settings/agent-policy")
async def update_agent_security_policy(
    request: AgentSecurityPolicyRequest,
    http_request: Request = None,  # type: ignore[assignment]  # 直接函数调用（既有单测）无需 Request
):
    """更新统一权限策略（旧 tier 字段忽略，永远写同一行）。"""
    import json
    from app.core.agent_tool_registry import AgentToolRegistry

    tier = agent_tier.AgentTier.GLOBAL

    # 4 档权限白名单校验（对标 Claude Code plan/default/acceptEdits/bypassPermissions）
    if request.mutation_gate_mode not in _VALID_MUTATION_GATE_MODES:
        return {
            "code": 1,
            "success": False,
            "message": f"非法权限档位 '{request.mutation_gate_mode}'，允许值: {sorted(_VALID_MUTATION_GATE_MODES)}",
        }

    # T-035 权限选择器 + 工作区两层：逐字段校验（非法 → 400 且逐字段说明）。
    # None = 请求没带这个字段 → 沿用 DB 里的既有值（老客户端既不放宽也不收紧）。
    storage_key = _AGENT_POLICY_KEY
    before_policy = await _load_agent_policy(storage_key)
    field_errors: List[Dict[str, str]] = []

    # 请求没带 access_mode = 沿用本档既有值；本档没存过 → 沿用该档内置默认（T-177）
    resolved_access_mode = agent_access_mode.access_mode_from_policy(before_policy)
    if request.access_mode is not None:
        if not agent_access_mode.is_valid_access_mode(request.access_mode):
            field_errors.append({
                "field": "access_mode",
                "message": (
                    f"非法权限档 '{request.access_mode}'，允许值: "
                    f"{' / '.join(agent_access_mode.ACCESS_MODES)}"
                ),
            })
        else:
            resolved_access_mode = agent_access_mode.normalize_access_mode(request.access_mode)

    resolved_workspace_root = str(before_policy.get("workspace_root") or "")
    if request.workspace_root is not None:
        raw_root = str(request.workspace_root).strip()
        if not raw_root:
            # 显式清空 = 未设置：该档位下文件类工具一律拒（workspace_not_configured）
            resolved_workspace_root = ""
        else:
            try:
                candidate_root = Path(os.path.expanduser(raw_root))
                candidate_root.mkdir(parents=True, exist_ok=True)
                if not candidate_root.is_dir():
                    raise NotADirectoryError(f"{candidate_root} 不是目录")
                resolved_workspace_root = os.path.realpath(str(candidate_root))
            except OSError as exc:
                field_errors.append({
                    "field": "workspace_root",
                    "message": f"工作区目录不可用：{raw_root}（{exc}）",
                })

    resolved_workspace_novel = str(before_policy.get("workspace_novel_id") or "")
    if request.workspace_novel_id is not None:
        raw_novel = str(request.workspace_novel_id).strip()
        if raw_novel and not raw_novel.isdigit():
            field_errors.append({
                "field": "workspace_novel_id",
                "message": f"作品 ID 必须是数字或留空，收到 '{raw_novel}'",
            })
        else:
            resolved_workspace_novel = raw_novel

    if field_errors:
        raise HTTPException(
            status_code=400,
            detail={
                "code": 400,
                "success": False,
                "message": f"权限策略字段校验失败（{len(field_errors)} 项），已拒绝保存",
                "data": {
                    "errors": field_errors,
                    "allowed_access_modes": list(agent_access_mode.ACCESS_MODES),
                },
            },
        )

    # 白名单仅允许注册为 WRITE 级别的工具，防止注入提权
    valid_write_tools = {
        m["name"] for m in AgentToolRegistry.get_tools_metadata_by_permission("WRITE")
    }
    filtered_whitelist = [
        t for t in request.autonomous_whitelist
        if t in valid_write_tools or t.replace('_', '.') in valid_write_tools or t.replace('.', '_') in valid_write_tools
    ]

    # capabilities 白名单过滤：未知能力键一律丢弃，值强制 bool（防注入提权）
    filtered_capabilities = {
        k: bool(v) for k, v in request.capabilities.items()
        if k in _VALID_CAPABILITY_KEYS
    }

    req_dict = request.model_dump()
    req_dict.pop("tier", None)
    req_dict["autonomous_whitelist"] = filtered_whitelist
    req_dict["capabilities"] = filtered_capabilities
    # T-035：落库的永远是「生效值」（请求未带的字段沿用 DB 既有值），
    # 因此老策略不会被静默收紧，新策略也不会漏写字段。
    req_dict["access_mode"] = resolved_access_mode
    # T-346 唯一真源：旧执行字段（mutation_gate_mode / allow_terminal）只能是四档的
    # **派生镜像**，不许和 access_mode 各写一半 —— 各写一半时读时迁移会取更窄的那一半，
    # 用户刚选的宽档会被悄悄收窄（改个工作区目录就掉回"需确认"）。
    #   ① 请求显式给了 access_mode → 以它为准，镜像由它派生；
    #   ② 请求压根没提这两个镜像字段（只改工作区目录这类）→ 由既有档位派生；
    #   ③ 请求显式写了镜像字段但没给 access_mode（T-346 之前的老客户端）→ 保持原样，
    #      读时迁移按"冲突取更窄"兜底。
    _explicit_fields = set(getattr(request, "model_fields_set", ()) or ())
    _mirror_explicit = bool(_explicit_fields & {"mutation_gate_mode", "allow_terminal"})
    _mode_explicit = (
        "access_mode" in _explicit_fields
        and agent_access_mode.is_valid_access_mode(request.access_mode)
    )
    if _mode_explicit or not _mirror_explicit:
        req_dict.update(agent_access_mode.derive_legacy_policy_fields(resolved_access_mode))
    req_dict["workspace_root"] = resolved_workspace_root
    req_dict["workspace_novel_id"] = resolved_workspace_novel
    val = json.dumps(req_dict, ensure_ascii=False)
    try:
        db = await get_standalone_db("app")
        try:
            await db.execute(
                "INSERT INTO settings (key, value, category) VALUES (?, ?, 'agent') "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (storage_key, val),
            )
            await db.commit()
        finally:
            await db.close()
    except Exception as e:
        logger.error(f"[Settings] 保存智能体策略失败: {e}")
        return {"code": 1, "success": False, "message": f"保存失败: {e}"}

    await _append_agent_policy_audit(tier, _resolve_operator(http_request), before_policy, req_dict)

    return {"code": 0, "success": True, "message": "权限策略已保存，立即生效", "data": req_dict}


@router.get("/api/settings/audit-stats")
async def get_audit_stats():
    """获取工具调用审计日志统计"""
    try:
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                "SELECT COUNT(*), SUM(CASE WHEN success=1 THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN success=0 THEN 1 ELSE 0 END), "
                "MAX(created_at) FROM tool_audit_log"
            )
            row = await cursor.fetchone()
            total = row[0] or 0
            success_count = row[1] or 0
            fail_count = row[2] or 0
            last_call = row[3] or "-"
            return {
                "code": 0,
                "success": True,
                "data": {
                    "total": total,
                    "success_count": success_count,
                    "fail_count": fail_count,
                    "last_call": last_call,
                },
            }
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[Settings] 获取审计统计失败: {e}")
        # 失败必须报失败：把异常抹成 total=0 + success=True 会让用户以为门禁从未拦截过任何操作
        return {"code": 1, "success": False, "message": "审计统计读取失败", "data": None}


@router.post("/api/settings/audit-clear", dependencies=[Depends(require_destructive_auth)])
async def clear_audit_logs():
    """清空工具调用审计日志"""
    try:
        db = await get_standalone_db("app")
        try:
            await db.execute("DELETE FROM tool_audit_log")
            await db.commit()
        finally:
            await db.close()
        return {"code": 0, "success": True, "message": "审计日志已清空"}
    except Exception as e:
        logger.error(f"[Settings] 清空审计日志失败: {e}")
        return {"code": 1, "success": False, "message": f"清空失败: {e}"}


@router.get("/api/settings/audit-logs")
async def get_tool_audit_logs(limit: int = 50, session_id: str = "", tool_name: str = ""):
    """获取底层工具调用与Agent任务执行审计流水记录"""
    from app.core.tool_audit import ToolAuditLog
    records = await ToolAuditLog.query(session_id=session_id, tool_name=tool_name, limit=limit)
    return {"code": 0, "success": True, "data": records}


@router.get("/api/settings/tool-registry-matrix")
async def get_tool_registry_matrix():
    """
    获取底层工具注册表实时安全分级矩阵与动态防护策略。
    拒绝前端硬编码，以 AgentToolRegistry 真实运行态为单一真源。
    """
    try:
        from app.core.creative_crud_tools import register_creative_crud_tools, MUTATING_WRITE_TOOLS
        register_creative_crud_tools()
    except Exception as e:
        logger.debug(f"[Settings] 预热注册创作工具异常: {e}")

    # 读取当前策略
    policy = {
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "allow_terminal": False,
    }
    try:
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute("SELECT value FROM settings WHERE key = 'agent_security_policy'")
            row = await cursor.fetchone()
            if row and row[0]:
                import json
                policy.update(json.loads(row[0]))
        finally:
            await db.close()
    except Exception as e:
        logger.debug(f"[Settings] 获取策略矩阵异常: {e}")

    gate_mode = policy.get("mutation_gate_mode", "always_ask")
    allow_term = policy.get("allow_terminal", False)
    plan_enforced = policy.get("plan_approval_enforced", True)

    from app.core.agent_tool_registry import AgentToolRegistry
    tools_list = []
    for name, info in sorted(AgentToolRegistry._registry.items()):
        lvl = info.get("permission_level", "UNKNOWN")
        cat = info.get("category", "general")
        desc = info.get("description", "")

        # 动态判定当前防护策略状态
        if gate_mode == "read_only":
            behavior = "沙箱放行 (只读)" if lvl == "READ" else "沙箱阻断 (Read-Only 拦截)"
            status = "safe" if lvl == "READ" else "blocked"
        elif name in ("terminal", "terminal_execute") or name.endswith(".terminal"):
            behavior = "控制台执行（受控）" if allow_term else "严格阻断（策略禁用 allow_terminal=False）"
            status = "warn" if allow_term else "blocked"
        elif lvl == "WRITE":
            if gate_mode == "autonomous_whitelist" and not plan_enforced:
                behavior = "极速自主白名单自动执行"
                status = "auto"
            else:
                behavior = "强制 Ticket 快照人机审批"
                status = "ask"
        elif lvl == "DELETE":
            behavior = "严格阻断（禁止 Agent 自动删除）"
            status = "blocked"
        elif lvl == "SYSTEM":
            behavior = "系统级防护阻断"
            status = "blocked"
        else:
            behavior = "静默执行放行"
            status = "safe"

        tools_list.append({
            "name": name,
            "category": cat,
            "level": lvl,
            "description": desc,
            "gate_behavior": behavior,
            "status": status,
            "is_registered": True,
        })

    return {
        "code": 0,
        "success": True,
        "data": {
            "total": len(tools_list),
            "tools": tools_list,
            "current_policy": policy,
        },
    }

# ============================================================
# 联网检索设置（三项：开关 / 搜索引擎 / 结果条数上限）
# ============================================================
# 口径（用户裁定 T-162）：不再出现「服务地址 + 密钥」这种要用户去申请搜索服务的
# 设计，改动也不许回退成厂商专属通道；检索一律走本机浏览器的结果页。
from app.services import local_browser_search as _local_search  # noqa: E402


class WebSearchSettingsRequest(BaseModel):
    enabled: bool = True
    engine: str = _local_search.DEFAULT_ENGINE
    max_results: int = Field(
        default=_local_search.DEFAULT_MAX_RESULTS, ge=1, le=_local_search.HARD_MAX_RESULTS
    )


@router.get("/api/settings/web-search")
async def get_web_search_settings():
    """读联网检索设置。没存过就返回默认（开关打开、必应、5 条）——零配置可用。"""
    try:
        settings = await _local_search.load_settings()
        return {"success": True, "data": settings.to_dict(),
                "engines": list(_local_search.ENGINE_KEYS)}
    except Exception as e:
        logger.error(f"[Settings] 读联网检索设置失败: {e}")
        return {"success": False, "data": _local_search.SearchSettings().to_dict(),
                "engines": list(_local_search.ENGINE_KEYS)}


@router.post("/api/settings/web-search")
async def save_web_search_settings(payload: WebSearchSettingsRequest):
    """写联网检索设置（只这三个键；引擎非法就不存，不猜成别的）。"""
    if payload.engine not in _local_search.ENGINE_SELECTORS:
        raise HTTPException(
            status_code=400,
            detail={"code": 400, "success": False, "message": "请选择可用的搜索引擎"},
        )
    normalized = _local_search.normalize_settings({
        _local_search.SETTING_ENABLED: "1" if payload.enabled else "0",
        _local_search.SETTING_ENGINE: payload.engine,
        _local_search.SETTING_MAX_RESULTS: payload.max_results,
    })
    try:
        db = await get_standalone_db("app")
        try:
            for key, value in (
                (_local_search.SETTING_ENABLED, "1" if normalized.enabled else "0"),
                (_local_search.SETTING_ENGINE, normalized.engine),
                (_local_search.SETTING_MAX_RESULTS, str(normalized.max_results)),
            ):
                await db.execute(
                    "INSERT INTO settings (key, value, category) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value, _local_search.SETTING_CATEGORY),
                )
            await db.commit()
        finally:
            await db.close()
    except Exception as e:
        logger.error(f"[Settings] 保存联网检索设置失败: {e}")
        return {"success": False, "message": "保存失败，请稍后再试"}
    return {"success": True, "data": normalized.to_dict()}


# ============================================================
# AI 权限档位（T-346：四档，唯一真源）
# ------------------------------------------------------------
# 档位是"用户设置"，改完必须**立刻生效**（裁决时现读 settings），而不是跟着某个
# 前端 store 或内核启动参数走。默认档 = 工作区内修改（要确认）。
# 存储：settings 表 agent_security_policy 行的 access_mode 字段（唯一真源，
#       与 agent-policy 端点写的是同一格）；旧键 ai_write_permission 只做读时迁移。
#   ai_write_permission_tools   永久允许的工具清单（JSON 数组，只按工具，没有通配符）
# ============================================================
from app.core import ai_write_permission as _ai_write_permission  # noqa: E402


class AIWritePermissionRequest(BaseModel):
    mode: str = Field("", description="档位：read_only / workspace_write / auto / full")


@router.get("/api/settings/ai-write-permission")
async def get_ai_write_permission():
    """读当前档位（四档之一）+ 永久允许的工具清单。没存过就返回默认档。"""
    try:
        mode = await _ai_write_permission.get_mode()
        snapshot = _ai_write_permission.mode_snapshot(mode)
        snapshot["allowed_tools"] = await _ai_write_permission.get_allowed_tools()
        return {"success": True, "data": snapshot}
    except Exception as e:
        logger.error(f"[Settings] 读 AI 写权限失败: {e}")
        return {"success": False, "message": "读取失败，请稍后再试",
                "data": _ai_write_permission.mode_snapshot()}


@router.post("/api/settings/ai-write-permission")
async def save_ai_write_permission(payload: AIWritePermissionRequest, request: Request = None):
    """写档位。认不出来的值一律拒绝（不猜成更宽松的档）。"""
    raw = str(payload.mode or "").strip().lower()
    if raw and not _ai_write_permission.is_valid_mode(raw):
        raise HTTPException(
            status_code=400,
            detail={"code": 400, "success": False, "message": "请选择可用的写权限档位"},
        )
    try:
        operator = _resolve_operator(request)
        # 切档必须进变更记录（此前只有 agent-policy 端点记账，对话面板/设置页
        # 切「直接干 / 先问我 / 只看不改」不留痕，设置页变更记录看不到）。
        before_mode = await _ai_write_permission.get_mode()
        mode = await _ai_write_permission.set_mode(
            raw or _ai_write_permission.DEFAULT_MODE, operator=operator
        )
        await _append_agent_policy_audit(
            agent_tier.AgentTier.GLOBAL,
            operator,
            {"access_mode": before_mode},
            {"access_mode": mode},
        )
        snapshot = _ai_write_permission.mode_snapshot(mode)
        snapshot["allowed_tools"] = await _ai_write_permission.get_allowed_tools()
        return {"success": True, "data": snapshot}
    except Exception as e:
        logger.error(f"[Settings] 保存 AI 写权限失败: {e}")
        return {"success": False, "message": "保存失败，请稍后再试"}


class AIWritePermissionRevokeToolRequest(BaseModel):
    tool: str = Field("", description="要撤销永久允许的工具名（具体工具，不接受通配符）")


@router.post("/api/settings/ai-write-permission/revoke-tool")
async def revoke_ai_write_permission_tool(
    payload: AIWritePermissionRevokeToolRequest, request: Request = None
):
    """撤销某个工具的「永久允许」：此后该工具的写操作恢复按档位确认。

    永久允许在对话确认里按工具授予（settings 键 ai_write_permission_tools），
    此前没有任何撤销入口；这里补齐列表撤销并写变更记录。
    """
    tool = str(payload.tool or "").strip()
    if not tool or tool in ("*", "all", "ALL"):
        raise HTTPException(
            status_code=400,
            detail={"code": 400, "success": False, "message": "请给出要撤销的具体工具名"},
        )
    try:
        before_tools = await _ai_write_permission.get_allowed_tools()
        after_tools = await _ai_write_permission.revoke_tool(tool)
        if before_tools != after_tools:
            await _append_agent_policy_audit(
                agent_tier.AgentTier.GLOBAL,
                _resolve_operator(request),
                {"permanent_allowed_tools": before_tools},
                {"permanent_allowed_tools": after_tools},
            )
        mode = await _ai_write_permission.get_mode()
        snapshot = _ai_write_permission.mode_snapshot(mode)
        snapshot["allowed_tools"] = after_tools
        snapshot["revoked"] = tool if before_tools != after_tools else ""
        return {"success": True, "data": snapshot}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Settings] 撤销永久允许失败: {e}")
        return {"success": False, "message": "撤销失败，请稍后再试"}


# ============================================================
# 系统增量差分热更新引擎（Task 16.1）
# ============================================================
from app.services.updater import (  # noqa: E402
    LzhUpdater,
    CURRENT_APP_VERSION,
    UpdateVerificationError,
    UpdateApplyError,
)
from fastapi import UploadFile, File  # noqa: E402


class UpdateFeedCheckRequest(BaseModel):
    feed_url: Optional[str] = None
    feed_data: Optional[Dict[str, Any]] = None


@router.get("/api/settings/update/check")
async def check_for_updates():
    """只报当前版本。此端点不联网、不读 Feed，未做更新检查——
    不许写死 has_update=False/latest=当前版冒充「已检查无更新」。
    真检查走 POST /api/settings/update/check-feed 或桌面更新通道。"""
    return {
        "success": False,
        "message": "此端点未执行更新检查（不联网），仅返回当前版本；请走更新通道检查",
        "data": {
            "current_version": CURRENT_APP_VERSION,
            "checked": False,
            "has_update": None,
            "latest_version": None,
            "is_compatible": None,
        },
    }


@router.post("/api/settings/update/check-feed")
async def check_for_updates_feed(req: UpdateFeedCheckRequest):
    """基于指定的 Feed 元数据检查更新"""
    feed = req.feed_data or {}
    res = LzhUpdater.check_update_from_feed(CURRENT_APP_VERSION, feed)
    return {"success": True, "data": res.model_dump()}


class HotPatchCheckRequest(BaseModel):
    apply: bool = True


@router.get("/api/settings/update/hot-status")
async def hot_patch_status():
    """热补丁状态：整包版本/已应用补丁/是否待重启（界面明示用）。"""
    from app.services.updater import hotpatch_status

    return {"success": True, "data": hotpatch_status()}


@router.post("/api/settings/update/hot-check")
async def hot_patch_check(req: HotPatchCheckRequest):
    """查 Worker hot-meta，有同基线小补丁则下载→验签→应用。

    整包优先：前端只在整包无新版时调本端点。失败如实返回 stage=error。
    """
    import asyncio

    from app.services.updater import check_and_apply_hot_patch

    data = await asyncio.to_thread(check_and_apply_hot_patch, req.apply)
    return {"success": data.get("stage") != "error", "data": data,
            "message": data.get("message") or ""}


@router.post("/api/settings/update/restart-backend")
async def restart_backend_for_hot_patch(request: Request):
    """补丁已应用后点击重启：后端优雅退出，桌面壳看门狗同端口自动拉起。

    安装版后端由桌面壳监管（exit 且 appReady 时 scheduleSilentBackendRestart
    同 spec 同端口重启），新进程启动时 overlay 加载补丁后端代码，前端轮询
    health 恢复后刷新页面即生效——不必整壳 relaunch，旧桌面壳也能用。
    只认本机回环请求；开发版无壳监管，拒绝并明示手动重启，不假装。
    """
    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "localhost"):
        return {"success": False, "message": "只允许本机重启后端"}
    if os.environ.get("LIZUI_PACKAGED") != "1" and not getattr(sys, "frozen", False):
        return {"success": False,
                "message": "开发版后端无桌面壳监管，请手动重启后端"}
    import threading

    def _exit_soon() -> None:
        logger.info("[Updater] 补丁点击重启：后端退出，等桌面壳看门狗拉起")
        os._exit(0)

    threading.Timer(0.8, _exit_soon).start()
    return {"success": True, "message": "后端正在重启，恢复后页面自动刷新"}


@router.post("/api/settings/update/apply", dependencies=[Depends(require_destructive_auth)])
async def apply_update_package(file: UploadFile = File(...)):
    """上传并应用 .lzhupd 增量差分更新包"""
    if not (file.filename or "").endswith(".lzhupd"):
        raise HTTPException(
            status_code=400,
            detail={"code": 400, "success": False, "message": "仅支持 .lzhupd 差分更新包格式"},
        )

    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".lzhupd", delete=False) as tmp:
        tmp_path = Path(tmp.name)
        content = await file.read()
        tmp_path.write_bytes(content)

    import time as _time

    _update_ref = f"{file.filename or 'update.lzhupd'}#{int(_time.time())}"

    def _record_update(status: str, message: str) -> None:
        try:
            from app.services.download_task_store import record_task as _dl_record
            _dl_record(kind="update", ref_id=_update_ref,
                       title=f"软件更新 {file.filename or ''}".strip(), status=status,
                       percent=100 if status == "completed" else 0, message=message,
                       file_size=len(content))
        except Exception:
            pass

    try:
        from app.services.updater import hotpatch_install_root

        res = LzhUpdater.apply_bundle(
            tmp_path, hotpatch_install_root(),
            current_version=CURRENT_APP_VERSION, enforce_patch_whitelist=True,
        )
        _record_update("completed", "更新包已应用")
        return {"success": True, "data": res}
    except (UpdateVerificationError, UpdateApplyError) as err:
        logger.error(f"[Updater] 更新包执行失败: {err}")
        _record_update("failed", f"更新失败：{err}")
        return {"success": False, "message": str(err)}
    except Exception as err:
        logger.error(f"[Updater] 更新包执行异常: {err}")
        _record_update("failed", f"更新失败：{err}")
        return {"success": False, "message": f"更新失败：{err}"}
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except Exception as _suppressed_unlink:
                logger.debug("[Updater] 临时包清理已忽略: %s", _suppressed_unlink)

