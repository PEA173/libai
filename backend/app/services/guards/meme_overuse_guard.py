"""
Guard 梗过度检测 - 检测文本中梗密度过高和连续无梗章节问题
"""

import re
from typing import Dict, List, Any, Optional
from dataclasses import dataclass, field


@dataclass
class GuardResult:
    """梗过度检测结果"""
    passed: bool
    warnings: List[str] = field(default_factory=list)
    density: float = 0.0
    flat_chapters: int = 0


class MemeOveruseGuard:
    """
    梗过度检测 Guard

    检测维度：
    1. 梗密度：每千字中梗的数量，超过阈值报警
    2. 连续无梗章节数：检测连续多少章节没有使用梗
    """

    # 梗检测正则模式（复用 meme_pipeline.py 中的部分模式）
    MEME_PATTERNS = [
        # 符号梗
        r'[（\(][即答|震声|划掉|大雾|才怪|指.*?|.*?][\)）]',
        r'~~.*?~~',
        r'[!！?？]{3,}',
        r'【.*?】',
        # 经典网文梗
        r'三十年河东',
        r'莫欺少年穷',
        r'退婚',
        r'休书',
        # 生理套路梗
        r'倒吸一口凉气',
        r'虎躯一震',
        r'瞳孔一缩',
        r'倒吸一口冷气',
        # 迪化流
        r'深不可测',
        r'定有深意',
        # 系统流
        r'叮！',
        r'系统提示',
        r'任务完成',
        # 打脸流
        r'真香',
        r'跪舔',
        # 网络热梗
        r'疯狂星期四',
        r'小卡拉米',
        r'绝绝子',
        r'yyds',
        # 捡漏流
        r'破铜烂铁',
        r'不识货',
        # 重复强调
        r'(.{1,4})\1{2,}',
    ]

    # 密度阈值：每千字超过 3 个梗报警
    DENSITY_THRESHOLD = 3.0

    # 连续无梗章节阈值：超过 5 章无梗报警
    FLAT_CHAPTER_THRESHOLD = 5

    def __init__(self):
        self.compiled_patterns = [re.compile(p) for p in self.MEME_PATTERNS]

    def _count_memes(self, text: str) -> int:
        """统计文本中梗的数量"""
        total = 0
        for pattern in self.compiled_patterns:
            matches = pattern.findall(text)
            if matches:
                # 对于分组匹配的结果，可能需要展平
                if isinstance(matches, list) and matches:
                    if isinstance(matches[0], tuple):
                        total += sum(1 for m in matches if any(m))
                    else:
                        total += len(matches)
        return total

    def check(
        self,
        text: str,
        stage: Optional[str] = None,
        chapter_history: Optional[List[str]] = None,
    ) -> GuardResult:
        """
        检测梗过度使用情况

        Args:
            text: 当前章节文本内容
            stage: 创作阶段 (draft/standard/submission)
            chapter_history: 最近章节文本列表（用于检测连续无梗）

        Returns:
            GuardResult 检测结果
        """
        warnings = []

        # 1. 计算梗密度
        text_length = len(text) if text else 0
        meme_count = self._count_memes(text) if text else 0
        density = (meme_count / (text_length / 1000)) if text_length > 0 else 0.0

        if density > self.DENSITY_THRESHOLD:
            warnings.append(
                f"梗密度过高: {density:.1f} 个/千字 (阈值: {self.DENSITY_THRESHOLD} 个/千字)，"
                f"当前检测到 {meme_count} 个梗，共 {text_length} 字。"
                f"建议适当减少梗的使用，避免读者审美疲劳。"
            )

        # 2. 检测连续无梗章节
        flat_chapters = 0
        if chapter_history:
            # 从最近章节倒序检查
            for ch_text in reversed(chapter_history):
                if self._count_memes(ch_text) == 0:
                    flat_chapters += 1
                else:
                    break

        if flat_chapters >= self.FLAT_CHAPTER_THRESHOLD:
            warnings.append(
                f"连续 {flat_chapters} 章未使用任何梗 (阈值: {self.FLAT_CHAPTER_THRESHOLD} 章)，"
                f"建议适当插入梗元素以保持读者兴趣。"
            )

        # 3. 根据阶段调整阈值
        passed = len(warnings) == 0
        if stage == "draft":
            # 初稿阶段放宽要求
            passed = density <= self.DENSITY_THRESHOLD * 1.5 and flat_chapters <= self.FLAT_CHAPTER_THRESHOLD * 2
        elif stage == "submission":
            # 发布前严格检查
            passed = density <= self.DENSITY_THRESHOLD * 0.8 and flat_chapters <= self.FLAT_CHAPTER_THRESHOLD

        return GuardResult(
            passed=passed,
            warnings=warnings,
            density=round(density, 2),
            flat_chapters=flat_chapters,
        )


def run_meme_overuse_check(
    text: str,
    chapter_no: int = 1,
    chapter_history: Optional[List[str]] = None,
    stage: Optional[str] = None,
) -> Dict[str, Any]:
    """
    运行梗过度检测（兼容 Guard 注册中心接口）

    Args:
        text: 章节文本内容
        chapter_no: 章节号
        chapter_history: 最近章节文本列表
        stage: 创作阶段

    Returns:
        Guard 标准格式检测报告
    """
    guard = MemeOveruseGuard()
    result = guard.check(text, stage=stage, chapter_history=chapter_history)

    findings = []
    for warning in result.warnings:
        findings.append({
            "level": "warning",
            "category": "meme_overuse",
            "message": warning,
        })

    # 如果没有警告，给出信息提示
    if not findings:
        findings.append({
            "level": "info",
            "category": "meme_overuse",
            "message": f"梗密度正常: {result.density:.1f} 个/千字，连续无梗章节: {result.flat_chapters} 章",
        })

    # 计算得分
    score = 100
    if result.density > MemeOveruseGuard.DENSITY_THRESHOLD:
        score -= min(30, int((result.density - MemeOveruseGuard.DENSITY_THRESHOLD) * 10))
    if result.flat_chapters >= MemeOveruseGuard.FLAT_CHAPTER_THRESHOLD:
        score -= min(20, result.flat_chapters * 4)
    score = max(0, score)

    status = "pass" if result.passed else "warning"

    return {
        "guard": "meme_overuse",
        "status": status,
        "score": score,
        "max_score": 100,
        "findings": findings,
        "metrics": {
            "density": result.density,
            "flat_chapters": result.flat_chapters,
            "threshold_density": MemeOveruseGuard.DENSITY_THRESHOLD,
            "threshold_flat": MemeOveruseGuard.FLAT_CHAPTER_THRESHOLD,
        },
        "summary": f"梗过度检测: {status.upper()} (密度 {result.density:.1f}/千字, 连续无梗 {result.flat_chapters} 章)",
    }
