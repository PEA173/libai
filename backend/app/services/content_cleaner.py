"""
content_cleaner.py - 内容净化清洗器

对下载的小说章节内容进行：
- 广告/水印关键词过滤（预编译正则）
- 反爬/占位符检测
- 噪声比评分（Noise-to-Text Ratio）
- 内容质量评分与破损标记
"""
import re
from dataclasses import dataclass, field
from typing import List, Optional

# ============================================================
# 预编译正则（全局单例，避免循环中重复解析）
# ============================================================

# 广告/水印关键词（正则模式，匹配整行）
_AD_PATTERNS: List[re.Pattern] = [
    re.compile(p, re.IGNORECASE)
    for p in [
        # 站点推广
        r"^首发.*?(笔趣阁|笔\xa0趣\xa0阁|顶点|书迷楼|妙笔阁|八一中文|全本|言情|玄幻|69中文).*$",
        r"^.*?(加入书签|防丢失|记住本站|收藏本站|一秒记住|永久地址|保存书签|加入书架).*$",
        r"^.*?(推荐票|月票|求收藏|求订阅|求月票|求推荐|求打赏|求鲜花|求评价).*$",
        r"^.*?(本章完|未完待续|待续|本章结束|章节结束|本章已完成|本章阅读完毕).*$",
        r"^.*?(\(本章完\)|\[本章完\]|\{本章完\}).*$",
        r"^.*?请(记住|收藏|关注|访问).*?(域名|网站|本站|网址).*$",
        r"^.*?(手机用户|电脑用户|客户端|APP).*?(阅读|访问|浏览|观看).*$",
        r"^.*?(无弹窗|无广告|清爽阅读|干净阅读|纯净版).*$",
        r"^.*?(新书期|新书上架|求一切|求支持).*$",
        r"^.*?[（(]?(求|投|给|砸).*?[票月推荐收藏打赏鲜花][）)]?.*$",
        # 第三方 PS 广告
        r"^.*?(PS|ps|Ps)[：:]\s*(求|推荐|收藏|关注|网址|地址|群号).*$",
        # 第三方站点名与面包屑
        r"^.*?(笔趣阁|顶点小说|书迷楼|妙笔阁|笔\xa0趣\xa0阁|八一中文|飘天|飞卢|起点|纵横|17k|红薯|69中文|69书吧).*?(首发|更新|提供|转载|在线收听|收听).*$",
        r"^(69中文网|69书吧|笔趣阁|顶点小说|书迷楼|妙笔阁|八一中文|飘天文学)\s*$",
        r"^.*?(www\.|http[s]?://|ftp://).*?(com|net|org|cn|cc|top|xyz|info).*$",
        r"^.*?(?:[>»›/]\s*){1,}.*?(?:首页|小说|书库|正文|第\d+章).*?$",
        r"^[>»›]\s*.*$",
        # 分隔线广告与纯标点行
        r"^[=\-—*#~]{3,}.*$",
        r"^.*?[=\-—*#~]{3,}$",
        r"^[\.\s]*[-—]{2,}[\.\s]*$",
        r"^[.。…、，,\s\-_*#~]+$",
        # 页码/导航残留与翻页提示
        r"^第?\d+页\s*/\s*共\d+页$",
        r"^上一页\s*\|\s*下一页$",
        r"^[←→↑↓><»›|/\-\s]+$",
        r"^[←→↑↓|/\s]*(?:上一[章页]|下一[章页]|返回目录|章节列表|目录)[←→↑↓|/\s]*$",
        r"^.*?(?:上一[章页]|下一[章页]|章节列表).*?[←→↑↓|/].*?$",
        r"^.*?(?:章节列表|最新章节|正文卷)\s*$",
        r"^.*?(本章未完|点击下一页|翻页阅读|继续阅读|请翻页|翻下一页|下一页继续阅读).*$",
        r"^.*?(?:有声小说.*?在线收听|在线收听.*?有声小说).*?$",
        # 推荐书单提示与分类残余
        r"^.*?(?:热门推荐|猜你喜欢|相关推荐|同类推荐|本站推荐|精品推荐)[：:].*?$",
        r"^.*?(?:网游小说|都市小说|玄幻小说|科幻小说|仙侠小说|修真小说|言情小说).*?$",
        r"^\[.*?\]\s*[\u4e00-\u9fa5]+.*$",
        # 同章分页标题残余（如在正文中夹带 第11章 xxx（1/2） 或 （2/2））
        r"^第?\d+[章节回话集卷篇部].*?[（(]\d+/\d+[）)]\s*$",
        # 纯数字序号孤立行（如 9. 或 10.，避免导出时被误切为碎章）
        r"^\d+[\.、]\s*$",
        # 阅读模式提示
        r"^(夜间|日间|护眼|正常)模式$",
        r"^字体[:：]\s*(大|中|小|默认)$",
    ]
]

