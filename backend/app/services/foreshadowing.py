"""
伏笔识别算法 (Foreshadowing Detector)
从章节时序数据中识别"引入-铺垫-回收"闭环

核心思路:
1. 实体追踪: 追踪道具/人物/冲突在各章节的出现
2. 状态变化检测: 检测实体的状态转变
3. 闭环识别: 判断是否形成了完整的伏笔回收
"""
import re
import uuid
import logging
from typing import List, Dict, Optional, Tuple, Set
from dataclasses import dataclass, field, asdict

from app.services.thread_tracker import (
    ThreadTracker, ThreadType, ThreadStatus,
    ThreadCheckpoint, PlotThread
)

logger = logging.getLogger(__name__)


@dataclass
class EntityOccurrence:
    """实体出现记录"""
    entity_name: str
    chapter: int
    context: str
    status_hint: str = ""  # introduced/mentioned/changed/resolved
    importance: float = 0.5


@dataclass
class ForeshadowingResult:
    """伏笔识别结果"""
    name: str
    thread_type: str
    confidence: float
    first_chapter: int
    last_chapter: int
    chapter_span: int
    status: str  # open/closing/closed
    checkpoints: List[Dict]
    description: str = ""
    recovery_hint: str = ""  # 回收建议


class ForeshadowingDetector:
    """
    伏笔识别器

    从小说的章节时序数据中自动识别伏笔线索，
    检测"草蛇灰线"式的长线伏笔和因果闭环。
    """

    # 道具引入模式（不起眼的小物件首次出现）
    ITEM_INTRO_PATTERNS = [
        r"(捡到|发现|得到|获得|买下|收到)([一 个块枚枚颗把张片把只根枚条柄枚枚枚枚])?(.{2,8})",
        r"(.{2,8})(从.*?(里面|口袋|怀里|手中|包中)(拿|掏|摸|取)出)",
        r"(路边|街角|地摊|小店|废品)(.*?)(买|捡|淘)(.{2,8})",
        r"(.{2,8})看起来(不起眼|破旧|普通|没什么特别|毫不起眼)",
    ]

    # 道具状态变化模式
    ITEM_CHANGE_PATTERNS = [
        r"(.{2,8})(突然|忽然|竟然|莫名)(发热|发光|震动|嗡鸣|异动)",
        r"(.{2,8})(上面|表面|内部)(出现了|浮现出|显露出)(.{2,10})",
        r"(发现|注意到|察觉到)(.{2,8})(和之前|变了|不同|不一样)",
    ]

    # 道具回收模式（伏笔完成闭环）
    ITEM_RESOLVE_PATTERNS = [
        r"(.{2,8})(挡住|挡下了|化解了|抵消了|吸收了)(.{2,15})",
        r"(原来|原来如此|难怪|怪不得)(.{2,8})(竟然|居然|就是)(.{2,15})",
        r"(.{2,8})(救了|保住了|帮助了|拯救了)(.{2,10})(一命|性命|生命)",
        r"(恍然大悟|猛然想起|突然想起)(.{2,8})",
    ]

    # 人物线索模式
    CHARACTER_INTRO_PATTERNS = [
        r"(一个|一位|有个)(.{2,6})(老人|老者|少年|少女|小孩|僧人|道士|乞丐)",
        r"(神秘|奇怪|古怪|诡异)(.{2,6})(人|男子|女子|老者|少年)",
        r"(路人|旁观者|围观者|看客)(.{2,6})(说了一句|笑了笑|摇了摇头)",
    ]

    # 人物身份揭露模式
    CHARACTER_REVEAL_PATTERNS = [
        r"(原来|没想到|竟然)(.{2,6})(就是|竟然是|居然是)(.{2,10})",
        r"(身份|真实身份|真正面目)(是|竟然是|居然是)(.{2,15})",
        r"(隐藏|伪装|假扮)(了?)(.{2,15})(多年|许久|这么久)",
    ]

    # 冲突/悬念引入模式
    CONFLICT_INTRO_PATTERNS = [
        r"(秘密|谜团|疑团|谜题)(.{2,15})",
        r"(为什么|怎么会|究竟)(.{2,15})\？",
        r"(没有人知道|谁也不知道|无人知晓)(.{2,15})",
        r"(奇怪|蹊跷|不对劲|反常)(的是|的是)",
    ]

    # 冲突解决模式
    CONFLICT_RESOLVE_PATTERNS = [
        r"(真相|秘密|谜底)(终于|终于|终于)(大白|揭开|解开|曝光)",
        r"(原来一切|所有的一切)(都是|都是)(.{2,15})",
        r"(终于|总算)(明白|理解|知道|清楚)(了)",
    ]

    def __init__(self):
        self._compile_patterns()

    def _compile_patterns(self):
        """编译正则表达式"""
        self._item_intro = [re.compile(p) for p in self.ITEM_INTRO_PATTERNS]
        self._item_change = [re.compile(p) for p in self.ITEM_CHANGE_PATTERNS]
        self._item_resolve = [re.compile(p) for p in self.ITEM_RESOLVE_PATTERNS]
        self._char_intro = [re.compile(p) for p in self.CHARACTER_INTRO_PATTERNS]
        self._char_reveal = [re.compile(p) for p in self.CHARACTER_REVEAL_PATTERNS]
        self._conflict_intro = [re.compile(p) for p in self.CONFLICT_INTRO_PATTERNS]
        self._conflict_resolve = [re.compile(p) for p in self.CONFLICT_RESOLVE_PATTERNS]

    def detect_foreshadowing(
        self,
        chapters: List[Tuple[int, str, str]],
    ) -> List[ForeshadowingResult]:
        """
        从章节列表中识别伏笔

        Args:
            chapters: [(chapter_num, content, title), ...]

        Returns:
            List[ForeshadowingResult]: 识别到的伏笔列表
        """
        # 1. 实体追踪：收集所有实体在各章节的出现
        entity_timeline = self._track_entities(chapters)

        # 2. 识别伏笔闭环
        foreshadowings = self._identify_closed_loops(entity_timeline, chapters)

        # 3. 识别未回收的伏笔（开放线索）
        open_threads = self._identify_open_threads(entity_timeline, chapters)
        foreshadowings.extend(open_threads)

        # 按置信度排序
        foreshadowings.sort(key=lambda x: x.confidence, reverse=True)

        logger.info(f"识别到 {len(foreshadowings)} 条伏笔线索")
        return foreshadowings

    def _track_entities(
        self,
        chapters: List[Tuple[int, str, str]]
    ) -> Dict[str, List[EntityOccurrence]]:
        """
        追踪实体在各章节的出现

        Returns:
            Dict[entity_name, List[EntityOccurrence]]
        """
        entity_timeline: Dict[str, List[EntityOccurrence]] = {}

        for chapter_num, content, title in chapters:
            # 追踪道具
            self._scan_for_entities(
                content, chapter_num, entity_timeline,
                self._item_intro, ThreadType.ITEM.value, "introduced"
            )
            self._scan_for_entities(
                content, chapter_num, entity_timeline,
                self._item_change, ThreadType.ITEM.value, "changed"
            )
            self._scan_for_entities(
                content, chapter_num, entity_timeline,
                self._item_resolve, ThreadType.ITEM.value, "resolved"
            )

            # 追踪人物
            self._scan_for_entities(
                content, chapter_num, entity_timeline,
                self._char_intro, ThreadType.CHARACTER.value, "introduced"
            )
            self._scan_for_entities(
                content, chapter_num, entity_timeline,
                self._char_reveal, ThreadType.CHARACTER.value, "revealed"
            )

            # 追踪冲突
            self._scan_for_entities(
                content, chapter_num, entity_timeline,
                self._conflict_intro, ThreadType.CONFLICT.value, "introduced"
            )
            self._scan_for_entities(
                content, chapter_num, entity_timeline,
                self._conflict_resolve, ThreadType.CONFLICT.value, "resolved"
            )

        return entity_timeline

    def _scan_for_entities(
        self,
        content: str,
        chapter: int,
        entity_timeline: Dict[str, List[EntityOccurrence]],
        patterns: List[re.Pattern],
        thread_type: str,
        status_hint: str,
    ):
        """扫描文本中的实体"""
        for pattern in patterns:
            for match in pattern.finditer(content):
                matched_text = match.group(0)
                # 提取实体名称（取匹配文本中的核心名词部分）
                entity_name = self._extract_entity_name(matched_text, thread_type)

                if not entity_name or len(entity_name) < 2:
                    continue

                if entity_name not in entity_timeline:
                    entity_timeline[entity_name] = []

                entity_timeline[entity_name].append(EntityOccurrence(
                    entity_name=entity_name,
                    chapter=chapter,
                    context=matched_text,
                    status_hint=status_hint,
                    importance=0.5 if status_hint == "introduced" else 0.8,
                ))

    def _extract_entity_name(self, matched_text: str, thread_type: str) -> str:
        """从匹配文本中提取实体名称"""
        if thread_type == ThreadType.ITEM.value:
            # 道具：提取2-6字的名词
            nouns = re.findall(r'[\u4e00-\u9fa5]{2,6}(?:剑|刀|丹|珠|玉|牌|令|符|镜|戒|针|石|币|片|环|镯|葫芦|瓶子|盒子|袋子)', matched_text)
            if nouns:
                return nouns[0]
            # 回退：取最后2-4字
            chars = re.findall(r'[\u4e00-\u9fa5]{2,4}', matched_text)
            return chars[-1] if chars else ""

        elif thread_type == ThreadType.CHARACTER.value:
            # 人物：提取"XX老人/少年/男子"等
            persons = re.findall(r'[\u4e00-\u9fa5]{2,4}(?:老人|老者|少年|少女|男子|女子|小孩|僧人|道士|乞丐)', matched_text)
            if persons:
                return persons[0]
            chars = re.findall(r'[\u4e00-\u9fa5]{2,4}', matched_text)
            return chars[0] if chars else ""

        else:
            # 冲突/世界观：取前4-8字
            chars = re.findall(r'[\u4e00-\u9fa5]{4,8}', matched_text)
            return chars[0] if chars else matched_text[:6]

    def _identify_closed_loops(
        self,
        entity_timeline: Dict[str, List[EntityOccurrence]],
        chapters: List[Tuple[int, str, str]],
    ) -> List[ForeshadowingResult]:
        """
        识别已闭环的伏笔

        条件: 同一实体经历了 introduced → (building) → resolved 的完整过程
        """
        results = []

        for entity_name, occurrences in entity_timeline.items():
            if len(occurrences) < 2:
                continue

            # 检查是否有 introduced 和 resolved
            has_intro = any(o.status_hint == "introduced" for o in occurrences)
            has_resolve = any(o.status_hint == "resolved" for o in occurrences)

            if has_intro and has_resolve:
                intro = next(o for o in occurrences if o.status_hint == "introduced")
                resolve = next(o for o in occurrences if o.status_hint == "resolved")

                chapter_span = resolve.chapter - intro.chapter

                # 置信度计算
                confidence = 0.6
                if chapter_span >= 10:
                    confidence += 0.2  # 长线伏笔加分
                if len(occurrences) >= 3:
                    confidence += 0.1  # 有中间铺垫加分

                checkpoints = []
                for occ in occurrences:
                    checkpoints.append({
                        "chapter": occ.chapter,
                        "event": occ.context,
                        "status": occ.status_hint,
                        "importance": occ.importance,
                    })

                results.append(ForeshadowingResult(
                    name=entity_name,
                    thread_type=self._infer_type_from_hints(occurrences),
                    confidence=min(confidence, 0.95),
                    first_chapter=intro.chapter,
                    last_chapter=resolve.chapter,
                    chapter_span=chapter_span,
                    status="closed",
                    checkpoints=checkpoints,
                    description=f"「{entity_name}」从第{intro.chapter}章引入，在第{resolve.chapter}章完成回收",
                ))

        return results

    def _identify_open_threads(
        self,
        entity_timeline: Dict[str, List[EntityOccurrence]],
        chapters: List[Tuple[int, str, str]],
    ) -> List[ForeshadowingResult]:
        """
        识别未回收的开放线索

        条件: 有 introduced 但没有 resolved
        """
        results = []
        total_chapters = len(chapters)

        for entity_name, occurrences in entity_timeline.items():
            has_intro = any(o.status_hint == "introduced" for o in occurrences)
            has_resolve = any(o.status_hint == "resolved" for o in occurrences)

            if has_intro and not has_resolve:
                intro = next(o for o in occurrences if o.status_hint == "introduced")
                last_occ = max(occurrences, key=lambda o: o.chapter)

                chapter_span = last_occ.chapter - intro.chapter

                # 置信度
                confidence = 0.4
                if chapter_span >= 5:
                    confidence += 0.15
                if any(o.status_hint == "changed" for o in occurrences):
                    confidence += 0.1  # 有状态变化说明在铺垫

                checkpoints = []
                for occ in occurrences:
                    checkpoints.append({
                        "chapter": occ.chapter,
                        "event": occ.context,
                        "status": occ.status_hint,
                        "importance": occ.importance,
                    })

                # 生成回收建议
                recovery_hint = self._generate_recovery_hint(
                    entity_name, intro, last_occ, total_chapters
                )

                results.append(ForeshadowingResult(
                    name=entity_name,
                    thread_type=self._infer_type_from_hints(occurrences),
                    confidence=min(confidence, 0.85),
                    first_chapter=intro.chapter,
                    last_chapter=last_occ.chapter,
                    chapter_span=chapter_span,
                    status="open",
                    checkpoints=checkpoints,
                    description=f"「{entity_name}」在第{intro.chapter}章引入，尚未回收",
                    recovery_hint=recovery_hint,
                ))

        return results

    def _infer_type_from_hints(self, occurrences: List[EntityOccurrence]) -> str:
        """从出现记录推断线索类型"""
        hints = [o.status_hint for o in occurrences]
        if "changed" in hints or "resolved" in hints:
            return ThreadType.ITEM.value
        if "revealed" in hints:
            return ThreadType.CHARACTER.value
        return ThreadType.CONFLICT.value

    def _generate_recovery_hint(
        self,
        entity_name: str,
        intro: EntityOccurrence,
        last_occ: EntityOccurrence,
        total_chapters: int,
    ) -> str:
        """生成回收建议"""
        span = last_occ.chapter - intro.chapter
        remaining = total_chapters - last_occ.chapter

        hints = []

        if span >= 20:
            hints.append(f"「{entity_name}」已跨越{span}章未回收，建议在后续{min(remaining, 10)}章内安排回收")

        if last_occ.status_hint == "changed":
            hints.append(f"上次出现时状态已发生变化，可以安排关键时刻发挥作用")

        if remaining < 5 and remaining > 0:
            hints.append(f"距离结尾仅剩{remaining}章，如果计划回收请尽快安排")

        if not hints:
            hints.append(f"「{entity_name}」可以在后续高潮场景中发挥作用")

        return "；".join(hints)

    def build_thread_tracker(
        self,
        chapters: List[Tuple[int, str, str]],
        novel_id: str = "",
    ) -> ThreadTracker:
        """
        从章节列表构建完整的 ThreadTracker

        这是 ForeshadowingDetector 的核心输出方法，
        将识别结果转化为可持久化的 ThreadTracker。

        Args:
            chapters: [(chapter_num, content, title), ...]
            novel_id: 小说ID

        Returns:
            ThreadTracker: 包含所有识别到的线索
        """
        tracker = ThreadTracker(novel_id=novel_id)
        results = self.detect_foreshadowing(chapters)

        for result in results:
            if result.status == "closed":
                # 已闭环的伏笔
                thread = tracker.introduce_thread(
                    name=result.name,
                    thread_type=result.thread_type,
                    chapter=result.first_chapter,
                    evidence=result.checkpoints[0]["event"] if result.checkpoints else "",
                    description=result.description,
                    confidence=result.confidence,
                )

                # 添加中间检查点
                for cp in result.checkpoints[1:-1]:
                    status = ThreadStatus.BUILDING
                    if cp["status"] == "changed":
                        status = ThreadStatus.ACTIVATED
                    tracker.update_thread(
                        thread_id=thread.id,
                        chapter=cp["chapter"],
                        event=cp["event"],
                        new_status=status,
                        evidence=cp["event"],
                        importance=cp.get("importance", 0.5),
                    )

                # 完成闭环
                tracker.complete_thread(
                    thread_id=thread.id,
                    chapter=result.last_chapter,
                    event=result.checkpoints[-1]["event"] if result.checkpoints else "",
                    evidence=result.checkpoints[-1]["event"] if result.checkpoints else "",
                )

            else:
                # 未闭环的开放线索
                thread = tracker.introduce_thread(
                    name=result.name,
                    thread_type=result.thread_type,
                    chapter=result.first_chapter,
                    evidence=result.checkpoints[0]["event"] if result.checkpoints else "",
                    description=result.description,
                    confidence=result.confidence,
                )

                # 添加中间检查点
                for cp in result.checkpoints[1:]:
                    status = ThreadStatus.BUILDING
                    if cp["status"] == "changed":
                        status = ThreadStatus.ACTIVATED
                    tracker.update_thread(
                        thread_id=thread.id,
                        chapter=cp["chapter"],
                        event=cp["event"],
                        new_status=status,
                        evidence=cp["event"],
                        importance=cp.get("importance", 0.5),
                    )

        logger.info(f"构建 ThreadTracker 完成: {len(tracker.threads)} 条线索")
        return tracker
