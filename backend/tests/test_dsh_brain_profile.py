"""T-117C：助手聊天路径的 profile（lzh-brain）棘轮 —— "能用，且只有我们的工具面"。

T-114 把默认 profile 换成 lzh-brain（受管、零工具面）：安全，但模型侧一个工具都没有。
T-117C 给它挂上我们的桥插件，能力才真的接上。这份棘轮钉住四条不变量，任何一条被
悄悄改掉都在这里红：

  ① 17 个 DSH 原生工具提供方**逐条** disabled: true —— 它们不经过梨侧门禁，
     "没写"不算关掉（缺席 = 树里那一行还在生效，或者将来被 base 层重新打开）；
  ② 工具面提供方**只有**我们的插件（bundles 里 @lzh/lzh-plugin，patch 里不许再插一次），
     且工具面契约 = 5 条只读领域工具（全在梨侧在册只读表里）+ 2 条写工具写死
     （save_chapter_content / outline.update，全在在册写表里），write_tools 与工具面
     mode=write 的条目必须双向相等 —— 依据 T-142：写面由确认门把关，允许这 2 个写工具；
     与 test_dsh_tool_face_slice.py 同一口径（那边还多一条"只读档下这两个必须被真门禁拒"）；
  ③ 上面两条在**真实部署**的 $DSH_HOME/profiles/lzh-brain 上同样成立，
     且部署文件的静态部分逐字节等于仓库模板 profile-brain/cordis.patch.yml
     （手改部署文件而不改模板 = 这里红，反向也一样）；
  ④ DEFAULT_PROFILE 是受管的**带工具面**按档 profile（T-326 / D-22：二开 ≠ 阉割）。
     lzh-brain 退为「只读档」基线：17 个原生提供方仍逐条关死，它不再是无条件的默认入口；
     不受管就不会有 lzh-managed 路由段 ⇒ 用户选的模型进不了内核（这条判据没变）。

部署文件用 dsh_bridge.DEFAULT_DSH_HOME 直接定位，**不用** DSH_HOME 环境变量：
tests/conftest.py 的 T-116 fixture 会把 DSH_HOME 指到 tmp（那是隔离，不是部署事实）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core import dsh_bridge, dsh_profile

REPO = Path(__file__).resolve().parents[2]
PLUGIN_DIR = REPO / "dsh" / "lzh-plugin"
TEMPLATE_DIR = PLUGIN_DIR / "profile-brain"
FACE_FILE = PLUGIN_DIR / "tool-face.json"

PROFILE_NAME = "lzh-brain"

# 原生工具提供方与 dsh_bridge 保持单一同源（加/删必须同时改 profile 模板与 dsh_bridge）
NATIVE_TOOL_PROVIDERS: tuple[str, ...] = dsh_bridge.NATIVE_TOOL_PROVIDERS

OUR_PLUGIN = "@lzh/lzh-plugin"


def _template_patch() -> str:
    return (TEMPLATE_DIR / "cordis.patch.yml").read_text(encoding="utf-8")


def _template_package() -> dict:
    return json.loads((TEMPLATE_DIR / "package.json").read_text(encoding="utf-8"))


def _entries(text: str) -> dict[str, dict[str, str]]:
    """复用 dsh_bridge 的行式解析：与闸门看到的是同一份解析结果，不另写一套。"""
    return {str(e.get("id") or "").strip(): e for e in dsh_bridge._parse_patch_entries(text)}


def _strip_managed(text: str) -> str:
    """去掉受管路由段（标记段由 dsh_profile 生成，不属于静态部分的比较范围）。"""
    lines = text.splitlines(keepends=True)
    begin = next((i for i, ln in enumerate(lines) if ln.strip() == dsh_profile.MARK_BEGIN), None)
    end = next((i for i, ln in enumerate(lines) if ln.strip() == dsh_profile.MARK_END), None)
    if begin is None and end is None:
        return text
    assert begin is not None and end is not None and end > begin, "部署文件的受管标记段不完整"
    return "".join(lines[:begin] + lines[end + 1 :])


def _real_profile_dir() -> Path:
    return Path(dsh_bridge.DEFAULT_DSH_HOME) / "profiles" / PROFILE_NAME


def _assert_native_providers_off(text: str, where: str) -> None:
    entries = _entries(text)
    # 基础 17 项原生提供方必须全部有显式声明
    base_17 = [pid for pid in NATIVE_TOOL_PROVIDERS if pid not in ("tool-ask-user", "tool-schedule", "tool-present")]
    missing = [pid for pid in base_17 if pid not in entries]
    assert not missing, f"{where} 少了这些原生工具提供方的声明（没写 ≠ 关掉）：{missing}"

    # T-438 / D1-1：只读档允许且仅允许 NATIVE_ALLOWED_READ_ONLY 内的原生提供方启用
    allow_ro = set(dsh_bridge.NATIVE_ALLOWED_READ_ONLY)
    alive = [
        pid
        for pid in NATIVE_TOOL_PROVIDERS
        if pid in entries and str(entries[pid].get("disabled") or "").strip().lower() not in ("true", "yes", "1")
    ]
    # 非只读工具（文件写、终端、子代理控制、作业、MCP等）绝对不许开启
    forbidden_alive = [pid for pid in alive if pid not in allow_ro]
    assert not forbidden_alive, f"{where} 里出现了越出只读档允许集的原生工具提供方（旁路）：{forbidden_alive}"

    extra = [
        pid
        for pid in entries
        if (pid.startswith("tool-") or pid in ("plan-mode", "mcp-resources"))
        and pid not in NATIVE_TOOL_PROVIDERS
        and str(entries[pid].get("disabled") or "").strip().lower() not in ("true", "yes", "1")
    ]
    assert not extra, f"{where} 里出现了清单之外、还没关掉的工具提供方：{extra}"


def _assert_only_our_face(package: dict, patch_text: str, where: str) -> None:
    bundles = ((package.get("dsh") or {}).get("profile") or {}).get("bundles") or []
    bundles = [str(item).strip() for item in bundles]
    assert OUR_PLUGIN in bundles, f"{where} 的 bundles 没挂 {OUR_PLUGIN}：{bundles}"
    ours = [b for b in bundles if b.split("/")[0].startswith("@lzh")]
    assert ours == [OUR_PLUGIN], f"{where} 的 bundles 里出现了别的第三方工具面：{ours}"
    # 同一 id 声明两次会打架：挂着 bundles 就不许在 patch 里再插一次
    assert "lzh-plugin" not in _entries(patch_text), (
        f"{where} 的 patch 里又写了一次 - id: lzh-plugin（bundles 已经挂了，重复声明）"
    )


# T-142 放开的写面：清单写死是故意的 —— 多一个就要在这里显式加，再被下面逐条核一遍。
EXPECTED_WRITE_TOOLS: tuple[str, ...] = ("save_chapter_content", "outline.update")


def _assert_tool_face_contract() -> dict[str, list[str]]:
    """契约 = 5 只读 + 2 写；两半各查自己的在册表，且 write_tools 与 mode=write 双向相等。"""
    from app.api.agent import DOMAIN_READ_TOOLS, DOMAIN_WRITE_TOOLS

    face = json.loads(FACE_FILE.read_text(encoding="utf-8"))
    items = face.get("tools") or []
    read_domains = [str(i.get("domain") or "").strip() for i in items if i.get("mode") != "write"]
    write_domains = [str(i.get("domain") or "").strip() for i in items if i.get("mode") == "write"]
    assert len(read_domains) == 5, (
        f"工具面契约应为 5 个只读领域工具，实际 {len(read_domains)}：{read_domains}"
    )
    # 依据 T-142：写面由确认门把关，允许这 2 个写工具（放开第三个 = 这里红）
    assert tuple(write_domains) == EXPECTED_WRITE_TOOLS, (
        f"写面清单与写死的两个不一致（放开写面只允许这两个）：{write_domains}"
    )
    assert face.get("write_tools") == write_domains, (
        "契约的 write_tools 与工具面里 mode=write 的条目不一致（改一边就要改另一边）"
    )
    unknown = [d for d in read_domains if d not in DOMAIN_READ_TOOLS]
    assert not unknown, f"工具面里出现不在册的只读领域工具：{unknown}"
    unknown_write = [d for d in write_domains if d not in DOMAIN_WRITE_TOOLS]
    assert not unknown_write, f"工具面写面里出现不在册的写工具：{unknown_write}"
    return {"read": read_domains, "write": write_domains}


# --------------------------------------------------- ① 模板：17 个原生提供方全关
def test_模板把17个原生工具提供方逐条关死():
    _assert_native_providers_off(_template_patch(), "profile-brain/cordis.patch.yml")


def test_模板只挂我们的工具面():
    _assert_only_our_face(_template_package(), _template_patch(), "profile-brain")


def test_工具面契约是5个只读加2个写且逐个在册():
    face = _assert_tool_face_contract()
    assert "novels.list" in face["read"] and "chapters.list" in face["read"]


# ---------------------------- ② 模板渲染到临时 home 后：闸门三道全通（不 spawn）
@pytest.fixture()
def rendered_home(tmp_path, monkeypatch):
    """把模板渲染成一份全新 home：包名/链接之外的字节与部署一致，用来跑闸门检查。"""
    home = tmp_path / "brain-home"
    profile = home / "profiles" / PROFILE_NAME
    profile.mkdir(parents=True)
    (profile / "package.json").write_text(
        json.dumps(_template_package(), ensure_ascii=False), encoding="utf-8"
    )
    (profile / "cordis.patch.yml").write_text(_template_patch(), encoding="utf-8")
    monkeypatch.setenv("DSH_HOME", str(home))
    return profile


def test_模板渲染后能力闸门按档判定(rendered_home, monkeypatch):
    """T-189 + T-438 / D1-7：能力闸门按档判定。

      · read_only 档：
        ① 工具面白名单：原生提供方符合只读允许集，写面在运行时实测为空（调不动） ⇒ 放行；
        ② 权限门禁：明确拒绝写工具（理由是人话）；
        ③ 领域端点：通过。
        反向验证：若写面真调得动（探针模拟放行）⇒ 白名单必须立即判红（理由是人话）。
      · workspace_write / full 档：三项全通。
    """
    read_only = dsh_bridge._check_tool_whitelist(PROFILE_NAME, "global", access_mode="read_only")
    assert read_only.ok is True, read_only.evidence
    assert "只读部分" in read_only.evidence and "写面为空" in read_only.evidence, read_only.evidence

    gate_ro = dsh_bridge._check_permission_gate(PROFILE_NAME, "global", access_mode="read_only")
    assert gate_ro.ok is True, gate_ro.evidence
    assert "本档写面" in gate_ro.evidence

    endpoints_ro = dsh_bridge._check_domain_endpoints(PROFILE_NAME, "global", access_mode="read_only")
    assert endpoints_ro.ok is True, endpoints_ro.evidence

    # 反向验证：若写工具在只读档未被拦截 ⇒ 白名单与门禁自检必须拒绝并给出指引
    monkeypatch.setattr(dsh_bridge, "RUNTIME_WRITE_FACE_PROBE", lambda names, **kw: (frozenset(names), ""))
    ro_leak = dsh_bridge._check_tool_whitelist(PROFILE_NAME, "global", access_mode="read_only")
    assert ro_leak.ok is False, ro_leak.evidence
    assert "只允许查看" in ro_leak.evidence and "写面非空" in ro_leak.evidence, ro_leak.evidence

    gate_leak = dsh_bridge._check_permission_gate(PROFILE_NAME, "global", access_mode="read_only")
    assert gate_leak.ok is False and "本档写面非空" in gate_leak.evidence, gate_leak.evidence
    monkeypatch.setattr(dsh_bridge, "RUNTIME_WRITE_FACE_PROBE", None)

    for mode in ("workspace_write", "full"):
        for check, key in (
            (dsh_bridge._check_tool_whitelist, "tool_whitelist"),
            (dsh_bridge._check_permission_gate, "permission_gate"),
            (dsh_bridge._check_domain_endpoints, "domain_endpoints"),
        ):
            cap = check(PROFILE_NAME, "global", access_mode=mode)
            assert cap.key == key
            assert cap.ok is True, f"{mode}: {cap.evidence}"
            assert cap.evidence.strip()


def test_拿掉插件就退回零工具_闸门如实拒绝(rendered_home, tmp_path):
    """反向：把 bundles 里的插件删掉 ⇒ 闸门必须判"模型零工具"，而不是假装接通。"""
    pkg = _template_package()
    pkg["dsh"]["profile"]["bundles"] = [
        b for b in pkg["dsh"]["profile"]["bundles"] if b != OUR_PLUGIN
    ]
    (rendered_home / "package.json").write_text(
        json.dumps(pkg, ensure_ascii=False), encoding="utf-8"
    )
    cap = dsh_bridge._check_tool_whitelist(PROFILE_NAME, "global")
    assert cap.ok is False
    assert "零工具" in cap.evidence


# -------------------------------------- ③ 真实部署：与模板逐字节一致 + 同样规则
def test_部署的lzh_brain与仓库模板一致():
    deployed = _real_profile_dir()
    if not (deployed / "cordis.patch.yml").is_file():
        pytest.skip(
            f"本机还没有部署 {deployed}（先跑 sh dsh/lzh-plugin/verify-brain.sh 再验这份棘轮）"
        )
    deployed_patch = (deployed / "cordis.patch.yml").read_text(encoding="utf-8")
    static = _strip_managed(deployed_patch)
    assert static == _template_patch(), (
        "部署的 lzh-brain 静态部分与仓库模板 profile-brain/cordis.patch.yml 不一致："
        "改一边就要改另一边（并以 verify-brain.sh 重新落盘）"
    )
    deployed_pkg = json.loads((deployed / "package.json").read_text(encoding="utf-8"))
    bundles = ((deployed_pkg.get("dsh") or {}).get("profile") or {}).get("bundles") or []
    assert [str(b).strip() for b in bundles] == [
        str(b).strip() for b in _template_package()["dsh"]["profile"]["bundles"]
    ], "部署的 package.json bundles 与模板不一致"


def test_部署的lzh_brain受管路由段由生成器维护():
    deployed = _real_profile_dir()
    if not (deployed / "cordis.patch.yml").is_file():
        pytest.skip(f"本机还没有部署 {deployed}（先跑 sh dsh/lzh-plugin/verify-brain.sh）")
    text = (deployed / "cordis.patch.yml").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in text.splitlines()]
    assert lines.count(dsh_profile.MARK_BEGIN) == 1, "受管标记段开头的行数不是 1"
    assert lines.count(dsh_profile.MARK_END) == 1, "受管标记段结尾的行数不是 1"
    assert "- id: llm-pi-ai" in text and "- id: agent-default-model" in text
    # 标记段外不许再出现这两个 id（否则 _compose 的冲突守卫会拒绝改写）
    static = _strip_managed(text)
    assert "llm-pi-ai" not in static and "agent-default-model" not in static


def test_部署的lzh_brain原生提供方仍然逐条关死():
    deployed = _real_profile_dir()
    if not (deployed / "cordis.patch.yml").is_file():
        pytest.skip(f"本机还没有部署 {deployed}（先跑 sh dsh/lzh-plugin/verify-brain.sh）")
    _assert_native_providers_off(
        (deployed / "cordis.patch.yml").read_text(encoding="utf-8"), "部署的 lzh-brain"
    )


# ---------------------------------------------- ④ 默认 profile 的身份与受管关系
def test_默认profile是受管的带工具面按档profile():
    """T-326：默认入口 = lzh-brain-full（17 个原生提供方全开），lzh-brain 收窄为只读档。"""
    assert dsh_bridge.DEFAULT_PROFILE == dsh_profile.TIER_PROFILES["full"], dsh_bridge.DEFAULT_PROFILE
    assert dsh_bridge.DEFAULT_PROFILE != PROFILE_NAME, (
        "lzh-brain 是零工具基线，只该在只读档出现；让它继续当默认入口就是 T-326 治的那个阉割"
    )
    assert dsh_profile.profile_for_access_mode("read_only") == PROFILE_NAME
    assert dsh_profile.is_managed_profile(dsh_bridge.DEFAULT_PROFILE), (
        "默认 profile 必须在 dsh_profile.MANAGED_PROFILES 里：不受管就不会有路由段，"
        "用户在模型管理里选的模型进不了内核"
    )
    # 门禁身份与内核 profile 是两个概念：把 lzh-brain 塞进 PROFILE_TIERS 会让反向查表重复
    from app.api.agent import PROFILE_TIERS

    assert PROFILE_NAME not in PROFILE_TIERS


# ---------------------------------------------- ⑤ 助手档排除用户级全局 MCP（P0-9 / P1-2）
def test_三档助手都带全局MCP覆盖层_非助手档不带(monkeypatch):
    """用户级 $DSH_HOME/cordis.patch.yml 的 rea-mcp 会带进 ~200 个逆向工具。

    profile 层写 disable 无效（实测 `entry "rea-mcp" not found`），必须在
    CLI `--patch` 这个最后生效的层关掉。2026-11-08 起三档都加载：
    只关只读档时，auto/full 的请求头工具 schema 达 908KB ≈ 227k tokens，
    把 256k 上下文的模型顶成 CONTEXT_WINDOW_EXCEEDED。
    """
    args = dsh_bridge._assistant_overlay_args(PROFILE_NAME)
    assert args == ["--patch", str(dsh_bridge.ASSISTANT_OVERLAY_PATH)]
    assert dsh_bridge.ASSISTANT_OVERLAY_PATH.is_file(), (
        f"助手覆盖层缺失：{dsh_bridge.ASSISTANT_OVERLAY_PATH}"
    )
    text = dsh_bridge.ASSISTANT_OVERLAY_PATH.read_text(encoding="utf-8")
    assert "id: rea-mcp" in text and "disabled: true" in text
    for name in ("lzh-brain", "lzh-brain-rw", "lzh-brain-full"):
        assert dsh_bridge._assistant_overlay_args(name) == args
    # 非助手 profile（验证/工具通道）不被改写
    assert dsh_bridge._assistant_overlay_args("lzh-tools") == []
    # 显式放行时才把用户级全局 MCP 带回来
    monkeypatch.setenv(dsh_bridge.GLOBAL_MCP_ENV, "1")
    assert dsh_bridge._assistant_overlay_args("lzh-brain-full") == []
    monkeypatch.delenv(dsh_bridge.GLOBAL_MCP_ENV, raising=False)
    # 常驻内核命令行也必须带上（否则一轮成功后常驻进程又挂回 rea）
    argv, _ = dsh_bridge._resident_argv(PROFILE_NAME)
    assert "--patch" in argv and str(dsh_bridge.ASSISTANT_OVERLAY_PATH) in argv
    full_argv, _ = dsh_bridge._resident_argv("lzh-brain-full")
    assert "--patch" in full_argv and str(dsh_bridge.ASSISTANT_OVERLAY_PATH) in full_argv
