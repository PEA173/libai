"""
智能文本切块器 (Semantic Chunking)
基于语义感知的文本分割，避免机械截断
"""
import re
from typing import List, Tuple, Optional
from dataclasses import dataclass
import logging

logger = logging.getLogger(__name__)


@dataclass
class TextChunk:
    """文本块"""
    id: str
    content: str
    start_pos: int
    end_pos: int
    chapter: int
    chunk_type: str  # paragraph/scene/dialogue/description
    metadata: dict


class SemanticChunker:
    """
    语义感知文本切块器
    按自然段/场景切割，非硬性字符截断
    """

    # 场景切换标记
    SCENE_MARKERS = [
        r"^第[一二三四五六七八九十百千\d]+章",
        r"^第[一二三四五六七八九十百千\d]+节",
        r"^Chapter\s+\d+",
        r"^第[一二三四五六七八九十百千\d]+回",
        r"^\s*\*\*\*+\s*$",  # 章节分隔线
        r"^\s*-+uje\d+-+",  # 分割线
    ]

    # 段落分割符
    PARAGRAPH_SEPARATORS = [
        r"\n\n+",  # 多个换行
        r"\n(?=[「『\"\"''])",  # 引号开头
    ]

    # 对话识别模式
    DIALOGUE_PATTERNS = [
        r'"([^"]+)"',  # 双引号对话
        r"'([^']+)'",  # 单引号对话
        r"「([^」]+)」",  # 中文引号
        r"『([^』]+)』",  # 中文双引号
        r"（([^）]+)）",  # 括号内容（可能是旁白或心理）
    ]

    # 括号注释模式（排版梗识别）
    BRACKET_NOTATION_PATTERNS = [
        r"（([^）]+)）",  # 圆括号
        r"【([^】]+)】",  # 方括号
        r"［([^］]+)］",  # 中文方括号
        r"〈([^〉]+)〉",  # 尖括号
    ]

    def __init__(
        self,
        chunk_size: int = 500,
        chunk_overlap: int = 50,
        semantic_threshold: float = 0.7
    ):
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.semantic_threshold = semantic_threshold
        self._compile_patterns()

    def _compile_patterns(self):
        """编译正则表达式"""
        self._scene_patterns = [re.compile(p, re.MULTILINE) for p in self.SCENE_MARKERS]
        self._paragraph_patterns = [re.compile(p) for p in self.PARAGRAPH_SEPARATORS]

    def chunk_text(self, text: str, chapter: int = 1) -> List[TextChunk]:
        """
        将文本切分为语义块

        Args:
            text: 原始文本
            chapter: 章节编号

        Returns:
            List[TextChunk]: 文本块列表
        """
        chunks = []
        current_pos = 0

        # 1. 先按自然段分割
        paragraphs = self._split_paragraphs(text)

        # 2. 合并为合适大小的块
        current_chunk_content = []
        current_chunk_start = 0
        current_chunk_size = 0

        for para in paragraphs:
            para_content = para["content"]
            para_size = len(para_content)

            # 如果单个段落就超过chunk_size，需要进一步分割
            if para_size > self.chunk_size * 1.5:
                # 先保存当前块
                if current_chunk_content:
                    chunks.append(self._create_chunk(
                        chunks, current_chunk_content, current_chunk_start, current_pos, chapter
                    ))

                # 分割长段落
                sub_chunks = self._split_long_paragraph(para, current_pos)
                chunks.extend(sub_chunks)

                current_chunk_content = []
                current_chunk_start = para["end"]
                current_pos = para["end"]
                continue

            # 如果添加这个段落会超过chunk_size，先保存当前块
            if current_chunk_size + para_size > self.chunk_size and current_chunk_content:
                chunks.append(self._create_chunk(
                    chunks, current_chunk_content, current_chunk_start, current_pos, chapter
                ))

                # 保留重叠部分
                overlap_text = self._get_overlap_content(current_chunk_content)
                current_chunk_content = [overlap_text] if overlap_text else []
                current_chunk_size = len(overlap_text) if overlap_text else 0
                current_chunk_start = current_pos - current_chunk_size

            current_chunk_content.append(para_content)
            current_chunk_size += para_size
            current_pos = para["end"]

        # 保存最后一个块
        if current_chunk_content:
            chunks.append(self._create_chunk(
                chunks, current_chunk_content, current_chunk_start, current_pos, chapter
            ))

        return chunks

    def _split_paragraphs(self, text: str) -> List[dict]:
        """按自然段分割文本"""
        paragraphs = []
        positions = [(m.start(), m.end()) for p in self._paragraph_patterns for m in p.finditer(text)]

        if not positions:
            return [{"content": text, "start": 0, "end": len(text)}]

        # 去重并排序
        positions = sorted(set(positions), key=lambda x: x[0])

        prev_end = 0
        for start, end in positions:
            if start > prev_end:
                para_text = text[prev_end:start].strip()
                if para_text:
                    paragraphs.append({
                        "content": para_text,
                        "start": prev_end,
                        "end": start
                    })
            prev_end = end

        # 最后一个段落
        if prev_end < len(text):
            para_text = text[prev_end:].strip()
            if para_text:
                paragraphs.append({
                    "content": para_text,
                    "start": prev_end,
                    "end": len(text)
                })

        return paragraphs

    def _split_long_paragraph(
        self,
        paragraph: dict,
        base_pos: int
    ) -> List[TextChunk]:
        """分割过长的段落"""
        chunks = []
        content = paragraph["content"]
        start = paragraph["start"]

        # 按句子分割
        sentences = self._split_sentences(content)

        current_content = []
        current_size = 0
        chunk_start = start

        for sent in sentences:
            sent_size = len(sent)
            if current_size + sent_size > self.chunk_size and current_content:
                chunk = TextChunk(
                    id=f"chunk_{len(chunks)}",
                    content="".join(current_content),
                    start_pos=chunk_start,
                    end_pos=chunk_start + sum(len(c) for c in current_content),
                    chapter=0,
                    chunk_type="long_paragraph",
                    metadata={"is_split": True}
                )
                chunks.append(chunk)

                # 重叠
                overlap = self._get_overlap_content(current_content)
                current_content = [overlap] if overlap else []
                current_size = len(overlap) if overlap else 0
                chunk_start = chunk.end_pos - current_size

            current_content.append(sent)
            current_size += sent_size

        if current_content:
            chunks.append(TextChunk(
                id=f"chunk_{len(chunks)}",
                content="".join(current_content),
                start_pos=chunk_start,
                end_pos=chunk_start + current_size,
                chapter=0,
                chunk_type="long_paragraph",
                metadata={"is_split": True}
            ))

        return chunks

    def _split_sentences(self, text: str) -> List[str]:
        """按句子分割"""
        # 简单的句子分割
        import re
        sentences = re.split(r'([。！？])', text)
        result = []
        for i in range(0, len(sentences) - 1, 2):
            sent = sentences[i] + sentences[i + 1]
            if sent.strip():
                result.append(sent)
        if sentences[-1].strip():
            result.append(sentences[-1])
        return result

    def _create_chunk(
        self,
        existing_chunks: List[TextChunk],
        contents: List[str],
        start_pos: int,
        end_pos: int,
        chapter: int
    ) -> TextChunk:
        """创建文本块"""
        full_content = "".join(contents)
        chunk_type = self._detect_chunk_type(full_content)

        return TextChunk(
            id=f"chunk_{len(existing_chunks)}",
            content=full_content,
            start_pos=start_pos,
            end_pos=end_pos,
            chapter=chapter,
            chunk_type=chunk_type,
            metadata=self._extract_metadata(full_content)
        )

    def _detect_chunk_type(self, content: str) -> str:
        """检测文本块类型"""
        # 检测是否为对话
        has_dialogue = any(re.search(p, content) for p in self.DIALOGUE_PATTERNS)

        # 检测是否为括号注释
        has_bracket = any(re.search(p, content) for p in self.BRACKET_NOTATION_PATTERNS)

        # 检测是否为场景描述
        is_description = content.startswith(("只见", "此时", "忽然", "忽然间", "突然"))

        if has_dialogue:
            return "dialogue"
        elif has_bracket:
            return "parenthetical"
        elif is_description:
            return "description"
        else:
            return "narrative"

    def _extract_metadata(self, content: str) -> dict:
        """提取元数据"""
        metadata = {
            "has_dialogue": any(re.search(p, content) for p in self.DIALOGUE_PATTERNS),
            "has_bracket_notation": any(re.search(p, content) for p in self.BRACKET_NOTATION_PATTERNS),
            "bracket_notations": self._extract_bracket_notations(content),
            "dialogue_lines": self._extract_dialogues(content),
            "emotion_markers": self._extract_emotion_markers(content),
        }
        return metadata

    def _extract_bracket_notations(self, content: str) -> List[dict]:
        """提取括号注释（排版梗识别）"""
        notations = []
        for pattern in self.BRACKET_NOTATION_PATTERNS:
            matches = re.finditer(pattern, content)
            for match in matches:
                notations.append({
                    "type": "bracket",
                    "content": match.group(1),
                    "position": match.start()
                })
        return notations

    def _extract_dialogues(self, content: str) -> List[dict]:
        """提取对话"""
        dialogues = []
        for pattern in self.DIALOGUE_PATTERNS:
            matches = re.finditer(pattern, content)
            for match in matches:
                dialogues.append({
                    "type": "dialogue",
                    "content": match.group(1),
                    "position": match.start()
                })
        return dialogues

    def _extract_emotion_markers(self, content: str) -> List[str]:
        """提取情绪标记"""
        emotion_words = [
            "震惊", "惊讶", "愤怒", "高兴", "悲伤", "恐惧",
            "感动", "心酸", "心疼", "无语", "尴尬", "无奈",
            "兴奋", "激动", "紧张", "担忧", "欣慰", "得意"
        ]
        markers = [w for w in emotion_words if w in content]
        return markers

    def _get_overlap_content(self, contents: List[str]) -> str:
        """获取重叠内容"""
        if not contents:
            return ""

        # 取最后一个块的内容
        last_content = contents[-1]

        # 返回最后chunk_overlap个字符
        if len(last_content) > self.chunk_overlap:
            return last_content[-self.chunk_overlap:]
        return last_content

    def detect_chapters(self, text: str) -> List[Tuple[int, int, str]]:
        """
        检测章节边界

        Returns:
            List[(start, end, title)]: 章节列表
        """
        chapters = []
        current_chapter_start = 0
        current_chapter_title = "序章"
        chapter_number = 1

        for pattern in self._scene_patterns:
            matches = list(pattern.finditer(text))
            if matches:
                for i, match in enumerate(matches):
                    if i > 0:
                        # 前一章结束位置
                        chapters.append((
                            current_chapter_start,
                            match.start(),
                            current_chapter_title
                        ))
                    current_chapter_start = match.start()
                    current_chapter_title = match.group().strip()
                    chapter_number += 1

        # 最后一章
        if current_chapter_start < len(text):
            chapters.append((
                current_chapter_start,
                len(text),
                current_chapter_title
            ))

        return chapters


# 全局切块器实例
default_chunker = SemanticChunker()
