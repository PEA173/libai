"""
异步任务 - 小说分析（极速批量版）
针对 200+ 本小说批量导入优化

两种模式：
- fast_mode=True（默认）：只做规则梗检测 + 章节摘要，200本200万字约 2-3 小时
- fast_mode=False：完整分析（梗+伏笔+张力），单本精细分析用
"""
from celery import Task
from celery.exceptions import SoftTimeLimitExceeded
from app.core.celery_app import celery_app
from app.services.chunker import default_chunker
from app.services.recognizer import default_recognizer
from app.services.foreshadowing import ForeshadowingDetector
from app.services.meme_pipeline import MemePipeline, analyze_text
from app.core.pipeline_config import settings
import logging
import time
import re
import gc
import json
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass, asdict
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger(__name__)


def _convert_path_for_wsl(file_path: str) -> str:
    """
    将 Windows 路径或相对路径转换为 WSL 绝对路径
    支持:
    - G:\\path\\to\\file.txt -> /mnt/g/path/to/file.txt
    - ./data/uploads/... -> /mnt/g/.../data/uploads/...
    """
    if not file_path:
        return file_path
    
    import os
    import re
    
    # 首先统一将所有反斜杠替换为正斜杠
    file_path = file_path.replace('\\', '/')
    
    # 如果已经是 Unix 绝对路径格式，直接返回
    if file_path.startswith('/mnt/'):
        return file_path
    
    # 处理 Windows 绝对路径 (G:/path)
    match = re.match(r'^([A-Za-z]):/(.*)$', file_path)
    if match:
        drive = match.group(1).lower()
        rest = match.group(2)
        return f"/mnt/{drive}/{rest}"
    
    # 处理相对路径 (./data/uploads/...)
    if file_path.startswith('./'):
        # 获取后端项目的绝对路径
        backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        # 转换为绝对路径
        abs_path = os.path.normpath(os.path.join(backend_dir, file_path))
        # 再次转换（如果是 Windows 格式）
        return _convert_path_for_wsl(abs_path)
    
    return file_path


# ==================== 中文数字转换（带缓存） ====================

_CHINESE_NUM_MAP = {
    '零': 0, '一': 1, '二': 2, '三': 3, '四': 4,
    '五': 5, '六': 6, '七': 7, '八': 8, '九': 9,
    '十': 10, '百': 100, '千': 1000, '万': 10000,
}
_chinese_num_cache: Dict[str, int] = {}


def chinese_to_int(s: str) -> int:
    if s in _chinese_num_cache:
        return _chinese_num_cache[s]
    if s.isdigit():
        result = int(s)
        _chinese_num_cache[s] = result
        return result
    result = 0
    temp = 0
    for char in s:
        if char in _CHINESE_NUM_MAP:
            val = _CHINESE_NUM_MAP[char]
            if val >= 10:
                if temp == 0:
                    temp = 1
                result += temp * val
                temp = 0
            else:
                temp = val
    result += temp
    _chinese_num_cache[s] = result
    return result


# ==================== 章节分割（单次正则扫描） ====================

_CHAPTER_PATTERN = re.compile(
    r"第([零一二三四五六七八九十百千\d]+)章[：:\s]*(.+)?"
    r"|第([零一二三四五六七八九十百千\d]+)节[：:\s]*(.+)?"
    r"|Chapter\s+(\d+)[：:\s]*(.+)?",
    re.MULTILINE | re.IGNORECASE
)
_FALLBACK_SPLIT_SIZE = 3000


