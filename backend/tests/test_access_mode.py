"""T-035 权限选择器（access_mode）三档 + 工作区两层围栏。

钉住六件事（全部走真实代码路径，不依赖运行中的 FastAPI 进程）：
  ① 三种 mode × 四类权限（READ / WRITE / SYSTEM / DESTROY）的放行矩阵，逐格断言；
  ② 具体工具：read_only 下 query_novels 放行 / save_chapter_content 拒 / terminal 拒；
     workspace_write 下 save_chapter_content 放行 / terminal 只在有 workspace_root 时放行
     / plugin_install 拒；full 下按档位 ceiling 放行；
  ③ 缺失 access_mode 字段 → full（向后兼容，绝不静默收紧），GET 能读出 full；
  ④ 交集语义：mode 比 tier 更窄时以 mode 为准（creative + read_only → 仍拒）；
  ⑤ 拒绝体结构：code=access_mode_denied，data 字段齐全，reason 是人话；
  ⑥ 工作区围栏：.. 穿越 / 符号链接逃逸 / 绝对路径越界 / 未配置工作区 / 作品范围不符 /
     默认目录自动创建，且被拒时工具函数从未执行。
"""
import json
import os
import sqlite3
from itertools import product
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.api import settings as settings_api
from app.core import agent_access_mode as am
from app.core.agent_runtime import (
    AuthAction,
    Channel,
    RuntimeContext,
    authorize_tool,
    execute_and_audit,
)

POLICY_KEY = "agent_security_policy"


# ============================================================
# 夹具：隔离的策略库（authorize_tool 每次现读 settings 表）
# ============================================================

@pytest.fixture
def policy_db(tmp_path, monkeypatch):
    db_path = tmp_path / "access_mode.db"
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS settings ("
            "key TEXT PRIMARY KEY, value TEXT, category TEXT DEFAULT 'general', "
            "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
        )
        conn.commit()
    monkeypatch.setattr("app.core.paths.DATABASE_PATH", db_path)
    return db_path


def _write_policy(db_path, payload, key=POLICY_KEY):
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, 'agent')",
            (key, json.dumps(payload)),
        )
        conn.commit()


def _policy(**overrides):
    base = {
        "mutation_gate_mode": "always_ask",
        "plan_approval_enforced": True,
        "audit_logging_enabled": True,
        "allow_terminal": False,
        "autonomous_whitelist": [],
        "capabilities": {},
    }
    base.update(overrides)
    return base


REGISTRY = {
    "query_novels": {"permission_level": "READ"},
    "save_chapter_content": {"permission_level": "WRITE"},
    "character.delete": {"permission_level": "DELETE"},
    "terminal": {"permission_level": "SYSTEM"},
    "plugin_install": {"permission_level": "SYSTEM"},
    "mcp_call_tool": {"permission_level": "SYSTEM"},
    "workflow_run": {"permission_level": "SYSTEM"},
    "job_start": {"permission_level": "SYSTEM"},
    "file_read": {"permission_level": "READ"},
    "file_write": {"permission_level": "WRITE"},
}


def _reg(entries=None):
    class _R:
        _registry = entries if entries is not None else REGISTRY
    return _R


def _auth(tool_name, *, tier=None, channel=Channel.BLOCKING, registry=None):
    ctx = RuntimeContext(tier=tier) if tier else RuntimeContext()
    return authorize_tool(
        tool_name, ctx, channel=channel, registry=registry or _reg(),
    )


# ============================================================
# ① 三档 × 四类权限：放行矩阵逐格断言
# ============================================================

MATRIX = {
    ("read_only", "READ"): True,
    ("read_only", "WRITE"): False,
    ("read_only", "SYSTEM"): False,
    ("read_only", "DESTROY"): False,
    ("workspace_write", "READ"): True,
    ("workspace_write", "WRITE"): True,
    ("workspace_write", "SYSTEM"): False,
    ("workspace_write", "DESTROY"): False,
    # T-346 新增的第四档：自动执行 = 工作区内写免确认；系统级等级仍拒（只有完全权限放）
    ("auto", "READ"): True,
    ("auto", "WRITE"): True,
    ("auto", "SYSTEM"): False,
    ("auto", "DESTROY"): False,
    ("full", "READ"): True,
    ("full", "WRITE"): True,
    ("full", "SYSTEM"): True,
    ("full", "DESTROY"): True,
}


