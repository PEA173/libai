"""
高兼容性大长篇小说分章解析器

支持格式：
  - .txt / .md（多编码自动检测：UTF-8 / GBK / GB2312 / GB18030 / Big5 / Latin-1）
  - .docx（通过 python-docx 提取纯文本）

分章策略（按优先级 fallback）：
  1. 中文标准格式：第X章/节/回/卷/折/幕/篇/集（含繁体）
  2. 英文标准格式：Chapter X / Ch.X / CHAPTER X
  3. 卷+章节复合格式：卷X 第X章
  4. 括号包裹格式：【第X章】[第X章]〈第X章〉
  5. 阿拉伯数字格式：001 标题 / 1.标题 / 1、标题
  6. 纯数字独立行（章节号）
  7. 无标题时按固定字数（默认 3000 字）自动分章

额外特性：
  - 繁简兼容（支援「第壹章」「第拾章」等大写数字）
  - 智能去重（合并空章节、重复章节号）
  - 简介自动提取（第一章前的文本作为简介）
  - 超大文件流式处理（> 5MB 逐块读取避免内存溢出）
"""
import re
import logging
import os
from typing import List, Dict, Tuple, Optional, Generator

logger = logging.getLogger(__name__)

# ===== 编码检测 =====
SUPPORTED_ENCODINGS = ('utf-8', 'gbk', 'gb2312', 'gb18030', 'big5', 'latin-1')

# ===== 分章正则模式（按优先级排序） =====
CHAPTER_PATTERNS: List[Tuple[str, re.Pattern]] = [
    # 1. 中文标准格式：第X章/节/回/卷/折/幕/篇/集（含繁体大写数字）
    (
        "中文标准格式",
        re.compile(
            r'^\s*第\s*'
            r'([一二三四五六七八九十百千万零壹贰叁肆伍陆柒捌玖拾佰仟\d]+)'
            r'\s*'
            r'[章节回卷折幕篇集話话]'
            r'.*$',
            re.MULTILINE
        )
    ),
    # 2. 英文标准格式：Chapter X / Ch.X / CHAPTER X
    (
        "英文标准格式",
        re.compile(
            r'^\s*(?:Chapter|CHAPTER|Ch\.?|ch\.?)\s*'
            r'[\dIVXLCMivxlcm]+'
            r'[\s\.:：、\-]*.*$',
            re.MULTILINE
        )
    ),
    # 3. 卷+章节复合格式：卷X 第X章
    (
        "卷+章节复合格式",
        re.compile(
            r'^\s*卷\s*([一二三四五六七八九十百千万零\d]+)'
            r'\s*第?\s*([一二三四五六七八九十百千万零\d]+)'
            r'\s*[章节回卷篇集].*$',
            re.MULTILINE
        )
    ),
    # 4. 括号包裹格式：【第X章】[第X章]〈第X章〉（第X章）
    (
        "括号包裹格式",
        re.compile(
            r'^\s*[【\[〈（(]\s*'
            r'第\s*[一二三四五六七八九十百千万零\d]+\s*'
            r'[章节回卷篇集]'
            r'\s*[】\]〉）)].*$',
            re.MULTILINE
        )
    ),
    # 5. 阿拉伯数字格式：001 标题 / 1.标题 / 1、标题（标题需有实际文字）
    (
        "阿拉伯数字格式",
        re.compile(
            r'^\s*(\d{1,4})\s*[.、．\s]+\s*\S+[^\d].*$',
            re.MULTILINE
        )
    ),
    # 6. 特殊独立章节格式：引子/楔子/序章/尾声/后记/番外
    (
        "特殊独立章节格式",
        re.compile(
            r'^\s*(?:引子|楔子|序章|序言|前言|尾声|后记|结语|番外|终章|大结局)'
            r'(?:\s*[\d一二三四五六七八九十百]+)?'
            r'(?:[\s\.:：、\-].*)?$',
            re.MULTILINE
        )
    ),
    # 7. 纯数字独立行（章节号）
    (
        "纯数字独立行",
        re.compile(r'^\s*\d{1,4}\s*$', re.MULTILINE)
    ),
]

