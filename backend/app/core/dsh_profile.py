"""T-111R：把「我们自己的模型管理」翻译成内核真的会读的 profile 路由。

内核（DSH）只认自己在 profile 里声明的 provider 路由：llm-pi-ai.providers.<route>
＋ agent-default-model。我们的模型管理（backend/config/model_config.json）对它
一无所知 —— 用户选 nvidia / custom / ollama 时，T-092 的凭据注入是成功的，
内核里却仍然只有 agnes 一条路由，等于「注入了没人读」。本模块就是那层翻译。

三条约束（改之前先读）：
1. **同源**：apiKeyEnv 一律向 dsh_bridge 要（api_key_env_for → 注入侧同一张表／
   同一个函数 _key_env_for），绝不在这里另抄一份 provider→变量名 的表。
2. **只改自己那一段**：# >>> lzh-managed routes … # <<< lzh-managed routes 之外的
   内容逐字节保留（换行符也不动），连续两次生成结果逐字节相同。
3. **不静默失败**：provider 不认识 / 缺 baseURL / 缺模型 id ⇒ (False, 原因) 且
   **不写文件**，由调用方决定要不要继续启动内核。

事实来源（dsh 0.2.1-rc.3，勿凭印象改）：
- profile 的 api 只接受三条协议（openai-completions / openai-responses /
  anthropic-messages）：packages/llm/llm-pi-ai/src/provider.ts:47-51，config.ts:329。
- models[] 条目只有 id 是必填，其余字段继承路由默认（config.ts:305-321）。
- patch 层是「按 id 定向覆盖」的数组，后写的 - id: agent-default-model 覆盖先前声明。
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

# ---------- 受管范围：只写我们自己的 profile ----------
# lzh-assistant 另有用途（工具面归零的助手通道，profile 由人工维护）——绝不碰。
# T-114：lzh-brain 是助手路径的默认 profile——同样零工具面，但归本模块管，
# 于是「模型管理里选中的模型」能真的写进内核路由；lzh-assistant 保持原样。
# T-165：按权限档拆出来的两份（lzh-brain-rw / lzh-brain-full）同样受管 ——
# 它们由仓库模板落盘 + 受管路由段维护，用户选的模型才会进对应那一档。
MANAGED_PROFILES: tuple[str, ...] = (
    "lzh-tools",
    "lzh-app",
    "lzh-model",
    "lzh-brain",
    "lzh-brain-rw",
    "lzh-brain-full",
)

# ============================================================
# T-165：三档 profile 拆分（档位 → 跑哪一份 profile）
# ------------------------------------------------------------
# 一份 profile 无法同时表达「只读」和「原版全开」：闸门改成按档判定之后，profile 里
# 有哪些原生工具提供方也必须按档落地，否则「完全权限」档下内核仍然只有 5 个只读工具
# （T-157 审计 A01-A17 + D02 的根因）。
#   read_only       → lzh-brain        （保守基线：17 个原生提供方逐条关闭 + 只读工具面）
#   workspace_write → lzh-brain-rw     （文件 / 终端 / 子 agent / 联网）
#   full            → lzh-brain-full   （原版能力全开：17 个原生提供方一个不落）
# lzh-brain 仍是**默认入口**（dsh_bridge.DEFAULT_PROFILE）：没有权限档信息时跑它。
# 产品改动只许落在 brain / tools 这两条线上；lzh-ui / lzh-app / lzh-spike* 等是验证用。
# ============================================================
TIER_PROFILES: dict[str, str] = {
    "read_only": "lzh-brain",
    "workspace_write": "lzh-brain-rw",
    # auto（自动执行）= 工作区内写与命令免确认、工作区外仍拒。
    # 工具面宽度与 workspace_write 相同，差别只在确认环节，故复用同一份 profile。
    "auto": "lzh-brain-rw",
    "full": "lzh-brain-full",
}

# 按档拆出来的 profile → 仓库模板目录（dsh/lzh-plugin/<名字>）。
# lzh-brain 的模板沿用历史名字 profile-brain（棘轮已按它记账，不改名免得两处对不上）。
TIER_TEMPLATES: dict[str, str] = {
    "lzh-brain": "profile-brain",
    "lzh-brain-rw": "profile-brain-rw",
    "lzh-brain-full": "profile-brain-full",
}

PACKAGE_FILE_NAME = "package.json"

PATCH_FILE_NAME = "cordis.patch.yml"

# 我们管辖的那一段：标记之外的内容原样保留，标记之内的内容每次重新生成。
MARK_BEGIN = "# >>> lzh-managed routes"
MARK_END = "# <<< lzh-managed routes"

DEFAULT_API = "openai-completions"
SUPPORTED_APIS: tuple[str, ...] = ("openai-completions", "openai-responses", "anthropic-messages", "google-generative-ai")
# provider 的「真实形态」：anthropic 与 google 均走各自原生协议，避免 OpenAI 兼容层字段冲突（如 Google 拒收 store 字段报 400）。
PROVIDER_API: dict[str, str] = {
    "anthropic": "anthropic-messages",
    "google": "google-generative-ai",
}

# 标记段外出现这两个 id 的声明 ⇒ 我们会和它打架（不知道该信谁），宁可拒绝。
_CONFLICT_IDS: tuple[str, ...] = ("llm-pi-ai", "agent-default-model")

# 可以直接裸写的 YAML 标量（不含空格/冒号/引号，绝不会有歧义）
_SAFE_SCALAR = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-/]*$")


def _bridge():
    """延迟导入 dsh_bridge：它在 spawn 路径反向使用本模块，模块级互导会成环。"""
    from app.core import dsh_bridge

    return dsh_bridge


def is_managed_profile(profile_name: str) -> bool:
    """该 profile 是否归本模块管（受管才允许改写）。"""
    return (profile_name or "").strip() in MANAGED_PROFILES


def profile_for_access_mode(access_mode: str) -> str:
    """权限档 → 内核要跑的 profile 名；不认识就返回空串（由调用方回落默认入口）。"""
    return TIER_PROFILES.get(str(access_mode or "").strip().lower(), "")


def is_tier_profile(profile_name: str) -> bool:
    """是否是「按档拆出来」的那几份 profile（只有它们允许按模板落盘）。"""
    return (profile_name or "").strip() in TIER_TEMPLATES


def _repo_plugin_dir() -> Path:
    """定位 dsh/lzh-plugin 目录（兼容源码开发态与 PyInstaller 6 打包态 _internal/dsh/lzh-plugin）。"""
    here = Path(__file__).resolve()
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "dsh" / "lzh-plugin")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "_internal" / "dsh" / "lzh-plugin")
        candidates.append(exe_dir / "dsh" / "lzh-plugin")
    candidates.append(here.parents[2] / "dsh" / "lzh-plugin")
    candidates.append(here.parents[3] / "dsh" / "lzh-plugin")
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return here.parents[3] / "dsh" / "lzh-plugin"


PLUGIN_PACKAGE = "@lzh/lzh-plugin"


def _plugin_link_path(profile_dir: Path) -> Path:
    """profile 的 node_modules 里内核真正解析的那个路径。"""
    return profile_dir / "node_modules" / "@lzh" / "lzh-plugin"


def _ensure_plugin_link(profile_dir: Path, *, pkg_text: str) -> tuple[bool, str]:
    """确保 profile 自己的 node_modules 能解析到 @lzh/lzh-plugin（幂等）。

    病（2026-11-08 实测，用户级 DSH_HOME=C:\\Users\\<user>\\.dsh）：本函数只写
    package.json 的 ``file:`` 依赖，从不安装；而 DSH 的 bundle 解析器只认 profile
    自己的 node_modules。于是内核启动时打一行
        skipping profile bundle "@lzh/lzh-plugin": cannot resolve ...
    工具面整块归零 —— 模型退化成一个只会聊天的窗口。软件内置的 dsh-home 之所以能跑，
    是因为那里有一个手工 ``mklink /J`` 的 junction；换任何别的 DSH_HOME 就立刻坏掉。

    治：落盘 profile 时顺手把 junction 建好。只认**链接**，遇到同名真实目录拒绝覆盖
    （那是用户的文件，不能替他们删）。
    """
    try:
        pkg = json.loads(pkg_text or "{}")
    except ValueError:
        return False, "package.json 不是合法 JSON，无法确认插件依赖"
    if PLUGIN_PACKAGE not in ((pkg.get("dependencies") or {}) if isinstance(pkg, dict) else {}):
        return True, ""  # 这份模板不依赖我们的插件，不做任何事

    plugin_dir = _repo_plugin_dir()
    if not (plugin_dir / "package.json").is_file():
        return False, f"仓库插件不存在：{plugin_dir}"

    link = _plugin_link_path(profile_dir)
    if os.path.lexists(str(link)):
        try:
            if os.path.exists(str(link)) and os.path.samefile(str(link), str(plugin_dir)):
                return True, ""  # 已经指向当前仓库，幂等
        except OSError as exc:
            logger.debug("[dsh-profile] 检查符号链接指向异常: %s", exc)

    from app.core.fs_links import ensure_dir_link

    ok, why = ensure_dir_link(link, plugin_dir)
    return (True, "") if ok else (False, why)


def render_profile_package(text: str) -> str:
    """把模板里的 __REPO__ 换成真实仓库路径（与 verify-*.sh 的 sed 同一口径）。

    模板里的依赖是 file:__REPO__/dsh/lzh-plugin —— 落盘时必须是这台机器上的绝对路径，
    否则内核解析不到 @lzh/lzh-plugin（工具面整块消失）。
    """
    repo = _repo_plugin_dir().parents[1].as_posix()
    return str(text).replace("__REPO__", repo)


ROUTER_LAYA_PACKAGE = "dsh-router-laya"
_ROUTER_LAYA_BEGIN = "# ---- T-235 router-laya"
_ROUTER_LAYA_END = "# ---- end T-235 router-laya ----"


def strip_router_laya_block(text: str) -> str:
    """去掉模板里的 router-laya insert 段（标记注释之间，含标记行）。

    模板无条件带这一段，但插件包只由 router_laya_setup.py 从桌面 profile
    复制安装；包不在 profile 的 node_modules 里时，内核启动报
    ERR_MODULE_NOT_FOUND 且**永不 ready**——常驻等满 180s 才降级 spawn，
    spawn 同样带这一段再等一轮（2026-12-20 沙箱实测 chat 首个正文事件
    290s）。manual 档下该插件本就不干预请求，缺包时剥段是零行为变化的
    降级；装好包后下一次落盘自动恢复该段。
    """
    lines = text.splitlines(keepends=True)
    begin = next(
        (i for i, ln in enumerate(lines) if ln.strip().startswith(_ROUTER_LAYA_BEGIN)),
        None,
    )
    end = next(
        (i for i, ln in enumerate(lines) if ln.strip() == _ROUTER_LAYA_END), None
    )
    if begin is None or end is None or end < begin:
        return text
    return "".join(lines[:begin] + lines[end + 1 :])


def _strip_managed_block(text: str) -> str:
    """去掉受管路由段（标记段由本模块生成，不属于静态部分）。"""
    lines = text.splitlines(keepends=True)
    begin = next((i for i, ln in enumerate(lines) if ln.strip() == MARK_BEGIN), None)
    end = next((i for i, ln in enumerate(lines) if ln.strip() == MARK_END), None)
    if begin is None or end is None or end < begin:
        return text
    return "".join(lines[:begin] + lines[end + 1 :])


def materialize_tier_profile(
    profile_name: str,
    *,
    dsh_home: str | Path | None = None,
    template_dir: str | Path | None = None,
) -> tuple[bool, str]:
    """按仓库模板把一份「按档 profile」幂等落盘：返回 (ok, 说明)。

    规则（T-165，改之前先读）：
      · 只处理 TIER_TEMPLATES 里那三份；别的 profile 一律拒绝（人工维护的字节不碰）；
      · package.json 与 cordis.patch.yml 的**静态部分**与仓库模板逐字节一致：
        不一致才写，一致就一个字节都不动（连续两次调用 ⇒ 第二次"已是最新"）；
      · 受管路由段由 ensure_profile_routes 负责，本函数不生成它（落盘时会保留已有段）。
    """
    name = (profile_name or "").strip()
    if not is_tier_profile(name):
        return False, (
            f"profile={name!r} 不是按档拆分出来的 profile（只允许 "
            f"{'/'.join(sorted(TIER_TEMPLATES))}）"
        )
    tpl_dir = Path(template_dir) if template_dir else _repo_plugin_dir() / TIER_TEMPLATES[name]
    tpl_patch = tpl_dir / PATCH_FILE_NAME
    tpl_pkg = tpl_dir / PACKAGE_FILE_NAME
    if not tpl_patch.is_file():
        return False, f"仓库模板缺 {PATCH_FILE_NAME}：{tpl_patch}"
    try:
        patch_text = tpl_patch.read_bytes().decode("utf-8")
        pkg_text = tpl_pkg.read_bytes().decode("utf-8") if tpl_pkg.is_file() else ""
    except (OSError, UnicodeDecodeError) as exc:
        return False, f"读仓库模板失败（{type(exc).__name__}）：{tpl_dir}"

    target = _profile_patch_path(name, dsh_home).parent
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"创建 profile 目录失败（{type(exc).__name__}）：{target}"

    # router-laya 包没装进这个 profile 时剥掉模板里的 insert 段，
    # 否则内核永不 ready（见 strip_router_laya_block）。装好后自动恢复。
    if not (target / "node_modules" / ROUTER_LAYA_PACKAGE).is_dir():
        stripped = strip_router_laya_block(patch_text)
        if stripped != patch_text:
            logger.warning(
                "[dsh-profile] %s 未安装 %s，本次落盘剥掉 router-laya 段"
                "（manual 档零行为变化；装好后自动恢复）",
                name,
                ROUTER_LAYA_PACKAGE,
            )
            patch_text = stripped

    writes: list[str] = []
    patch_path = target / PATCH_FILE_NAME
    existing = ""
    if patch_path.is_file():
        try:
            existing = patch_path.read_bytes().decode("utf-8", errors="replace")
        except OSError as exc:
            return False, f"读取 {patch_path} 失败（{type(exc).__name__}）"
    existing_static = _strip_managed_block(existing)
    if existing and existing_static == patch_text:
        pass
    else:
        keep_block = ""
        if existing and existing_static != patch_text:
            lines = existing.splitlines(keepends=True)
            begin = next((i for i, ln in enumerate(lines) if ln.strip() == MARK_BEGIN), None)
            end = next((i for i, ln in enumerate(lines) if ln.strip() == MARK_END), None)
            if begin is not None and end is not None and end > begin:
                keep_block = "".join(lines[begin : end + 1])
        text = patch_text
        if keep_block and not text.endswith(("\n", "\r")):
            text += "\n"
        text += keep_block
        try:
            patch_path.write_bytes(text.encode("utf-8"))
        except OSError as exc:
            return False, f"写入 {patch_path} 失败（{type(exc).__name__}）"
        writes.append(PATCH_FILE_NAME)

    if pkg_text:
        pkg_path = target / PACKAGE_FILE_NAME
        rendered = render_profile_package(pkg_text)
        current = ""
        if pkg_path.is_file():
            try:
                current = pkg_path.read_bytes().decode("utf-8", errors="replace")
            except OSError as exc:
                return False, f"读取 {pkg_path} 失败（{type(exc).__name__}）"
        if current != rendered:
            try:
                pkg_path.write_bytes(rendered.encode("utf-8"))
            except OSError as exc:
                return False, f"写入 {pkg_path} 失败（{type(exc).__name__}）"
            writes.append(PACKAGE_FILE_NAME)

        # 内核只认 profile 自己的 node_modules：只写 file: 依赖而不建链接 = 工具面整块消失
        link_ok, link_why = _ensure_plugin_link(target, pkg_text=rendered)
        if not link_ok:
            return False, "插件依赖安装失败：" + link_why

    # P0-2：技能精选目录（skills/.dsh_catalog）按启用态同步落盘。
    # 失败只降级（技能不可用），不阻断内核启动 —— 工具面/对话本身仍可用。
    try:
        from app.core import dsh_skill_catalog

        skill_ok, skill_why = dsh_skill_catalog.sync_from_settings()
        if skill_ok:
            logger.info("[dsh-profile] %s", skill_why)
        else:
            logger.warning("[dsh-profile] 技能目录同步未完成：%s", skill_why)
    except Exception as exc:  # noqa: BLE001 - 技能目录是旁路，不能反噬 profile 落盘
        logger.warning("[dsh-profile] 技能目录同步异常（按降级处理）：%s", exc)

    # cordis.yml（profile 根入口列表，内容恒为 []）：模板有就跟模板走，没有就不动。
    cordis_tpl = tpl_dir / "cordis.yml"
    if cordis_tpl.is_file():
        try:
            cordis_text = cordis_tpl.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return False, f"读仓库模板 cordis.yml 失败（{type(exc).__name__}）"
        cordis_path = target / "cordis.yml"
        current_cordis = ""
        if cordis_path.is_file():
            try:
                current_cordis = cordis_path.read_bytes().decode("utf-8", errors="replace")
            except OSError as exc:
                return False, f"读取 {cordis_path} 失败（{type(exc).__name__}）"
        if current_cordis != cordis_text:
            try:
                cordis_path.write_bytes(cordis_text.encode("utf-8"))
            except OSError as exc:
                return False, f"写入 {cordis_path} 失败（{type(exc).__name__}）"
            writes.append("cordis.yml")

    if writes:
        return True, f"已按仓库模板落盘（改写 {'/'.join(writes)}）→ {target}"
    return True, f"已是最新（未改动）：静态部分与仓库模板逐字节一致 → {target}"


def api_key_env_for(provider: str) -> str | None:
    """provider → 该 route 该声明的 apiKeyEnv（无密钥端点返回 None）。

    **与凭据注入同一个函数**：不另抄表，是「注入了但没人读」的唯一防线。
    """
    return _bridge()._key_env_for(provider)


def _provider_base_urls() -> dict[str, str]:
    """复用 llm_helper 的 provider→默认端点表（我们自己的模型管理那张表）。"""
    try:
        from app.core.llm_helper import PROVIDER_BASE_URLS
    except Exception as exc:  # noqa: BLE001 - 拿不到就只认模型配置里的 baseUrl
        logger.warning(
            "[dsh-profile] 无法导入 PROVIDER_BASE_URLS（%s），端点只能取自模型配置",
            type(exc).__name__,
        )
        return {}
    return {str(k): str(v).strip() for k, v in (PROVIDER_BASE_URLS or {}).items() if str(v or "").strip()}


def _known_providers() -> list[str]:
    bridge = _bridge()
    return sorted(set(bridge.PROVIDER_KEY_ENV) | set(bridge.ROUTE_DECLARED_KEY_ENV) | set(bridge.NO_KEY_PROVIDERS))


def _profile_patch_path(profile_name: str, dsh_home: str | Path | None) -> Path:
    if dsh_home:
        root = Path(dsh_home)
    else:
        root = _bridge()._dsh_home()
    return root / "profiles" / profile_name / PATCH_FILE_NAME


def profile_patch_path(profile_name: str, dsh_home: str | Path | None = None) -> Path:
    """公开版：某个受管 profile 的 cordis.patch.yml 落点（只读用途，如是否已落盘）。"""
    return _profile_patch_path(profile_name, dsh_home)


def _scalar(value: str) -> str:
    """YAML 标量：安全就裸写，否则双引号转义（保证同一输入永远同一字节）。"""
    text = str(value)
    if _SAFE_SCALAR.match(text):
        return text
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _route_for(model: dict, all_models: list[dict]) -> tuple[dict | None, str]:
    """把一条模型配置翻译成一条内核路由；任何一步说不清就返回 (None, 原因)。"""
    model_id = str(model.get("modelId") or model.get("id") or "").strip()
    if not model_id:
        return None, "选中模型缺少 modelId/id，写不出 route 的 models[]"
    provider = str(model.get("provider") or "").strip().lower()
    if not provider:
        return None, f"选中模型 {model_id} 没有 provider，写不出 route 名"

    key_env = api_key_env_for(provider)
    if key_env is None and provider not in _bridge().NO_KEY_PROVIDERS:
        return None, (
            f"provider={provider!r}（model={model_id}）在梨白内核侧既没有密钥变量映射、也不是本地无密钥端点；"
            f"已知可用：{', '.join(_known_providers())}"
        )

    base_url = str(model.get("baseUrl") or "").strip()
    if not base_url.startswith(("http://", "https://")):
        base_url = _provider_base_urls().get(provider, "")
    if provider in ("ollama", "local"):
        try:
            from app.core.model_worker_pool import ModelWorkerPool

            base_url = ModelWorkerPool._resolve_ollama_base_url(base_url)
        except Exception as exc:
            logger.debug("[dsh_profile] 解析 Ollama 运行时端口失败，沿用原地址: %s", exc)
    if not base_url.startswith(("http://", "https://")):
        return None, (
            f"provider={provider!r} 缺 baseURL：模型配置里没填，PROVIDER_BASE_URLS 也没有默认端点"
        )

    api = PROVIDER_API.get(provider, DEFAULT_API)
    if api not in SUPPORTED_APIS:
        return None, f"provider={provider!r} 的协议 {api!r} 不被 profile 接受（仅 {'/'.join(SUPPORTED_APIS)}）"

    # T-486 + 模型引擎残留第 2 项：openai-completions 的内核调用是
    # {baseURL}/chat/completions。baseUrl 归一化与直连 llm_helper 共用
    # provider_catalog.normalize_openai_base_url 一份口径：云端少 /v1 自动补
    # （nvidia 存成根地址不再拼出纯文本 404）、带 /chat/completions 全路径
    # 去重、ollama 根地址补 /v1；已带版本段/挂载路径原样保留。
    if api == "openai-completions":
        from app.core.provider_catalog import normalize_openai_base_url

        base_url = normalize_openai_base_url(base_url, provider)

    # Google Gemini 的 OpenAI 兼容协议端点位于 /v1beta/openai（直接用 /v1beta 拼 /chat/completions 会 404，
    # 导致 DSH 内核每次失败并静默回落无工具的基础对话）。
    if api == "openai-completions" and provider == "google":
        parsed_google = urlsplit(base_url)
        if "generativelanguage.googleapis.com" in (parsed_google.netloc or "").lower():
            g_path = parsed_google.path.rstrip("/")
            if not g_path.endswith("/openai"):
                if g_path in ("", "/"):
                    base_url = base_url.rstrip("/") + "/v1beta/openai"
                else:
                    base_url = base_url.rstrip("/") + "/openai"

    # 该 provider 下可见的模型（保持配置顺序、去重），选中的那个必须在里面
    # 同时记录每个模型的安全 maxTokens 上限（<=65536），防止 DSH llm-pi-ai 对自定义
    # OpenAI 兼容商（如 AgnesAI）默认下发 >65536 触发上游 HTTP 400 max_tokens 超限。
    _DEFAULT_SAFE_MAX_TOKENS = 16384
    _HARD_MAX_TOKENS_CAP = 65536
    _VALID_EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
    _NON_CHAT_HINTS = ("image", "embedding", "embed", "tts", "whisper", "rerank", "audio")

    def _safe_max_tokens(item_dict: dict, mid_str: str) -> int:
        raw_mt = (
            item_dict.get("maxTokens")
            or item_dict.get("max_tokens")
            or item_dict.get("maxOutputTokens")
            or item_dict.get("max_output_tokens")
        )
        try:
            mt = int(raw_mt) if raw_mt is not None else 0
        except (TypeError, ValueError):
            mt = 0
        if mt > 0:
            return max(1024, min(mt, _HARD_MAX_TOKENS_CAP))
        if mid_str.lower() == "deepseek-chat":
            return 8192
        return _DEFAULT_SAFE_MAX_TOKENS

    def _model_reasoning_efforts(item_dict: dict, mid_str: str) -> list[str]:
        """解析该模型可透传给 llm-pi-ai 的 reasoningEfforts 档位列表（空列表表示不声明）。"""
        raw = item_dict.get("reasoningEfforts")
        if raw is False:
            return []
        if isinstance(raw, dict):
            parsed = [str(k).strip().lower() for k in raw.keys() if str(k).strip().lower() in _VALID_EFFORTS]
            if parsed:
                return parsed
        elif isinstance(raw, (list, tuple)):
            parsed = []
            for v in raw:
                lv = str(v or "").strip().lower()
                if lv in _VALID_EFFORTS and lv not in parsed:
                    parsed.append(lv)
            if parsed:
                return parsed
        # 非对话/生图/向量类模型不附加 reasoningEfforts
        low_id = mid_str.lower()
        mtype = str(item_dict.get("type") or item_dict.get("category") or "").strip().lower()
        if mtype in ("image", "embedding", "audio", "tts", "rerank") or any(h in low_id for h in _NON_CHAT_HINTS):
            return []
        # 其余自定义对话模型默认开放通用三档（含 off 留空，选关时不发送 reasoning_effort）
        return ["low", "medium", "high"]

    ids: list[str] = []
    model_max_tokens: dict[str, int] = {}
    model_reasoning_efforts: dict[str, list[str]] = {}
    for item in all_models:
        if not isinstance(item, dict):
            continue
        if str(item.get("provider") or "").strip().lower() != provider:
            continue
        mid = str(item.get("modelId") or item.get("id") or "").strip()
        if mid and mid not in ids:
            ids.append(mid)
            model_max_tokens[mid] = _safe_max_tokens(item, mid)
            effs = _model_reasoning_efforts(item, mid)
            if effs:
                model_reasoning_efforts[mid] = effs
    if model_id not in ids:
        ids.insert(0, model_id)
    if model_id not in model_max_tokens:
        model_max_tokens[model_id] = _safe_max_tokens(model, model_id)
    if model_id not in model_reasoning_efforts:
        effs = _model_reasoning_efforts(model, model_id)
        if effs:
            model_reasoning_efforts[model_id] = effs

    reasoning_effort = str(
        model.get("reasoningEffort")
        or model.get("reasoning_effort")
        or model.get("defaultReasoningEffort")
        or model.get("default_reasoning_effort")
        or ""
    ).strip()

    return (
        {
            "route": provider,
            "modelId": model_id,
            "reasoningEffort": reasoning_effort,
            "apiKeyEnv": key_env,
            "api": api,
            "baseURL": base_url,
            "models": ids,
            "modelMaxTokens": model_max_tokens,
            "modelReasoningEfforts": model_reasoning_efforts,
        },
        "",
    )


def _is_valid_stdio_mcp_entry(sname: str, scfg: object) -> bool:
    """校验 stdio MCP 条目的可执行文件与绝对脚本路径是否仍存在于本机，防止历史死路径拖垮 DSH。"""
    tt = getattr(scfg, "transport_type", None)
    tt_str = (
        tt.value
        if hasattr(tt, "value")
        else str(tt or (scfg.get("transport_type") if isinstance(scfg, dict) else "stdio"))
    ).lower()
    if tt_str != "stdio":
        return True
    cmd = str(getattr(scfg, "command", None) or (scfg.get("command") if isinstance(scfg, dict) else "") or "").strip()
    if not cmd:
        logger.warning("[dsh_profile] 跳过无效 stdio MCP %r：缺少 command", sname)
        return False
    # 绝对路径形式的 command 必须真实存在（裸命令名如 python/node/npx 放行由 PATH 解析）
    if ("/" in cmd or "\\" in cmd or (len(cmd) >= 2 and cmd[1] == ":")) and not Path(cmd).exists():
        logger.warning("[dsh_profile] 跳过失效 stdio MCP %r：command 路径不存在 (%s)", sname, cmd)
        return False
    args = getattr(scfg, "args", None) or (scfg.get("args") if isinstance(scfg, dict) else []) or []
    for raw_arg in args:
        arg_str = str(raw_arg or "").strip()
        if not arg_str or arg_str.startswith("-"):
            continue
        is_abs = Path(arg_str).is_absolute() or (len(arg_str) >= 3 and arg_str[1] == ":" and arg_str[2] in ("\\", "/"))
        if is_abs and arg_str.lower().endswith((".py", ".js", ".mjs", ".cjs", ".exe", ".cmd", ".bat")):
            if not Path(arg_str).exists():
                logger.warning("[dsh_profile] 跳过失效 stdio MCP %r：脚本路径不存在 (%s)", sname, arg_str)
                return False
    return True


def _render_mcp_entry(sname: str, scfg: object) -> list[str]:
    """将一台用户配置的外部 MCP 服务器渲染为 DSH 原生 @deepseek-ai/dsh-mcp-client 条目。"""
    lines = [
        f"- id: mcp-{_scalar(sname)}",
        "  name: '@deepseek-ai/dsh-mcp-client'",
        "  config:",
        f"    serverName: {_scalar(sname)}",
    ]
    tt = getattr(scfg, "transport_type", None)
    tt_str = (tt.value if hasattr(tt, "value") else str(tt or (scfg.get("transport_type") if isinstance(scfg, dict) else "stdio"))).lower()
    if tt_str in ("stdio",):
        lines.append("    transport: stdio")
        cmd = getattr(scfg, "command", None) or (scfg.get("command") if isinstance(scfg, dict) else "")
        if cmd:
            lines.append(f"    command: {_scalar(str(cmd))}")
        args = getattr(scfg, "args", None) or (scfg.get("args") if isinstance(scfg, dict) else [])
        if args:
            lines.append("    args:")
            for a in args:
                lines.append(f"      - {_scalar(str(a))}")
        env = getattr(scfg, "env", None) or (scfg.get("env") if isinstance(scfg, dict) else {})
        if env:
            lines.append("    env:")
            for ek, ev in sorted(env.items()):
                lines.append(f"      {_scalar(str(ek))}: {_scalar(str(ev))}")
    else:
        lines.append("    transport: streamable-http")
        url = getattr(scfg, "url", None) or (scfg.get("url") if isinstance(scfg, dict) else "")
        if url:
            lines.append(f"    url: {_scalar(str(url))}")
        headers = getattr(scfg, "headers", None) or (scfg.get("headers") if isinstance(scfg, dict) else {})
        if headers:
            lines.append("    headers:")
            for hk, hv in sorted(headers.items()):
                lines.append(f"      {_scalar(str(hk))}: {_scalar(str(hv))}")
    return lines


def render_managed_block(route: dict, mcp_servers: dict | None = None, newline: str = "\n") -> str:
    """渲染受管标记段（纯函数：同样的 route/mcp_servers ⇒ 同样的字节）。"""
    lines = [
        MARK_BEGIN,
        "- id: llm-pi-ai",
        "  config:",
        "    providers:",
        f"      {_scalar(route['route'])}:",
    ]
    if route.get("apiKeyEnv"):
        lines.append(f"        apiKeyEnv: {_scalar(route['apiKeyEnv'])}")
    lines.append(f"        api: {_scalar(route['api'])}")
    lines.append(f"        baseURL: {_scalar(route['baseURL'])}")
    lines.append("        models:")
    model_max_tokens = route.get("modelMaxTokens") if isinstance(route.get("modelMaxTokens"), dict) else {}
    model_reasoning_efforts = (
        route.get("modelReasoningEfforts") if isinstance(route.get("modelReasoningEfforts"), dict) else {}
    )
    for mid in route["models"]:
        lines.append(f"          - id: {_scalar(mid)}")
        mt = model_max_tokens.get(mid)
        if isinstance(mt, int) and mt > 0:
            lines.append(f"            maxTokens: {mt}")
        effs = model_reasoning_efforts.get(mid)
        if isinstance(effs, (list, tuple)) and effs:
            lines.append("            reasoningEfforts:")
            lines.append("              off:")
            for lv in effs:
                lines.append(f"              {lv}: {lv}")
    lines.append("- id: agent-default-model")
    lines.append("  config:")
    lines.append(f"    provider: {_scalar(route['route'])}")
    lines.append(f"    model: {_scalar(route['modelId'])}")
    if route.get("reasoningEffort"):
        lines.append(f"    reasoningEffort: {_scalar(route['reasoningEffort'])}")

    # D1-6：外部 MCP 服务器双轨打通（让内核模型直接原生调用已配置的 MCP 外部工具）
    if mcp_servers:
        for sname, scfg in sorted(mcp_servers.items()):
            if not _is_valid_stdio_mcp_entry(sname, scfg):
                continue
            lines.extend(_render_mcp_entry(sname, scfg))

    lines.append(MARK_END)
    return newline.join(lines) + newline


def _compose(existing: str, block: str) -> tuple[str | None, str]:
    """把 block 拼进 existing：标记段外逐字节原样保留。失败返回 (None, 原因)。"""
    lines = existing.splitlines(keepends=True)
    begin = next((i for i, ln in enumerate(lines) if ln.strip() == MARK_BEGIN), None)
    end = next((i for i, ln in enumerate(lines) if ln.strip() == MARK_END), None)

    if begin is None and end is None:
        head, tail = lines, []
    elif begin is None or end is None or end < begin:
        return None, "lzh-managed 标记段不完整（只有开头或只有结尾），拒绝改写"
    else:
        head, tail = lines[:begin], lines[end + 1 :]

    for ln in head + tail:
        stripped = ln.strip()
        for wanted in _CONFLICT_IDS:
            if stripped in (f"- id: {wanted}", f"- id: '{wanted}'", f'- id: "{wanted}"'):
                return None, (
                    f"profile 已有未受管的 {wanted} 声明（不在 lzh-managed 标记段内），拒绝覆盖；"
                    "请先把它迁进标记段或删掉再重试"
                )

    # 空 profile 模板里的 [] 占位：留着就和追加的条目拼成非法 YAML
    head = [ln for ln in head if ln.strip() != "[]"]
    if head and not head[-1].endswith(("\n", "\r")):
        head[-1] = head[-1] + "\n"

    return "".join(head) + block + "".join(tail), ""


def ensure_profile_routes(
    profile_name: str,
    *,
    dsh_home: str | Path | None = None,
    model_config_path: str | Path | None = None,
    model_override: dict | None = None,
) -> tuple[bool, str]:
    """按 model_config.json 的当前选中模型生成/更新该 profile 的 route 段。

    model_override（T-129 回退链）：把「这一次要试的候选模型」当成选中模型来渲染
    同一条受管路由段。回退链靠它把内核的路由指向候选——不传就是用户选中的那条，
    既有语义逐位不变。候选只需要 provider / modelId / baseUrl 三个键，其余字段
    （如 source）原样忽略。

    返回 (ok, 说明)；说明里不含任何密钥。**失败一律不写文件**，
    成功且内容未变时也不写（幂等：连续两次结果逐字节相同）。
    """
    name = (profile_name or "").strip()
    if not name:
        return False, "profile 名为空"
    if name not in MANAGED_PROFILES:
        return False, (
            f"profile={name!r} 不在受管列表 {'/'.join(MANAGED_PROFILES)}；"
            "其余 profile（如 lzh-assistant）由人工维护，拒绝改写"
        )

    cfg_path = Path(model_config_path) if model_config_path else _bridge()._model_config_path()
    if not cfg_path.is_file():
        return False, f"模型配置不存在：{cfg_path}"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, f"模型配置读取失败（{type(exc).__name__}）"
    if not isinstance(cfg, dict):
        return False, "模型配置结构异常（顶层不是对象）"

    models = [m for m in (cfg.get("models") or []) if isinstance(m, dict)]
    if isinstance(model_override, dict) and model_override:
        picked = dict(model_override)
    else:
        picked = _bridge()._pick_model(cfg)
    if not picked:
        return False, "模型配置里没有任何 model 条目"

    route, why = _route_for(picked, models)
    if route is None:
        return False, why

    patch_path = _profile_patch_path(name, dsh_home)
    if not patch_path.parent.is_dir():
        return False, f"profile 目录不存在：{patch_path.parent}"

    existing = ""
    if patch_path.is_file():
        try:
            existing = patch_path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return False, f"读取 {patch_path} 失败（{type(exc).__name__}）"

    mcp_servers = None
    # 依据安全契约：外部 MCP 属于高危/扩展工具面，只在工作区写档与完全权限档注入
    if name in (TIER_PROFILES.get("workspace_write"), TIER_PROFILES.get("full")):
        try:
            from app.core.mcp_storage import load_mcp_configs
            mcp_servers = load_mcp_configs()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[dsh_profile] 加载 MCP 配置失败：%s", exc)
            mcp_servers = None

    newline = "\r\n" if "\r\n" in existing else "\n"
    text, why = _compose(existing, render_managed_block(route, mcp_servers, newline))
    if text is None:
        return False, why
    if text == existing:
        return True, (
            f"已是最新（未改动）：route={route['route']} model={route['modelId']} → {patch_path}"
        )
    try:
        patch_path.write_bytes(text.encode("utf-8"))
    except OSError as exc:
        return False, f"写入 profile 失败（{type(exc).__name__}）：{patch_path}"

    key_note = route["apiKeyEnv"] or "(无，本地端点不需要密钥)"
    return True, (
        f"已同步 route={route['route']} apiKeyEnv={key_note} api={route['api']} "
        f"baseURL={route['baseURL']} model={route['modelId']} models={len(route['models'])} → {patch_path}"
    )