def test_matrix_covers_four_modes_times_four_levels():
    """矩阵必须是穷举的 4 × 4 = 16 格，不留空格（T-346：四档）。"""
    assert len(MATRIX) == 16 == len(am.ACCESS_MODES) * 4


@pytest.mark.parametrize("mode,level", list(MATRIX))
def test_access_mode_matrix(mode, level):
    allowed, reason = am.access_mode_allows(mode, level, "domain_tool", "/ws/root")
    assert allowed is MATRIX[(mode, level)], f"{mode} × {level} 判定错误"
    if allowed:
        assert reason == ""
    else:
        assert reason, "拒绝必须给理由"
        assert "当前权限档" in reason


@pytest.mark.parametrize("mode", list(am.ACCESS_MODES))
def test_matrix_levels_are_exhaustive(mode):
    """同一 mode 下四类权限的放行结果必须与矩阵的整行一致。"""
    row = {level: am.access_mode_allows(mode, level, "domain_tool", "/ws/root")[0]
           for level in ("READ", "WRITE", "SYSTEM", "DESTROY")}
    expected = {level: MATRIX[(mode, level)] for level in ("READ", "WRITE", "SYSTEM", "DESTROY")}
    assert row == expected


# ============================================================
# ② 具体工具用例（纯函数 + 真实门禁各一遍）
# ============================================================

def test_read_only_tool_levels():
    # READ 级作品数据工具：放行
    assert am.access_mode_allows("read_only", "READ", "query_novels", "")[0] is True
    # WRITE 级创作工具：拒
    allowed, reason = am.access_mode_allows("read_only", "WRITE", "save_chapter_content", "")
    assert allowed is False and "仅可查看" in reason
    # 终端：拒（按名字判定，即使注册表把它标成 SYSTEM）
    allowed, reason = am.access_mode_allows("read_only", "SYSTEM", "terminal", "/ws/root")
    assert allowed is False and "仅可查看" in reason
    # 文件类工具：read_only 连读文件都拒
    allowed, reason = am.access_mode_allows("read_only", "READ", "file_read", "/ws/root")
    assert allowed is False and "文件类工具" in reason
    # 扩展交互 / 系统级工具：按名拒
    for tool in ("browser.interact", "insert_text", "fill_form", "execute_page_action",
                 "job_start", "workflow_run", "plugin_install", "mcp_call_tool",
                 "browser.assert", "browser.act"):
        allowed, reason = am.access_mode_allows("read_only", "READ", tool, "/ws/root")
        assert allowed is False, f"{tool} 在仅可查看档必须被拒"
        assert "仅可查看" in reason


def test_workspace_write_tool_levels():
    assert am.access_mode_allows(
        "workspace_write", "WRITE", "save_chapter_content", "/ws/root")[0] is True
    assert am.access_mode_allows(
        "workspace_write", "READ", "query_novels", "/ws/root")[0] is True
    # SYSTEM / DESTROY 一律拒（T-346：系统级等级只有完全权限放行）
    for level, tool in (("SYSTEM", "system_probe"), ("DESTROY", "purge_all")):
        allowed, reason = am.access_mode_allows("workspace_write", level, tool, "/ws/root")
        assert allowed is False and "系统级操作" in reason
    # 删除属"写入"这一类：本档放行，但必须逐次确认（判定表 delete 列）
    delete_decision = am.judge_action(
        "workspace_write", action="delete", permission_level="DELETE",
        tool_name="character.delete", workspace_root="/ws/root",
    )
    assert delete_decision.allowed is True and delete_decision.requires_confirmation is True
    # 未设置工作区 → 终端拒（理由写明未设置工作区）
    allowed, reason = am.access_mode_allows("workspace_write", "SYSTEM", "terminal", "")
    assert allowed is False and "未设置工作区" in reason
    # 设置了工作区 → 终端在 access_mode 层放行（仍受既有 allow_terminal 门禁约束）
    assert am.access_mode_allows("workspace_write", "SYSTEM", "terminal", "/ws/root")[0] is True
    # 系统级工具即使被注册成 READ 也不放行
    for tool in ("plugin_install", "mcp_call_tool", "workflow_run", "job_start"):
        allowed, reason = am.access_mode_allows("workspace_write", "READ", tool, "/ws/root")
        assert allowed is False and "系统级操作" in reason


