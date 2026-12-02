"""
字形轮廓哈希引擎 (Glyph Outline Hashing Engine)

PUA 字体反爬解密引擎，通过哈希字形几何坐标实现 100% 精确解密。

算法流程：
1. 下载/解析 WOFF2 字体文件（支持 URL 或 base64）
2. 使用 fontTools 解析 cmap 表：映射 PUA 码位 (U+E000-U+F8FF) 到字形名称
3. 提取字形几何数据：坐标 + 标志位（来自 'glyf' 表）
4. 计算坐标字符串的 MD5 哈希：str(coordinates) + str(flags)
5. 在本地字典中查找哈希对应的真实汉字
6. 若哈希未命中（字体更新）：回退到渲染 + OCR (ddddocr)，并自动补充字典

依赖（可选，缺失时优雅降级）：
- fontTools: 字体解析
- brotli: WOFF2 解压
- ddddocr: OCR 回退识别
- httpx: 异步网络请求
"""

import base64
import hashlib
import json
import os
import time
from io import BytesIO
from pathlib import Path
from typing import Dict, Optional, Tuple

from app.core import locality

try:
    from loguru import logger
except ImportError:
    import logging
    logger = logging.getLogger(__name__)

try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False

try:
    from fontTools.ttLib import TTFont
    from fontTools.pens.recordingPen import RecordingPen
    HAS_FONTTOOLS = True
except ImportError:
    HAS_FONTTOOLS = False

try:
    import brotli  # noqa: F401
    HAS_BROTLI = True
except ImportError:
    HAS_BROTLI = False

# ddddocr 惰性导入：它会把 onnxruntime + cv2 一起拉进来（本机实测约 2.5s），
# 而 OCR 回退只在「哈希字典未命中」这一极少数路径上才用到。
# 旧实现在模块顶层就 import，等于让每次 cold start 为一次性能力付钱。
_ddddocr_module = None
_ddddocr_probed = False


def _get_ddddocr():
    """返回 ddddocr 模块；未安装返回 None。首次调用时才真正导入。"""
    global _ddddocr_module, _ddddocr_probed
    if not _ddddocr_probed:
        _ddddocr_probed = True
        try:
            import ddddocr
            _ddddocr_module = ddddocr
        except ImportError:
            _ddddocr_module = None
    return _ddddocr_module


def has_dddocr() -> bool:
    """OCR 回退能力是否可用（等价于旧的 HAS_DDDDOCR，但按需探测）。"""
    return _get_ddddocr() is not None

# V23.0: Pillow 可用性标志 — 渲染验证的硬依赖。
# 历史事故：venv 缺 Pillow 时渲染永远失败，而验证层把"渲染失败"当
# "保守通过"，导致 5→分、0→o、U→u 等错误映射一路绿灯写进权威表。
try:
    import PIL  # noqa: F401
    HAS_PILLOW = True
except ImportError:
    HAS_PILLOW = False


# PUA 码位范围
PUA_START = 0xE000
PUA_END = 0xF8FF

