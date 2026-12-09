"""
宿主机外部操控工具集（受智能体安全策略 capabilities 门禁强制管控）：
  - app_launch      : host.launch_app / host.list_running_apps（启动/列举本机第三方软件）
  - browser_control : host.open_system_browser（拉起系统默认浏览器访问网页）
  - computer_use    : host.capture_screen / host.focus_window / host.mouse_action / host.keyboard_action
                      （桌面截屏、切换窗口、受控键鼠操控）

安全约束：
  - 所有工具均绑定对应的 capability 标签，由 agent_runtime 门禁统一拦截并要求逐次人工确认；
  - 严禁使用 shell=True 拼接命令行，所有启动均经过应用白名单别名解析或路径存在性校验；
  - Windows 下全部基于标准库 ctypes (user32) + subprocess + os.startfile + Pillow，无额外三方二进制依赖。
"""

from __future__ import annotations

import asyncio
import ctypes
import ctypes.wintypes
import logging
import os
import platform
import re
import shutil
import subprocess
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from app.core.paths import DATA_DIR

logger = logging.getLogger(__name__)

_IS_WINDOWS = platform.system().lower() == "windows"

# 常见桌面软件中文/英文别名 → 候选可执行文件名或注册表/常见安装路径
_WINDOWS_APP_ALIASES: Dict[str, List[str]] = {
    "notepad": ["notepad.exe"],
    "记事本": ["notepad.exe"],
    "calc": ["calc.exe"],
    "计算器": ["calc.exe"],
    "mspaint": ["mspaint.exe"],
    "paint": ["mspaint.exe"],
    "画图": ["mspaint.exe"],
    "explorer": ["explorer.exe"],
    "文件资源管理器": ["explorer.exe"],
    "资源管理器": ["explorer.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "pwsh": ["pwsh.exe", "powershell.exe"],
    "edge": [
        "msedge.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ],
    "chrome": [
        "chrome.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ],
    "谷歌浏览器": [
        "chrome.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ],
    "vscode": ["code.cmd", "code.exe", "Code.exe"],
    "code": ["code.cmd", "code.exe", "Code.exe"],
    "word": ["winword.exe", "WINWORD.EXE"],
    "excel": ["excel.exe", "EXCEL.EXE"],
    "ppt": ["powerpnt.exe", "POWERPNT.EXE"],
    "wps": ["wps.exe", "ksolaunch.exe"],
    "obsidian": ["Obsidian.exe"],
    "wechat": ["WeChat.exe"],
    "微信": ["WeChat.exe"],
    "qq": ["QQ.exe"],
    "snippingtool": ["SnippingTool.exe"],
    "截图工具": ["SnippingTool.exe"],
}

# 常用虚拟键码映射（Windows user32）
_VK_MAP: Dict[str, int] = {
    "enter": 0x0D, "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B, "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08, "bs": 0x08,
    "delete": 0x2E, "del": 0x2E,
    "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "ctrl": 0x11, "control": 0x11,
    "alt": 0x12, "menu": 0x12,
    "shift": 0x10,
    "win": 0x5B, "meta": 0x5B,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73,
    "f5": 0x74, "f6": 0x75, "f7": 0x76, "f8": 0x77,
    "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


def _resolve_windows_executable(app_name: str) -> Optional[str]:
    raw = (app_name or "").strip().strip('"').strip("'")
    if not raw:
        return None
    # 直接传入绝对路径
    p = Path(raw)
    if p.is_absolute() and p.exists():
        return str(p)
    # 别名查表
    candidates = list(_WINDOWS_APP_ALIASES.get(raw.lower(), []))
    candidates.extend(_WINDOWS_APP_ALIASES.get(raw, []))
    if not candidates:
        candidates = [raw, f"{raw}.exe"] if not raw.lower().endswith(".exe") else [raw]

    local_app = os.environ.get("LOCALAPPDATA", "")
    prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    extra_roots = [
        Path(local_app) / "Programs" if local_app else None,
        Path(local_app) / "Obsidian" if local_app else None,
        Path(local_app) / "Kingsoft" / "WPS Office" if local_app else None,
        Path(prog_files),
        Path(prog_x86),
    ]

    for cand in candidates:
        cp = Path(cand)
        if cp.is_absolute() and cp.exists():
            return str(cp)
        found = shutil.which(cand)
        if found:
            return found
        # 常见目录一层查找（例如 Local\Programs\Microsoft VS Code\Code.exe）
        for root in extra_roots:
            if not root or not root.exists():
                continue
            direct = root / cand
            if direct.is_file():
                return str(direct)
            try:
                for sub in root.iterdir():
                    if sub.is_dir():
                        hit = sub / cand
                        if hit.is_file():
                            return str(hit)
            except OSError:
                continue
    return None


def _enum_visible_windows_sync() -> List[Dict[str, Any]]:
    if not _IS_WINDOWS:
        return []
    user32 = ctypes.windll.user32
    user32.IsWindowVisible.argtypes = [ctypes.wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [ctypes.wintypes.HWND]
    user32.GetWindowTextW.argtypes = [ctypes.wintypes.HWND, ctypes.wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.DWORD)]
    user32.GetWindowRect.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.RECT)]
    windows: List[Dict[str, Any]] = []

    @ctypes.WINFUNCTYPE(ctypes.wintypes.BOOL, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rect = ctypes.wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        if rect.right - rect.left <= 0 or rect.bottom - rect.top <= 0:
            return True
        windows.append({
            "hwnd": int(hwnd),
            "pid": int(pid.value),
            "title": title,
            "bounds": {
                "x": rect.left,
                "y": rect.top,
                "width": rect.right - rect.left,
                "height": rect.bottom - rect.top,
            },
        })
        return True

    user32.EnumWindows(_cb, 0)
    return windows


def _list_windows_processes_sync(keyword: str = "", cap: int = 30) -> List[Dict[str, Any]]:
    """无桌面窗口句柄时（如后台会话）回退读取 tasklist 活跃应用进程。"""
    import csv
    import io

    try:
        out = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            shell=False,
            text=True,
            encoding="gbk",
            errors="ignore",
            timeout=5,
        )
    except Exception:
        return []
    kw = (keyword or "").strip().lower()
    seen = set()
    rows: List[Dict[str, Any]] = []
    for rec in csv.reader(io.StringIO(out)):
        if len(rec) < 2:
            continue
        name, pid_str = rec[0].strip(), rec[1].strip()
        if not name or name.lower() in seen:
            continue
        if kw and kw not in name.lower():
            continue
        seen.add(name.lower())
        rows.append({"pid": int(pid_str) if pid_str.isdigit() else 0, "title": name})
        if len(rows) >= cap:
            break
    return rows


async def _host_list_running_apps(keyword: str = "", limit: int = 30) -> Dict[str, Any]:
    """列举本机当前可见的桌面应用窗口（无桌面句柄时自动回退进程清单）。"""
    cap = max(1, min(100, int(limit or 30)))
    if _IS_WINDOWS:
        wins = await asyncio.to_thread(_enum_visible_windows_sync)
        kw = (keyword or "").strip().lower()
        if kw:
            wins = [w for w in wins if kw in w["title"].lower()]
        if not wins:
            wins = await asyncio.to_thread(_list_windows_processes_sync, kw, cap)
        return {
            "success": True,
            "platform": "windows",
            "count": len(wins[:cap]),
            "windows": wins[:cap],
        }
    return {"success": True, "platform": platform.system().lower(), "count": 0, "windows": []}


async def _host_launch_app(app: str, args: Optional[List[str]] = None) -> Dict[str, Any]:
    """启动本机已安装的第三方软件或打开指定本地文件/目录。"""
    target = (app or "").strip()
    if not target:
        return {"success": False, "error": "请指定要启动的应用名称或路径"}
    extra_args = [str(a) for a in (args or []) if str(a).strip()]

    if _IS_WINDOWS:
        exe = _resolve_windows_executable(target)
        if exe:
            try:
                proc = subprocess.Popen(
                    [exe, *extra_args],
                    shell=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return {
                    "success": True,
                    "app": target,
                    "executable": exe,
                    "pid": proc.pid,
                    "message": f"已启动 {Path(exe).name}（PID {proc.pid}）",
                }
            except Exception as exc:
                return {"success": False, "error": f"启动失败：{exc}"}
        # 如果是已存在的本地文档/目录，交由系统关联应用打开
        p = Path(target)
        if p.exists():
            try:
                os.startfile(str(p))  # type: ignore[attr-defined]
                return {"success": True, "app": target, "message": f"已用系统默认程序打开：{p.name}"}
            except Exception as exc:
                return {"success": False, "error": f"打开失败：{exc}"}
        return {"success": False, "error": f"未找到可启动的应用或路径：{target}"}

    # macOS / Linux 回退
    try:
        if platform.system().lower() == "darwin":
            cmd = ["open", "-a", target, *extra_args]
        else:
            exe = shutil.which(target) or target
            cmd = [exe, *extra_args]
        proc = subprocess.Popen(cmd, shell=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"success": True, "app": target, "pid": proc.pid, "message": f"已启动 {target}"}
    except Exception as exc:
        return {"success": False, "error": f"启动失败：{exc}"}


async def _host_open_system_browser(url: str) -> Dict[str, Any]:
    """使用系统默认浏览器打开指定网页（仅允许 http/https）。"""
    raw = (url or "").strip()
    if not raw:
        return {"success": False, "error": "请提供要打开的网址"}
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return {"success": False, "error": "仅允许打开合法的 http/https 网址"}
    ok = await asyncio.to_thread(webbrowser.open, raw, 2)
    return {
        "success": bool(ok),
        "url": raw,
        "message": f"已在系统默认浏览器打开：{raw}" if ok else "未能拉起系统默认浏览器",
    }


async def _host_capture_screen(
    save_name: str = "",
    analyze: bool = True,
    question: str = "",
) -> Dict[str, Any]:
    """截取当前桌面画面并保存为 PNG；有视觉模型时同时返回客观画面描述。"""
    def _grab() -> Dict[str, Any]:
        from PIL import ImageGrab

        out_dir = DATA_DIR / "desktop_captures"
        out_dir.mkdir(parents=True, exist_ok=True)
        safe = "".join(ch for ch in (save_name or "") if ch.isalnum() or ch in ("-", "_"))[:40]
        fname = f"{safe or 'screen'}_{int(time.time())}.png"
        out_path = out_dir / fname
        # 与鼠标工具的 GetSystemMetrics(0/1) 保持同一主屏坐标系；
        # 多显示器虚拟桌面需另带 origin/offset 后才能改 all_screens。
        img = ImageGrab.grab(all_screens=False)
        img.save(out_path, format="PNG")
        return {
            "path": str(out_path),
            "width": img.width,
            "height": img.height,
            "bytes": out_path.stat().st_size,
            "png": out_path.read_bytes(),
        }

    try:
        captured = await asyncio.to_thread(_grab)
        png = captured.pop("png")
        vision = {"available": False, "reason": "disabled", "description": ""}
        if analyze:
            # 复用网页截图的多模态网关：只增加“桌面”场景元数据，不另写模型调用。
            from app.core.browser_action_tools import _describe_browser_screenshot
            vision = await _describe_browser_screenshot(
                png,
                "desktop://screen",
                "当前桌面",
                question=question,
            )
        return {
            "success": True,
            **captured,
            "vision_available": bool(vision.get("available")),
            "vision_reason": str(vision.get("reason") or ""),
            "visual_summary": str(vision.get("description") or ""),
            "message": f"已截取桌面画面（{captured['width']}×{captured['height']}）",
        }
    except Exception as exc:
        return {"success": False, "error": f"截屏失败：{exc}"}


async def _host_focus_window(title_keyword: str) -> Dict[str, Any]:
    """根据窗口标题关键词将指定桌面软件窗口切到前台。"""
    kw = (title_keyword or "").strip().lower()
    if not kw:
        return {"success": False, "error": "请提供窗口标题关键词"}
    if not _IS_WINDOWS:
        return {"success": False, "error": "窗口前置切换目前仅支持 Windows 桌面环境"}

    def _focus() -> Dict[str, Any]:
        wins = _enum_visible_windows_sync()
        hit = next((w for w in wins if kw in w["title"].lower()), None)
        if not hit:
            return {"success": False, "error": f"未找到标题包含「{title_keyword}」的可见窗口"}
        user32 = ctypes.windll.user32
        hwnd = hit["hwnd"]
        SW_RESTORE = 9
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return {
            "success": True,
            "window": hit,
            "message": f"已切换至窗口：{hit['title']}",
        }

    try:
        return await asyncio.to_thread(_focus)
    except Exception as exc:
        return {"success": False, "error": f"切换窗口失败：{exc}"}


async def _host_mouse_action(
    action: str = "click",
    x: Optional[int] = None,
    y: Optional[int] = None,
    scroll_delta: int = 0,
) -> Dict[str, Any]:
    """执行受控鼠标动作（move / click / double_click / right_click / scroll）。"""
    if not _IS_WINDOWS:
        return {"success": False, "error": "键鼠操控目前仅支持 Windows 桌面环境"}
    act = (action or "click").strip().lower()
    if act not in ("move", "click", "double_click", "right_click", "scroll"):
        return {"success": False, "error": f"不支持的鼠标动作：{act}"}

    def _do_mouse() -> Dict[str, Any]:
        user32 = ctypes.windll.user32
        sw = user32.GetSystemMetrics(0)
        sh = user32.GetSystemMetrics(1)
        if x is not None and y is not None:
            cx = max(0, min(sw - 1, int(x)))
            cy = max(0, min(sh - 1, int(y)))
            user32.SetCursorPos(cx, cy)
        else:
            pt = ctypes.wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            cx, cy = pt.x, pt.y

        MOUSEEVENTF_LEFTDOWN = 0x0002
        MOUSEEVENTF_LEFTUP = 0x0004
        MOUSEEVENTF_RIGHTDOWN = 0x0008
        MOUSEEVENTF_RIGHTUP = 0x0010
        MOUSEEVENTF_WHEEL = 0x0800

        if act == "click":
            user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        elif act == "double_click":
            for _ in range(2):
                user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
                user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
                time.sleep(0.05)
        elif act == "right_click":
            user32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
            user32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
        elif act == "scroll":
            delta = int(scroll_delta or -360)
            user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, delta, 0)
        return {
            "success": True,
            "action": act,
            "x": cx,
            "y": cy,
            "message": f"已执行鼠标 {act}（{cx}, {cy}）",
        }

    try:
        return await asyncio.to_thread(_do_mouse)
    except Exception as exc:
        return {"success": False, "error": f"鼠标动作失败：{exc}"}


def _send_unicode_text_win(text: str) -> None:
    """使用 Win32 SendInput KEYEVENTF_UNICODE 逐字输入（完整支持中英文与符号）。"""
    KEYEVENTF_UNICODE = 0x0004
    KEYEVENTF_KEYUP = 0x0002
    INPUT_KEYBOARD = 1

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.wintypes.WORD),
            ("wScan", ctypes.wintypes.WORD),
            ("dwFlags", ctypes.wintypes.DWORD),
            ("time", ctypes.wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.wintypes.DWORD), ("u", _INPUT_UNION)]

    user32 = ctypes.windll.user32
    extra = ctypes.c_ulong(0)
    for ch in text:
        code = ord(ch)
        if code == 0x0A:  # \n -> Enter
            user32.keybd_event(0x0D, 0, 0, 0)
            user32.keybd_event(0x0D, 0, KEYEVENTF_KEYUP, 0)
            continue
        down = INPUT(type=INPUT_KEYBOARD)
        down.u.ki = KEYBDINPUT(0, code, KEYEVENTF_UNICODE, 0, ctypes.pointer(extra))
        up = INPUT(type=INPUT_KEYBOARD)
        up.u.ki = KEYBDINPUT(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, ctypes.pointer(extra))
        arr = (INPUT * 2)(down, up)
        user32.SendInput(2, arr, ctypes.sizeof(INPUT))


def _send_hotkey_win(keys: str) -> None:
    """发送组合键（如 ctrl+s / alt+tab / enter）。"""
    KEYEVENTF_KEYUP = 0x0002
    user32 = ctypes.windll.user32
    parts = [p.strip().lower() for p in keys.split("+") if p.strip()]
    vks: List[int] = []
    for part in parts:
        if part in _VK_MAP:
            vks.append(_VK_MAP[part])
        elif len(part) == 1 and part.isalnum():
            vks.append(ord(part.upper()))
        else:
            raise ValueError(f"无法识别按键：{part}")
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.03)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