def test_full_mode_allows_everything_at_this_layer():
    for level in ("READ", "WRITE", "SYSTEM", "DESTROY"):
        for tool in ("query_novels", "terminal", "file_write", "plugin_install"):
            assert am.access_mode_allows("full", level, tool, "")[0] is True


def test_authorize_tool_read_only(policy_db):
    _write_policy(policy_db, _policy(access_mode="read_only"))
    # query_novels（READ）→ 放行
    ok = _auth("query_novels", channel=Channel.STREAM)
    assert ok.action == AuthAction.EXECUTE and ok.error is None
    # save_chapter_content（WRITE）→ 拒
    denied_write = _auth("save_chapter_content", channel=Channel.STREAM)
    assert denied_write.action == AuthAction.DENY
    assert denied_write.error["code"] == "access_mode_denied"
    # terminal → 拒（access_mode 先于既有 allow_terminal 门禁判死）
    denied_term = _auth("terminal")
    assert denied_term.action == AuthAction.DENY
    assert denied_term.error["code"] == "access_mode_denied"
    assert "仅可查看" in denied_term.error["data"]["reason"]


def test_authorize_tool_workspace_write(policy_db, tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    # 有工作区 + allow_terminal → 终端进入既有确认门（不是 DENY）
    _write_policy(policy_db, _policy(
        access_mode="workspace_write", workspace_root=str(root), allow_terminal=True))
    ok_write = _auth("save_chapter_content")
    assert ok_write.action != AuthAction.DENY and ok_write.error is None
    ok_term = _auth("terminal")
    assert ok_term.action == AuthAction.CONFIRM_TRUST_DIALOG and ok_term.error is None
    # 白名单 / 只读档位都不影响「插件安装」被拒
    denied_plugin = _auth("plugin_install")
    assert denied_plugin.action == AuthAction.DENY
    assert denied_plugin.error["code"] == "access_mode_denied"

    # 未配置工作区 → 终端拒，理由写「未设置工作区」
    _write_policy(policy_db, _policy(
        access_mode="workspace_write", workspace_root="", allow_terminal=True))
    denied_term = _auth("terminal")
    assert denied_term.action == AuthAction.DENY
    assert "未设置工作区" in denied_term.error["data"]["reason"]

    # 配置了工作区但策略没开 allow_terminal → 仍被既有策略门禁拒（交集）
    _write_policy(policy_db, _policy(
        access_mode="workspace_write", workspace_root=str(root), allow_terminal=False))
    denied_by_policy = _auth("terminal")
    assert denied_by_policy.action == AuthAction.DENY
    assert denied_by_policy.error is None
    assert denied_by_policy.reason == "policy_terminal_disabled"


def test_full_mode_no_scene_ceiling(policy_db):
    """2026-12-19 统一一套：场景标签不再按 ceiling 拒工具，判定只看统一策略。"""
    _write_policy(policy_db, _policy(access_mode="full"))
    ok = _auth("save_chapter_content", tier="creative", channel=Channel.STREAM)
    assert ok.action != AuthAction.DENY and ok.error is None
    # terminal 不再因「创作场景」被拒；仍受 allow_terminal 策略约束
    denied = _auth("terminal", tier="creative")
    assert denied.action == AuthAction.DENY
    assert denied.reason != "tier_denied"
    assert (denied.error or {}).get("code") != "tier_denied"


# ============================================================
# ③ 缺失字段 → full（向后兼容）
# ============================================================

class _FakeCursor:
    def __init__(self, row=None):
        self._row = row

    async def fetchone(self):
        return self._row


class _FakeDB:
    def __init__(self, store):
        self._store = store

    async def execute(self, sql, params=()):
        if sql.strip().split()[0].upper() == "SELECT":
            value = self._store.get(params[0]) if params else None
            return _FakeCursor(None if value is None else (value,))
        self._store[params[0]] = params[1]
        return _FakeCursor(None)

    async def commit(self):
        return None

    async def close(self):
        return None


@pytest.fixture
def policy_store(monkeypatch):
    store = {}

    async def _fake_get_standalone_db(_name):
        return _FakeDB(store)

    monkeypatch.setattr(settings_api, "get_standalone_db", _fake_get_standalone_db)
    return store


async def test_missing_access_mode_defaults_to_full_in_get(policy_store):
    """老策略（JSON 里没有 access_mode）读出来必须是 full，不许静默收紧。"""
    policy_store[POLICY_KEY] = json.dumps({"mutation_gate_mode": "always_ask"})
    got = await settings_api.get_agent_security_policy()
    assert got["data"]["access_mode"] == "full"
    assert got["data"]["workspace_novel_id"] == ""
    assert got["data"]["workspace_root"], "默认工作区目录必须给出一个真实路径"


async def test_missing_access_mode_defaults_to_full_in_runtime(policy_db):
    """DB 行缺字段 → 运行时视为 full：WRITE 工具照旧放行到确认门。"""
    _write_policy(policy_db, {"mutation_gate_mode": "always_ask"})
    auth = _auth("save_chapter_content")
    assert auth.action != AuthAction.DENY
    assert auth.error is None


async def test_post_garbage_access_mode_returns_400_with_per_field_errors(policy_store):
    req = settings_api.AgentSecurityPolicyRequest(access_mode="god_mode")
    with pytest.raises(HTTPException) as exc_info:
        await settings_api.update_agent_security_policy(req)
    exc = exc_info.value
    assert exc.status_code == 400
    assert exc.detail["success"] is False
    errors = exc.detail["data"]["errors"]
    assert [item["field"] for item in errors] == ["access_mode"]
    assert "允许值" in errors[0]["message"]
    assert exc.detail["data"]["allowed_access_modes"] == list(am.ACCESS_MODES)


async def test_post_persists_access_mode_and_audits_from_to(policy_store):
    req = settings_api.AgentSecurityPolicyRequest(
        access_mode="read_only", workspace_novel_id="7")
    resp = await settings_api.update_agent_security_policy(req)
    assert resp["code"] == 0
    assert resp["data"]["access_mode"] == "read_only"
    assert resp["data"]["workspace_novel_id"] == "7"
    stored = json.loads(policy_store[POLICY_KEY])
    assert stored["access_mode"] == "read_only"
    audit = json.loads(policy_store["agent_policy_audit_log"])
    changed = {item["field"]: item for item in audit[-1]["changes"]}
    assert changed["access_mode"]["from"] == "full"
    assert changed["access_mode"]["to"] == "read_only"
    assert changed["workspace_novel_id"]["to"] == "7"


async def test_post_without_access_mode_keeps_stored_value(policy_store):
    """老客户端不传该字段 → 沿用既有值（既不放宽也不收紧）。"""
    policy_store[POLICY_KEY] = json.dumps({"access_mode": "workspace_write"})
    req = settings_api.AgentSecurityPolicyRequest(mutation_gate_mode="always_ask")
    resp = await settings_api.update_agent_security_policy(req)
    assert resp["data"]["access_mode"] == "workspace_write"


async def test_post_invalid_workspace_novel_id_returns_400(policy_store):
    req = settings_api.AgentSecurityPolicyRequest(workspace_novel_id="novel-abc")
    with pytest.raises(HTTPException) as exc_info:
        await settings_api.update_agent_security_policy(req)
    errors = exc_info.value.detail["data"]["errors"]
    assert errors[0]["field"] == "workspace_novel_id"


# ============================================================
# ④ 交集语义：mode 比 tier 更窄 → 以 mode 为准
# ============================================================

def test_creative_tier_plus_read_only_still_denies_write(policy_db):
    """creative 档 ceiling 放行 save_chapter_content，但 read_only 更窄 → 必须拒。"""
    _write_policy(
        policy_db,
        _policy(access_mode="read_only"),
        key=f"{POLICY_KEY}::creative",
    )
    denied = _auth("save_chapter_content", tier="creative")
    assert denied.action == AuthAction.DENY
    assert denied.error["code"] == "access_mode_denied", "拒绝理由必须来自更窄的 mode"
    assert denied.error["data"]["access_mode"] == "read_only"

    # 同一工具、同一档位，把 mode 换回 full → 档位放行（证明差异只来自 mode）
    _write_policy(
        policy_db,
        _policy(access_mode="full"),
        key=f"{POLICY_KEY}::creative",
    )
    allowed = _auth("save_chapter_content", tier="creative")
    assert allowed.action != AuthAction.DENY and allowed.error is None


def test_legacy_scene_row_read_as_unified_fallback(policy_db):
    """统一行缺失时旧场景行只读回退（不丢已选模式）；场景不再单独拒工具。"""
    _write_policy(policy_db, _policy(access_mode="read_only"), key=f"{POLICY_KEY}::creative")
    denied = _auth("save_chapter_content", tier="creative")
    assert denied.action == AuthAction.DENY
    assert denied.error["code"] == "access_mode_denied"


# ============================================================
# ⑤ 拒绝体结构
# ============================================================

def test_denial_body_structure(policy_db):
    _write_policy(policy_db, _policy(access_mode="read_only"))
    auth = _auth("save_chapter_content")
    assert auth.action == AuthAction.DENY
    body = auth.error
    assert body["code"] == "access_mode_denied"
    assert body["error_code"] == "access_mode_denied"
    assert body["success"] is False
    data = body["data"]
    assert data["access_mode"] == "read_only"
    assert data["tool"] == "save_chapter_content"
    assert data["required_permission"] == "WRITE"
    assert isinstance(data["reason"], str) and len(data["reason"]) > 8
    assert "仅可查看" in data["reason"], "reason 必须是给人看的原话"
    assert "仅可查看" in body["message"]


def test_denial_body_shape_matches_tier_denied(policy_db):
    """与既有 tier_denied 同形（code/success/error_code/message/data）。"""
    _write_policy(policy_db, _policy(access_mode="read_only"))
    am_body = _auth("save_chapter_content").error
    tier_body = _auth("terminal", tier="creative").error
    assert set(am_body) == set(tier_body) == {"code", "success", "error_code", "message", "data"}


# ============================================================
# ⑥ 工作区两层围栏
# ============================================================

def _ws(tmp_path):
    root = tmp_path / "ws-root"
    root.mkdir(exist_ok=True)
    return root


def test_relative_path_inside_workspace_allowed(tmp_path):
    root = _ws(tmp_path)
    assert am.check_workspace_fences(
        "file_write", {"path": "chapters/a.txt"},
        access_mode="workspace_write", workspace_root=str(root)) is None
    assert am.check_workspace_fences(
        "file_read", {"path": str(root / "chapters" / "a.txt")},
        access_mode="workspace_write", workspace_root=str(root)) is None


def test_dotdot_traversal_denied(tmp_path):
    root = _ws(tmp_path)
    body = am.check_workspace_fences(
        "file_write", {"path": "../../etc/passwd"},
        access_mode="workspace_write", workspace_root=str(root))
    assert body is not None
    assert body["code"] == "workspace_denied"
    assert "路径越界" in body["data"]["reason"]
    assert str(root) in body["data"]["reason"], "理由必须写明工作区目录"


def test_absolute_path_outside_denied(tmp_path):
    root = _ws(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    body = am.check_workspace_fences(
        "file_read", {"path": str(outside)},
        access_mode="full", workspace_root=str(root))
    assert body is not None and body["code"] == "workspace_denied"
    assert body["data"]["path"] == os.path.realpath(str(outside))


def _make_escape_link(link: Path, outside_dir: Path) -> bool:
    """在 root 里造一个指向外部目录的链接（符号链接优先；Windows 无权限时退到目录联接）。"""
    try:
        os.symlink(str(outside_dir), str(link), target_is_directory=True)
        return True
    except (OSError, NotImplementedError, AttributeError):
        pass
    if os.name == "nt":
        import subprocess
        try:
            done = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(outside_dir)],
                capture_output=True, text=True,
            )
            return done.returncode == 0 and link.exists()
        except OSError:
            return False
    return False


