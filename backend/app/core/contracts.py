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
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# 场景 -> 领域合同文件名（不含 .md）；未登记场景不加载领域合同
DOMAIN_SCENES: dict[str, list[str]] = {
    "novel": ["wangwen-cognition"],
    "incubate": ["wangwen-cognition"],
    "ranking": ["wangwen-cognition"],
}

# Aris 人设方法合同（毛泽东思想方法，2026-12-19 作者批准）：
# 判断/规划/陪伴场景全量加载；正文生成场景只加载硬边界节，
# 方法不得注入作品内容。未登记场景按助手对话默认全量。
PERSONA_IDENTITY_REL = "persona/identity-core.md"
PERSONA_METHOD_REL = "persona/mao-method.md"
PERSONA_BOUNDARY_HEADING = "## 硬边界（任何场景恒适用）"
PROSE_SCENES = {"novel", "prose", "write", "writing", "generate", "chapter"}

_cache: dict[str, tuple[float, str]] = {}


def contracts_dir() -> Path:
    env = os.environ.get("LZH_CONTRACTS_DIR", "").strip()
    if env:
        return Path(env)
    # backend/app/core/contracts.py -> 项目根 contracts/
    return Path(__file__).resolve().parents[3] / "contracts"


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
            _append(rel, _read_hot(root / rel), removable)
    if enabled:
        # 人设方法：正文场景只带硬边界节，其余场景全量。
        if scene_key in PROSE_SCENES:
            text = load_contract_sections(
                PERSONA_METHOD_REL, [PERSONA_BOUNDARY_HEADING], base_dir=root)
            label = f"{PERSONA_METHOD_REL}·硬边界"
        else:
            text = _read_hot(root / PERSONA_METHOD_REL)
            label = PERSONA_METHOD_REL
        if text:
            blocks.append(f"[产品合同·{label}]\n{text}")
            manifest.append({"file": label, "chars": len(text), "removable": True})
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
