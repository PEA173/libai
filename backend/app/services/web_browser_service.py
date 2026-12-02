"""
web_browser_service.py — 内置浏览器引擎（Playwright + CDP 屏幕流）

为什么不用 iframe
----------------
绝大多数站点会带 `X-Frame-Options: DENY/SAMEORIGIN` 或
`Content-Security-Policy: frame-ancestors`，iframe 加载它们只会得到一块空白，
用户在地址栏输对了网址却「什么都没发生」——这正是「像浏览器一样」要消灭的体验。

iframe 层面无解（响应头是目标站发的，前端改不了；「用后端代理剥头」能让 HTML 过，
但站点 JS 里的绝对 URL、跨域 XHR、CSP 校验仍会连环失败）。

所以这里起一个**真浏览器**（Playwright/Chromium），把它当成一块显示屏：
  - 后端把页面渲染成 JPEG 帧（CDP `Page.startScreencast`），经 WebSocket 推给前端；
  - 前端把帧画到 `<canvas>`，鼠标/键盘事件反向送回后端驱动那个真页面。
真实浏览器不受 X-Frame-Options 约束（那只是「别人把我塞进 iframe 时」的策略），
于是 Google / 文档站 / 银行都能正常打开。

代价与边界（写在这里免得日后误判）：
  - 这是**渲染流**不是 DOM：前端拿不到页面结构，所以页面内 JS 注入的功能
    （收藏夹扩展、跨页 localStorage 共享）不做，也不该假装能做。
  - 登录态在 Chromium 的用户目录里，与本软件其它部分隔离（不共享 Cookie）。
  - 无头模式渲染：站点若按 headless 做风控会看到异常，这是已知取舍。
"""

from __future__ import annotations

import asyncio
import base64
import glob
import json
import logging
import os
import shutil
import socket
import subprocess
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional
from urllib.parse import urlparse

from app.core import locality as _locality
from app.core import paths as _paths

logger = logging.getLogger(__name__)

# 会话闲置回收：页面开着不动也算活着，但不能让内存无限涨
SESSION_IDLE_TTL_S = 1800.0
# 同一时间最多几个标签页真的开着浏览器页（超出的排队启动）
MAX_SESSIONS = 12
# 导航超时：卡住的站点别把用户永远吊着
NAV_TIMEOUT_MS = 30_000
# 允许导航的协议（拦掉 file:// 与 data: —— 前者能读本机文件，后者能跑内联脚本）
ALLOWED_SCHEMES = ("http", "https")

# 桌面版 UA：不给 headless 默认 UA，否则一半站点直接拒绝
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)

VIEWPORT = {"width": 1440, "height": 900}

# 视口尺寸上下限：前端容器多大，视口就该多大（窗口自适应），
# 但不能让它被拖成 0 或无限大——0 会让 CDP 覆盖报错，无限大吃内存。
MIN_VIEWPORT = (320, 240)
MAX_VIEWPORT = (3840, 2160)

# 屏幕流的像素密度倍数（位图尺寸 = 视口 CSS 尺寸 × 本参数）。
#
# 密度只能来自启动参数，覆盖里的 deviceScaleFactor 无效（本机逐一实测，别改回去）：
#   headless 下 CDP `Page.startScreencast` 的输出尺寸 = **视口 CSS 尺寸 × 本参数**。
#   视口 CSS 尺寸由 `Emulation.setDeviceMetricsOverride` 的 width/height 决定
#   （见 `_apply_viewport`）；而它、以及 `new_context(device_scale_factor=)` 里的
#   deviceScaleFactor 都**不会**让位图变密 —— 只有 `--force-device-scale-factor=N`
#   能把帧拉到 N 倍。N 允许小数（1.25 / 1.5 都实测可用，帧确实按 N 倍出）。
#
# 取值 = **屏幕 DPR 本身**（2026-10-07 本机实测，别改回「1/2 两档」，设置页也已删除）：
#   「位图 1:1 贴合屏幕像素」才是超清，而它同时是每帧最省的方案 ——
#     · 密度 > DPR：位图比屏幕能显示的像素多，显示时要降采样，文字被抹糊，
#                   且白渲染 2 倍多的像素。本机 DPR=1.25 的屏跑 2x：
#                   位图 2546×1280 → 显示压回 1592×800，实测 27.7fps。
#     · 密度 < DPR：位图比屏幕像素少 → 显示时放大，直接发虚。
#     · 密度 = DPR：位图 1592×800 = 屏幕像素，最清晰且最省，实测 59.4fps。
#   也就是说换成本机推荐值，帧率翻倍、清晰度还更高 —— 两个目标不冲突。
#
# 出厂默认：前端还没上报 DPR 时先按 1.0 起（此时位图 = CSS 尺寸，标准屏不亏），
# 上报后由 `report_screen` 触发换密度（无标签页则静默重启，有标签页则挂起）。
RENDER_SCALE = 1.0
# 密度上下限：低于 1 是把位图缩到 CSS 尺寸以下（必糊），高于 3 在 4 屏上会到
# 11MP 一帧、软件光栅化扛不住，到顶就截断（屏幕上多出来的像素也显示不出来）。
MIN_RENDER_SCALE = 1.0
MAX_RENDER_SCALE = 3.0

# 上一次前端上报的屏幕 DPR：下次启动直接按它定密度，免得每次开机都要重启一次内核。
SCREEN_DPR_SETTING_KEY = "browser_screen_dpr"

# screencast 的 JPEG 质量。
#
# 这是**质量↔帧率的硬权衡**，取值由本机实测矩阵定（2026-10-07，密度=1.25、
# 1592×800 位图、裸 CDP 直连、滚动 5s）：
#     q=85 → 59.4fps，单帧 160KB
#     q=90 → 35.3fps，单帧 192KB
#     q=95 → 34.4fps，单帧 259KB
# 即 85→90 之间有一道断崖（编码成本随质量超线性上涨），再往上换不到多少画质、
# 却要赔掉四成帧率。85 正好卡在断崖前：文字边缘干净，且稳在 60Hz vsync 上限。
#
# 注意别拿「冲 120fps 每帧 < 8.3ms」当依据调这个数：帧率瓶颈不在编码质量上，
# 解除 vsync 反而实测掉到 34~35fps（理由见本文件「不要加 --disable-frame-rate-limit」）。
SCREENCAST_QUALITY = 85

# 在飞的输入注入上限（背压窗口）。一次 CDP 输入注入往返实测约 20ms，若在泵里
# 逐条 await，注入速率被锁在 ~50 条/秒 —— 用户滚动时交付帧率只有 30fps（实测）。
# 改成「发出去就返回」后，注入速率回到输入产生速率；窗口只用来防止无限堆积。
MAX_INFLIGHT_INPUT = 4

# ⚠️ 不要加 `--disable-frame-rate-limit` / `--disable-gpu-vsync` 来「解除 60fps 上限」。
#
# 本机实测（2026-10-05，rAF 动画 + 数 CDP 帧）：
#   加了解限参数后 1x 反而从 58fps 掉到 37fps、延迟从 31ms 涨到 63ms。
# 原因：headless 是**纯软件光栅化**，解限后页面 rAF 跑满，CPU 被布局/绘制/JPEG
# 编码吃光，每帧变慢 → 交付帧数不升反降。60Hz vsync 在这里起的是「节流器」作用，
# 不是单纯的天花板。所以帧率上限保持系统默认，靠「降每帧成本」而不是「解限」提速。


# ---------------------------------------------------------------- 浏览数据落点（T-192）
#
# 审计 A5 + C6：内置浏览器存下来的登录状态（cookie / 本地存储）必须落在**软件目录内**，
# 而这个目录**禁止备份、禁止打包**（里面就是番茄/起点等站点的登录凭据）。
#
# 改前是 `tempfile.mkdtemp(prefix="lzh_chrome_")` —— 落在 %TEMP% 里，两个毛病：
#   1. 每次启动都是新目录 ⇒ 关一次软件就丢一次登录状态，用户得反复登录；
#   2. %TEMP% 会被清理工具整体清空 ⇒ 某天开机登录没了，且没有任何提示。
# 现在落在 `paths.browser_profile_dir()`（= DATA_DIR / "browser-profile"）下的槽位目录，
# 跨重启复用。代价是一旦被拷走就等于把账号交出去，所以：
#   · 每个槽位自带 DO-NOT-BACKUP.txt（每次启动前校验并重写）；
#   · backup_data.py 的 EXCLUDE_DIRS 与 .gitignore 都显式排除；
#   · 提供一键清除（clear_profile_dirs / WebBrowserService.clear_browser_data）。
# 排除清单的真源：docs/audit/t192-browser-data-locality.md。
#
# 落点一律**调用时**取 paths 的 module 属性（paths.browser_profile_dir()），
# 禁止 from-import 常量 —— 否则 monkeypatch.setattr(paths, "DATA_DIR", tmp) 改不走。

# 默认槽位：全站共用一个 profile = 共享 cookie / 登录态（与 _new_context 的取舍一致）
DEFAULT_PROFILE_SLOT = "default"
# 标记文件名与内容：内容里必须写明「禁止备份 / 禁止打包」，且给出可照抄的排除行
DO_NOT_BACKUP_NAME = "DO-NOT-BACKUP.txt"
DO_NOT_BACKUP_TEXT = """\
【本目录禁止备份 / 禁止打包 / 禁止入库】

这里存的是内置浏览器的「浏览数据」：番茄小说、起点等站点的登录状态（Cookie、
本地存储、缓存）。拿到这个目录，就等于拿到了这些网站的登录身份。

所以：
  1. 禁止备份：备份脚本（backup_data.py）的 EXCLUDE_DIRS 已把它排除；
  2. 禁止打包：做安装包 / 便携版 / 上传同步时必须排除
     backend/data/browser-profile/**
  3. 禁止入库：.gitignore 已忽略 backend/data/browser-profile/。

要这些登录状态就在软件里重新登录一次，不要靠拷贝目录；想清掉它，用
「设置 → 通用 → 浏览数据 → 清除浏览数据」。

（本文件由软件在启动内核前自动重写，手工改它没有用。）
"""
# 「每次关闭即清除」的开关键（默认关：关着才保留登录状态）
CLEAR_ON_CLOSE_SETTING_KEY = "browser_clear_on_close"
# 僵尸槽位：超过这么久没被内核用过的目录在启动时回收
PROFILE_ZOMBIE_TTL_DAYS = 30
_MIB = 1048576
_SAFE_SLOT_MAX = 64


def _sanitize_slot(slot: Any) -> str:
    """把槽位名净化成**只能落在一层目录里**的名字。

    只保留字母/数字/`-`/`_`，其余一律折成 `-`：于是
    `ensure_profile_dir("../../evil slot")` 得到的是 `<profile 根>/evil-slot`，
    `..` 与盘符带不出软件目录（test_a2_slot_name_cannot_escape_software_dir）。
    """
    text = str(slot or "").strip().replace("\\", "/")
    name = text.rsplit("/", 1)[-1]  # 砍掉路径前缀：../ 与 C:/ 都只剩最后一段
    kept: List[str] = []
    for ch in name:
        if ch.isalnum() or ch in "-_":
            kept.append(ch)
        elif not kept or kept[-1] != "-":
            kept.append("-")  # 连续的非法字符折成一个 -
    cleaned = "".join(kept).strip("-_")
    return cleaned[:_SAFE_SLOT_MAX] or DEFAULT_PROFILE_SLOT


def browser_profile_root() -> Path:
    """浏览数据根目录（软件目录内）。调用时取 paths 的 module 属性，禁止 from-import。"""
    return _paths.browser_profile_dir()


def profile_dir_for(slot: str = DEFAULT_PROFILE_SLOT) -> Path:
    """某个槽位的浏览数据目录（**不建目录**，纯路径）。"""
    return browser_profile_root() / _sanitize_slot(slot)


def _write_do_not_backup(directory: Path) -> None:
    """写/修「禁止备份」标记。幂等：内容被改坏会被重写回原文，不会被一次误编辑废掉。"""
    marker = directory / DO_NOT_BACKUP_NAME
    try:
        if marker.is_file() and marker.read_text(encoding="utf-8") == DO_NOT_BACKUP_TEXT:
            return
    except OSError as exc:
        # 读不到（被占用/编码坏了）就走重写，不要因为一次读失败就跳过标记
        logger.debug("[WebBrowser] 读取禁止备份标记失败（重写）: %s", exc)
    try:
        marker.write_text(DO_NOT_BACKUP_TEXT, encoding="utf-8")
    except OSError as exc:
        logger.warning("[WebBrowser] 写入禁止备份标记失败（%s）: %s", marker, exc)


def ensure_profile_dir(slot: str = DEFAULT_PROFILE_SLOT) -> Path:
    """建好某个槽位的浏览数据目录（含禁止备份标记）并返回它。

    内核启动前必经此处：既保证落点在软件目录内，也保证标记文件在位。
    """
    directory = profile_dir_for(slot)
    directory.mkdir(parents=True, exist_ok=True)
    _write_do_not_backup(directory)
    return directory


def profile_slot_dirs() -> List[Path]:
    """列出浏览数据根下的所有槽位目录（报告与清理用；根不存在 = 空）。"""
    root = browser_profile_root()
    try:
        if not root.is_dir():
            return []
        return sorted(p for p in root.iterdir() if p.is_dir())
    except OSError as exc:
        logger.warning("[WebBrowser] 读取浏览数据目录失败（%s）: %s", root, exc)
        return []


def _dir_size(directory: Path) -> int:
    """目录内所有文件的真实字节数（占用统计与「释放多少」都只能用真实数字）。"""
    total = 0
    for path in Path(directory).rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue  # 正在被内核改写的文件读不到大小，不参与统计
    return total


def browser_data_stats() -> Dict[str, Any]:
    """浏览数据占用：几处槽位、多少字节、多少 MB（全部真实读取）。"""
    slots = profile_slot_dirs()
    total = sum(_dir_size(slot) for slot in slots)
    return {"sessions": len(slots), "bytes": total, "mb": round(total / _MIB, 2)}


def _remove_tree(directory: Any) -> bool:
    """删掉一个目录，返回**是否真的删掉了**。

    Windows 上内核句柄还没松时会在这里失败 —— 那时必须如实返回 False，
    让上层报「仍有 N 处被占用」，绝不能 ignore_errors=True 假装清干净了。
    """
    target = Path(directory)
    try:
        shutil.rmtree(target)
    except OSError as exc:
        logger.warning("[WebBrowser] 删除浏览数据目录失败（%s）: %s", target, exc)
    return not target.exists()