def test_symlink_escape_denied(tmp_path):
    root = _ws(tmp_path)
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_text("secret", encoding="utf-8")
    link = root / "link-to-outside"
    if not _make_escape_link(link, outside_dir):
        pytest.skip("本机既不允许符号链接也不允许目录联接，无法构造逃逸用例")
    body = am.check_workspace_fences(
        "file_read", {"path": str(link / "secret.txt")},
        access_mode="workspace_write", workspace_root=str(root))
    assert body is not None
    assert body["code"] == "workspace_denied", "符号链接指向外部必须被 realpath 拦住"


def test_workspace_not_configured_denies_file_tools(tmp_path):
    for tool, args in (
        ("file_read", {"path": "a.txt"}),
        ("file_write", {"path": "a.txt", "content": "x"}),
        ("terminal", {"command": "ls -la"}),
    ):
        body = am.check_workspace_fences(
            tool, args, access_mode="workspace_write", workspace_root="")
        assert body is not None, f"{tool} 在未配置工作区时必须拒"
        assert body["code"] == "workspace_not_configured"
        assert "未设置工作区目录" in body["data"]["reason"]


def test_default_workspace_dir_is_software_root(tmp_path, monkeypatch):
    """T-346：默认工作区 = 软件根（与 DSH 内核 cwd 同一个值），不再是 backend/data/ai-workspace。"""
    data_dir = tmp_path / "data"
    monkeypatch.setattr("app.core.paths.DATA_DIR", data_dir)
    resolved = am.ensure_default_workspace_root()
    assert resolved == am.default_workspace_root(), "默认必须是软件根"
    assert os.path.isdir(resolved), "软件根必须存在（本仓根目录）"

    # 旧默认目录一旦出现在库里，读出来就折成软件根（两套围栏合一）
    legacy = data_dir / am.DEFAULT_WORKSPACE_DIRNAME
    legacy.mkdir(parents=True, exist_ok=True)
    assert am.legacy_default_workspace_root() == os.path.realpath(str(legacy))
    assert am.resolve_workspace_root(str(legacy)) == am.default_workspace_root()
    assert am.ensure_workspace_dir(str(legacy)) == am.default_workspace_root()


