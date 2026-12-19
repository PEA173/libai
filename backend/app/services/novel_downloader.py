"""
novel_downloader.py - 番茄小说全本下载管线服务

编排完整的下载流程：
1. 用户请求下载（通过 book_id）
2. 检查本地 DB 中已下载的章节（断点续传）
3. 从番茄小说 API 获取章节列表
4. 对每个缺失章节：获取内容 → 提取字体 → GlyphHashEngine 解密 → 存入 DB
5. 通过回调/队列机制报告进度

API 端点：
- 章节列表: https://fanqienovel.com/api/reader/directory/detail?bookId={book_id}
- 章节内容: https://fanqienovel.com/api/reader/full?itemId={chapter_item_id}
- 书籍信息: https://fanqienovel.com/page/{book_id} (HTML ld+json)
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import shutil
import time
import time
import urllib.parse
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

import httpx
from loguru import logger

from app.services.cookie_manager import CookieManager, cookie_manager
from app.services.content_cleaner import get_content_cleaner
from app.services.glyph_hash_engine import GlyphHashEngine, get_glyph_hash_engine
from app.services.novel_database import NovelDatabase, get_novel_database
from app.services.proactive_conversation import notify_intention

# ─── 常量 ────────────────────────────────────────────────────────────────────────

# 番茄小说 API 端点
FANQIE_DIRECTORY_URL = "https://fanqienovel.com/api/reader/directory/detail"
FANQIE_CHAPTER_URL = "https://fanqienovel.com/api/reader/full"
FANQIE_BOOK_PAGE_URL = "https://fanqienovel.com/page/{book_id}"
FANQIE_READER_PAGE_URL = "https://fanqienovel.com/reader/{item_id}"

# 请求控制（V10.2 速度优先：单本≤60s 目标，原值见注释）
MIN_DELAY = 0.1  # 最小请求间隔（秒）（原 0.3）
MAX_DELAY = 0.3  # 最大请求间隔（秒）（原 1.0）
MAX_RETRIES = 2  # 单章最大重试次数（原 5，收紧以控总时长）
BACKOFF_BASE = 1.5  # 指数退避基数（原 2.0，放缓增长避免长阻塞）
BACKOFF_MAX = 8.0  # 最大退避时间（秒）（原 60.0，避免单章阻塞拖垮整本）
BATCH_SIZE = 20  # 批量写入 DB 的章节数
CHAPTER_CONCURRENCY = int(os.getenv("CHAPTER_CONCURRENCY", "20"))  # 单本书内并发下载章节数（原 8，提速 2.5 倍）
BOOK_SOURCE_CONCURRENCY = int(os.getenv("BOOK_SOURCE_CONCURRENCY", "20"))  # 书源通道单批次并发章节数（V10.2 新增）
# V26.1: API 解密网关并发度与请求间隔（原为纯串行 + 0.5s/章，1000 章要 25~40 分钟）
# V26.6: 默认降速——高并发+短间隔的突发请求极易触发网关风控（IP 封禁），
# 改为「慢而稳」：并发 3、基础间隔 0.5s，并叠加自适应冷却（见下方 adaptive）
API_GATEWAY_CONCURRENCY = int(os.getenv("API_GATEWAY_CONCURRENCY", "3"))
API_GATEWAY_DELAY = float(os.getenv("API_GATEWAY_DELAY", "0.5"))
DOWNLOAD_TIMEOUT_SECONDS = 55  # 单本下载总时长软上限（秒），超时返回 partial（V10.2 新增）


def _phase2_budget_for(max_chapters: Optional[int], actual_count: Optional[int] = None) -> float:
    """Phase2（书源 VIP 通道）软超时预算随下载量伸缩。

    原固定 40s 只够试读级下载（约 50-60 章）；拆书/书库全本下载
    （max_chapters=100+）若沿用 40s 会在中途被掐断，表现为
    「入库 69/100 章」式缺章（实测：10 免费 + 59 VIP = 恰好停在第 69 章）。
    书源实测吞吐约 1.5 章/秒，取 2.5s/章 已含 60%+ 余量；上限 240s 防失控。

    V26.1: max_chapters=None（全本）时原公式落到 (None or 30)*2.5=75s，
    1000 章全本的规则书源阶段刚热身就被掐断，剩余章节全部落入串行
    API 网关慢车道（表现为全本下载几十分钟）。现在全本按实际待抓章节数
    伸缩（actual_count 优先），且上限放开到 1800s。
    """
    count = actual_count or max_chapters or 30
    cap = 1800.0 if max_chapters is None else 240.0
    return max(40.0, min(cap, count * 2.5))

# 内容完整性校验：解码后有效字符数 < 官方字数 × 阈值 → 判定为截断，触发重试
# 实测完整章节有效字数与官方字数 100% 相等，反爬截断章节骤降至 ~8%，
# 故阈值收紧到 95%：既保证一字不差，又容忍极小的字数统计噪声。
COMPLETENESS_THRESHOLD = 0.95  # 完整度阈值（95%），低于则视为内容被截断
COMPLETENESS_RETRIES = 1       # 内容不完整时的额外重试次数（原 2，收紧以控总时长）
# 无官方字数时的绝对字数下限：V10.0 提升至 1000 字，低于此的章节视为残章/广告/占位符
MIN_CHAPTER_CHARS = 1000  # V10.0 零容忍: 质量分 + 1000字下限双重校验

# 备用 API 通道（主通道失败时自动切换）
BACKUP_CHAPTER_URL = "https://api.cengui.cn/api/tomato/content.php"

# 小说 TXT 下载/导出目录（正式版优先走安装目录 downloads，开发版走 DATA_DIR/novels）
from app.core.paths import DATA_DIR as _APP_DATA_DIR
NOVELS_EXPORT_DIR = os.path.abspath(
    os.environ.get("LIZUI_DOWNLOADS_DIR") or str(_APP_DATA_DIR / "novels")
)
os.makedirs(NOVELS_EXPORT_DIR, exist_ok=True)


_CN_NUM_MAP = {
    '零': 0, '〇': 0, '0': 0,
    '一': 1, '1': 1, '壹': 1,
    '二': 2, '2': 2, '贰': 2, '两': 2,
    '三': 3, '3': 3, '叁': 3,
    '四': 4, '4': 4, '肆': 4,
    '五': 5, '5': 5, '伍': 5,
    '六': 6, '6': 6, '陆': 6,
    '七': 7, '7': 7, '柒': 7,
    '八': 8, '8': 8, '捌': 8,
    '九': 9, '9': 9, '玖': 9,
}


def chinese_to_int(s: str) -> int:
    """中文数字与混合数字转阿拉伯整数（支持零到万）。"""
    s = s.strip()
    if s.isdigit():
        return int(s)
    total = 0
    r = 0
    num = 0
    for ch in s:
        if ch in _CN_NUM_MAP:
            num = _CN_NUM_MAP[ch]
        elif ch in ('十', '拾'):
            if num == 0:
                num = 1
            r += num * 10
            num = 0
        elif ch in ('百', '佰'):
            r += (num if num else 1) * 100
            num = 0
        elif ch in ('千', '仟'):
            r += (num if num else 1) * 1000
            num = 0
        elif ch in ('万', '萬'):
            r += num
            total += (r if r else 1) * 10000
            r = 0
            num = 0
    total += r + num
    return total


def extract_chapter_number_from_title(title: str, fallback_idx: int = 1) -> int:
    """从章节标题提取真实原生章节序号。

    1. 优先匹配'第X章/回/节/集/卷/篇'（支持阿拉伯数字与中文数字，支持第0章/第零章）；
    2. 匹配以数字开头的标题（如'001 雷火馆'、'1. 雷火馆'、'1、雷火馆'）；
    3. 若为'序章/序言/自序/前言/引子/楔子/契子/新书感言'且处于开篇（fallback_idx <= 2），归为 0；
    4. 兜底返回 fallback_idx。
    """
    if not title:
        return fallback_idx
    t = title.strip()

    # 1. 匹配标准 "第 X 章/回/节/集/卷/篇"
    m = re.search(r'第\s*([0-9零〇一二两三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟萬]+)\s*[章节回集卷篇]', t)
    if m:
        try:
            return chinese_to_int(m.group(1))
        except Exception as e:
            logger.debug(f"[NovelDownloader] 章号解析异常: {e}")

    # 2. 匹配以数字开头的标题，如 "001 雷火馆", "01. 雷火馆", "1、雷火馆"
    m_start = re.match(r'^([0-9]+)[\s.、_-]', t)
    if m_start:
        try:
            return int(m_start.group(1))
        except Exception as e:
            logger.debug(f"[NovelDownloader] 序号解析异常: {e}")

    # 3. 序章/引子/楔子/前言/新书感言/作品相关（当其排在开篇前两章时，章号为 0）
    if fallback_idx <= 2 and re.search(r'^(序章|序言|自序|前言|引子|楔子|契子|新书感言)', t):
        return 0

    return fallback_idx


def normalize_chapter_metadata_list(chapter_list: list) -> list:
    """对章节列表逐项注入并校准真实的 chapter_number。"""
    if not chapter_list:
        return chapter_list
    for idx, item in enumerate(chapter_list):
        if not isinstance(item, dict):
            continue
        title = item.get("title", "")
        existing_num = item.get("chapter_number")
        parsed_num = extract_chapter_number_from_title(title, fallback_idx=idx + 1)
        if existing_num is None:
            item["chapter_number"] = parsed_num
        else:
            if parsed_num != idx + 1 and parsed_num != existing_num:
                item["chapter_number"] = parsed_num
    return chapter_list


def safe_book_dirname(title: str) -> str:
    """书名 → 目录名。非法字符换成 _（与 txt_site_source 合并导出的文件名口径一致），
    并剥掉首尾书名号——站点分包名常带《》，不剥会把同一本书劈成两个文件夹。"""
    return re.sub(r'[\\/:*?"<>|]', "_", (title or "").strip()).strip().strip("《》〈〉 \t") or "未命名书籍"


def configured_download_dir() -> str:
    """下载管线落点根目录 = 设置页 download_dir（此前写死 NOVELS_EXPORT_DIR，
    用户在设置里改目录后下载仍落旧处）。读设置失败时回退 NOVELS_EXPORT_DIR。"""
    try:
        from app.services.download_settings_store import get_configured_download_dir

        configured = (get_configured_download_dir() or "").strip()
        if configured:
            return os.path.abspath(configured)
    except Exception as exc:
        logger.warning(f"[NovelDownloader] 读取 download_dir 设置失败，回退默认目录: {exc}")
    return NOVELS_EXPORT_DIR


def book_export_dir(title: str) -> str:
    """<download_dir>/<书名>/ —— 一本书一个文件夹（合并版 + 站点分包都收在这里）。

    为什么必须分文件夹（用户提出）：分包名用的是站点 anchor 原文，
    《我不是戏神》(1-500章).txt 与 我不是戏神续写(1-300章).txt 同前缀，
    删包/清理靠 startswith + 标题相似度猜归属，实测会跨书误删。
    分目录后「本书的文件」=「本目录的文件」，判定不再靠猜。
    """
    d = os.path.join(configured_download_dir(), safe_book_dirname(title))
    os.makedirs(d, exist_ok=True)
    return d


def migrate_novels_to_book_dirs() -> tuple[int, int]:
    """把历史平铺在 novels/ 根下的 TXT 迁进各自的书名文件夹（幂等）。

    归属完全由文件名决定：`书名.txt` 与 `书名(120-240章).txt` 的 stem 即书名，
    不查 DB、不猜相似度。目标已存在同名文件时不覆盖（保留新的一份）。

    Returns: (移动文件数, 跳过数)
    """
    # 配置目录与历史默认目录都扫（改过 download_dir 后旧平铺文件也要归档）
    roots = []
    for _r in (configured_download_dir(), NOVELS_EXPORT_DIR):
        _rn = os.path.normpath(_r)
        if _rn not in roots:
            roots.append(_rn)
    moved = skipped = 0
    for root in roots:
        m, s = _migrate_flat_txt_in_root(root)
        moved += m
        skipped += s
    if moved or skipped:
        logger.info(f"[NovelDownloader] novels 目录按书归档: 移动 {moved} 个文件，跳过 {skipped} 个重名")
    return (moved, skipped)


def _migrate_flat_txt_in_root(root: str) -> tuple[int, int]:
    if not os.path.isdir(root):
        return (0, 0)
    moved = skipped = 0
    try:
        entries = os.listdir(root)
    except OSError as e:
        logger.warning(f"[NovelDownloader] 迁移扫描失败（忽略）: {e}")
        return (0, 0)
    for fn in entries:
        src = os.path.join(root, fn)
        if not os.path.isfile(src) or not fn.lower().endswith(".txt"):
            continue
        stem = fn[:-4]
        pkg = re.match(r"^(?P<name>.+?)\(\d+-\d+章\)$", stem)
        target_dir = os.path.join(root, safe_book_dirname(pkg.group("name") if pkg else stem))
        if target_dir == root:
            continue
        os.makedirs(target_dir, exist_ok=True)
        dst = os.path.join(target_dir, fn)
        if os.path.exists(dst):
            skipped += 1
            continue
        try:
            shutil.move(src, dst)
            moved += 1
        except OSError as e:
            logger.warning(f"[NovelDownloader] TXT 迁移失败（保留原位）: {fn} - {e}")
    return (moved, skipped)


# ─── 双轨制路由配置 ────────────────────────────────────────────────────────────────
# 付费章节经验阈值：默认第 100 章之后视为付费章节
# 此阈值用于纯书源模式（无官方 API VIP 标记时）的回退判定
# 与 ContentCleaner.is_paywall_chapter() 保持一致
VIP_CHAPTER_THRESHOLD = 100
# 是否启用 VIP 硬屏蔽（禁止 VIP 章节走官方 API 通道）
VIP_HARD_BLOCK_OFFICIAL = True

# V31: TXT-only 模式。默认只走 TXT 全本站，官方 reader 不再自动补缺；
# 可用 DSH_DOWNLOAD_CHANNEL_MODE=hybrid 切回“TXT → 官方补缺”。
DOWNLOAD_CHANNEL_MODE = os.getenv("DSH_DOWNLOAD_CHANNEL_MODE", "txt_only").strip().lower()
TXT_ONLY = DOWNLOAD_CHANNEL_MODE in ("txt_only", "txt", "only_txt")

# ─── 章节标题规范化工具（模块级，供多方法共享）──────────────────────────────────
# 非内容章节关键词：用于过滤公告、感言、设定等非正文内容
_NON_CONTENT_KEYWORDS = [
    '前言', '公告', '必看', '读者必看', '作品相关', '上架感言',
    '请假', '请假条', '完本感言', '完结感言', '番外', '外传',
    '新书', '新书期', '加更', '说明', '通知', '声明', '测试',
    '感言', '致谢', '推荐', '推书', '上架', '签约', '签约感言',
    '活动', '福利', '抽奖', '停更', '断更', '说', '告知',
    '境界', '角色卡', '人物', '设定', '资料', '简介', '楔子',
]


def _is_content_chapter(title: str) -> bool:
    """判断章节标题是否为正文内容（非公告/感言等）"""
    for kw in _NON_CONTENT_KEYWORDS:
        if kw in title:
            return False
    return True


def _strip_pua(s: str) -> str:
    """移除 PUA 区段字符 (U+E000~U+F8FF)，用于标题/作者比对时消除未映射残留"""
    if not s:
        return ""
    return "".join(c for c in s if not (0xE000 <= ord(c) <= 0xF8FF))


def _title_similarity(a: str, b: str) -> float:
    """
    计算两个字符串的相似度评分 (0.0~1.0)。

    先去除 PUA 残留和常见 SEO 后缀，再用编辑距离计算相似度。
    用于书源搜索结果与目标书名的精确匹配判定，替代原先的 substring 包含匹配
    （substring 匹配会导致《战神》错误匹配到《战神归来》等不同书籍）。
    """
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0

    # 去除 PUA 残留
    a_clean = _strip_pua(a.strip())
    b_clean = _strip_pua(b.strip())

    # 去除常见 SEO 后缀/前缀
    for suffix in ["完整版", "在线免费阅读", "_番茄", "番茄小说官网", "小说"]:
        a_clean = a_clean.replace(suffix, "")
        b_clean = b_clean.replace(suffix, "")
    a_clean = a_clean.strip()
    b_clean = b_clean.strip()

    if a_clean == b_clean:
        return 1.0
    if not a_clean or not b_clean:
        return 0.0

    # 编辑距离相似度
    longer, shorter = (a_clean, b_clean) if len(a_clean) >= len(b_clean) else (b_clean, a_clean)
    if not longer:
        return 0.0

    # 优化：长字符串用滚动数组计算编辑距离
    prev_row = list(range(len(shorter) + 1))
    for i, lc in enumerate(longer):
        curr_row = [i + 1]
        for j, sc in enumerate(shorter):
            cost = 0 if lc == sc else 1
            curr_row.append(min(
                curr_row[j] + 1,        # 插入
                prev_row[j + 1] + 1,    # 删除
                prev_row[j] + cost,     # 替换
            ))
        prev_row = curr_row

    distance = prev_row[-1]
    return 1.0 - distance / len(longer)


def _normalize_title(t: str) -> str:
    """
    归一化章节标题：去除章节编号，提取纯标题文本。
    用于模糊滑动窗口对齐时比较不同书源的章节标题。
    处理格式：第N章、Chapter N、N.、N、等。
    V11: 如果剥离前缀后为空，保留原标题，防止纯序号标题被误杀。
    """
    if not t:
        return ""
    original = t.strip()
    t = re.sub(r'^第?\d+[章节回话集卷篇部]', '', t)
    t = re.sub(r'^第[一二三四五六七八九十百千万零]+[章节回话集卷篇部]', '', t)
    t = re.sub(r'^\d+[\.\、\s]*', '', t)
    t = re.sub(r'^Chapter\s*\d+[\:\.\s]*', '', t, flags=re.IGNORECASE)
    t = re.sub(r'^\d+\s*', '', t)
    t = re.sub(r'^[\.\、\s，,]+', '', t)
    t = t.strip()
    # V11: 剥离前缀后如果什么都不剩，说明原标题就是纯序号（如"第1章"），保留原始标题
    if not t:
        t = original
    return t


def is_same_chapter_subpage(base_url: str, next_url: str) -> bool:
    """
    判断 next_url 是否为 base_url 的同章子分页（如 11_1.html, 11_2.html, 11-2.html, 11/2/）。
    严格排他：跨章节跳转（如 11.html -> 12.html）绝对不是同章分页。
    """
    if not base_url or not next_url or base_url == next_url:
        return False
    from urllib.parse import urlparse
    p_base = urlparse(base_url)
    p_next = urlparse(next_url)
    if p_base.netloc != p_next.netloc:
        return False

    path_base = p_base.path.rstrip('/')
    path_next = p_next.path.rstrip('/')

    # 1. 查询参数分页形式：?page=2 或 ?p=2
    if path_base == path_next:
        if p_next.query and ('page=' in p_next.query or 'p=' in p_next.query):
            return True

    # 2. 路径级子分页：如 /read/123 -> /read/123/2 或 /read/123/1
    if path_next.startswith(path_base + "/"):
        sub = path_next[len(path_base) + 1:]
        if sub.isdigit() and 1 <= int(sub) <= 30:
            return True

    # 3. 同一目录下的文件名后缀分页（如 57646733.html 与 57646733_1.html、57646733_2.html）
    dir_base = os.path.dirname(path_base)
    dir_next = os.path.dirname(path_next)
    if dir_base == dir_next:
        file_base = os.path.basename(path_base)
        file_next = os.path.basename(path_next)
        stem_b, _ = os.path.splitext(file_base)
        stem_n, _ = os.path.splitext(file_next)

        # 剥离文件名末尾可能存在的分页序号（限制在 1-2 位数字，且必须以 _ 或 - 分隔，绝不匹配 / ）
        root_b = re.sub(r"[_\-](\d{1,2})$", "", stem_b)
        m_n = re.match(r"^(.*?)[_\-](\d{1,2})$", stem_n)
        if m_n:
            root_n = m_n.group(1)
            sub_idx = int(m_n.group(2))
            if root_b == root_n and 1 <= sub_idx <= 30:
                return True

    return False


def extract_pure_dom_text(soup_page) -> str:
    """
    从页面 BeautifulSoup 中提取纯净正文文本，深度剥离一切导航、链接、推荐和脚本元素。
    """
    if not soup_page:
        return ""
    div = soup_page.select_one(
        "#content, #chaptercontent, #htmlContent, .read-content, #novelcontent, .article-content, .content"
    )
    if not div:
        div = soup_page.select_one("div[id*='content'], div[class*='content']")
    if not div:
        div = soup_page.body or soup_page

    import copy
    div_copy = copy.copy(div)
    for tag in div_copy.select(
        "script, style, a, button, select, input, form, header, footer, nav, "
        ".bottem, .bottem2, .page, .page-nav, .chapter-nav, .read-page, "
        ".recommend, .crumb, .breadcrumb, .bread, .ad, .advertisement, "
        "div[class*='page'], div[class*='nav'], div[class*='bottom'], div[class*='foot']"
    ):
        tag.decompose()

    paragraphs = []
    p_tags = div_copy.find_all("p")
    if p_tags:
        for p in p_tags:
            pt = p.get_text(strip=True)
            if pt:
                paragraphs.append(pt)
    if not paragraphs:
        raw_text = div_copy.get_text("\n", strip=True)
        paragraphs = [line.strip() for line in raw_text.split("\n") if line.strip()]

    return "\n\n".join(paragraphs)



def _align_chapters_to_official(
    official_chapters: list,
    toc_chapters: list,
    free_chapter_count: int,
) -> list:
    """
    V11: 基于官方绝对坐标的模糊标题对齐算法。

    将书源目录(toc_chapters)与官方绝对目录(official_chapters)进行对齐，
    排除前置公告导致的偏移，建立正确的 [官方章节号 -> 书源URL+标题] 映射。

    Args:
        official_chapters: 官方API章节列表，每项含 title 字段
        toc_chapters: 书源目录章节列表，每项为 NovelRuleChapterItem(title, url)
        free_chapter_count: 免费章节数（VIP章节编号起始偏移）

    Returns:
        对齐后的章节列表，每项含 chapter_number, title, url
    """
    if not official_chapters or not toc_chapters:
        return []

    aligned_list = []

    # 1. 建立书源的归一化标题哈希表 [归一化标题 -> 章节对象]
    source_map: dict = {}
    for ch in toc_chapters:
        norm = _normalize_title(ch.title)
        if norm:
            source_map[norm] = ch

    for idx, off_ch in enumerate(official_chapters):
        off_title = off_ch.get("title", f"第{idx + 1}章") if isinstance(off_ch, dict) else getattr(off_ch, 'title', f"第{idx + 1}章")
        chapter_number = off_ch.get("chapter_number") if isinstance(off_ch, dict) else getattr(off_ch, 'chapter_number', None)
        if chapter_number is None:
            chapter_number = extract_chapter_number_from_title(off_title, fallback_idx=idx + 1)
        if chapter_number <= free_chapter_count:
            continue  # 免费章节由 Phase 1 处理
        norm_off_title = _normalize_title(off_title)
        aligned_url = None
        aligned_title = off_title  # 默认使用官方标题

        # 策略 A：哈希精准匹配
        if norm_off_title and norm_off_title in source_map:
            aligned_url = source_map[norm_off_title].url
        else:
            # 策略 B：局部滑动窗口对齐（±10范围）
            best_sim = 0.0
            best_ch = None
            for offset in range(-10, 11):
                src_idx = idx + offset
                if 0 <= src_idx < len(toc_chapters):
                    src_ch = toc_chapters[src_idx]
                    src_norm = _normalize_title(src_ch.title)
                    if src_norm and norm_off_title:
                        # 字符交集相似度
                        intersection = set(norm_off_title).intersection(set(src_norm))
                        if intersection:
                            sim = len(intersection) / max(len(norm_off_title), len(src_norm))
                            if sim > best_sim and sim >= 0.5:
                                best_sim = sim
                                best_ch = src_ch
            if best_ch:
                aligned_url = best_ch.url

        if aligned_url:
            aligned_list.append({
                "chapter_number": chapter_number,
                "title": aligned_title,
                "url": aligned_url,
            })

    return aligned_list


# ─── V10.3: 自适应字数门槛 ──────────────────────────────────────────────────────
# 辅助章节（公告/感言/请假等）放宽至 200 字，半辅助章节（序章/后记等）放宽至 500 字
_SEMI_AUXILIARY_KEYWORDS = ['序章', '后记', '尾声', '跋', '引子', '引言', '楔子']


def _get_min_chars_for_title(ch_title: str) -> int:
    """
    根据章节标题自适应返回最小字数门槛。

    - 辅助章节（请假/感言/公告/境界/设定等）：200 字
    - 半辅助章节（序章/后记/尾声等）：500 字
    - 正文章节（第X章/Chapter等）：1000 字（MIN_CHAPTER_CHARS）
    """
    if not ch_title:
        return MIN_CHAPTER_CHARS
    # 辅助章节：复用已有的 _NON_CONTENT_KEYWORDS 判定
    if not _is_content_chapter(ch_title):
        return 200
    # 半辅助章节：标题包含序章/后记等关键词
    for kw in _SEMI_AUXILIARY_KEYWORDS:
        if kw in ch_title:
            return 500
    return MIN_CHAPTER_CHARS


# ─── 番茄小说 PUA 静态字符映射表 ─────────────────────────────────────────────────
# 番茄小说使用 PUA 区段 (U+E3E8 ~ U+E55B) 混淆正文，映射到固定字符集。
# 此表来自 FanqieNovelDownloader 开源项目实测，无需下载字体即可解码。
PUA_CODE_START = 58344  # 0xE3E8
PUA_CODE_END = 58715    # 0xE55B
# 2026-08-24 Phase 12: 基于OCR动态映射修正372字符（动态映射为准，18个缺失用□占位）
PUA_CHARSET = [
    'D', '在', '主', '特', '家', '军', '然', '表', '场', '年', '要', '只', 'v', '和', '□', '元', '别', '还', 'g',
    '现', '儿', '岁', '□', '□', '此', '剧', '月', '3', '出', '战', '工', '相', 'o', '男', '直', '失', '世', 'F',
    '都', '平', '文', '什', 'v', 'o', '将', '真', '工', '那', '当', '□', '会', '立', '些', 'u', '是', '十', '张',
    '学', '气', '大', '爱', '两', '命', '全', '后', '东', '性', '通', '被', '1', '它', '乐', '接', '而', '感', '车',
    '山', '公', '了', '常', '以', '何', '可', '话', '先', 'p', 'j', '叫', '轻', 'M', '十', 'w', '着', '变', '尔',
    '快', '上', '个', '说', '少', '色', '里', '安', '花', '远', '点', '难', '师', '放', '十', '报', '认', '面', '道',
    'S', '□', '克', '地', '度', '上', '好', '机', 'u', '民', '写', '把', '万', '同', '水', '新', '没', '书', '电',
    '吃', '像', '斯', '分', '为', 'v', '白', '几', '日', '教', '看', '但', '第', '加', '候', '作', '上', '拉', '住',
    '有', '法', 'r', '事', '应', '位', '利', '你', '声', '身', '国', '问', '马', '女', '他', 'y', '比', '父', 'x',
    'A', 'H', '0', 's', 'X', '边', '美', '对', '所', '金', '活', '回', '意', '到', 'z', '从', 'j', '知', '又',
    '内', '因', '点', 'o', '三', '定', '亿', 'R', 'b', '正', '或', '夫', '向', '德', '听', '更', '□', '得', '告',
    '并', '本', 'q', '过', '记', 'L', '让', '打', 'f', '人', '就', '者', '去', '原', '满', '体', '做', '经', 'k',
    '走', '如', '孩', 'c', 'G', '给', '使', '物', '□', '最', '笑', '部', '□', '员', '等', '受', 'k', '行', '一',
    '条', '果', '动', '光', '门', '头', '见', '往', '自', '解', '成', '处', '天', '能', '于', '名', '其', '发', '总',
    '母', '的', '死', '手', '入', '路', '进', '心', '来', 'h', '时', '力', '多', '开', '已', '许', 'd', '至', '由',
    '很', '界', 'p', '小', '与', 'Z', '想', '代', '么', '分', '生', '口', '再', '妈', '望', '次', '西', '风', '种',
    '带', 'J', '□', '实', '情', '才', '这', '□', '级', '我', '神', '格', '长', '觉', '间', '年', '眼', '无', '不',
    '亲', '关', '结', 'o', '友', '信', '下', '却', '重', '己', '老', '2', '音', '字', 'm', '呢', '明', '之', '前',
    '高', '无', 'B', '目', '太', 'e', '分', '起', '穆', '她', '也', 'w', '用', '方', '子', '英', '每', '理', '便',
    '四', '数', '期', '中', 'c', '外', '样', 'a', '海', '们', '任',
]


def decode_pua_char(char_code: int) -> str:
    """将单个 PUA 码点解码为真实字符（静态映射表）"""
    if PUA_CODE_START <= char_code <= PUA_CODE_END:
        bias = char_code - PUA_CODE_START
        if 0 <= bias < len(PUA_CHARSET):
            return PUA_CHARSET[bias]
    return chr(char_code)


# 已由多源证据钉死的少量码点。即使动态表被旧值污染/字体轮换，
# 下载链路也强制使用这里的值（E52E 必须是数字 0，不是字母 o）。
PUA_HARD_OVERRIDES = {
    '\ue52e': '0',
}

# 已确认的“映上了但映错”短语修复。只放高置信、无歧义的网文常用搭配；
# 不做泛化的 o/O→0，避免误伤英文单词。
KNOWN_DECODE_REPAIRS = {
    '活下夫': '活下去',
    '看上夫': '看上了',
}


def decode_pua_text(text: str) -> str:
    """解码整段文本中的 PUA 混淆字符。

    优先级：**按码点索引的权威表**（pua_mapping_dynamic.json，含裁决键，由字体轮换
    重建 / 明文锚点采集 / 裁决键自愈持续维护）> PUA_CHARSET 位置表。

    为什么必须换过来（2026-09-23 实测）：PUA_CHARSET 是 2026-08-24 按当时字体烧进来的
    位置快照（bias = codepoint - start），番茄一轮换字体就整体错位；更要命的是
    裁决/自愈机制维护的是**另一套**按码点索引的表，这条下载链路根本不读它——
    所以《嘉豪》正文里「达到600」被解成「达到元oo」、「100」解成「1oo」，
    改映射表怎么改都不生效。原始序列取证：达 U+E4A0(到) U+E3F7 U+E52E U+E52E。
    """
    if not text:
        return text
    auth = _authoritative_pua_map()
    if not auth:
        decoded = "".join(decode_pua_char(ord(ch)) for ch in text)
    else:
        out = []
        for ch in text:
            cp = ord(ch)
            if PUA_CODE_START <= cp <= PUA_CODE_END:
                hit = PUA_HARD_OVERRIDES.get(ch) or auth.get(ch)
                out.append(hit if hit else decode_pua_char(cp))
            else:
                out.append(ch)
        decoded = "".join(out)
    try:
        from app.services.font_sync_reconciler import reconcile_text_encoding_artifacts
        decoded = reconcile_text_encoding_artifacts(decoded)
    except Exception as re_e:
        logger.debug(f"[NovelDownloader] PUA 对账消毒跳过: {re_e}")

    for wrong, right in KNOWN_DECODE_REPAIRS.items():
        if wrong in decoded:
            decoded = decoded.replace(wrong, right)

    # 残留 PUA 不再静默：记录一次，便于字体/映射自愈任务定位。
    residual = sum(1 for ch in decoded if 0xE000 <= ord(ch) <= 0xF8FF)
    if residual:
        logger.warning(f"[NovelDownloader] 解码后仍有 {residual} 个 PUA 残留字符，等待字体映射自愈")
    return decoded


def _authoritative_pua_map() -> dict:
    """取按码点索引的权威 PUA 表（唯一真源 pua_mapping，含锁定表）。

    旧实现取字形引擎的 _dynamic_mapping，而它按数据目录优先取首个副本，
    旧错表（U+E4C5=夫）会成为下载链路权威；现与榜单/爬虫同源。
    表不可用时返回空字典（调用方退回位置表）。
    """
    try:
        from app.services.pua_mapping import get_pua_mapping_cached

        return dict(get_pua_mapping_cached() or {})
    except Exception as e:  # noqa: BLE001 - 表不可用不能阻断下载
        logger.warning(f"[NovelDownloader] 权威 PUA 表不可用，退回位置表解码: {e}")
        return {}



class NovelDownloader:
    """
    番茄小说全本下载管线

    编排下载、解密、存储全流程，支持：
    - 断点续传（跳过已下载章节）
    - 进度回调
    - 取消下载
    - 速率限制（随机延迟 + 指数退避）
    - 单任务串行（Semaphore 保证同时只下载一本书）
    """

    def __init__(
        self,
        cookie_mgr: Optional[CookieManager] = None,
        glyph_engine: Optional[GlyphHashEngine] = None,
        novel_db: Optional[NovelDatabase] = None,
    ):
        """
        初始化下载器。

        Args:
            cookie_mgr: Cookie 管理器实例（默认使用模块单例）
            glyph_engine: 字形哈希解密引擎（默认使用模块单例）
            novel_db: 小说数据库实例（默认使用模块单例）
        """
        self._cookie_mgr = cookie_mgr or cookie_manager
        self._glyph_engine = glyph_engine or get_glyph_hash_engine()
        self._novel_db = novel_db or get_novel_database()

        # 进度追踪：{book_id: {status, current_chapter, total_chapters, percent, message, started_at}}
        self._progress: dict[str, dict] = {}

        # 取消标记：存储被取消的 book_id
        self._cancelled: set[str] = set()

        # 同步预留集合：防止同一 book_id 并发创建多个下载任务
        # （_progress 是异步写入的，存在空窗期；此集合在事件循环内同步检查，原子可靠）
        self._inflight: set[str] = set()

        # 下载信号量：允许同时下载四本书（V10.2 提速，原 2）
        # V31: 下载写库全局串行。SQLite 同时被多个下载任务写会直接
        # `database is locked`（2026-10-24 千章实测复现）；并行只保留通道内部
        # 的受控请求，不再让两本书同时写 chapters。
        self._download_semaphore = asyncio.Semaphore(1)

        # 章节并发信号量：单本书内最多同时下载 CHAPTER_CONCURRENCY 章
        self._chapter_semaphore = asyncio.Semaphore(CHAPTER_CONCURRENCY)

        logger.info("[NovelDownloader] 下载管线服务已初始化")

    # ─── 公开方法 ─────────────────────────────────────────────────────────────

    def try_reserve(self, book_id: str) -> bool:
        """
        同步预留 book_id 的下载权（事件循环内原子操作）。

        Returns:
            True 表示预留成功（此前无同 book_id 任务）；False 表示已有任务在跑。
        """
        if book_id in self._inflight:
            return False
        self._inflight.add(book_id)
        return True

    def release(self, book_id: str) -> None:
        """释放 book_id 的下载预留。"""
        self._inflight.discard(book_id)

    def is_downloading(self, book_id: str) -> bool:
        """判断指定 book_id 是否仍有活跃下载协程处于运行或取消收尾态。"""
        if book_id not in self._inflight:
            return False
        prog = self._progress.get(book_id) or {}
        return prog.get("status") in ("starting", "downloading", "analyzing", "cancelling")

    def try_reserve_stale_aware(self, book_id: str, stale_seconds: float = 30.0) -> bool:
        """陈旧锁与终态自愈版预留。

        1. 终态自愈：如果当前任务已进入 completed/failed/cancelled/partial/idle 等终态，
           说明上一轮下载早已执行结束，_inflight 中的占用属于残留孤儿锁，立即释放并重新抢占。
        2. 僵死自愈：处于运行态但超过 stale_seconds（默认 30s）未更新进度心跳，强制释放并重抢。
        """
        if self.try_reserve(book_id):
            return True
        prog = self._progress.get(book_id) or {}
        status = prog.get("status", "idle")
        # 1. 终态残留释放（注意：cancelling 是协程收尾过渡态，不可提前释放锁）
        if status in ("completed", "failed", "cancelled", "partial", "idle"):
            self.release(book_id)
            logger.info(
                f"[NovelDownloader] 检测到终态残留锁({status}): {book_id}，已释放并重占通道"
            )
            return self.try_reserve(book_id)
        # 2. 心跳僵死释放
        ts = prog.get("updated_at") or 0
        age = time.time() - float(ts)
        if not ts or age > stale_seconds:
            self.release(book_id)
            logger.warning(
                f"[NovelDownloader] 检测到陈旧锁: {book_id} 状态={status} 心跳 {int(age) if ts else 'none'}s 未更新，已强制释放并重抢"
            )
            return self.try_reserve(book_id)
        return False

    async def download_novel(
        self,
        book_id: str,
        max_chapters: Optional[int] = None,
        progress_callback: Optional[Callable[[dict], None]] = None,
        book_name: Optional[str] = None,
        author: Optional[str] = None,
        description: Optional[str] = None,
    ) -> dict:
        """
        主入口：下载整本小说（或指定最大章节数）。

        Args:
            book_id: 番茄小说 book_id
            max_chapters: 最大下载章节数（None 表示全部）
            progress_callback: 进度回调函数，每完成一章调用一次
            book_name: 调用方已知的干净书名（如来自排行榜）。提供时优先使用，
                       避免重抓书籍页拿到被 SEO 污染的标题（"XXX完整版在线免费阅读"）。
            author: 调用方已知的干净作者名，优先用于导出头部。
            description: 调用方已知的内容简介，优先用于导出头部。

        Returns:
            下载统计字典:
            {
                "book_id": str,
                "title": str,
                "total_chapters": int,
                "downloaded": int,
                "skipped": int,
                "failed": int,
                "status": "completed" | "cancelled" | "failed",
                "elapsed_seconds": float,
            }
        """
        start_time = time.time()
        stats = {
            "book_id": book_id,
            "title": "",
            "total_chapters": 0,
            "downloaded": 0,
            "skipped": 0,
            "failed": 0,
            "status": "failed",
            "elapsed_seconds": 0.0,
        }

        # 清除可能残留的取消标记
        self._cancelled.discard(book_id)

        # 初始化进度
        self._update_progress(book_id, {
            "status": "starting",
            "current_chapter": 0,
            "total_chapters": 0,
            "percent": 0.0,
            "message": "正在获取书籍信息...",
            "started_at": datetime.now().isoformat(),
        })

        async with self._download_semaphore:
            try:
                # 确保数据库已初始化
                await self._novel_db.initialize()

                # 1. 获取书籍信息
                book_info = await self._fetch_book_info(book_id)
                if not book_info:
                    self._update_progress(book_id, {
                        "status": "failed",
                        "message": "无法获取书籍信息",
                    })
                    stats["status"] = "failed"
                    stats["elapsed_seconds"] = time.time() - start_time
                    return stats

                stats["title"] = book_info.get("title", "")
                api_title = book_info.get("title", "").strip()
                api_author = book_info.get("author", "").strip()
                # 调用方提供了干净书名时优先采用，避免 SEO 污染标题（"XXX完整版在线免费阅读"）
                # V11.3.2: 但当 API 返回了有效标题且与传入书名明显不匹配时，发出警告并采用 API 的权威数据
                if book_name and book_name.strip():
                    clean_book_name = book_name.strip()
                    if api_title and clean_book_name != api_title:
                        # 检查是否存在包含关系（API 标题可能带 SEO 后缀）
                        if clean_book_name not in api_title and api_title not in clean_book_name:
                            logger.warning(
                                f"[NovelDownloader] 书名不一致警告: 调用方传入《{clean_book_name}》"
                                f"但 book_id={book_id} 对应 API 返回《{api_title}》"
                                f"（作者: {api_author}）。将采用 API 权威数据。"
                            )
                            stats["title"] = api_title
                            book_info["title"] = api_title
                        else:
                            stats["title"] = clean_book_name
                            book_info["title"] = stats["title"]
                    else:
                        stats["title"] = clean_book_name
                        book_info["title"] = stats["title"]
                # 调用方提供了干净作者名/简介时优先采用，避免抓取降级页拿到污染或缺失的值
                if author and author.strip():
                    book_info["author"] = author.strip()
                if description and description.strip():
                    book_info["description"] = description.strip()
                logger.info(
                    f"[NovelDownloader] 开始下载: 《{stats['title']}》 (book_id={book_id})"
                )

                # 2. 获取章节列表
                chapter_list = await self._fetch_chapter_list(book_id)
                if not chapter_list:
                    self._update_progress(book_id, {
                        "status": "failed",
                        "message": "无法获取章节列表",
                    })
                    stats["status"] = "failed"
                    stats["elapsed_seconds"] = time.time() - start_time
                    return stats

                # 限制章节数
                if max_chapters is not None and max_chapters > 0:
                    chapter_list = chapter_list[:max_chapters]

                total = len(chapter_list)
                stats["total_chapters"] = total
                logger.info(f"[NovelDownloader] 章节列表获取成功: 共 {total} 章")

                # 3. 确保 DB 中有该小说记录
                novel_id = await self._ensure_novel_record(book_id, book_info, total)

                # 4. 检查已下载章节（断点续传）
                downloaded_numbers = set(
                    await self._novel_db.get_downloaded_chapter_numbers(novel_id)
                )

                # 更新状态为下载中
                await self._novel_db.update_novel_status(
                    novel_id, "downloading", len(downloaded_numbers)
                )

                self._update_progress(book_id, {
                    "status": "downloading",
                    "current_chapter": len(downloaded_numbers),
                    "total_chapters": total,
                    "percent": round(len(downloaded_numbers) / total * 100, 1) if total > 0 else 0,
                    "message": f"已下载 {len(downloaded_numbers)}/{total} 章，继续下载中...",
                })

                # 5. 并发分批下载（性能优化：Semaphore + gather 并发）
                pending_batch: list[dict] = []

                # 预过滤：构建待下载章节列表（跳过已下载的）
                chapters_to_download: list[tuple[int, dict]] = []
                for idx, chapter_meta in enumerate(chapter_list):
                    ch_title = chapter_meta.get("title", f"第{idx + 1}章")
                    chapter_number = chapter_meta.get("chapter_number")
                    if chapter_number is None:
                        chapter_number = extract_chapter_number_from_title(ch_title, fallback_idx=idx + 1)
                    if chapter_number in downloaded_numbers:
                        stats["skipped"] += 1
                    else:
                        chapters_to_download.append((chapter_number, chapter_meta))

                # 分批并发下载（复用带 Keep-Alive 的客户端连接池）
                async with self._cookie_mgr.get_client() as session_client:
                    for batch_start in range(0, len(chapters_to_download), CHAPTER_CONCURRENCY):
                        # 检查取消
                        if book_id in self._cancelled:
                            logger.info(f"[NovelDownloader] 下载已取消: book_id={book_id}")
                            self._cancelled.discard(book_id)
                            stats["status"] = "cancelled"
                            self._update_progress(book_id, {
                                "status": "cancelled",
                                "message": "用户取消了下载",
                            })
                            break

                        batch_chapters = chapters_to_download[batch_start:batch_start + CHAPTER_CONCURRENCY]

                        # 并发下载本批次所有章节
                        async def _download_one(ch_num: int, ch_meta: dict) -> bool:
                            async with self._chapter_semaphore:
                                item_id = ch_meta.get("item_id", "")
                                ch_title = ch_meta.get("title", f"第{ch_num}章")
                                if not item_id:
                                    return False
                                return await self._download_chapter_pipeline(
                                    novel_id=novel_id,
                                    item_id=item_id,
                                    chapter_number=ch_num,
                                    chapter_title=ch_title,
                                    pending_batch=pending_batch,
                                    client=session_client,
                                )

                        results = await asyncio.gather(
                            *[_download_one(ch_num, ch_meta) for ch_num, ch_meta in batch_chapters],
                            return_exceptions=True,
                        )

                        # 统计本批次结果
                        for r in results:
                            if r is True:
                                stats["downloaded"] += 1
                        else:
                            stats["failed"] += 1

                    # 批量写入 DB
                    if len(pending_batch) >= BATCH_SIZE:
                        await self._flush_batch(novel_id, pending_batch)
                        pending_batch.clear()

                    # 更新进度
                    current_done = stats["downloaded"] + stats["skipped"]
                    percent = round(current_done / total * 100, 1) if total > 0 else 0
                    last_title = batch_chapters[-1][1].get("title", "") if batch_chapters else ""
                    self._update_progress(book_id, {
                        "status": "downloading",
                        "current_chapter": current_done,
                        "total_chapters": total,
                        "percent": percent,
                        "message": f"正在下载: {last_title} ({current_done}/{total})",
                    })

                    # 调用进度回调
                    if progress_callback:
                        try:
                            progress_callback(self._progress.get(book_id, {}))
                        except Exception as cb_err:
                            logger.warning(f"[NovelDownloader] 进度回调异常: {cb_err}")

                    # 批次间短延迟（比逐章延迟高效得多）
                    if batch_start + CHAPTER_CONCURRENCY < len(chapters_to_download):
                        await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))

                # 写入剩余批次
                if pending_batch:
                    await self._flush_batch(novel_id, pending_batch)
                    pending_batch.clear()

                # 6. 更新最终状态（零容忍强校验：只要有任何一章失败或缺失，整本书即为 failed）
                if book_id in self._cancelled:
                    stats["status"] = "cancelled"
                    _cancel_actual = stats.get("downloaded", 0) + stats.get("skipped", 0)
                    await self._novel_db.update_novel_status(
                        novel_id,
                        "cancelled",
                        _cancel_actual,
                        total_chapters=final_total,
                        error_message="用户已取消下载",
                    )
                    self._update_progress(book_id, {
                        "status": "cancelled",
                        "current_chapter": _cancel_actual,
                        "total_chapters": final_total,
                        "percent": round(_cancel_actual / final_total * 100, 1) if final_total > 0 else 0.0,
                        "message": "下载已取消",
                    })

                if stats["status"] != "cancelled":
                    # V10.0: 一票否决制 — 取消 completed_with_errors，任何残章直接判定 failed
                    total_expected = final_total
                    failed_count = stats.get("failed", 0)
                    downloaded_count = stats.get("downloaded", 0)
                    skipped_count = stats.get("skipped", 0)
                    actual_count = downloaded_count + skipped_count

                    if failed_count > 0:
                        final_status = "failed"
                        error_msg = (
                            f"下载失败：共有 {failed_count} 个章节未成功下载或不完整。"
                            f"（已下载 {downloaded_count} 章，跳过 {skipped_count} 章）"
                        )
                    elif actual_count < total_expected:
                        final_status = "failed"
                        error_msg = (
                            f"下载失败：实际获取章节数 ({actual_count}) "
                            f"未达到预期总章数 ({total_expected})。"
                        )
                    elif actual_count == total_expected and failed_count == 0:
                        final_status = "completed"
                        error_msg = "下载完成：全书所有章节均已完整、无缺漏地下载。"
                    else:
                        final_status = "failed"
                        error_msg = "下载失败：未知的完整性校验异常。"

                    stats["status"] = final_status
                    await self._novel_db.update_novel_status(
                        novel_id,
                        "completed" if final_status == "completed" else "failed",
                        actual_count,
                        total_chapters=final_total,
                        error_message=error_msg if final_status == "failed" else None,
                    )
                    self._update_progress(book_id, {
                        "status": final_status,
                        "current_chapter": stats["downloaded"] + stats["skipped"],
                        "total_chapters": total,
                        "percent": 100.0 if final_status == "completed" else round(
                            (stats["downloaded"] + stats["skipped"]) / total * 100, 1
                        ),
                        "message": (
                            f"下载完成: 成功 {stats['downloaded']} 章, "
                            f"跳过 {stats['skipped']} 章, 失败 {stats['failed']} 章"
                        ),
                    })

                    # 7. 导出 TXT 文件
                    try:
                        await self._export_novel_txt(novel_id, stats["title"])
                    except Exception as export_err:
                        logger.warning(
                            f"[NovelDownloader] TXT 导出失败（不影响下载结果）: {export_err}"
                        )

            except Exception as e:
                logger.error(f"[NovelDownloader] 下载管线异常: {e}", exc_info=True)
                stats["status"] = "failed"
                self._update_progress(book_id, {
                    "status": "failed",
                    "message": f"下载异常: {str(e)}",
                })

            finally:
                stats["elapsed_seconds"] = round(time.time() - start_time, 2)
                # 释放下载预留，允许该 book_id 再次被下载
                self.release(book_id)
                logger.info(
                    f"[NovelDownloader] 下载结束: 《{stats['title']}》 "
                    f"status={stats['status']}, downloaded={stats['downloaded']}, "
                    f"skipped={stats['skipped']}, failed={stats['failed']}, "
                    f"elapsed={stats['elapsed_seconds']}s"
                )

        return stats

    # ─── 分段下载：前10章Cookie + 后续书源 ──────────────────────────────────────

    async def download_novel_segmented(
        self,
        book_id: str,
        book_name: str = "",
        author: str = "",
        description: str = "",
        free_chapter_count: int = 10,
        max_chapters: Optional[int] = None,
        progress_callback: Optional[Callable[[dict], None]] = None,
        cookie_valid: bool = True,
        channel: str = "book_source",
    ) -> dict:
        """
        分段下载：按通道类型选择下载策略。

        双通道架构：
        - channel="cookie"：仅走 Cookie 通道（番茄官方 API），适合快速拆书分析（书籍卡片点击）
          前 N 章免费可读，VIP 章节无法获取时跳过
        - channel="book_source"：走书源通道（规则书源搜索匹配），适合全本下载和详细拆书解构
          Cookie 无效或番茄 API 失败时全部走书源通道

        Args:
            book_id: 番茄小说 book_id
            book_name: 书名（用于书源搜索匹配）
            author: 作者名（用于精确匹配书源）
            description: 简介
            free_chapter_count: 免费章节数（默认10）
            max_chapters: 最大下载章节数（None = 全部）
            progress_callback: 进度回调
            cookie_valid: Cookie 是否有效（False 时全部走书源通道）
            channel: 下载通道 ("cookie"=仅Cookie通道, "book_source"=书源通道)

        Returns:
            下载统计字典（与 download_novel 格式一致）
        """
        start_time = time.time()
        stats = {
            "book_id": book_id,
            "title": book_name or "",
            "total_chapters": 0,
            "downloaded": 0,
            "skipped": 0,
            "failed": 0,
            "status": "failed",
            "elapsed_seconds": 0.0,
        }

        self._cancelled.discard(book_id)

        # V26.9: 拆书会连续多轮调用本方法。若每轮都重置 started_at，下载面板的
        # 「已用」就变成"本轮起点"，与拆书卡片显示的总耗时口径冲突（实测 0:47 vs 704 秒）。
        # 上一轮仍处于进行中时沿用首次 started_at。
        _prev = self._progress.get(book_id) or {}
        _keep_started = _prev.get("status") in ("starting", "downloading", "analyzing") and _prev.get("started_at")

        self._update_progress(book_id, {
            "status": "starting",
            "current_chapter": 0,
            # 限量下载（拆书范围/前 N 章）先把目标章数声明出来：TOC 到手前 total=0
            # 会让下载面板显示「10/0 章」这种读不懂的进度
            "total_chapters": int(max_chapters) if max_chapters else 0,
            "percent": 0.0,
            "message": (
                f"分段下载：目标前 {max_chapters} 章，正在获取书籍信息..."
                if max_chapters
                else "分段下载：正在获取书籍信息..."
            ),
            **({} if _keep_started else {"started_at": datetime.now().isoformat()}),
        })

        async with self._download_semaphore:
            try:
                await self._novel_db.initialize()

                # 标记番茄API是否可用
                fanqie_api_ok = True

                # 1. 获取书籍信息
                book_info = await self._fetch_book_info(book_id)
                if not book_info:
                    # 番茄API失败，使用调用方提供的信息回退到纯书源下载
                    if book_name and book_name.strip():
                        logger.warning(
                            f"[NovelDownloader] 番茄API获取书籍信息失败，回退到纯书源下载模式: 《{book_name}》"
                        )
                        book_info = {
                            "title": book_name.strip(),
                            "author": author.strip() if author else "",
                            "description": description.strip() if description else "",
                            "cover_url": "",
                        }
                        fanqie_api_ok = False
                    else:
                        self._update_progress(book_id, {"status": "failed", "message": "无法获取书籍信息"})
                        stats["status"] = "failed"
                        stats["elapsed_seconds"] = time.time() - start_time
                        return stats

                stats["title"] = book_name.strip() if book_name else book_info.get("title", "")
                if book_name and book_name.strip():
                    book_info["title"] = book_name.strip()
                if author and author.strip():
                    book_info["author"] = author.strip()
                if description and description.strip():
                    book_info["description"] = description.strip()

                # 2. 获取章节列表
                chapter_list = []
                if fanqie_api_ok:
                    chapter_list = await self._fetch_chapter_list(book_id)

                if not chapter_list:
                    if fanqie_api_ok and not book_name:
                        self._update_progress(book_id, {"status": "failed", "message": "无法获取章节列表"})
                        stats["status"] = "failed"
                        stats["elapsed_seconds"] = time.time() - start_time
                        return stats
                    # 番茄API失败或无章节列表 → 纯书源下载模式
                    logger.info(
                        f"[NovelDownloader] 番茄API无章节列表，使用纯书源下载模式: 《{stats['title']}》"
                    )
                    fanqie_api_ok = False
                    chapter_list = []  # 空列表，后续从书源获取

                # 目录真实总数（番茄 TOC，截断前）——DB 的 total_chapters 记录的是
                # 「下载计划数」，覆盖率报告要用真实总数才知道书还剩多少没拿
                chapter_list = normalize_chapter_metadata_list(chapter_list)
                stats["catalog_total"] = len(chapter_list)

                if max_chapters is not None and max_chapters > 0:
                    # 严格遵守调用方/用户指定的章节上限（如前 100 章）。
                    # 若首章为第 0 章/序章，为确保完整覆盖至目标第 max_chapters 章（如前10章包含第10章），切片长度+1
                    has_zero = any(ch.get("chapter_number") == 0 for ch in chapter_list[:2])
                    slice_len = (max_chapters + 1) if (has_zero and len(chapter_list) > max_chapters) else max_chapters
                    chapter_list = chapter_list[:slice_len]

                total = len(chapter_list)
                stats["total_chapters"] = total
                logger.info(f"[NovelDownloader] 分段下载: 《{stats['title']}》 共 {total} 章 (fanqie_api_ok={fanqie_api_ok})")

                # 3. 确保 DB 记录
                novel_id = await self._ensure_novel_record(book_id, book_info, total)
                # 仅将字数达标的完整章节计入已下载，残章（<MIN_CHAPTER_CHARS）留给后续重新补齐
                downloaded_numbers = set(await self._novel_db.get_downloaded_chapter_numbers(novel_id, min_chars=MIN_CHAPTER_CHARS))
                await self._novel_db.update_novel_status(novel_id, "downloading", len(downloaded_numbers))

                # 4. 分段：免费章 vs VIP 章
                # Cookie 无效或番茄API失败时，全部章节走书源通道（Phase 1 跳过）
                # ===== 通道选择逻辑 =====
                # 番茄前 free_chapter_count 章（默认10~15章）为公开免费试读章节，
                # 若存在第 0 章，免费章节数量相应增加 1，使第 10 章也纳入 Phase 1 官方免费通道
                eff_free_count = free_chapter_count
                if any(ch.get("chapter_number") == 0 for ch in chapter_list[:2]):
                    eff_free_count += 1

                if channel == "cookie":
                    # Cookie 通道模式：仅下载免费章节，VIP 章节不处理
                    free_chapters = chapter_list[:eff_free_count] if fanqie_api_ok else []
                    vip_chapters = []
                    logger.info(
                        f"[NovelDownloader] Cookie 通道模式: 仅下载前 {len(free_chapters)} 章免费内容"
                    )
                else:
                    # V31 通道收敛（2026-10-24）：Rain API / Web 搜索 / 无头浏览器 /
                    # 规则书源自动搜索全部停用。它们对番茄书要么空正文、要么误匹配，
                    # 还会持续触发验证页。这里只保留：
                    #   Phase1 官方免费章节 + Phase3 官方 reader 兜底补齐。
                    free_chapters = chapter_list[:eff_free_count] if fanqie_api_ok else []
                    vip_chapters = []
                    logger.info(
                        "[NovelDownloader] V31 通道收敛：跳过 Rain/Web/Headless/规则自动搜索，"
                        "仅官方免费章 + 官方 reader 兜底"
                    )
                # ===== Phase 1: 免费章节 → 官方免登通道 =====
                pending_batch: list[dict] = []
                if TXT_ONLY:
                    free_chapters = []
                    logger.info("[NovelDownloader] TXT-only：跳过官方免费章节 Phase1")
                if fanqie_api_ok and free_chapters:
                    logger.info(f"[NovelDownloader] Phase 1: 下载免费章节 1-{min(eff_free_count, total)} (官方免登/Cookie 通道)")
                    self._update_progress(book_id, {
                        "status": "downloading",
                        "message": f"Phase 1: 下载免费章节 (1-{min(eff_free_count, total)}/{total})",
                    })

                    # V10.2: 预过滤待下载免费章节，转为批量并发（原逐章串行，10章可能耗时20-50s）
                    free_to_download: list[tuple[int, str, str]] = []
                    for idx, chapter_meta in enumerate(free_chapters):
                        ch_title = chapter_meta.get("title", f"第{idx + 1}章")
                        chapter_number = chapter_meta.get("chapter_number")
                        if chapter_number is None:
                            chapter_number = extract_chapter_number_from_title(ch_title, fallback_idx=idx + 1)
                        if chapter_number in downloaded_numbers:
                            stats["skipped"] += 1
                            continue
                        item_id = chapter_meta.get("item_id", "")
                        if not item_id:
                            stats["failed"] += 1
                            continue
                        free_to_download.append((chapter_number, item_id, ch_title))

                    phase1_start = time.time()
                    phase1_budget = 15.0  # Phase1 软超时预算（秒），前置阶段控总时长

                    async with self._cookie_mgr.get_client() as p1_client:
                        async def _p1_fetch_one(ch_num: int, item_id: str, ch_title: str) -> bool:
                            async with self._chapter_semaphore:
                                return await self._download_chapter_pipeline(
                                    novel_id=novel_id, item_id=item_id,
                                    chapter_number=ch_num, chapter_title=ch_title,
                                    pending_batch=pending_batch,
                                    client=p1_client,
                                )

                        for batch_start in range(0, len(free_to_download), CHAPTER_CONCURRENCY):
                            if book_id in self._cancelled:
                                logger.info(f"[NovelDownloader] Phase 1 检测到取消标志，中止下载: book_id={book_id}")
                                stats["status"] = "cancelled"
                                break
                            # 软 deadline 检查：超时优雅退出，已下载部分保留，剩余可断点续传补全
                            if time.time() - phase1_start > phase1_budget:
                                logger.warning(
                                    f"[NovelDownloader] Phase1 软超时({phase1_budget:.0f}s)，"
                                    f"免费章节未全部完成，可断点续传补全"
                                )
                                stats["_timed_out"] = True
                                break

                            batch = free_to_download[batch_start:batch_start + CHAPTER_CONCURRENCY]
                            results = await asyncio.gather(
                                *[_p1_fetch_one(c, i, t) for c, i, t in batch],
                                return_exceptions=True,
                            )
                            for r in results:
                                if r is True:
                                    stats["downloaded"] += 1
                                else:
                                    stats["failed"] += 1

                            # 批量写入 DB
                            if len(pending_batch) >= BATCH_SIZE:
                                await self._flush_batch(novel_id, pending_batch)
                                pending_batch.clear()

                        if pending_batch:
                            await self._flush_batch(novel_id, pending_batch)
                            pending_batch.clear()

                # V31 物理清理：Rain/Web/Headless/规则书源自动通道已删除。
                # 这里不再有任何旧通道分支；TXT-only 或 TXT→官方补缺由 Phase 2.5/3 处理。
                # ===== Phase 2.5: TXT 全本站优先（V31 新主通道）=====
                # 用户可替换/新增 TXT 站点；命中时一次拿完整明文并按官方目录对齐，
                # 比逐章 reader 更快、更完整。未命中再进入官方 reader 兜底。
                # 当番茄官方 API 不可用或无 TOC 时（fanqie_api_ok=False），只要有书名，仍允许走 TXT 站点纯书源下载。
                target_book_name = (book_name or stats.get("title") or "").strip()
                if (book_id not in self._cancelled) and (chapter_list or target_book_name):
                    try:
                        from app.services.txt_site_source import heal_fill_from_txt_sites

                        txt_titles = {
                            (meta.get("chapter_number") or idx + 1): (meta.get("title") or "")
                            for idx, meta in enumerate(chapter_list)
                        }
                        needed_nums = (
                            list(range(1, len(chapter_list) + 1))
                            if chapter_list
                            else list(range(1, int(max_chapters or 5000) + 1))
                        )
                        self._update_progress(book_id, {
                            "status": "downloading",
                            "message": "TXT 全本站优先：检索已配置站点...",
                        })

                        async def _txt_prog(msg: str, _cur: int, _total: int) -> None:
                            self._update_progress(book_id, {"status": "downloading", "message": msg})

                        aligned, _desc = await asyncio.wait_for(
                            heal_fill_from_txt_sites(
                                book_name=target_book_name,
                                author=author or book_info.get("author", ""),
                                needed_numbers=needed_nums,
                                official_titles=txt_titles,
                                progress=_txt_prog,
                                save_dir=book_export_dir(target_book_name),
                            ),
                            timeout=120,
                        )
                        if book_id in self._cancelled:
                            stats["status"] = "cancelled"
                        elif aligned:
                            stats["txt_aligned"] = len(aligned)
                            stats["txt_max"] = max(aligned.keys())
                            if not chapter_list:
                                stats["total_chapters"] = len(aligned)
                                total = len(aligned)
                            txt_batch = [
                                {"chapter_number": no, "title": data["title"], "content": data["content"]}
                                for no, data in sorted(aligned.items())
                            ]
                            await self._novel_db.replace_chapters(novel_id, txt_batch, sanitize=False)
                            logger.info(f"[NovelDownloader] TXT 全本站命中，覆盖写入 {len(txt_batch)} 章")
                            self._update_progress(book_id, {
                                "status": "downloading",
                                "message": f"TXT 全本站命中 {len(txt_batch)} 章，继续补缺...",
                            })
                    except Exception as exc:
                        logger.warning(f"[NovelDownloader] TXT 全本站优先通道失败（降级官方 reader）: {exc}")

                # ===== Phase 3: 官方 reader 兜底补齐 =====
                # 实测（2026-10-24）：Rain API 对大量章节只返回删减/空内容，但带现有
                # Cookie 的 fanqienovel reader 页面能取到完整正文。此前 VIP_HARD_BLOCK
                # 把官方通道一刀切屏蔽，导致 92 章只落 22 章。这里只补“仍缺失”的章节，
                # 不改写已成功章节；失败仍留给后续 heal。
                if (book_id not in self._cancelled) and (not TXT_ONLY) and fanqie_api_ok and chapter_list:
                    try:
                        current_nums = set(await self._novel_db.get_downloaded_chapter_numbers(
                            novel_id, min_chars=MIN_CHAPTER_CHARS
                        ))
                        official_todo = []
                        for idx, meta in enumerate(chapter_list):
                            no = meta.get("chapter_number")
                            if no is None:
                                no = extract_chapter_number_from_title(meta.get("title", ""), fallback_idx=idx + 1)
                            if no in current_nums:
                                continue
                            item_id = meta.get("item_id", "")
                            if not item_id:
                                continue
                            official_todo.append((int(no), item_id, meta.get("title") or f"第{no}章"))

                        if official_todo:
                            logger.info(
                                f"[NovelDownloader] Phase 3: 官方 reader 兜底补齐 "
                                f"{len(official_todo)} 章（Cookie reader 通道）"
                            )
                            self._update_progress(book_id, {
                                "status": "downloading",
                                "message": f"官方通道兜底补齐 {len(official_todo)} 章...",
                            })
                            official_sem = asyncio.Semaphore(1)

                            async def _official_fetch(no: int, item_id: str, title: str) -> bool:
                                async with official_sem:
                                    ok = await self._download_chapter_pipeline(
                                        novel_id=novel_id,
                                        item_id=item_id,
                                        chapter_number=no,
                                        chapter_title=title,
                                        pending_batch=pending_batch,
                                        client=None,
                                    )
                                    await asyncio.sleep(random.uniform(2.5, 4.0))
                                    if len(pending_batch) >= BATCH_SIZE:
                                        await self._flush_batch(novel_id, pending_batch)
                                        pending_batch.clear()
                                    return ok

                            official_fail_streak = 0
                            for start in range(0, len(official_todo), 3):
                                if book_id in self._cancelled:
                                    logger.info(f"[NovelDownloader] Phase 3 检测到取消标志，中止下载: book_id={book_id}")
                                    stats["status"] = "cancelled"
                                    break
                                chunk = official_todo[start:start + 3]
                                results = await asyncio.gather(
                                    *[_official_fetch(n, i, t) for n, i, t in chunk],
                                    return_exceptions=True,
                                )
                                for r in results:
                                    if r is True:
                                        stats["downloaded"] += 1
                                        official_fail_streak = 0
                                    else:
                                        stats["failed"] += 1
                                        official_fail_streak += 1
                                if official_fail_streak >= 5:
                                    logger.warning(
                                        "[NovelDownloader] 官方 reader 连续 5 章失败，"
                                        "疑似触发验证/风控，停止兜底，保留已有章节"
                                    )
                                    break
                                self._update_progress(book_id, {
                                    "current_chapter": chunk[-1][0],
                                    "percent": round(chunk[-1][0] / max(total, 1) * 100, 1),
                                    "message": f"官方 reader 兜底: {chunk[-1][0]}/{total}",
                                })
                            if pending_batch:
                                await self._flush_batch(novel_id, pending_batch)
                                pending_batch.clear()
                    except Exception as exc:
                        logger.warning(f"[NovelDownloader] 官方 reader 兜底失败（不影响已下载）: {exc}")

                # 5. 最终状态 — V10.0: 一票否决制，取消 completed_with_errors
                # 使用 stats["total_chapters"] 因为纯书源模式下 total 可能被更新
                final_total = stats["total_chapters"] or total
                failed_count = stats.get("failed", 0)
                downloaded_count = stats.get("downloaded", 0)
                skipped_count = stats.get("skipped", 0)
                # 状态只认数据库已核验章数：本轮可能 skip 旧章、也可能 stats 与落库
                # 因批次/质量校验不一致。继续用 stats 会伪造 4/92 或 57/92。
                try:
                    db_verified = len(await self._novel_db.get_downloaded_chapter_numbers(
                        novel_id, min_chars=MIN_CHAPTER_CHARS
                    ))
                except Exception:
                    db_verified = downloaded_count + skipped_count
                actual_count = max(db_verified, downloaded_count + skipped_count)

                if book_id in self._cancelled:
                    stats["status"] = "cancelled"
                    await self._novel_db.update_novel_status(
                        novel_id,
                        "cancelled",
                        actual_count,
                        total_chapters=final_total,
                        error_message="用户已取消下载",
                    )
                    self._update_progress(book_id, {
                        "status": "cancelled",
                        "current_chapter": actual_count,
                        "total_chapters": final_total,
                        "percent": round(actual_count / final_total * 100, 1) if final_total > 0 else 0.0,
                        "message": "下载已取消",
                    })

                if stats["status"] != "cancelled":
                    # V10.2: 软超时兜底 — 超时但有下载成果时返回 partial，可重试补全
                    # V24: 总软上限随 Phase2 预算伸缩，否则 55s 全局上限会让预算放大形同虚设
                    elapsed_now = time.time() - start_time
                    timed_out = stats.pop("_timed_out", False) or elapsed_now > max(
                        DOWNLOAD_TIMEOUT_SECONDS, 15.0 + _phase2_budget_for(max_chapters, actual_count)
                    )
                    # 确保总章数不小于实际已下载章数，绝不允许分子大于分母（如 172/100）
                    final_total = max(final_total, actual_count)

                    if actual_count >= final_total and final_total > 0:
                        final_status = "completed"
                        error_msg = ""
                    elif actual_count > 0:
                        final_status = "partial"
                        missing_cnt = max(0, final_total - actual_count)
                        if TXT_ONLY:
                            missing_nums = [
                                n for n in range(1, final_total + 1)
                                if n not in set(await self._novel_db.get_downloaded_chapter_numbers(
                                    novel_id, min_chars=MIN_CHAPTER_CHARS
                                ))
                            ]
                            miss_preview = "、".join(str(n) for n in missing_nums[:12])
                            if missing_nums and len(missing_nums) > 12:
                                miss_preview += "…"
                            if stats.get("txt_aligned"):
                                error_msg = (
                                    f"TXT 站点已对齐到第 {stats.get('txt_max', actual_count)} 章"
                                    f"（官方共 {final_total} 章），缺第 {miss_preview} 章。"
                                    f"站点尚未更新或该站缺章，请到「设置 → 下载设置 → 新增 TXT 站点」"
                                    f"补充包含这些章节的站点后，再点「补全缺失章节」。"
                                )
                            else:
                                error_msg = (
                                    f"所有已启用 TXT 站点均未收录或无法解析《{stats.get('title', '')}》。"
                                    f"请到「设置 → 下载设置 → 新增 TXT 站点」添加有这本书的站点后重试。"
                                )
                        else:
                            error_msg = (
                                f"未完全下载：已下载 {actual_count}/{final_total} 章（已入库可读，缺 {missing_cnt} 章）。"
                                f"可在下载管理中点击「补全缺失章节」继续补齐。"
                            )
                    else:
                        final_status = "failed"
                        error_msg = f"下载失败：未能获取任何有效章节（共 {failed_count} 章失败）。"

                    stats["status"] = final_status
                    await self._novel_db.update_novel_status(
                        novel_id,
                        final_status,
                        actual_count,
                        total_chapters=final_total,
                        error_message=error_msg if error_msg else None,
                    )
                    self._update_progress(book_id, {
                        "status": final_status,
                        "current_chapter": actual_count,
                        "total_chapters": final_total,
                        "percent": 100.0 if final_status == "completed" else round(
                            actual_count / final_total * 100, 1
                        ) if final_total > 0 else 0,
                        "message": error_msg if error_msg else "下载完成：全书所有章节均已完整下载。",
                    })

                    try:
                        await self._export_novel_txt(novel_id, stats["title"])
                    except Exception as export_err:
                        logger.warning(f"[NovelDownloader] TXT 导出失败: {export_err}")

            except Exception as e:
                logger.error(f"[NovelDownloader] 分段下载管线异常: {e}", exc_info=True)
                stats["status"] = "failed"
                self._update_progress(book_id, {"status": "failed", "message": f"下载异常: {str(e)}"})

            finally:
                stats["elapsed_seconds"] = round(time.time() - start_time, 2)
                self.release(book_id)
                # 完成/失败通知：整批下载收尾统一推送一次，覆盖 completed / partial / failed
                _status_txt = {
                    "completed": "全部章节已下载完成",
                    "partial": "部分章节下载完成（其余失败）",
                    "failed": "下载失败",
                }.get(stats.get("status"), "下载已结束")
                await notify_intention(
                    f"《{stats.get('title') or book_name or book_id}》：{_status_txt}"
                )
                logger.info(
                    f"[NovelDownloader] 分段下载结束: 《{stats['title']}》 "
                    f"status={stats['status']}, downloaded={stats['downloaded']}, "
                    f"skipped={stats['skipped']}, failed={stats['failed']}, "
                    f"elapsed={stats['elapsed_seconds']}s"
                )

        return stats

    # ═════════════════════════════════════════════════════════════════════════════
    # V9.4: Web 搜索引擎后备方案（Bing + DuckDuckGo 双引擎，RuleBasedScraper 回退）
    # ═════════════════════════════════════════════════════════════════════════════

    # 搜索引擎优先级：Bing 优先（中文搜索质量好），DuckDuckGo 后备
    _SEARCH_ENGINES = ["bing", "duckduckgo"]

    async def get_download_progress(self, book_id: str) -> dict:
        """
        获取指定书籍的当前下载进度。

        Args:
            book_id: 番茄小说 book_id

        Returns:
            进度字典，若无下载任务则返回空状态
        """
        if book_id in self._progress:
            progress = dict(self._progress[book_id])
            # V10.2: 基于 started_at 计算已用时间，供前端展示 ETA
            started_at = progress.get("started_at")
            if started_at:
                try:
                    progress["elapsed_seconds"] = round(
                        (datetime.now() - datetime.fromisoformat(started_at)).total_seconds(), 1
                    )
                except (ValueError, TypeError):
                    progress["elapsed_seconds"] = 0.0
            else:
                progress["elapsed_seconds"] = 0.0
            return progress
        return {
            "status": "idle",
            "current_chapter": 0,
            "total_chapters": 0,
            "percent": 0.0,
            "message": "无下载任务",
            "started_at": None,
            "elapsed_seconds": 0.0,
        }

    def cancel_download(self, book_id: str) -> None:
        """
        取消正在进行的下载。

        Args:
            book_id: 要取消下载的书籍 ID
        """
        self._cancelled.add(book_id)
        logger.info(f"[NovelDownloader] 已标记取消: book_id={book_id}")
        self._update_progress(book_id, {
            "status": "cancelling",
            "message": "正在取消下载...",
        })

    # ─── V11.2: 自愈型补齐与自愈型导出 ──────────────────────────────────────────

    async def heal_and_download_missing(
        self, book_id: str, max_chapters: int = 0
    ) -> dict:
        """
        V11.2: 精准补齐核心算法（自愈型下载）。

        1. 对账：扫描本地数据库，找出缺失或字数不达标(<自适应门槛)的章节
        2. 补漏：利用多源拼图算法定向拉取，不重复请求已完好章节
        3. 状态升级：全部补齐后更新小说状态为 completed

        Args:
            book_id: 番茄小说 book_id（source_book_id）
            max_chapters: 最大章节数（0 表示全部）

        Returns:
            {"success": bool, "msg": str, "healed_count": int, "total_missing": int}
        """
        start_time = time.time()
        # V11.2.1: 使用 book_id 作为进度 key，使前端能通过 /download/progress/{book_id} 轮询
        heal_key = book_id

        self._update_progress(heal_key, {
            "status": "downloading",
            "current_chapter": 0,
            "total_chapters": 0,
            "percent": 0,
            "message": "正在对账，扫描全书缺失与残章...",
            "started_at": datetime.now().isoformat(),
        })

        try:
            # 1. 获取小说元数据
            novel_info = await self._novel_db.get_novel_by_source_book_id(book_id)
            if not novel_info:
                # 回退：直接用 book_id 作为 novel_id 查
                novel_info = await self._novel_db.get_novel(book_id)
            if not novel_info:
                return {"success": False, "msg": "未找到本地小说记录。"}

            novel_id = novel_info["id"]
            book_name = novel_info.get("title", "")
            author = novel_info.get("author", "")
            source_book_id = novel_info.get("source_book_id", book_id)

            # 2. 获取官方最新章节目录（用于对账总章节数）
            total_chapters = novel_info.get("total_chapters", 0)
            official_chapters = []
            try:
                official_chapters = await self._fetch_chapter_list(source_book_id)
                if official_chapters:
                    total_chapters = len(official_chapters)
            except Exception as e:
                logger.warning(f"[Heal] 对账时获取官方目录失败: {e}")

            if total_chapters == 0:
                return {"success": False, "msg": "对账失败：无法获取小说总章节数。"}

            final_total = max_chapters if max_chapters > 0 else total_chapters

            # 3. 扫描本地已存在的章节，分离"完好"与"残缺"
            downloaded_chapters = await self._novel_db.get_chapters_ordered(novel_id)
            valid_numbers: set[int] = set()
            incomplete_numbers: list[int] = []

            for ch in downloaded_chapters:
                ch_num = ch.get("chapter_number", 0)
                ch_title = ch.get("title", "")
                ch_content = ch.get("content", "")
                min_chars = _get_min_chars_for_title(ch_title)

                if len(ch_content) >= min_chars:
                    valid_numbers.add(ch_num)
                else:
                    # 残章：字数不达标，需要重新拉取
                    incomplete_numbers.append(ch_num)

            # 4. 算出真正缺失的章节号
            missing_numbers = [
                num for num in range(1, final_total + 1) if num not in valid_numbers
            ]
            # 合并缺失 + 残章（去重）；残章仅限本次范围（>final_total 的历史残章
            # 用删减版源永远补不达标，不应拖垮每次 heal——由 TXT 全本覆盖统一解决）
            all_to_heal = sorted(
                set(
                    missing_numbers
                    + [n for n in incomplete_numbers if n <= final_total]
                )
            )

            if not all_to_heal:
                # 全书完整，直接升级状态
                await self._novel_db.update_novel_status(
                    novel_id, "completed",
                    downloaded=len(valid_numbers),
                    total_chapters=final_total,
                )
                self._update_progress(heal_key, {
                    "status": "completed",
                    "current_chapter": final_total,
                    "total_chapters": final_total,
                    "percent": 100,
                    "message": "对账完成：全书所有章节均已完整、无残章！",
                })
                return {
                    "success": True,
                    "msg": "无需补齐，全书已完整。",
                    "healed_count": 0,
                    "total_missing": 0,
                }

            logger.info(
                f"[Heal] 《{book_name}》精准补齐启动: "
                f"缺失 {len(missing_numbers)} 章 + 残章 {len(incomplete_numbers)} 章 "
                f"= 共 {len(all_to_heal)} 章需补齐"
            )

            self._update_progress(heal_key, {
                "current_chapter": len(valid_numbers),
                "total_chapters": final_total,
                "percent": round(len(valid_numbers) / final_total * 100, 1) if final_total > 0 else 0,
                "message": f"正在补齐 {len(all_to_heal)} 个缺失/残缺章节（已完好 {len(valid_numbers)}/{final_total} 章）...",
            })

            # 官方目录标题映射（章号 → 标题），供 TXT 全本站对齐使用
            official_titles: dict[int, str] = {
                i + 1: (ch.get("title") or "")
                for i, ch in enumerate(official_chapters)
            } if official_chapters else {}

            # 4.5 TXT 全本站快补（V12 优先通道）
            # 章节级通道（Cookie/规则书源/rain 网关）正文为删减版（每章仅前 ~1/3）；
            # TXT 全本站提供完整明文分段包（几秒一个包），且章节编排与官方目录一致
            # （2026-09 法宝仲裁实证：官方前30章与速读谷逐章标题完全相同）。
            # 采用全量重建模式覆盖写入，同时纠正历史规则书源按本站序号写入导致的章号污染。
            txt_site_covered: set[int] = set()
            if official_titles:
                try:
                    from app.services.txt_site_source import heal_fill_from_txt_sites

                    async def _txt_progress(message: str, current: int, total: int) -> None:
                        self._update_progress(heal_key, {
                            "status": "downloading",
                            "message": message,
                        })

                    self._update_progress(heal_key, {
                        "status": "downloading",
                        "message": "尝试 TXT 全本站快补（完整明文，秒级全包）...",
                    })
                    aligned, site_desc = await heal_fill_from_txt_sites(
                        book_name=book_name,
                        author=author,
                        needed_numbers=list(range(1, final_total + 1)),
                        official_titles=official_titles,
                        progress=_txt_progress,
                        save_dir=book_export_dir(book_name),
                    )
                    if aligned:
                        batch = [
                            {"chapter_number": no, "title": data["title"], "content": data["content"]}
                            for no, data in sorted(aligned.items())
                        ]
                        # chapters 表主键是 uuid，INSERT 不去重 (novel_id, chapter_number)，
                        # 覆盖写入必须先清理同章号旧行（删减版/错书污染行）。
                        # V26.9: 删旧+写新合并为单事务——原先两次独立事务之间的窗口
                        # 一旦抛错就是「旧章已删、新章未落」，该书正文直接缺一块。
                        self._update_progress(heal_key, {
                            "status": "downloading",
                            "message": f"正在原子覆盖入库（{len(batch)} 章，单事务）…",
                        })
                        written = await self._novel_db.replace_chapters(novel_id, batch, sanitize=False)
                        self._update_progress(heal_key, {
                            "status": "downloading",
                            "message": f"入库完成（{written} 章）",
                        })
                        txt_site_covered = set(aligned.keys())
                        # 合并版导出：《书名》/作者/简介/正文 单文件（替代分包），
                        # 全文本清除水印行与 &larr;/&rarr; 导航实体；
                        # 简介取站点详情页原文（site_desc），DB description 兜底
                        try:
                            from app.services.txt_site_source import export_merged_txt
                            export_merged_txt(
                                save_dir=book_export_dir(book_name),
                                book_name=book_name,
                                author=author,
                                description=site_desc or str(novel_info.get("description") or ""),
                                chapters=[
                                    {"title": data["title"], "content": data["content"]}
                                    for _no, data in sorted(aligned.items())
                                ],
                                progress=lambda msg: self._update_progress(heal_key, {
                                    "status": "downloading",
                                    "message": msg,
                                }),
                            )
                        except Exception as e:
                            logger.warning(f"[Heal] TXT 合并版导出失败（不影响入库）: {e}")
                        logger.info(
                            f"[Heal] TXT全本站快补成功: 覆盖写入 {len(batch)} 章"
                            "（官方编排全量重建，纠正历史章号污染）"
                        )
                except Exception as e:
                    logger.warning(f"[Heal] TXT全本站快补失败（降级到章节级通道）: {e}")

            # TXT 覆盖后重新对账：已完整的不再走章节级通道
            if txt_site_covered:
                downloaded_chapters = await self._novel_db.get_chapters_ordered(novel_id)
                valid_numbers = set()
                incomplete_numbers = []
                for ch in downloaded_chapters:
                    ch_num = ch.get("chapter_number", 0)
                    if len(ch.get("content", "")) >= _get_min_chars_for_title(ch.get("title", "")):
                        valid_numbers.add(ch_num)
                    else:
                        incomplete_numbers.append(ch_num)
                missing_numbers = [
                    num for num in range(1, final_total + 1) if num not in valid_numbers
                ]
                all_to_heal = sorted(
                    set(
                        missing_numbers
                        + [n for n in incomplete_numbers if n <= final_total]
                    )
                )
                if not all_to_heal:
                    await self._novel_db.update_novel_status(
                        novel_id, "completed",
                        downloaded=len(valid_numbers),
                        total_chapters=final_total,
                    )
                    elapsed = round(time.time() - start_time, 2)
                    self._update_progress(heal_key, {
                        "status": "completed",
                        "current_chapter": final_total,
                        "total_chapters": final_total,
                        "percent": 100,
                        "message": f"TXT 全本站补齐完成！全书 {final_total} 章完整明文。耗时 {elapsed}s",
                    })
                    return {
                        "success": True,
                        "msg": f"TXT 全本站补齐完成！全书 {final_total} 章完整。耗时 {elapsed}s",
                        "healed_count": len(txt_site_covered),
                        "total_missing": 0,
                        "elapsed_seconds": elapsed,
                    }

            # 5. V31 通道收敛：只走官方 reader 补缺。
            # 规则书源/Rain API/Web 搜索/无头浏览器已从自动链路剔除，
            # 避免误匹配、空正文和持续验证页。
            official_item_by_no: dict[int, str] = {}
            if TXT_ONLY:
                all_to_heal = []
            for idx, meta in enumerate(official_chapters or []):
                no = meta.get("chapter_number") or (idx + 1)
                item = meta.get("item_id") or ""
                if item:
                    official_item_by_no[int(no)] = item

            heal_pending: list[dict] = []
            official_fail = 0
            for no in all_to_heal:
                if book_id in self._cancelled:
                    break
                item_id = official_item_by_no.get(no)
                if not item_id:
                    official_fail += 1
                    continue
                title = official_titles.get(no, f"第{no}章")
                self._update_progress(heal_key, {
                    "status": "downloading",
                    "current_chapter": no,
                    "total_chapters": final_total,
                    "percent": round(no / max(final_total, 1) * 100, 1),
                    "message": f"官方 reader 补缺: {no}/{final_total}",
                })
                ok = await self._download_chapter_pipeline(
                    novel_id=novel_id,
                    item_id=item_id,
                    chapter_number=no,
                    chapter_title=title,
                    pending_batch=heal_pending,
                    client=None,
                )
                if ok:
                    official_fail = 0
                else:
                    official_fail += 1
                if len(heal_pending) >= BATCH_SIZE:
                    await self._flush_batch(novel_id, heal_pending)
                    heal_pending.clear()
                if official_fail >= 5:
                    logger.warning(
                        "[Heal] 官方 reader 连续 5 章失败，疑似验证页/风控，停止补缺"
                    )
                    break
                await asyncio.sleep(random.uniform(2.0, 3.5))

            if heal_pending:
                await self._flush_batch(novel_id, heal_pending)
                heal_pending.clear()

            # 6. 检查补齐结果，决定最终状态
            # 真实有效章节必须在 1..final_total 范围内，且字数达标
            valid_downloaded_set: set[int] = set()
            for ch in await self._novel_db.get_chapters_ordered(novel_id):
                ch_num = ch.get("chapter_number", 0)
                if 1 <= ch_num <= final_total:
                    ch_title = ch.get("title", "")
                    ch_content = ch.get("content", "")
                    if len(ch_content) >= _get_min_chars_for_title(ch_title):
                        valid_downloaded_set.add(ch_num)

            final_valid = len(valid_downloaded_set)
            final_total = max(final_total, final_valid)
            still_missing = max(0, final_total - final_valid)
            healed = max(0, final_valid - len(valid_numbers))
            elapsed = round(time.time() - start_time, 2)

            if still_missing == 0:
                # 全部补齐 → 状态升级为 completed
                await self._novel_db.update_novel_status(
                    novel_id, "completed",
                    downloaded=final_valid,
                    total_chapters=final_total,
                    error_message=None,
                )
                self._update_progress(heal_key, {
                    "status": "completed",
                    "current_chapter": final_total,
                    "total_chapters": final_total,
                    "percent": 100,
                    "message": f"补齐完成！全书 {final_total} 章完整无缺漏。耗时 {elapsed}s",
                })
                return {
                    "success": True,
                    "msg": f"补齐完成！成功修复 {healed} 章，全书 {final_total} 章完整。耗时 {elapsed}s",
                    "healed_count": healed,
                    "total_missing": 0,
                    "still_missing": 0,
                    "elapsed_seconds": elapsed,
                }
            else:
                # 仍有缺失 → 状态必须严格保持 partial，绝不能标记为 completed！
                err_msg = f"部分补齐：已达标 {final_valid}/{final_total} 章，仍有 {still_missing} 章缺失或未达标。"
                await self._novel_db.update_novel_status(
                    novel_id, "partial",
                    downloaded=final_valid,
                    total_chapters=final_total,
                    error_message=err_msg,
                )
                self._update_progress(heal_key, {
                    "status": "partial",
                    "current_chapter": final_valid,
                    "total_chapters": final_total,
                    "percent": round(final_valid / final_total * 100, 1),
                    "message": err_msg,
                })
                return {
                    "success": True,
                    "msg": f"部分补齐：已达标 {final_valid}/{final_total} 章，仍有 {still_missing} 章未补齐。耗时 {elapsed}s",
                    "healed_count": healed,
                    "total_missing": len(all_to_heal),
                    "still_missing": still_missing,
                    "elapsed_seconds": elapsed,
                }

        except Exception as e:
            logger.error(f"[Heal] 补齐失败: {e}", exc_info=True)
            self._update_progress(heal_key, {
                "status": "failed",
                "message": f"补齐失败: {e}",
            })
            return {"success": False, "msg": f"补齐失败: {e}"}

    async def heal_and_export_txt(self, book_id: str) -> str:
        """
        V11.2: 自愈型导出。
        在导出前自动核对缺失章，如果存在，静默触发 heal_and_download_missing 补齐后，再执行写盘。

        Args:
            book_id: 番茄小说 book_id 或 novel_id

        Returns:
            导出文件的绝对路径
        """
        # 1. 查找小说记录
        novel_info = await self._novel_db.get_novel_by_source_book_id(book_id)
        if not novel_info:
            novel_info = await self._novel_db.get_novel(book_id)
        if not novel_info:
            logger.warning(f"[HealExport] 未找到小说记录: {book_id}")
            return ""

        novel_id = novel_info["id"]
        title = novel_info.get("title", "")
        source_book_id = novel_info.get("source_book_id", book_id)
        total = novel_info.get("total_chapters", 0)

        # 2. 快速检查是否有缺失章
        if total > 0:
            downloaded = await self._novel_db.get_downloaded_chapter_numbers(novel_id)
            downloaded_set = set(downloaded)
            missing = [i for i in range(1, total + 1) if i not in downloaded_set]

            if missing and len(missing) <= 50:
                logger.info(
                    f"[HealExport] 导出前触发自愈: 《{title}》发现缺失 {len(missing)} 章，正在补全..."
                )
                try:
                    await self.heal_and_download_missing(source_book_id)
                except Exception as e:
                    logger.warning(f"[HealExport] 自愈补齐失败，继续导出已有内容: {e}")

        # 3. 执行标准导出
        return await self._export_novel_txt(novel_id, title)

    # ─── 内部方法：网络请求 ─────────────────────────────────────────────────────

    # 番茄书籍页 <title> 常见的 SEO 垃圾后缀，需剥离以还原干净书名
    _SEO_SUFFIXES = (
        "完整版在线免费阅读", "在线免费阅读", "免费阅读", "完整版",
        "最新章节", "无弹窗", "笔趣阁", "番茄小说",
    )

    @classmethod
    def _clean_seo_text(cls, text: str) -> str:
        """剥离书名/作者上的 SEO 垃圾后缀，还原干净文本。"""
        if not text:
            return text
        cleaned = text.strip()
        # 反复剥离后缀（可能叠加多个）
        changed = True
        while changed:
            changed = False
            for suffix in cls._SEO_SUFFIXES:
                if cleaned.endswith(suffix) and len(cleaned) > len(suffix):
                    cleaned = cleaned[: -len(suffix)].strip()
                    changed = True
            # 末尾残留的分隔符
            cleaned = cleaned.strip("_-|,，、 ")
        return cleaned or text.strip()

    @classmethod
    def is_vip_chapter(
        cls,
        chapter_number: int,
        free_chapter_count: int = 0,
        threshold: int = VIP_CHAPTER_THRESHOLD,
    ) -> bool:
        """
        判定章节是否为付费章节。

        双轨制路由判定逻辑：
        1. 优先使用官方 API 的 free_chapter_count（番茄 API 明确标记的免费章节数）
        2. 无官方标记时（纯书源模式），回退到经验阈值判定

        Args:
            chapter_number: 章节编号（从 1 开始）
            free_chapter_count: 官方 API 免费章节数（0 表示无官方标记）
            threshold: 经验付费阈值（默认 100 章后视为付费）

        Returns:
            True 表示该章节为付费章节
        """
        if free_chapter_count > 0:
            return chapter_number > free_chapter_count
        return chapter_number > threshold

    async def _fetch_book_info(self, book_id: str) -> Optional[dict]:
        """
        获取书籍元数据（标题、作者、简介）。

        通过解析书籍页面的 ld+json 结构化数据获取。

        Args:
            book_id: 番茄小说 book_id

        Returns:
            {"title": str, "author": str, "description": str, "cover_url": str}
            失败返回 None
        """
        # V9.4: 剥离平台前缀（如 fanqie_7143038691944959011 → 7143038691944959011）
        clean_book_id = book_id.replace("fanqie_", "").replace("qidian_", "").replace("jjwxc_", "")
        url = FANQIE_BOOK_PAGE_URL.format(book_id=clean_book_id)
        logger.debug(f"[NovelDownloader] 获取书籍信息: {url} (原 book_id={book_id})")

        try:
            async with self._cookie_mgr.get_client() as client:
                resp = await client.get(url)
                resp.raise_for_status()
                html = resp.text

            # 1. 尝试从 HTML 中提取 ld+json
            book_info = self._parse_ld_json(html)
            if book_info and book_info.get("description"):
                book_info["title"] = self._clean_seo_text(book_info.get("title", ""))
                book_info["author"] = self._clean_seo_text(book_info.get("author", ""))
                logger.info(
                    f"[NovelDownloader] 书籍信息(LD+JSON): 《{book_info.get('title', '')}》 "
                    f"作者: {book_info.get('author', '')}, 简介长度: {len(book_info.get('description', ''))}"
                )
                return book_info

            # 2. 从 DOM / Meta 中深度解析书名、作者、简介、封面
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "html.parser")

            # 2.1 提取简介
            description = (book_info.get("description", "") if book_info else "")
            if not description:
                # 优先级 A: 番茄书页专有 class: page-abstract-content / abstract-content-text
                abstract_node = soup.find(class_=re.compile(r"page-abstract-content|abstract-content-text|book-abstract|intro-content", re.I))
                if abstract_node:
                    description = abstract_node.get_text(separator="\n", strip=True)

            if not description:
                # 优先级 B: meta description
                meta_desc = soup.find("meta", attrs={"name": "description"}) or soup.find("meta", attrs={"property": "og:description"})
                if meta_desc and meta_desc.get("content"):
                    c = meta_desc.get("content", "").strip()
                    c = re.sub(r"^.*?最新章节.*?txt下载[。，,\.\s]*", "", c).strip()
                    if c:
                        description = c

            if not description:
                # 优先级 C: 内联 JSON 变量正则匹配
                m_abs = re.search(r'\"abstract\"\s*:\s*\"(.*?)\"', html)
                if m_abs:
                    try:
                        description = json.loads(f'"{m_abs.group(1)}"')
                    except Exception:
                        description = m_abs.group(1)

            # 2.2 提取作者
            author = (book_info.get("author", "") if book_info else "")
            if not author:
                author_node = soup.find(class_=re.compile(r"author-name-text|author-name", re.I))
                if author_node:
                    author = self._clean_seo_text(author_node.get_text(strip=True))

            if not author:
                meta_author = soup.find("meta", attrs={"property": "og:novel:author"}) or soup.find("meta", attrs={"name": "author"})
                if meta_author and meta_author.get("content"):
                    author = self._clean_seo_text(meta_author.get("content", "").strip())

            # 2.3 提取封面
            cover_url = (book_info.get("cover_url", "") if book_info else "")
            if not cover_url:
                cover_img = soup.find("img", class_=re.compile(r"cover|thumb|book-img", re.I))
                if cover_img and cover_img.get("src"):
                    cover_url = cover_img.get("src")
                    if cover_url.startswith("//"):
                        cover_url = "https:" + cover_url
            if not cover_url:
                meta_img = soup.find("meta", attrs={"property": "og:image"})
                if meta_img and meta_img.get("content"):
                    cover_url = meta_img.get("content", "").strip()

            # 2.4 提取书名
            title = (book_info.get("title", "") if book_info else "")
            if not title:
                h1 = soup.find("h1")
                if h1:
                    title = self._clean_seo_text(h1.get_text(strip=True))

            if not title:
                title_match = re.search(r"<title>([^<]+)</title>", html)
                if title_match:
                    raw_title = title_match.group(1).strip()
                    parts = re.split(r"[_\-|]", raw_title)
                    title = self._clean_seo_text(parts[0].strip()) if parts else self._clean_seo_text(raw_title)

            # 兜底：内联 JS 状态提取
            if not author:
                js_author = self._extract_author_from_js_state(html)
                if js_author:
                    author = self._clean_seo_text(js_author)
            if not title:
                js_title = self._extract_title_from_js_state(html)
                if js_title:
                    title = self._clean_seo_text(js_title)

            logger.info(
                f"[NovelDownloader] 书籍信息深度解析: title=《{title}》, "
                f"author={author}, desc_len={len(description)}, cover={'yes' if cover_url else 'no'}"
            )
            return {
                "title": title or f"未知书籍_{book_id}",
                "author": author,
                "description": description,
                "cover_url": cover_url,
            }

            logger.warning(f"[NovelDownloader] 无法解析书籍信息: book_id={book_id}")
            return {"title": f"未知书籍_{book_id}", "author": "", "description": "", "cover_url": ""}

        except httpx.HTTPStatusError as e:
            logger.error(
                f"[NovelDownloader] 获取书籍信息 HTTP 错误: {e.response.status_code}"
            )
            return None
        except httpx.RequestError as e:
            logger.error(f"[NovelDownloader] 获取书籍信息网络错误: {e}")
            return None
        except Exception as e:
            logger.error(f"[NovelDownloader] 获取书籍信息未知错误: {e}")
            return None

    async def _fetch_chapter_list(self, book_id: str) -> list:
        """
        从番茄小说 API 获取章节列表。

        Args:
            book_id: 番茄小说 book_id

        Returns:
            章节元数据列表: [{"item_id": str, "title": str}, ...]
            失败返回空列表
        """
        logger.debug(f"[NovelDownloader] 获取章节列表: book_id={book_id}")

        # V9.4: 剥离平台前缀
        clean_book_id = book_id.replace("fanqie_", "").replace("qidian_", "").replace("jjwxc_", "")
        try:
            async with self._cookie_mgr.get_client() as client:
                resp = await client.get(
                    FANQIE_DIRECTORY_URL, params={"bookId": clean_book_id}
                )
                resp.raise_for_status()
                data = resp.json()

            # 解析响应结构
            # 番茄 API 返回 camelCase: {"data": {"chapterListWithVolume": [{"itemId": ..., "title": ...}]}}
            chapter_list = []

            if isinstance(data, dict):
                payload = data.get("data", data)

                # 如果 payload 直接是列表，当作章节列表处理
                if isinstance(payload, list):
                    for item in payload:
                        if isinstance(item, dict):
                            item_id = item.get("itemId") or item.get("item_id", "")
                            if item_id:
                                chapter_list.append({"item_id": item_id, "title": item.get("title", "")})
                elif isinstance(payload, dict):
                    # 结构1: chapterListWithVolume / chapter_list_with_volume
                    # 支持两种格式:
                    #   A. 扁平章节列表: [{"itemId": ..., "title": ...}, ...]
                    #   B. 分卷嵌套列表: [[{"itemId": ..., "title": ...}, ...], ...]
                    #      每个子列表是一个卷的章节（直接是 dict 列表，无卷名）
                    volumes = payload.get("chapterListWithVolume") or payload.get("chapter_list_with_volume", [])
                    if volumes and isinstance(volumes, list):
                        for i, item in enumerate(volumes):
                            if isinstance(item, dict):
                                # 格式 A: 扁平章节
                                item_id = item.get("itemId") or item.get("item_id", "")
                                title = item.get("title", "")
                                if item_id:
                                    chapter_list.append({"item_id": item_id, "title": title})
                            elif isinstance(item, list):
                                # 格式 B: 分卷嵌套列表，直接遍历子列表中的章节 dict
                                for ch in item:
                                    if isinstance(ch, dict):
                                        item_id = ch.get("itemId") or ch.get("item_id", "")
                                        title = ch.get("title", "")
                                        if item_id:
                                            chapter_list.append({"item_id": item_id, "title": title})

                    # 结构2: 直接的 chapter_list / chapterList
                    if not chapter_list:
                        direct_list = payload.get("chapterList") or payload.get("chapter_list", [])
                        if isinstance(direct_list, list):
                            for ch in direct_list:
                                if isinstance(ch, dict):
                                    item_id = ch.get("itemId") or ch.get("item_id", "")
                                    chapter_list.append({"item_id": item_id, "title": ch.get("title", "")})

                    # 结构3: allItemIds (仅 ID 列表)
                    if not chapter_list:
                        all_ids = payload.get("allItemIds") or payload.get("all_item_ids", [])
                        if isinstance(all_ids, list):
                            for idx, item_id in enumerate(all_ids):
                                chapter_list.append({"item_id": str(item_id), "title": f"第{idx + 1}章"})

            chapter_list = normalize_chapter_metadata_list(chapter_list)
            logger.info(
                f"[NovelDownloader] 章节列表解析完成: {len(chapter_list)} 章 (已规范化真实章号)"
            )
            return chapter_list

        except httpx.HTTPStatusError as e:
            logger.error(
                f"[NovelDownloader] 获取章节列表 HTTP 错误: {e.response.status_code}"
            )
            return []
        except httpx.RequestError as e:
            logger.error(f"[NovelDownloader] 获取章节列表网络错误: {e}")
            return []
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            logger.error(f"[NovelDownloader] 章节列表解析错误: {e}")
            return []
        except Exception as e:
            logger.error(f"[NovelDownloader] 获取章节列表未知错误: {e}")
            return []

    async def _fetch_chapter_content(
        self, chapter_item_id: str, client: Optional[httpx.AsyncClient] = None
    ) -> Optional[dict]:
        """
        获取单章内容（BeautifulSoup DOM 解析 + __INITIAL_STATE__ 双通道）。

        主通道：用 BeautifulSoup 解析 reader 页面的 .muye-reader-content div，
        递归提取 <p> 标签中的文本。此方式对所有章节均有效（参考 FanqieNovelDownloader）。
        备用通道：从 __INITIAL_STATE__ JSON 中提取 content 字段。

        支持指数退避重试（应对 HTTP 429 速率限制），支持外部传入长连接 Client 复用 TLS 握手。

        Args:
            chapter_item_id: 章节 item_id
            client: 可选的长连接 httpx.AsyncClient 实例（保持 Keep-Alive）

        Returns:
            {"content": str, "font_url": str, "title": str}
            失败返回 None
        """
        from app.services.fanqie_login import PC_USER_AGENT
        from bs4 import BeautifulSoup

        reader_url = FANQIE_READER_PAGE_URL.format(item_id=chapter_item_id)
        headers = {
            "User-Agent": PC_USER_AGENT,
            "Referer": "https://fanqienovel.com/",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

        for attempt in range(MAX_RETRIES):
            try:
                if client is not None:
                    resp = await client.get(reader_url, headers=headers)
                else:
                    async with self._cookie_mgr.get_client() as new_client:
                        resp = await new_client.get(reader_url, headers=headers)

                # 处理速率限制
                if resp.status_code == 429:
                    backoff = min(
                        BACKOFF_BASE ** (attempt + 1) + random.uniform(0, 1),
                        BACKOFF_MAX,
                    )
                    logger.warning(
                        f"[NovelDownloader] 触发速率限制 (429)，"
                        f"退避 {backoff:.1f}s (attempt {attempt + 1}/{MAX_RETRIES})"
                    )
                    await asyncio.sleep(backoff)
                    continue

                resp.raise_for_status()
                html_text = resp.text

                # ===== 先解析 __INITIAL_STATE__：拿正确的章节标题 + 备用正文 =====
                # 章节标题（如"第1章 戏鬼回家"）只在 chapterData.title 里；
                # 页面 h1/.reader-title 是书名，不能用。
                state_title = ""
                state_content = ""
                state_word_count = 0  # 官方章节字数，用于校验内容完整性
                state_json_str = self._extract_initial_state(html_text)
                if state_json_str:
                    state_json_str = state_json_str.replace("\\u002F", "/")
                    try:
                        state_data = json.loads(state_json_str)
                    except json.JSONDecodeError:
                        state_data = {}
                    reader_data = state_data.get("reader", {})
                    if isinstance(reader_data, dict):
                        chapter_data = reader_data.get("chapterData", {})
                        if isinstance(chapter_data, dict):
                            state_title = chapter_data.get("title", "") or chapter_data.get("chapterTitle", "")
                            state_content = chapter_data.get("content", "")
                            try:
                                state_word_count = int(chapter_data.get("chapterWordNumber", 0) or 0)
                            except (ValueError, TypeError):
                                state_word_count = 0
                    if not state_content:
                        state_content = self._find_pua_content(state_json_str)

                # ===== 主通道：BeautifulSoup 解析 .muye-reader-content =====
                soup = BeautifulSoup(html_text, "lxml")
                content_div = (
                    soup.select_one(".muye-reader-content")
                    or soup.select_one(".muye-reader-content-16")
                )

                if content_div:
                    # 递归提取段落文本
                    paragraphs = []
                    for child in content_div.descendants:
                        if child.name == "p":
                            raw_text = child.get_text()
                            if raw_text.strip():
                                paragraphs.append(raw_text.strip())
                        elif child.name == "img":
                            # 跳过图片（纯文本下载）
                            pass

                    if paragraphs:
                        content = "\n\n".join(paragraphs)
                        return {
                            "content": content,
                            "font_url": "",
                            "title": state_title,
                            "word_count": state_word_count,
                        }

                # ===== 备用通道：__INITIAL_STATE__ 正文 =====
                if state_content:
                    return {
                        "content": state_content,
                        "font_url": "",
                        "title": state_title,
                        "word_count": state_word_count,
                    }

                logger.warning(
                    f"[NovelDownloader] 章节内容为空: item_id={chapter_item_id}"
                )
                return None

            except httpx.HTTPStatusError as e:
                if e.response.status_code == 429:
                    backoff = min(
                        BACKOFF_BASE ** (attempt + 1) + random.uniform(0, 1),
                        BACKOFF_MAX,
                    )
                    logger.warning(
                        f"[NovelDownloader] HTTP 429 退避: {backoff:.1f}s "
                        f"(attempt {attempt + 1}/{MAX_RETRIES})"
                    )
                    await asyncio.sleep(backoff)
                    continue
                logger.error(
                    f"[NovelDownloader] 获取章节内容 HTTP 错误: "
                    f"{e.response.status_code} item_id={chapter_item_id}"
                )
                return None
            except httpx.RequestError as e:
                if attempt < MAX_RETRIES - 1:
                    backoff = min(BACKOFF_BASE ** attempt + random.uniform(0, 1), BACKOFF_MAX)
                    logger.warning(
                        f"[NovelDownloader] 网络错误，重试中: {e} "
                        f"(attempt {attempt + 1}/{MAX_RETRIES})"
                    )
                    await asyncio.sleep(backoff)
                    continue
                logger.error(
                    f"[NovelDownloader] 获取章节内容网络错误（已耗尽重试）: {e}"
                )
                return None
            except Exception as e:
                logger.error(
                    f"[NovelDownloader] 获取章节内容未知错误: {e} item_id={chapter_item_id}"
                )
                return None

        logger.error(
            f"[NovelDownloader] 主通道失败（重试耗尽）: item_id={chapter_item_id}，尝试备用通道..."
        )

        # 备用通道：第三方 API 缓存代理
        try:
            async with httpx.AsyncClient(timeout=15.0) as backup_client:
                backup_resp = await backup_client.get(
                    BACKUP_CHAPTER_URL, params={"id": chapter_item_id}
                )
                if backup_resp.status_code == 200:
                    backup_data = backup_resp.json()
                    backup_content = ""
                    if isinstance(backup_data, dict):
                        backup_content = backup_data.get("content", "") or backup_data.get("data", "")
                    if backup_content:
                        logger.info(
                            f"[NovelDownloader] 备用通道成功: item_id={chapter_item_id}"
                        )
                        return {"content": backup_content, "font_url": "", "title": ""}
        except Exception as backup_err:
            logger.warning(f"[NovelDownloader] 备用通道也失败: {backup_err}")

        return None

    # ─── Playwright 浏览器通道 ───
    _browser_instance = None  # 类级别单例浏览器

    @staticmethod
    def _extract_initial_state(html: str) -> Optional[str]:
        """
        从 HTML 中提取 __INITIAL_STATE__ 的 JSON 字符串。

        使用括号匹配法确定 JSON 边界（因为 JSON 后可能有额外数据）。

        Args:
            html: 页面 HTML 内容

        Returns:
            JSON 字符串，未找到返回 None
        """
        marker = "__INITIAL_STATE__="
        idx = html.find(marker)
        if idx == -1:
            return None

        # 定位 JSON 起始 '{'
        start = html.find("{", idx + len(marker))
        if start == -1:
            return None

        # 括号匹配：计数 { 和 } 直到深度归零
        depth = 0
        in_string = False
        escape_next = False
        for i in range(start, len(html)):
            ch = html[i]
            if escape_next:
                escape_next = False
                continue
            if ch == "\\":
                if in_string:
                    escape_next = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return html[start:i + 1]

        return None

    @staticmethod
    def _find_pua_content(json_str: str) -> str:
        """
        在 JSON 字符串中搜索包含 PUA 字符 (U+E000-U+F8FF) 的 content 字段值。

        Args:
            json_str: 原始 JSON 字符串

        Returns:
            找到的 content 值，未找到返回空字符串
        """
        # 匹配 "content":"..." 模式（处理转义引号）
        pattern = r'"content"\s*:\s*"((?:[^"\\]|\\.)*)"'
        for match in re.finditer(pattern, json_str):
            value = match.group(1)
            # 检查是否包含 PUA 字符（U+E000-U+F8FF）
            if any("\ue000" <= ch <= "\uf8ff" for ch in value):
                # 反转义 JSON 字符串中的转义序列
                try:
                    return json.loads(f'"{value}"')
                except (json.JSONDecodeError, ValueError):
                    return value
        return ""

    async def _decrypt_chapter(self, content: str, font_url: str) -> str:
        """
        解码 PUA 混淆文本（静态映射表方式）。

        使用预置的 PUA_CHARSET 映射表直接解码，无需下载字体文件。
        比 GlyphHashEngine 字体哈希方案更稳定、更快速。

        Args:
            content: 包含 PUA 字符的原始章节内容
            font_url: WOFF2 字体文件 URL（保留参数兼容性，不再使用）

        Returns:
            解码后的纯文本内容
        """
        if not content:
            return ""

        decoded = decode_pua_text(content)
        try:
            from app.services.font_sync_reconciler import reconcile_text_encoding_artifacts
            return reconcile_text_encoding_artifacts(decoded)
        except Exception as _reconcile_e:
            logger.debug(f"[NovelDownloader] reconcile_text_encoding_artifacts 忽略: {_reconcile_e}")
            return decoded

    # ─── 内部方法：下载逻辑 ─────────────────────────────────────────────────────

    async def _download_single_chapter(
        self,
        novel_id: str,
        item_id: str,
        chapter_number: int,
        chapter_title: str,
        pending_batch: list,
        client: Optional[httpx.AsyncClient] = None,
    ) -> bool:
        """
        下载并处理单个章节（含内容完整性校验）。

        流程: 获取内容 → 解密 → 校验完整度（对照官方字数）→ 不完整则重试 → 加入待写入批次

        完整性保证：番茄 chapterData.chapterWordNumber 给出官方章节字数，
        解码后有效字符数若低于 官方字数 × COMPLETENESS_THRESHOLD，判定为被截断，
        触发额外重试（应对速率限制返回降级页只给首段的情况）。

        Args:
            novel_id: 本地 DB 中的小说 ID
            item_id: 番茄小说章节 item_id
            chapter_number: 章节序号
            chapter_title: 章节标题
            pending_batch: 待批量写入的章节列表（会被原地修改）
            client: 可选的长连接 httpx.AsyncClient 实例（保持 Keep-Alive）

        Returns:
            True 表示成功，False 表示失败
        """
        best_content = ""
        best_title = chapter_title
        expected_words = 0

        # ===== V27.0 优先从宿主机离线库（Fanqie Downloader 缓存）秒级直读原生完整正文 =====
        try:
            from app.services.fanqie_app_client import fanqie_app_client
            offline_raw = fanqie_app_client.get_offline_chapter_content(novel_id, item_id)
            if not offline_raw:
                novel_rec = await self._novel_db.get_novel(novel_id)
                s_id = novel_rec.get("source_book_id") if novel_rec else None
                if s_id and s_id != novel_id:
                    offline_raw = fanqie_app_client.get_offline_chapter_content(s_id, item_id)
            if offline_raw:
                paras = fanqie_app_client.parse_chapter_paragraphs(offline_raw)
                if paras:
                    clean_text = "\n\n".join(p["text"] for p in paras)
                    pending_batch.append({
                        "novel_id": novel_id,
                        "chapter_number": chapter_number,
                        "title": chapter_title,
                        "content": clean_text,
                        "word_count": len(clean_text),
                        "status": "completed",
                        "font_url": None,
                    })
                    return True
        except Exception as e:
            logger.debug(f"[NovelDownloader] 离线库直读跳过: {e}")

        total_attempts = 1 + COMPLETENESS_RETRIES
        for attempt in range(total_attempts):
            try:
                # ===== 自适应退避：Cookie 健康度降级时主动放慢，做合格访客 =====
                health = self._cookie_mgr.get_health()
                if health["recommended_delay"] > 0:
                    if health["level"] == "blocked":
                        logger.warning(
                            f"[NovelDownloader] Cookie 疑似失效（连续失败 "
                            f"{health['consecutive_failures']} 次），建议重新登录；"
                            f"本次退避 {health['recommended_delay']}s"
                        )
                    await asyncio.sleep(health["recommended_delay"])

                # 获取章节内容
                chapter_data = await self._fetch_chapter_content(item_id, client=client)
                if not chapter_data:
                    # 网络/风控失败 → 记入 Cookie 健康度
                    self._cookie_mgr.record_failure()
                    logger.warning(
                        f"[NovelDownloader] 章节获取失败: "
                        f"#{chapter_number} {chapter_title}"
                    )
                    if attempt < total_attempts - 1:
                        await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
                        continue
                    return False

                raw_content = chapter_data.get("content", "")
                font_url = chapter_data.get("font_url", "")
                expected_words = chapter_data.get("word_count", 0) or 0

                # 使用 API 返回的标题（如果有）
                if chapter_data.get("title"):
                    chapter_title = chapter_data["title"]

                # 解密 PUA 字符
                decrypted_content = await self._decrypt_chapter(raw_content, font_url)

                # 清理内容（去除多余空白）
                # ContentCleaner: 内容净化 + 反爬检测 + 噪声比评分
                cleaner = get_content_cleaner()
                clean_result = cleaner.clean(decrypted_content)
                decrypted_content = clean_result.text

                if clean_result.has_blocked_keywords or clean_result.is_placeholder:
                    self._cookie_mgr.record_failure()
                    logger.warning(
                        f"[NovelDownloader] 章节命中反爬/占位符: "
                        f"#{chapter_number} {chapter_title} {clean_result.warnings}"
                    )
                    if attempt < total_attempts - 1:
                        await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
                        continue
                    return False

                if clean_result.is_corrupted:
                    logger.warning(
                        f"[NovelDownloader] 章节内容破损: "
                        f"#{chapter_number} {chapter_title} "
                        f"噪声比={clean_result.noise_ratio:.1%} "
                        f"中文占比={clean_result.chinese_ratio:.1%}"
                    )
                    if attempt < total_attempts - 1:
                        await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY) * 2)
                        continue
                    return False

                decrypted_content = self._clean_content(decrypted_content)

                if not decrypted_content.strip():
                    # 拿到响应但内容为空，多为风控降级页 → 记入 Cookie 健康度
                    self._cookie_mgr.record_failure()
                    logger.warning(
                        f"[NovelDownloader] 章节内容为空（解密后）: "
                        f"#{chapter_number} {chapter_title}"
                    )
                    if attempt < total_attempts - 1:
                        await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
                        continue
                    return False

                # 记录目前拿到的最佳内容
                if len(decrypted_content) > len(best_content):
                    best_content = decrypted_content
                    best_title = chapter_title

                # ===== 完整性校验：对照官方字数，无官方字数时用绝对字数下限兜底 =====
                # V10.3: 自适应字数门槛
                effective_chars = sum(1 for ch in decrypted_content if not ch.isspace())
                min_chars = _get_min_chars_for_title(chapter_title)
                if expected_words > 0:
                    completeness = effective_chars / expected_words
                    is_complete = completeness >= COMPLETENESS_THRESHOLD
                    detail = f"有效{effective_chars}字/官方{expected_words}字 ({completeness:.0%})"
                else:
                    # 锁定/预览章节常返回 word_count=0，比例校验失效，改用绝对字数下限
                    completeness = effective_chars / min_chars
                    is_complete = effective_chars >= min_chars
                    detail = f"有效{effective_chars}字 (无官方字数，下限{min_chars}字)"

                if not is_complete:
                    # 完整度不足多为「权限/章节锁定」，不属于 Cookie 健康问题，
                    # 故此处【不】记入 Cookie 失败，避免误触发重新登录告警。
                    logger.warning(
                        f"[NovelDownloader] 章节内容疑似截断: "
                        f"#{chapter_number} {chapter_title} {detail}，"
                        f"重试 {attempt + 1}/{total_attempts}"
                    )
                    if attempt < total_attempts - 1:
                        await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY) * 2)
                        continue
                    # 重试耗尽仍不完整：判为失败，绝不把残章当完整章节入库。
                    # 断点续传会在下次下载时自动重试该章。
                    logger.error(
                        f"[NovelDownloader] 章节重试后仍不完整，跳过不入库: "
                        f"#{chapter_number} {chapter_title} {detail}，"
                        f"可能为反爬截断或无阅读权限"
                    )
                    return False

                # 内容完整 → 记入 Cookie 健康度（恢复）
                self._cookie_mgr.record_success()
                best_content = decrypted_content
                best_title = chapter_title
                break

            except Exception as e:
                # 异常多为网络层问题 → 记入 Cookie 健康度
                self._cookie_mgr.record_failure()
                logger.error(
                    f"[NovelDownloader] 章节处理异常: "
                    f"#{chapter_number} {chapter_title}: {e}"
                )
                if attempt < total_attempts - 1:
                    await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
                    continue
                return False

        if not best_content.strip():
            return False

        # 加入待写入批次
        pending_batch.append({
            "chapter_number": chapter_number,
            "title": best_title,
            "content": best_content,
        })

        logger.debug(
            f"[NovelDownloader] 章节下载成功: "
            f"#{chapter_number} {best_title} ({len(best_content)} 字)"
        )
        return True

    async def _flush_batch(self, novel_id: str, batch: list) -> None:
        """
        将批次章节写入数据库。

        Args:
            novel_id: 小说 ID
            batch: 章节数据列表
        """
        if not batch:
            return
        try:
            await self._novel_db.add_chapters_batch(novel_id, batch)
            logger.debug(
                f"[NovelDownloader] 批量写入 {len(batch)} 章到 DB (novel_id={novel_id})"
            )
        except Exception as e:
            logger.error(f"[NovelDownloader] 批量写入 DB 失败: {e}")
            # 回退：逐章写入
            for ch in batch:
                try:
                    await self._novel_db.add_chapter(
                        novel_id=novel_id,
                        chapter_number=ch["chapter_number"],
                        title=ch["title"],
                        content=ch["content"],
                    )
                except Exception as inner_e:
                    logger.error(
                        f"[NovelDownloader] 单章写入也失败: "
                        f"#{ch['chapter_number']}: {inner_e}"
                    )

    async def _ensure_novel_record(
        self, book_id: str, book_info: dict, total_chapters: int
    ) -> str:
        """
        确保数据库中存在该小说的记录，返回 novel_id。

        如果已存在（通过 source_book_id 查找），则更新信息并返回；
        否则创建新记录。

        Args:
            book_id: 番茄小说 book_id
            book_info: 书籍元数据
            total_chapters: 总章节数

        Returns:
            本地 DB 中的 novel_id
        """
        # 查找已有记录
        existing_novels = await self._novel_db.list_novels()
        for novel in existing_novels:
            if novel.get("source_book_id") == book_id:
                novel_id = novel["id"]
                title = book_info.get("title", "") or novel.get("title", "")
                author = book_info.get("author", "") or novel.get("author", "")
                description = book_info.get("description", "") or novel.get("description", "")
                cover_url = book_info.get("cover_url", "") or novel.get("cover_url", "")
                try:
                    conn = await self._novel_db._get_connection()
                    try:
                        await conn.execute(
                            "UPDATE novels SET total_chapters = ?, title = ?, author = ?, description = ?, cover_url = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                            (total_chapters, title, author, description, cover_url, novel_id),
                        )
                        await conn.commit()
                    finally:
                        await conn.close()
                except Exception as exc:
                    logger.debug("[NovelDownloader] Suppressed: %s", exc)
                logger.debug(
                    f"[NovelDownloader] 找到已有记录: novel_id={novel_id}, 标题={title}"
                )
                return novel_id

        # 创建新记录
        novel_id = await self._novel_db.add_novel({
            "title": book_info.get("title", ""),
            "author": book_info.get("author", ""),
            "description": book_info.get("description", ""),
            "cover_url": book_info.get("cover_url", ""),
            "status": "downloading",
            "total_chapters": total_chapters,
            "source_platform": "fanqie",
            "source_book_id": book_id,
        })
        logger.info(
            f"[NovelDownloader] 创建新小说记录: novel_id={novel_id}, "
            f"title=《{book_info.get('title', '')}》"
        )
        return novel_id

    # ─── 内部方法：工具函数 ─────────────────────────────────────────────────────

    def _update_progress(self, book_id: str, updates: dict) -> None:
        """
        更新进度字典（合并更新）。

        Args:
            book_id: 书籍 ID
            updates: 要合并的进度字段
        """
        if book_id not in self._progress:
            self._progress[book_id] = {
                "status": "idle",
                "current_chapter": 0,
                "total_chapters": 0,
                "percent": 0.0,
                "message": "",
                "started_at": None,
            }
        self._progress[book_id].update(updates)
        # V26.5: 心跳时间戳——供「陈旧锁自愈」判定（任务被杀后进度/锁残留的场景）
        self._progress[book_id]["updated_at"] = time.time()
        # 下载中心：进度同步落后端任务表（历史真源，桌面壳/Edge 同一份；
        # 后端重启后遗留进行中会被对账标 interrupted，不再是前端僵尸行）。
        # idle 是「无任务」哨兵不落表；逐章回调节流 2s，终态/状态变化不节流。
        _status = str(self._progress[book_id].get("status") or "")
        if _status and _status != "idle":
            try:
                from app.services.download_task_store import record_task

                _p = self._progress[book_id]
                record_task(
                    kind="novel",
                    ref_id=book_id,
                    title=str(_p.get("book_name") or _p.get("title") or ""),
                    platform=str(_p.get("platform") or ""),
                    status=_status,
                    percent=float(_p.get("percent") or 0),
                    current=int(_p.get("current_chapter") or 0),
                    total=int(_p.get("total_chapters") or 0),
                    message=str(_p.get("message") or ""),
                    dest_path=str(_p.get("dest_path") or ""),
                    throttle_seconds=2.0,
                )
            except Exception as exc:
                logger.debug("[NovelDownloader] 下载任务落表跳过: %s", exc)

    @staticmethod
    def _parse_ld_json(html: str) -> Optional[dict]:
        """
        从 HTML 中解析 ld+json 结构化数据，提取书籍信息。

        Args:
            html: 页面 HTML 内容

        Returns:
            {"title": str, "author": str, "description": str, "cover_url": str}
            解析失败返回 None
        """
        try:
            # 查找所有 ld+json script 标签
            pattern = r'<script\s+type="application/ld\+json"[^>]*>(.*?)</script>'
            matches = re.findall(pattern, html, re.DOTALL | re.IGNORECASE)

            for match in matches:
                try:
                    ld_data = json.loads(match.strip())
                except json.JSONDecodeError:
                    continue

                # 处理 @graph 数组格式
                items = []
                if isinstance(ld_data, list):
                    items = ld_data
                elif isinstance(ld_data, dict):
                    if "@graph" in ld_data:
                        items = ld_data["@graph"]
                    else:
                        items = [ld_data]

                for item in items:
                    if not isinstance(item, dict):
                        continue
                    item_type = item.get("@type", "")
                    # 匹配 Book 或 CreativeWork 类型
                    if item_type in ("Book", "CreativeWork", "Novel"):
                        title = item.get("name", "")
                        author_data = item.get("author", {})
                        if isinstance(author_data, dict):
                            author = author_data.get("name", "")
                        elif isinstance(author_data, str):
                            author = author_data
                        else:
                            author = ""
                        description = item.get("description", "")
                        cover_url = item.get("image", "")
                        if isinstance(cover_url, list):
                            cover_url = cover_url[0] if cover_url else ""

                        if title:
                            return {
                                "title": title,
                                "author": author,
                                "description": description,
                                "cover_url": cover_url,
                            }

            return None

        except Exception as e:
            logger.debug(f"[NovelDownloader] ld+json 解析异常: {e}")
            return None

    @staticmethod
    def _extract_author_from_js_state(html: str) -> str:
        """V9.3: 从页面内联 JS 状态中提取作者名。"""
        m = re.search(r'"originalAuthors"\s*:\s*"([^"]*)"', html)
        if m:
            try:
                import json
                authors_data = json.loads(m.group(1))
                if isinstance(authors_data, list) and len(authors_data) > 0:
                    author = authors_data[0].get("AuthorName", "")
                    if author:
                        return author
            except Exception as exc:
                logger.debug("[NovelDownloader] Suppressed: %s", exc)
        m = re.search(r'"authorName"\s*:\s*"([^"]+)"', html)
        if m:
            return m.group(1)
        return ""

    @staticmethod
    def _extract_title_from_js_state(html: str) -> str:
        """V9.3: 从页面内联 JS 状态中提取书名。"""
        m = re.search(r'<meta\s+property="og:title"\s+content="([^"]+)"', html)
        if m:
            return m.group(1)
        m = re.search(r'<meta\s+property="og:novel:book_name"\s+content="([^"]+)"', html)
        if m:
            return m.group(1)
        m = re.search(r'"bookName"\s*:\s*"([^"]+)"', html)
        if m:
            return m.group(1)
        return ""

    @staticmethod
    def _clean_content(text: str) -> str:
        """
        清理章节文本内容。

        - 将 HTML 段落标签转换为换行
        - 去除多余空白行
        - 去除首尾空白

        Args:
            text: 原始文本

        Returns:
            清理后的文本
        """
        if not text:
            return ""

        # 替换 HTML 段落标签为换行
        text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
        text = re.sub(r"</p>", "\n", text, flags=re.IGNORECASE)
        text = re.sub(r"<p[^>]*>", "", text, flags=re.IGNORECASE)

        # 去除其他可能的 HTML 标签
        text = re.sub(r"<[^>]+>", "", text)

        # 处理 HTML 实体
        text = text.replace("&nbsp;", " ")
        text = text.replace("&lt;", "<")
        text = text.replace("&gt;", ">")
        text = text.replace("&amp;", "&")
        text = text.replace("&quot;", '"')

        # 合并多余空行（保留最多一个空行）
        text = re.sub(r"\n{3,}", "\n\n", text)

        # 去除每行首尾空白
        lines = [line.strip() for line in text.split("\n")]
        text = "\n".join(lines)

        return text.strip()

    async def _export_novel_txt(self, novel_id: str, title: str) -> str:
        """
        将小说全文导出为 .txt 文件，格式对齐参考样本：
            小说名：xxx
            作者：xxx
            内容简介：xxx

            第1章 xxx
              正文段落（每行两个全角空格缩进）
              ...

        Args:
            novel_id: 本地 DB 中的小说 ID
            title: 小说标题（用于文件名）

        Returns:
            导出文件的绝对路径
        """
        # 清理文件名中的非法字符
        safe_title = safe_book_dirname(title) if (title or "").strip() else f"novel_{novel_id}"
        # 一本书一个文件夹：novels/<书名>/<书名>.txt
        export_dir = book_export_dir(title)

        file_path = os.path.join(export_dir, f"{safe_title}.txt")

        # 获取小说元信息（作者、简介）
        novel_info = await self._novel_db.get_novel(novel_id)
        author = novel_info.get("author", "") if novel_info else ""
        description = novel_info.get("description", "") if novel_info else ""

        # 简介缺失自愈：三级兜底（本地 crawler.db 匹配 -> 在线番茄 API 补齐 -> 暂无简介）
        if not description or not description.strip() or description.strip() == "暂无简介":
            source_book_id = novel_info.get("source_book_id", "") if novel_info else ""
            clean_source_id = source_book_id.replace("fanqie_", "").strip() if source_book_id else ""

            # 1. 本地 crawler.db 极速反查
            try:
                from app.core.paths import CRAWLER_DB_PATH
                import aiosqlite
                async with aiosqlite.connect(str(CRAWLER_DB_PATH), timeout=5.0) as c_db:
                    c_db.row_factory = aiosqlite.Row
                    cur = await c_db.execute(
                        "SELECT author, description FROM ranking_books WHERE book_id = ? OR book_id = ? OR name = ? ORDER BY id DESC LIMIT 1",
                        (source_book_id, f"fanqie_{clean_source_id}", title)
                    )
                    row = await cur.fetchone()
                    if row and row["description"]:
                        description = row["description"]
                        if not author and row["author"]:
                            author = row["author"]
            except Exception as db_e:
                logger.warning(f"[NovelDownloader] crawler.db 简介自愈反查异常: {db_e}")

            # 2. 若本地无记录且有有效源 ID，在线番茄 API 补全
            if (not description or description.strip() == "暂无简介") and clean_source_id:
                try:
                    fetched_info = await self._fetch_book_info(clean_source_id)
                    if fetched_info and fetched_info.get("description"):
                        description = fetched_info["description"]
                        if not author and fetched_info.get("author"):
                            author = fetched_info["author"]
                except Exception as e:
                    logger.warning(f"[NovelDownloader] 在线补全简介失败: {e}")

            # 3. 若成功自愈出简介，持久化回写 novels 表
            if description and description.strip() != "暂无简介":
                try:
                    conn = await self._novel_db._get_connection()
                    try:
                        await conn.execute(
                            "UPDATE novels SET description = ?, author = COALESCE(NULLIF(author, ''), ?), updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                            (description, author, novel_id),
                        )
                        await conn.commit()
                    finally:
                        await conn.close()
                    logger.info(f"[NovelDownloader] 导出自愈补齐小说简介成功并持久化: novel_id={novel_id}, 简介字数={len(description)}")
                except Exception as save_e:
                    logger.warning(f"[NovelDownloader] 自愈简介持久化失败(忽略并继续): {save_e}")

        # 获取有序章节（标题 + 正文）
        chapters = await self._novel_db.get_chapters_ordered(novel_id)
        if not chapters:
            logger.warning(f"[NovelDownloader] 无内容可导出: novel_id={novel_id}")
            return ""

        indent = "\u3000\u3000"  # 两个全角空格，中文网文标准段首缩进
        lines: list[str] = []

        # 头部：中文标签
        try:
            from app.services.font_sync_reconciler import reconcile_text_encoding_artifacts
        except Exception as fe:
            logger.debug(f"[NovelDownloader] 导入对账函数跳过: {fe}")
            reconcile_text_encoding_artifacts = lambda x: x

        clean_title = reconcile_text_encoding_artifacts(title)
        clean_author = reconcile_text_encoding_artifacts(author if author else '未知')
        lines.append(f"小说名：{clean_title}")
        lines.append(f"作者：{clean_author}")
        if description and description.strip():
            clean_desc = reconcile_text_encoding_artifacts(description.strip())
            if "\n" in clean_desc:
                lines.append("内容简介：")
                for d_line in clean_desc.splitlines():
                    d_text = d_line.strip()
                    if d_text:
                        lines.append(f"{indent}{d_text}")
            else:
                lines.append(f"内容简介：{clean_desc}")
        else:
            lines.append("内容简介：暂无简介")
        lines.append("")  # 头部与正文之间空一行

        # 逐章导出
        cleaner = get_content_cleaner()
        for ch in chapters:
            ch_title = (ch.get("title") or "").strip()
            # 清理标题中遗留的同章分页后缀（如（1/2）），恢复规范章节标题
            ch_title = re.sub(r"[（(]\d+/\d+[）)]\s*$", "", ch_title).strip()
            ch_title = reconcile_text_encoding_artifacts(ch_title)
            if ch_title:
                lines.append(ch_title)
            raw_content = ch.get("content") or ""
            # 终末防线清洗：剔除遗留的面包屑、导航翻页、推荐书单和孤立序号行
            clean_res = cleaner.clean(raw_content)
            # 只要清洗出的文本有效，绝对优先采用清洗后的纯正文，杜绝把过滤掉的30%+垃圾广告重新倒灌
            content = clean_res.text if (clean_res.text and len(clean_res.text) >= 100) else raw_content
            content = reconcile_text_encoding_artifacts(content)
            # 每行加全角缩进；跳过完全空白的多余空行
            for raw_line in content.split("\n"):
                text = raw_line.strip()
                if text:
                    lines.append(f"{indent}{text}")
            lines.append("")  # 章节之间空一行

        with open(file_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines).rstrip() + "\n")

        logger.info(f"[NovelDownloader] TXT 导出成功: {file_path}")
        return file_path

    async def _random_delay(self) -> None:
        """随机延迟，模拟人类阅读速度，避免触发速率限制。"""
        delay = random.uniform(MIN_DELAY, MAX_DELAY)
        await asyncio.sleep(delay)

    async def _download_chapter_pipeline(
        self,
        novel_id: str,
        item_id: str,
        chapter_number: int,
        chapter_title: str,
        pending_batch: list,
        client: Optional[httpx.AsyncClient] = None,
    ) -> bool:
        """
        章节下载管线（本地Cookie解密通道）

        本地通道失败时直接返回 False，不再尝试第三方越墙。
        """
        # 通道 1：本地 Cookie + 字形哈希解密（全免费）
        local_ok = await self._download_single_chapter(
            novel_id, item_id, chapter_number, chapter_title, pending_batch, client=client
        )
        if local_ok:
            return True

        # 本地通道失败，直接返回 False
        return False

    # ─── 书源下载通道（绕过付费墙） ──────────────────────────────────────────────

# ─── 模块级单例 ──────────────────────────────────────────────────────────────────

novel_downloader = NovelDownloader()


# ─── Legado 风格书源通用解析器 ──────────────────────────────────────────────────

class BookSourceParser:
    """
    通用书源解析器（Legado 风格）。
    自适应 HTML 网页（CSS 选择器）与 JSON API，执行请求时自动替换 {{api_key}} 占位符。
    """

    def __init__(self, config: Dict[str, Any], api_key: str = ""):
        self.config = config
        self.api_key = api_key
        self.base_url = config.get("bookSourceUrl") or config.get("url") or ""

    def _replace_placeholders(self, text: str, **kwargs) -> str:
        """全局占位符替换，包括动态搜索词 {{key}} 以及用户的 API KEY {{api_key}}"""
        if not text:
            return ""
        # 剥离 Legado <js>...</js> 代码块（本引擎不执行 JS，仅保留纯文本 URL 部分）
        import re
        text = re.sub(r'<js>[\s\S]*?</js>', '', text)
        # 替换 {{source.bookSourceUrl}} / {{source.xxx}} 占位符
        text = text.replace("{{source.bookSourceUrl}}", self.base_url)
        # 替换 {{source.xxx}} 形式的其他占位符（取 config 对应字段）
        def _source_repl(m):
            key = m.group(1)
            return str(self.config.get(key, ""))
        text = re.sub(r'\{\{source\.(\w+)\}\}', _source_repl, text)
        # 替换 {{api_key}}
        text = text.replace("{{api_key}}", self.api_key or "")
        # 处理 {{(page-1)*N}} 等算术表达式（容忍内部空格）
        page = kwargs.pop("page", 1)
        text = re.sub(r'\{\{\s*\(page\s*-\s*\d+\s*\)\s*\*\s*\d+\s*\}\}', str((page - 1) * 10), text)
        # 替换其余 {{key}} 等命名占位符
        for k, v in kwargs.items():
            encoded_val = urllib.parse.quote(str(v))
            text = text.replace(f"{{{{{k}}}}}", encoded_val)
        # 清理多余空白和换行
        text = text.strip()
        return text

    async def _request(self, url: str) -> str:
        """根据书源配置组装并发送 HTTP 请求"""
        custom_headers = self.config.get("headers") or {}
        if isinstance(custom_headers, str):
            try:
                custom_headers = json.loads(self._replace_placeholders(custom_headers))
            except (json.JSONDecodeError, ValueError):
                custom_headers = {}
        elif isinstance(custom_headers, dict):
            custom_headers = {
                k: self._replace_placeholders(str(v)) for k, v in custom_headers.items()
            }
        else:
            custom_headers = {}

        if "User-Agent" not in custom_headers:
            custom_headers["User-Agent"] = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )

        charset = self.config.get("charset", "utf-8")
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(url, headers=custom_headers)
            response.raise_for_status()
            response.encoding = charset
            return response.text

    def _extract_by_rule(self, raw_data: Any, rule_config: Any) -> List[Any]:
        """
        V21.0: 委派给 LegadoRuleParser 执行全格式规则解析。
        支持 XPath / CSS / JSONPath / JS / 正则替换 / 多规则(&&/||)。
        增强支持 <js>...</js> + JSONPath 后缀、纯字段名、模板 URL。
        """
        if not raw_data or not rule_config:
            return []

        # 如果 raw_data 是 dict/list，转为 JSON 字符串
        if isinstance(raw_data, (dict, list)):
            raw_data = json.dumps(raw_data, ensure_ascii=False)

        from app.services.legado_parser import LegadoRuleParser

        rule_str = str(rule_config).strip()

        # ── 处理 <js>...</js> + 后缀模式（如 <js>...</js>$[*]） ──
        js_block_match = re.search(r'^<js>([\s\S]+?)</js>(.*)$', rule_str)
        if js_block_match:
            js_code = js_block_match.group(1).strip()
            suffix_rule = js_block_match.group(2).strip()
            js_result = self._execute_js_with_stubs(js_code, raw_data)
            if not js_result:
                return []
            if suffix_rule:
                # 对 JS 结果继续应用后缀规则
                suffix_parser = LegadoRuleParser(
                    js_result,
                    is_json=js_result.strip().startswith(("{", "["))
                )
                # 对于列表型 JSONPath 规则（$.xxx 或 $[xxx]），使用 parse_list 返回原始对象
                if suffix_rule.startswith("$.") or suffix_rule.startswith("$["):
                    return suffix_parser.parse_list(suffix_rule)
                result = suffix_parser.parse_rule(suffix_rule)
                if isinstance(result, list):
                    return result
                return [result] if result else []
            # 无后缀，直接解析 JS 返回的 JSON
            try:
                data = json.loads(js_result)
                if isinstance(data, list):
                    return data
                return [data]
            except (json.JSONDecodeError, TypeError):
                return [js_result] if js_result else []

        # ── 通用规则解析 ──
        stripped = raw_data.strip() if isinstance(raw_data, str) else ""
        is_json = stripped.startswith(("{", "["))
        parser = LegadoRuleParser(raw_data, is_json=is_json)

        # ── 处理 JSONPath/CSS + 换行 + @js: 模式（如 $.data.list[*]\n@js:...） ──
        newline_js_match = re.search(
            r'^(.+?)\n(?:@js:|<js>)([\s\S]+?)(?:</js>)?$', rule_str
        )
        if newline_js_match:
            pre_js_rule = newline_js_match.group(1).strip()
            js_code = newline_js_match.group(2).strip()

            # 先应用 pre-JS 规则（JSONPath / CSS / XPath）
            if pre_js_rule.startswith("$.") or pre_js_rule.startswith("$["):
                pre_result = parser.parse_list(pre_js_rule)
            else:
                r = parser.parse_rule(pre_js_rule)
                pre_result = r if isinstance(r, list) else ([r] if r else [])

            # 检查 JS 代码是否仅返回 result（常见模式：设置 book.type 等，最终 result）
            js_lines = [
                l.strip()
                for l in js_code.split("\n")
                if l.strip() and not l.strip().startswith("//")
            ]
            if js_lines and js_lines[-1] in ("result", "return result;"):
                # JS 仅做副作用（如设置 book.type），直接返回 pre-JS 结果
                return pre_result

            # JS 有实际转换逻辑 → 执行 JS（注入 pre_result 作为 result）
            js_input = (
                json.dumps(pre_result, ensure_ascii=False)
                if pre_result
                else raw_data
            )
            js_result = self._execute_js_with_stubs(js_code, js_input)
            if js_result:
                try:
                    data = json.loads(js_result)
                    if isinstance(data, list):
                        return data
                    return [data]
                except (json.JSONDecodeError, TypeError):
                    return [js_result]
            return pre_result

        # JSONPath 规则使用 parse_list 返回原始对象（保留 dict 结构）
        if rule_str.startswith("$.") or rule_str.startswith("$["):
            return parser.parse_list(rule_str)

        result = parser.parse_rule(rule_str)
        if isinstance(result, list):
            return result
        return [result] if result else []

    def _execute_js_with_stubs(self, js_code: str, raw_data: str) -> str:
        """执行 JS 代码，注入 Legado 桩对象（java/book/source 等）"""
        from app.services.legado_parser import _get_quickjs
        qjs = _get_quickjs()
        if qjs is None:
            logger.warning("[BookSourceParser] quickjs 未安装，尝试 Python 降级解析")
            return self._python_fallback_js(js_code, raw_data)
        try:
            ctx = qjs.Context()
            ctx.set("result", raw_data)
            ctx.set("baseUrl", "")

            # Legado java 对象桩
            ctx.eval("""
                var java = {
                    toast: function(msg) {},
                    put: function(key, val) {},
                    get: function(key) { return ""; },
                    getString: function(key) { return ""; },
                    timeFormat: function(ts) { return ""; },
                    timeFormatUTC: function(ts, fmt, tz) { return ""; },
                    log: function(msg) {},
                    isEmpty: function(s) { return !s || s.length === 0; },
                    startsWith: function(s, prefix) { return s && s.startsWith(prefix); },
                    encodeURI: function(s) { return s; },
                    androidJudge: function() { return true; },
                    getStrResponse: function(url, headers) { return ""; },
                    ajax: function(url) { return ""; },
                    replaceCover: function(s) { return s; },
                    getBaseUrl: function() { return ""; },
                    getUserQueryURL: function() { return ""; },
                    addUserQueryParameter: function(url, key, value) { return url; }
                };
            """)
            ctx.eval("""
                var book = { name: "", author: "", type: 0, bookUrl: "", tocUrl: "",
                             coverUrl: "", intro: "", kind: "", wordCount: "", lastChapter: "" };
                var source = { bookSourceUrl: "", bookSourceName: "",
                               getVariable: function() { return '{}'; },
                               putVariable: function(key, val) {} };
            """)
            ctx.set("key", "")
            ctx.set("title", "")

            result = ctx.eval(js_code)
            return str(result) if result is not None else ""
        except Exception as e:
            logger.warning(f"[BookSourceParser] JS 执行失败: {e}，尝试 Python 降级")
            return self._python_fallback_js(js_code, raw_data)

    def _python_fallback_js(self, js_code: str, raw_data: str) -> str:
        """
        Python 降级解析常见 Legado JS 模式：
        1. JSON.parse(result) → 遍历 search_tabs → 提取 book_data[0]
        2. JSON.parse(result) → 返回 res.data
        """
        try:
            data = json.loads(raw_data)
        except (json.JSONDecodeError, TypeError):
            return ""

        # 模式1: search_tabs 遍历 → book_data[0] 提取
        if "search_tabs" in js_code and "book_data" in js_code:
            books = []
            search_tabs = data.get("search_tabs", [])
            for tab in search_tabs:
                tab_data = tab.get("data")
                if tab_data is None:
                    continue
                if isinstance(tab_data, list):
                    for item in tab_data:
                        if isinstance(item, dict) and "book_data" in item:
                            bd = item.get("book_data", [])
                            if isinstance(bd, list) and len(bd) > 0:
                                books.append(bd[0])
                elif isinstance(tab_data, dict):
                    books.append(tab_data)
            return json.dumps(books, ensure_ascii=False) if books else ""

        # 模式2: res.data 直接返回
        if "res.data" in js_code or "result.data" in js_code:
            inner = data.get("data")
            if inner is not None:
                return json.dumps(inner, ensure_ascii=False)

        return ""

    def _extract_field(self, item: Any, rule: str) -> str:
        """从字典/JSON 中提取单个字段值"""
        if not rule:
            return ""

        rule = rule.strip()

        # 确保 item 是 dict
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except (json.JSONDecodeError, TypeError):
                return ""
        if not isinstance(item, dict):
            return ""

        # 纯字段名（如 book_name, author, title）
        if re.match(r'^[a-zA-Z_]\w*$', rule):
            val = item.get(rule, "")
            return str(val) if val is not None else ""

        # JSONPath（如 $.book_name, $.book_data[0].book_name）
        if rule.startswith("$."):
            try:
                from jsonpath_ng import parse as jp_parse
                expr = jp_parse(rule)
                matches = expr.find(item)
                if matches:
                    val = matches[0].value
                    return str(val) if val is not None else ""
            except Exception as exc:
                logger.debug("[NovelDownloader] Suppressed: %s", exc)
            return ""

        # @js: 前缀规则
        if rule.startswith("@js:"):
            js_code = rule[4:].strip()
            item_str = json.dumps(item, ensure_ascii=False)
            result = self._execute_js_with_stubs(js_code, item_str)
            return result

        # 其他规则（CSS/XPath/正则等）- 降级到通用解析器
        item_str = json.dumps(item, ensure_ascii=False)
        result = self._extract_by_rule(item_str, rule)
        return str(result[0]) if result else ""

    def _extract_template_url(self, item: Any, rule: str) -> str:
        """
        处理模板 URL 规则，如：
        {{source.bookSourceUrl}}&type=2&bookid={{$.book_id}}
        """
        if not rule:
            return ""

        rule = rule.strip()

        # 如果不是模板（没有 {{}}），降级到普通字段提取
        if "{{" not in rule and "}}" not in rule:
            return self._extract_field(item, rule)

        # 确保 item 是 dict
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except (json.JSONDecodeError, TypeError) as exc:
                logger.debug("[NovelDownloader] Suppressed: %s", exc)
        if not isinstance(item, dict):
            item = {}

        import urllib.parse
        url = rule

        # 替换 {{source.bookSourceUrl}} 等占位符
        url = url.replace("{{source.bookSourceUrl}}", self.base_url)
        url = re.sub(r'\{\{source\.(\w+)\}\}',
                     lambda m: str(self.config.get(m.group(1), "")), url)
        url = url.replace("{{api_key}}", self.api_key or "")

        # 替换 {{$.field}} JSONPath 占位符
        def _jsonpath_repl(m):
            jp_expr = m.group(1)
            try:
                from jsonpath_ng import parse as jp_parse
                expr = jp_parse(jp_expr)
                matches = expr.find(item)
                if matches:
                    val = matches[0].value
                    return urllib.parse.quote(str(val)) if val is not None else ""
            except Exception as exc:
                logger.debug("[NovelDownloader] Suppressed: %s", exc)
            return ""

        url = re.sub(r'\{\{(\$[^}]+)\}\}', _jsonpath_repl, url)

        # 剥离可能残留的 <js>...</js> 块
        url = re.sub(r'<js>[\s\S]*?</js>', '', url)
        url = url.strip()
        return url

    async def search_novel(self, keyword: str) -> List[Dict[str, Any]]:
        """执行小说搜索"""
        search_url_template = self.config.get("searchUrl", "")
        if not search_url_template:
            return []

        search_url = self._replace_placeholders(search_url_template, key=keyword)
        try:
            raw_html = await self._request(search_url)

            rule_search = self.config.get("ruleSearch", {})
            book_items = self._extract_by_rule(raw_html, rule_search.get("bookList"))

            books: List[Dict[str, Any]] = []
            for item in book_items:
                # 确保每个 item 是 dict
                if isinstance(item, str):
                    try:
                        item = json.loads(item)
                    except (json.JSONDecodeError, TypeError):
                        continue
                if not isinstance(item, dict):
                    continue

                # 提取书名
                name = self._extract_field(item, rule_search.get("name", ""))
                # 提取作者
                author = self._extract_field(item, rule_search.get("author", ""))
                # 提取书籍URL（支持模板 URL）
                book_url = self._extract_template_url(item, rule_search.get("bookUrl", ""))

                if name and book_url:
                    if not book_url.startswith("http"):
                        book_url = urllib.parse.urljoin(self.base_url, book_url)

                    books.append({
                        "source_name": self.config.get("bookSourceName") or self.config.get("name", ""),
                        "title": name,
                        "author": author or "未知",
                        "url": book_url,
                    })
            return books
        except Exception as e:
            logger.warning(
                f"[BookSourceParser] 书源 {self.config.get('bookSourceName', '')} "
                f"检索异常: {e}"
            )
            return []

    async def get_toc_url(self, book_url: str) -> str:
        """从书籍详情页获取目录页 URL"""
        rule_book_info = self.config.get("ruleBookInfo", {})
        toc_url_rule = rule_book_info.get("tocUrl", "")
        if not toc_url_rule:
            # 如果没有 tocUrl 规则，直接使用 book_url 作为目录 URL
            return book_url

        try:
            raw_html = await self._request(book_url)
            # 解析书籍信息
            stripped = raw_html.strip()
            is_json = stripped.startswith(("{", "["))
            if is_json:
                data = json.loads(raw_html)
                # ruleBookInfo.init 指定数据路径（如 $.data）
                init_rule = rule_book_info.get("init", "")
                if init_rule:
                    try:
                        from jsonpath_ng import parse as jp_parse
                        expr = jp_parse(init_rule)
                        matches = expr.find(data)
                        if matches:
                            data = matches[0].value
                    except Exception as exc:
                        logger.debug("[NovelDownloader] Suppressed: %s", exc)
                # 使用模板 URL 规则提取 tocUrl
                toc_url = self._extract_template_url(data, toc_url_rule)
                return toc_url
            return book_url
        except Exception as e:
            logger.warning(f"[BookSourceParser] 获取目录URL异常: {e}")
            return book_url

    async def get_chapter_list(self, toc_url: str) -> List[Dict[str, str]]:
        """获取章节列表"""
        rule_toc = self.config.get("ruleToc", {})
        chapter_list_rule = rule_toc.get("chapterList", "")
        chapter_name_rule = rule_toc.get("chapterName", "")
        chapter_url_rule = rule_toc.get("chapterUrl", "")

        if not chapter_list_rule:
            return []

        try:
            raw_html = await self._request(toc_url)
            chapters_raw = self._extract_by_rule(raw_html, chapter_list_rule)

            chapters: List[Dict[str, str]] = []
            for item in chapters_raw:
                if isinstance(item, str):
                    try:
                        item = json.loads(item)
                    except (json.JSONDecodeError, TypeError):
                        continue
                if not isinstance(item, dict):
                    continue

                name = self._extract_field(item, chapter_name_rule)
                url = self._extract_chapter_url(item, chapter_url_rule)

                if name and url:
                    if not url.startswith("http"):
                        url = urllib.parse.urljoin(self.base_url, url)
                    chapters.append({
                        "title": name,
                        "url": url,
                    })
            return chapters
        except Exception as e:
            logger.warning(f"[BookSourceParser] 获取章节列表异常: {e}")
            return []

    def _extract_chapter_url(self, item: dict, rule: str) -> str:
        """提取章节 URL，处理 JS 规则中的 url 变量赋值"""
        if not rule:
            return ""

        rule = rule.strip()

        # 如果不是 JS 规则，使用模板 URL 提取
        if not rule.startswith("<js>") and not rule.startswith("@js:"):
            return self._extract_template_url(item, rule)

        # JS 规则：尝试执行 JS 获取 url 变量
        import re
        js_block_match = re.search(r'^<js>([\s\S]+?)</js>$', rule)
        if js_block_match:
            js_code = js_block_match.group(1).strip()
        elif rule.startswith("@js:"):
            js_code = rule[4:].strip()
        else:
            return self._extract_template_url(item, rule)

        # 注入 item 数据并执行 JS
        from app.services.legado_parser import _get_quickjs
        qjs = _get_quickjs()
        if qjs is not None:
            try:
                ctx = qjs.Context()
                item_str = json.dumps(item, ensure_ascii=False)
                ctx.set("result", item_str)
                ctx.set("baseUrl", self.base_url)
                ctx.eval("""
                    var java = { toast: function(msg) {}, put: function(k,v) {}, get: function(k) { return ""; }, getString: function(k) { return ""; } };
                    var book = { name: "", author: "", type: 8, bookUrl: "", tocUrl: "" };
                    var source = { bookSourceUrl: "", getVariable: function() { return '{"tone":""}'; } };
                    var key = "";
                """)
                ctx.set("source_bookSourceUrl", self.base_url)
                # 替换 {{source.bookSourceUrl}} 和 {{$.item_id}} 等占位符
                processed_js = js_code.replace("{{source.bookSourceUrl}}", self.base_url)
                # 替换 {{$.field}} 占位符
                def _field_repl(m):
                    field = m.group(1)
                    return str(item.get(field, ""))
                processed_js = re.sub(r'\{\{\$\.(\w+)\}\}', _field_repl, processed_js)
                # 执行 JS
                ctx.eval(processed_js)
                # 获取 url 变量
                url_val = ctx.eval("typeof url !== 'undefined' ? url : ''")
                if url_val:
                    return str(url_val)
            except Exception as e:
                logger.debug(f"[BookSourceParser] JS 章节URL执行失败: {e}")

        # Python 降级：直接构建 URL
        # 从 JS 代码中提取 URL 模板
        url_template_match = re.search(r"url\s*=\s*'([^']+)'", js_code)
        if url_template_match:
            url_template = url_template_match.group(1)
            return self._extract_template_url(item, url_template)

        return ""

    async def get_chapter_content(self, chapter_url: str) -> str:
        """获取章节正文内容"""
        rule_content = self.config.get("ruleContent", {})
        content_rule = rule_content.get("content", "")

        if not content_rule:
            return ""

        try:
            raw_html = await self._request(chapter_url)

            # 处理 JS 内容规则
            import re
            js_block_match = re.search(r'^<js>([\s\S]+?)</js>$', content_rule.strip())
            if js_block_match:
                js_code = js_block_match.group(1).strip()
                # 尝试 JS 执行
                result = self._execute_js_with_stubs(js_code, raw_html)
                if result:
                    return result
                # Python 降级
                return self._python_fallback_content(js_code, raw_html)

            # 非 JS 规则
            items = self._extract_by_rule(raw_html, content_rule)
            return str(items[0]) if items else ""
        except Exception as e:
            logger.warning(f"[BookSourceParser] 获取章节内容异常: {e}")
            return ""

    def _python_fallback_content(self, js_code: str, raw_data: str) -> str:
        """Python 降级解析章节内容 JS"""
        try:
            data = json.loads(raw_data)
        except (json.JSONDecodeError, TypeError):
            return ""

        # 模式: res.data.content 或 res.data.audio1
        if "res.data.content" in js_code or "result.data.content" in js_code:
            inner = data.get("data", {})
            if isinstance(inner, dict):
                if data.get("type") == "audio":
                    return inner.get("audio1", "")
                else:
                    return inner.get("content", "")
        return ""

    async def download_novel(
        self,
        book_url: str,
        max_chapters: Optional[int] = None,
        progress_callback: Optional[Callable[[dict], None]] = None,
    ) -> dict:
        """
        使用书源规则下载整本小说。

        流程：
        1. 从 book_url 获取书籍信息 → 提取 tocUrl
        2. 从 tocUrl 获取章节列表
        3. 逐章下载正文内容
        """
        import asyncio
        import hashlib

        start_time = time.time()
        url_hash = hashlib.md5(book_url.encode()).hexdigest()[:12]
        book_id = f"bsrc_{url_hash}"

        stats = {
            "book_id": book_id,
            "title": "",
            "author": "",
            "total_chapters": 0,
            "downloaded": 0,
            "skipped": 0,
            "failed": 0,
            "status": "failed",
            "elapsed_seconds": 0.0,
        }

        try:
            # 1. 获取目录 URL
            if progress_callback:
                progress_callback({"status": "starting", "message": "正在获取书籍信息..."})

            toc_url = await self.get_toc_url(book_url)
            logger.info(f"[BookSourceParser] 目录URL: {toc_url}")

            # 2. 获取章节列表
            if progress_callback:
                progress_callback({"status": "fetching_toc", "message": "正在获取章节列表..."})

            chapters = await self.get_chapter_list(toc_url)
            total = len(chapters)
            if max_chapters:
                chapters = chapters[:max_chapters]
                total = min(total, max_chapters)

            stats["total_chapters"] = total
            logger.info(f"[BookSourceParser] 共 {total} 章")

            if not chapters:
                stats["status"] = "failed"
                stats["elapsed_seconds"] = time.time() - start_time
                return stats

            # 获取书名和作者
            rule_book_info = self.config.get("ruleBookInfo", {})
            try:
                raw_info = await self._request(book_url)
                data = json.loads(raw_info)
                init_rule = rule_book_info.get("init", "")
                if init_rule:
                    from jsonpath_ng import parse as jp_parse
                    matches = jp_parse(init_rule).find(data)
                    if matches:
                        data = matches[0].value
                stats["title"] = self._extract_field(data, rule_book_info.get("name", ""))
                stats["author"] = self._extract_field(data, rule_book_info.get("author", ""))
            except Exception as exc:
                logger.debug("[NovelDownloader] Suppressed: %s", exc)

            if not stats["title"]:
                stats["title"] = f"未知小说_{book_id}"

            # 3. 逐章下载
            downloaded_chapters = []
            for i, ch in enumerate(chapters):
                if progress_callback:
                    progress_callback({
                        "status": "downloading",
                        "current_chapter": i + 1,
                        "total_chapters": total,
                        "percent": (i + 1) / total * 100 if total > 0 else 0,
                        "message": f"正在下载第 {i+1}/{total} 章: {ch['title']}",
                    })

                try:
                    content = await self.get_chapter_content(ch["url"])
                    if content:
                        downloaded_chapters.append({
                            "chapter_number": i + 1,
                            "title": ch["title"],
                            "content": content,
                        })
                        stats["downloaded"] += 1
                    else:
                        stats["failed"] += 1
                except Exception as e:
                    logger.warning(f"[BookSourceParser] 第 {i+1} 章下载失败: {e}")
                    stats["failed"] += 1

                # 小延迟避免请求过快
                await asyncio.sleep(0.3)

            stats["chapters"] = downloaded_chapters
            stats["status"] = "completed" if stats["failed"] == 0 else "partial"
            stats["elapsed_seconds"] = round(time.time() - start_time, 2)

            if progress_callback:
                progress_callback({
                    "status": "completed",
                    "current_chapter": stats["downloaded"],
                    "total_chapters": total,
                    "percent": 100.0,
                    "message": f"下载完成: 成功 {stats['downloaded']} 章, 失败 {stats['failed']} 章",
                })

            return stats
        except Exception as e:
            logger.error(f"[BookSourceParser] 下载失败: {e}")
            stats["status"] = "failed"
            stats["elapsed_seconds"] = round(time.time() - start_time, 2)
            if progress_callback:
                progress_callback({"status": "failed", "message": f"下载失败: {e}"})
            return stats


async def search_all_book_sources(keyword: str) -> List[Dict[str, Any]]:
    """
    并发调用所有活跃书源的 search_novel 方法，聚合搜索结果。
    从数据库读取活跃书源配置，利用 asyncio.gather 并行检索。
    """
    import asyncio
    import aiosqlite
    from app.core.paths import DATABASE_PATH

    results: List[Dict[str, Any]] = []

    try:
        async with aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None) as db:
            async with db.execute(
                "SELECT name, config_json, api_key FROM download_book_sources WHERE is_active = 1"
            ) as cursor:
                rows = await cursor.fetchall()

        if not rows:
            return results

        parsers = []
        for row in rows:
            try:
                config = json.loads(row[1]) if row[1] else {}
            except (json.JSONDecodeError, TypeError):
                continue

            api_key = row[2] or ""
            parsers.append(BookSourceParser(config, api_key))

        tasks = [p.search_novel(keyword) for p in parsers]
        task_results = await asyncio.gather(*tasks, return_exceptions=True)

        for tr in task_results:
            if isinstance(tr, list):
                results.extend(tr)

    except Exception as e:
        logger.error(f"[BookSourceParser] 多书源聚合检索异常: {e}")

    return results