# 特殊章节独立前缀匹配（用于前置引子/序章或尾声剥离）
SPECIAL_CHAPTER_REGEX = re.compile(
    r'^\s*(?:引子|楔子|序章|序言|前言|尾声|后记|结语|番外|终章|大结局)'
    r'(?:\s*[\d一二三四五六七八九十百]+)?'
    r'(?:[\s\.:：、\-].*)?$',
    re.MULTILINE
)

# 默认自动分章字数与单章安全字数上限（超过此上限自动按自然段安全分片，防止前端 DOM 崩溃）
DEFAULT_CHUNK_SIZE = 3000
MAX_SAFE_CHAPTER_WORDS = 20000



def detect_encoding(raw_bytes: bytes) -> Tuple[str, Optional[str]]:
    """
    自动检测字节流的文本编码。

    Returns:
        (decoded_text, encoding_used): 解码成功返回 (文本, 编码名)，全失败返回 ("", None)
    """
    # 去除 BOM
    if raw_bytes.startswith(b'\xef\xbb\xbf'):
        return raw_bytes[3:].decode('utf-8', errors='replace'), 'utf-8-sig'
    if raw_bytes.startswith(b'\xff\xfe'):
        return raw_bytes[2:].decode('utf-16-le', errors='replace'), 'utf-16-le'
    if raw_bytes.startswith(b'\xfe\xff'):
        return raw_bytes[2:].decode('utf-16-be', errors='replace'), 'utf-16-be'

    for enc in SUPPORTED_ENCODINGS:
        try:
            text = raw_bytes.decode(enc)
            # 简单校验：如果解码出的文本中有大量替换字符，跳过
            if text.count('\ufffd') > len(text) * 0.01:
                continue
            return text, enc
        except (UnicodeDecodeError, LookupError):
            continue

    # 最终 fallback：latin-1 不会失败
    return raw_bytes.decode('latin-1', errors='replace'), 'latin-1'


def extract_docx_text(file_path: str) -> str:
    """
    从 .docx 文件中提取纯文本。

    使用 python-docx 逐段落提取，保留段落间换行。
    如果 python-docx 不可用，尝试用 zipfile 直接解析 XML。

    Args:
        file_path: .docx 文件路径

    Returns:
        提取的纯文本
    """
    # 方式 1：python-docx
    try:
        from docx import Document
        doc = Document(file_path)
        paragraphs = []
        for para in doc.paragraphs:
            text = para.text.strip()
            if text:
                paragraphs.append(text)
        return '\n'.join(paragraphs)
    except ImportError:
        logger.debug("[DOCX] python-docx 不可用，尝试 zipfile 解析")
    except Exception as e:
        logger.warning(f"[DOCX] python-docx 解析失败: {e}，尝试 zipfile 解析")

    # 方式 2：zipfile + XML 解析（fallback）
    import zipfile
    import xml.etree.ElementTree as ET

    try:
        with zipfile.ZipFile(file_path, 'r') as zf:
            # docx 的正文在 word/document.xml
            xml_content = zf.read('word/document.xml')
            root = ET.fromstring(xml_content)

            # Word XML 命名空间
            ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}

            paragraphs = []
            for para in root.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p'):
                texts = []
                for t in para.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t'):
                    if t.text:
                        texts.append(t.text)
                para_text = ''.join(texts).strip()
                if para_text:
                    paragraphs.append(para_text)

            return '\n'.join(paragraphs)
    except Exception as e:
        logger.error(f"[DOCX] zipfile XML 解析也失败: {e}")
        raise ValueError(f"无法解析 DOCX 文件: {e}")