def test_command_with_absolute_path_outside_denied(tmp_path):
    root = _ws(tmp_path)
    body = am.check_workspace_fences(
        "terminal", {"command": "cat /etc/passwd"},
        access_mode="workspace_write", workspace_root=str(root))
    assert body is not None and body["code"] == "workspace_denied"


def test_command_without_path_allowed(tmp_path):
    root = _ws(tmp_path)
    assert am.check_workspace_fences(
        "terminal", {"command": "ls -la"},
        access_mode="workspace_write", workspace_root=str(root)) is None


def test_command_with_unresolvable_path_denied(tmp_path):
    root = _ws(tmp_path)
    body = am.check_workspace_fences(
        "bash", {"command": "cp $HOME/a.txt ./b.txt"},
        access_mode="workspace_write", workspace_root=str(root))
    assert body is not None and body["code"] == "workspace_denied"
    assert "无法验证" in body["data"]["reason"]


def test_novel_scope_mismatch_denied(tmp_path):
    root = _ws(tmp_path)
    body = am.check_workspace_fences(
        "save_chapter_content", {"novel_id": "2", "chapter_id": 5},
        access_mode="workspace_write", workspace_root=str(root),
        workspace_novel_id="1")
    assert body is not None
    assert body["code"] == "workspace_scope_denied"
    # D-26（用户裁定）：作品范围围栏只约束**写**，"当前项目"的说辞也跟着从"只能读取"改成"只能修改"
    assert "当前孵化 / 创作的是作品 1" in body["data"]["reason"]