# 占位符/空内容敏感词（命中任意一个即判定为无效内容）
_PLACEHOLDER_KEYWORDS: List[str] = [
    "内容正在更新",
    "正在加载中",
    "加载中",
    "请稍后刷新",
    "请稍后再试",
    "请前往APP",
    "请下载APP",
    "请使用APP",
    "由于防盗版",
    "防盗版措施",
    "暂未更新",
    "暂无内容",
    "章节缺失",
    "数据加载失败",
    "网络错误",
    "请刷新重试",
    "内容获取失败",
    "本章为图片章节",
    "本章需要登录",
    "该章节需要付费",
    "章节未发布",
    "待更新",
    "空空如也",
]

# 反爬/无效内容关键词（命中即判定整章无效，quality=0）
_BLOCKED_KEYWORDS: List[str] = [
    "验证码",
    "防盗刷",
    "防盗版措施",
    "访问受限",
    "余额不足",
    "今日使用次数已达上限",
    "KEY 已过期",
    "403 Forbidden",
    "Access Denied",
    "请求过于频繁",
    "IP已被封禁",
    "IP已被拉黑",
    "被屏蔽",
    "Cloudflare",
    "DDoS protection",
    "人机验证",
    "滑动验证",
]

# 纯空白/占位符模式
_EMPTY_PATTERNS: List[re.Pattern] = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"^[\s\n\r\t]*$",
        r"^[.。,，、；;：:…\s]*$",
        r"^(内容|章节)正在(更新|搬运|同步|加载|整理).*$",
        r"^.*?请(稍后|刷新|重试|等待).*$",
    ]
]

# 阈值配置
MIN_CONTENT_CHARS = 300          # 最低有效字数
MAX_NOISE_RATIO = 0.30           # 噪声比超过此值判定为破损
MIN_CHINESE_RATIO = 0.35         # 最低中文字符占比
MAX_AD_LINE_RATIO = 0.15         # 广告行占比超过此值扣分
PAY_WALL_CHAPTER_THRESHOLD = 100 # 经验付费章节阈值（无官方 VIP 标记时使用）


@dataclass
class CleanResult:
    """清洗结果"""
    text: str                        # 清洗后的纯文本
    original_length: int             # 原始字符数
    cleaned_length: int              # 清洗后字符数
    removed_lines: int               # 移除的广告行数
    noise_ratio: float               # 噪声比 = removed_chars / original_length
    chinese_ratio: float             # 中文字符占比
    has_blocked_keywords: bool       # 是否命中反爬关键词
    is_placeholder: bool             # 是否为占位符内容
    is_empty: bool                   # 是否为空内容
    is_corrupted: bool               # 是否破损（噪声比过高或中文占比过低）
    quality_score: float             # 内容质量评分 0.0-1.0
    warnings: List[str] = field(default_factory=list)