def extract_docx_text_from_bytes(raw_bytes: bytes) -> str:
    """
    从字节流中提取 .docx 文本（无需落盘）。

    Args:
        raw_bytes: .docx 文件的原始字节

    Returns:
        提取的纯文本
    """
    import io
    import zipfile
    import xml.etree.ElementTree as ET

    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), 'r') as zf:
            xml_content = zf.read('word/document.xml')
            root = ET.fromstring(xml_content)

            paragraphs = []
            for para in root.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p'):
                texts = []
                for t in para.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t'):
                    if t.text:
                        texts.append(t.text)
                para_text = ''.join(texts).strip()
                if para_text:
                    paragraphs.append(para_text)

            return '\n'.join(paragraphs)
    except Exception as e:
        logger.error(f"[DOCX] 从字节流解析失败: {e}")
        raise ValueError(f"无法解析 DOCX 文件: {e}")


def _extract_synopsis(text: str, first_chapter_pos: int) -> str:
    """
    从第一个章节标题之前提取简介。

    Args:
        text: 全文
        first_chapter_pos: 第一个章节标题的位置

    Returns:
        简介文本（最多 500 字）
    """
    if first_chapter_pos > 0:
        pre_text = text[:first_chapter_pos].strip()
        if pre_text:
            # 清理多余空行，取前 500 字，精准返回章节前的简介
            return re.sub(r'\n{2,}', '\n', pre_text)[:500].strip()
    # 没有前置文本，取前 300 字
    return text[:300].strip()


def _deduplicate_chapters(chapters: List[Dict]) -> List[Dict]:
    """
    智能去重：合并空章节、重复章节号。

    规则：
    1. 内容少于 10 字的章节跳过（合并到下一章）
    2. 相同章节号的章节保留内容更多的那个
    """
    deduped = []
    for ch in chapters:
        content = ch.get('content', '').strip()
        title = ch.get('title', '').strip()

        # 真正纯空白章节才跳过（避免误杀简短章节或尾声）
        if not content and deduped:
            continue

        # 检查重复章节号
        if deduped:
            prev_title = deduped[-1].get('title', '')
            prev_digits = re.findall(r'\d+', prev_title)
            curr_digits = re.findall(r'\d+', title)
            if prev_digits and curr_digits and prev_digits[-1] == curr_digits[-1]:
                # 相同章节号，保留内容更多的
                if len(content) > len(deduped[-1].get('content', '')):
                    deduped[-1] = ch
                continue

        deduped.append(ch)

    return deduped


def _split_by_fixed_size(text: str, chunk_size: int = DEFAULT_CHUNK_SIZE) -> List[Dict]:
    """
    无章节标题时，按固定字数自动分章。

    按行分割，累积到目标字数时切分，避免在段落中间断开。
    """
    chapters = []
    lines = [l for l in text.split('\n') if l.strip()]
    current_content = ''
    chapter_index = 1

    for line in lines:
        current_content += line + '\n'
        if len(current_content) >= chunk_size:
            chapters.append({
                'title': f'第{chapter_index}章',
                'content': current_content.strip()
            })
            current_content = ''
            chapter_index += 1

    # 剩余内容
    if current_content.strip():
        chapters.append({
            'title': f'第{chapter_index}章',
            'content': current_content.strip()
        })

    return chapters


def _split_oversized_chapters(chapters: List[Dict], max_words: int = MAX_SAFE_CHAPTER_WORDS) -> List[Dict]:
    """
    超大章节安全分片：
    当单章字数突破安全阈值（默认 20000 字）时，按自然段换行分片，
    避免超长巨单章导致前端 TipTap 渲染掉帧卡死。
    """
    safe_chapters = []
    for ch in chapters:
        title = ch.get("title", "")
        content = ch.get("content", "")
        if len(content) <= max_words:
            safe_chapters.append(ch)
            continue

        # 超过上限，按自然段换行分片
        paragraphs = content.split("\n")
        chunks = []
        curr_chunk = []
        curr_len = 0
        target_chunk_size = 10000

        for p in paragraphs:
            curr_chunk.append(p)
            curr_len += len(p) + 1
            if curr_len >= target_chunk_size:
                chunks.append("\n".join(curr_chunk).strip())
                curr_chunk = []
                curr_len = 0

        if curr_chunk:
            remaining = "\n".join(curr_chunk).strip()
            if remaining:
                chunks.append(remaining)

        if not chunks:
            chunks = [content]

        logger.info(f"[分章保护] 章节 '{title}' 达 {len(content)} 字，自动安全切分为 {len(chunks)} 个子节")
        for idx, piece in enumerate(chunks):
            sub_title = f"{title} ({idx + 1})" if len(chunks) > 1 else title
            safe_chapters.append({"title": sub_title, "content": piece})

    return safe_chapters


