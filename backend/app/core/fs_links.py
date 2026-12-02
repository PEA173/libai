"""目录链接的唯一实现（Windows junction / POSIX symlink）。

为什么需要它：DSH 的 profile 依赖与技能目录都要求「内核能解析到一个稳定路径」，
而复制一份副本会在下次改仓库代码时变成旧代码。Junction/symlink 让仓库目录始终是
唯一真源；本模块只负责建链接，不做任何业务判断。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def link_exists(link: Path) -> bool:
    """链接是否存在（断链也算存在，否则无法清理）。"""
    return os.path.lexists(str(link))


def same_target(link: Path, target: Path) -> bool:
    """链接是否已经指向目标（断链 / 非链接返回 False）。"""
    try:
        return os.path.exists(str(link)) and os.path.samefile(str(link), str(target))
    except OSError:
        return False


def remove_dir_link(link: Path) -> tuple[bool, str]:
    """只删**链接本身**；同名真实目录一律拒绝（那是用户的文件，不能替他们删）。"""
    if not link_exists(link):
        return True, ""
    if link.is_symlink() or getattr(link, "is_junction", lambda: False)():
        try:
            link.unlink()
            return True, ""
        except OSError as exc:
            return False, f"移除旧链接失败（{type(exc).__name__}）：{exc}"
    return False, f"已存在同名真实目录（不是链接），拒绝覆盖：{link}"


def ensure_dir_link(link: Path, target: Path) -> tuple[bool, str]:
    """幂等建立目录链接：已指向 target 就原样返回，否则重建。

    Windows 用 ``mklink /J``（junction，不需要管理员/开发者模式）；其它平台用
    ``os.symlink``。失败一律返回 (False, 人话原因)，由调用方决定是否继续。
    """
    if not target.is_dir():
        return False, f"目标目录不存在：{target}"
    if same_target(link, target):
        return True, ""

    ok, why = remove_dir_link(link)
    if not ok:
        return False, why
    try:
        link.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"创建链接父目录失败（{type(exc).__name__}）：{exc}"

    try:
        if os.name == "nt":
            # Windows 中文版 cmd 的 mklink 输出是本地 ANSI 代码页（GBK），不是 UTF-8。
            # 不加 errors 时 subprocess 的读取线程会抛 UnicodeDecodeError（线程内异常
            # 不会让 run() 失败，但会污染 stderr、吞掉真正的失败原因）。成功路径不看
            # 输出，失败路径宁可显示替换字符也不能让异常盖过 mklink 的真实退出码。
            completed = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)],
                capture_output=True, text=True, timeout=15, check=False,
                errors="replace",
            )
            if completed.returncode != 0 or not link.exists():
                detail = (completed.stderr or completed.stdout or "").strip()
                return False, f"mklink /J 失败：{detail or '未知原因'}"
        else:
            os.symlink(target, link, target_is_directory=True)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"建立目录链接失败（{type(exc).__name__}）：{exc}"
    return True, ""
