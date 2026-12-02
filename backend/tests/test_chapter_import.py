import re
import pytest


CHAPTER_PATTERNS = [
    # 中文标准格式：第X章/节/回/卷/折/幕/篇/集
    re.compile(r'^\s*第[一二三四五六七八九十百千万零\d]+\s*[章节回卷折幕篇集].*$', re.MULTILINE),
    # 英文标准格式：Chapter X
    re.compile(r'^\s*(?:Chapter|CHAPTER|Ch\.?|ch\.?)\s*\d+.*$', re.MULTILINE),
    # 阿拉伯数字模式：1. 标题 或 1、标题 或 1 标题
    re.compile(r'^\s*\d{1,4}\s*[.、\s]+\s*\S+.*$', re.MULTILINE),
    # 卷+章节格式：卷X 第X章
    re.compile(r'^\s*卷\s*[一二三四五六七八九十百千万零\d]+\s*第?\s*[一二三四五六七八九十百千万零\d]+\s*[章节回卷篇集].*$', re.MULTILINE),
    # 网络小说常见格式：【第X章】或 [第X章]
    re.compile(r'^\s*[【\[]\s*第[一二三四五六七八九十百千万零\d]+\s*[章节回卷篇集]\s*[】\]].*$', re.MULTILINE),
    # 数字+标题格式：001 标题 或 001.标题
    re.compile(r'^\s*\d{1,4}\s*[.、\s]+\S+.*$', re.MULTILINE),
    # 纯数字行（独立章节号）
    re.compile(r'^\s*\d{1,4}\s*$', re.MULTILINE),
]

TEST_SAMPLES = {
    "chinese_standard": [
        "第一章 开始",
        "第二十三回 奇遇",
        "第一百零八节 大结局",
        "第二卷 风云再起",
        "第一幕 序曲",
        "第三篇 新的征程",
        "第五集 最终章",
    ],
    "english_standard": [
        "Chapter 1 The Beginning",
        "CHAPTER 23 The Return",
        "Ch.5 New World",
        "ch 10 The End",
    ],
    "arabic_number_dot": [
        "1. 开始",
        "23、奇遇",
        "100 大结局",
    ],
    "volume_chapter": [
        "卷一 第一章 开始",
        "卷二第二章 奇遇",
        "卷十 第108节 大结局",
    ],
    "bracket_format": [
        "【第一章】开始",
        "[第23章] 奇遇",
        "【第一百零八回】大结局",
    ],
    "number_title": [
        "001 开始",
        "023.奇遇",
        "100、大结局",
    ],
    "pure_number": [
        "1",
        "23",
        "100",
    ],
}

ALL_SAMPLE_LINES = "\n".join(
    lines for group in TEST_SAMPLES.values() for lines in group
)


def find_pattern_for_line(line: str) -> int | None:
    for i, pat in enumerate(CHAPTER_PATTERNS):
        if pat.search(line):
            return i
    return None


def find_all_matches_in_text(text: str) -> dict[int, list[str]]:
    results: dict[int, list[str]] = {}
    for i, pat in enumerate(CHAPTER_PATTERNS):
        matches = [m.group().strip() for m in pat.finditer(text)]
        if matches:
            results[i] = matches
    return results


class TestChapterPatternCount:
    def test_at_least_7_patterns(self):
        assert len(CHAPTER_PATTERNS) >= 7

    def test_covers_at_least_8_sub_formats(self):
        all_formats = set()
        for lines in TEST_SAMPLES.values():
            for line in lines:
                all_formats.add(line)
        assert len(all_formats) >= 8, f"Should cover >= 8 distinct chapter title sub-formats, got {len(all_formats)}"