def parse_chapters(text: str) -> Tuple[List[Dict], str]:
    """
    核心分章解析函数。

    按优先级尝试各种分章模式，使用第一个匹配到 >= 2 个结果的模式。
    如果所有模式都未匹配，按固定字数自动分章。

    Args:
        text: 已解码的小说全文

    Returns:
        (chapters, synopsis):
        - chapters: [{"title": str, "content": str}, ...]
        - synopsis: 简介文本
    """
    if not text or not text.strip():
        return [], ""

    # 去除 BOM
    if text.startswith('\ufeff'):
        text = text[1:]

    # 尝试每种分章模式
    matches = []
    matched_pattern_name = ""

    for pattern_name, pattern in CHAPTER_PATTERNS:
        found = list(pattern.finditer(text))
        if len(found) >= 2:
            matches = found
            matched_pattern_name = pattern_name
            logger.info(f"[分章解析] 使用 '{pattern_name}' 匹配到 {len(found)} 个章节")
            break
        elif len(found) == 1 and not matches:
            matches = found
            matched_pattern_name = pattern_name

    # 提取简介与前置特殊章节（如引子、楔子、序章）
    first_pos = matches[0].start() if matches else 0
    pre_text = text[:first_pos].strip()
    special_lead_chapter = None
    if pre_text:
        lead_match = SPECIAL_CHAPTER_REGEX.search(pre_text)
        if lead_match:
            lead_start = lead_match.start()
            lead_chunk = pre_text[lead_start:].strip()
            lead_lines = lead_chunk.split('\n', 1)
            lead_title = lead_lines[0].strip()
            lead_content = lead_lines[1].strip() if len(lead_lines) > 1 else ''
            if lead_content:
                special_lead_chapter = {'title': lead_title, 'content': lead_content}
                synopsis = _extract_synopsis(pre_text, lead_start)
            else:
                synopsis = _extract_synopsis(text, first_pos)
        else:
            synopsis = _extract_synopsis(text, first_pos)
    else:
        synopsis = ""

    if not matches:
        # 无章节标题，按固定字数分章
        logger.info(f"[分章解析] 未识别到章节标题，按 {DEFAULT_CHUNK_SIZE} 字自动分章")
        chapters = _split_by_fixed_size(text)
        return chapters, synopsis

    # 按章节标题分割
    parsed_chapters = []
    for i, match in enumerate(matches):
        start = match.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        chunk = text[start:end].strip()

        # 标题 = 第一行，内容 = 剩余部分
        lines = chunk.split('\n', 1)
        title = lines[0].strip()
        content = lines[1].strip() if len(lines) > 1 else ''

        if content:
            parsed_chapters.append({'title': title, 'content': content})
        else:
            # 章节标题后无内容，用标题作为内容
            parsed_chapters.append({'title': title, 'content': title})

    # 若存在前置引子/序章，将其作为第一章置顶
    if special_lead_chapter:
        parsed_chapters.insert(0, special_lead_chapter)

    # 智能去重
    parsed_chapters = _deduplicate_chapters(parsed_chapters)

    # 超大章节安全分片（防止单章过长卡爆前端编辑器）
    parsed_chapters = _split_oversized_chapters(parsed_chapters)

    logger.info(f"[分章解析] 最终解析出 {len(parsed_chapters)} 个章节（模式: {matched_pattern_name}）")
    return parsed_chapters, synopsis