def clear_profile_dirs(slots: Optional[List[str]] = None) -> Dict[str, Any]:
    """清除浏览数据目录（不传 slots = 全清），返回真实清掉的处数与字节数。

    删不掉的槽位进 failed（带名字与 MB），此时 ok=False —— 中性失败，不假成功。
    """
    targets = profile_slot_dirs()
    if slots:
        wanted = {_sanitize_slot(s) for s in slots}
        targets = [d for d in targets if d.name in wanted]
    cleared = 0
    freed = 0
    failed: List[Dict[str, Any]] = []
    for slot in targets:
        size = _dir_size(slot)
        if _remove_tree(slot):
            cleared += 1
            freed += size
        else:
            failed.append(
                {
                    "name": slot.name,
                    "bytes": size,
                    "mb": round(size / _MIB, 2),
                    "reason": "仍被占用或权限不足",
                }
            )
    return {
        "ok": not failed,
        "cleared": cleared,
        "freed_bytes": freed,
        "freed_mb": round(freed / _MIB, 2),
        "failed": failed,
        "sessions": len(targets),
    }


def sweep_zombie_profiles(ttl_days: float = PROFILE_ZOMBIE_TTL_DAYS) -> Dict[str, Any]:
    """回收超过 ttl_days 没用过的槽位目录（启动时调用），返回名字与释放字节数。

    为什么要它：profile 目录现在跨重启复用，一旦某次内核崩溃换了槽位/用户弃用，
    目录会永久留着 —— 而它不是业务数据，攒着只涨备份体积与凭据面。
    """
    removed: List[str] = []
    freed = 0
    now = time.time()
    for slot in profile_slot_dirs():
        try:
            last_used = slot.stat().st_mtime
        except OSError as exc:
            logger.debug("[WebBrowser] 读取槽位时间失败（%s）: %s", slot, exc)
            continue
        idle_days = (now - last_used) / 86400
        if idle_days < ttl_days:
            continue
        size = _dir_size(slot)
        if _remove_tree(slot):
            removed.append(slot.name)
            freed += size
            logger.info(
                "[WebBrowser] 回收僵尸浏览数据目录 %s（%d 天未用，释放 %.2f MB）",
                slot.name,
                int(idle_days),
                size / _MIB,
            )
        else:
            logger.warning("[WebBrowser] 僵尸浏览数据目录回收失败（仍被占用）: %s", slot.name)
    return {"removed": removed, "freed_bytes": freed}


def _to_float(raw: Any) -> float:
    """把脏值（None / 空串 / 非数字）一律折成 0.0，避免解析失败把策略带偏。"""
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 0.0


def resolve_render_scale(dpr: Any) -> float:
    """把屏幕 DPR 解析成实际渲染密度 —— **密度 = DPR 本身**，两端截断。

    纯函数（不碰实例状态），策略只有这一条，钉在这里供调用方与测试共用：
      - 位图 1:1 贴合屏幕像素才是超清，而它同时是每帧最省的（理由与实测数据见
        RENDER_SCALE 上方注释：本机 DPR 1.25 跑 2x 是 27.7fps 且发糊，跑 1.25x
        是 59.4fps 且最锐）；
      - 没上报过（脏值 / 0）退回 1.0：位图 = CSS 尺寸，标准屏 1:1 不亏；
      - 超出 [MIN, MAX] 截断：缩到 CSS 以下必糊，超过 3 倍一帧 11MP 软件光栅扛不住。
    """
    d = _to_float(dpr)
    if d <= 0:
        return MIN_RENDER_SCALE
    return max(MIN_RENDER_SCALE, min(MAX_RENDER_SCALE, d))


# 预热页池大小：new_page() 本身要 100~300ms（要拉起一次渲染进程），
# 冷启动时用户点「+」的体感全花在这。开机预热先建好 N 个空白页，
# create_session 直接取现成的，把「开新标签」压到取对象的耗时。
# 取 2 是因为它同时决定常驻内存（每个空白页约 30~60MB），够覆盖「连开两个标签」的手速。
POOL_SIZE = 2

# 新标签页的「真实」URL（由 context.route 拦截并提供内容）。
#
# 为什么不能再用 page.set_content（本机实测，别改回去）：
#   set_content 写的是浏览器的**初始空文档**，它的历史条目就是 about:blank 且
#   **不带任何内容**。用户从新标签页点进某个网站再按后退，浏览器回到 about:blank，
#   得到的是一片纯白（实测 body_len=39、无磁贴、无标题）——这就是「点回退极容易
#   白屏」。做成一个真实 URL 后，历史条目自带内容，后退/前进都能恢复（实测
#   back→has_ntp=True、forward→has_second=True）。
#
# 域名用 .local 且不解析：请求由 route 直接 fulfill，不出网、不需要证书。
NEW_TAB_URL = "https://newtab.lizuihaoshi.local/"

