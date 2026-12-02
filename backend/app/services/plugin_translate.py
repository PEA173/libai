"""宿主原生插件 → 等效原生插件（可选项 ④）

**问题**：DSH / Claude 等宿主的原生插件（依赖 `@deepseek-ai/cordis` 之类私有运行时）
在本软件里架构上无法执行，过去只能「仅登记」。用户明确要求「这个功能写出来干嘛？必须能用」。

**本模块的做法（三条出路，都如实报告，绝不伪造产物）**
  1. `native-covered`：读插件源码提炼能力画像，若该能力**本软件已有原生实现**
     （如「推理强度滑块」「模型选择器」「轨迹面板」）→ 直接告诉用户「无需转换，原生的在 X」，
     **不生成任何东西**（生成一个空壳技能反而是骗人）。
  2. `translated`：能力确实没有 → 用 `plugin_manager.create_and_install_plugin` 生成一个
     带**来源溯源**的等效 SKILL.md 技能并注册，让它立刻可用。
  3. `unsupported`：源码不可读（纯二进制/无文本/完全无描述）→ 如实报告原因，**不生成产物**。

**安全红线**：全程**只读文本**，绝不 import / exec 插件的任何代码（宿主原生插件带着任意
代码，执行它等于把宿主私有运行时的依赖当成本机代码跑）。读取有严格上限：文件数、单文件字节、
总字节都被钳死。
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.services.plugin_manager import (
    KIND_SKILL,
    PLUGIN_DIR,
    SOURCE_LOCAL,
    PluginRecord,
    get_plugin,
    install_plugin,
    scaffold_plugin,
)

logger = logging.getLogger(__name__)

# ---- 读取上限（防止一个巨型仓库把我们拖死）----
MAX_FILES = 12
MAX_FILE_BYTES = 64 * 1024
MAX_TOTAL_BYTES = 256 * 1024
_TEXT_SUFFIXES = {".md", ".json", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".txt", ".yml", ".yaml", ".toml"}
_READ_SKIP_DIRS = {".git", "node_modules", "dist", "build", "__pycache__", ".venv", "venv_win"}

# ---- 「本软件已有原生实现」的能力字典 ----
# ⚠️ 只用**具体**词组，绝不用 `plugin` / `skill` / `usage` / `theme` / `context` 这类泛词：
# 每个插件的 package.json 里都写着 "plugin"、description 常带 "host native plugin"，
# 泛词会让**所有**插件都被误判成「已被原生覆盖」（本文件的单测抓到过这个假阳性）。
# 另外匹配只针对 README/代码等**说明性文本**，不含清单 JSON（见 build_capability_profile）。
_NATIVE_COVERAGE: Tuple[Tuple[Tuple[str, ...], str], ...] = (
    (("reasoning effort", "reasoning_effort", "reasoning-effort", "推理强度", "深度思考", "thinking level"),
     "模型配置 → 深度思考 / 推理强度"),
    (("model selector", "model-selection", "model selection", "模型选择器", "模型切换", "select model"),
     "模型配置 → 模型选择器"),
    (("token usage panel", "usage dashboard", "用量大盘", "计费统计"), "AI 面板底部 → 上下文容量与用量大盘"),
    (("trajectory panel", "trace panel", "轨迹面板"), "AI 面板 → 轨迹页签"),
    (("context window", "context budget", "auto compact", "上下文预算", "上下文压缩"),
     "插件 → 上下文预算"),
    (("web search", "search the web", "搜索网页", "联网搜索"), "插件 → 网页搜索"),
    (("dark mode", "主题切换", "配色方案"), "系统设置 → 主题"),
    (("subagent", "子智能体", "子代理"), "Agent 设置 → 子智能体"),
)

# 从源码里挖「这个插件到底干什么」的线索（导出名/注册点/字符串）
_SIGNAL_RE = re.compile(
    r"(?:register|create|export|define)[A-Za-z]*(?:Command|Tool|Skill|Provider|Panel|Settings|View|Widget|Model)?"
    r"|[\"']([^\"'\n]{4,60})[\"']"
)


def _iter_text_files(base_dir: Path) -> List[Path]:
    """按稳定顺序收集可读文本文件（跳过依赖/版本库目录），并施加文件数上限。"""
    out: List[Path] = []
    try:
        for p in sorted(base_dir.rglob("*")):
            if len(out) >= MAX_FILES * 3:  # 先多收一点，后面按优先级截断
                break
            if not p.is_file():
                continue
            if any(part in _READ_SKIP_DIRS for part in p.parts):
                continue
            if p.suffix.lower() not in _TEXT_SUFFIXES:
                continue
            out.append(p)
    except OSError as e:
        logger.debug("[PluginTranslate] 扫描失败 %s: %s", base_dir, e)
    # 清单与说明文档优先（信息密度最高）
    priority = {"package.json": 0, "plugin.json": 0, ".claude-plugin/plugin.json": 0, "readme.md": 1}
    out.sort(key=lambda p: (priority.get(p.name.lower(), 2), len(p.parts), str(p)))
    return out[:MAX_FILES]


def read_plugin_sources(base_dir: Path) -> Dict[str, Any]:
    """**只读**地读插件源码文本（绝不执行）。

    返回里区分两类文本：
      - `text`      ：全部（含清单 JSON），用于提炼导出/注册线索；
      - `prose_code`：**不含清单 JSON** 的说明性与代码文本，用于能力关键词匹配 ——
        清单里必然出现的 "plugin"/"dsh" 等词会造成假阳性（单测抓到过）。
    """
    chunks: List[str] = []
    prose: List[str] = []
    files: List[str] = []
    total = 0
    truncated = False
    for p in _iter_text_files(base_dir):
        try:
            raw = p.read_bytes()
        except OSError:
            continue
        if len(raw) > MAX_FILE_BYTES:
            raw = raw[:MAX_FILE_BYTES]
            truncated = True
        if total + len(raw) > MAX_TOTAL_BYTES:
            raw = raw[: max(0, MAX_TOTAL_BYTES - total)]
            truncated = True
        if not raw:
            break
        try:
            text = raw.decode("utf-8", errors="replace")
        except Exception:
            continue
        files.append(str(p.relative_to(base_dir)))
        block = f"\n--- {p.name} ---\n{text}"
        chunks.append(block)
        if p.suffix.lower() != ".json":
            prose.append(block)
        total += len(raw)
        if total >= MAX_TOTAL_BYTES:
            truncated = True
            break
    return {
        "files": files,
        "text": "".join(chunks),
        "prose_code": "".join(prose),
        "truncated": truncated,
        "bytes": total,
    }


def build_capability_profile(base_dir: Path) -> Dict[str, Any]:
    """提炼能力画像：清单声明 + 源码关键词命中 + 可读性判断。"""
    sources = read_plugin_sources(base_dir)
    text = sources["text"]
    # 能力关键词只在「说明性文本 + 代码」里匹配，排除清单 JSON 的样板词
    low = (sources.get("prose_code") or "").lower()

    hits: List[Dict[str, Any]] = []
    for keywords, native in _NATIVE_COVERAGE:
        matched = [k for k in keywords if k.lower() in low]
        if matched:
            hits.append({"keywords": matched, "native": native})

    # 导出/注册线索（去重、限长）
    signals: List[str] = []
    for m in _SIGNAL_RE.finditer(text):
        token = (m.group(1) or m.group(0) or "").strip()
        if 3 <= len(token) <= 60 and token not in signals:
            signals.append(token)
        if len(signals) >= 25:
            break

    return {
        "readable_files": sources["files"],
        "bytes_read": sources["bytes"],
        "truncated": sources["truncated"],
        "coverage_hits": hits,
        "signals": signals,
        "has_readable_source": bool(sources["files"]) and sources["bytes"] > 0,
    }


def plan_equivalence(profile: Dict[str, Any], manifest: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """给出策略：native-covered / translated / unsupported（+ 理由）。"""
    manifest = manifest or {}
    desc = " ".join(str(manifest.get(k) or "") for k in ("description", "display_name", "name")).strip()

    if not profile.get("has_readable_source"):
        return {
            "strategy": "unsupported",
            "reason": "没有可读的文本源码（可能是纯二进制或空目录），无法提炼能力，故不生成等效插件",
        }

    hits = profile.get("coverage_hits") or []
    if hits:
        return {
            "strategy": "native-covered",
            "reason": "该插件的能力本软件已有原生实现，无需转换",
            "native_features": [h["native"] for h in hits],
            "matched_keywords": [k for h in hits for k in h["keywords"]],
        }

    if not desc and not profile.get("signals"):
        return {
            "strategy": "unsupported",
            "reason": "源码里既没有描述也没有可识别的能力线索，生成等效插件只会是空壳，故不生成",
        }

    return {"strategy": "translated", "reason": "能力未覆盖，生成等效技能"}


def _build_skill_markdown(
    source_id: str,
    display: str,
    manifest: Dict[str, Any],
    profile: Dict[str, Any],
) -> str:
    """生成等效技能正文（带**来源溯源**，并明确写清能力边界）。"""
    desc = str(manifest.get("description") or "").strip() or "（原插件未提供描述）"
    version = str(manifest.get("version") or "未知")
    signals = profile.get("signals") or []
    files = profile.get("readable_files") or []

    signal_lines = "\n".join(f"- `{s}`" for s in signals[:12]) or "- （未识别到明确的导出/注册点）"
    file_lines = "\n".join(f"- `{f}`" for f in files[:10]) or "- （无）"

    return f"""# {display}（由宿主原生插件等效转换）