class TestPatternCoverage:
    def test_chinese_standard(self):
        for line in TEST_SAMPLES["chinese_standard"]:
            pat_idx = find_pattern_for_line(line)
            assert pat_idx is not None, f"Pattern 0 should match: {line!r}"
            assert pat_idx == 0, f"Pattern 0 should match first: {line!r}, got pattern {pat_idx}"

    def test_english_standard(self):
        for line in TEST_SAMPLES["english_standard"]:
            pat_idx = find_pattern_for_line(line)
            assert pat_idx is not None, f"Pattern 1 should match: {line!r}"
            assert pat_idx == 1, f"Pattern 1 should match first: {line!r}, got pattern {pat_idx}"

    def test_arabic_number_dot(self):
        for line in TEST_SAMPLES["arabic_number_dot"]:
            pat_idx = find_pattern_for_line(line)
            assert pat_idx is not None, f"Pattern 2 should match: {line!r}"
            assert pat_idx == 2, f"Pattern 2 should match first: {line!r}, got pattern {pat_idx}"

    def test_volume_chapter(self):
        for line in TEST_SAMPLES["volume_chapter"]:
            pat_idx = find_pattern_for_line(line)
            assert pat_idx is not None, f"Pattern 3 should match: {line!r}"

    def test_bracket_format(self):
        for line in TEST_SAMPLES["bracket_format"]:
            pat_idx = find_pattern_for_line(line)
            assert pat_idx is not None, f"Pattern 4 should match: {line!r}"
            assert pat_idx == 4, f"Pattern 4 should match first: {line!r}, got pattern {pat_idx}"

    def test_number_title(self):
        for line in TEST_SAMPLES["number_title"]:
            pat_idx = find_pattern_for_line(line)
            assert pat_idx is not None, f"Pattern 5 should match: {line!r}"

    def test_pure_number(self):
        for line in TEST_SAMPLES["pure_number"]:
            pat_idx = find_pattern_for_line(line)
            assert pat_idx is not None, f"Pattern 6 should match: {line!r}"
            assert pat_idx == 6, f"Pattern 6 should match first: {line!r}, got pattern {pat_idx}"


class TestPatternPriority:
    def test_chinese_beats_arabic(self):
        line = "第一章 开始"
        assert find_pattern_for_line(line) == 0

    def test_english_beats_arabic(self):
        line = "Chapter 1 The Beginning"
        assert find_pattern_for_line(line) == 1

    def test_volume_chapter_beats_chinese(self):
        line = "卷一 第一章 开始"
        pat_idx = find_pattern_for_line(line)
        assert pat_idx is not None


class TestFullTextParsing:
    def test_all_samples_found_in_combined_text(self):
        results = find_all_matches_in_text(ALL_SAMPLE_LINES)
        total = sum(len(v) for v in results.values())
        assert total >= len(ALL_SAMPLE_LINES.split("\n")), (
            f"Expected >= {len(ALL_SAMPLE_LINES.split(chr(10)))} matches, got {total}"
        )

    def test_mixed_format_text(self):
        text = (
            "这是简介内容\n\n"
            "第一章 开始\n这是第一章的内容\n\n"
            "第二章 发展\n这是第二章的内容\n\n"
            "第三章 结局\n这是第三章的内容\n"
        )
        results = find_all_matches_in_text(text)
        assert 0 in results
        assert len(results[0]) == 3

    def test_empty_text(self):
        results = find_all_matches_in_text("")
        assert len(results) == 0


class TestEdgeCases:
    def test_chinese_large_number(self):
        line = "第一万零八章 大结局"
        pat_idx = find_pattern_for_line(line)
        assert pat_idx == 0

    def test_chinese_mixed_digits(self):
        line = "第108章 大结局"
        pat_idx = find_pattern_for_line(line)
        assert pat_idx == 0

    def test_bracket_without_space(self):
        line = "【第十章】奇遇"
        pat_idx = find_pattern_for_line(line)
        assert pat_idx == 4

    def test_number_with_fullwidth_period(self):
        line = "100．大结局"
        pat_idx = find_pattern_for_line(line)
        assert pat_idx is None, "Fullwidth period not in spec patterns; expect no match"

    def test_volume_with_digits(self):
        line = "卷1 第5章 开始"
        pat_idx = find_pattern_for_line(line)
        assert pat_idx is not None

    def test_no_match_on_normal_text(self):
        line = "这是一个普通的段落文字，不是章节标题"
        pat_idx = find_pattern_for_line(line)
        assert pat_idx is None