# 哈希字典文件路径（正式版优先 LIZUI_DATA_DIR，首次启动自动从内置 bundled_data 播种）
def _resolve_data_dir() -> Path:
    env_dir = os.environ.get("LIZUI_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return Path(__file__).resolve().parent.parent.parent / "data"


def _bundled_data_dir() -> Path:
    import sys
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = Path(meipass) / "bundled_data"
        if p.exists():
            return p
    return Path(__file__).resolve().parent.parent.parent / "data"


_DATA_DIR = _resolve_data_dir()
_HASH_DICT_PATH = _DATA_DIR / "glyph_coordinate_hash_map.json"

# Pending OCR 映射文件路径（V20.0: OCR 结果不再直接写入权威映射表）
_PENDING_MAPPING_PATH = _DATA_DIR / "pua_mapping_pending.json"

# 字体缓存目录
_FONT_CACHE_DIR = _DATA_DIR / "temp_fonts"

# V22.4: 原文比对确认的白名单映射（与 crawler_simple.VerifiedPuaMap 同源）。
# 这些映射经番茄详情页明文比对（多本书一致）验证，置信度高于字形渲染相似度。
# 字体未轮换（force_override=False）时不得被形近误判覆盖；
# 仅字体真正轮换（force_override=True）时才允许新字体映射覆盖。
VERIFIED_PUA_MAP = {
    '\ue40d': 'F',  # 双F级废柴（兽世监狱长）
    '\ue492': 'x',  # 配对分隔符（小怂包x读心腹黑，13本书一致）
    '\ue493': 'A',  # 超A输出狂魔
    '\ue497': 'X',  # 配对分隔符（校霸X清冷美人，5本书一致）
    '\ue540': 'B',  # 大佬B竟派陈浩南（港片）
    '\ue543': 'e',  # 上辈子幸运e（幸运的意思）
}

# V22.5: 详情页明文/多源裁决的映射表（非白名单键的保护扩展）。
# 与 VERIFIED_PUA_MAP 的区别：白名单键跨字体稳定（多轮字体验证一致），
# 无条件旁路任何解析覆盖；裁决键是"当前字体下已证实"的值，
# 仅字体真正轮换（force_override=True）时允许被新字体解析覆盖，
# 覆盖后由 crawler_simple 的详情页采样裁决（_adjudicate_mapping_suspects）重新确认。
# 来源：
#   - 2026-08-19 详情页明文逐本比对（上轮会话，11 键解密与详情页 100% 一致）
#   - 本轮 8 键：E3E8/E408/E45A/E496 为详情页证据，E3FA/E52E/E536 为
#     哈希字典+解析缓存+修正前备份三源一致（ASCII 字形哈希碰撞率极低），
#     E403 为静态表+哈希字典+解析缓存+备份四源一致。
ADJUDICATED_PUA_MAP = {
    '\ue3e8': 'D',  # 上轮详情页明文证实（英文大写 D）
    '\ue3f5': '和',  # 上轮详情页明文证实
    '\ue3fa': 'g',  # 三源一致（哈希/缓存/备份）
    '\ue403': '3',  # 四源一致（静态表/哈希/缓存/备份）
    '\ue408': 'o',  # 上轮详情页明文证实（哈希字典被错值 'c' 污染）
    '\ue444': '着',  # 上轮详情页明文证实
    '\ue45a': 'S',  # 上轮详情页明文证实（哈希字典被错值 's' 污染）
    '\ue46c': '电',  # 上轮详情页明文证实（哈希碰撞 '申'）
    '\ue479': '第',  # 上轮详情页明文证实
    '\ue496': 's',  # 上轮详情页明文证实（哈希字典被错值 'c' 污染）
    '\ue49e': '回',  # 上轮详情页明文证实
    '\ue4aa': '三',  # 上轮详情页明文证实（哈希碰撞 '二'）
    '\ue4c7': '满',  # 上轮详情页明文证实
    '\ue4ed': '于',  # 上轮详情页明文证实（哈希碰撞 '干'）
    '\ue4f8': '进',  # 上轮详情页明文证实
    '\ue52e': '0',  # 2026-09-23 原始 PUA 序列直接观测：收集\ue4a0\ue42d\ue52e\ue52e\ue4a8
                    # = 「收集X100Y豪气值」（\ue42d 已由 V23.0 渲染证据定为 '1'）。
                    # 旧值 'o' 的证据写的是「三源一致（哈希/缓存/备份）」——那三个是同一条
                    # 链上的副本，不构成独立印证；0 与 o 轮廓几乎相同，形状哈希判错后
                    # 又被裁决键自愈机制固化，导致《嘉豪》10 章里 5 章把 100 解成 1oo。
    '\ue536': '2',  # 三源一致（哈希/缓存/备份）
    '\ue53d': '前',  # 上轮详情页明文证实
    '\ue542': '太',  # 上轮详情页明文证实（哈希碰撞 '大'）
    # ---- V23.0 映射审计修复（2026-09-18，当前字体渲染决定性证据）----
    # 事故：E470 '5' 被解成 '分'、E462 'U' 被解成 'u'，
    # 导致书名《时停500年，我靠卡BUG成神》变成《时停分oo年，我靠卡BuG成神》
    '\ue3f4': 'v',   # 渲染 0.849（旧值 '1' 仅 0.306）
    '\ue3f7': '6',   # 渲染 0.781（旧值 '元' 0.300）
    '\ue412': 'V',   # 渲染 0.742（旧值 '1' 0.291）
    '\ue413': 'D',   # 渲染 0.695（旧值 'o' 0.287）
    '\ue42d': '1',   # 渲染 0.655（旧值 '岁' 0.292）
    '\ue43d': 'p',   # 渲染 0.819（旧值 '统' 0.259）
    '\ue43e': 'i',   # 渲染 0.891（旧值 'j' 0.376）
    '\ue448': 'l',   # 渲染 0.886（旧值 '上' 0.391）
    '\ue455': 't',   # 渲染 0.790（旧值 '十' 0.408）
    '\ue45f': 'l',   # 渲染 0.863（旧值 '上' 0.375）
    '\ue416': 'T',   # 渲染 0.838（旧值 '工' 0.511）
    '\ue462': 'U',   # 渲染 0.745（旧值 'u' 0.402，大小写事故）
    '\ue470': '5',   # 渲染 0.774（旧值 '分' 0.272，本次事故主犯）
    '\ue472': 'y',   # 渲染 0.823（旧值 'v' 0.417）
    '\ue48f': 'Y',   # 渲染 0.808（旧值 'y' 0.665，大小写）
    '\ue4ac': '8',   # 渲染 0.751（旧值 '亿' 0.274）
    '\ue4cb': 'K',   # 渲染 0.650（旧值 'k' 0.361，大小写）
    '\ue4cf': 'c',   # 渲染 0.836（旧值 '于' 0.268）
    '\ue507': 'n',   # 渲染 0.855（旧值 'p' 0.403）
    '\ue520': 'E',   # 渲染 0.769（旧值 '级' 0.264）
    '\ue53f': 'P',   # 渲染 0.848（旧值 '无' 0.283）
    '\ue544': '9',   # 渲染 0.793（旧值 '年' 0.297）
    '\ue555': 'C',   # 渲染 0.736（旧值 '-' 0.226）
    # ---- 2026-10-15 权威汉字字形与形近 OCR 纠偏真值 ----
    '\ue4c4': '者',   # 权威真实汉字（杜绝 OCR 误读为 '老'，'老'为 U+E535）
    '\ue535': '老',   # 权威真实汉字
    '\ue49f': '意',   # 权威真实汉字（杜绝 OCR 误读为 '章'）
    '\ue434': '山',   # 权威真实汉字（杜绝 OCR 误读为 '川'）
    '\ue4f8': '进',   # 权威真实汉字（杜绝 OCR 误读为 '讲'）
    '\ue526': '间',   # 权威真实汉字（杜绝历史位置表错位误判为 '接'）
    '\ue40c': '世',   # 权威真实汉字（杜绝历史位置表错位误判为 '界'）
    '\ue506': '界',   # 权威真实汉字
    '\ue430': '接',   # 权威真实汉字
    '\ue53c': '之',   # 权威真实汉字
}

#: 混淆字体里最常被误判的一组形近对（形状哈希只看轮廓，这些字符轮廓几乎相同）
PUA_LOOKALIKE_PAIRS = (("0", "o"), ("1", "l"), ("5", "s"), ("8", "B"), ("6", "b"), ("2", "Z"))


def audit_pua_mapping(mapping: dict) -> dict:
    """映射表结构性体检：查「同字符多码 + 数字缺位」与「形近对互串」。

    为什么必须有：0 与 o 轮廓几乎一致，形状哈希判错之后，「哈希字典 / 缓存 / 备份」
    三个派生副本会互相印证成"三源一致"，错值就此固化；又因为裁决键每次加载
    **自愈强制回写**，后续任何正确候选都会被覆盖回去。而既有健康度只统计
    「未映射 PUA 比例」——它映射上了，只是映错了，所以永远报 100%。

    实测事故（2026-09-22）：《嘉豪就变强》10 章里 5 章把 100 解成 1oo、
    3000 解成 3ooo；全库 199 个单字母 o 与拉丁字母相邻的为 0 个。
    2026-09-18 那次审计（V23.0）修了 E470 '5'→'分'，同一事故里的 E52E '0'→'o'
    漏掉了——因为没人检查过「值域里到底有没有 0」。

    Returns:
        {"collisions": {char: [code,...]}, "missing_digits": [...],
         "lookalike_suspects": [(code_a, code_b, char)], "ok": bool}

    `ok` 只把「缺数字」当硬失败：字体不定时轮换，映射表是跨字体代累加写入的，
    同字符多码在旧代残留时会出现（属待复核，不是必然错误），拿它当硬失败会
    让每 5 分钟的检查一直红。
    """
    inverse: dict = {}
    for code, ch in (mapping or {}).items():
        if isinstance(ch, str) and len(ch) == 1:
            inverse.setdefault(ch, []).append(code)
    collisions = {c: sorted(ks) for c, ks in inverse.items() if len(ks) > 1}
    missing_digits = [d for d in "0123456789" if d not in inverse]
    # 形近对：一个码判成 a、另一个码判成 b，而 (a,b) 是形近对 —— 高度可疑
    suspects = []
    for a, b in PUA_LOOKALIKE_PAIRS:
        if inverse.get(a) and inverse.get(b):
            suspects.append((inverse[a][0], inverse[b][0], f"{a}/{b}"))
    return {
        "collisions": collisions,
        "missing_digits": missing_digits,
        "lookalike_suspects": suspects,
        "ok": not missing_digits,
    }


class GlyphHashEngine:
    """
    字形轮廓哈希解密引擎

    通过哈希字形几何坐标精确解密 PUA 字体反爬字符。
    支持字体缓存、哈希字典持久化、OCR 回退。
    """

    # V23.0: 渲染验证阈值。实测校准（白名单 24 个详情页真值）：
    # 正确映射跨字体分数带 0.478-0.856（中位 0.69），错误映射 ≤0.402。
    # 0.80 会误杀大量正确映射（如 E50E→分 0.608）；0.45 依赖
    # 「候选池竞争选优」保证正确性：只有池内最高分达标才接受。
    VERIFY_THRESHOLD = 0.45

    def __init__(self):
        """初始化引擎，加载静态哈希字典 + 动态映射"""
        self._hash_dict: Dict[str, str] = {}
        self._dynamic_mapping: Dict[str, str] = {}  # PUA字符 -> 真实字符（来自 pua_mapping_dynamic.json）
        self._pending_mapping: Dict[str, str] = {}   # V20.0: OCR 待验证映射（来自 pua_mapping_pending.json）
        self._font_cache: Dict[str, bytes] = {}  # url_hash -> font_data
        self._mapping_cache: Dict[str, Dict[str, str]] = {}  # url_hash -> {pua_char: real_char}
        self._fonts_processed: int = 0
        self._total_decryptions: int = 0
        self._ocr_fallback_count: int = 0
        self._ocr_instance = None
        self._ocr_sourced: set = set()  # V20.0: 追踪本轮解析中哪些映射来自 OCR

        self._load_hash_dict()
        self._load_dynamic_mapping()
        self._load_pending_mapping()

    def _load_hash_dict(self):
        """加载静态哈希字典，正式版首次启动或字典为空时自动从内置种子字典播种。"""
        try:
            _DATA_DIR.mkdir(parents=True, exist_ok=True)
            if _HASH_DICT_PATH.exists():
                with open(_HASH_DICT_PATH, "r", encoding="utf-8") as f:
                    self._hash_dict = json.load(f)
            else:
                self._hash_dict = {}

            if not self._hash_dict:
                seed_path = _bundled_data_dir() / "glyph_coordinate_hash_map.json"
                if seed_path.exists() and seed_path.resolve() != _HASH_DICT_PATH.resolve():
                    with open(seed_path, "r", encoding="utf-8") as f:
                        seeded = json.load(f)
                    if isinstance(seeded, dict) and seeded:
                        self._hash_dict = seeded
                        self._save_hash_dict()
                        logger.info(f"[GlyphHash] 已从内置种子恢复哈希字典: {len(self._hash_dict)} 条记录")
                        return

            if self._hash_dict:
                logger.info(f"[GlyphHash] 加载哈希字典: {len(self._hash_dict)} 条记录")
            else:
                self._save_hash_dict()
                logger.info("[GlyphHash] 哈希字典不存在，已创建空字典")
        except (json.JSONDecodeError, IOError) as e:
            logger.error(f"[GlyphHash] 加载哈希字典失败: {e}")
            self._hash_dict = {}

    def _load_dynamic_mapping(self):
        """加载动态 PUA 映射表（优先用户数据目录，其次源码根目录与打包内置 bundled_data）。"""
        try:
            candidates = [
                _DATA_DIR / "pua_mapping_dynamic.json",
                Path(__file__).resolve().parent.parent.parent.parent / "pua_mapping_dynamic.json",
                _bundled_data_dir() / "pua_mapping_dynamic.json",
            ]
            for dyn_path in candidates:
                if dyn_path.exists():
                    with open(dyn_path, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    if isinstance(loaded, dict) and loaded:
                        self._dynamic_mapping = loaded
                        logger.info(f"[GlyphHash] 加载动态映射: {len(self._dynamic_mapping)} 条 ({dyn_path})")
                        return
            self._dynamic_mapping = {}
        except Exception as e:
            logger.warning(f"[GlyphHash] 加载动态映射失败: {e}")
            self._dynamic_mapping = {}

    def _load_pending_mapping(self):
        """V20.0: 加载 OCR 待验证映射表（pua_mapping_pending.json）"""
        try:
            if _PENDING_MAPPING_PATH.exists():
                with open(_PENDING_MAPPING_PATH, "r", encoding="utf-8") as f:
                    self._pending_mapping = json.load(f)
                logger.info(f"[GlyphHash] 加载待验证映射: {len(self._pending_mapping)} 条")
            else:
                self._pending_mapping = {}
        except Exception as e:
            logger.warning(f"[GlyphHash] 加载待验证映射失败: {e}")
            self._pending_mapping = {}

    def _save_pending_mapping(self):
        """V20.0: 保存 OCR 待验证映射到 pending 文件"""
        try:
            with open(_PENDING_MAPPING_PATH, "w", encoding="utf-8") as f:
                json.dump(self._pending_mapping, f, ensure_ascii=False, indent=2)
            logger.debug(f"[GlyphHash] 待验证映射已保存: {len(self._pending_mapping)} 条")
        except IOError as e:
            logger.error(f"[GlyphHash] 保存待验证映射失败: {e}")

    def _save_hash_dict(self):
        """保存哈希字典到文件"""
        try:
            _DATA_DIR.mkdir(parents=True, exist_ok=True)
            with open(_HASH_DICT_PATH, "w", encoding="utf-8") as f:
                json.dump(self._hash_dict, f, ensure_ascii=False, indent=2)
            logger.debug(f"[GlyphHash] 哈希字典已保存: {len(self._hash_dict)} 条")
        except IOError as e:
            logger.error(f"[GlyphHash] 保存哈希字典失败: {e}")

    def _sync_to_pua_dynamic_mapping(self, mapping: Dict[str, str], force_override: bool = False):
        """
        V20.0: 将字形哈希引擎的 PUA→字符映射同步回写。
        
        关键变更：OCR 来源的映射不再写入权威的 pua_mapping_dynamic.json，
        而是写入 pua_mapping_pending.json（待验证池）。
        只有字形哈希 + 渲染验证通过的映射才写入权威映射表。
        
        这从根本上杜绝了 OCR 误识别导致的错误映射污染整个映射表。
        
        V22.3: 新增 force_override 参数 — 番茄不定时轮换 PUA 字体时，
        旧映射作废，新字体解析出的映射必须允许覆盖旧值（含汉字），
        否则轮换后的错误映射会被"保护已有汉字映射"逻辑永久固化。

        V22.5: 全量裁决键自愈不再依赖候选——即使本轮候选为空，
        也会扫描动态表并恢复被污染的裁决键（与爬虫 _restore_whitelist_mapping
        全量检查行为一致），防止污染残留到下一轮。
        """
        pua_dynamic_path = os.path.normpath(
            os.path.join(os.path.dirname(__file__), '..', '..', '..', 'pua_mapping_dynamic.json')
        )
        try:
            existing: dict = {}
            # 非轮换时：全量裁决键自愈（不依赖候选，先于候选处理执行）
            if not force_override:
                if os.path.exists(pua_dynamic_path):
                    with open(pua_dynamic_path, 'r', encoding='utf-8') as f:
                        existing = json.load(f)
                healed = 0
                for _pua, _want in ADJUDICATED_PUA_MAP.items():
                    if existing.get(_pua) != _want:
                        logger.warning(
                            f"[GlyphHash] 裁决键自愈 U+{ord(_pua):04X} "
                            f"'{existing.get(_pua)}' -> '{_want}'"
                        )
                        existing[_pua] = _want
                        healed += 1
                if healed > 0:
                    with open(pua_dynamic_path, 'w', encoding='utf-8') as f:
                        json.dump(existing, f, ensure_ascii=False, indent=2)
                    logger.info(f"[GlyphHash] 全量自愈 {healed} 个裁决键 → pua_mapping_dynamic.json")

            # 结构体检：自愈只能保证裁决键没被外部覆盖，管不了裁决键自己判错
            _audit = audit_pua_mapping(existing) if existing else {}
            if _audit and _audit["missing_digits"]:
                logger.error(
                    f"[GlyphHash] 映射表值域缺数字 {''.join(_audit['missing_digits'])}！"
                    "形近误判（0↔o、1↔l、5↔s）会把脏字符直接写进正文且不报错，"
                    "需抓一章原始 PUA 序列、按数字语境人工裁决"
                )
            if _audit and _audit["collisions"]:
                logger.warning(
                    f"[GlyphHash] 映射表同字符多码（多为字体轮换后的旧代残留，待复核）："
                    f"{_audit['collisions']}"
                )

        except Exception as e:
            logger.warning(f"[GlyphHash] 裁决键自愈失败: {e}")

        if not mapping:
            return
        try:
            
            # 分离哈希验证映射和 OCR 映射
            hash_verified = {}
            ocr_mappings = {}
            for pua_char, real_char in mapping.items():
                if pua_char in self._ocr_sourced:
                    ocr_mappings[pua_char] = real_char
                else:
                    hash_verified[pua_char] = real_char
            
            # ---- 处理哈希验证映射 → 写入权威表 ----
            if hash_verified:
                existing = {}
                if os.path.exists(pua_dynamic_path):
                    with open(pua_dynamic_path, 'r', encoding='utf-8') as f:
                        existing = json.load(f)

                new_count = 0
                overridden_count = 0
                for pua_char, real_char in hash_verified.items():
                    existing_val = existing.get(pua_char)
                    # V22.4: 白名单码点（详情页明文比对确认，跨字体稳定）完全旁路本函数。
                    # 白名单值由 crawler_simple._restore_whitelist_mapping 强制维护，
                    # 渲染解析（含形近字误判如 电/申、太/大）不得触碰白名单键。
                    if pua_char in VERIFIED_PUA_MAP:
                        if existing_val != real_char:
                            logger.debug(
                                f"[GlyphHash] 白名单旁路 U+{ord(pua_char):04X} "
                                f"保留 '{existing_val}'（解析建议 '{real_char}'）"
                            )
                        continue
                    # V22.5: 详情页裁决键旁路——非字体轮换时，裁决键值由详情页
                    # 明文/多源证据确定，渲染/OCR 解析候选不得覆盖；若动态表
                    # 被污染（如 E408 'o' 被哈希错值 'c' 覆盖），此处自愈恢复。
                    # 仅字体真正轮换（force_override=True）时允许新字体解析覆盖，
                    # 覆盖后由 crawler_simple 详情页采样裁决重新确认。
                    if not force_override and pua_char in ADJUDICATED_PUA_MAP:
                        _want = ADJUDICATED_PUA_MAP[pua_char]
                        if existing_val != _want:
                            logger.warning(
                                f"[GlyphHash] 裁决键自愈 U+{ord(pua_char):04X} "
                                f"'{existing_val}' -> '{_want}'（解析建议 '{real_char}'）"
                            )
                            existing[pua_char] = _want
                            new_count += 1
                        continue
                    # V20.1: 如果哈希验证结果是非CJK字符（数字/字母），允许覆盖已有汉字映射
                    is_new_alnum = real_char and len(real_char) == 1 and (real_char.isdigit() or real_char.isascii())
                    # V22.3: 字体轮换（force_override）时旧映射整体作废，
                    # 新字体解析出的映射直接覆盖旧值（含汉字），否则轮换后的
                    # 错误映射会被下面的"保护已有汉字映射"逻辑永久固化。
                    if force_override and existing_val and existing_val != real_char:
                        logger.warning(
                            f"[GlyphHash] 字体轮换覆盖映射 U+{ord(pua_char):04X} "
                            f"'{existing_val}' -> '{real_char}'"
                        )
                        existing[pua_char] = real_char
                        overridden_count += 1
                        continue
                    # 保护已有的中文字符映射不被覆盖
                    if existing_val and len(existing_val) == 1 and '\u4e00' <= existing_val <= '\u9fff':
                        if is_new_alnum and existing_val != real_char:
                            logger.warning(
                                f"[GlyphHash] 覆盖已有汉字映射 U+{ord(pua_char):04X} "
                                f"'{existing_val}' -> '{real_char}'（非CJK字符，哈希可信度高）"
                            )
                            existing[pua_char] = real_char
                            new_count += 1
                            continue
                        if existing_val != real_char:
                            logger.warning(
                                f"[GlyphHash] 保留已有映射 U+{ord(pua_char):04X} -> '{existing_val}'"
                                f"（字形哈希建议 '{real_char}'，可能是哈希碰撞）"
                            )
                        continue
                    if existing_val != real_char:
                        existing[pua_char] = real_char
                        new_count += 1

                # V22.5: 全量裁决键自愈——候选循环只覆盖本轮出现的码点，
                # 若某裁决键已被污染但本轮解析未提及（该码点未出现在样本中），
                # 仍须恢复裁决值，防止污染残留到下一轮。与 crawler 的
                # _restore_whitelist_mapping 全量检查行为保持一致。
                if not force_override:
                    for _pua, _want in ADJUDICATED_PUA_MAP.items():
                        if existing.get(_pua) != _want:
                            logger.warning(
                                f"[GlyphHash] 裁决键全量自愈 U+{ord(_pua):04X} "
                                f"'{existing.get(_pua)}' -> '{_want}'"
                            )
                            existing[_pua] = _want
                            new_count += 1

                if new_count > 0 or overridden_count > 0:
                    with open(pua_dynamic_path, 'w', encoding='utf-8') as f:
                        json.dump(existing, f, ensure_ascii=False, indent=2)
                    logger.info(
                        f"[GlyphHash] 已同步 {new_count} 个新映射 + 覆盖 {overridden_count} 个轮换映射"
                        f"到 pua_mapping_dynamic.json (总计 {len(existing)} 条)"
                    )
            
            # ---- 处理 OCR 映射 → 写入待验证池 ----
            if ocr_mappings:
                pending_count = 0
                for pua_char, real_char in ocr_mappings.items():
                    existing_val = self._pending_mapping.get(pua_char)
                    if existing_val != real_char:
                        self._pending_mapping[pua_char] = real_char
                        pending_count += 1
                
                if pending_count > 0:
                    self._save_pending_mapping()
                    logger.info(
                        f"[GlyphHash] 已保存 {pending_count} 个 OCR 映射到待验证池 "
                        f"(总计 {len(self._pending_mapping)} 条，需外部验证后提升)"
                    )
                    
        except Exception as e:
            logger.warning(f"[GlyphHash] 同步映射失败: {e}")

    async def decrypt_text(
        self,
        text: str,
        font_url: str = None,
        font_base64: str = None,
    ) -> str:
        """
        主入口：解密文本中的 PUA 字符

        Args:
            text: 包含 PUA 字符的原始文本
            font_url: WOFF2 字体文件 URL（与 font_base64 二选一）
            font_base64: WOFF2 字体文件的 base64 编码

        Returns:
            解密后的文本（PUA 字符替换为真实汉字）
        """
        if not text:
            return text

        # 检查文本中是否包含 PUA 字符
        pua_chars = set()
        for ch in text:
            cp = ord(ch)
            if PUA_START <= cp <= PUA_END:
                pua_chars.add(ch)

        if not pua_chars:
            return text

        if not HAS_FONTTOOLS:
            logger.error("[GlyphHash] fontTools 未安装，无法解密 PUA 字符")
            return text

        # 获取字体数据
        font_data = await self._get_font_data(font_url, font_base64)
        if font_data is None:
            logger.error("[GlyphHash] 无法获取字体数据")
            return text

        # 构建映射
        cache_key = self._compute_cache_key(font_url, font_base64)
        mapping = await self._get_or_build_mapping(cache_key, font_data)

        # 替换 PUA 字符（V23.0: 仅使用权威映射；pending 池未经验证，
        # 不得参与解密——宁可保留原字符/占位符，也不允许错误字符进正文）
        result = []
        for ch in text:
            if ch in mapping:
                result.append(mapping[ch])
                self._total_decryptions += 1
            else:
                result.append(ch)

        return "".join(result)

    async def _get_font_data(
        self, font_url: str = None, font_base64: str = None
    ) -> Optional[bytes]:
        """获取字体数据（优先缓存）"""
        cache_key = self._compute_cache_key(font_url, font_base64)

        # 检查内存缓存
        if cache_key in self._font_cache:
            return self._font_cache[cache_key]

        # 从 base64 解码
        if font_base64:
            try:
                # 去除可能的 data URI 前缀
                b64_data = font_base64
                if "," in b64_data:
                    b64_data = b64_data.split(",", 1)[1]
                font_data = base64.b64decode(b64_data)
                self._font_cache[cache_key] = font_data
                return font_data
            except Exception as e:
                logger.error(f"[GlyphHash] base64 解码失败: {e}")
                return None

        # 从 URL 下载
        if font_url:
            font_data = await self._download_font(font_url)
            if font_data:
                self._font_cache[cache_key] = font_data
            return font_data

        logger.error("[GlyphHash] 未提供 font_url 或 font_base64")
        return None

    async def _download_font(self, font_url: str) -> Optional[bytes]:
        """
        异步下载 WOFF2 字体文件

        Args:
            font_url: 字体文件 URL

        Returns:
            字体文件字节数据，失败返回 None
        """
        if not HAS_HTTPX:
            logger.error("[GlyphHash] httpx 未安装，无法下载字体")
            return None

        try:
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                response = await client.get(font_url)
                response.raise_for_status()
                font_data = response.content
                logger.info(
                    f"[GlyphHash] 字体下载成功: {font_url} ({len(font_data)} bytes)"
                )
                return font_data
        except httpx.HTTPStatusError as e:
            logger.error(f"[GlyphHash] 字体下载 HTTP 错误: {e.response.status_code} - {font_url}")
        except httpx.RequestError as e:
            logger.error(f"[GlyphHash] 字体下载请求失败: {e} - {font_url}")
        except Exception as e:
            logger.error(f"[GlyphHash] 字体下载未知错误: {e}")

        return None

    def _parse_font(self, font_data: bytes, force_override: bool = False) -> Dict[str, str]:
        """
        解析字体文件，返回 PUA 字符到真实字符的映射

        Args:
            font_data: 字体文件字节数据
            force_override: V22.3 字体轮换时允许覆盖旧映射

        Returns:
            {pua_char: real_char} 映射字典
        """
        if not HAS_FONTTOOLS:
            logger.error("[GlyphHash] fontTools 未安装")
            return {}

        try:
            font = TTFont(BytesIO(font_data))
        except Exception as e:
            logger.error(f"[GlyphHash] 字体解析失败: {e}")
            return {}

        mapping = {}

        try:
            # 获取 cmap 表
            cmap = font.getBestCmap()
            if not cmap:
                logger.warning("[GlyphHash] 字体无 cmap 表")
                return {}

            # 判断字体类型：glyf (TrueType) 或 CFF
            glyf_table = font.get("glyf")
            cff_table = font.get("CFF ")
            is_cff = glyf_table is None and cff_table is not None

            if glyf_table is None and not is_cff:
                logger.warning("[GlyphHash] 字体既无 glyf 表也无 CFF 表，无法解析")
                return {}

            # 获取 CFF CharStrings（如果是 CFF 字体）
            cff_charstrings = None
            if is_cff:
                try:
                    cff_font = cff_table.cff[0]
                    cff_charstrings = cff_font.CharStrings
                    logger.debug(f"[GlyphHash] CFF 字体，CharStrings 数量: {len(cff_charstrings)}")
                except Exception as e:
                    logger.warning(f"[GlyphHash] CFF 表解析失败: {e}")
                    return {}

            # 遍历 PUA 码位
            for codepoint, glyph_name in cmap.items():
                if not (PUA_START <= codepoint <= PUA_END):
                    continue

                pua_char = chr(codepoint)

                try:
                    # 计算字形哈希（根据字体类型选择不同方法）
                    if is_cff and cff_charstrings:
                        # CFF 字体：哈希 charstring 字节码 + 边界框（防止相似字形碰撞）
                        import hashlib
                        cs = cff_charstrings[glyph_name]
                        # 优先使用 bytecode（二进制字节码，最精确）
                        if hasattr(cs, 'bytecode') and cs.bytecode:
                            hash_input = cs.bytecode.hex()
                        elif hasattr(cs, 'program') and cs.program:
                            hash_input = str(cs.program)
                        else:
                            hash_input = str(cs)

                        # 追加边界框信息，增强哈希独特性
                        try:
                            cs.decompile()
                            bounds = cs.calcBounds(None)
                            if bounds:
                                hash_input += f"|bbox:{bounds[0]},{bounds[1]},{bounds[2]},{bounds[3]}"
                        except Exception as exc:
                            logger.debug("[glyph_hash_engine] Suppressed: %s", exc)

                        glyph_hash = hashlib.md5(hash_input.encode()).hexdigest()
                    else:
                        # TrueType 字体：哈希 glyf 坐标
                        glyph_obj = glyf_table[glyph_name]
                        if glyph_obj is None:
                            continue
                        glyph_hash = self._compute_glyph_hash(glyph_obj, glyf_table)

                    if glyph_hash in self._hash_dict:
                        candidate_char = self._hash_dict[glyph_hash]
                        # 渲染验证：防止哈希字典中的错误映射导致误判
                        verified_char = self._verify_by_rendering(
                            font_data, pua_char, candidate_char
                        )
                        if verified_char:
                            mapping[pua_char] = verified_char
                        else:
                            # V23.0: 渲染验证失败 → 不再直接跳过（旧逻辑会漏掉
                            # 该码点），继续走 OCR 候选验证竞争路径自愈：
                            # hash_dict 中的历史毒化条目（如 OCR 误写的 分/o/u）
                            # 可被「OCR + 混淆类渲染验证」纠正为正确字符。
                            logger.warning(
                                f"[GlyphHash] 渲染验证失败: U+{codepoint:04X} "
                                f"哈希匹配 '{candidate_char}' 但字形不匹配，转 OCR 竞争"
                            )
                            ocr_glyph = glyph_obj if not is_cff else None
                            ocr_char = self._fallback_ocr(
                                ocr_glyph, font_data, pua_char=pua_char
                            )
                            if ocr_char:
                                pool = self._expand_ocr_candidates(ocr_char)
                                if candidate_char not in pool:
                                    pool.append(candidate_char)
                                best_char, best_score = self._verify_candidates(
                                    font_data, pua_char, pool
                                )
                                if best_char:
                                    self._hash_dict[glyph_hash] = best_char
                                    mapping[pua_char] = best_char
                                    logger.info(
                                        f"[GlyphHash] OCR 竞争自愈: U+{codepoint:04X} "
                                        f"哈希错值 '{candidate_char}' -> '{best_char}' "
                                        f"(相似度 {best_score*100:.1f}%)"
                                    )
                                else:
                                    self._pending_mapping[pua_char] = ocr_char
                                    logger.warning(
                                        f"[GlyphHash] U+{codepoint:04X} OCR 竞争仍不达标 "
                                        f"(最高 {best_score*100:.1f}%)，转入待验证池"
                                    )
                    else:
                        # 哈希未命中，尝试 OCR 回退
                        ocr_glyph = glyph_obj if not is_cff else None
                        real_char = self._fallback_ocr(ocr_glyph, font_data, pua_char=pua_char)
                        if real_char:
                            # V23.0: OCR 结果必须通过渲染验证（混淆类扩展竞争）。
                            # 历史事故：ddddocr 把数字 5 误识为「分」、0 误识为 o、
                            # U 误识为 u，未验证直接写入导致书名「时停分oo年，我靠卡BuG成神」。
                            best_char, best_score = self._verify_candidates(
                                font_data, pua_char,
                                self._expand_ocr_candidates(real_char),
                            )
                            if best_char:
                                self._hash_dict[glyph_hash] = best_char
                                mapping[pua_char] = best_char
                                self._ocr_sourced.add(pua_char)  # V20.0: 标记为 OCR 来源
                                self._ocr_fallback_count += 1
                                logger.info(
                                    f"[GlyphHash] OCR 识别新字形(已验证): "
                                    f"U+{codepoint:04X} -> '{best_char}' "
                                    f"(OCR原始'{real_char}', 相似度 {best_score*100:.1f}%)"
                                )
                            else:
                                # V23.0: 验证失败 → 只进待验证池，绝不写 hash_dict/映射。
                                # 宁可留给详情页裁决，也不让错误字符毒化解密结果。
                                self._pending_mapping[pua_char] = real_char
                                self._ocr_fallback_count += 1
                                logger.warning(
                                    f"[GlyphHash] OCR 结果未通过渲染验证: "
                                    f"U+{codepoint:04X} OCR='{real_char}' "
                                    f"最高相似度仅 {best_score*100:.1f}%，"
                                    f"转入待验证池（不参与解密）"
                                )
                except Exception as e:
                    logger.debug(
                        f"[GlyphHash] 处理字形 {glyph_name} (U+{codepoint:04X}) 失败: {e}"
                    )
                    continue

        finally:
            font.close()

        if mapping:
            self._fonts_processed += 1
            # 如果有新增哈希，保存字典
            self._save_hash_dict()
            # 同步回写到 pua_mapping_dynamic.json（统一扫榜/排行/搜索的映射）
            self._sync_to_pua_dynamic_mapping(mapping, force_override=force_override)

        logger.info(f"[GlyphHash] 字体解析完成: {len(mapping)} 个 PUA 字符已映射")
        return mapping

    def _compute_glyph_hash(self, glyph_obj, glyf_table=None) -> str:
        """
        计算字形的 MD5 哈希

        对于简单字形：直接哈希坐标和标志位
        对于复合字形：递归解析组件后合并哈希

        Args:
            glyph_obj: fontTools glyf 表中的字形对象
            glyf_table: glyf 表引用（用于解析复合字形组件）

        Returns:
            MD5 十六进制哈希字符串
        """
        try:
            # 检查是否为复合字形
            if glyph_obj.isComposite():
                return self._compute_composite_hash(glyph_obj, glyf_table)

            # 简单字形：提取坐标和标志位
            if hasattr(glyph_obj, "coordinates") and glyph_obj.coordinates is not None:
                coordinates = glyph_obj.coordinates
                flags = glyph_obj.flags if hasattr(glyph_obj, "flags") else []
                hash_input = str(coordinates) + str(flags)
            else:
                # 空字形（空格等）
                hash_input = "empty_glyph"

            return hashlib.md5(hash_input.encode("utf-8")).hexdigest()

        except Exception as e:
            logger.debug(f"[GlyphHash] 计算字形哈希失败: {e}")
            return hashlib.md5(f"error_{id(glyph_obj)}".encode()).hexdigest()

    def _compute_composite_hash(self, glyph_obj, glyf_table) -> str:
        """
        计算复合字形的哈希（递归解析组件）

        复合字形由多个组件字形组合而成，需要递归获取所有组件的坐标数据。

        Args:
            glyph_obj: 复合字形对象
            glyf_table: glyf 表引用

        Returns:
            MD5 十六进制哈希字符串
        """
        components_data = []

        try:
            if not hasattr(glyph_obj, "components") or not glyph_obj.components:
                return hashlib.md5(b"empty_composite").hexdigest()

            for component in glyph_obj.components:
                component_name = component.glyphName

                # 递归获取组件字形
                if glyf_table is not None and component_name in glyf_table:
                    component_glyph = glyf_table[component_name]
                    if component_glyph is not None:
                        if component_glyph.isComposite():
                            # 递归处理嵌套复合字形
                            sub_hash = self._compute_composite_hash(
                                component_glyph, glyf_table
                            )
                            components_data.append(sub_hash)
                        else:
                            coords = (
                                component_glyph.coordinates
                                if hasattr(component_glyph, "coordinates")
                                and component_glyph.coordinates is not None
                                else []
                            )
                            flags = (
                                component_glyph.flags
                                if hasattr(component_glyph, "flags")
                                else []
                            )
                            components_data.append(str(coords) + str(flags))
                    else:
                        components_data.append(f"none_{component_name}")
                else:
                    components_data.append(f"missing_{component_name}")

                # 包含组件的变换矩阵信息
                if hasattr(component, "x") and hasattr(component, "y"):
                    components_data.append(f"offset_{component.x}_{component.y}")

        except Exception as e:
            logger.debug(f"[GlyphHash] 解析复合字形组件失败: {e}")
            components_data.append(f"composite_error_{id(glyph_obj)}")

        hash_input = "|".join(components_data)
        return hashlib.md5(hash_input.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # 渲染验证层（防止哈希字典错误映射导致的误判）
    # ------------------------------------------------------------------

    # V23.0: OCR 常见混淆类。OCR 识别结果若属某组，组内所有字符都
    # 作为候选参与渲染验证，取相似度最高者（纠正 0↔o、U↔u、5↔s 等）。
    OCR_CONFUSION_GROUPS = [
        set("0oO"), set("1lIi|"), set("2zZ"), set("5sS"), set("8B"),
        set("6bG"), set("9gq"), set("uUvV"), set("wW"), set("mMn"),
        set("cC"), set("kKxX"), set("pP"), set("eE"), set("dD"),
        set("fF"), set("hH"), set("jJ"), set("tT"), set("yY"),
    ]

    def _expand_ocr_candidates(self, ocr_char: str) -> list:
        """根据混淆组扩展 OCR 候选字符列表（原字符 + 组内变体）"""
        if not ocr_char or len(ocr_char) != 1:
            return [ocr_char] if ocr_char else []
        candidates = [ocr_char]
        for group in self.OCR_CONFUSION_GROUPS:
            if ocr_char in group:
                candidates.extend(c for c in group if c != ocr_char)
                break
        return candidates

    def _verify_candidates(
        self, font_data: bytes, pua_char: str, candidates: list,
        threshold: float = None,
    ) -> Tuple[Optional[str], float]:
        """
        V23.0: 对候选列表逐一渲染验证，返回 (最佳字符, 最高相似度)。

        与 _verify_by_rendering 的区别：本方法返回分数并支持多候选竞争，
        用于 OCR 结果的混淆类纠错（如 OCR 说 'u'，渲染比较后 'U' 更像）。

        Returns:
            (best_char, best_score)；无候选达标时 best_char 为 None
        """
        if threshold is None:
            threshold = self.VERIFY_THRESHOLD
        best_char, best_score = None, 0.0
        if not HAS_PILLOW:
            # 依赖缺失时验证层无法工作，放行 OCR 原始结果（与旧行为一致）
            return (candidates[0] if candidates else None, 0.0)
        try:
            pua_img = self._render_pua_glyph(font_data, pua_char)
            if pua_img is None:
                return (None, 0.0)
            for cand in candidates:
                if not cand or len(cand) != 1:
                    continue
                cand_img = self._render_candidate_char(cand)
                if cand_img is None:
                    continue
                score = self._compute_image_similarity(pua_img, cand_img)
                if score > best_score:
                    best_char, best_score = cand, score
            if best_char and best_score >= threshold:
                return (best_char, best_score)
            return (None, best_score)
        except Exception as e:
            logger.debug(f"[GlyphHash] 候选验证异常: {e}")
            return (None, 0.0)

    def _verify_by_rendering(
        self, font_data: bytes, pua_char: str, candidate_char: str
    ) -> Optional[str]:
        """
        渲染验证：将 PUA 字形和候选字符分别渲染为图像，计算像素相似度

        当哈希字典返回匹配结果时，用此方法进行二次验证，防止因哈希字典中的
        错误映射（如 OCR 回退识别错误）导致误判。

        Args:
            font_data: WOFF2 字体文件字节数据
            pua_char: PUA 字符
            candidate_char: 哈希字典匹配的候选汉字

        Returns:
            验证通过返回 candidate_char，验证失败返回 None
        """
        if not pua_char or not candidate_char:
            return candidate_char

        # 只对单字符（汉字/字母/数字）进行验证
        if len(candidate_char) != 1:
            return candidate_char

        # V23.0: 移除 ASCII 直通旁路。数字/字母恰是字形混淆最高危区
        # （0↔o、1↔l↔I、U↔u、5↔分），历史事故（卡BuG成神）证明 ASCII
        # 候选必须与汉字一样过渲染验证，不得豁免。

        try:
            # 渲染 PUA 字形图像
            pua_img = self._render_pua_glyph(font_data, pua_char)
            if pua_img is None:
                # V23.0: 渲染失败不得保守放行。仅当 Pillow 依赖缺失
                # （验证层根本无法工作）时才放行并大声告警；
                # 字体/字形层面的渲染失败一律拒绝候选，宁可漏映射
                # 也不让错误字符进权威表。
                if not HAS_PILLOW:
                    logger.error(
                        f"[GlyphHash] Pillow 未安装，渲染验证失效！"
                        f"U+{ord(pua_char):04X} 保守放行 '{candidate_char}'（请安装 Pillow）"
                    )
                    return candidate_char
                logger.warning(
                    f"[GlyphHash] PUA 字形渲染失败，拒绝候选: "
                    f"U+{ord(pua_char):04X} -> '{candidate_char}'"
                )
                return None

            # 渲染候选汉字图像
            candidate_img = self._render_candidate_char(candidate_char)
            if candidate_img is None:
                if not HAS_PILLOW:
                    return candidate_char
                logger.warning(
                    f"[GlyphHash] 候选字符渲染失败，拒绝候选: "
                    f"U+{ord(pua_char):04X} -> '{candidate_char}'"
                )
                return None

            # 计算像素相似度
            similarity = self._compute_image_similarity(pua_img, candidate_img)

            if similarity >= self.VERIFY_THRESHOLD:
                logger.debug(
                    f"[GlyphHash] 渲染验证通过: U+{ord(pua_char):04X} "
                    f"相似度 {similarity*100:.1f}% -> '{candidate_char}'"
                )
                return candidate_char
            else:
                logger.warning(
                    f"[GlyphHash] 渲染验证失败: U+{ord(pua_char):04X} "
                    f"相似度仅 {similarity*100:.1f}%，候选'{candidate_char}'不匹配"
                )
                return None

        except Exception as e:
            # V23.0: 异常时同样不得放行（依赖缺失除外）
            if not HAS_PILLOW:
                logger.error(f"[GlyphHash] 渲染验证异常(无Pillow): {e}")
                return candidate_char
            logger.warning(
                f"[GlyphHash] 渲染验证异常，拒绝候选: "
                f"U+{ord(pua_char):04X} -> '{candidate_char}': {e}"
            )
            return None

    def _render_pua_glyph(
        self, font_data: bytes, pua_char: str, size: int = 128
    ) -> Optional[object]:
        """
        使用 PUA 字体将 PUA 字符渲染为图像

        Args:
            font_data: WOFF2 字体文件字节数据
            pua_char: PUA 字符
            size: 渲染尺寸（像素）

        Returns:
            PIL Image 对象，失败返回 None
        """
        try:
            from PIL import Image, ImageDraw, ImageFont
            from io import BytesIO
            from fontTools.ttLib import TTFont
            import tempfile
            import os

            # 将 WOFF2 转换为 TTF（Pillow 需要 TTF/OTF 文件）
            font = TTFont(BytesIO(font_data))

            # 创建临时 TTF 文件
            # 临时字体落点固定在软件目录内（审计 A11）
            tmp_fd, tmp_path = tempfile.mkstemp(suffix=".otf", dir=str(locality.font_tmp_dir()))
            try:
                os.close(tmp_fd)
                font.save(tmp_path)
                font.close()

                # 用 Pillow 加载字体
                pil_font = ImageFont.truetype(tmp_path, size)

                # 创建图像并绘制
                img = Image.new("L", (size, size), 255)  # 白底
                draw = ImageDraw.Draw(img)

                # 获取字形边界框
                try:
                    bbox = pil_font.getbbox(pua_char)
                    if bbox:
                        w = bbox[2] - bbox[0]
                        h = bbox[3] - bbox[1]
                        x = (size - w) // 2 - bbox[0]
                        y = (size - h) // 2 - bbox[1]
                    else:
                        x, y = 0, 0
                except Exception:
                    x, y = 0, 0

                draw.text((x, y), pua_char, font=pil_font, fill=0)

                return img
            finally:
                try:
                    os.unlink(tmp_path)
                except Exception as exc:
                    logger.debug("[glyph_hash_engine] Suppressed: %s", exc)

        except Exception as e:
            logger.debug(f"[GlyphHash] PUA 字形渲染失败: {e}")
            return None

    def _render_candidate_char(
        self, char: str, size: int = 128
    ) -> Optional[object]:
        """
        使用系统字体将候选汉字渲染为图像

        Args:
            char: 候选汉字
            size: 渲染尺寸（像素）

        Returns:
            PIL Image 对象，失败返回 None
        """
        try:
            from PIL import Image, ImageDraw, ImageFont
            import os

            # Windows 系统中文字体路径
            font_paths = [
                "C:\\Windows\\Fonts\\msyh.ttc",      # 微软雅黑
                "C:\\Windows\\Fonts\\simsun.ttc",     # 宋体
                "C:\\Windows\\Fonts\\simhei.ttf",     # 黑体
                "C:\\Windows\\Fonts\\Deng.ttf",       # 等线
            ]

            pil_font = None
            for fp in font_paths:
                if os.path.exists(fp):
                    try:
                        pil_font = ImageFont.truetype(fp, size)
                        break
                    except Exception:
                        continue

            if pil_font is None:
                return None

            # 创建图像并绘制
            img = Image.new("L", (size, size), 255)  # 白底
            draw = ImageDraw.Draw(img)

            # 获取字形边界框
            try:
                bbox = pil_font.getbbox(char)
                if bbox:
                    w = bbox[2] - bbox[0]
                    h = bbox[3] - bbox[1]
                    x = (size - w) // 2 - bbox[0]
                    y = (size - h) // 2 - bbox[1]
                else:
                    x, y = 0, 0
            except Exception:
                x, y = 0, 0

            draw.text((x, y), char, font=pil_font, fill=0)

            return img

        except Exception as e:
            logger.debug(f"[GlyphHash] 候选字符渲染失败: {e}")
            return None

    # V23.0: 形近误判免疫 — 旧算法在整幅 128x128 白底画布上算平均差异，
    # 字形墨迹仅占画布 10-15%，两个完全不同的字形也能得到 0.70+ 的
    # "相似度"，导致 5→分、电→申、太→大 等形近误判通过 0.80 阈值。
    # 新算法：先裁剪到两图墨迹的联合 bbox（消除白底稀释），
    # 再在裁剪区上计算二值化像素相似度 + 墨迹 IoU 的加权融合。
    def _ink_bbox(self, img, ink_threshold: int = 128, pad: int = 6):
        """返回图像中墨迹（暗像素）的边界框 (l, t, r, b)，无墨迹返回 None"""
        try:
            import numpy as np
            arr = np.array(img, dtype=np.uint8)
            mask = arr < ink_threshold
            if not mask.any():
                return None
            rows = np.where(mask.any(axis=1))[0]
            cols = np.where(mask.any(axis=0))[0]
            l = max(0, int(cols[0]) - pad)
            t = max(0, int(rows[0]) - pad)
            r = min(img.width, int(cols[-1]) + 1 + pad)
            b = min(img.height, int(rows[-1]) + 1 + pad)
            return (l, t, r, b)
        except Exception:
            return None

    def _compute_image_similarity(self, img1, img2) -> float:
        """
        计算两张图像的字形相似度（V23.0 强化版）

        使用归一化像素差异计算相似度，范围 0.0-1.0

        Args:
            img1: PIL Image 对象（PUA 字形渲染）
            img2: PIL Image 对象（候选字符渲染）

        Returns:
            相似度（0.0-1.0），1.0 表示完全相同
        """
        try:
            from PIL import Image
            import numpy as np

            # V23.0: 裁剪到墨迹联合 bbox，消除白底稀释
            bbox1 = self._ink_bbox(img1)
            bbox2 = self._ink_bbox(img2)
            if bbox1 is not None and bbox2 is not None:
                l = min(bbox1[0], bbox2[0])
                t = min(bbox1[1], bbox2[1])
                r = max(bbox1[2], bbox2[2])
                b = max(bbox1[3], bbox2[3])
                img1 = img1.crop((l, t, r, b))
                img2 = img2.crop((l, t, r, b))

            # 确保尺寸一致
            if img1.size != img2.size:
                img2 = img2.resize(img1.size)

            # 转换为 numpy 数组
            arr1 = np.array(img1, dtype=np.float64)
            arr2 = np.array(img2, dtype=np.float64)

            # 二值化墨迹掩码（灰度 < 128 视为墨迹）
            ink1 = arr1 < 128
            ink2 = arr2 < 128

            # 墨迹 IoU：衡量两个字形轮廓的重合度（对形近字极敏感）
            union = np.logical_or(ink1, ink2).sum()
            inter = np.logical_and(ink1, ink2).sum()
            iou = (inter / union) if union > 0 else 0.0

            # 裁剪区内的归一化像素相似度
            arr1 /= 255.0
            arr2 /= 255.0
            pixel_sim = 1.0 - float(np.mean(np.abs(arr1 - arr2)))

            # V23.0: IoU 对形近字区分度远高于像素相似度，取加权融合
            # （0.25/0.30 起步的像素相似度几乎是常数项，真正起分辨作用的是 IoU）
            similarity = 0.30 * pixel_sim + 0.70 * iou

            return float(similarity)

        except Exception as e:
            logger.debug(f"[GlyphHash] 图像相似度计算失败: {e}")
            return 0.0

    def _build_mapping_from_font(self, font_data: bytes, force_override: bool = False) -> Dict[str, str]:
        """
        从字体数据构建完整的 PUA→真实字符 映射

        这是 _parse_font 的公开包装方法，供外部直接调用。

        Args:
            font_data: 字体文件字节数据
            force_override: V22.3 字体轮换时允许覆盖旧映射（透传给 _parse_font）

        Returns:
            {pua_char: real_char} 映射字典
        """
        return self._parse_font(font_data, force_override=force_override)

    def _fallback_ocr(self, glyph_obj, font_data: bytes, pua_char: str = "") -> str:
        """
        OCR 回退：渲染字形图像并识别

        当哈希字典中未找到匹配时，将字形渲染为图像，
        使用 ddddocr 进行 OCR 识别。

        Args:
            glyph_obj: 字形对象（CFF 字体时可为 None）
            font_data: 完整字体数据（用于渲染）
            pua_char: PUA 字符（直接用于渲染）

        Returns:
            识别出的字符，失败返回空字符串
        """
        ddddocr = _get_ddddocr()
        if ddddocr is None:
            logger.debug("[GlyphHash] ddddocr 未安装，跳过 OCR 回退")
            return ""

        try:
            # 延迟初始化 OCR 实例
            if self._ocr_instance is None:
                self._ocr_instance = ddddocr.DdddOcr(show_ad=False)

            # 使用 Pillow 渲染字形
            glyph_image = self._render_glyph_to_image(font_data, pua_char)
            if glyph_image is None:
                return ""

            # OCR 识别
            result = self._ocr_instance.classification(glyph_image)
            if result and len(result) == 1:
                return result

            # 如果识别结果不是单字符，取第一个字符
            if result:
                return result[0]

            return ""

        except Exception as e:
            logger.debug(f"[GlyphHash] OCR 回退失败: {e}")
            return ""

    def _render_glyph_to_image(self, font_data: bytes, pua_char: str) -> Optional[bytes]:
        """
        将 PUA 字符使用字体渲染为 PNG 图像字节

        Args:
            font_data: 完整字体数据
            pua_char: 要渲染的 PUA 字符

        Returns:
            PNG 图像字节数据，失败返回 None
        """
        if not pua_char:
            return None

        try:
            from PIL import Image, ImageDraw, ImageFont
        except ImportError:
            logger.debug("[GlyphHash] Pillow 未安装，无法渲染字形")
            return None

        try:
            size = 64
            img = Image.new("L", (size, size), 255)
            draw = ImageDraw.Draw(img)

            font_io = BytesIO(font_data)
            try:
                pil_font = ImageFont.truetype(font_io, size=int(size * 0.8))
            except Exception:
                return None

            # 居中绘制 PUA 字符（字体会将其渲染为对应的真实字形）
            bbox = draw.textbbox((0, 0), pua_char, font=pil_font)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
            x = (size - text_w) // 2
            y = (size - text_h) // 2

            draw.text((x, y), pua_char, fill=0, font=pil_font)

            buf = BytesIO()
            img.save(buf, format="PNG")
            return buf.getvalue()

        except Exception as e:
            logger.debug(f"[GlyphHash] 字形渲染失败: {e}")
            return None

    async def _get_or_build_mapping(
        self, cache_key: str, font_data: bytes
    ) -> Dict[str, str]:
        """获取或构建字形映射（带缓存）"""
        if cache_key in self._mapping_cache:
            return self._mapping_cache[cache_key]

        mapping = self._build_mapping_from_font(font_data)
        self._mapping_cache[cache_key] = mapping
        return mapping

    def _compute_cache_key(
        self, font_url: str = None, font_base64: str = None
    ) -> str:
        """计算字体缓存键"""
        if font_url:
            return hashlib.md5(font_url.encode("utf-8")).hexdigest()
        if font_base64:
            # 对 base64 取前 256 字符做哈希（避免过长）
            snippet = font_base64[:256] if len(font_base64) > 256 else font_base64
            return hashlib.md5(snippet.encode("utf-8")).hexdigest()
        return "unknown_font"

    def get_stats(self) -> dict:
        """
        返回引擎统计信息

        Returns:
            包含字典大小、处理字体数、解密次数等统计的字典
        """
        return {
            "dict_size": len(self._hash_dict),
            "fonts_processed": self._fonts_processed,
            "total_decryptions": self._total_decryptions,
            "ocr_fallback_count": self._ocr_fallback_count,
            "font_cache_size": len(self._font_cache),
            "mapping_cache_size": len(self._mapping_cache),
            "hash_dict_path": str(_HASH_DICT_PATH),
            "dependencies": {
                "fontTools": HAS_FONTTOOLS,
                "brotli": HAS_BROTLI,
                "ddddocr": has_dddocr(),
                "httpx": HAS_HTTPX,
            },
        }

    def clear_cache(self):
        """清除内存缓存（字体数据和映射）"""
        self._font_cache.clear()
        self._mapping_cache.clear()
        logger.info("[GlyphHash] 内存缓存已清除")

    def verify_and_promote_pending(self, verified_pua_chars: set, force_override: bool = False) -> int:
        """
        V20.0: 将已验证的 OCR 映射从 pending 池提升到权威映射表。
        
        由外部验证器（如 TitleVerifier）在确认 OCR 映射正确后调用。
        
        Args:
            verified_pua_chars: 已验证正确的 PUA 字符集合
            force_override: V22.3 字体轮换时允许覆盖已有汉字映射
            
        Returns:
            提升的映射数量
        """
        if not verified_pua_chars:
            return 0
        
        promoted = 0
        pua_dynamic_path = os.path.normpath(
            os.path.join(os.path.dirname(__file__), '..', '..', '..', 'pua_mapping_dynamic.json')
        )
        
        # 读取当前权威映射
        existing = {}
        if os.path.exists(pua_dynamic_path):
            with open(pua_dynamic_path, 'r', encoding='utf-8') as f:
                existing = json.load(f)
        
        for pua_char in verified_pua_chars:
            if pua_char in self._pending_mapping:
                real_char = self._pending_mapping[pua_char]
                existing_val = existing.get(pua_char)
                # V22.4: 白名单码点（详情页明文比对确认）由外部强制维护，
                # 不从 pending 提升（pending 可能含渲染形近误判），直接丢弃。
                # V22.5: 裁决键同样不提升——值已由详情页明文/多源证据确定，
                # pending 的 OCR 候选置信度低于裁决证据。
                if pua_char in VERIFIED_PUA_MAP or (
                    not force_override and pua_char in ADJUDICATED_PUA_MAP
                ):
                    del self._pending_mapping[pua_char]
                    promoted += 1
                    continue
                # V22.3: 字体轮换（force_override）时允许覆盖已有汉字映射
                if force_override and existing_val and existing_val != real_char:
                    existing[pua_char] = real_char
                    logger.info(
                        f"[GlyphHash] 字体轮换提升覆盖: U+{ord(pua_char):04X} "
                        f"'{existing_val}' -> '{real_char}'"
                    )
                    del self._pending_mapping[pua_char]
                    promoted += 1
                    continue
                # 不覆盖已有的中文字符映射
                if existing_val and len(existing_val) == 1 and '\u4e00' <= existing_val <= '\u9fff':
                    if existing_val != real_char:
                        logger.warning(
                            f"[GlyphHash] 拒绝提升: U+{ord(pua_char):04X} -> '{real_char}'"
                            f"（已有中文字符映射 '{existing_val}'）"
                        )
                    # 无论是否冲突，都从 pending 中移除
                    del self._pending_mapping[pua_char]
                    promoted += 1
                    continue
                
                if existing_val != real_char:
                    existing[pua_char] = real_char
                    logger.info(
                        f"[GlyphHash] 提升映射: U+{ord(pua_char):04X} -> '{real_char}'"
                    )
                del self._pending_mapping[pua_char]
                promoted += 1
        
        # 保存权威映射
        with open(pua_dynamic_path, 'w', encoding='utf-8') as f:
            json.dump(existing, f, ensure_ascii=False, indent=2)
        
        # 保存 pending 映射（移除已提升的）
        self._save_pending_mapping()
        
        logger.info(
            f"[GlyphHash] 已提升 {promoted} 个映射到权威表，"
            f"pending 池剩余 {len(self._pending_mapping)} 条"
        )
        return promoted

    def get_pending_mappings(self) -> Dict[str, str]:
        """V20.0: 获取所有待验证的 OCR 映射"""
        return dict(self._pending_mapping)

    def add_hash_entry(self, glyph_hash: str, real_char: str):
        """
        手动添加哈希字典条目

        Args:
            glyph_hash: 字形 MD5 哈希
            real_char: 对应的真实字符
        """
        self._hash_dict[glyph_hash] = real_char
        self._save_hash_dict()
        logger.debug(f"[GlyphHash] 手动添加哈希条目: {glyph_hash[:8]}... -> '{real_char}'")

    def batch_add_hash_entries(self, entries: Dict[str, str]):
        """
        批量添加哈希字典条目

        Args:
            entries: {md5_hash: real_char} 字典
        """
        self._hash_dict.update(entries)
        self._save_hash_dict()
        logger.info(f"[GlyphHash] 批量添加 {len(entries)} 条哈希条目")


# 模块级单例（惰性初始化）
_engine_instance: Optional[GlyphHashEngine] = None


def get_glyph_hash_engine() -> GlyphHashEngine:
    """获取 GlyphHashEngine 单例实例"""
    global _engine_instance
    if _engine_instance is None:
        _engine_instance = GlyphHashEngine()
    return _engine_instance
