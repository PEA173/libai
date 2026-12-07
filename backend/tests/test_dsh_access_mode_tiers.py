"""T-165：能力闸门按权限档判定 + 三档 profile 拆分 —— 棘轮。

背景（docs/audit/t157-disabled-audit.md §2 A/D）：旧闸门要求「原生提供方一个都不许开、
写面必须为空」，于是**权限打到最高档，内核也只会读作品**（5 个只读工具），
`ASSISTANT_ENGINE=dsh` 永远 capability_gap。用户裁定（D-23）：权限是叠加 / 改 / 不删功能，
最高档（完全权限）= 原版能做到的都要能做到。

本文件钉住的九件事（每条都写明它证明什么）：
  a full 档：原生提供方 enabled + 写面非空 ⇒ 闸门放行（不再判越界）；
  b workspace 档：写面允许、原生允许，但终端要工作区、越出工作区由围栏拒；
  c read_only 档：写面被拒，且理由是能照着做的人话；
  d 档位来源：只来自服务端策略（入口档），请求体伪造 full 抬不动档；
  e profile 收敛：部署的 lzh-brain / lzh-tools 静态段与仓库模板逐字节一致，且落盘幂等；
  f 三档拆分：档位 → profile / 闸门判定符合对照表（同一 profile 输入，三种结论）；
  g 既有 100 条围栏（test_agent_workspace_scope_fence）不被削弱；
  h 既有 40 条三档矩阵（test_agent_domain_tools_tier_registration）不被削弱；
  i ASSISTANT_ENGINE=dsh 在 full 档下不再返回 capability_gap，且跑的是「原版能力」那份 profile。
"""

from __future__ import annotations

import asyncio
import inspect
import io
import json
import re
from pathlib import Path

import pytest

from app.core import agent_access_mode, dsh_bridge, dsh_profile

REPO = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO / "dsh" / "lzh-plugin"
FACE_FILE = PLUGIN_DIR / "tool-face.json"

# 17 个原生工具提供方（与 dsh_bridge.NATIVE_TOOL_PROVIDERS 同源，这里按「最终状态」写死，
# 少一条就等于允许一条旁路；加/删必须同时改 profile 模板）。
NATIVE = dsh_bridge.NATIVE_TOOL_PROVIDERS
OUR_PLUGIN = "@lzh/lzh-plugin"


# ---------------------------------------------------------------- 夹具与工具
def _write_profile(root: Path, name: str, *, patch: str, bundles: list[str]) -> Path:
    d = root / "profiles" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "package.json").write_text(
        json.dumps({"name": name, "dsh": {"profile": {"bundles": bundles}}}), encoding="utf-8"
    )
    (d / "cordis.patch.yml").write_text(patch, encoding="utf-8")
    return d


BUNDLES = ["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless", OUR_PLUGIN]


def _patch_with(enabled: tuple[str, ...]) -> str:
    """按给定启用集生成 profile patch（其余逐条 disabled: true）。"""
    lines = ["# 测试用 profile（无注释噪音：闸门只看条目）"]
    for pid in NATIVE:
        lines.append(f"- id: {pid}")
        lines.append(f"  disabled: {'false' if pid in enabled else 'true'}")
    return "\n".join(lines) + "\n"


@pytest.fixture()
def dsh_home(tmp_path, monkeypatch):
    home = tmp_path / "dsh-home"
    home.mkdir()
    monkeypatch.setenv("DSH_HOME", str(home))
    monkeypatch.delenv("DSH_PROFILE", raising=False)
    return home