def extract_epub_text_from_bytes(file_bytes: bytes) -> Tuple[str, str]:
    """EPUB 提取纯文本（书架严查1 新增）：标准库 zip + XML，零新依赖。

    按 OPF spine 顺序读各 XHTML，块级标签转换行、去脚本样式；
    返回 (全文, dc:title 书名)。结构损坏抛 ValueError 明示，不静默空导入。
    """
    import html as _html
    import io
    import posixpath
    import zipfile
    import xml.etree.ElementTree as ET

    try:
        zf = zipfile.ZipFile(io.BytesIO(file_bytes))
    except Exception as e:
        raise ValueError(f"EPUB 文件损坏，无法打开：{e}")
    names = set(zf.namelist())
    if 'META-INF/container.xml' not in names:
        raise ValueError("EPUB 缺少 META-INF/container.xml，不是有效的 EPUB 文件")
    try:
        container = ET.fromstring(zf.read('META-INF/container.xml'))
    except Exception as e:
        raise ValueError(f"EPUB container.xml 解析失败：{e}")
    opf_path = ''
    for el in container.iter():
        if el.tag.endswith('rootfile') and el.get('full-path'):
            opf_path = el.get('full-path')
            break
    if not opf_path or opf_path not in names:
        raise ValueError("EPUB 找不到内容清单（OPF），文件可能损坏")
    try:
        opf = ET.fromstring(zf.read(opf_path))
    except Exception as e:
        raise ValueError(f"EPUB 内容清单解析失败：{e}")
    base = posixpath.dirname(opf_path)
    book_title = ''
    manifest = {}
    spine_ids = []
    for el in opf.iter():
        tag = el.tag.rsplit('}', 1)[-1]
        if tag == 'title' and el.text and not book_title:
            book_title = el.text.strip()
        elif tag == 'item' and el.get('id') and el.get('href'):
            manifest[el.get('id')] = el.get('href')
        elif tag == 'itemref' and el.get('idref'):
            spine_ids.append(el.get('idref'))
    if not spine_ids:
        raise ValueError("EPUB 没有可读章节（spine 为空）")
    parts = []
    for idref in spine_ids:
        href = manifest.get(idref)
        if not href:
            continue
        href = _html.unescape(href).split('#')[0]
        path = posixpath.normpath(posixpath.join(base, href)) if base else href
        if path not in names:
            continue
        raw = zf.read(path)
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            text, _enc = detect_encoding(raw)
        text = re.sub(r'<head[^>]*>.*?</head>', '', text, flags=re.S | re.I)
        text = re.sub(r'<(script|style)[^>]*>.*?</\1>', '', text, flags=re.S | re.I)
        text = re.sub(r'<br\s*/?>', '\n', text, flags=re.I)
        text = re.sub(r'</(p|h[1-6]|div|li|tr|blockquote)>', '\n\n', text, flags=re.I)
        text = re.sub(r'<[^>]+>', '', text)
        text = _html.unescape(text)
        text = re.sub(r'[ \t\u3000]+', ' ', text)
        text = re.sub(r'\n{3,}', '\n\n', text).strip()
        if text:
            parts.append(text)
    if not parts:
        raise ValueError("EPUB 里没有提取到正文内容")
    return '\n\n'.join(parts), book_title