def detect_chapters(content: str) -> List[tuple]:
    """检测章节 — 单次正则扫描"""
    positions = []
    for match in _CHAPTER_PATTERN.finditer(content):
        if match.group(1):
            num_str = match.group(1)
            title = (match.group(2) or '').strip() or f'第{num_str}章'
        elif match.group(3):
            num_str = match.group(3)
            title = (match.group(4) or '').strip() or f'第{num_str}节'
        elif match.group(5):
            num_str = match.group(5)
            title = (match.group(6) or '').strip() or f'Chapter {num_str}'
        else:
            continue
        try:
            chapter_num = chinese_to_int(num_str)
        except (ValueError, IndexError):
            chapter_num = len(positions) + 1
        positions.append((match.start(), chapter_num, title))

    if not positions:
        chapters = []
        for i in range(0, len(content), _FALLBACK_SPLIT_SIZE):
            chapters.append((i // _FALLBACK_SPLIT_SIZE + 1, content[i:i + _FALLBACK_SPLIT_SIZE], f"第{i // _FALLBACK_SPLIT_SIZE + 1}部分"))
        return chapters

    positions.sort(key=lambda x: x[0])
    chapters = []
    for idx, (start, num, title) in enumerate(positions):
        end = positions[idx + 1][0] if idx + 1 < len(positions) else len(content)
        chapter_content = content[start:end].strip()
        if chapter_content:
            chapters.append((num, chapter_content, title))
    return chapters


# ==================== 章节分析函数 ====================

def _analyze_chapter_fast(chapter_data: Tuple[int, str, str], confidence_threshold: float) -> Dict:
    """
    极速模式 — 只做规则梗检测 + 基础统计
    不调用 LLM、不做伏笔追踪、不做张力曲线
    速度：比完整模式快 5-10 倍
    """
    chapter_num, chapter_content, chapter_title = chapter_data
    word_count = len(chapter_content)

    # 只做规则轨梗检测（纯正则，不调 LLM）
    tropes = []
    try:
        # 直接调用规则轨，跳过语义轨
        raw_tropes = default_recognizer._rule_track_scan(chapter_content, chapter_content)
        for trope in raw_tropes:
            if trope.confidence >= confidence_threshold:
                tropes.append({
                    "name": trope.name,
                    "category": trope.category,
                    "carrier": trope.carrier,
                    "source": trope.source,
                    "function": trope.function,
                    "confidence": round(trope.confidence, 3),
                    "evidence": trope.evidence,
                    "chapter": chapter_num,
                    "context": (trope.context or '')[:150],
                    "chunk_type": "narrative",
                })
    except Exception as e:
        logger.warning(f"Fast analysis failed for chapter {chapter_num}: {e}")

    # 简要摘要（前 100 字）
    summary = chapter_content[:100].strip()
    if tropes:
        summary += f"\n梗: {', '.join(set(t['name'] for t in tropes[:3]))}"

    return {
        "chapter_num": chapter_num,
        "chapter_title": chapter_title,
        "tropes": tropes,
        "summary": summary,
        "tension": 50,  # 极速模式不计算张力
        "word_count": word_count,
    }


def _analyze_chapter_full(chapter_data: Tuple[int, str, str], confidence_threshold: float) -> Dict:
    """
    完整模式 — 规则+语义双轨梗检测 + 张力评估
    用于单本精细分析
    """
    chapter_num, chapter_content, chapter_title = chapter_data
    word_count = len(chapter_content)

    chunks = default_chunker.chunk_text(chapter_content, chapter_num)
    tropes = []

    for chunk in chunks:
        try:
            chunk_tropes = default_recognizer.detect(chunk.content, chunk.content)
            for trope in chunk_tropes:
                if trope.confidence >= confidence_threshold:
                    tropes.append({
                        "name": trope.name,
                        "category": trope.category,
                        "carrier": trope.carrier,
                        "source": trope.source,
                        "function": trope.function,
                        "confidence": round(trope.confidence, 3),
                        "evidence": trope.evidence,
                        "chapter": chapter_num,
                        "position_start": chunk.start_pos + trope.position_start,
                        "position_end": chunk.start_pos + trope.position_end,
                        "context": trope.context,
                        "chunk_type": chunk.chunk_type,
                    })
        except Exception as e:
            logger.warning(f"Chunk analysis failed in chapter {chapter_num}: {e}")

    # 使用多维客观指标分析张力（避免单凭梗数量硬加分）
    from app.services.creative_engine import tension_analyzer
    tension_pt = tension_analyzer.analyze_chapter_tension(chapter_content, tropes)
    chapter_tension = tension_pt.tension

    summary = chapter_content[:200].strip()
    if tropes:
        summary += f"\n\n本章涉及梗: {', '.join(set(t['name'] for t in tropes[:5]))}"

    return {
        "chapter_num": chapter_num,
        "chapter_title": chapter_title,
        "tropes": tropes,
        "summary": summary,
        "tension": chapter_tension,
        "word_count": word_count,
    }


# ==================== 进度数据类 ====================

@dataclass
class AnalysisProgress:
    task_id: str
    status: str
    progress: float
    current_step: str
    processed_chapters: int
    total_chapters: int
    detected_tropes: int
    mode: str = "fast"  # fast | full
    error_message: Optional[str] = None


class NovelAnalysisTask(Task):
    def on_success(self, retval, task_id, args, kwargs):
        logger.info(f"任务 {task_id} 成功完成")
        self.update_state(state="SUCCESS", meta={"status": "completed", "progress": 100})

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        logger.error(f"任务 {task_id} 失败: {exc}")
        self.update_state(state="FAILURE", meta={"status": "failed", "error": str(exc)})

    def on_retry(self, exc, task_id, args, kwargs, einfo):
        logger.warning(f"任务 {task_id} 重试: {exc}")


# ==================== 主分析任务 ====================

@celery_app.task(
    bind=True,
    base=NovelAnalysisTask,
    name="app.tasks.analyze_novel.analyze_novel",
    max_retries=2,
    default_retry_delay=30,
)
def analyze_novel(
    self,
    file_path: str,
    novel_id: str,
    analysis_id: str,
    options: Optional[Dict] = None
) -> Dict:
    """
    分析单本小说

    options:
        fast_mode: bool = True  — 极速模式（只规则梗检测，不调 LLM）
    """
    start_time = time.time()
    options = options or {}
    fast_mode = options.get("fast_mode", True)  # 默认极速模式
    confidence_threshold = settings.TROPE_CONFIDENCE_THRESHOLD
    analyze_fn = _analyze_chapter_fast if fast_mode else _analyze_chapter_full
    mode_label = "极速模式" if fast_mode else "完整模式"

    try:
        # 转换路径以支持 WSL
        file_path = _convert_path_for_wsl(file_path)
        logger.info(f"分析文件: {file_path}")
        
        # ===== 读取文件 (5%) =====
        self.update_state(state="PROCESSING", meta=asdict(AnalysisProgress(
            task_id=self.request.id, status="processing", progress=5,
            current_step=f"读取文件 [{mode_label}]", processed_chapters=0,
            total_chapters=0, detected_tropes=0, mode="fast" if fast_mode else "full"
        )))

        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        word_count = len(content)
        logger.info(f"[{mode_label}] 读取完成: {word_count} 字")

        # ===== 章节分割 (10%) =====
        chapters = detect_chapters(content)
        total_chapters = len(chapters)

        # 立即释放原始文本
        del content
        gc.collect()

        logger.info(f"[{mode_label}] {total_chapters} 个章节")

        # ===== 并行分析章节 (10%-85%) =====
        max_workers = min(settings.MAX_WORKERS, max(1, total_chapters // 5))
        if total_chapters < 20:
            max_workers = 1

        all_tropes = []
        chapter_summaries = []
        completed_count = 0
        last_progress = 10

        if max_workers > 1:
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {
                    executor.submit(analyze_fn, ch, confidence_threshold): ch[0]
                    for ch in chapters
                }
                for future in as_completed(futures):
                    try:
                        result = future.result()
                        all_tropes.extend(result["tropes"])
                        chapter_summaries.append({
                            "chapter": result["chapter_num"],
                            "title": result["chapter_title"],
                            "word_count": result["word_count"],
                            "trope_count": len(result["tropes"]),
                            "summary": result["summary"],
                            "tension": result["tension"],
                        })
                    except Exception as e:
                        logger.error(f"章节分析失败: {e}")
                    completed_count += 1
                    new_progress = 10 + int(completed_count / total_chapters * 75)
                    if new_progress - last_progress >= 5 or completed_count == total_chapters:
                        self.update_state(state="PROCESSING", meta=asdict(AnalysisProgress(
                            task_id=self.request.id, status="processing", progress=new_progress,
                            current_step=f"分析章节 {completed_count}/{total_chapters}",
                            processed_chapters=completed_count, total_chapters=total_chapters,
                            detected_tropes=len(all_tropes), mode="fast" if fast_mode else "full"
                        )))
                        last_progress = new_progress
        else:
            for ch in chapters:
                try:
                    result = analyze_fn(ch, confidence_threshold)
                    all_tropes.extend(result["tropes"])
                    chapter_summaries.append({
                        "chapter": result["chapter_num"], "title": result["chapter_title"],
                        "word_count": result["word_count"], "trope_count": len(result["tropes"]),
                        "summary": result["summary"], "tension": result["tension"],
                    })
                except Exception as e:
                    logger.error(f"章节分析失败: {e}")
                completed_count += 1
                new_progress = 10 + int(completed_count / total_chapters * 75)
                if new_progress - last_progress >= 5 or completed_count == total_chapters:
                    self.update_state(state="PROCESSING", meta=asdict(AnalysisProgress(
                        task_id=self.request.id, status="processing", progress=new_progress,
                        current_step=f"分析章节 {completed_count}/{total_chapters}",
                        processed_chapters=completed_count, total_chapters=total_chapters,
                        detected_tropes=len(all_tropes), mode="fast" if fast_mode else "full"
                    )))
                    last_progress = new_progress

        # ===== 新梗库管线分析 (85%-90%) =====
        meme_pipeline_result = {}
        try:
            self.update_state(state="PROCESSING", meta=asdict(AnalysisProgress(
                task_id=self.request.id, status="processing", progress=85,
                current_step="全量梗库分析", processed_chapters=total_chapters,
                total_chapters=total_chapters, detected_tropes=len(all_tropes), mode="fast" if fast_mode else "full"
            )))
            
            # 重新读取内容用于新管线分析
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                full_content = f.read()
            
            # 使用新的 MemePipeline 进行分析
            pipeline = MemePipeline()
            meme_result = pipeline.analyze_novel(full_content, novel_id)
            
            # 转换 MemeInstance 为可序列化的字典
            meme_pipeline_result = {
                "total_chunks": meme_result["total_chunks"],
                "memes_count": len(meme_result["memes"]),
                "statistics": meme_result["statistics"],
                "technique_cards": [
                    {
                        "name": card.name,
                        "category": card.category,
                        "abstract_pattern": card.abstract_pattern,
                        "typical_triggers": card.typical_triggers,
                        "emotional_arc": card.emotional_arc,
                        "usage_frequency": card.usage_frequency,
                        "source_examples": card.source_examples
                    }
                    for card in meme_result["technique_cards"]
                ],
                "memes": [
                    {
                        "meme_name": m.meme_name,
                        "category": m.category,
                        "trigger_condition": m.trigger_condition,
                        "emotional_curve": m.emotional_curve,
                        "cliché_level": m.cliché_level,
                        "text_evidence": m.text_evidence[:100],  # 限制长度
                        "source_location": m.source_location,
                        "confidence": m.confidence,
                        "engine": m.engine
                    }
                    for m in meme_result["memes"][:100]  # 限制返回数量
                ]
            }
            
            del full_content
            gc.collect()
            logger.info(f"全量梗库分析完成: {meme_pipeline_result['memes_count']} 个梗实例")
            
        except Exception as e:
            logger.warning(f"全量梗库分析失败: {e}")
            import traceback
            traceback.print_exc()

        # ===== 后处理（仅完整模式）(90%-95%) =====
        plot_threads = []
        thread_tracker_dict = {}
        foreshadow_stats = {"total_threads": 0, "closed_threads": 0, "active_threads": 0, "long_threads": 0}

        if not fast_mode:
            self.update_state(state="PROCESSING", meta=asdict(AnalysisProgress(
                task_id=self.request.id, status="processing", progress=92,
                current_step="伏笔追踪", processed_chapters=total_chapters,
                total_chapters=total_chapters, detected_tropes=len(all_tropes), mode="full"
            )))
            try:
                chapters_for_tracking = chapters[:50] if len(chapters) > 50 else chapters
                detector = ForeshadowingDetector()
                foreshadowing_results = detector.detect_foreshadowing(chapters_for_tracking)
                tracker = detector.build_thread_tracker(chapters_for_tracking, novel_id)
                thread_tracker_dict = tracker.to_dict()
                foreshadow_stats = {
                    "total_threads": len(tracker.threads),
                    "closed_threads": len([t for t in tracker.threads.values() if t.is_closed]),
                    "active_threads": len([t for t in tracker.threads.values() if t.is_active]),
                    "long_threads": len([t for t in tracker.threads.values() if t.chapter_span >= 20]),
                }
            except Exception as e:
                logger.warning(f"伏笔追踪失败: {e}")

        # ===== 生成报告 (95%) =====
        elapsed = time.time() - start_time

        # 梗统计（聚合所有小说时用）
        tropes_by_category = {}
        tropes_by_function = {"light": 0, "mood": 0, "framework": 0}
        for t in all_tropes:
            tropes_by_category[t["category"]] = tropes_by_category.get(t["category"], 0) + 1
            func = t.get("function", "light")
            if func in tropes_by_function:
                tropes_by_function[func] += 1

        # 张力曲线（极速模式用默认值 50）
        tension_curve = [{"chapter": cs["chapter"], "tension": cs["tension"]} for cs in chapter_summaries]

        result = {
            "novel_id": novel_id,
            "analysis_id": analysis_id,
            "status": "completed",
            "mode": "fast" if fast_mode else "full",
            "word_count": word_count,
            "chapter_count": total_chapters,
            "detected_tropes": all_tropes,
            "tropes_by_category": tropes_by_category,
            "tropes_by_function": tropes_by_function,
            "chapter_summaries": chapter_summaries,
            "tension_curve": tension_curve,
            "plot_threads": plot_threads,
            "thread_tracker": thread_tracker_dict,
            "foreshadowing_stats": foreshadow_stats,
            "processing_time": round(elapsed, 2),
            "meme_pipeline": meme_pipeline_result,  # 新梗库分析结果
        }

        del all_tropes
        gc.collect()

        logger.info(f"[{mode_label}] 完成: {novel_id}, {len(result['detected_tropes'])}梗, {elapsed:.1f}s")

        self.update_state(state="PROCESSING", meta=asdict(AnalysisProgress(
            task_id=self.request.id, status="completed", progress=100,
            current_step="分析完成", processed_chapters=total_chapters,
            total_chapters=total_chapters, detected_tropes=len(result['detected_tropes']),
            mode="fast" if fast_mode else "full"
        )))

        return result

    except SoftTimeLimitExceeded:
        logger.error(f"任务超时: {self.request.id}")
        raise
    except Exception as e:
        logger.error(f"任务失败: {self.request.id}, {e}")
        raise self.retry(exc=e)