class ContentCleaner:
    """
    内容净化清洗器

    职责：
    1. 广告行过滤（18 条预编译正则）
    2. 反爬关键词检测
    3. 占位符/空内容检测
    4. 噪声比评分（超过 30% 标记为破损）
    5. 中文占比校验（低于 35% 标记为破损）
    6. 内容质量评分 0.0-1.0
    """

    def __init__(self):
        # 正则已在模块级别预编译，此处只做引用
        self._ad_patterns = _AD_PATTERNS
        self._empty_patterns = _EMPTY_PATTERNS

    def clean(self, text: str, min_chars: int = MIN_CONTENT_CHARS) -> CleanResult:
        """
        清洗章节内容，返回完整的清洗结果。

        Args:
            text: 原始文本
            min_chars: 最低有效字数阈值

        Returns:
            CleanResult 包含清洗后文本、质量评分、噪声比等
        """
        if not text:
            return CleanResult(
                text="",
                original_length=0,
                cleaned_length=0,
                removed_lines=0,
                noise_ratio=0.0,
                chinese_ratio=0.0,
                has_blocked_keywords=False,
                is_placeholder=True,
                is_empty=True,
                is_corrupted=False,
                quality_score=0.0,
                warnings=["输入为空"],
            )

        original_length = len(text)
        warnings: List[str] = []

        # ─── 1. 检测反爬关键词 ───
        # 真正反爬拦截通常伴随短篇幅；正文充足（≥500字）时仅强阻断关键词才视为拦截
        has_blocked = False
        strong_blocked = ("403 Forbidden", "Access Denied", "人机验证", "滑动验证", "Cloudflare", "DDoS protection")
        for kw in _BLOCKED_KEYWORDS:
            if kw in text:
                if original_length < 500 or kw in strong_blocked:
                    has_blocked = True
                    warnings.append(f"命中反爬关键词: {kw}")
                    break

        # ─── 2. 检测占位符内容 ───
        is_placeholder = False
        if original_length < 400:
            for kw in _PLACEHOLDER_KEYWORDS:
                if kw in text[:500]:  # 仅在短篇幅前部出现时判定占位符
                    is_placeholder = True
                    warnings.append(f"命中占位符关键词: {kw}")
                    break

        # ─── 3. 检测空内容 ───
        is_empty = False
        if not is_placeholder:
            for pattern in self._empty_patterns:
                if pattern.match(text.strip()):
                    is_empty = True
                    warnings.append("内容为空或占位符模式")
                    break

        # ─── 4. 逐行与块级智能过滤 ───
        raw_lines = [l.strip() for l in text.split("\n")]
        clean_lines = []
        removed = 0
        n_lines = len(raw_lines)
        ch_catalog_pattern = re.compile(r"^第\d+章\s+.*$")

        i = 0
        while i < n_lines:
            stripped = raw_lines[i]
            if not stripped:
                clean_lines.append("")
                i += 1
                continue

            # 4.1 正则匹配行
            is_ad = False
            for pattern in self._ad_patterns:
                if pattern.match(stripped):
                    is_ad = True
                    removed += 1
                    break

            if is_ad:
                i += 1
                continue

            # 4.2 过滤连续出现的章节目录推荐块 (如: 第7章 xxx \n 第8章 xxx)
            if ch_catalog_pattern.match(stripped) and len(stripped) < 30:
                j = i + 1
                consecutive = 1
                while j < n_lines and j < i + 15:
                    if not raw_lines[j]:
                        j += 1
                        continue
                    if ch_catalog_pattern.match(raw_lines[j]) and len(raw_lines[j]) < 30:
                        consecutive += 1
                        j += 1
                    else:
                        break
                if consecutive >= 2:
                    removed += (j - i)
                    i = j
                    continue

            # 4.3 过滤推荐书单块 (连续 2 行以上、每行 2-35 字且非完整叙述句)
            def _is_book_candidate(s: str) -> bool:
                if not s or len(s) < 2 or len(s) > 35:
                    return False
                # 排除正文对话或叙述句
                if s.startswith(('“', '"', '‘', "'")) and s.endswith(('”', '"', '’', "'")):
                    return False
                if s.endswith(('。', '！', '？', '…', '”', '’')):
                    return False
                return True

            if _is_book_candidate(stripped):
                j = i + 1
                book_count = 1
                while j < n_lines and j < i + 15:
                    if not raw_lines[j]:
                        j += 1
                        continue
                    if _is_book_candidate(raw_lines[j]):
                        book_count += 1
                        j += 1
                    else:
                        break
                # 如果连续 2 本以上，或者紧随末尾，判定为推荐书单
                if book_count >= 2:
                    removed += (j - i)
                    i = j
                    continue

            clean_lines.append(stripped)
            i += 1

        clean_text = "\n".join(clean_lines)

        # ─── 5. 标点缝合与多余空行压缩 ───
        # 缝合跨页被劈开的标点/括号/词语（如: ...进入到了【\n\n选择】中...）
        clean_text = re.sub(r"(【)\n\n*", r"\1", clean_text)
        clean_text = re.sub(r"\n\n*(】)", r"\1", clean_text)
        clean_text = re.sub(r"([，。！？“”‘（《【…—A-Za-z0-9\u4e00-\u9fa5])\n\n*([】》）”’])", r"\1\2", clean_text)

        # 清洗防盗镜像站句号填充块（如连续单字+句号换行: "。\n\n。\n\n"）
        clean_text = re.sub(r"(\n\s*[.。]\s*){2,}", "\n", clean_text)
        clean_text = re.sub(r"\n{3,}", "\n\n", clean_text)
        clean_text = clean_text.strip()

        cleaned_length = len(clean_text)

        # ─── 6. 计算噪声比 ───
        removed_chars = original_length - cleaned_length
        noise_ratio = removed_chars / original_length if original_length > 0 else 0.0

        # ─── 7. 计算中文字符占比 ───
        chinese_chars = len(re.findall(r"[\u4e00-\u9fff\u3400-\u4dbf]", clean_text))
        total_chars = len(re.sub(r"\s+", "", clean_text))
        chinese_ratio = chinese_chars / total_chars if total_chars > 0 else 0.0

        # ─── 8. 判定是否破损 ───
        is_corrupted = False
        if has_blocked or is_placeholder or is_empty:
            is_corrupted = True
        elif noise_ratio > MAX_NOISE_RATIO:
            is_corrupted = True
            warnings.append(f"噪声比过高: {noise_ratio:.1%} > {MAX_NOISE_RATIO:.0%}")
        elif total_chars > 0 and chinese_ratio < MIN_CHINESE_RATIO:
            is_corrupted = True
            warnings.append(f"中文字符占比过低: {chinese_ratio:.1%} < {MIN_CHINESE_RATIO:.0%}")
        else:
            # 判定是否是半句截断残章（防盗站腰斩或同章未翻页完成）
            if 0 < cleaned_length < 800:
                tail = clean_text[-50:].strip()
                if re.search(r"[，、：:(\[【（至和与对向从及]$|[为是的有]……?$|[：:\"'“”][.。\s]*$|[为是的有][.。\s]*$", tail):
                    is_corrupted = True
                    warnings.append(f"正文存在同章截断特征（字数={cleaned_length}）")
            # 判定是否为防盗大量句号填充残章
            dot_line_count = len(re.findall(r"^\s*[.。…]{1,3}\s*$", clean_text, re.MULTILINE))
            if dot_line_count >= 3 and cleaned_length < 1000:
                is_corrupted = True
                warnings.append(f"防盗句号占位行过多（{dot_line_count}行，字数={cleaned_length}）")

        # ─── 9. 计算质量评分 ───
        quality_score = 1.0

        if has_blocked or is_placeholder or is_empty:
            quality_score = 0.0
        elif is_corrupted:
            quality_score = 0.1  # 最低可接受评分
        elif chinese_ratio < 0.5:
            quality_score = 0.3 + chinese_ratio
        elif chinese_ratio < 0.7:
            quality_score = 0.6 + (chinese_ratio - 0.5) * 2
        else:
            # 广告行占比扣分
            total_lines = len(raw_lines)
            if total_lines > 0:
                ad_ratio = removed / total_lines
                if ad_ratio > MAX_AD_LINE_RATIO:
                    quality_score = max(0.5, 1.0 - ad_ratio * 2)

        # 有效字数不足也扣分
        effective_chars = len(re.sub(r"\s+", "", clean_text))
        if effective_chars < min_chars:
            quality_score = 0.0
            is_empty = True
            warnings.append(f"有效字数不足: {effective_chars} < {min_chars}")
        elif effective_chars < 800:
            # 800 字以下的短章若带有未完结断裂结尾（如对话或句子未说完），标记为潜在残章
            last_char = clean_text[-1] if clean_text else ""
            if last_char not in ("。", "！", "？", "”", "’", "…", "—"):
                quality_score = min(quality_score, 0.4)
                warnings.append(f"章节可能被截断（字数仅{effective_chars}且结尾未完）")

        return CleanResult(
            text=clean_text,
            original_length=original_length,
            cleaned_length=cleaned_length,
            removed_lines=removed,
            noise_ratio=noise_ratio,
            chinese_ratio=chinese_ratio,
            has_blocked_keywords=has_blocked,
            is_placeholder=is_placeholder,
            is_empty=is_empty,
            is_corrupted=is_corrupted,
            quality_score=quality_score,
            warnings=warnings,
        )

    def is_valid_content(self, text: str, min_chars: int = MIN_CONTENT_CHARS) -> bool:
        """快速校验内容是否有效（quality >= 0.5 且无破损）"""
        result = self.clean(text, min_chars)
        return result.quality_score >= 0.5 and not result.is_corrupted

    def is_paywall_chapter(self, chapter_number: int) -> bool:
        """
        经验付费章节判定（无官方 VIP 标记时使用）

        默认第 100 章之后视为付费章节。此方法用于纯书源模式
        下无法获取 is_vip 标记时的回退逻辑。
        """
        return chapter_number > PAY_WALL_CHAPTER_THRESHOLD


# ─── 单例 ───

_content_cleaner: Optional[ContentCleaner] = None


def get_content_cleaner() -> ContentCleaner:
    """获取 ContentCleaner 单例"""
    global _content_cleaner
    if _content_cleaner is None:
        _content_cleaner = ContentCleaner()
    return _content_cleaner