@pytest.fixture()
def face_with_write(tmp_path, monkeypatch):
    """契约里带一个在册写工具（模拟「写面已允许」的真实形态）。

    T-189：契约必须自洽 —— write_tools 与工具面里 mode=write 的条目**双向相等**，
    所以缩到一个写工具时两处同时缩。判据一行没动，改的是夹具自己（原先它声明
    write_tools=[save_chapter_content] 却仍在 tools 里留着 outline.update，
    交叉判据照出来是对的）。
    """
    face = json.loads(FACE_FILE.read_text(encoding="utf-8"))
    face["tools"] = [t for t in face["tools"] if t.get("domain") != "outline.update"]
    face["write_tools"] = ["save_chapter_content"]
    path = tmp_path / "face-write.json"
    path.write_text(json.dumps(face, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv(dsh_bridge.TOOL_FACE_FILE_ENV, str(path))
    return face


def _stub_policy(monkeypatch, per_tier: dict, workspace_root=None):
    """替换服务端策略读取：证明闸门读的是「入口档的策略行」，不是请求体。"""

    def _fake(tier_name: str):
        policy = dict(per_tier.get(tier_name, {"access_mode": "full"}))
        if workspace_root is not None:
            policy["workspace_root"] = str(workspace_root)
        return policy, True, f"测试桩：settings 表 agent_security_policy[::{tier_name}]"

    monkeypatch.setattr(dsh_bridge, "_load_policy_for_tier", _fake)


# ------------------------------------------------------------------- a
def test_a_full档放行原生提供方与写面(dsh_home, face_with_write):
    """证明：full 档下「原生提供方 enabled + 写面非空」不再被判越界 —— 这是最高档=原版的前提。"""
    _write_profile(dsh_home, "lzh-full", patch=_patch_with(set(NATIVE)), bundles=BUNDLES)

    cap = dsh_bridge._check_tool_whitelist("lzh-full", "global", access_mode="full")
    assert cap.ok is True, cap.evidence
    assert "按档位放行" in cap.evidence and "完全权限" in cap.evidence
    assert "17" not in cap.evidence.split("profile 里启用")[0]  # 说明句不是靠命令行拼出来的
    assert "本档允许" in cap.evidence and "写面 1 个" in cap.evidence

    gate = dsh_bridge._check_permission_gate("lzh-full", "global", access_mode="full")
    assert gate.ok is True, gate.evidence
    assert "T-142" in gate.evidence, "写面允许时必须如实写明确认回调还没落地"

    dom = dsh_bridge._check_domain_endpoints("lzh-full", "global", access_mode="full")
    assert dom.ok is True, dom.evidence
    assert "mcp-resources" in dom.evidence and "按档位放行" in dom.evidence


# ------------------------------------------------------------------- b
def test_b_工作区档写面允许_终端需工作区_越界由围栏拒(dsh_home, face_with_write, monkeypatch, tmp_path):
    """证明：workspace 档放开「工作区内可写」，但终端必须有工作区；越出工作区由围栏拒。"""
    root = tmp_path / "ws"
    root.mkdir()
    _write_profile(
        dsh_home, "lzh-rw", patch=_patch_with({"tool-fs", "tool-pwsh", "tool-web"}), bundles=BUNDLES
    )
    _stub_policy(monkeypatch, {"global": {"access_mode": "workspace_write"}}, workspace_root=root)

    cap = dsh_bridge._check_tool_whitelist("lzh-rw", "global", access_mode="workspace_write")
    assert cap.ok is True, cap.evidence
    assert "工作区内修改" in cap.evidence
    gate = dsh_bridge._check_permission_gate("lzh-rw", "global", access_mode="workspace_write")
    assert gate.ok is True, gate.evidence

    # 没配工作区目录 ⇒ 终端不放行（理由是人话，且指了怎么办）
    _stub_policy(monkeypatch, {"global": {"access_mode": "workspace_write"}}, workspace_root="")
    denied = dsh_bridge._check_tool_whitelist("lzh-rw", "global", access_mode="workspace_write")
    assert denied.ok is False
    assert "未设置工作区目录" in denied.evidence and "设置工作区" in denied.evidence

    # 越出工作区的路径：由 access_mode 的目录围栏逐条拒（闸门不假装自己能拦参数）
    _stub_policy(monkeypatch, {"global": {"access_mode": "workspace_write"}}, workspace_root=root)
    outside = tmp_path / "outside" / "x.txt"
    verdict = agent_access_mode.check_workspace_fences(
        "file_write",
        {"path": str(outside)},
        access_mode="workspace_write",
        workspace_root=str(root),
    )
    assert verdict is not None, "工作区外的写必须被围栏拒"
    assert verdict["code"] == agent_access_mode.CODE_WORKSPACE_DENIED
    inside = agent_access_mode.check_workspace_fences(
        "file_write",
        {"path": str(root / "a.txt")},
        access_mode="workspace_write",
        workspace_root=str(root),
    )
    assert inside is None, inside


# ------------------------------------------------------------------- c
def test_c_只读档拒写面且理由是人话(dsh_home, face_with_write, monkeypatch):
    """证明：read_only 档写面必须为空（调不动）；若调得动则拒绝且理由要能照着做（说清这一档只能看 + 怎么放开）。"""
    _write_profile(dsh_home, "lzh-ro", patch=_patch_with({"tool-fs-search"}), bundles=BUNDLES)

    # 1) 正常状态：权限层已阻断写工具 ⇒ 实测写面为空 ⇒ 通过
    normal_cap = dsh_bridge._check_tool_whitelist("lzh-ro", "global", access_mode="read_only")
    assert normal_cap.ok is True
    assert "写面为空" in normal_cap.evidence
    normal_gate = dsh_bridge._check_permission_gate("lzh-ro", "global", access_mode="read_only")
    assert normal_gate.ok is True
    assert "本档写面" in normal_gate.evidence

    # 2) 异常泄漏：探针测得写工具被权限层放行 ⇒ 明确拒绝，理由是人话
    monkeypatch.setattr(dsh_bridge, "RUNTIME_WRITE_FACE_PROBE", lambda names, **kw: (frozenset(names), ""))
    cap = dsh_bridge._check_tool_whitelist("lzh-ro", "global", access_mode="read_only")
    assert cap.ok is False
    assert "只允许查看" in cap.evidence
    assert "本档写面非空" in cap.evidence
    assert "工作区内修改" in cap.evidence, "必须告诉他怎么才能写（调到哪一档）"
    for internal in ("access_mode_denied", "capability_gap", "tool_whitelist"):
        assert internal not in cap.evidence, f"拒绝理由里不该出现内部代号：{internal}"

    gate = dsh_bridge._check_permission_gate("lzh-ro", "global", access_mode="read_only")
    assert gate.ok is False and "本档写面非空" in gate.evidence
    monkeypatch.setattr(dsh_bridge, "RUNTIME_WRITE_FACE_PROBE", None)


# ------------------------------------------------------------------- d
def test_d_档位只来自服务端策略_请求体伪造full抬不动档(dsh_home, monkeypatch):
    """证明：档位 = 入口档对应的策略行，请求体里的任何 tier/access_mode 都读不到闸门里。"""
    _write_profile(
        dsh_home,
        "lzh-esc",
        patch=_patch_with({"tool-pwsh", "tool-fs", "tool-web"}),
        bundles=BUNDLES,
    )
    _stub_policy(
        monkeypatch,
        {"global": {"access_mode": "full"}, "incubation": {"access_mode": "read_only"}},
    )

    # 请求体（伪造）——闸门根本没有接收它的入口
    forged_body = {"tier": "full", "access_mode": "full", "profile": "lzh-esc"}

    # 入口是孵化 ⇒ 按孵化那一行判：只读档 ⇒ 越出本档权限（tool-pwsh / tool-fs 不在允许集）
    incubation = dsh_bridge._check_tool_whitelist("lzh-esc", "incubation", access_mode=None)
    assert incubation.ok is False
    assert "越出本档权限" in incubation.evidence
    assert "仅可查看" in incubation.evidence

    # 同一个 profile、同一个伪造请求体，入口是全局 ⇒ 全局那行是 full ⇒ 放行
    glob = dsh_bridge._check_tool_whitelist("lzh-esc", "global", access_mode=None)
    assert glob.ok is True, glob.evidence

    # 结构证明：解析链路上没有任何读请求体的代码路径
    for fn in (
        dsh_bridge.resolve_access_mode,
        dsh_bridge._access_mode_for_gate,
        dsh_bridge._load_policy_for_tier,
    ):
        source = inspect.getsource(fn)
        for bad in ("payload", "request", "body", "arguments"):
            assert bad not in source, f"{fn.__name__} 里出现了 {bad}：档位不许来自请求"
    params = set(inspect.signature(dsh_bridge._check_tool_whitelist).parameters)
    # T-456：多了一个 resident（"这次判据按不按常驻口径"）。它是**判据口径**，不是档位
    # 来源 —— 档位来源仍只有 profile_name/tier/access_mode 三项，下面那条结构证明不变。
    assert params == {"profile_name", "tier", "access_mode", "resident"}, params
    assert forged_body["access_mode"] == "full"  # 伪造值真实存在，但没有任何代码读它


# ------------------------------------------------------------------- e
def test_e_profile收敛_静态段逐字节等于仓库模板且幂等(dsh_home, tmp_path):
    """证明：落盘只来自仓库模板（逐字节），连跑两次一个字节都不动。"""
    checked = []
    for profile_name, template in (
        ("lzh-brain", "profile-brain"),
        ("lzh-brain-rw", "profile-brain-rw"),
        ("lzh-brain-full", "profile-brain-full"),
    ):
        tpl_dir = PLUGIN_DIR / template
        tpl_patch = (tpl_dir / "cordis.patch.yml").read_bytes()
        tpl_pkg = (tpl_dir / "package.json").read_bytes()

        ok, why = dsh_profile.materialize_tier_profile(profile_name, dsh_home=dsh_home)
        assert ok, why
        deployed = dsh_home / "profiles" / profile_name
        assert (deployed / "cordis.patch.yml").read_bytes() == tpl_patch, (
            f"{profile_name} 的静态段与仓库模板 {template} 不一致（改一边就要改另一边）"
        )
        # package.json 唯一允许的差异是 __REPO__ → 真实仓库路径（与 verify-*.sh 的 sed 同口径）
        assert (deployed / "package.json").read_text(encoding="utf-8") == (
            dsh_profile.render_profile_package(tpl_pkg.decode("utf-8"))
        ), f"{profile_name} 的 package.json 除了 __REPO__ 之外还动了别的字节"
        assert (deployed / "cordis.yml").read_bytes() == (tpl_dir / "cordis.yml").read_bytes()

        # 幂等：第二次必须「已是最新」且字节不变
        sha_before = (deployed / "cordis.patch.yml").read_bytes()
        ok2, why2 = dsh_profile.materialize_tier_profile(profile_name, dsh_home=dsh_home)
        assert ok2 and "已是最新" in why2, why2
        assert (deployed / "cordis.patch.yml").read_bytes() == sha_before
        checked.append(profile_name)

    assert checked == ["lzh-brain", "lzh-brain-rw", "lzh-brain-full"]

    # 部署事实（真实 DSH_HOME）：lzh-brain / lzh-tools 的静态段必须与各自模板一致
    real_home = Path(dsh_bridge.DEFAULT_DSH_HOME)
    for profile_name, template in (("lzh-brain", "profile-brain"), ("lzh-tools", "profile-kernel")):
        patch = real_home / "profiles" / profile_name / "cordis.patch.yml"
        if not patch.is_file():
            pytest.skip(f"本机还没有部署 {patch}（先跑 sh dsh/lzh-plugin/verify-*.sh 再验这份棘轮）")
        static = dsh_profile._strip_managed_block(patch.read_bytes().decode("utf-8"))
        assert static == (PLUGIN_DIR / template / "cordis.patch.yml").read_text(encoding="utf-8"), (
            f"部署的 {profile_name} 静态段与仓库模板 {template} 不一致"
        )


# ------------------------------------------------------------------- f
def test_f_三档拆分_同一profile三种档位三种结论(dsh_home, face_with_write, monkeypatch, tmp_path):
    """证明：档位 → profile / 允许什么是**对照表**关系，不是「开没开」的布尔。"""
    root = tmp_path / "ws2"
    root.mkdir()
    _stub_policy(monkeypatch, {}, workspace_root=root)

    table = {
        "read_only": ("lzh-brain", False),
        "workspace_write": ("lzh-brain-rw", False),
        "full": ("lzh-brain-full", True),
    }
    for mode, (profile_name, expected_ok) in table.items():
        assert dsh_profile.profile_for_access_mode(mode) == profile_name
        assert dsh_bridge._profile_name(None, mode) == profile_name
        assert dsh_profile.is_tier_profile(profile_name)

    # 同一份「原版全开」的 profile 内容，三种档位三种结论
    _write_profile(dsh_home, "lzh-any", patch=_patch_with(set(NATIVE)), bundles=BUNDLES)
    verdicts = {
        mode: dsh_bridge._check_tool_whitelist("lzh-any", "global", access_mode=mode).ok
        for mode in table
    }
    assert verdicts == {"read_only": False, "workspace_write": False, "full": True}, verdicts

    ro = dsh_bridge._check_tool_whitelist("lzh-any", "global", access_mode="read_only")
    ws = dsh_bridge._check_tool_whitelist("lzh-any", "global", access_mode="workspace_write")
    assert "mcp-resources" in ws.evidence, "工作区档拒的就是 mcp-resources（其余都在允许集里）"
    assert "tool-pwsh" in ro.evidence and "tool-fs" in ro.evidence

    # 三档 profile 都受管（不受管就没有 lzh-managed 路由段 ⇒ 用户选的模型进不了内核）
    for profile_name, _ in table.values():
        assert dsh_profile.is_managed_profile(profile_name)


# ------------------------------------------------------------------- g / h
def _collect_count(path: Path) -> int:
    """该测试文件被收集到的用例数（含 parametrize 展开）。"""
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(path), "--collect-only", "-q",
         "-p", "no:cacheprovider"],
        cwd=str(REPO / "backend"),
        capture_output=True,
        # 子进程输出是 UTF-8（含中文用例名）；Windows 默认用 GBK 解会把 reader 线程打崩，
        # 于是 stdout 变成 None —— 显式指定编码，别让它变成"随机红"。
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    match = re.search(r"(\d+) tests? collected", proc.stdout)
    assert match, (proc.stdout[-1200:] + proc.stderr[-1200:])
    return int(match.group(1))


def test_g_h_既有围栏与三档矩阵不许被削弱():
    """证明：本任务没有为了「让测试变绿」去删/跳过既有棘轮。

    围栏 100 条（test_agent_workspace_scope_fence）、三档矩阵 40 条
    （test_agent_domain_tools_tier_registration）是 T-035/T-089/T-013 的既有边界。
    这里按**收集到的用例数**兜住「悄悄删用例 / 悄悄加 skip」这条路，
    真正的执行仍在验收命令里跑同两个文件（pytest -k "dsh or gate or tier or workspace"）。
    """
    fence_path = REPO / "backend" / "tests" / "test_agent_workspace_scope_fence.py"
    matrix_path = REPO / "backend" / "tests" / "test_agent_domain_tools_tier_registration.py"

    fence = _collect_count(fence_path)
    matrix = _collect_count(matrix_path)
    assert fence >= 100, f"围栏用例少了：{fence} < 100"
    assert matrix >= 40, f"三档矩阵用例少了：{matrix} < 40"

    for path in (fence_path, matrix_path):
        text = path.read_text(encoding="utf-8")
        assert "pytest.skip" not in text, f"{path.name} 里出现了 skip（= 把边界放过去了）"
        assert "pytest.mark.xfail" not in text, f"{path.name} 里出现了 xfail（= 把边界放过去了）"


# ------------------------------------------------------------------- i
def test_i_full档助手不再capability_gap且跑原版能力profile(
    dsh_home, monkeypatch, tmp_path
):
    """证明：ASSISTANT_ENGINE=dsh 在 full 档下走的是 spawn，不是 capability_gap。

    四道闸的产物都在断言里：① 放行原生提供方 ② 写面允许但如实标注确认门未落地
    ③ 联网/MCP 按档放行 ④ 凭据路由照旧。
    """
    _write_profile(dsh_home, "lzh-brain-full", patch=_patch_with(set(NATIVE)), bundles=BUNDLES)
    _stub_policy(monkeypatch, {"global": {"access_mode": "full"}}, workspace_root=tmp_path)

    # ④ 的外部依赖打桩（真实凭据/模型文件不参与本用例）
    monkeypatch.setattr(dsh_bridge, "_read_model_config", lambda: {})
    monkeypatch.setattr(
        dsh_bridge, "_model_config_path", lambda: tmp_path / "model_config.json"
    )
    (tmp_path / "model_config.json").write_text(
        json.dumps({"models": [{"id": "m1", "provider": "openai", "modelId": "m1"}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(dsh_bridge, "_pick_model", lambda cfg, **_kw: {"provider": "openai", "modelId": "m1"})
    monkeypatch.setattr(dsh_bridge, "_inject_provider_key", lambda env, **kw: (True, "测试桩：密钥已注入"))
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda name, **_kw: (True, "测试桩：路由已同步"))
    monkeypatch.setattr(
        dsh_bridge, "_profile_default_model", lambda name: ("openai", "m1", "")
    )

    async def _probe():
        return dsh_bridge.GateProbe(
            url="http://127.0.0.1:8000/api/agent/authorize",
            base_url="http://127.0.0.1:8000",
            source="测试桩",
            reached=True,
            detail="测试桩：可达",
        )

    monkeypatch.setattr(dsh_bridge, "probe_gate_url", _probe)

    captured: dict = {}

    async def _fake_run(prompt, **kwargs):
        captured.update(kwargs)
        return dsh_bridge.DshResult(True, dsh_bridge.STATUS_OK, "列好了：a.txt、b.txt")

    monkeypatch.setattr(dsh_bridge, "run_dsh_task", _fake_run)

    res = asyncio.run(dsh_bridge.run_assistant_task("列一下工作区目录", tier="global"))

    assert res.status != dsh_bridge.STATUS_CAPABILITY_GAP, res.reason
    assert res.ok is True and res.text
    assert captured["access_mode"] == "full"
    assert captured["profile"] == "lzh-brain-full", captured["profile"]
    assert captured["gate_profile"] == dsh_bridge._gate_profile_for_tier("global")
    caps = {c.key: c.ok for c in res.capabilities}
    assert caps == {
        "tool_whitelist": True,
        "permission_gate": True,
        "domain_endpoints": True,
        "credentials_routes": True,
    }, caps
