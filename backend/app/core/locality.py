"""
数据本地性改道中心（T-183 = T-171 阶段 0）。

用户规矩 D-25：软件的一切数据只在软件目录内；唯一例外是用户在界面上自己选了路径导出。
本模块只做「改默认落点 + 给子进程改道」，**不动任何存量数据**：

1. 本进程自建的临时文件/缓存目录一律从 app.core.paths 的本地性常量取（A3/A4/A6-A11）；
2. 第三方库/工具链自己决定的默认落点用环境变量指回软件目录：
   C1 PLAYWRIGHT_BROWSERS_PATH / C2 npm_config_cache / C3 pnpm store-dir（仓库 .npmrc）
   / C5 SQLITE_TMPDIR；C6 Playwright 与 C9 node 的临时目录没有专用变量，
   只能用子进程的 TMP/TEMP 间接改道（见 child_env）。

三条设计约束：
- 只 setdefault：启动脚本/用户已显式设过的值一律不覆盖 —— 那是回滚开关（审计"四、硬规矩 4"）。
- 目录一律**调用时**从 paths 取 module 属性，单测 monkeypatch.setattr(paths, ...) 即可整体改道。
- 导入本模块即生效（后端入口 app/main.py 首屏导入），这样 uvicorn reload 子进程也吃到同一套值。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Dict, Mapping, Optional

from app.core import paths as _paths

logger = logging.getLogger(__name__)

_CHILD_TMP_KEYS = ("TMP", "TEMP", "TMPDIR")


def _ensure(path: Path) -> Path:
    """确保目录存在后返回它（落点必须先在盘上，否则 mkstemp/mkdtemp 会抛 FileNotFoundError）。"""
    Path(path).mkdir(parents=True, exist_ok=True)
    return Path(path)


# ── 本进程自建中间产物的落点（审计 A3/A4/A6-A11）────────────────────────

def tmp_dir() -> Path:
    """A6/A7/A8/A9/A10：.lybook 中转、字幕、Modelfile 等工作目录。"""
    return _ensure(_paths.TMP_DIR)


def agent_reach_dir() -> Path:
    """A3：Agent-Reach 渠道配置文件目录。"""
    return _ensure(_paths.AGENT_REACH_DIR)


def tool_results_dir() -> Path:
    """A4：超长工具结果的落盘二级存储（纯缓存，可随时清空）。"""
    return _ensure(_paths.TOOL_RESULTS_DIR)


def font_tmp_dir() -> Path:
    """A11：字形指纹比对的临时 TTF/OTF。"""
    return _ensure(_paths.FONT_TMP_DIR)


# ── 第三方默认落点改道（审计 C1/C2/C3/C5）────────────────────────────

def third_party_env() -> Dict[str, str]:
    """返回「第三方默认落点 → 软件目录内路径」的映射（纯函数，不做 IO、不改环境）。"""
    return {
        "PLAYWRIGHT_BROWSERS_PATH": str(_paths.PLAYWRIGHT_BROWSERS_DIR),  # C1 安装期写入
        "npm_config_cache": str(_paths.NPM_CACHE_DIR),                    # C2 npm 包缓存
        "SQLITE_TMPDIR": str(_paths.TMP_DIR),                             # C5 排序溢出/VACUUM 中间文件
    }


def apply_third_party_env() -> Dict[str, str]:
    """把 third_party_env() 落到 os.environ（只补未设置的键）。返回本次真正写入的值。"""
    applied: Dict[str, str] = {}
    for key, value in third_party_env().items():
        if os.environ.get(key):
            continue
        os.environ[key] = value
        applied[key] = value
    if applied:
        logger.debug("[locality] 第三方落点已改道: %s", applied)
    missing = _paths.PLAYWRIGHT_BROWSERS_DIR
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") == str(missing) and not Path(missing).exists():
        # 不自动下载（要联网 + 数百 MB）：只提示一次该跑的安装动作
        logger.info("[locality] Playwright 内核尚未安装到软件目录内，需要时执行: python -m playwright install")
    return applied


def child_env(base: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """子进程环境：在 base（默认 os.environ）之上把 TMP/TEMP/TMPDIR 指向软件目录内。

    C6（Playwright 启动期的 playwright-artifacts-*）与 C9（node 子进程）都没有专用变量，
    只能靠这三个变量间接改道；因此所有由本软件拉起的子进程都应经这里取环境。
    """
    env: Dict[str, str] = dict(os.environ if base is None else base)
    directory = str(tmp_dir())
    for key in _CHILD_TMP_KEYS:
        env[key] = directory
    return env


_APPLIED = apply_third_party_env()


def applied_env() -> Dict[str, str]:
    """本次导入真正改道的环境变量（空字典＝启动脚本已经设过，本模块没有插手）。"""
    return dict(_APPLIED)
