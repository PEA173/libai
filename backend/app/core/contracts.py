"""P2-1 产品合同层热重载。

产品侧合同拆为分文件（contracts/）：
- identity.md      身份与边界（系统底层，只读保护、不可关闭）
- persona/identity-core.md  Aris 人格底色身份层（同为系统底层：
  恒加载、不可关闭、学习与演变不得改写；正文场景只带硬边界节）
- author-work.md   作者与作品
- memory-index.md  长期记忆索引
- domain/*.md      领域合同（如网文认知合同），按场景加载不全量塞

每轮按 mtime 热重载：改完即生效，不重启内核、不重落 profile。
加载了哪几份进 context_manifest。分层口径（2026-12-07 已拍板）：
系统底层规则只读保护、界面不可关闭；创作技能可随时微调。
LZH_CONTRACTS=0 只关非底层合同，identity 不受开关影响。
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# 场景 -> 领域合同文件名（不含 .md）；未登记场景不加载领域合同
DOMAIN_SCENES: dict[str, list[str]] = {
    "novel": ["wangwen-cognition"],
    "incubate": ["wangwen-cognition"],
    "ranking": ["wangwen-cognition"],
}

# P0 场景切片：domain/wangwen-cognition.md 全文 29,068 字，整份塞入会 100% 撞破
# ai.py:2891 的 24,000 字 LZH_TURN_CONTEXT 上限导致回退摊平、击穿稳前缀缓存。
# 按场景只注入相关节（每场景约 3.3k-5.6k 字）；若文件不含标题（如单测桩）则自动回退全文。
DOMAIN_SCENE_SECTION_PREFIXES: dict[tuple[str, str], tuple[str, ...]] = {
    ("novel", "wangwen-cognition"): (
        "## 1.", "## 2.", "### 4.4", "### 4.5", "### 4.22", "### 4.23",
    ),
    ("incubate", "wangwen-cognition"): (
        "## 1.", "## 2.", "### 4.1 ", "### 4.2", "### 4.3", "### 4.6",
        "### 4.13", "### 4.14", "### 4.15",
    ),
    ("ranking", "wangwen-cognition"): (
        "## 1.", "## 2.", "### 4.1 ", "### 4.8", "### 4.11", "### 4.15",
    ),
}

# 全局上下文（scene 为空）写脑洞：整份网文认知合同约 37KB，常驻注入胀 token
# 且稀释其它合同；取舍是只在用户消息明确命中脑洞/选题意图时，加载 4.13
# 裁剪节（与熔炼裁剪同源）+ 红果信号工具提示。无意图的全局闲聊/通用任务
# 一字不带。技能本体 brainhole_framework 已入 DSH 目录白名单，模型可自行
# 加载九模块全文，这里只保证判断尺子与工具提示不缺席。
BRAINHOLE_INTENT_KEYWORDS: tuple[str, ...] = (
    "写脑洞", "想脑洞", "来个脑洞", "脑洞拆解", "脑洞框架", "故事框架",
    "单元剧设计", "帮我想选题", "选题", "开新书", "新书题材", "想个题材",
)
BRAINHOLE_SECTION_PREFIX = "### 4.13"
BAGU_PLUS_SECTION_PREFIX = "### 4.14"
NEWBIE_SECTION_PREFIX = "### 4.15"
BRAINHOLE_GLOBAL_HINT = (
    "【全局写脑洞提示】本轮按网文认知合同 4.13+4.14（八股+悬念线）+4.15（新人开篇/对标选书）走：可加载技能 "
    "brainhole-framework 按九模块拆解（拆解→赛道匹配→开篇→框架→校验，"
    "过差异化/DNA 闸门）；需要市场信号时调用 get_hongguo_signal 查红果"
    "短剧信号作跨媒介参考并标注来源，查不到就明说缺失，禁止编造榜单"
    "书名、排名与数字。"
)


def _brainhole_intent(user_message: str) -> bool:
    text = str(user_message or "")
    if any(kw in text for kw in BRAINHOLE_INTENT_KEYWORDS):
        return True
    # 「帮我写个脑洞」这类说法关键词表盖不全：脑洞 + 动作词才算明确意图，
    # 单说「这本书脑洞不错」不触发，不给闲聊带合同。
    return "脑洞" in text and any(
        verb in text for verb in ("写", "想", "来", "给", "拆", "设计", "框架"))

# Aris 人设方法合同（毛泽东思想方法，2026-12-19 作者批准）：
# 判断/规划/陪伴场景全量加载；正文生成场景只加载硬边界节，
# 方法不得注入作品内容。未登记场景按助手对话默认全量。
PERSONA_IDENTITY_REL = "persona/identity-core.md"
PERSONA_METHOD_REL = "persona/mao-method.md"
PERSONA_BOUNDARY_HEADING = "## 硬边界（任何场景恒适用）"
PROSE_SCENES = {"novel", "prose", "write", "writing", "generate", "chapter"}

_cache: dict[str, tuple[float, str]] = {}


# 合同五文件（+ 人设方法）：打包门禁与健康检查共用同一清单，缺一即明示。
REQUIRED_CONTRACT_FILES = (
    "identity.md",
    "persona/identity-core.md",
    "author-work.md",
    "memory-index.md",
    "domain/wangwen-cognition.md",
    "persona/mao-method.md",
)


def contracts_dir_candidates() -> list[Path]:
    """合同目录候选链：_MEIPASS 优先（打包态 spec datas 落 _internal/contracts），
    其次 exe 同级 _internal / exe 同级，最后源码态仓库根 contracts/。
    D-01 教训：旧口径只认 parents[3]/contracts，打包态指到 resources/backend/
    下不存在的目录，合同整份静默为空注入。"""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "contracts")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "_internal" / "contracts")
        candidates.append(exe_dir / "contracts")
        # resources/backend/contracts（旧口径落点，留作兜底不作首选）
        candidates.append(exe_dir.parent / "contracts")
    here = Path(__file__).resolve()
    candidates.append(here.parents[3] / "contracts")
    candidates.append(here.parents[2] / "contracts")
    # 去重保序
    seen: set[str] = set()
    uniq: list[Path] = []
    for c in candidates:
        key = str(c)
        if key not in seen:
            seen.add(key)
            uniq.append(c)
    return uniq


def contracts_dir() -> Path:
    env = os.environ.get("LZH_CONTRACTS_DIR", "").strip()
    if env:
        return Path(env)
    candidates = contracts_dir_candidates()
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    # 全缺失时返回首选候选，让缺失清单/健康检查的路径指向打包态应落点，
    # 而不是一个看似正常的源码路径。
    return candidates[0]


def missing_contract_files(base_dir: Optional[str | Path] = None) -> list[str]:
    """应有合同中缺失/为空的文件清单（健康明示用）；全齐返回 []。"""
    root = Path(base_dir) if base_dir else contracts_dir()
    missing: list[str] = []
    for rel in REQUIRED_CONTRACT_FILES:
        try:
            ok = (root / rel).is_file() and (root / rel).stat().st_size > 0
        except OSError:
            ok = False
        if not ok:
            missing.append(rel)
    return missing


def _read_hot(path: Path) -> str:
    """按 mtime 热重载读文件；不存在/读失败返回空串。"""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return ""
    key = str(path)
    cached = _cache.get(key)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        logger.warning("[contracts] 读取失败 %s: %s", path.name, exc)
        return ""
    _cache[key] = (mtime, text)
    return text


def load_contracts(
    scene: str = "",
    *,
    base_dir: Optional[str | Path] = None,
    include_domain: bool = True,
    novel_id: str = "",
    user_message: str = "",
) -> tuple[str, list[dict[str, Any]]]:
    """返回 (合同块, 加载清单[{file, chars, removable}])。

    identity 与人格底色身份层恒加载、不可关闭（不受 LZH_CONTRACTS=0
    影响，manifest removable=False）；其余受 LZH_CONTRACTS=0 控制；
    领域合同只按场景加载。include_domain=False 时只带基础合同——
    熔炼轮的领域合同已由 fusion_context 裁剪版承担，避免整份重复注入。
    """
    root = Path(base_dir) if base_dir else contracts_dir()
    enabled = os.environ.get("LZH_CONTRACTS", "1") != "0"
    scene_key = str(scene or "").strip()
    blocks: list[str] = []
    manifest: list[dict[str, Any]] = []

    def _append(rel: str, text: str, removable: bool) -> None:
        if not text:
            # D-01：缺失必须在清单留痕（missing=True），不许静默跳过——
            # 打包漏带合同时 context_manifest 与健康页都要看得见。
            manifest.append({"file": rel, "chars": 0,
                             "removable": removable, "missing": True})
            logger.warning("[contracts] 合同缺失未注入: %s（目录 %s）", rel, root)
            return
        blocks.append(f"[产品合同·{rel}]\n{text}")
        manifest.append({"file": rel, "chars": len(text), "removable": removable})

    _append("identity.md", _read_hot(root / "identity.md"), False)
    # 人格底色身份层：与 identity 同级恒加载、不可关闭，排在其余合同之前；
    # 正文场景只带硬边界节，底色表述不进正文生成。
    if scene_key in PROSE_SCENES:
        _append(
            f"{PERSONA_IDENTITY_REL}·硬边界",
            load_contract_sections(
                PERSONA_IDENTITY_REL, [PERSONA_BOUNDARY_HEADING], base_dir=root),
            False)
    else:
        _append(PERSONA_IDENTITY_REL, _read_hot(root / PERSONA_IDENTITY_REL), False)
    if enabled:
        plan: list[tuple[str, bool]] = [
            ("author-work.md", True), ("memory-index.md", True)]
        if include_domain:
            for name in DOMAIN_SCENES.get(scene_key, []):
                plan.append((f"domain/{name}.md", True))
        for rel, removable in plan:
            text = _read_hot(root / rel)
            if text and rel.startswith("domain/") and rel.endswith(".md"):
                dom_name = rel[len("domain/"):-len(".md")]
                prefixes = DOMAIN_SCENE_SECTION_PREFIXES.get((scene_key, dom_name))
                if prefixes:
                    sliced_parts = [
                        _load_section_by_prefix(rel, pfx, base_dir=root)
                        for pfx in prefixes
                    ]
                    sliced = "\n\n".join(p for p in sliced_parts if p)
                    if sliced:
                        text = sliced
            _append(rel, text, removable)
        # 全局上下文（scene 为空）+ 明确脑洞/选题意图：只带 4.13 裁剪节，
        # 不整份常驻（取舍见 BRAINHOLE_INTENT_KEYWORDS 上方注释）。
        if include_domain and not scene_key and _brainhole_intent(user_message):
            section = _load_section_by_prefix(
                "domain/wangwen-cognition.md", BRAINHOLE_SECTION_PREFIX,
                base_dir=root)
            bagu = _load_section_by_prefix(
                "domain/wangwen-cognition.md", BAGU_PLUS_SECTION_PREFIX,
                base_dir=root)
            if bagu:
                section = (section + "\n\n" + bagu) if section else bagu
            newbie = _load_section_by_prefix(
                "domain/wangwen-cognition.md", NEWBIE_SECTION_PREFIX,
                base_dir=root)
            if newbie:
                section = (section + "\n\n" + newbie) if section else newbie
            if section:
                _append(
                    "domain/wangwen-cognition.md·4.13+4.14+4.15裁剪版",
                    section + "\n\n" + BRAINHOLE_GLOBAL_HINT, True)
    if enabled:
        # 人设方法：硬边界+表达文风恒带；五种思想方法只在判断/规划意图时全量，
        # 普通任务不常驻（约省 2.8k 字/轮，关键纪律不丢）。
        _method_intent = any(k in str(user_message or "") for k in (
            "怎么办", "方案", "规划", "判断", "决策", "分析一下", "怎么看",
            "要不要", "该不该", "取舍", "矛盾", "战略", "陪我聊"))
        if scene_key in PROSE_SCENES:
            text = load_contract_sections(
                PERSONA_METHOD_REL, [PERSONA_BOUNDARY_HEADING], base_dir=root)
            label = f"{PERSONA_METHOD_REL}·硬边界"
        elif _method_intent:
            text = _read_hot(root / PERSONA_METHOD_REL)
            label = PERSONA_METHOD_REL
        else:
            text = load_contract_sections(
                PERSONA_METHOD_REL,
                [PERSONA_BOUNDARY_HEADING, "## 表达文风"], base_dir=root)
            label = f"{PERSONA_METHOD_REL}·硬边界+文风（方法按需）"
        if text:
            blocks.append(f"[产品合同·{label}]\n{text}")
            manifest.append({"file": label, "chars": len(text), "removable": True})
        else:
            manifest.append({"file": label, "chars": 0,
                             "removable": True, "missing": True})
            logger.warning("[contracts] 合同缺失未注入: %s（目录 %s）", label, root)
    # 平台预设真注入：本书在编辑器选的平台准则按 novel_id 落库，
    # 写作场景每轮从库里读 fragment 进 system（此前后端 pass、
    # 无生成消费方，界面却报「已注入 AI 写作管线」）。
    if enabled and novel_id and scene_key in PROSE_SCENES | {""}:
        try:
            from app.services.platform_preset_service import (
                platform_preset_prompt_fragment,
            )
            fragment = platform_preset_prompt_fragment(str(novel_id))
        except Exception as exc:  # noqa: BLE001 - 旁路不阻断生成
            logger.warning("[contracts] 平台预设读取失败: %s", exc)
            fragment = ""
        if fragment:
            blocks.append(f"[平台预设·本书]\n{fragment}")
            manifest.append({
                "file": "platform-preset(novel)", "chars": len(fragment),
                "removable": True,
            })
    return "\n\n".join(blocks), manifest


def _load_section_by_prefix(
    rel: str, heading_prefix: str, *, base_dir: Optional[str | Path] = None,
) -> str:
    """按标题前缀定位一节（标题带版本后缀时精确匹配易碎，如 4.13）。

    找不到返回空串，调用方按「没带上」处理并在 manifest 里如实缺席。
    """
    root = Path(base_dir) if base_dir else contracts_dir()
    text = _read_hot(root / rel)
    if not text:
        return ""
    heading = next(
        (ln.strip() for ln in text.splitlines()
         if ln.strip().startswith(heading_prefix)), "")
    if not heading:
        return ""
    return load_contract_sections(rel, [heading], base_dir=root)


def load_contract_sections(
    rel: str, headings: list[str], *, base_dir: Optional[str | Path] = None,
) -> str:
    """按场景只加载合同指定章节（热重载同 _read_hot），不全量塞合同。

    headings 为章节标题行（如 "### 4.2 书名（评分 100）"）；每节取到下一个
    同级或更高级标题为止。文件/章节缺失时返回已找到部分（可能为空串）。
    """
    root = Path(base_dir) if base_dir else contracts_dir()
    text = _read_hot(root / rel)
    if not text:
        return ""
    lines = text.splitlines()
    out: list[str] = []
    for heading in headings:
        level = len(heading) - len(heading.lstrip("#"))
        start = next((i for i, ln in enumerate(lines) if ln.strip() == heading.strip()), None)
        if start is None:
            continue
        end = len(lines)
        for j in range(start + 1, len(lines)):
            ln = lines[j]
            if ln.startswith("#"):
                lv = len(ln) - len(ln.lstrip("#"))
                if lv <= level:
                    end = j
                    break
        out.append("\n".join(lines[start:end]).strip())
    return "\n\n".join(out)