> ⚠️ **自动生成**：本技能由「宿主原生插件转换」生成，**不是**原插件的代码复刻。
> 原插件：`{source_id}` v{version}（依赖其它 agent 宿主的私有运行时，本软件无法执行）
> 转换方式：只读分析其清单与源码，把**可复述的能力与用法**整理成本技能。

## 原插件说明
{desc}

## 何时使用
当用户提出的需求属于「{display}」这个能力域时，加载本技能，按下面的能力要点作答或行动。

## 从原插件源码提炼到的能力要点
{signal_lines}

## 参考文件（原插件内）
{file_lines}

## 能力边界（必须如实告知用户）
- 原插件的**界面/交互形态**（面板、滑块、弹窗等）无法移植；本技能只承载其**能力语义**。
- 若用户期待与原宿主完全一致的 UI 行为，请说明差异，不要假装一致。
- 若使用中发现本技能覆盖不足，请让用户补充期望行为，再迭代本 `SKILL.md`。
"""


async def translate_host_native_plugin(plugin_id: str, *, enable: bool = True) -> Dict[str, Any]:
    """主入口：把已登记的宿主原生插件转换成等效原生插件（或如实说明无需/无法转换）。"""
    rec: Optional[PluginRecord] = await get_plugin(plugin_id)
    if rec is None:
        return {"success": False, "error": f"插件不存在: {plugin_id}"}

    base_dir = Path(rec.install_path)
    if not base_dir.is_dir():
        return {"success": False, "error": f"插件目录不可用: {base_dir}"}

    profile = build_capability_profile(base_dir)
    plan = plan_equivalence(profile, rec.manifest or {})
    strategy = plan["strategy"]

    result: Dict[str, Any] = {
        "success": True,
        "source_plugin_id": rec.id,
        "strategy": strategy,
        "reason": plan.get("reason", ""),
        "profile": {
            "files_read": profile["readable_files"],
            "bytes_read": profile["bytes_read"],
            "truncated": profile["truncated"],
        },
    }

    if strategy == "native-covered":
        result["native_features"] = plan.get("native_features", [])
        result["advice"] = (
            "无需生成插件：该能力本软件已经原生实现，请直接告诉用户去 "
            + "、".join(plan.get("native_features", []))
            + " 使用，不要假装转换过。"
        )
        return result

    if strategy == "unsupported":
        result["success"] = False
        result["advice"] = plan.get("reason", "")
        return result

    # translated：生成等效技能并注册
    display = str(rec.manifest.get("display_name") or rec.name or rec.id)
    # ⚠️ 名字必须用 **ASCII 后缀**：slugify 会把中文（「等效」）折掉，
    # 于是 id 会退化成原插件 id，进而**覆盖掉源插件的登记**（被本文件单测抓到过）。
    skill_name = f"{display}-equivalent"
    from app.services.plugin_manager import slugify as _slugify

    if _slugify(skill_name) == rec.id:
        return {
            "success": False,
            "strategy": "unsupported",
            "error": f"等效插件 id 会与源插件 {rec.id} 冲突，已中止（避免覆盖源插件登记）",
        }
    markdown = _build_skill_markdown(rec.id, display, rec.manifest or {}, profile)

    # ⚠️ 顺序很重要：必须先 scaffold → **写入我们自己的 SKILL.md** → 再 install(enable)。
    # 反过来的话，激活时会把脚手架那份通用模板复制进技能目录，注册进去的就是模板而不是
    # 从原插件提炼出来的正文（被本文件单测抓到过）。
    scaffold = scaffold_plugin(
        name=skill_name,
        kind=KIND_SKILL,
        description=f"由宿主原生插件 {rec.id} 等效转换生成",
        when_to_use=f"当用户需要「{display}」这一能力时",
        overwrite=True,
    )
    if not scaffold.get("success"):
        result["success"] = False
        result["error"] = scaffold.get("error") or "生成等效插件失败"
        return result

    try:
        Path(scaffold["path"]).joinpath("SKILL.md").write_text(markdown, encoding="utf-8")
    except OSError as e:
        result["success"] = False
        result["error"] = f"写入等效 SKILL.md 失败: {e}"
        return result

    created = await install_plugin(scaffold["path"], source_type=SOURCE_LOCAL, enable=enable)
    created = {**scaffold, "installation": created, "success": bool(created.get("success"))}
    if not created.get("success"):
        result["success"] = False
        result["error"] = (created.get("installation") or {}).get("error") or "等效插件安装失败"
        return result

    result.update({
        "created_plugin_id": created.get("id"),
        "created_plugin_path": created.get("path"),
        "created_plugin_files": created.get("files"),
        "installation": created.get("installation"),
        "advice": (
            "等效插件已生成并注册：请告诉用户「原插件无法在本软件运行，已按它的能力生成等效技能」，"
            f"并说明界面形态无法移植。等效插件 id={created.get('id')}。"
        ),
    })
    logger.info("[PluginTranslate] %s → 等效技能 %s", rec.id, created.get("id"))
    return result