def test_novel_scope_same_id_and_unknown_id_allowed(tmp_path):
    root = _ws(tmp_path)
    assert am.check_workspace_fences(
        "save_chapter_content", {"novel_id": 1},
        access_mode="workspace_write", workspace_root=str(root),
        workspace_novel_id="1") is None
    # 工具不带 novel_id → 无法判定，按放行处理（只记 warning）
    assert am.check_workspace_fences(
        "query_novels", {},
        access_mode="workspace_write", workspace_root=str(root),
        workspace_novel_id="1") is None


def test_read_only_skips_directory_fence_because_everything_is_denied():
    """read_only 下文件类工具已在 access_mode 层被拒，围栏层不再重复判定。"""
    assert am.check_workspace_fences(
        "file_read", {"path": "/etc/passwd"}, access_mode="read_only") is None


# ---- 围栏接进唯一执行入口：被拒时工具函数从未执行 ----

async def test_execute_and_audit_blocks_escape_before_execution(policy_db, tmp_path, monkeypatch):
    root = _ws(tmp_path)
    _write_policy(policy_db, _policy(
        access_mode="workspace_write", workspace_root=str(root)))

    executed = []

    class _ExecRegistry:
        _registry = {"file_write": {"permission_level": "WRITE"}}

        @classmethod
        async def execute_tool(cls, name, arguments, preview_mode=False):
            executed.append((name, arguments))
            return {"success": True, "data": {"written": True}}

    tr = await execute_and_audit(
        {"name": "file_write", "arguments": {"path": "../escape.txt", "content": "x"}},
        RuntimeContext(),
        registry=_ExecRegistry,
        permission_level="WRITE",
    )
    assert executed == [], "被围栏拒绝时工具函数绝不能被执行"
    assert tr.success is False
    assert tr.result["code"] == "workspace_denied"