def parse_file_to_chapters(
    file_bytes: bytes,
    filename: str,
    encoding: Optional[str] = None,
    auto_chapter: bool = True,
) -> Tuple[List[Dict], str, str]:
    """
    从上传的文件字节流解析章节。

    支持 .txt / .md / .docx / .epub 格式。

    Args:
        file_bytes: 文件原始字节
        filename: 文件名（用于判断格式）
        encoding: 可选。显式指定文本编码（如 utf-8/gbk/gb18030/big5）。
                  未指定时自动检测（UTF-8 / GBK / GB2312 / GB18030 / Big5 / Latin-1）。
        auto_chapter: 是否按章节标题模式自动分章。False 时整个文本作为一整章。

    Returns:
        (chapters, synopsis, file_title):
        - chapters: 解析出的章节列表
        - synopsis: 简介
        - file_title: 从文件名提取的标题（不含扩展名）
    """
    file_ext = os.path.splitext(filename)[1].lower() if filename else ''
    file_title = os.path.splitext(filename)[0] if filename else '导入的小说'

    if file_ext == '.docx':
        # DOCX 格式（内部为 UTF-8 XML，不受 encoding 参数影响）
        text = extract_docx_text_from_bytes(file_bytes)
        logger.info(f"[文件导入] DOCX 解析完成，文本长度: {len(text)} 字符")
    elif file_ext == '.epub':
        # EPUB：按 spine 顺序提取正文，书名优先用 EPUB 内 dc:title
        text, epub_title = extract_epub_text_from_bytes(file_bytes)
        if epub_title:
            file_title = epub_title
        logger.info(f"[文件导入] EPUB 解析完成，文本长度: {len(text)} 字符")
    elif file_ext in ('.txt', '.md', ''):
        # TXT / MD 格式 — 显式编码优先，否则多编码自动检测
        if encoding:
            text = file_bytes.decode(encoding, errors='replace')
            # 批2B：指定编码与文件实际编码不符（如 GBK 文件按 utf-8 解）
            # 会产出大量替换字符，静默入库就是满篇乱码。检出即回退自动检测。
            if text.count('\ufffd') > max(10, len(text) * 0.01):
                detected_text, enc = detect_encoding(file_bytes)
                if detected_text.count('\ufffd') < text.count('\ufffd'):
                    logger.warning(
                        f"[文件导入] 指定编码 {encoding} 解码出现大量乱码，"
                        f"已回退自动检测编码: {enc}"
                    )
                    text = detected_text
            logger.info(f"[文件导入] TXT 解析完成（指定编码: {encoding}），文本长度: {len(text)} 字符")
        else:
            text, enc = detect_encoding(file_bytes)
            if enc:
                logger.info(f"[文件导入] TXT 解析完成，编码: {enc}，文本长度: {len(text)} 字符")
            else:
                logger.warning("[文件导入] 编码检测失败，使用 latin-1 fallback")
    else:
        raise ValueError(f"不支持的文件格式: {file_ext}（仅支持 .txt / .md / .docx / .epub）")

    if not text.strip():
        raise ValueError("文件内容为空")

    if auto_chapter:
        chapters, synopsis = parse_chapters(text)
        if not chapters:
            raise ValueError("未能从文件中解析出任何章节内容")
    else:
        # 关闭自动分章：整个文本作为一整章导入，不按章节标题切割
        content = text.strip()
        chapters = [{'title': file_title or '全文', 'content': content}]
        synopsis = content[:200]

    return chapters, synopsis, file_title


def parse_large_file_streaming(
    file_path: str,
    chunk_size: int = 1024 * 1024,  # 1MB per chunk
) -> Generator[str, None, None]:
    """
    超大文件流式读取（> 5MB），避免一次性加载到内存。

    逐块读取文件，尝试在块边界处解码。

    Args:
        file_path: 文件路径
        chunk_size: 每次读取的字节数

    Yields:
        解码后的文本块
    """
    file_ext = os.path.splitext(file_path)[1].lower()

    if file_ext == '.docx':
        # DOCX 必须完整读取（zip 格式无法流式）
        with open(file_path, 'rb') as f:
            raw = f.read()
        yield extract_docx_text(raw)
        return

    # TXT/MD: 先检测编码
    with open(file_path, 'rb') as f:
        head = f.read(4096)

    # 确定编码
    _, enc = detect_encoding(head)
    encoding = enc or 'utf-8'

    # 流式读取
    with open(file_path, 'r', encoding=encoding, errors='replace') as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            yield chunk
