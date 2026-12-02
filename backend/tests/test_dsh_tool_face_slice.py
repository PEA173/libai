"""T-115 / T-189：内核侧工具面（我们的桥插件）与三项能力闸门的棘轮。

钉住四件事：
  ① 工具面契约 dsh/lzh-plugin/tool-face.json 与插件真实注册的工具**逐条一致**
     （改一边不改另一边 = 这里失败，避免"契约声称 7 个、实际注册 5 个"这种假绿）；
  ② 契约里的领域工具按 mode 分半核账：只读域必须在梨侧在册只读表
     （api/agent.py 的 DOMAIN_READ_TOOLS）里，写域必须在在册写表（DOMAIN_WRITE_TOOLS）
     里；契约 write_tools 与工具面 mode=write 的条目必须**双向相等**。
     依据 T-142：写面由确认门把关，允许 2 个写工具（save_chapter_content / outline.update），
     清单写死在这里 —— 放开第三个写工具、或让契约与工具面各说一套，都必须红；
  ③ 仓库里那份内核 profile 模板（dsh/lzh-plugin/profile-kernel）按档判定：
     只读档 ① ② 明确拒绝（理由是人话）、③ 通过；工作区/完全档三项全通；
     而"没挂我们的工具面 / 原生提供方开了一个 / 契约缺失 / 契约里有写工具"必须被拒；
  ④ T-142 打开写面之后**更强**的一条：read_only 档下这两个写工具必须被真门禁拒掉
     （走插件真正调用的那条链），且零副作用（执行原语一次都没进、不弹确认框）。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path

import pytest

from app.core import dsh_bridge

REPO = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO / "dsh" / "lzh-plugin"
PLUGIN_LIB = PLUGIN_DIR / "lib" / "index.js"
FACE_FILE = PLUGIN_DIR / "tool-face.json"
PROFILE_TEMPLATE = PLUGIN_DIR / "profile-kernel"

# T-142 放开的写面：清单写死是**故意的** —— 多一个就要在这里显式加，顺便被下面所有判据核一遍。
EXPECTED_WRITE_TOOLS: tuple[str, ...] = ("save_chapter_content", "outline.update")


def _plugin_registrations() -> list[tuple[str, str]]:
    """从插件源码里抽出 (内核工具名, 领域工具名)：TOOL_FACE / WRITE_FACE 字面量里成对出现。"""
    text = PLUGIN_LIB.read_text(encoding="utf-8")
    names = re.findall(r"name: '([A-Za-z0-9_]+)'", text)
    domains = re.findall(r"domainTool: '([A-Za-z0-9_.]+)'", text)
    assert len(names) == len(domains), f"TOOL_FACE 里 name/domainTool 数量不等：{names} / {domains}"
    return list(zip(names, domains))


def _face() -> dict:
    return json.loads(FACE_FILE.read_text(encoding="utf-8"))


def _write_profile(root: Path, name: str, *, patch: str, bundles: list[str]) -> Path:
    d = root / "profiles" / name
    d.mkdir(parents=True)
    (d / "package.json").write_text(
        json.dumps({"name": name, "dsh": {"profile": {"bundles": bundles}}}), encoding="utf-8"
    )
    (d / "cordis.patch.yml").write_text(patch, encoding="utf-8")
    return d


@pytest.fixture()
def dsh_home(tmp_path, monkeypatch):
    """把 DSH_HOME 指到临时目录：闸门检查只读 profile 文件，一个字节都不碰真实 home。"""
    home = tmp_path / "dsh-home"
    home.mkdir()
    monkeypatch.setenv("DSH_HOME", str(home))
    monkeypatch.delenv("DSH_PROFILE", raising=False)
    return home


def _template_patch() -> str:
    return (PROFILE_TEMPLATE / "cordis.patch.yml").read_text(encoding="utf-8")


def _template_bundles() -> list[str]:
    pkg = json.loads((PROFILE_TEMPLATE / "package.json").read_text(encoding="utf-8"))
    return pkg["dsh"]["profile"]["bundles"]


def _face_with(*, drop_tools: tuple[str, ...] = (), write_tools: list[str] | None = None,
               extra_tools: list[dict] | None = None) -> dict:
    """在真实契约上做一处改动：判据没被放宽，改的只是"这一格的输入"。"""
    face = _face()
    if drop_tools:
        face["tools"] = [
            item for item in face["tools"] if item.get("domain") not in set(drop_tools)
        ]
    if extra_tools:
        face["tools"] = face["tools"] + list(extra_tools)
    if write_tools is not None:
        face["write_tools"] = list(write_tools)
    return face


def _write_face_file(tmp_path: Path, face: dict) -> Path:
    path = tmp_path / "face.json"
    path.write_text(json.dumps(face, ensure_ascii=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------- ① 契约 ≠ 漂移
def test_工具面契约与插件真实注册逐条一致():
    face = _face()
    contract = [(item["kernel"], item["domain"]) for item in face["tools"]]
    # T-338：浏览器动作面单独成组（browser_tools.items），但同样必须与插件逐条对齐
    contract += [(item["kernel"], item["domain"])
                 for item in (face.get("browser_tools") or {}).get("items") or []]
    # P0-1：工具网关的两个元工具单独成组（gateway_tools.items），同样逐条对齐
    contract += [(item["kernel"], item["domain"])
                 for item in (face.get("gateway_tools") or {}).get("items") or []]
    assert contract == _plugin_registrations(), (
        "tool-face.json 与 lib/index.js 的 TOOL_FACE 不一致：改了一边就要改另一边"
    )


def test_p01_网关元工具契约与插件接线():
    """P0-1：目录/执行两枚外壳必须成对出现，端点、fail_closed 与插件转发都要钉死。"""
    face = _face()
    gateway = face.get("gateway_tools") or {}
    items = gateway.get("items") or []
    assert [item["kernel"] for item in items] == ["lzh_tools_search", "lzh_tools_call"]
    assert [item["domain"] for item in items] == ["lzh_tools_search", "lzh_tools_call"]
    assert all(item.get("channel") == "gateway" for item in items)
    assert gateway.get("endpoints") == {
        "catalog": "/api/agent/tools/catalog",
        "execute": "/api/agent/tools/execute",
    }
    assert (gateway.get("gate") or {}).get("fail_closed") is True, (
        "网关外壳必须是 fail-closed：内层工具的权限裁决不能因为转发而失守"
    )
    text = PLUGIN_LIB.read_text(encoding="utf-8")
    assert "const GATEWAY_FACE" in text
    assert "channel: 'gateway'" in text
    assert "callGatewayTool(domainTool, passed)" in text, (
        "插件必须走统一的 callGatewayTool 转发（不许另写一套 endpoint 逻辑）"
    )


def test_p01_网关工具不混进领域读写账():
    """网关是元工具，不是领域工具：混进 DOMAIN_READ/WRITE 的核账会让两套判定打架。"""
    face = _face()
    gateway_domains = {item["domain"] for item in (face.get("gateway_tools") or {}).get("items") or []}
    read_domains = {item["domain"] for item in face["tools"] if item.get("mode") == "read"}
    write_domains = {item["domain"] for item in face["tools"] if item.get("mode") == "write"}
    assert not gateway_domains & read_domains
    assert not gateway_domains & write_domains
    assert not gateway_domains & set(face.get("write_tools") or [])


def test_profile落盘会装上插件链接(tmp_path):
    """P0-1 验收发现的真 bug：只写 file: 依赖、不建 node_modules ⇒ 内核整块跳过工具面。

    实测（用户级 DSH_HOME=C:\\Users\\<user>\\.dsh）：内核 stderr 打
    `skipping profile bundle "@lzh/lzh-plugin": cannot resolve ...`，模型一个领域工具都看不见。
    """
    from app.core import dsh_profile

    ok, why = dsh_profile.materialize_tier_profile("lzh-brain-full", dsh_home=tmp_path)
    assert ok, why
    link = dsh_profile._plugin_link_path(tmp_path / "profiles" / "lzh-brain-full")
    assert os.path.lexists(str(link)), "profile 落盘后没有插件链接，内核会跳过整个工具面"
    assert (link / "package.json").is_file()
    assert link.resolve() == (REPO / "dsh" / "lzh-plugin").resolve()

    # 幂等：第二次落盘不重复建链接，仍返回 ok
    ok2, why2 = dsh_profile.materialize_tier_profile("lzh-brain-full", dsh_home=tmp_path)
    assert ok2, why2


def test_契约的领域工具按只读与写分半且逐个在册():
    """依据 T-142：写面已打开（2 个），判据从"write_tools 必须为空"改成
    "写死 2 个 + 逐个在册 + 与工具面 mode=write 的条目双向相等"。"""
    from app.api.agent import DOMAIN_READ_TOOLS, DOMAIN_WRITE_TOOLS

    face = _face()
    items = face.get("tools") or []

    assert [item.get("mode") for item in items if item.get("mode") not in ("read", "write")] == [], \
        "工具面条目出现了 read/write 之外的 mode"
    # T-338：浏览器动作面单独成组（channel=browser），不混进领域只读/写两张表 ——
    # 它们的执行端点与权限来源都不同（browser_action_tools 的注册表条目）。
    # 浏览器动作面不在 tools 里（dsh_bridge 的三项能力闸门把 tools 当领域只读/写面判）
    browser_items = list((face.get("browser_tools") or {}).get("items") or [])
    domain_items = items
    # P1-6：4 条自动化动作补齐后共 8 条（不动的那 4 条顺序与权限原样保留）。
    assert len(browser_items) == 8, f"浏览器动作面应为 8 个工具，实际 {len(browser_items)}"
    assert [item["domain"] for item in browser_items] == [
        "browser.open_url", "browser.read_page", "browser.list_tabs", "browser.close_tab",
        "browser.act", "browser.extract", "browser.observe", "browser.screenshot",
    ], "浏览器动作面的映射与梨侧注册表不一致"
    assert [item["mode"] for item in browser_items] == [
        "read", "read", "read", "write", "write", "read", "read", "read",
    ], (
        "浏览器动作面的读写口径必须与梨侧注册表逐条一致"
        "（close_tab 与 act 是 WRITE，其余只读）"
    )
    read_domains = [item["domain"] for item in domain_items if item.get("mode") != "write"]
    write_domains = [item["domain"] for item in domain_items if item.get("mode") == "write"]

    # P1-7 加入 lzh_rules（5 → 6）；P2-6/P2-8 加入 lzh_session_ledger 与 lzh_worktree_list（6 → 8），均为纯读无副作用。
    assert len(read_domains) == 8, f"只读面应为 8 个领域工具，实际 {len(read_domains)}：{read_domains}"
    assert "author_rules.current" in read_domains
    assert "session_ledger.query" in read_domains
    assert "worktree.list" in read_domains
    unknown_read = [d for d in read_domains if d not in DOMAIN_READ_TOOLS]
    assert not unknown_read, f"只读面里出现不在册的领域工具：{unknown_read}"

    assert tuple(write_domains) == EXPECTED_WRITE_TOOLS, (
        f"写面清单与写死的两个不一致（放开写面只允许这两个）：{write_domains}"
    )
    unknown_write = [d for d in write_domains if d not in DOMAIN_WRITE_TOOLS]
    assert not unknown_write, f"写面里出现不在册的写工具：{unknown_write}"
    assert face.get("write_tools") == write_domains, (
        "契约的 write_tools 与 tools 里 mode=write 的条目不一致（改一边就要改另一边）"
    )
    all_domains = read_domains + write_domains
    assert len(all_domains) == len(set(all_domains)), "工具面里同名领域工具重复"
    assert not set(read_domains) & set(DOMAIN_WRITE_TOOLS), (
        "同一批 domain 既在只读面又在写表里：档位判定会变成两套"
    )


def test_契约声明的门禁端点是梨侧authorize且fail_closed():
    gate = _face().get("gate") or {}
    assert gate.get("endpoint") == "/api/agent/authorize"
    assert gate.get("method", "POST").upper() == "POST"
    assert gate.get("fail_closed") is True
    assert gate.get("enforced_in") == "dsh/lzh-plugin/lib/index.js#defineTool", (
        "门禁的唯一入口必须指向那个统一的 defineTool —— 换实现就得换这一行，不能留着旧说法"
    )


def test_插件每个工具都经由统一门禁入口注册():
    """每条工具都必须在 defineTool 里（它内部先 gate 再 callTool），不许有第二条注册路径。

    T-142 把工具面拆成 TOOL_FACE（5 只读）+ WRITE_FACE（2 写）：两条都必须走同一个
    defineTool —— 写面尤其不许自己开一个注册入口（那等于绕过门禁）。
    """
    text = PLUGIN_LIB.read_text(encoding="utf-8")
    assert text.count("tools.register(") == 1, "插件里出现了 second tools.register( 入口 ⇒ 绕开门禁的风险"
    assert (
        "const face = TOOL_FACE.concat(WRITE_FACE).concat(BROWSER_FACE)" in text
        or "TOOL_FACE.concat(WRITE_FACE).concat(BROWSER_FACE)" in text
    ), (
        "工具面的拼装点变了（读 + 写 + 浏览器三个分面合成一张面）：棘轮要跟着改，别让它静默分叉"
    )
    assert "for (const tool of face) defineTool(tools, tool)" in text
    # 一次是 defineTool 的定义，一次是上面那唯一一个注册循环 —— 多一个就是第二条入口
    assert text.count("defineTool(tools, tool)") == 1, "出现了第二个注册循环入口"


def test_插件里没有shell与文件系统能力():
    text = PLUGIN_LIB.read_text(encoding="utf-8")
    for forbidden in ("child_process", "require('fs')", "from 'node:fs'", "spawn(", "execSync"):
        assert forbidden not in text, f"插件里出现了 {forbidden}：那是内核侧旁路"


# --------------------------------------------------- ② 闸门：模板按档判定
def test_内核profile模板按档判定_只读档拒写面_工作区与完全档三项全通(dsh_home):
    """T-189：模板自带的工具面里有 2 个写工具，判据从"三档全通"改成"按档判定"。

      · read_only 档：① 工具面白名单与 ② 权限档必须**明确拒绝**，理由是人话
        （"只允许查看" + "写面必须为空"）；③ 领域端点照旧通过；
      · workspace_write / full 档：三项全通（写面在册、执行前仍逐条回门禁）。
    """
    _write_profile(dsh_home, "lzh-tools", patch=_template_patch(), bundles=_template_bundles())

    read_only = dsh_bridge._check_tool_whitelist("lzh-tools", "global", access_mode="read_only")
    assert read_only.key == "tool_whitelist"
    assert read_only.ok is True, read_only.evidence
    assert "写面为空" in read_only.evidence
    gate_ro = dsh_bridge._check_permission_gate("lzh-tools", "global", access_mode="read_only")
    assert gate_ro.ok is True and "本档写面" in gate_ro.evidence, gate_ro.evidence
    endpoints_ro = dsh_bridge._check_domain_endpoints("lzh-tools", "global", access_mode="read_only")
    assert endpoints_ro.ok is True, endpoints_ro.evidence

    for mode in ("workspace_write", "full"):
        for check, key in (
            (dsh_bridge._check_tool_whitelist, "tool_whitelist"),
            (dsh_bridge._check_permission_gate, "permission_gate"),
            (dsh_bridge._check_domain_endpoints, "domain_endpoints"),
        ):
            cap = check("lzh-tools", "global", access_mode=mode)
            assert cap.key == key
            assert cap.ok is True, f"{mode}: {cap.evidence}"
            assert cap.evidence.strip()


def test_模板里关掉的原生提供方一个不少():
    """模板必须把 DSH 原生工具面关干净：少关一个就是旁路。"""
    patch = _template_patch()
    entries = dsh_bridge._parse_patch_entries(patch)
    providers = [e for e in entries if str(e.get("id") or "").startswith("tool-")
                 or str(e.get("id") or "") in ("plan-mode", "mcp-resources")]
    enabled_ids = [e["id"] for e in providers
                   if str(e.get("disabled") or "").strip().lower() not in ("true", "yes", "1")]
    assert not enabled_ids, f"模板里还有没关的工具提供方：{enabled_ids}"
    for must in ("tool-bash", "tool-pwsh", "tool-fs", "tool-web", "tool-subagent", "mcp-resources"):
        assert must in {e["id"] for e in providers}, f"模板没有关掉 {must}（旁路）"


def test_没挂我们的工具面时闸门如实拒绝(dsh_home):
    _write_profile(dsh_home, "lzh-zero", patch=_template_patch(),
                   bundles=["@deepseek-ai/dsh-base", "@deepseek-ai/dsh-headless"])
    cap = dsh_bridge._check_tool_whitelist("lzh-zero", "global")
    assert cap.ok is False
    assert "工具面提供方没挂上" in cap.evidence


def test_原生工具提供方按档判定_只读档拒_完全档放行(dsh_home):
    """同一个 profile（多开一个 tool-bash），判定**随档位变**，不随「开了没有」变。

    证明的是：闸门问的是「这一档允许什么」——
      · read_only 档：tool-bash 不在允许集 ⇒ 越出本档权限（旧语义的等价结论，保留）；
      · full 档：tool-bash 在允许集 ⇒ 放行（T-165 的核心：最高档 = 原版能力）。
    """
    patch = _template_patch() + "\n- id: tool-bash\n  disabled: false\n"
    _write_profile(dsh_home, "lzh-leak", patch=patch, bundles=_template_bundles())
    read_only = dsh_bridge._check_tool_whitelist("lzh-leak", "global", access_mode="read_only")
    assert read_only.ok is False
    assert "越出本档权限" in read_only.evidence
    assert "tool-bash" in read_only.evidence
    full = dsh_bridge._check_tool_whitelist("lzh-leak", "global", access_mode="full")
    assert full.ok is True, full.evidence
    assert "按档位放行" in full.evidence


def test_契约缺失时闸门拒绝(dsh_home, monkeypatch, tmp_path):
    _write_profile(dsh_home, "lzh-tools", patch=_template_patch(), bundles=_template_bundles())
    monkeypatch.setenv(dsh_bridge.TOOL_FACE_FILE_ENV, str(tmp_path / "nope.json"))
    cap = dsh_bridge._check_tool_whitelist("lzh-tools", "global")
    assert cap.ok is False
    assert "工具面契约" in cap.evidence


def test_写面按档判定_只读档拒_工作区与完全档允许(dsh_home, monkeypatch, tmp_path):
    """写面不是「永远不许开」，而是「这一档不许写」。

    T-189：契约必须自洽（write_tools == 工具面 mode=write 的条目），所以把写面缩到
    一个写工具时**两处同时改** —— 形状与真实契约一致，只是少一个条目。
    """
    _write_profile(dsh_home, "lzh-tools", patch=_template_patch(), bundles=_template_bundles())
    face = _face_with(drop_tools=("outline.update",), write_tools=["save_chapter_content"])
    monkeypatch.setenv(
        dsh_bridge.TOOL_FACE_FILE_ENV, str(_write_face_file(tmp_path, face))
    )

    read_only = dsh_bridge._check_tool_whitelist("lzh-tools", "global", access_mode="read_only")
    assert read_only.ok is True
    assert "写面为空" in read_only.evidence
    gate = dsh_bridge._check_permission_gate("lzh-tools", "global", access_mode="read_only")
    assert gate.ok is True and "本档写面" in gate.evidence

    for mode in ("workspace_write", "full"):
        cap = dsh_bridge._check_tool_whitelist("lzh-tools", "global", access_mode=mode)
        assert cap.ok is True, cap.evidence
        assert "本档允许" in cap.evidence
        gate = dsh_bridge._check_permission_gate("lzh-tools", "global", access_mode=mode)
        assert gate.ok is True, gate.evidence
        assert "T-142" in gate.evidence


# ---------------------------- ③ 写面在册：那段曾经是死代码，现在必须真的生效
def test_写面在册分支真的生效_契约写工具不在梨侧写表就拒绝(dsh_home, monkeypatch, tmp_path):
    """T-189：旧代码把工具面所有 domain 拿去比只读表，于是"写面在册"那段永远走不到。

    现在它必须能被走到：把契约里的一个写工具从梨侧在册写表里拿掉 ⇒ 拒。
    """
    _write_profile(dsh_home, "lzh-tools", patch=_template_patch(), bundles=_template_bundles())
    from app.core import assistant_tool_loop

    monkeypatch.setattr(
        assistant_tool_loop,
        "ASSISTANT_WRITE_TOOL_NAMES",
        tuple(n for n in assistant_tool_loop.ASSISTANT_WRITE_TOOL_NAMES if n != "outline.update"),
    )
    cap = dsh_bridge._check_tool_whitelist("lzh-tools", "global", access_mode="full")
    assert cap.ok is False, cap.evidence
    assert "不在册的写工具" in cap.evidence and "outline.update" in cap.evidence, cap.evidence


def test_反向_契约write_tools多出一个工具面没声明的名字就拒绝(dsh_home, monkeypatch, tmp_path):
    """反向①：契约写了、工具面没声明 ⇒ 红（否则"面上有几个写工具"两处各说一套）。"""
    _write_profile(dsh_home, "lzh-tools", patch=_template_patch(), bundles=_template_bundles())
    face = _face_with(write_tools=_face()["write_tools"] + ["novel.delete"])
    monkeypatch.setenv(
        dsh_bridge.TOOL_FACE_FILE_ENV, str(_write_face_file(tmp_path, face))
    )
    cap = dsh_bridge._check_tool_whitelist("lzh-tools", "global", access_mode="full")
    assert cap.ok is False, cap.evidence
    assert "不一致" in cap.evidence and "novel.delete" in cap.evidence, cap.evidence


def test_反向_工具面多出一个契约没声明的写域就拒绝(dsh_home, monkeypatch, tmp_path):
    """反向②：工具面 mode=write 里有、write_tools 没写 ⇒ 红（反方向同样不许漂移）。"""
    _write_profile(dsh_home, "lzh-tools", patch=_template_patch(), bundles=_template_bundles())
    face = _face_with(write_tools=["save_chapter_content"])
    monkeypatch.setenv(
        dsh_bridge.TOOL_FACE_FILE_ENV, str(_write_face_file(tmp_path, face))
    )
    cap = dsh_bridge._check_tool_whitelist("lzh-tools", "global", access_mode="full")
    assert cap.ok is False, cap.evidence
    assert "不一致" in cap.evidence and "outline.update" in cap.evidence, cap.evidence


def test_反向_纯读域被塞进梨侧写表就拒绝(dsh_home, monkeypatch, tmp_path):
    """反向③：一个只读域同时出现在 DOMAIN_WRITE_TOOLS（桩改登记表）⇒ 红。

    证明"读域查读表、写域查写表"这套拆分真的生效 —— 不拆的话这种串表永远发现不了。
    """
    from app.api import agent as agent_api

    _write_profile(dsh_home, "lzh-tools", patch=_template_patch(), bundles=_template_bundles())
    monkeypatch.setitem(agent_api.DOMAIN_WRITE_TOOLS, "novels.list", {"description": "桩：串表"})
    cap = dsh_bridge._check_tool_whitelist("lzh-tools", "global", access_mode="full")
    assert cap.ok is False, cap.evidence
    assert "两套判定打架" in cap.evidence and "novels.list" in cap.evidence, cap.evidence


def test_反向_工具面只读区里冒出不在册领域工具就拒绝(dsh_home, monkeypatch, tmp_path):
    _write_profile(dsh_home, "lzh-tools", patch=_template_patch(), bundles=_template_bundles())
    face = _face()
    face["tools"][0]["domain"] = "novels.drop_table"
    monkeypatch.setenv(
        dsh_bridge.TOOL_FACE_FILE_ENV, str(_write_face_file(tmp_path, face))
    )
    cap = dsh_bridge._check_tool_whitelist("lzh-tools", "global")
    assert cap.ok is False and "不在册" in cap.evidence


# -------------------------------- ④ T-142 之后更强的一条：只读档下写工具必须被真门禁拒
WRITE_CALL_ARGS: dict[str, dict] = {
    "save_chapter_content": {
        "novel_id": "t189-novel", "chapter_id": "t189-ch",
        "content": "只读档不该写进去的正文。",
    },
    "outline.update": {"outline_id": "t189-outline", "content": "只读档不该改的大纲。"},
}


@pytest.fixture(scope="module")
def write_gate_ready():
    """真库 + 真注册表：没有这一层，"被拒"可能只是"工具压根没注册进注册表"。"""
    from app.core.database import init_db
    from app.core.tool_audit import ToolAuditLog

    asyncio.run(init_db())
    asyncio.run(ToolAuditLog.ensure_table())

    from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools

    initialize_v10_tools()
    from app.core.creative_crud_tools import initialize_creative_crud_tools

    initialize_creative_crud_tools()
    names = {m["name"] for m in AgentToolRegistry.get_all_tools_metadata()}
    assert "save_chapter_content" in names, "写工具没注册进注册表，这一格的'被拒'不成立"
    yield


def test_只读档两个写工具都被真实门禁拒绝且零副作用(write_gate_ready, monkeypatch):
    """面的存在 ≠ 这一档能用：判断走插件真正调用的那条链（不桩门禁）。

      · allowed=false，理由是人话（不回显 read_only / access_mode 这类内部代号，T-180）；
      · 不弹确认框、不签发凭据（"要不要确认"不许变成绕过档位的路）；
      · 零副作用：执行原语一次都没进（哨兵）、没有一个写动作落库。
    """
    from app.api import agent as agent_api
    from app.core import agent_runtime as ar

    face = _face()
    assert set(face["write_tools"]) <= set(WRITE_CALL_ARGS), (
        f"契约里出现了没有覆盖用例的写工具：{set(face['write_tools']) - set(WRITE_CALL_ARGS)}"
    )
    hits = {"n": 0}

    async def _never(*_a, **_kw):
        hits["n"] += 1
        raise AssertionError("只读档被拒绝的写操作竟然走到了执行原语")

    monkeypatch.setattr(ar, "execute_and_audit", _never)

    async def _run() -> dict:
        original = ar._load_runtime_policy

        def _read_only_policy(tier):
            policy, loaded = original(tier)
            policy = dict(policy)
            policy["access_mode"] = "read_only"
            policy["mutation_gate_mode"] = "read_only"
            return policy, loaded

        ar._load_runtime_policy = _read_only_policy
        try:
            out: dict[str, dict] = {}
            for domain in face["write_tools"]:
                resp = await agent_api.authorize_tool_call({
                    "tool": domain,
                    "profile": "lzh-assistant",
                    "session_id": "s-t189-readonly",
                    "await_approval": True,
                    "arguments": WRITE_CALL_ARGS[domain],
                })
                out[domain] = json.loads(resp.body.decode("utf-8"))
            return out
        finally:
            ar._load_runtime_policy = original

    results = asyncio.run(_run())
    assert set(results) == set(EXPECTED_WRITE_TOOLS), results.keys()
    for domain, body in results.items():
        data = body.get("data") or {}
        assert body["allowed"] is False, (domain, body)
        assert "approval" not in data and "approval_token" not in data, (domain, data)
        assert body["message"] and body["message"] == agent_api.DENY_BLOCKED_MESSAGE, body["message"]
        for code in ("read_only", "access_mode", "tier_denied", "write_needs_approval",
                     "/api/", "Traceback"):
            assert code not in body["message"], (domain, body["message"])
    assert hits["n"] == 0, "被拒绝的写操作走到了执行原语"


# --------------------------------------------------------- ③ 档位 → 门禁身份
def test_档位到门禁身份的映射来自唯一真源():
    from app.api.agent import PROFILE_TIERS

    assert dsh_bridge._gate_profile_for_tier("global") == "lzh-assistant"
    assert dsh_bridge._gate_profile_for_tier("incubation") == "lzh-incubate"
    assert dsh_bridge._gate_profile_for_tier("creative") == "lzh-creative"
    for tier_name, profile in (
        ("global", "lzh-assistant"),
        ("incubation", "lzh-incubate"),
        ("creative", "lzh-creative"),
    ):
        assert PROFILE_TIERS[profile] == tier_name


def test_不认识的档位不编造门禁身份():
    assert dsh_bridge._gate_profile_for_tier("nope") == ""
    assert dsh_bridge._gate_profile_for_tier(None) == "lzh-assistant"


def test_build_env按档位注入门禁身份(dsh_home, monkeypatch):
    # **_kw：T-129 起路由同步多带一个「这次试的候选」（回退链），桩要收得下这个参数
    monkeypatch.setattr(dsh_bridge, "_sync_profile_routes", lambda name, **_kw: (True, "测试桩：路由已同步"))
    monkeypatch.setattr(dsh_bridge, "_inject_provider_key", lambda env, **kw: (True, "测试桩：密钥已注入"))
    monkeypatch.setenv("LZH_PROFILE", "偷渡来的身份")

    env, why = dsh_bridge._build_env(None, "lzh-incubate")
    assert env is not None, why
    assert env["LZH_PROFILE"] == "lzh-incubate"

    # 没给档位就用默认身份；父进程 env 里的旧值不许替内核选档位
    env, why = dsh_bridge._build_env(None, None)
    assert env is not None, why
    assert env["LZH_PROFILE"] == dsh_bridge.GATE_DEFAULT_PROFILE == "lzh-assistant"


def test_run_dsh_task把门禁身份传进子进程环境(monkeypatch):
    captured = {}

    def _fake_build_env(profile=None, gate_profile=None, **_kw):
        captured["profile"] = profile
        captured["gate_profile"] = gate_profile
        return None, "测试桩：不真起进程"

    monkeypatch.setattr(dsh_bridge, "dsh_available", lambda *a, **k: (True, "测试桩"))
    monkeypatch.setattr(dsh_bridge, "_prepare_tier_profile", lambda *a, **k: (True, "测试桩"))
    monkeypatch.setattr(dsh_bridge, "_build_env", _fake_build_env)
    result = asyncio.run(dsh_bridge.run_dsh_task("你好", profile="lzh-tools", gate_profile="lzh-incubate"))
    assert result.ok is False
    assert captured["gate_profile"] == "lzh-incubate"
    assert captured["profile"] == "lzh-tools"