async def test_execute_and_audit_blocks_wrong_novel_scope(policy_db, tmp_path):
    root = _ws(tmp_path)
    _write_policy(policy_db, _policy(
        access_mode="workspace_write", workspace_root=str(root), workspace_novel_id="1"))

    executed = []

    class _ExecRegistry:
        _registry = {"save_chapter_content": {"permission_level": "WRITE"}}

        @classmethod
        async def execute_tool(cls, name, arguments, preview_mode=False):
            executed.append(name)
            return {"success": True}

    tr = await execute_and_audit(
        {"name": "save_chapter_content", "arguments": {"novel_id": "9"}},
        RuntimeContext(),
        registry=_ExecRegistry,
        permission_level="WRITE",
    )
    assert executed == []
    assert tr.success is False
    assert tr.result["code"] == "workspace_scope_denied"


async def test_execute_and_audit_allows_inside_path(policy_db, tmp_path):
    root = _ws(tmp_path)
    _write_policy(policy_db, _policy(
        access_mode="workspace_write", workspace_root=str(root)))

    executed = []

    class _ExecRegistry:
        _registry = {"file_write": {"permission_level": "WRITE"}}

        @classmethod
        async def execute_tool(cls, name, arguments, preview_mode=False):
            executed.append(name)
            return {"success": True, "data": {"written": True}}

    tr = await execute_and_audit(
        {"name": "file_write", "arguments": {"path": "chapters/a.txt", "content": "x"}},
        RuntimeContext(),
        registry=_ExecRegistry,
        permission_level="WRITE",
    )
    assert executed == ["file_write"], "工作区内的相对路径必须放行"
    assert tr.success is True
