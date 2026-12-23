"""热更新后端代码 overlay 启动加载器（PyInstaller 冻结版专用）。

为什么需要它：正式版后端 .py 被 PyInstaller 编译进 PYZ 归档，
往安装目录覆盖 .py 文件不会被 import。热补丁把后端代码改动放到
resources/backend/hotpatch_overlay/app/**，本模块在 import app.main
之前装一个 MetaPathFinder，让 app.* 优先从 overlay 的 .py 加载，
overlay 里没有的模块照常走冻结包。补丁包经 Ed25519 验签后才应用，
且只有带状态标记（hotpatch_state.json 记录已应用补丁版本）才加载，
无标记/标记损坏一律不加载（fail-closed，退回整包代码）。
"""
from __future__ import annotations

import importlib.abc
import importlib.util
import json
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger("libai.hotpatch_boot")


def _overlay_dir() -> Path:
    override = os.environ.get("LZH_HOTPATCH_OVERLAY_DIR", "").strip()
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "hotpatch_overlay"
    return Path(__file__).parent / "hotpatch_overlay"


def _state_file(overlay_dir: Path) -> Path:
    # 状态文件与 overlay 同级：resources/backend/hotpatch_state.json
    return overlay_dir.parent / "hotpatch_state.json"


def _base_of(version: str) -> str:
    parts = str(version or "").strip().lstrip("v").split(".")
    return ".".join(parts[:3]) if len(parts) >= 3 else str(version or "")


def _applied_patch_version(overlay_dir: Path) -> str:
    try:
        data = json.loads(_state_file(overlay_dir).read_text(encoding="utf-8"))
        applied = str(data.get("applied_patch_version") or "").strip()
        if not applied:
            return ""
        # P2-2 防御：若整包已升级到新基线，绝不加载旧基线残留的 .py overlay
        app_ver = os.environ.get("LZH_APP_VERSION", "").strip()
        if app_ver:
            patch_base = _base_of(str(data.get("base_version") or applied))
            if patch_base and _base_of(app_ver) != patch_base:
                logger.warning(
                    "热更新 overlay 基线不匹配（patch=%s base=%s app=%s），跳过加载",
                    applied, patch_base, app_ver,
                )
                return ""
        return applied
    except Exception:
        return ""


class _OverlayFinder(importlib.abc.MetaPathFinder):
    """只接管 app.* 且 overlay 里真有对应 .py 的模块，其余放行。"""

    def __init__(self, overlay_dir: Path) -> None:
        self._root = overlay_dir

    def find_spec(self, fullname, path=None, target=None):  # noqa: ANN001
        if fullname != "app" and not fullname.startswith("app."):
            return None
        rel = fullname.split(".")
        pkg_init = self._root.joinpath(*rel, "__init__.py")
        module_file = self._root.joinpath(*rel).with_suffix(".py")
        if pkg_init.is_file():
            spec = importlib.util.spec_from_file_location(
                fullname,
                pkg_init,
                submodule_search_locations=[str(pkg_init.parent)],
            )
            return spec
        if module_file.is_file():
            return importlib.util.spec_from_file_location(fullname, module_file)
        return None


def install_hotpatch_overlay() -> str:
    """装 overlay finder，返回已应用补丁版本（无补丁返回空串）。绝不抛错。"""
    try:
        overlay = _overlay_dir()
        version = _applied_patch_version(overlay)
        if not version or not (overlay / "app").is_dir():
            return ""
        # 已装过就不重复装（热重启/测试重复调用）
        if any(isinstance(f, _OverlayFinder) for f in sys.meta_path):
            return version
        sys.meta_path.insert(0, _OverlayFinder(overlay))
        logger.info("热更新 overlay 已启用 patch=%s dir=%s", version, overlay)
        return version
    except Exception as exc:  # noqa: BLE001 - overlay 失败必须退回整包代码
        logger.warning("热更新 overlay 启用失败，退回整包代码: %s", exc)
        return ""