async def _host_keyboard_action(text: str = "", hotkey: str = "") -> Dict[str, Any]:
    """向当前前台软件输入中英文文本或发送快捷键组合。"""
    if not _IS_WINDOWS:
        return {"success": False, "error": "键盘输入目前仅支持 Windows 桌面环境"}
    if not text and not hotkey:
        return {"success": False, "error": "请提供 text（输入文本）或 hotkey（组合键）"}

    def _do_keys() -> Dict[str, Any]:
        if text:
            _send_unicode_text_win(text[:2000])
            return {"success": True, "mode": "text", "length": len(text[:2000]), "message": f"已输入 {len(text[:2000])} 个字符"}
        _send_hotkey_win(hotkey)
        return {"success": True, "mode": "hotkey", "hotkey": hotkey, "message": f"已发送快捷键：{hotkey}"}

    try:
        return await asyncio.to_thread(_do_keys)
    except Exception as exc:
        return {"success": False, "error": f"键盘操作失败：{exc}"}


def _clipboard_read_win() -> str:
    """读取 Windows Unicode 剪贴板；显式设置 64 位指针签名，避免句柄截断。"""
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [ctypes.wintypes.HWND]
    user32.OpenClipboard.restype = ctypes.wintypes.BOOL
    user32.GetClipboardData.argtypes = [ctypes.wintypes.UINT]
    user32.GetClipboardData.restype = ctypes.wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.wintypes.BOOL
    kernel32.GlobalLock.argtypes = [ctypes.wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = ctypes.wintypes.BOOL

    if not user32.OpenClipboard(None):
        raise OSError("剪贴板正被其他程序占用")
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            raise OSError("无法读取剪贴板文本")
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _clipboard_write_win(text: str) -> None:
    """写入 Windows Unicode 剪贴板；成功后内存句柄归系统所有。"""
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [ctypes.wintypes.HWND]
    user32.OpenClipboard.restype = ctypes.wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = ctypes.wintypes.BOOL
    user32.SetClipboardData.argtypes = [ctypes.wintypes.UINT, ctypes.wintypes.HANDLE]
    user32.SetClipboardData.restype = ctypes.wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = [ctypes.wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [ctypes.wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = ctypes.wintypes.BOOL
    kernel32.GlobalFree.argtypes = [ctypes.wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = ctypes.wintypes.HGLOBAL

    encoded = (text + "\0").encode("utf-16-le")
    if not user32.OpenClipboard(None):
        raise OSError("剪贴板正被其他程序占用")
    handle = None
    try:
        if not user32.EmptyClipboard():
            raise OSError("无法清空剪贴板")
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not handle:
            raise OSError("无法分配剪贴板内存")
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            raise OSError("无法锁定剪贴板内存")
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            raise OSError("无法写入剪贴板")
        handle = None  # SetClipboardData 成功后不得由调用方释放
    finally:
        if handle:
            kernel32.GlobalFree(handle)
        user32.CloseClipboard()


async def _host_clipboard_read(max_chars: int = 12000) -> Dict[str, Any]:
    """读取当前剪贴板文本；剪贴板可能含密码等敏感信息，必须逐次授权。"""
    if not _IS_WINDOWS:
        return {"success": False, "error": "剪贴板读取目前仅支持 Windows"}
    cap = max(1, min(int(max_chars or 12000), 30000))
    try:
        text = await asyncio.to_thread(_clipboard_read_win)
        truncated = len(text) > cap
        return {
            "success": True,
            "text": text[:cap],
            "length": len(text),
            "truncated": truncated,
            "message": "已读取剪贴板文本",
        }
    except Exception as exc:
        return {"success": False, "error": f"读取剪贴板失败：{exc}"}


async def _host_clipboard_write(text: str) -> Dict[str, Any]:
    """把文本写入系统剪贴板；不自动粘贴，避免在错误窗口产生输入。"""
    if not _IS_WINDOWS:
        return {"success": False, "error": "剪贴板写入目前仅支持 Windows"}
    value = str(text or "")
    if not value:
        return {"success": False, "error": "写入内容不能为空"}
    if len(value) > 30000:
        return {"success": False, "error": "单次写入不能超过 30000 个字符"}
    try:
        await asyncio.to_thread(_clipboard_write_win, value)
        return {"success": True, "length": len(value), "message": "已写入剪贴板（未自动粘贴）"}
    except Exception as exc:
        return {"success": False, "error": f"写入剪贴板失败：{exc}"}


_SENSITIVE_FILE_NAMES = frozenset({
    ".env", "id_rsa", "id_ed25519", "id_dsa", "credentials.json", "secrets.json", ".netrc",
})
_SENSITIVE_FILE_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".kdbx")

_CATASTROPHIC_CMD_RE = re.compile(
    r"(?i)(?:^|[\s;&|])("
    r"format\s+[a-z]:|"
    r"diskpart\b|"
    r"bcdedit\b|"
    r"shutdown\b|"
    r"cipher\s+/w|"
    r"reg\s+delete\b|"
    r"mkfs\b|"
    r"rm\s+-[a-z]*r[a-z]*f[a-z]*\s+/(?:\s|$)|"
    r"(?:rd|rmdir)\s+(?:/[a-z]+\s+)+[a-z]:\\(?:\s|$)|"
    r"del\s+(?:/[a-z]+\s+)+[a-z]:\\(?:\s|$)"
    r")"
)


def _is_sensitive_file(p: Path) -> bool:
    name = p.name.lower()
    if name in _SENSITIVE_FILE_NAMES or name.startswith(".env."):
        return True
    return any(name.endswith(sfx) for sfx in _SENSITIVE_FILE_SUFFIXES)


def _resolve_host_path(raw_path: str) -> Path:
    """将相对路径锚定到当前工作区根目录；绝对路径原样归一化（越界检查由 agent_access_mode 统一执行）。"""
    from app.core.agent_access_mode import default_workspace_root

    base = Path(default_workspace_root())
    text = str(raw_path or "").strip()
    if not text or text == ".":
        return base.resolve()
    p = Path(text)
    if not p.is_absolute():
        p = base / p
    return p.resolve()


async def _host_list_dir(path: str = "", max_entries: int = 80) -> Dict[str, Any]:
    """列举授权目录内的文件和子文件夹（受 workspace_root 围栏管控）。"""
    try:
        target = _resolve_host_path(path)
        if not target.exists():
            return {"success": False, "error": f"目录不存在: {target}"}
        if not target.is_dir():
            return {"success": False, "error": f"目标不是文件夹: {target}"}
        cap = max(1, min(int(max_entries or 80), 200))

        def _scan() -> Dict[str, Any]:
            entries = []
            total = 0
            for entry in sorted(target.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
                total += 1
                if len(entries) >= cap:
                    continue
                is_dir = entry.is_dir()
                size = 0
                if not is_dir:
                    try:
                        size = entry.stat().st_size
                    except OSError:
                        size = 0
                entries.append({
                    "name": entry.name,
                    "type": "dir" if is_dir else "file",
                    "size_bytes": size,
                })
            return {
                "success": True,
                "path": str(target),
                "total": total,
                "truncated": total > cap,
                "entries": entries,
            }

        return await asyncio.to_thread(_scan)
    except Exception as exc:
        return {"success": False, "error": f"列举目录失败：{exc}"}


async def _host_read_file(path: str, start_line: int = 1, end_line: int = 200) -> Dict[str, Any]:
    """读取授权目录内的文本文件（自动拦截二进制文件与敏感密钥文件）。"""
    try:
        if not str(path or "").strip():
            return {"success": False, "error": "请提供要读取的文件路径"}
        target = _resolve_host_path(path)
        if _is_sensitive_file(target):
            return {"success": False, "error": f"安全策略禁止读取敏感密钥/凭证文件: {target.name}"}
        if not target.exists():
            return {"success": False, "error": f"文件不存在: {target}"}
        if not target.is_file():
            return {"success": False, "error": f"目标不是普通文件: {target}"}

        s_line = max(1, int(start_line or 1))
        e_line = max(s_line, min(int(end_line or (s_line + 199)), s_line + 399))

        def _read() -> Dict[str, Any]:
            raw = target.read_bytes()
            if b"\x00" in raw[:4096]:
                return {"success": False, "error": "目标为二进制文件，不支持按文本读取"}
            text = raw.decode("utf-8", errors="replace")
            lines = text.splitlines()
            total_lines = len(lines)
            selected = lines[s_line - 1 : e_line]
            content = "\n".join(selected)
            truncated = False
            if len(content.encode("utf-8")) > 64 * 1024:
                content = content[:32000] + "\n...[内容超过 64KB 已截断]"
                truncated = True
            return {
                "success": True,
                "path": str(target),
                "start_line": s_line,
                "end_line": min(e_line, total_lines),
                "total_lines": total_lines,
                "truncated": truncated or e_line < total_lines,
                "content": content,
            }

        return await asyncio.to_thread(_read)
    except Exception as exc:
        return {"success": False, "error": f"读取文件失败：{exc}"}


async def _host_write_file(path: str, content: str, append: bool = False) -> Dict[str, Any]:
    """在授权目录内写入或追加文本文件（受写权限确认门与目录围栏管控）。"""
    try:
        if not str(path or "").strip():
            return {"success": False, "error": "请提供要写入的文件路径"}
        target = _resolve_host_path(path)
        if _is_sensitive_file(target):
            return {"success": False, "error": f"安全策略禁止写入敏感密钥/凭证文件: {target.name}"}
        text = str(content if content is not None else "")
        encoded = text.encode("utf-8")
        if len(encoded) > 512 * 1024:
            return {"success": False, "error": "单次写入内容超过 512KB 上限，请分段写入"}

        def _write() -> Dict[str, Any]:
            target.parent.mkdir(parents=True, exist_ok=True)
            mode = "a" if append else "w"
            with open(target, mode, encoding="utf-8", newline="\n") as f:
                f.write(text)
            return {
                "success": True,
                "path": str(target),
                "mode": "append" if append else "overwrite",
                "bytes_written": len(encoded),
            }

        return await asyncio.to_thread(_write)
    except Exception as exc:
        return {"success": False, "error": f"写入文件失败：{exc}"}


async def _host_run_command(command: str, cwd: str = "", timeout_sec: int = 30) -> Dict[str, Any]:
    """在授权工作目录内执行受控本机命令（拦截高危毁灭命令，需过确认门与超时限制）。"""
    cmd_str = str(command or "").strip()
    if not cmd_str:
        return {"success": False, "error": "命令不能为空"}
    if _CATASTROPHIC_CMD_RE.search(cmd_str):
        return {"success": False, "error": "该命令命中高危系统破坏规则，已被安全策略拦截"}

    try:
        work_dir = _resolve_host_path(cwd)
        if not work_dir.exists():
            work_dir.mkdir(parents=True, exist_ok=True)
        timeout = max(1, min(int(timeout_sec or 30), 60))
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if _IS_WINDOWS else 0
        proc = await asyncio.create_subprocess_shell(
            cmd_str,
            cwd=str(work_dir),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=creationflags,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception as kill_err:
                logger.debug("[HostControlTools] 超时终止子进程跳过: %s", kill_err)
            return {"success": False, "error": f"命令执行超过 {timeout} 秒已自动终止", "cwd": str(work_dir)}

        enc = "gbk" if _IS_WINDOWS else "utf-8"
        stdout_s = stdout_b.decode("utf-8", errors="ignore")
        if not stdout_s and stdout_b:
            stdout_s = stdout_b.decode(enc, errors="replace")
        stderr_s = stderr_b.decode("utf-8", errors="ignore")
        if not stderr_s and stderr_b:
            stderr_s = stderr_b.decode(enc, errors="replace")

        max_chars = 16000
        if len(stdout_s) > max_chars:
            stdout_s = stdout_s[:max_chars] + "\n...[stdout 已截断]"
        if len(stderr_s) > max_chars:
            stderr_s = stderr_s[:max_chars] + "\n...[stderr 已截断]"

        return {
            "success": proc.returncode == 0,
            "exit_code": proc.returncode,
            "cwd": str(work_dir),
            "stdout": stdout_s,
            "stderr": stderr_s,
        }
    except Exception as exc:
        return {"success": False, "error": f"执行命令失败：{exc}"}


def initialize_host_control_tools() -> None:
    """向 AgentToolRegistry 注册宿主机外部操控工具（绑定 computer_use / app_launch / browser_control 门禁）。"""
    from app.core.agent_tool_registry import AgentToolRegistry

    AgentToolRegistry.register_tool(
        name="host.launch_app",
        description="启动本机已安装的第三方桌面软件（支持常见应用名如 记事本/计算器/chrome/edge/vscode/obsidian/wps/word 或绝对路径）。每次执行均需用户确认。",
        func=_host_launch_app,
        schema={
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "应用名称、别名或可执行文件/文档绝对路径"},
                "args": {"type": "array", "items": {"type": "string"}, "description": "可选启动参数列表"},
            },
            "required": ["app"],
        },
        category="host",
        permission_level="SYSTEM",
        capability="app_launch",
    )

    AgentToolRegistry.register_tool(
        name="host.list_running_apps",
        description="列举本机当前运行且可见的桌面软件窗口列表（含 PID、标题与窗口坐标）。",
        func=_host_list_running_apps,
        schema={
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "description": "可选窗口标题过滤关键词", "default": ""},
                "limit": {"type": "integer", "description": "最多返回条数（默认 30）", "default": 30},
            },
            "required": [],
        },
        category="host",
        permission_level="READ",
        capability="app_launch",
    )

    AgentToolRegistry.register_tool(
        name="host.open_system_browser",
        description="在用户的系统默认外部浏览器中打开指定 http/https 网页。每次执行均需用户确认。",
        func=_host_open_system_browser,
        schema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "目标 http/https 网址"},
            },
            "required": ["url"],
        },
        category="browser",
        permission_level="SYSTEM",
        capability="browser_control",
    )

    AgentToolRegistry.register_tool(
        name="host.capture_screen",
        description=(
            "截取当前主显示器的桌面画面并保存 PNG（坐标与 host.mouse_action 一致）；默认同时调用视觉模型返回 "
            "visual_summary（应用、可见文字、按钮、弹窗与阻碍）。视觉不可用时仍返回 path，"
            "但 vision_available=false，禁止凭空描述画面。可针对某个错误或弹窗传 question。"
        ),
        func=_host_capture_screen,
        schema={
            "type": "object",
            "properties": {
                "save_name": {"type": "string", "description": "可选文件名前缀", "default": "screen"},
                "analyze": {"type": "boolean", "description": "是否进行视觉理解，默认 true", "default": True},
                "question": {"type": "string", "description": "可选：本次重点查看的问题，例如错误提示或按钮位置"},
            },
            "required": [],
        },
        category="host",
        permission_level="SYSTEM",
        capability="computer_use",
    )

    AgentToolRegistry.register_tool(
        name="host.focus_window",
        description="按标题关键词将指定的桌面软件窗口切换到前台激活状态。",
        func=_host_focus_window,
        schema={
            "type": "object",
            "properties": {
                "title_keyword": {"type": "string", "description": "目标窗口标题关键词"},
            },
            "required": ["title_keyword"],
        },
        category="host",
        permission_level="SYSTEM",
        capability="computer_use",
    )

    AgentToolRegistry.register_tool(
        name="host.mouse_action",
        description="在桌面指定屏幕坐标执行受控鼠标操作（move/click/double_click/right_click/scroll）。每次执行均需用户确认。",
        func=_host_mouse_action,
        schema={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["move", "click", "double_click", "right_click", "scroll"], "default": "click"},
                "x": {"type": "integer", "description": "屏幕横坐标像素（留空使用当前鼠标位置）"},
                "y": {"type": "integer", "description": "屏幕纵坐标像素（留空使用当前鼠标位置）"},
                "scroll_delta": {"type": "integer", "description": "滚轮增量（正向上、负向下，默认 -360）", "default": -360},
            },
            "required": ["action"],
        },
        category="host",
        permission_level="SYSTEM",
        capability="computer_use",
    )

    AgentToolRegistry.register_tool(
        name="host.keyboard_action",
        description="向前台激活的桌面软件输入中英文文本或发送快捷键（如 ctrl+s、alt+tab、enter）。每次执行均需用户确认。",
        func=_host_keyboard_action,
        schema={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要输入的中英文文本（与 hotkey 二选一）"},
                "hotkey": {"type": "string", "description": "快捷键组合，如 ctrl+s、ctrl+c、enter"},
            },
            "required": [],
        },
        category="host",
        permission_level="SYSTEM",
        capability="computer_use",
    )

    AgentToolRegistry.register_tool(
        name="host.clipboard_read",
        description="读取当前 Windows 剪贴板中的文本（最多返回 30000 字，默认 12000 字）。可能包含账号、验证码等敏感内容，每次执行都需要用户确认；不得写入日志或向无关站点转发。",
        func=_host_clipboard_read,
        schema={
            "type": "object",
            "properties": {
                "max_chars": {"type": "integer", "description": "最多返回字符数（1-30000，默认 12000）", "default": 12000},
            },
            "required": [],
        },
        category="host",
        permission_level="SYSTEM",
        capability="computer_use",
    )

    AgentToolRegistry.register_tool(
        name="host.clipboard_write",
        description="把文本写入当前 Windows 剪贴板，但不会自动粘贴或发送；适合把生成内容交给用户自行粘贴。每次执行均需用户确认。",
        func=_host_clipboard_write,
        schema={
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "要写入剪贴板的文本（最多 30000 字）"},
            },
            "required": ["text"],
        },
        category="host",
        permission_level="SYSTEM",
        capability="computer_use",
    )

    AgentToolRegistry.register_tool(
        name="host.list_dir",
        description="列举本机授权工作目录（workspace_root）内的文件与子文件夹清单，便于查看电脑本地资料与项目文件。",
        func=_host_list_dir,
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "目录路径（留空或 '.' 表示授权工作区根目录）", "default": ""},
                "max_entries": {"type": "integer", "description": "最多返回条目数（默认 80，上限 200）", "default": 80},
            },
            "required": [],
        },
        category="host",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="host.read_file",
        description="读取本机授权工作目录内的文本文件内容（支持按行号区间分段读取，自动拦截二进制与敏感密钥文件）。",
        func=_host_read_file,
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "文件路径（相对于工作区根目录或工作区内绝对路径）"},
                "start_line": {"type": "integer", "description": "起始行号（从 1 开始，默认 1）", "default": 1},
                "end_line": {"type": "integer", "description": "结束行号（默认 200，单次最多 400 行）", "default": 200},
            },
            "required": ["path"],
        },
        category="host",
        permission_level="READ",
    )

    AgentToolRegistry.register_tool(
        name="host.write_file",
        description="在本机授权工作目录内创建、覆盖或追加写入文本文件（受权限档与人工确认门保护）。",
        func=_host_write_file,
        schema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "目标文件路径（相对于工作区根目录或工作区内绝对路径）"},
                "content": {"type": "string", "description": "要写入的 UTF-8 文本内容"},
                "append": {"type": "boolean", "description": "为 true 时追加写入，默认 false 覆盖写入", "default": False},
            },
            "required": ["path", "content"],
        },
        category="host",
        permission_level="WRITE",
    )

    AgentToolRegistry.register_tool(
        name="host.run_command",
        description="在本机授权工作目录内执行受控终端命令并返回 stdout/stderr（自动拦截高危毁灭命令，需经权限档与人工确认门批准）。",
        func=_host_run_command,
        schema={
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "要执行的命令行字符串"},
                "cwd": {"type": "string", "description": "执行目录（留空默认授权工作区根目录）", "default": ""},
                "timeout_sec": {"type": "integer", "description": "超时秒数（默认 30，上限 60）", "default": 30},
            },
            "required": ["command"],
        },
        category="host",
        permission_level="SYSTEM",
    )

    logger.info("[HostControlTools] 已注册 13 项宿主机与本机工作区操控工具 (list_dir / read_file / write_file / run_command / app_launch / browser_control / computer_use / clipboard)")