# 新标签页内容。
#
# 为什么由后端出 HTML：内容区是一块 canvas，显示的是远端 Chromium 的渲染结果，
# 前端画什么都进不了画面。空白 about:blank 会让人以为「打开失败」，所以起始页
# 必须是那个页面自己的内容——照 Chrome / Edge 的新标签页做：搜索框 + 常用网站。
# 搜索框是真的 <form action=bing>：回车由 Chromium 自己提交，走的是真导航，
# 不经过前端的地址栏逻辑，因此这里不依赖任何前端代码。
#
# ⚠️ 下面这份磁贴是**写死的出厂默认**，而用户实际看到的新标签页是前端的
# NewTabInstant（BrowserEngine 的 showInstantNewTab 让它常驻盖在这张页面之上）。
# 所以：常用网站在侧栏编辑后，改动只体现在前端那份里，这里不会跟着变——这是**有意的**。
# 前端那张盖得住的前提是「只要 state 显示在空白页上就接管」（含点了主页回到
# about:blank 的情况）。别把 showInstantNewTab 改回依赖 firstFrame，也别删掉
# `state !== null || !initialUrl` 这半句：那样一来这张页面就会露出来，
# 用户会看到自己刚删掉的网站又回来了（2026-10-14 加常用网站编辑时定的）。
NEW_TAB_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>新标签页</title>
<style>
  :root { color-scheme: light dark; }
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; }
  body {
    font-family: "Microsoft YaHei", "PingFang SC", "Segoe UI", system-ui, -apple-system, sans-serif;
    background: #ffffff; color: #202124;
    display: flex; align-items: center; justify-content: center;
    -webkit-font-smoothing: antialiased; overflow: hidden;
  }
  .ntp { width: min(680px, 84vw); text-align: center; }
  form {
    display: flex; align-items: center; gap: 10px; height: 48px; padding: 0 18px;
    background: #f1f3f4; border: 1px solid transparent; border-radius: 999px;
  }
  form:focus-within { background: #fff; border-color: #dadce0; box-shadow: 0 1px 6px rgba(32,33,36,.18); }
  form svg { flex: none; opacity: .5; }
  input { flex: 1; min-width: 0; height: 100%; border: 0; outline: 0; background: transparent; font-size: 15px; color: inherit; }
  input::placeholder { color: #80868b; }
  .tiles { margin-top: 34px; display: grid; grid-template-columns: repeat(auto-fill, minmax(88px, 1fr)); gap: 18px 10px; }
  a.tile { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 8px 4px; border-radius: 12px; text-decoration: none; color: inherit; }
  a.tile:hover { background: rgba(60,64,67,.08); }
  .ico { width: 40px; height: 40px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 17px; font-weight: 600; color: #fff; }
  .name { font-size: 12px; color: #5f6368; }
  .hint { margin-top: 30px; font-size: 12px; color: #9aa0a6; }
  @media (prefers-color-scheme: dark) {
    body { background: #202124; color: #e8eaed; }
    form { background: #303134; }
    form:focus-within { background: #3c4043; border-color: #5f6368; box-shadow: none; }
    a.tile:hover { background: rgba(232,234,237,.1); }
    .name { color: #9aa0a6; }
  }
</style>
</head>
<body>
  <main class="ntp">
    <form action="https://www.bing.com/search" method="get">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"></circle><line x1="16.5" y1="16.5" x2="21" y2="21"></line></svg>
      <input name="q" type="text" placeholder="搜索或输入网址" autocomplete="off">
    </form>
    <nav class="tiles">
      <a class="tile" href="https://www.baidu.com"><span class="ico" style="background:#2932e1">百</span><span class="name">百度</span></a>
      <a class="tile" href="https://www.zhihu.com"><span class="ico" style="background:#0084ff">知</span><span class="name">知乎</span></a>
      <a class="tile" href="https://www.bilibili.com"><span class="ico" style="background:#fb7299">哔</span><span class="name">哔哩哔哩</span></a>
      <a class="tile" href="https://weibo.com"><span class="ico" style="background:#e6162d">微</span><span class="name">微博</span></a>
      <a class="tile" href="https://fanqienovel.com"><span class="ico" style="background:#ff6a00">番</span><span class="name">番茄小说</span></a>
      <a class="tile" href="https://www.qidian.com"><span class="ico" style="background:#c62f2f">起</span><span class="name">起点中文</span></a>
      <a class="tile" href="https://www.douban.com"><span class="ico" style="background:#2e963d">豆</span><span class="name">豆瓣</span></a>
      <a class="tile" href="https://github.com"><span class="ico" style="background:#24292e">G</span><span class="name">GitHub</span></a>
    </nav>
    <p class="hint">输入网址直接访问，输入关键词用必应搜索</p>
  </main>
</body>
</html>
"""


def clamp_viewport(width: Any, height: Any) -> Dict[str, int]:
    """把前端报来的容器尺寸收敛到可用区间（非数字一律退回默认值）。"""
    try:
        w = int(width)
        h = int(height)
    except (TypeError, ValueError):
        w, h = VIEWPORT["width"], VIEWPORT["height"]
    return {
        "width": max(MIN_VIEWPORT[0], min(MAX_VIEWPORT[0], w)),
        "height": max(MIN_VIEWPORT[1], min(MAX_VIEWPORT[1], h)),
    }


class BrowserUnavailable(RuntimeError):
    """一个可用的浏览器内核都找不到 —— 明确告诉用户怎么办，不要静默失败。"""


# ---------------------------------------------------------------- 直连 CDP
#
# **为什么必须直连 Chrome，而不是用 Playwright 的 CDPSession**（本机实测，别改回去）：
# Playwright 的 CDP 走 Chrome → Node 驱动 → Python 双跳，一次 `screencastFrameAck`
# 往返实测 **32ms**；而 screencast 是「收到 ack 才给下一帧」的流控，这个往返就是
# 帧率硬上限（≈31fps）。同一台机器、同一个页面，直连 Chrome 的 WebSocket 后
# ack 往返降到 **0.2ms**，浏览器立刻回到它原生的 16.6ms/帧（60fps）节奏。
# 输入注入同理：Playwright 的 `page.mouse` 也走这条 Node 管道，单次 ~16-20ms。
#
# 代价：内核必须**自己拉起**（带 `--remote-debugging-port=`），Playwright 只负责
# `connect_over_cdp` 接管页面/上下文管理。拿不到端口就只能退回 Playwright 转发
# （见 `_launch_any_browser` 的兜底分支），功能可用但帧率回到 ~45fps。


class DirectCdpSession:
    """直连 Chrome 的页级 CDP 会话 —— 与 Playwright `CDPSession` 同形（`send`/`on`）。

    同形是刻意为之：调用点（`_apply_viewport` / `start_stream` / 输入注入）一行不用改，
    换掉的只是「底下这条管道」。
    """

    def __init__(self, conn: "CdpConnection", session_id: str) -> None:
        self._conn = conn
        self.session_id = session_id
        self._handlers: Dict[str, list] = {}

    def on(self, event: str, handler: Any) -> None:
        self._handlers.setdefault(event, []).append(handler)

    async def send(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return await self._conn.call(method, params, session=self.session_id)

    async def detach(self) -> None:
        """从目标上摘掉本会话（关标签页时调用，别让 `_sessions` 越积越多）。"""
        self._conn._sessions.pop(self.session_id, None)
        self._handlers.clear()
        try:
            await self._conn.call("Target.detachFromTarget", {"sessionId": self.session_id})
        except Exception as exc:
            logger.debug("[WebBrowser] CDP 会话 detach 异常: %s", exc)

    def _emit(self, event: str, params: Dict[str, Any]) -> None:
        for handler in list(self._handlers.get(event, [])):
            try:
                result = handler(params)
                if asyncio.iscoroutine(result):
                    asyncio.create_task(result)
            except Exception as exc:
                # 单个订阅者出错不能连累别的 handler（与 Playwright 行为一致）
                logger.debug("[WebBrowser] CDP 事件回调异常(%s): %s", event, exc)


class CdpConnection:
    """一条到 Chrome DevTools 的原始 WebSocket；在其上承载多个页级会话。"""

    def __init__(self, ws_url: str) -> None:
        self._ws_url = ws_url
        self._ws: Any = None
        self._id = 0
        self._pending: Dict[int, asyncio.Future] = {}
        self._sessions: Dict[str, DirectCdpSession] = {}
        self._reader: Any = None

    async def start(self) -> None:
        import websockets

        # max_size=None：单帧 JPEG（base64 后可达数百 KB）远超默认 1MB 上限时会被截断
        # ping_interval=None：CDP 高频通信下没必要再叠一层心跳
        self._ws = await websockets.connect(
            self._ws_url, max_size=None, ping_interval=None
        )
        self._reader = asyncio.create_task(self._read_loop())

    async def _read_loop(self) -> None:
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                if "id" in msg:
                    fut = self._pending.pop(msg.get("id"), None)
                    if fut is not None and not fut.done():
                        err = msg.get("error")
                        if err:
                            fut.set_exception(RuntimeError(f"CDP {err.get('message')}"))
                        else:
                            fut.set_result(msg.get("result") or {})
                    continue
                sess = self._sessions.get(msg.get("sessionId"))
                if sess is not None and "method" in msg:
                    sess._emit(msg["method"], msg.get("params") or {})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("[WebBrowser] CDP 连接读取结束: %s", exc)
        finally:
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(RuntimeError("CDP 连接已关闭"))
            self._pending.clear()

    async def call(
        self, method: str, params: Optional[Dict[str, Any]] = None, session: Optional[str] = None
    ) -> Dict[str, Any]:
        if self._ws is None:
            raise RuntimeError("CDP 连接未启动")
        self._id += 1
        mid = self._id
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[mid] = fut
        payload: Dict[str, Any] = {"id": mid, "method": method, "params": params or {}}
        if session:
            payload["sessionId"] = session
        try:
            await self._ws.send(json.dumps(payload))
        except Exception:
            self._pending.pop(mid, None)
            raise
        return await fut

    async def attach(self, target_id: str) -> DirectCdpSession:
        res = await self.call("Target.attachToTarget", {"targetId": target_id, "flatten": True})
        sid = res["sessionId"]
        sess = DirectCdpSession(self, sid)
        self._sessions[sid] = sess
        return sess

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            self._reader = None
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception as exc:
                logger.debug("[WebBrowser] CDP 连接关闭异常: %s", exc)
            self._ws = None


def _free_tcp_port() -> int:
    """要一个当前空闲的本机端口给 Chrome 的 DevTools 用。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _kill_proc(proc: Any) -> None:
    """结束**我们自己拉起的**内核进程；Windows 上必须整棵进程树。

    只 terminate 父进程是不够的（本机实测踩过）：Chromium 是多进程的，父进程退了，
    renderer / gpu / utility 子进程还活着，并且**握着 profile 目录里的句柄** ——
    于是紧随其后的 rmtree 静默失败、目录越攒越多。`taskkill /T /F` 按 pid 收整棵树。
    """
    if proc is None:
        return
    pid = getattr(proc, "pid", None)
    try:
        if proc.poll() is not None:
            return
    except Exception as exc:
        logger.debug("[WebBrowser] 查询内核进程状态异常: %s", exc)
        return
    if os.name == "nt" and pid:
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except Exception as exc:
            logger.debug("[WebBrowser] taskkill 失败（回退 terminate）: %s", exc)
        else:
            # 树已经收了：不要再 terminate 父进程 —— 它可能已被 taskkill 结束，
            # 再动一次只是拿一句 "process already exited" 的噪声。
            try:
                proc.wait(timeout=5)
            except Exception as exc:
                logger.debug("[WebBrowser] 等待内核进程退出超时: %s", exc)
            return
    try:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    except Exception as exc:
        logger.debug("[WebBrowser] 结束内核进程异常: %s", exc)


def _devtools_ws_url(port: int, timeout: float = 1.0) -> Optional[str]:
    """同步探一次 DevTools HTTP 端点（放线程里跑，别堵事件循环）。"""
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8")).get("webSocketDebuggerUrl")
    except Exception:
        return None


async def _wait_devtools_ws(port: int, proc: Any, timeout: float = 20.0) -> Optional[str]:
    """等 Chrome 的 DevTools 端点起来；进程先退就直接放弃，不做无谓的等待。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return None
        url = await asyncio.to_thread(_devtools_ws_url, port)
        if url:
            return url
        await asyncio.sleep(0.1)
    return None


# 启动顺序：**先找系统里已装的 Chrome / Edge，最后才用 Playwright 自带的 Chromium。**
#
# 为什么不是直接用自带的（本机实测踩过的坑，写在这里免得日后被改回去）：
#   `python -m playwright install chromium` 装出来的是 ms-playwright/chromium-1228，
#   但杀软（金山毒霸等）会把其中的 chrome-headless-shell.exe 与 chrome.dll 直接隔离：
#   目录还在、INSTALLATION_COMPLETE 标记也在，exe 与 dll 却没了，于是
#     "Executable doesn't exist"（headless shell）
#     "Failed to load Chrome DLL … 0x7E"（完整 chromium）
#   重装无效（重装完又被删）。
#   而**用户自己装的 Chrome / Edge 不受这套规则影响**，用 channel= 直接驱动即可。
# 附带好处：省掉 200MB 下载，且浏览器版本比自带的 Chromium 新。
BROWSER_CHANNELS = ("chrome", "msedge")

# ---------------------------------------------------------------- 其它浏览器
#
# channel= 只认得 Chrome / Edge，可**大量用户装的是别的 Chromium 内核浏览器**
# （Brave / Opera / Vivaldi / 360 / QQ / 搜狗 / Chromium / Yandex …），
# 于是直接落到「Playwright 自带 Chromium」——而它在本机被杀软隔离过，
# 结果就是：明明机器上有浏览器，用户却被告知启动失败。
#
# 所以这里**自己扫盘**，找到可执行文件后用 `executable_path=` 驱动。
#
# 为什么只找 Chromium 内核、Firefox 要单独说清楚：
# 本服务的屏幕流用的是 CDP（`Page.startScreencast` + 逐帧 `screencastFrameAck`）。
#   - Chromium 系：CDP 原生支持 ✓
#   - Firefox：Playwright 走的是自己的 Juggler 协议，**没有 CDP、没有 screencast**，
#     找到 firefox.exe 也驱动不了，只会变成「启动成功但永远黑屏」这种更难查的故障。
#   - WebKit/Safari：同理。
# 换句话说：**能用的前提是 Chromium 内核**，这条约束必须守住。
#
# 覆盖不到的浏览器（例如只装了 Firefox）→ 见 _launch_any_browser 的报错文案。
# 想强制指定某个 exe（绿色版/便携版/装在奇怪位置），设环境变量即可：
#   set NOVEL_BROWSER_EXE=D:\GreenChrome\chrome.exe
BROWSER_EXE_ENV = "NOVEL_BROWSER_EXE"

# Windows 上常见的 Chromium 内核浏览器安装位置。
# 用 glob 是因为很多家的目录里带版本号（`…\Application\154.0.8037.93\…`），
# 写死版本号第二天就失效；glob 找不到就是找不到，代价只是空转一次。
_BROWSER_GLOBS = (
    # --- 兜底再扫一遍 Chrome / Edge：channel= 找不到的场景是「装在非标准
    #     盘符 / 便携版 / 被策略改过安装位置」，与标准位置不冲突 ---
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
    r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe",
    r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe",
    r"%LOCALAPPDATA%\Google\Chrome SxS\Application\chrome.exe",
    r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe",
    r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe",
    r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe",
    # --- 其它 Chromium 系 ---
    r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%PROGRAMFILES%\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%PROGRAMFILES(X86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"%LOCALAPPDATA%\Programs\Opera\opera.exe",
    r"%LOCALAPPDATA%\Programs\Opera GX\opera.exe",
    r"%PROGRAMFILES%\Opera\opera.exe",
    r"%PROGRAMFILES(X86)%\Opera\opera.exe",
    r"%PROGRAMFILES%\Opera Software\Opera Stable\opera.exe",
    r"%LOCALAPPDATA%\Vivaldi\vivaldi.exe",
    r"%PROGRAMFILES%\Vivaldi\Application\vivaldi.exe",
    r"%PROGRAMFILES(X86)%\Vivaldi\Application\vivaldi.exe",
    r"%LOCALAPPDATA%\Chromium\Application\chrome.exe",
    r"%PROGRAMFILES%\Chromium\Application\chrome.exe",
    r"%PROGRAMFILES(X86)%\Chromium\Application\chrome.exe",
    r"%LOCALAPPDATA%\YandexBrowser\Application\browser.exe",
    r"%PROGRAMFILES%\Yandex\YandexBrowser\Application\browser.exe",
    r"%LOCALAPPDATA%\CentBrowser\Application\chrome.exe",
    r"%PROGRAMFILES%\CentBrowser\Application\chrome.exe",
    # --- 国产 Chromium 系（路径多变，只能通配；不是 Chromium 就启动失败，自动跳过）---
    r"%LOCALAPPDATA%\360Chrome\*\chrome.exe",
    r"%PROGRAMFILES%\360\360se6\Application\360se.exe",
    r"%PROGRAMFILES(X86)%\360\360se6\Application\360se.exe",
    r"%PROGRAMFILES%\360\360se6\360se.exe",
    r"%PROGRAMFILES%\360\360Chrome\chrome.exe",
    r"%PROGRAMFILES%\Tencent\QQBrowser\QQBrowser.exe",
    r"%PROGRAMFILES(X86)%\Tencent\QQBrowser\QQBrowser.exe",
    r"%LOCALAPPDATA%\Tencent\QQBrowser\QQBrowser.exe",
    r"%LOCALAPPDATA%\Programs\QQBrowser\QQBrowser.exe",
    r"%PROGRAMFILES%\SogouExplorer\SogouExplorer.exe",
    r"%PROGRAMFILES(X86)%\SogouExplorer\SogouExplorer.exe",
    r"%LOCALAPPDATA%\SogouExplorer\SogouExplorer.exe",
    r"%PROGRAMFILES%\Kingsoft\ChromePlus\chrome.exe",
    r"%PROGRAMFILES%\UCBrowser\*.exe",
    r"%PROGRAMFILES%\Liebao\*.exe",
)


def discover_chromium_browsers() -> list:
    """扫出系统里可用的 Chromium 内核浏览器可执行文件路径（按优先级排序）。

    只做「存在性」判断；到底能不能驱动，由 `chromium.launch(executable_path=)`
    自己说了算（不是 Chromium 内核就会抛，我们 catch 后换下一个）。
    """
    found: list = []
    seen: set = set()

    def _add(path: Optional[str]) -> None:
        if not path:
            return
        try:
            real = os.path.abspath(os.path.expandvars(path))
        except (OSError, ValueError):
            return
        if not os.path.isfile(real):
            return
        key = os.path.normcase(real)
        if key in seen:
            return
        seen.add(key)
        found.append(real)

    env_exe = os.environ.get(BROWSER_EXE_ENV, "").strip() or os.environ.get("LZH_BROWSER_EXECUTABLE", "").strip()
    if env_exe and not env_exe.lower().endswith("electron.exe"):
        # 用户显然知道自己在干什么，排第一
        _add(env_exe)

    if os.name != "nt":
        for p in (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Opera.app/Contents/MacOS/Opera",
            "/Applications/Vivaldi.app/Contents/MacOS/Vivaldi",
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/usr/bin/brave-browser",
            "/usr/bin/microsoft-edge",
            "/usr/bin/opera",
            "/usr/bin/vivaldi-stable",
            "/snap/bin/chromium",
        ):
            _add(p)
        return found

    for pattern in _BROWSER_GLOBS:
        try:
            matches = sorted(glob.glob(os.path.expandvars(pattern)))
        except (OSError, ValueError):
            continue
        for m in matches:
            _add(m)
    return found



def normalize_input_url(raw: str, base: Optional[str] = None) -> Optional[str]:
    """把用户输入变成可导航的 http(s) URL。

    返回 None 表示「不是网址」（调用方据此走搜索或报错）。

    规则与 Chrome 一致：无协议前缀补 https://；看起来像域名/路径的才当网址。

    安全：**协议白名单在这里做**（不是只在路由层）。
    file:// 能读本机文件、data:/javascript: 能跑内联脚本——内置浏览器如果能导航到它们，
    等于给了一个「读 C 盘任意文件」和「在软件里执行任意脚本」的入口。
    曾经的漏洞：`"://" in text` 分支对 file:///data: 一律原样返回，直接绕过。
    """
    text = (raw or "").strip()
    if not text:
        return None
    if base:
        # 相对地址：交给浏览器自己解析
        return text
    if text.startswith("//"):
        return "https:" + text
    if "://" in text:
        scheme = text.split("://", 1)[0].lower()
        if scheme not in ALLOWED_SCHEMES:
            return None
        return text
    # data: 与 javascript: 没有「://」，但同样危险，必须单独拦
    lowered = text.lower()
    if lowered.startswith(("data:", "javascript:", "file:", "vbscript:", "blob:")):
        return None
    # localhost / IP / 带端口 / 有路径的，都当网址
    if (
        text.startswith("localhost")
        or text.startswith("127.")
        or text.startswith("192.168.")
        or text.startswith("10.")
        or "/" in text
    ):
        return "https://" + text
    # 形如 example.com / www.example.com（含点且不是纯小数）
    if "." in text and not text.replace(".", "").isdigit():
        return "https://" + text
    return None


# 页面观察脚本：一次 evaluate 只回标量（url/标题/readyState/正文长度/子元素数/正文滚动哈希/
# 资源条目数/选择器命中数/文本是否出现），供 AI 工具的「条件等待」与「前后指纹对比」共用。
# 故意不 dump DOM：每个字段都是数字或短字符串，成本与 read_page 全量取正文不在一个量级。
PAGE_OBSERVATION_JS = """
([selector, expectedText]) => {
    const body = document.body;
    const text = body ? (body.innerText || '') : '';
    let hash = 0;
    const sample = Math.min(text.length, 4000);
    for (let i = 0; i < sample; i++) {
        hash = (hash * 31 + text.charCodeAt(i)) | 0;
    }
    let matches = 0;
    if (selector) {
        try {
            matches = Array.from(document.querySelectorAll(selector)).filter((el) => {
                const rect = el.getBoundingClientRect();
                if (rect.width <= 0 || rect.height <= 0) return false;
                const style = window.getComputedStyle(el);
                return style.visibility !== 'hidden' && style.display !== 'none';
            }).length;
        } catch (err) {
            matches = -1;  // 选择器语法非法，交给上层报明确原因
        }
    }
    let resourceCount = 0;
    try {
        resourceCount = performance.getEntriesByType('resource').length;
    } catch (err) {
        resourceCount = 0;
    }
    return {
        url: location.href,
        title: document.title,
        ready_state: document.readyState,
        text_length: text.length,
        child_count: body ? body.childElementCount : 0,
        text_hash: hash,
        resource_count: resourceCount,
        selector_matches: matches,
        text_found: expectedText ? text.indexOf(expectedText) >= 0 : false,
    };
}
"""


def _fallback_observation(sess: Any) -> Dict[str, Any]:
    """页面观察的兜底值：只给会话已知的 url/title，其余字段缺失由上层按 0 处理。"""
    url = ""
    if sess is not None:
        try:
            url = sess.public_url()
        except Exception as exc:
            logger.debug("[WebBrowser] 兜底观察读地址失败: %s", exc)
    return {"url": str(url or ""), "title": str(getattr(sess, "title", "") or "")}


@dataclass
class BrowserSession:
    """一个浏览器标签页 = 一个 Chromium page + 一条 WebSocket 输出。"""

    session_id: str
    page: Any = None
    cdp: Any = None
    url: str = ""
    target_url: str = ""
    title: str = ""
    loading: bool = False
    can_go_back: bool = False
    can_go_forward: bool = False
    # 页面**真实看到的**视口（window.innerWidth），用来核对「前端容器」
    # 「后端 viewport_size」「推过来的帧」三层是否一致——不一致就是自适应没生效
    viewport_w: int = 0
    viewport_h: int = 0
    last_active: float = field(default_factory=time.monotonic)
    # 需要推帧时置 True：前端连上才启动 screencast，避免空转烧 CPU
    streaming: bool = False
    # **帧/状态回调的订阅者列表**（一个 session 可以有多条 WS 短暂并存：
    # 前端断线重连时旧连接还没关干净、新连接已建立）。
    # 不用计数器而用列表，是因为 stop 时要能精确摘掉「自己那一个」订阅者。
    frame_subs: list = field(default_factory=list)
    state_subs: list = field(default_factory=list)
    # CDP/page 上已挂的 handler，挂过就不再重复挂——每次重连都挂会累积，
    # 旧 handler 往已断的 socket 推帧抛异常。
    handlers_bound: bool = False
    # 上一次的鼠标位置 (x, y)。滚轮必须先移动指针再滚（Playwright 的 wheel 作用在
    # 当前鼠标位置），但用户滚动时指针通常是静止的 —— 位置没变就省掉一次 CDP 往返。
    # 实测一次 wheel 的「move+wheel」要 18ms，省掉 move 直接砍掉一半交互延迟。
    last_pointer: Optional[tuple] = None
    # 直连 CDP 下 mouseMoved 的 buttons 位掩码要自己维护：Playwright 的 page.mouse
    # 会按已按下的键自动带上，而裸 `Input.dispatchMouseEvent` 不带就恒为 0 ——
    # 拖拽时页面读到 `e.buttons === 0`，靠它判断「是否在拖」的交互（框选、拖拽排序、
    # 画布绘制）全部失效。左键 = 1。
    pressed_buttons: int = 0

    # ---------- 输入合并（交互流畅度的关键，别改回「来一条发一条」）----------
    #
    # 每次 CDP 输入注入实测约 16ms —— 正好是一帧。前端每帧最多发一条 move + 一条
    # wheel，若在 WS 接收循环里串行 await，注入速率上限约 60 条/秒，而生产速率是
    # 120 条/秒：队列按 2 倍速堆积、无上限增长，页面越跟越不上手（用户报的
    # 「卡成什么样」）。这里改成「只留最新状态」的合并模型：move 只留最新坐标、
    # wheel 累加位移、move_resize 只留最新尺寸，由**唯一一个** pump 任务按浏览器
    # 能承受的速率消费。合并的是事件、不是位移，所以滚动总距离不丢；延迟恒定在
    # 一两帧内，不再随时间累积。
    input_flag: asyncio.Event = field(default_factory=asyncio.Event)
    pending_move: Optional[tuple] = None
    pending_wheel: Optional[dict] = None
    pending_resize: Optional[dict] = None
    # 离散事件（down/up/click/key/type）必须保序且不能丢，走这个 FIFO
    discrete_inputs: Deque[dict] = field(default_factory=deque)
    # 唯一的输入消费任务（会话关闭时取消）
    input_pump: Any = None
    # 正在 await 一次 CDP 注入。等待「输入排空」时要连它一起算上，
    # 否则会在「已取走 pending、尚未派发完」的空档里误判成空闲。
    input_busy: bool = False
    # 在飞的注入/帧确认协程（不 await 回执，只跟踪落地）。CDP 往返实测 ~20ms，
    # 把它放在关键路径上会把注入与推帧同时锁死在 ~50/秒；挪出关键路径是上 60fps 的关键。
    inflight_input: set = field(default_factory=set)
    inflight_ack: set = field(default_factory=set)

    def touch(self) -> None:
        self.last_active = time.monotonic()

    def public_url(self) -> str:
        """对外暴露的地址。

        内置新标签页的私有 URL 对外**等同于 about:blank**：前端据此把地址栏留空、
        把标签认成「新标签页」，而不是把一个 .local 域名摆到用户面前。
        """
        return "about:blank" if self.url == NEW_TAB_URL else self.url

    def public_state(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "url": self.public_url(),
            "title": self.title,
            "loading": self.loading,
            "can_go_back": self.can_go_back,
            "can_go_forward": self.can_go_forward,
            # 页面真实看到的视口：前端拿它与容器尺寸比对，不一致就说明自适应没生效
            "viewport_w": self.viewport_w,
            "viewport_h": self.viewport_h,
        }


class WebBrowserService:
    """进程内单例：起一次 Chromium，按标签页开 page。"""

    def __init__(self) -> None:
        self._playwright: Any = None
        self._browser: Any = None
        self._browser_channel: str = ""
        self._context: Any = None
        self._sessions: Dict[str, BrowserSession] = {}
        self._lock = asyncio.Lock()
        self._starting = False
        # 自起内核的直连 CDP 通道（见「直连 CDP」注释）。为空 = 走 Playwright 转发兜底。
        self._cdp_ws_url: str = ""
        self._cdp_conn: Optional[CdpConnection] = None
        self._chrome_proc: Any = None
        self._chrome_profile: str = ""
        # 预热页池：已建好、已加载新标签页内容的 page，create_session 直接取用
        self._pool: list = []
        self._pool_filling = False
        # 实际渲染密度（实例级，= 屏幕 DPR）。启动参数只能定死一次，改它必须重启内核，
        # 所以这里存**当前生效值**，与「按 DPR 算出的目标值」分离。
        # 密度没有用户开关（画质设置已删除），值只由屏幕 DPR 决定。
        self.render_scale: float = RENDER_SCALE
        # 前端上报的屏幕 DPR（0 = 还没上报）
        self.client_dpr: float = 0.0
        # 按 DPR 算出的目标密度；与 render_scale 不一致 = 需要重启内核才生效
        self.pending_scale: Optional[float] = None
        # 启动回收结果（诊断用；测试据此核对僵尸槽位真的被清掉）
        self.startup_sweep: Dict[str, Any] = {"removed": [], "freed_bytes": 0}
        try:
            self.startup_sweep = sweep_zombie_profiles()
        except Exception as exc:
            # 回收失败不阻断启动：最坏是旧目录继续留着，不该让浏览器用不了
            logger.warning("[WebBrowser] 回收僵尸浏览数据目录失败: %s", exc)

    # ---------- 预热 ----------

    async def warmup(self) -> None:
        """应用启动时调用：起 Chromium + 预建空白页。

        把「冷启动」从用户点「+」的那一刻挪到开机阶段。Chromium 进程本身要 1~3s，
        new_page() 又要 100~300ms——不预热的话这两笔全算在首次开标签的体感上，
        就是用户说的「启动极慢」。预热后 create_session 只剩「从池里取一个对象」。
        """
        # 先定密度再起内核：启动参数依赖它，反了就要白起一次再重启。
        await self._load_render_scale()
        try:
            await self._ensure_browser()
        except Exception as exc:
            # 预热失败不阻断应用启动：首次真开标签时会再试一次，并把原因报给用户
            logger.warning("[WebBrowser] 预热失败（首次打开时再试）: %s", exc)
            return
        await self._fill_pool()
        logger.info(
            "[WebBrowser] 预热完成（页池 %d/%d，渲染密度 %sx）",
            len(self._pool),
            POOL_SIZE,
            f"{self.render_scale:g}",
        )

    async def _load_render_scale(self) -> None:
        """从 settings 表读上次屏幕 DPR，据此定本次启动的密度（密度 = DPR，没有偏好）。

        为什么要读上次的 DPR：密度只能在启动时定死。若不记住上次的屏幕，
        每次开机都会先按 1.0 起来、等前端上报 DPR 再重启一次内核 ——
        等于每次开软件都要多重启。记住后第二次起就直接按对的值启动。
        """
        try:
            from app.core.database import get_standalone_db

            db = await get_standalone_db("app")
            try:
                cur = await db.execute(
                    "SELECT value FROM settings WHERE key = ?",
                    (SCREEN_DPR_SETTING_KEY,),
                )
                row = await cur.fetchone()
            finally:
                await db.close()
            self.client_dpr = _to_float(row[0] if row else 0.0)
        except Exception as exc:
            # 读不到就用出厂默认，不能因为一次 DB 抖动就让内核起不来
            logger.debug("[WebBrowser] 读取屏幕 DPR 失败（用默认 1.0）: %s", exc)
            self.client_dpr = 0.0
        self.render_scale = resolve_render_scale(self.client_dpr)
        self.pending_scale = None

    async def _new_context(self):
        """建共享 BrowserContext。

        全站共用一个 context（= 共享 cookie / 登录态），**不**按标签页拆。
        标签页之间的视口隔离改用 CDP `Emulation.setDeviceMetricsOverride`
        （见 `_apply_viewport`）：它只改本页；而 `page.set_viewport_size` 会去动
        共享窗口，实测会把同 context 其它页的渲染表面一起改掉，那些页的
        viewport_size/innerWidth 却仍报旧值——上报与实际不一致，画面被裁/发虚。
        """
        context = await self._browser.new_context(
            user_agent=DEFAULT_UA,
            viewport=VIEWPORT,
            locale="zh-CN",
            # 让站点按屏幕 DPR 提供图片（srcset 会挑对应倍率的图），配合启动参数
            # 的强制渲染密度，位图与网页资源都是屏幕像素 1:1。
            device_scale_factor=self.render_scale,
            ignore_https_errors=False,
        )
        context.set_default_timeout(NAV_TIMEOUT_MS)
        # 链接与弹窗无缝在当前标签页打开（对标现代浏览器无缝体验，解决 target=_blank 导致网页内点击无法跳转的问题）
        init_script = """
        (() => {
            try {
                window.open = function(url) {
                    if (url) {
                        window.location.href = url;
                    }
                    return window;
                };
                document.addEventListener('click', (e) => {
                    const a = e.target && e.target.closest ? e.target.closest('a') : null;
                    if (a && a.target === '_blank') {
                        a.target = '_self';
                    }
                }, true);
            } catch (_) {}
        })();
        """
        await context.add_init_script(init_script)
        # 新标签页由一个真实 URL + 请求拦截提供（理由见 NEW_TAB_URL 注释）。
        # 挂在 context 上：池里的页与之后新建的页都自动覆盖，只需注册一次。
        # 只匹配这一个域名，其它站点的请求不经过这个 handler。
        async def _serve_new_tab(route: Any) -> None:
            try:
                await route.fulfill(
                    status=200,
                    content_type="text/html; charset=utf-8",
                    body=NEW_TAB_HTML,
                )
            except Exception as exc:
                logger.debug("[WebBrowser] 新标签页应答失败: %s", exc)

        await context.route(f"{NEW_TAB_URL}**", _serve_new_tab)
        return context

    async def _new_page(self):
        """建一个已加载新标签页内容的 page（池与兜底路径共用同一份构造逻辑）。"""
        page = await self._context.new_page()
        try:
            await page.goto(NEW_TAB_URL, wait_until="domcontentloaded")
        except Exception as exc:
            # 内容写不进去也要把页交出去：空白页总比「开不出来」好，错误留痕即可
            logger.debug("[WebBrowser] 新标签页加载失败: %s", exc)
        return page

    async def _fill_pool(self) -> None:
        """把页池补满。并发调用直接返回，避免两处同时补出超额页。"""
        if self._pool_filling or self._context is None:
            return
        self._pool_filling = True
        try:
            while len(self._pool) < POOL_SIZE:
                try:
                    self._pool.append(await self._new_page())
                except Exception as exc:
                    logger.debug("[WebBrowser] 预热页创建失败: %s", exc)
                    return
        finally:
            self._pool_filling = False

    async def _take_page(self):
        """取一个可用 page：优先取池里的，池空则现建（并异步补池）。"""
        while self._pool:
            page = self._pool.pop()
            try:
                if not page.is_closed():
                    asyncio.create_task(self._fill_pool())
                    return page
            except Exception as exc:
                logger.debug("[WebBrowser] 池中页已失效，跳过: %s", exc)
        page = await self._new_page()
        asyncio.create_task(self._fill_pool())
        return page

    def _sync_new_tab_state(self, sess: BrowserSession) -> None:
        """把会话字段对齐到「新标签页」。

        池里的页**已经**加载好 NEW_TAB_HTML，缺的只是元数据。create_session 靠这个
        补齐，否则 POST /sessions 会返回一份空状态（url=""、title=""、viewport=0×0），
        同一个标签页 POST 与 GET 给出两套状态——任何直接读返回值的调用方都会拿到错数据。

        视口只在会话还没量过（=0）时才补：新页沿用 context 的 VIEWPORT，读
        `page.viewport_size` 不额外走一次 CDP/evaluate 往返，保住「开标签毫秒级」。
        但 resize 之后 `page.viewport_size` 就是**陈旧值**了（CDP 覆盖不改它，
        见 `_apply_viewport`），所以量过之后一律以 `sess.viewport_w/h` 为准，不覆盖。
        """
        sess.url = NEW_TAB_URL
        sess.title = "新标签页"
        sess.loading = False
        sess.can_go_back = False
        sess.can_go_forward = False
        if not sess.viewport_w or not sess.viewport_h:
            try:
                vp = (sess.page.viewport_size if sess.page is not None else None) or {}
            except Exception:
                vp = {}
            sess.viewport_w = int(vp.get("width") or VIEWPORT["width"])
            sess.viewport_h = int(vp.get("height") or VIEWPORT["height"])

    async def _load_new_tab(self, sess: BrowserSession) -> None:
        """把会话导回新标签页（主页按钮 / 输入 about:blank 时走这里）。"""
        await sess.page.goto(NEW_TAB_URL, wait_until="domcontentloaded")
        self._sync_new_tab_state(sess)
        sess.touch()

    async def _ensure_cdp(self, sess: BrowserSession):
        """确保本会话有 CDP 通道（视口覆盖、推帧、输入共用它）。

        优先**直连 Chrome**（`_cdp_ws_url` 非空 = 内核是自起的）；否则退回 Playwright
        的 CDPSession —— 功能一样，但每帧多 ~32ms 的 Node 往返，帧率上限被压到 ~31fps。
        """
        if sess.cdp is None:
            if self._cdp_ws_url:
                if self._cdp_conn is None:
                    self._cdp_conn = CdpConnection(self._cdp_ws_url)
                    await self._cdp_conn.start()
                target_id = await self._page_target_id(sess.page)
                sess.cdp = await self._cdp_conn.attach(target_id)
            else:
                sess.cdp = await self._context.new_cdp_session(sess.page)
        return sess.cdp

    async def _page_target_id(self, page: Any) -> str:
        """取 page 对应的 CDP targetId。

        一次性动作：只为把直连会话 attach 到正确的目标上。借 Playwright 的临时会话
        问一次 `Target.getTargetInfo` 再 detach —— 比按 URL/title 去 `/json/list` 里
        猜目标稳得多（池里几个页的 URL 完全相同，猜必然出错）。
        """
        pw = await self._context.new_cdp_session(page)
        try:
            info = await pw.send("Target.getTargetInfo")
            return info["targetInfo"]["targetId"]
        finally:
            try:
                await pw.detach()
            except Exception as exc:
                logger.debug("[WebBrowser] 临时 CDP 会话 detach 异常: %s", exc)

    async def _apply_viewport(self, sess: BrowserSession, width: int, height: int) -> None:
        """把本页视口改成 width×height —— **只影响本页**。

        为什么不用 `page.set_viewport_size`（本机实测，别改回去）：
        同一 context 下所有页共享一个浏览器窗口，`set_viewport_size` 会去动那个
        共享窗口，把其它标签页的渲染表面一起改掉；而那些页的 `viewport_size`
        与 `window.innerWidth` 仍报旧值 —— 上报与实际不一致，画面被裁/发虚。
        实测：C 调 `set_viewport_size(900×700)` 后，没动过的 D 仍报 1440×900，
        但它推出来的帧变成了 1764×1208（device 882×604）。
        而 CDP `Emulation.setDeviceMetricsOverride` 是**页面级**覆盖，只改本页
        （实测 A 覆盖成 900×700 时 B 的帧仍是 2880×1800），且导航后依然有效。

        注意：覆盖后 `page.viewport_size` 不会跟着更新，视口以 `sess.viewport_w/h`
        为准 —— 它们是前端核对「自适应是否生效」的依据。
        """
        cdp = await self._ensure_cdp(sess)
        await cdp.send(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": width,
                "height": height,
                "deviceScaleFactor": self.render_scale,
                "mobile": False,
            },
        )
        sess.viewport_w = width
        sess.viewport_h = height

    # ---------- 生命周期 ----------

    def _is_browser_alive(self) -> bool:
        """检查当前 Chromium 实例与子进程是否真实存活（防止崩溃后引用非 None 导致无法自愈）。"""
        if self._browser is None:
            return False
        try:
            if hasattr(self._browser, "is_connected") and not self._browser.is_connected():
                return False
        except Exception:
            return False
        proc = getattr(self, "_chrome_proc", None)
        if proc is not None and proc.poll() is not None:
            return False
        return True

    async def _ensure_browser(self) -> None:
        if self._is_browser_alive():
            return
        async with self._lock:
            await self._ensure_browser_locked()

    async def _ensure_browser_locked(self) -> None:
        """在**已持有 `self._lock`** 的前提下拉起内核（重启路径复用，避免重复取锁死锁）。"""
        if self._is_browser_alive():
            return
        # 清理崩溃残留句柄
        self._browser = None
        self._context = None
        self._pool.clear()
        self._starting = True
        try:
            from playwright.async_api import async_playwright

            if self._playwright is None:
                self._playwright = await async_playwright().start()
            self._browser, self._browser_channel = await self._launch_any_browser()
            self._context = await self._new_context()
            logger.info(
                "[WebBrowser] 浏览器内核已启动（%s，渲染密度 %sx）",
                self._browser_channel or "bundled",
                f"{self.render_scale:g}",
            )
        finally:
            self._starting = False

    async def _launch_any_browser(self):
        """按优先级找一个**能用的 Chromium 内核**。

        两条路：
          A) **自起 + 直连 CDP**（首选）：自己带 `--remote-debugging-port=` 拉起内核，
             Playwright 用 `connect_over_cdp` 接管页面/上下文。这是唯一能拿到直连通道的
             路径 —— 帧率与输入延迟的差距全在这一层（见「直连 CDP」注释）。
             候选 exe：环境变量 `NOVEL_BROWSER_EXE` → 扫盘找到的 Chromium 系浏览器。
          B) **Playwright 转发**（兜底）：`chromium.launch(channel=/bundled)`。内核装在
             非标准位置、扫盘扫不到时用，功能完整但帧率退回 ~45fps。

        返回 (browser, 名字)。全失败时抛 BrowserUnavailable，把**试过什么**写进文案
        —— 笼统的「启动失败」只会让人无从下手。
        """
        last_error: Optional[Exception] = None
        tried: list = []
        base_args = [
            "--no-sandbox",
            "--disable-blink-features=AutomationControlled",
        ]
        # 屏幕流的像素密度全靠它（理由见 RENDER_SCALE 上方注释）：headless 下
        # deviceScaleFactor 不改变 screencast 出图尺寸，只有这个启动参数能把帧拉到 N 倍。
        # N 可以是小数（1.25/1.5 实测可用）：密度必须等于屏幕 DPR 才是像素 1:1。
        # 用 :g 格式化 —— 否则 1.25 会变成 "1.25" 但 0.1+0.2 这类值会带浮点尾差，
        # Chromium 认不出就会退回默认密度，位图悄悄变糊。
        base_args.append(f"--force-device-scale-factor={self.render_scale:g}")

        # ---- A) 自起 + 直连 CDP（首选）----
        env_exe = os.environ.get(BROWSER_EXE_ENV, "").strip()
        candidates: list = []
        if env_exe:
            candidates.append((env_exe, f"env:{os.path.basename(env_exe)}"))
        env_key = os.path.normcase(os.path.abspath(env_exe)) if env_exe else ""
        for exe in discover_chromium_browsers():
            if env_key and os.path.normcase(os.path.abspath(exe)) == env_key:
                continue  # 环境变量那条已经排在最前
            candidates.append((exe, os.path.basename(exe)))

        for exe, label in candidates:
            tried.append(label)
            try:
                browser = await self._launch_direct(exe, base_args)
                logger.info("[WebBrowser] 使用直连内核: %s（%s）", label, exe)
                return browser, label
            except Exception as exc:
                last_error = exc
                logger.debug("[WebBrowser] 直连启动失败 %s: %s", exe, exc)

        # ---- B) Playwright 转发兜底（拿不到 DevTools 端口时）----
        # C6：兜底这条路也要把内核子进程的 TMP/TEMP 指回软件目录内，
        # 否则它会自己往 %TEMP% 写 playwright_chromiumdev_profile-* 一类的目录。
        child_env = _locality.child_env()
        for channel in BROWSER_CHANNELS:
            tried.append(channel)
            try:
                browser = await self._playwright.chromium.launch(
                    headless=True, channel=channel, args=base_args, env=child_env
                )
                logger.info("[WebBrowser] 使用系统浏览器（Playwright 转发）: %s", channel)
                return browser, channel
            except Exception as exc:
                last_error = exc
                logger.debug("[WebBrowser] channel=%s 不可用: %s", channel, exc)

        tried.append("bundled")
        try:
            browser = await self._playwright.chromium.launch(
                headless=True, args=base_args, env=child_env
            )
            logger.info("[WebBrowser] 使用 Playwright 自带 Chromium")
            return browser, "bundled"
        except Exception as exc:
            last_error = exc

        raise BrowserUnavailable(
            "找不到可用的浏览器内核。已依次尝试："
            + "、".join(tried)
            + "。请安装任意一款 **Chromium 内核** 浏览器"
            "（Google Chrome / Microsoft Edge / Brave / Opera / Vivaldi / 360 极速 / QQ 浏览器均可，"
            "注意：**不支持 Firefox**，内置屏幕流依赖 Chrome 的调试协议），"
            f"或用环境变量 {BROWSER_EXE_ENV} 指定浏览器 exe 的完整路径后重启本软件。"
            f"最后一次错误：{last_error}"
        ) from last_error

    async def _launch_direct(self, exe: str, base_args: list):
        """自己拉起内核（带 DevTools 端口）+ Playwright 接管，并记下直连通道。

        只有这条路能拿到 `--remote-debugging-port`（Playwright 自己 launch 走的是
        `--remote-debugging-pipe`，拿不到端口）。端口到手后，页级高频操作
        （推帧 ack、鼠标输入）改走直连 WebSocket，绕开 Node 中间跳。
        """
        # A5：落点在软件目录内（跨重启复用 ⇒ 登录状态不丢），不再是 %TEMP% 下的随机目录。
        # 槽位名经 _sanitize_slot 净化，_user-data-dir 永远指不到软件目录外。
        profile = str(ensure_profile_dir(DEFAULT_PROFILE_SLOT))
        # C6：内核自己的临时文件没有专用变量，只能靠子进程 TMP/TEMP/TMPDIR 改道
        child_env = _locality.child_env()
        port = _free_tcp_port()
        common = [
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--window-size=1440,900",
            "--remote-allow-origins=*",
        ] + list(base_args)

        async def _spawn(headless_flag: str):
            proc = subprocess.Popen(
                [exe, headless_flag, *common],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                env=child_env,
            )
            url = await _wait_devtools_ws(port, proc, timeout=15.0)
            return proc, url

        proc, ws_url = await _spawn("--headless=new")
        if ws_url is None:
            # 老内核不认 --headless=new，换老写法再试一次
            _kill_proc(proc)
            proc, ws_url = await _spawn("--headless")

        if ws_url is None:
            # 失败**不删** profile 目录：那正是上次的登录状态，留着下次还能用
            # （陈旧的 SingletonLock 由内核自己接管，不需要我们清）
            _kill_proc(proc)
            raise RuntimeError(f"DevTools 端点未就绪：{exe}")

        try:
            browser = await self._playwright.chromium.connect_over_cdp(
                f"http://127.0.0.1:{port}"
            )
        except Exception:
            _kill_proc(proc)
            raise

        self._chrome_proc = proc
        self._chrome_profile = profile
        self._cdp_ws_url = ws_url
        return browser

    async def _teardown_browser(self) -> None:
        """关掉页池、所有会话、共享上下文与内核；**保留** playwright 进程。

        重启内核换渲染密度时复用（playwright 进程没必要重建，只换 browser 即可）；
        shutdown 也走它，再额外停掉 playwright。调用方负责持锁（重启路径在锁内调用）。
        """
        for page in self._pool:
            try:
                await page.close()
            except Exception as exc:
                logger.debug("[WebBrowser] 预热页关闭异常（忽略）: %s", exc)
        self._pool.clear()
        for sid in list(self._sessions):
            await self._close_session(sid)
        # 先断直连通道：它的读取循环还挂在 Chrome 上，等内核杀了再关会白等一轮
        if self._cdp_conn is not None:
            await self._cdp_conn.close()
            self._cdp_conn = None
        if self._browser is not None:
            try:
                await self._browser.close()
            except Exception as exc:
                logger.warning("[WebBrowser] browser 关闭异常: %s", exc)
            self._browser = None
        # 自起的内核要自己收尸（connect_over_cdp 的 browser.close() 只断连、不杀进程）
        if self._chrome_proc is not None:
            _kill_proc(self._chrome_proc)
            self._chrome_proc = None
        # 浏览数据目录**不在这里删**：「每次关闭即清除」默认是关的，删一次就丢一次
        # 登录状态。要清就走 clear_browser_data()（设置页一键清除 / 关闭即清除开关）。
        self._chrome_profile = ""
        self._cdp_ws_url = ""
        self._context = None
        self._browser_channel = ""

    async def shutdown(self) -> None:
        await self._teardown_browser()
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception as exc:
                logger.warning("[WebBrowser] playwright 停止异常: %s", exc)
            self._playwright = None
        # 开关开着才清：「关闭即清除」默认关（清了就等于把用户的登录状态丢掉）
        try:
            if await self.clear_on_close_enabled():
                result = await self.clear_browser_data()
                logger.info(
                    "[WebBrowser] 关闭即清除：%d 处，释放 %.2f MB",
                    result.get("cleared", 0),
                    result.get("freed_mb", 0.0),
                )
        except Exception as exc:
            logger.warning("[WebBrowser] 关闭时清除浏览数据失败: %s", exc)

    # ---------- 浏览数据（占用 / 一键清除 / 关闭即清除） ----------

    def data_stats(self) -> Dict[str, Any]:
        """浏览数据占用（几处槽位 / 字节 / MB，全是真实读取）。"""
        return browser_data_stats()

    async def _read_setting(self, key: str) -> Optional[str]:
        """读 settings 表里的一行（读不到/没配过一律 None，绝不抛给调用方）。"""
        try:
            from app.core.database import get_standalone_db

            db = await get_standalone_db("app")
            try:
                cur = await db.execute("SELECT value FROM settings WHERE key = ?", (key,))
                row = await cur.fetchone()
            finally:
                await db.close()
            return None if row is None else str(row[0])
        except Exception as exc:
            logger.debug("[WebBrowser] 读取设置失败（%s）: %s", key, exc)
            return None

    async def clear_on_close_enabled(self) -> bool:
        """「每次关闭即清除」开关；没配置过 = 关（默认保留登录状态）。"""
        raw = await self._read_setting(CLEAR_ON_CLOSE_SETTING_KEY)
        return str(raw or "").strip().lower() in ("1", "true", "on", "yes")

    async def clear_browser_data(self, slots: Optional[List[str]] = None) -> Dict[str, Any]:
        """一键清除浏览数据：**先收我们起的浏览器**，再删目录，返回真实数字。

        顺序不能反：内核握着 profile 里的文件句柄，先删只会静默失败（rmtree 报
        「占用中」而目录还在）。删不掉的槽位如实进 failed 并让 ok=False ——
        宁可显示「仍有 N 处被占用」，也不能假装清干净了。
        """
        killed = False
        if self._chrome_proc is not None:
            _kill_proc(self._chrome_proc)
            self._chrome_proc = None
            killed = True
        self._chrome_profile = ""
        if killed:
            # 内核已收尸：句柄全失效，页对象没有意义了，清掉免得后续操作报些看不懂的错
            self._browser = None
            self._context = None
            self._sessions.clear()
            self._cdp_ws_url = ""
        result = clear_profile_dirs(slots)
        result["killed_browser"] = killed
        return result

    # ---------- 渲染密度（自动 = 屏幕 DPR，没有用户开关） ----------

    def scale_status(self) -> Dict[str, Any]:
        """给前端的密度状态：当前生效值、屏幕 DPR、是否需要重启才生效（只读诊断）。"""
        return {
            "current": self.render_scale,
            "dpr": self.client_dpr,
            "pending": self.pending_scale,
            # 浮点比较要带容差：两边都来自 resolve_render_scale，但 1.25 与
            # 1.25±ε 一旦出现就会让 restart_required 常驻 true，诊断项天天误报。
            "restart_required": self.pending_scale is not None
            and abs(self.pending_scale - self.render_scale) > 1e-6,
            "active_sessions": len(self._sessions),
        }

    async def report_screen(self, dpr: float) -> Dict[str, Any]:
        """前端上报屏幕 DPR：据此决定是否换密度（没有标签页时直接静默重启）。"""
        d = _to_float(dpr)
        if d <= 0:
            return self.scale_status()
        if abs(d - self.client_dpr) > 1e-6:
            self.client_dpr = d
            # 记住屏幕：下次开机预热就能直接按对的密度起内核，不必再重启一次
            await self._persist_setting(SCREEN_DPR_SETTING_KEY, f"{d:g}")
        await self._reconcile_scale()
        return self.scale_status()

    async def _reconcile_scale(self) -> None:
        """按 DPR 算目标密度；与运行中不一致时，能静默就静默、不能就挂起。"""
        desired = resolve_render_scale(self.client_dpr)
        if abs(desired - self.render_scale) < 1e-6:
            self.pending_scale = None
            return
        await self._apply_or_pend(desired)

    async def _apply_or_pend(self, desired: float) -> None:
        """在锁内重新核对有没有标签页，再决定静默重启还是挂起。

        核对必须在锁内：`create_session` 的「登记会话」也在锁内，两者互斥 —— 否则
        可能在「读到没有标签页」与「真的重启」之间被塞进一个新标签页，重启就会把
        这个刚建好的页悄悄关掉（用户看到标签页一打开就白屏）。

        没有标签页时才静默重启；有标签页就挂起 —— 密度没有用户开关（设置已删），
        所以不再弹确认框，等标签全关了、下次启动按记住的 DPR 起，自然就落地了。
        """
        async with self._lock:
            if self._sessions:
                self.pending_scale = desired
                return
            # 没有标签页在跑 = 没有东西可丢：直接重启内核把密度换过来，用户感知不到
            # （这一步发生在应用启动后、用户点「+」之前）。
            await self._restart_locked(desired)
        self.pending_scale = None

    async def restart_with_scale(self, scale: float) -> None:
        """关掉内核与所有页，用新密度重新拉起（复用 playwright 进程，只换 browser）。"""
        scale = resolve_render_scale(scale)
        async with self._lock:
            if abs(scale - self.render_scale) < 1e-6 and self._browser is not None:
                return
            await self._restart_locked(scale)
        logger.info("[WebBrowser] 内核已按 %sx 重启完成", f"{self.render_scale:g}")

    async def _restart_locked(self, scale: float) -> None:
        """在**已持有 `self._lock`** 的前提下换密度重启内核并补满页池。"""
        logger.info("[WebBrowser] 重启内核以切换渲染密度 → %sx", f"{scale:g}")
        await self._teardown_browser()
        self.render_scale = scale
        await self._ensure_browser_locked()
        await self._fill_pool()

    async def _persist_setting(self, key: str, value: str) -> None:
        """把屏幕 DPR 写进 settings 表（upsert）。写失败只告警，不影响当前会话。"""
        try:
            from app.core.database import get_standalone_db

            db = await get_standalone_db("app")
            try:
                await db.execute(
                    "INSERT INTO settings (key, value, category) VALUES (?, ?, 'browser') "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (key, value),
                )
                await db.commit()
            finally:
                await db.close()
        except Exception as exc:
            logger.warning("[WebBrowser] 保存屏幕 DPR 失败（%s）: %s", key, exc)

    # ---------- 会话 ----------

    async def create_session(
        self, session_id: str, url: str = "", width: int = 0, height: int = 0
    ) -> BrowserSession:
        # 「登记会话」整段在锁内完成：内核换密度重启也在锁内（_restart_locked），
        # 两者互斥 —— 否则刚登记好的页可能在重启的 teardown 里被悄悄关掉。
        async with self._lock:
            await self._ensure_browser_locked()
            await self._reap_idle()

            if session_id in self._sessions:
                sess = self._sessions[session_id]
                sess.touch()
                return sess

            while len(self._sessions) >= MAX_SESSIONS:
                await self._reap_idle(force_one=True)

            page = await self._take_page()
            sess = BrowserSession(session_id=session_id, page=page)
            # 事件回调：把页面状态变化（跳转/改标题/加载完成）广播给标签页
            page.on("framenavigated", lambda f: self._on_navigated(sess, f))
            page.on("load", lambda: self._on_load(sess))
            page.on("close", lambda: self._sessions.pop(session_id, None))

            def _on_popup(new_page):
                async def _adopt_popup():
                    try:
                        target_url = new_page.url
                        await new_page.close()
                        if target_url and target_url != "about:blank":
                            await self.navigate(session_id, target_url)
                    except Exception as e:
                        logger.debug("[WebBrowser] popup 处理异常: %s", e)
                asyncio.create_task(_adopt_popup())

            page.on("popup", _on_popup)
            self._sessions[session_id] = sess
            sess.touch()

        # 建页时就把视口定成前端的容器尺寸，别等 WS 连上后的 move_resize：池里的页是
        # 按 context 默认 1440×900 渲染好的，首帧会照那个尺寸出图，前端再把大图缩进
        # 窄容器 —— 用户看到的就是「内容先缩小、约 1s 后 resize 生效才恢复」。
        # 这里先覆盖，首帧即正确尺寸。width/height 为 0 表示前端还没量到，退回默认视口。
        if width and height:
            size = clamp_viewport(width, height)
            await self._apply_viewport(sess, size["width"], size["height"])

        if url:
            await self.navigate(session_id, url)
        else:
            # 池里的页已加载好新标签页内容，只差会话元数据。不补齐的话 POST /sessions
            # 返回的 url/title 是空、viewport 是 0×0（与随后 GET 的结果自相矛盾）。
            self._sync_new_tab_state(sess)
        return sess

    async def get(self, session_id: str) -> Optional[BrowserSession]:
        sess = self._sessions.get(session_id)
        if sess:
            sess.touch()
        return sess

    async def _close_session(self, session_id: str) -> None:
        sess = self._sessions.pop(session_id, None)
        if sess is None:
            return
        # 输入泵必须停掉：page 关掉后它还在等 input_flag，会一直挂着
        if sess.input_pump is not None and not sess.input_pump.done():
            sess.input_pump.cancel()
        # 在飞的注入/帧确认也要取消：page 一关它们必然抛 TargetClosedError
        for task in list(sess.inflight_input) + list(sess.inflight_ack):
            task.cancel()
        sess.inflight_input.clear()
        sess.inflight_ack.clear()
        try:
            if sess.cdp is not None:
                await sess.cdp.send("Page.stopScreencast")
        except Exception as exc:
            # 页面可能已经崩了/浏览器已关；这里只是收尾，停不掉不影响正确性，但要留痕
            logger.debug("[WebBrowser] 停推帧失败（关页时忽略）: %s", exc)
        # 直连会话要从连接登记表里摘掉，否则关一个标签页就漏一条
        if isinstance(sess.cdp, DirectCdpSession):
            try:
                await sess.cdp.detach()
            except Exception as exc:
                logger.debug("[WebBrowser] 直连会话释放异常: %s", exc)
        try:
            if sess.page is not None:
                await sess.page.close()
        except Exception as exc:
            logger.debug("[WebBrowser] page 关闭异常（可忽略）: %s", exc)

    async def _reap_idle(self, force_one: bool = False) -> None:
        now = time.monotonic()
        for sid, sess in list(self._sessions.items()):
            if now - sess.last_active > SESSION_IDLE_TTL_S:
                await self._close_session(sid)
        if force_one and len(self._sessions) >= MAX_SESSIONS:
            # 还有满的：关掉最久没动的一个
            oldest = min(self._sessions.values(), key=lambda s: s.last_active)
            await self._close_session(oldest.session_id)

    # ---------- 导航 ----------

    async def navigate(self, session_id: str, raw_url: str) -> Dict[str, Any]:
        sess = await self.get(session_id)
        if sess is None:
            sess = await self.create_session(session_id)
        text = (raw_url or "").strip()
        # 空 / about:blank = 回新标签页。前端「主页」按钮走这条：
        # 新标签页不是可导航的 http 地址，必须在这里单独接住，否则会被
        # normalize_input_url 判成「不是有效的网址」而报错。
        if not text or text.lower() in ("about:blank", "about:newtab", "newtab"):
            await self._load_new_tab(sess)
            await self._refresh_nav_flags(sess)
            return sess.public_state()
        target = normalize_input_url(raw_url)
        if not target:
            scheme = urlparse(raw_url.strip()).scheme.lower()
            if scheme and scheme not in ALLOWED_SCHEMES:
                raise ValueError(f"不支持的协议：{scheme}（只允许 http/https）")
            raise ValueError("不是有效的网址")
        sess.target_url = target
        sess.url = target
        sess.loading = True
        await self._push_state(sess)
        try:
            await sess.page.goto(target, wait_until="commit", timeout=NAV_TIMEOUT_MS)
        except Exception as exc:
            # 导航失败也要把地址栏摆正：用户至少知道自己输到了什么
            sess.url = target
            sess.loading = False
            sess.target_url = ""
            await self._refresh_nav_flags(sess)
            raise RuntimeError(f"打开失败：{exc}") from exc
        finally:
            sess.loading = False
            sess.target_url = ""
        sess.touch()
        await self._refresh_nav_flags(sess)
        # 导航后重启 screencast：page.goto() 会令 Chromium 内部的合成器切换到新文档，
        # 原有 screencast 帧流被中断。若前端仍在观看（streaming=True），必须重新发
        # startScreencast，否则帧流永久停止，用户看到画面定格或白屏。
        # 导航后页面被重建，重置 handlers_bound 允许新 CDP 会话重新绑定
        sess.handlers_bound = False
        await self._restart_screencast_if_streaming(sess)
        return sess.public_state()

    async def go_back(self, session_id: str) -> Dict[str, Any]:
        sess = await self.get(session_id)
        if sess is None:
            raise ValueError("标签页不存在")
        await sess.page.go_back(wait_until="commit", timeout=NAV_TIMEOUT_MS)
        await self._refresh_nav_flags(sess)
        sess.handlers_bound = False
        await self._restart_screencast_if_streaming(sess)
        return sess.public_state()

    async def go_forward(self, session_id: str) -> Dict[str, Any]:
        sess = await self.get(session_id)
        if sess is None:
            raise ValueError("标签页不存在")
        await sess.page.go_forward(wait_until="commit", timeout=NAV_TIMEOUT_MS)
        await self._refresh_nav_flags(sess)
        sess.handlers_bound = False
        await self._restart_screencast_if_streaming(sess)
        return sess.public_state()

    async def reload(self, session_id: str, ignore_cache: bool = False) -> Dict[str, Any]:
        sess = await self.get(session_id)
        if sess is None:
            raise ValueError("标签页不存在")
        if ignore_cache:
            try:
                cdp = await self._ensure_cdp(sess)
                await cdp.send("Page.reload", {"ignoreCache": True})
                await self._refresh_nav_flags(sess)
                sess.handlers_bound = False
                await self._restart_screencast_if_streaming(sess)
                return sess.public_state()
            except Exception as exc:
                logger.debug(f"[WebBrowser] cdp ignoreCache reload 降级: {exc}")
        await sess.page.reload(wait_until="commit", timeout=NAV_TIMEOUT_MS)
        await self._refresh_nav_flags(sess)
        sess.handlers_bound = False
        await self._restart_screencast_if_streaming(sess)
        return sess.public_state()

    async def stop(self, session_id: str) -> Dict[str, Any]:
        """停止当前标签页加载（对标 Chrome/Edge 停止按钮）。"""
        sess = await self.get(session_id)
        if sess is None:
            raise ValueError("标签页不存在")
        if sess.page:
            try:
                await sess.page.evaluate("() => window.stop()")
            except Exception as exc:
                logger.debug(f"[WebBrowser] window.stop 异常: {exc}")
        sess.loading = False
        await self._refresh_nav_flags(sess)
        return sess.public_state()

    async def capture_still(self, session_id: str) -> bytes:
        """抓一张**无损静帧**（PNG）—— 用户停下滚动后用来顶掉屏幕流里的 JPEG 帧。

        为什么要单独这一张：屏幕流走 JPEG 是为了滚动时的 52fps，但 JPEG 的 8×8 DCT
        在黑字白底的锐边上必然留下振铃/蚊噪 —— 分辨率已经是 1:1 了，读字时看着却
        还是「糊」。阅读时画面 99% 是静止的，所以输入停顿后补一张无损图，读到的就
        是像素级原图；滚动中的画面仍由 JPEG 流负责，运动本身会掩盖那些伪影。

        本机实测（1580×957，同一页）：PNG **72KB / 84ms**，比 JPEG q90（128KB / 72ms）
        更小且完全无损 —— 界面截图大片纯色，PNG 的滤波 + deflate 比 DCT 高效得多。
        纯图页面 PNG 会涨到 MB 级，但这是**一次性的**（不是每帧），本机回环上传
        仍是毫秒级，不进帧率热路径。

        出图尺寸与屏幕流帧一致（`Emulation.setDeviceMetricsOverride` 的
        deviceScaleFactor 已把截图拉到渲染密度倍），前端直接画进同一个 canvas。
        """
        sess = await self.get(session_id)
        if sess is None:
            raise ValueError("标签页不存在")
        cdp = await self._ensure_cdp(sess)
        shot = await cdp.send("Page.captureScreenshot", {"format": "png"})
        return base64.b64decode(shot.get("data") or "")

    async def get_page_text_content(self, session_id: str, max_chars: int = 6000) -> Dict[str, Any]:
        """提取指定标签页的正文文本与结构信息（用于 AI 阅读分析）。"""
        sess = await self.get(session_id)
        if sess is None:
            raise ValueError("标签页不存在")
        if not sess.page:
            return {"title": sess.title, "url": sess.public_url(), "content": "", "error": "页面未就绪"}
        try:
            data = await sess.page.evaluate("""() => {
                const title = document.title || '';
                const headings = Array.from(document.querySelectorAll('h1, h2, h3'))
                    .slice(0, 15)
                    .map(h => (h.innerText || '').trim())
                    .filter(Boolean);
                const clone = document.body ? document.body.cloneNode(true) : null;
                if (!clone) return { title, headings, text: '' };
                const noise = clone.querySelectorAll('script, style, noscript, nav, footer, svg, iframe');
                noise.forEach(n => n.remove());
                const rawText = (clone.innerText || clone.textContent || '').replace(/\\s+/g, ' ').trim();
                return { title, headings, text: rawText };
            }""")
            full_text = data.get("text", "")
            truncated = full_text[:max_chars] if len(full_text) > max_chars else full_text
            if len(full_text) > max_chars:
                truncated += f"\n... [剩余 {len(full_text) - max_chars} 字已截断]"
            return {
                "title": data.get("title") or sess.title,
                "url": sess.public_url(),
                "headings": data.get("headings", []),
                "content": truncated,
                "total_chars": len(full_text),
            }
        except Exception as exc:
            logger.warning("[WebBrowser] 提取页面文本异常: %s", exc)
            return {
                "title": sess.title,
                "url": sess.public_url(),
                "content": "",
                "error": str(exc),
            }

    async def get_selected_text(self, session_id: str) -> Dict[str, Any]:
        """获取当前页面选中的文本（划词入库）"""
        sess = self.get_session(session_id)
        if not sess or not sess.page:
            return {"text": "", "url": "", "title": ""}
        try:
            data = await sess.page.evaluate("""() => {
                const sel = window.getSelection ? window.getSelection().toString() : '';
                return {
                    text: (sel || '').trim(),
                    url: window.location.href,
                    title: document.title || ''
                };
            }""")
            return {
                "text": data.get("text", "") if isinstance(data, dict) else "",
                "url": (data.get("url") if isinstance(data, dict) else "") or sess.public_url(),
                "title": (data.get("title") if isinstance(data, dict) else "") or sess.title,
            }
        except Exception as exc:
            logger.debug("[WebBrowser] 获取选中文本失败: %s", exc)
            return {"text": "", "url": sess.public_url(), "title": sess.title}

    async def extract_novel_meta(self, session_id: str) -> Dict[str, Any]:
        """从当前页面提取小说元数据（拆书雷达）"""
        sess = self.get_session(session_id)
        if not sess or not sess.page:
            return {"is_novel": False, "title": "", "author": "", "intro": "", "book_id": "", "platform": "unknown"}
        try:
            data = await sess.page.evaluate("""() => {
                const href = window.location.href || '';
                const title = document.title || '';
                let bookId = '';
                let platform = 'unknown';

                if (href.includes('fanqie.com') || href.includes('fqnovel.com')) {
                    platform = 'fanqie';
                    const m = href.match(/(?:page|reader|book)\\/(\\d+)/);
                    if (m) bookId = m[1];
                } else if (href.includes('qidian.com')) {
                    platform = 'qidian';
                    const m = href.match(/info\\/(\\d+)/);
                    if (m) bookId = m[1];
                } else if (href.includes('faloo.com')) {
                    platform = 'faloo';
                    const m = href.match(/(\\d+)\\.html/);
                    if (m) bookId = m[1];
                }

                const nameEl = document.querySelector('.info-name, .book-name, h1, .book-info h1, .title, .detail-title');
                const authorEl = document.querySelector('.author-name, .author, .writer, .book-info .author');
                const introEl = document.querySelector('.abstract, .intro, .book-intro, .page-abstract, .book-info-detail');
                const readerContentEl = document.querySelector('.muye-reader-content, .article-content, .read-content, #content, .content, .reading-content');

                const bookName = nameEl ? (nameEl.innerText || '').trim() : '';
                const author = authorEl ? (authorEl.innerText || '').replace(/^作者[：:]\\s*/, '').trim() : '';
                const intro = introEl ? (introEl.innerText || '').trim() : '';
                const readerSample = readerContentEl ? (readerContentEl.innerText || '').slice(0, 5000).trim() : '';

                const isNovel = Boolean(bookId || (platform !== 'unknown') || (bookName && (author || intro)));

                return {
                    is_novel: isNovel,
                    platform,
                    book_id: bookId,
                    title: bookName || title,
                    author,
                    intro,
                    sample_text: readerSample,
                    url: href
                };
            }""")
            return data if isinstance(data, dict) else {"is_novel": False, "title": sess.title, "author": "", "intro": "", "book_id": "", "platform": "unknown"}
        except Exception as exc:
            logger.debug("[WebBrowser] 提取小说元数据失败: %s", exc)
            return {"is_novel": False, "title": sess.title, "author": "", "intro": "", "book_id": "", "platform": "unknown"}

    async def observe_page(
        self, sess: BrowserSession, selector: str = "", expected_text: str = ""
    ) -> Dict[str, Any]:
        """一次廉价页面观察：条件等待与前后指纹对比都读它。

        返回的 9 个字段全是标量（url/title/ready_state/text_length/child_count/
        text_hash/resource_count/selector_matches/text_found），**不含 DOM 文本本体** ——
        AI 只需要「页面变没变、元素出现没、文字出现没」，dump DOM 既慢又灌爆上下文。

        页面已关或 JS 卡死时返回兜底观察而不是抛异常：观察失败只能说明「看不出来」，
        不该把一次可能已经生效的动作变成异常。
        """
        if sess is None or getattr(sess, "page", None) is None:
            return _fallback_observation(sess)
        try:
            raw = await sess.page.evaluate(
                PAGE_OBSERVATION_JS, [selector or "", expected_text or ""]
            )
        except Exception as exc:
            logger.debug("[WebBrowser] 页面观察失败（返回兜底观察）: %s", exc)
            return _fallback_observation(sess)
        return raw if isinstance(raw, dict) else _fallback_observation(sess)

    def list_active_sessions(self) -> List[Dict[str, Any]]:
        """列出所有活跃标签页状态"""
        return [sess.public_state() for sess in self._sessions.values()]

    def _bind_cdp_handlers(self, sess: BrowserSession, cdp: DirectCdpSession) -> None:
        """为指定的 CDP 实例挂载帧监听与状态变化回调"""
        async def _on_frame(params: Dict[str, Any]) -> None:
            try:
                await cdp.send(
                    "Page.screencastFrameAck",
                    {"sessionId": params.get("sessionId", 0)},
                )
            except Exception as exc:
                logger.debug("[WebBrowser] 帧确认失败（页面可能已关闭）: %s", exc)

            data = params.get("data")
            if not data:
                return
            meta = params.get("metadata") or {}
            for sub in list(sess.frame_subs):
                try:
                    await sub(data, meta)
                except Exception as exc:
                    logger.debug("[WebBrowser] 推帧给订阅者失败: %s", exc)

        def _on_state_change(frame=None) -> None:
            if frame is not None and sess.page is not None:
                try:
                    if frame != sess.page.main_frame:
                        return
                except Exception as exc:
                    logger.debug("[WebBrowser] 检查主 frame 异常: %s", exc)
            asyncio.create_task(self._push_state(sess))

        cdp.on("Page.screencastFrame", _on_frame)
        if sess.page is not None:
            sess.page.on("framenavigated", lambda f: _on_state_change(f))
            sess.page.on("load", lambda: _on_state_change())
        sess.handlers_bound = True

    async def _restart_screencast_if_streaming(self, sess: BrowserSession) -> None:
        """导航后恢复 screencast 流。

        page.goto() / go_back() / go_forward() / reload() 后，CDP 屏幕流会被
        Chromium 内部重置（新文档的合成器接管了渲染管线），必须重新发
        Page.startScreencast 才能让帧继续推来。
        若 sess.streaming=False 说明前端没有在看，跳过（空推帧徒耗 CPU）。
        """
        if not sess.streaming:
            return
        try:
            cdp = await self._ensure_cdp(sess)
            if not sess.handlers_bound:
                self._bind_cdp_handlers(sess, cdp)
            await cdp.send(
                "Page.startScreencast",
                {
                    "format": "jpeg",
                    "quality": SCREENCAST_QUALITY,
                    "maxWidth": int(MAX_VIEWPORT[0] * self.render_scale),
                    "maxHeight": int(MAX_VIEWPORT[1] * self.render_scale),
                    "everyNthFrame": 1,
                },
            )
        except Exception as exc:
            if "already active" not in str(exc).lower():
                logger.debug("[WebBrowser] 导航后重启 screencast 失败 (%s): %s", sess.id, exc)

    async def _refresh_nav_flags(self, sess: BrowserSession) -> None:
        # 前进/后退可用性交给 CDP。页面 JS 里的 history.state.idx 只有用 pushState
        # 的应用才有，普通站点上是 null —— 据此算出来的 can_go_forward 永远是 False
        # （实测：后退回新标签页后，前进按钮仍然灰着，用户以为前进坏了）。
        # Page.getNavigationHistory 给的是浏览器进程里的真实索引，与工具栏同源。
        try:
            cdp = await self._ensure_cdp(sess)
            hist = await cdp.send("Page.getNavigationHistory")
            idx = int(hist.get("currentIndex") or 0)
            entries = hist.get("entries") or []
            sess.can_go_back = idx > 0
            sess.can_go_forward = idx < len(entries) - 1
        except Exception as exc:
            logger.debug("[WebBrowser] 导航历史读取失败: %s", exc)

        try:
            # 一次 evaluate 拿全 href/title/视口（原来拆成 3 次往返，每次状态推送都
            # 白花 2 个 RTT：状态推送在导航/加载/resize 时都会触发，这里是最热路径之一）
            info = await sess.page.evaluate(
                """() => ({
                    href: location.href,
                    title: document.title,
                    w: window.innerWidth,
                    h: window.innerHeight,
                })"""
            )
            if isinstance(info, dict):
                eval_href = info.get("href") or sess.page.url
                if sess.loading and sess.target_url and eval_href in ("about:blank", NEW_TAB_URL, ""):
                    sess.url = sess.target_url
                else:
                    sess.url = eval_href
                sess.title = info.get("title") or ""
                sess.viewport_w = int(info.get("w") or 0)
                sess.viewport_h = int(info.get("h") or 0)
            else:
                eval_href = sess.page.url
                if sess.loading and sess.target_url and eval_href in ("about:blank", NEW_TAB_URL, ""):
                    sess.url = sess.target_url
                else:
                    sess.url = eval_href
                sess.title = await sess.page.title()
        except Exception as exc:
            logger.debug("[WebBrowser] 状态刷新失败: %s", exc)
            # 页面把 JS 卡死/禁用时 evaluate 会抛——地址栏不能因此显示过期网址，
            # 退回 CDP 层拿（page.url 走的是浏览器进程，不依赖页面 JS）
            try:
                eval_href = sess.page.url
                if sess.loading and sess.target_url and eval_href in ("about:blank", NEW_TAB_URL, ""):
                    sess.url = sess.target_url
                else:
                    sess.url = eval_href
                sess.title = await sess.page.title()
            except Exception as inner:
                logger.debug("[WebBrowser] CDP 兜底状态读取也失败: %s", inner)

    async def refresh_state(self, sess: BrowserSession) -> None:
        """GET /sessions/{id} 要返回**当前**状态。

        nav 标志与视口都可能在上次读取之后变过（页面自己跳转、拖宽了窗口…），
        不刷新就是给前端一份过期数据。
        """
        await self._refresh_nav_flags(sess)

    def _on_navigated(self, sess: BrowserSession, frame: Any) -> None:
        # 只认主 frame：页面里的 iframe 跳转不该改地址栏
        try:
            if frame != sess.page.main_frame:
                return
        except Exception as exc:
            # page 已关时读 main_frame 会抛；此时无法判断是否主 frame，直接不改地址栏
            logger.debug("[WebBrowser] framenavigated 回调时页面已关闭: %s", exc)
            return
        sess.url = frame.url
        sess.touch()

    def _on_load(self, sess: BrowserSession) -> None:
        sess.loading = False
        sess.touch()

    # ---------- 屏幕流（CDP） ----------

    async def start_stream(self, session_id: str, on_frame, on_state) -> None:
        """开始推帧。on_frame(data_url, meta) / on_state(state_dict) 都是异步回调。

        同一 session 可被多条 WS 订阅（前端断线重连时新旧连接会短暂并存），
        回调挂进订阅者列表由**唯一一个** CDP handler 分发。
        """
        sess = await self.get(session_id)
        if sess is None:
            sess = await self.create_session(session_id)
        await self._ensure_cdp(sess)

        if on_frame not in sess.frame_subs:
            sess.frame_subs.append(on_frame)
        if on_state not in sess.state_subs:
            sess.state_subs.append(on_state)

        # handler 只挂一次：重复挂会累积，旧 handler 闭包里是已断开的 on_state
        if not sess.handlers_bound and sess.cdp is not None:
            self._bind_cdp_handlers(sess, sess.cdp)

        # **幂等启动**：重连的空窗期里新旧两条 WS 会并存，第二条也会走到这里，
        # 而 CDP 对重复启动是**报错**的：
        #   "Protocol error (Page.startScreencast): Screencast is already active"
        # 放出去会让 API 层把新连接当失败关掉（实测踩到）。所以每次都发、
        # 把「已在跑」当成功——顺带自愈 streaming 位与 CDP 实况不一致的情况。
        try:
            await sess.cdp.send(
                "Page.startScreencast",
                {
                    "format": "jpeg",
                    # 质量取值与实测矩阵见 SCREENCAST_QUALITY：85 卡在「质量↔帧率
                    # 断崖」（85→90 掉 24fps）之前，再高换不到画质却要赔帧率。
                    "quality": SCREENCAST_QUALITY,
                    # 上限必须跟着渲染密度放大，否则大容器时 CDP 会把
                    # 已经渲染好的高分辨率帧又缩回去——白渲染一场。
                    # 密度是小数（DPR 1.25），乘完必须取整 —— CDP 要整数像素。
                    "maxWidth": int(MAX_VIEWPORT[0] * self.render_scale),
                    "maxHeight": int(MAX_VIEWPORT[1] * self.render_scale),
                    "everyNthFrame": 1,
                },
            )
            sess.streaming = True
        except Exception as exc:
            if "already active" not in str(exc).lower():
                raise
            sess.streaming = True
            logger.debug("[WebBrowser] startScreencast 本来就在跑: %s", exc)
        await self._push_state(sess)

    async def _push_state(self, sess: BrowserSession) -> None:
        try:
            await self._refresh_nav_flags(sess)
            state = sess.public_state()
        except Exception as exc:
            logger.debug("[WebBrowser] 状态推送失败: %s", exc)
            return
        for sub in list(sess.state_subs):
            try:
                await sub(state)
            except Exception as exc:
                logger.debug("[WebBrowser] 状态推送给订阅者失败: %s", exc)

    async def stop_stream(
        self,
        session_id: str,
        on_frame=None,
        on_state=None,
    ) -> None:
        """退订。**还有别的订阅者在就绝不能 stopScreencast**，否则会把别人
        的画面一起掐掉 —— 表现为重连后画布永久定格（实测 bug）。

        不传回调 = 无条件关停（关会话/关停服务时用）。
        """
        sess = self._sessions.get(session_id)
        if sess is None:
            return
        if on_frame is None and on_state is None:
            sess.frame_subs.clear()
            sess.state_subs.clear()
        else:
            if on_frame in sess.frame_subs:
                sess.frame_subs.remove(on_frame)
            if on_state in sess.state_subs:
                sess.state_subs.remove(on_state)
            if sess.frame_subs or sess.state_subs:
                return  # 还有别人在看，别断流
        sess.streaming = False
        if sess.cdp is None:
            return
        try:
            await sess.cdp.send("Page.stopScreencast")
        except Exception as exc:
            logger.debug("[WebBrowser] 停止推帧失败（前端已断开）: %s", exc)

    # ---------- 输入注入 ----------
    #
    # 分三层：input_event（合并入队，不阻塞）→ _input_pump_loop（唯一消费者）
    # → _dispatch_input（真正 await CDP）。见 BrowserSession 里「输入合并」的注释。

    async def input_event(self, session_id: str, ev: Dict[str, Any]) -> None:
        """合并入队。**这里绝不能 await CDP**：一次注入约 16ms，串行 await 会让
        队列按生产速率的 2 倍堆积，页面越跟越不上手。"""
        sess = await self.get(session_id)
        if sess is None:
            return
        sess.touch()
        kind = ev.get("type")
        if kind == "move":
            # 中间位置对最终落点没有意义，只留最新一条
            sess.pending_move = (ev.get("x", 0), ev.get("y", 0))
        elif kind == "wheel":
            # 累加位移：合并的是事件，滚动总距离不丢
            w = sess.pending_wheel
            if w is None:
                w = {"dx": 0.0, "dy": 0.0, "x": None, "y": None}
                sess.pending_wheel = w
            w["dx"] += float(ev.get("dx", 0) or 0)
            w["dy"] += float(ev.get("dy", 0) or 0)
            if ev.get("x") is not None and ev.get("y") is not None:
                w["x"] = ev.get("x")
                w["y"] = ev.get("y")
        elif kind == "move_resize":
            # 拖动侧栏时前端会连发几十次，只留最新尺寸（下游还会按视口去重）
            sess.pending_resize = {
                "type": "move_resize",
                "width": ev.get("width"),
                "height": ev.get("height"),
            }
        else:
            # 离散事件必须保序：先把已挂起的合并事件落成队列条目，再排它自己，
            # 否则「按下」会插到更早的移动之前（顺序错乱 → 点偏）
            self._freeze_pending(sess)
            sess.discrete_inputs.append(ev)
        self._ensure_input_pump(sess)

    @staticmethod
    def _freeze_pending(sess: BrowserSession) -> None:
        """把挂起的合并事件（move/wheel/resize）按发生顺序固化进离散队列。"""
        if sess.pending_move is not None:
            mx, my = sess.pending_move
            sess.pending_move = None
            sess.discrete_inputs.append({"type": "move", "x": mx, "y": my})
        if sess.pending_wheel is not None:
            w = sess.pending_wheel
            sess.pending_wheel = None
            sess.discrete_inputs.append({"type": "wheel", **w})
        if sess.pending_resize is not None:
            sess.discrete_inputs.append(sess.pending_resize)
            sess.pending_resize = None

    def _ensure_input_pump(self, sess: BrowserSession) -> None:
        pump = sess.input_pump
        if pump is None or pump.done():
            sess.input_pump = asyncio.create_task(self._input_pump_loop(sess))
        sess.input_flag.set()

    async def _input_pump_loop(self, sess: BrowserSession) -> None:
        """唯一消费者：把合并后的输入注入浏览器，**不 await CDP 回执**。

        一次注入的 CDP 往返实测 ~20ms（正好一帧）。旧实现在泵里逐条 await 它，
        注入速率被锁死在 ~50 条/秒：前端按 60Hz 发滚动，实际只注进去一半，
        交付帧率掉到 30fps（实测 app_chain 31fps，而浏览器侧天花板 59.8fps）。

        现在连续事件（move/wheel）「发出去就返回」，只用在飞窗口做背压；注入速率
        回到输入产生速率，滚动交给浏览器合成器按 vsync 出帧。离散事件（点击/按键）
        仍等完成 —— 它们频率低，且必须与连续事件严格保序（注入前先等连续事件落地）。
        """
        try:
            while True:
                # 1) 离散事件优先，保序：先等连续事件全部落地再注入
                if sess.discrete_inputs:
                    await self._drain_input(sess)
                    ev = sess.discrete_inputs.popleft()
                    sess.input_busy = True
                    try:
                        await self._dispatch_input(sess, ev)
                    finally:
                        sess.input_busy = False
                    continue
                move = sess.pending_move
                wheel = sess.pending_wheel
                resize = sess.pending_resize
                # 2) 没有待办就睡到下一次输入
                if move is None and wheel is None and resize is None:
                    await sess.input_flag.wait()
                    sess.input_flag.clear()
                    continue
                sess.pending_move = None
                sess.pending_wheel = None
                sess.pending_resize = None
                # 3) wheel 自带坐标时不必再单独 move 一次（前端每帧 move+wheel
                #    坐标相同）——省掉一次 20ms 的 CDP 往返
                if wheel is not None and wheel.get("x") is not None:
                    move = None
                if move is not None:
                    self._fire_input(sess, {"type": "move", "x": move[0], "y": move[1]})
                if wheel is not None:
                    self._fire_input(sess, {"type": "wheel", **wheel})
                if resize is not None:
                    # 视口自适应会触发整页 relayout，必须等它落地再继续
                    await self._dispatch_input(sess, resize)
                await self._settle_input(sess)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("[WebBrowser] 输入泵退出: %s", exc)

    @staticmethod
    def _reap_cdp(bucket: set, task: "asyncio.Future") -> None:
        """后台 CDP 任务的收尾：移出在飞集合 + 消费异常。

        不消费异常会在事件循环里留下 "Future exception was never retrieved"
        （页面关闭时 ack/注入必然抛），污染日志。
        """
        bucket.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.debug("[WebBrowser] 后台 CDP 任务失败: %s", exc)

    def _fire_input(self, sess: BrowserSession, ev: Dict[str, Any]) -> None:
        """把一次注入排进后台，不等待 CDP 回执（回执 ~20ms，等它就把速率锁死）。"""
        task = asyncio.ensure_future(self._dispatch_input(sess, ev))
        sess.inflight_input.add(task)
        task.add_done_callback(lambda t: self._reap_cdp(sess.inflight_input, t))

    async def _settle_input(self, sess: BrowserSession) -> None:
        """让本轮排出的注入有机会真正发出，并在飞过多时背压。"""
        await asyncio.sleep(0)
        while len(sess.inflight_input) >= MAX_INFLIGHT_INPUT:
            await asyncio.wait(
                list(sess.inflight_input), return_when=asyncio.FIRST_COMPLETED
            )

    async def _drain_input(self, sess: BrowserSession) -> None:
        """等所有在飞注入落地（离散事件注入前的保序屏障）。"""
        while sess.inflight_input:
            await asyncio.wait(
                list(sess.inflight_input), return_when=asyncio.FIRST_COMPLETED
            )

    async def wait_input_idle(self, session_id: str, timeout: float = 2.0) -> bool:
        """等某会话的输入泵把挂起事件全部派发完（测试与关停用）。

        返回是否在超时前排空。
        """
        sess = self._sessions.get(session_id)
        if sess is None:
            return True
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if (
                not sess.input_busy
                and not sess.discrete_inputs
                and sess.pending_move is None
                and sess.pending_wheel is None
                and sess.pending_resize is None
                and not sess.inflight_input
            ):
                return True
            await asyncio.sleep(0.005)
        return False

    async def _dispatch_input(self, sess: BrowserSession, ev: Dict[str, Any]) -> None:
        kind = ev.get("type")
        page = sess.page
        if page is None:
            return
        try:
            if kind in ("move", "down", "up", "click", "dblclick", "wheel", "contextmenu"):
                await self._dispatch_pointer(sess, ev)
            elif kind == "move_resize":
                # 窗口自适应：容器多大视口就多大，页面按真实宽度排版
                #（否则 1440 的页面塞进 900 的面板 → 右边一片留白 + 横向滚动条）。
                # 同尺寸直接跳过：setDeviceMetricsOverride 会触发整页 relayout，
                # 拖动侧栏时前端可能连发几十次，重复调用只会白烧 CPU 并让帧闪烁。
                # 比较对象是 sess.viewport_w/h，**不是** page.viewport_size ——
                # 后者在 CDP 覆盖后是陈旧值，会让「已生效」被误判成「没生效」而反复重设。
                size = clamp_viewport(ev.get("width"), ev.get("height"))
                if size["width"] != sess.viewport_w or size["height"] != sess.viewport_h:
                    await self._apply_viewport(sess, size["width"], size["height"])
            elif kind == "key":
                key = ev.get("key")
                if key:
                    await page.keyboard.press(key)
            elif kind == "type":
                text = ev.get("text", "")
                if text:
                    await page.keyboard.insert_text(text)
            elif kind == "evaluate":
                script = ev.get("script", "")
                if script:
                    await page.evaluate(script)
        except Exception as exc:
            if kind == "move_resize":
                # 视口自适应失败就是「画面不跟」的直接嫌疑，debug 级别等于看不见——
                # 上次排查花了很久才定位到帧流，就是因为这类错误被静默吞掉
                logger.warning("[WebBrowser] 视口自适应失败: %s", exc)
            else:
                logger.debug("[WebBrowser] 输入注入失败(%s): %s", kind, exc)

    async def _dispatch_pointer(self, sess: BrowserSession, ev: Dict[str, Any]) -> None:
        """鼠标类输入（move/down/up/click/dblclick/wheel）。

        **有直连通道就走 CDP `Input.dispatchMouseEvent`**：单次往返 ~0.2-1ms，而
        Playwright 的 `page.mouse` 要经 Node 管道 ~16-20ms —— 滚动/拖拽的手感差别
        就在这里。拿不到直连通道时退回 `page.mouse`，功能一致只是延迟高。
        """
        kind = ev.get("type")
        direct = sess.cdp if sess.cdp is not None else None
        page = sess.page

        if direct is None:
            if kind == "move":
                mx, my = ev.get("x", 0), ev.get("y", 0)
                await page.mouse.move(mx, my)
                sess.last_pointer = (mx, my)
            elif kind == "down":
                await page.mouse.down()
            elif kind == "up":
                await page.mouse.up()
            elif kind == "click":
                cx, cy = ev.get("x", 0), ev.get("y", 0)
                await page.mouse.click(cx, cy, click_count=ev.get("count", 1))
                sess.last_pointer = (cx, cy)
            elif kind == "dblclick":
                cx, cy = ev.get("x", 0), ev.get("y", 0)
                await page.mouse.dblclick(cx, cy)
                sess.last_pointer = (cx, cy)
            elif kind == "wheel":
                wx, wy = ev.get("x"), ev.get("y")
                if wx is not None and wy is not None and sess.last_pointer != (wx, wy):
                    await page.mouse.move(wx, wy)
                    sess.last_pointer = (wx, wy)
                await page.mouse.wheel(ev.get("dx", 0), ev.get("dy", 0))
            elif kind == "contextmenu":
                cx, cy = ev.get("x", 0), ev.get("y", 0)
                await page.mouse.click(cx, cy, button="right")
                sess.last_pointer = (cx, cy)
            return

        async def _mouse(etype, x, y, button="none", buttons=0, click_count=0, dx=0, dy=0):
            params = {
                "type": etype, "x": x, "y": y,
                "button": button, "buttons": buttons, "clickCount": click_count,
            }
            if etype == "mouseWheel":
                params["deltaX"] = dx
                params["deltaY"] = dy
            await direct.send("Input.dispatchMouseEvent", params)

        if kind == "move":
            mx, my = ev.get("x", 0), ev.get("y", 0)
            await _mouse("mouseMoved", mx, my, buttons=sess.pressed_buttons)
            sess.last_pointer = (mx, my)
        elif kind == "down":
            x, y = sess.last_pointer or (0, 0)
            sess.pressed_buttons |= 1
            await _mouse("mousePressed", x, y, button="left", buttons=1, click_count=1)
        elif kind == "up":
            x, y = sess.last_pointer or (0, 0)
            sess.pressed_buttons &= ~1
            await _mouse("mouseReleased", x, y, button="left", buttons=0, click_count=1)
        elif kind == "click":
            cx, cy = ev.get("x", 0), ev.get("y", 0)
            count = int(ev.get("count", 1) or 1)
            await _mouse("mouseMoved", cx, cy, buttons=sess.pressed_buttons)
            await _mouse("mousePressed", cx, cy, button="left", buttons=1, click_count=count)
            await _mouse("mouseReleased", cx, cy, button="left", buttons=0, click_count=count)
            sess.last_pointer = (cx, cy)
        elif kind == "dblclick":
            cx, cy = ev.get("x", 0), ev.get("y", 0)
            await _mouse("mouseMoved", cx, cy, buttons=sess.pressed_buttons)
            for count in (1, 2):
                await _mouse("mousePressed", cx, cy, button="left", buttons=1, click_count=count)
                await _mouse("mouseReleased", cx, cy, button="left", buttons=0, click_count=count)
            sess.last_pointer = (cx, cy)
        elif kind == "contextmenu":
            cx, cy = ev.get("x", 0), ev.get("y", 0)
            await _mouse("mouseMoved", cx, cy, buttons=2)
            await _mouse("mousePressed", cx, cy, button="right", buttons=2, click_count=1)
            await _mouse("mouseReleased", cx, cy, button="right", buttons=0, click_count=1)
            sess.last_pointer = (cx, cy)
        elif kind == "wheel":
            # CDP 的 mouseWheel 自带坐标 —— 不再需要「先 move 再滚」那一次往返，
            # 且作用点始终与光标一致（老实现漏发坐标时会出现「怎么滚都不动」）。
            wx, wy = ev.get("x"), ev.get("y")
            if wx is None or wy is None:
                wx, wy = sess.last_pointer or (sess.viewport_w // 2, sess.viewport_h // 2)
            await _mouse("mouseWheel", wx, wy, buttons=sess.pressed_buttons,
                         dx=ev.get("dx", 0), dy=ev.get("dy", 0))
            sess.last_pointer = (wx, wy)


# 全局单例
_service: Optional[WebBrowserService] = None


def get_web_browser_service() -> WebBrowserService:
    global _service
    if _service is None:
        _service = WebBrowserService()
    return _service


def decode_frame(data_url: str) -> bytes:
    """把 CDP 的 data URL 解成 JPEG 字节（前端可以直接 <img src> 或 canvas 画）。"""
    if "," in data_url:
        data_url = data_url.split(",", 1)[1]
    return base64.b64decode(data_url)