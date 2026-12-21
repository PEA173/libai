"""P0-3 Chapter Length & Narrative Density Engine（章节长度 + 有效叙事密度控制）。

设计契约（用户 2026-08-27 锁定，详见 project_memory #233）：
- 三层反重复：① 字符 5-gram Dice（低成本快检）② 轻量语义去重（本地 embedding，
  仅可疑句对触发，模型不可用则降级）③ Narrative Unit（叙事单元）实体/事件重复。
- Narrative Unit = {人物, 事件/状态变化, 情绪}，程序计数判定「同一叙事单元
  出现 ≥3 次」，不依赖模型主观。
- Narrative Gain / 叙事增量：段落级检测，连续 2 段无新叙事单元/状态变化 →
  停止自由扩写进入推进模式。纯扩写型增量不得用于满足目标字数。
- 动态章节结构：按章节类型选阶段集（推进章/开篇章/情报章/过渡章/感情章/悬疑章），
  不套强制八段模板。
- 评估分层：程序硬指标（有效字数/重复率/新实体/新事件/人物状态变化/钩子结构）
  代码可验证；AI 语义评估（冲突升级/情绪推进/因果/任务完成/灌水/钩子价值）
  章末一次 LLM JSON（由调用方经 llm_helper.call_llm 执行）。
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Dict, List, Optional, Tuple
from app.core.prompt_registry import get_prompt


logger = logging.getLogger(__name__)

# ---------------- 阈值（可调常数） ----------------
TRIP_DUP_STREAK = 2          # 连续重复句数 ≥ 2 → 流中打断（重复）
SELF_DUP_RATIO = 0.28        # 句内 5-gram 自重复占比 ≥ 此值 → 单句复读（机器循环）立即打断
TRIP_UNIT_COUNT = 3          # 同一叙事单元出现次数 ≥ 3 → 流中打断（重复）
SILENT_PARAGRAPH_LIMIT = 2   # 连续无增益段落 ≥ 2 → 流中打断（推进模式）
FORCE_SENT_SPLIT_LEN = 120   # 无终止符缓冲 ≥ 此长度 → 强制结算（防长复读逃过流中检测）
DUP_DICE_HIGH = 0.68         # 5-gram Dice 决定性重复阈值
DUP_DICE_LOW = 0.45          # 5-gram Dice 可疑下界（进入语义复核）
DUP_JAC_HIGH = 0.55          # 实词 Jaccard 决定性重复阈值
DUP_JAC_LOW = 0.42           # 实词 Jaccard 可疑下界
SEM_HIGH = 0.78              # 语义相似度决定性重复阈值（中文向量余弦）
DUP_RATIO_LIMIT = 0.15       # 章末重复率上限（重复字符占比）
MAX_NET_SHORTFALL = 0.85     # 有效字数达标比例（目标 × 0.85 即可判定达标）
HOOK_SIGNAL = (              # 结尾钩子信号词（程序硬指标）
    "突然", "竟然", "没想到", "原来", "却见", "似乎", "仿佛要", "危险",
    "秘密", "暗处", "脚步", "敲门", "命令", "必须", "绝不能", "又一次",
    "新的", "更大", "尚未", "还不知", "阴谋", "计划", "真相", "只是开始",
    "决定", "发现", "到来", "逼近", "降临", "升起", "背后", "阴影",
    "骤然", "猛地", "赫然", "究竟", "是谁", "留下",
)
HOOK_CLICHE = (              # 空泛收尾信号词（命中即扣分）
    "准备迎接", "迈向", "相信未来", "心中默", "期待", "充满信心",
    "迎接未来", "走向", "微微一笑", "望向远方", "迎接新的", "一定会",
)

# ---------------- 叙事单元动词族 ----------------
VERB_FAMILIES: Dict[str, Tuple[str, ...]] = {
    "认知": ("反思", "思考", "意识到", "醒悟", "明白", "发现", "觉得", "认为",
             "想到", "悟", "理解", "看清", "恍然", "明白过来"),
    "决定": ("决定", "决心", "打算", "发誓", "承诺", "答应", "选择", "同意",
             "拒绝", "放弃", "立誓"),
    "情感": ("愤怒", "怒", "恨", "怨", "惊", "惧", "怕", "喜", "忧", "悲",
             "痛", "苦", "悔", "羞", "爱", "仰慕", "敬佩", "怀疑", "信任",
             "动容", "沉默", "心寒", "心疼", "忌惮"),
    "行动": ("走", "来", "去", "逃", "追", "打", "杀", "救", "说", "问", "答",
             "找", "拿", "握", "放", "拔", "举", "挥", "跳", "冲", "跪", "拜",
             "笑", "哭", "开口", "转身", "离去", "出手", "拔剑", "迎战", "握紧"),
    "关系": ("结盟", "背叛", "和解", "决裂", "收徒", "拜师", "联手", "对立",
             "仇恨", "信任", "效忠", "投靠", "驱逐", "除名", "加入", "离开",
             "归来", "认亲", "敌对"),
    "状态": ("受伤", "中毒", "昏迷", "醒来", "恢复", "虚弱", "衰老", "死亡",
             "苏醒", "囚禁", "自由", "逐出", "觉醒", "突破", "晋升", "重伤",
             "倒下", "脱险", "落入"),
}
FAMILY_EVENT = ("行动", "关系", "状态", "决定")   # 计入「新事件数」的族
FAMILY_STATE = ("认知", "情感", "关系", "状态", "决定")  # 计入「人物状态变化」的族

_STOP_WORDS = {
    "的", "了", "在", "是", "我", "你", "他", "她", "它", "们", "这", "那",
    "个", "也", "都", "就", "而", "与", "和", "及", "或", "把", "被", "让",
    "从", "向", "往", "对", "为", "给", "有", "没", "不", "很", "更", "最",
    "着", "过", "地", "得", "一个", "自己", "他们", "她们", "我们", "你们",
    "什么", "怎么", "为什么", "已经", "还是", "就是", "只是", "但是", "然后",
    "此刻", "这时", "忽然", "仿佛", "似乎", "一下", "起来", "这样",
}

_SENT_SPLIT = re.compile(r"[^。！？…；\n]+[。！？…；\n]+[\"'\u201d\u2019\u300d\u300f）)]?")

# ---------------- 章节类型 → 阶段集（动态章节结构） ----------------
STAGE_SETS: Dict[str, List[str]] = {
    "推进章": ["承接上文", "冲突触发", "冲突升级", "人物行动", "局势变化", "结果", "反转与钩子"],
    "开篇章": ["场景建立", "人物亮相", "矛盾引入", "危机降临", "钩子"],
    "情报章": ["目标确立", "搜寻观察", "信息冲击", "决策", "钩子"],
    "过渡章": ["承接", "铺垫", "新线索变数", "钩子"],
    "感情章": ["相处场景", "情感动摇", "障碍误会", "转折", "钩子"],
    "悬疑章": ["异常现象", "调查", "线索浮现", "反转", "钩子"],
}

_FULL_POS = None  # jieba.posseg 惰性加载（首次约 1s）


def _pos_tags(text: str):
    global _FULL_POS
    if _FULL_POS is None:
        import jieba.posseg as pseg
        _FULL_POS = pseg
    return list(_FULL_POS.cut(text))


def _clean_sent(text: str) -> str:
    return re.sub(r"[\s，。！？…；、“”‘’\"'《》（）【】\[\]—\-~·:：,.;!?]", "", text)


def _char_ngrams(text: str, n: int = 5) -> set:
    clean = _clean_sent(text)
    if len(clean) <= n:
        return {clean} if clean else set()
    return {clean[i:i + n] for i in range(len(clean) - n + 1)}


def _dice(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return 2.0 * len(a & b) / (len(a) + len(b))


def _content_words(text: str) -> List[str]:
    out = []
    for w, pos in _pos_tags(text):
        if len(w) <= 1 or w in _STOP_WORDS:
            continue
        if pos.startswith(("n", "v", "a", "eng")):
            out.append(w)
    return out


def _match_family(word: str) -> Optional[str]:
    for family, vocab in VERB_FAMILIES.items():
        for v in vocab:
            if word == v or word.startswith(v) or (len(v) >= 2 and v in word):
                return family
    return None


# 语义复核层（层 2）一次性能力探针（进程级缓存）
_SEM_CAPABLE: Optional[bool] = None


def _probe_sem() -> bool:
    global _SEM_CAPABLE
    if _SEM_CAPABLE is not None:
        return _SEM_CAPABLE
    try:
        from app.reader_v2.services import embedding_service
        fn = embedding_service._get_embed_fn()
        _SEM_CAPABLE = bool(fn)
        logger.info("[NarrativeEngine] 语义复核层就绪（%s）", type(fn).__name__)
    except Exception as e:
        logger.warning("[NarrativeEngine] 语义复核层不可用，降级为字符+实体检测: %s", e)
        _SEM_CAPABLE = False
    return _SEM_CAPABLE


class NarrativeEngine:
    """一次 /write/stream 请求的叙事质量状态机（纯程序检测，不调模型）。"""

    def __init__(
        self,
        existing_text: str = "",
        chapter_type: str = "推进章",
        target: int = 0,
        known_names: Optional[List[str]] = None,
        para_profile: Optional[Dict[str, Any]] = None,
    ):
        self.target = max(int(target or 0), 0)
        self.stages = STAGE_SETS.get(chapter_type, STAGE_SETS["推进章"])
        self.stage_idx = 0
        self._buf = ""                    # 未成句的字符缓冲
        self._para_sents: List[str] = []  # 当前段落已完成的句子
        self._para_gain = False           # 当前段落是否产生新叙事单元（增益标记）
        self.session_text = ""
        # 续写前正文（爽点质检对照：压力/羞辱/金手指是否被消解或编造前文）
        self.existing_text = existing_text or ""
        self.total_chars = 0
        self.dup_chars = 0
        self.dup_sentences: List[str] = []
        self._dup_streak = 0
        self.silent_paragraphs = 0
        self.gain_paragraphs = 0
        self.sem_ok = False

        # 基线：既有正文句子（滚动参照窗口）
        self.base_sents = [s for s in self._split_sents(existing_text) if _clean_sent(s)]
        self.sents_ref: List[str] = list(self.base_sents)

        # 人物候选名：既有正文 nr 词 + 高频 2-4 字 token
        self.names: set = set(known_names or [])
        self._collect_names(existing_text)

        # 叙事单元：units[unit] = 出现次数（含基线，计数判定「≥3 次重复」）
        self.units: Counter = Counter()
        self._seen_units: set = set()
        for sent in self.base_sents:
            for unit in self._units_in_sentence(sent):
                self.units[unit] += 1
                self._seen_units.add(unit)

        # 人物状态快照：actor -> set(families)（章首 vs 章尾 diff = 状态变化）
        self.state_before: Dict[str, set] = {}
        self.state_now: Dict[str, set] = {}
        for sent in self.base_sents:
            self._state_from_sentence(sent, self.state_before)
            self._state_from_sentence(sent, self.state_now)

        # P0-3 第九门禁：段落节奏监视（依据本书 Paragraph Style Profile 定向断段）
        self.para_profile = para_profile
        if para_profile:
            from app.core.paragraph_engine import ParagraphStreamMonitor
            self.para_monitor = ParagraphStreamMonitor(para_profile)
        else:
            self.para_monitor = None

    # ---------------- 句子/段落切分 ----------------
    @staticmethod
    def _split_sents(text: str) -> List[str]:
        sents = [s for s in _SENT_SPLIT.findall(text) if s]
        # 无终止符的残留整段（流结束未收尾）不能从章末统计中消失
        if not sents and text.strip():
            return [text]
        return sents

    def feed(self, delta: str) -> None:
        """消费流式增量；内部按句/段推进检测。纯同步、不阻塞。"""
        self.session_text += delta
        self.total_chars += len(delta)
        self._buf += delta
        if self.para_monitor:
            self.para_monitor.feed(delta)
        while True:
            stripped = self._buf.lstrip("\n")
            if stripped != self._buf:
                if self._para_sents:
                    self._flush_paragraph()
                self._buf = stripped
                if not self._buf:
                    break
            m = _SENT_SPLIT.match(self._buf)
            if not m:
                # 无终止符长句（模型连续输出不停顿）：强制结算为一句，
                # 否则句内复读/跨句复读将逃过流中检测，直到流结束才暴露。
                if len(self._buf) >= FORCE_SENT_SPLIT_LEN:
                    self._process_sentence(self._buf)
                    self._para_sents.append(self._buf)
                    self._buf = ""
                    self._flush_paragraph()
                break
            sent = m.group(0)
            self._buf = self._buf[m.end():]
            if not sent.strip():
                continue
            self._process_sentence(sent)
            self._para_sents.append(sent)
            if self.para_monitor and self.para_monitor.should_break():
                # 第九门禁：当前段已超出本书段落风格阈值 → 立即断段（阅读节奏）
                self.para_monitor.on_break()
                self._flush_paragraph()
            elif len(self._para_sents) >= 5:
                self._flush_paragraph()

    def finish(self) -> None:
        """流结束：结算剩余缓冲与未 flush 段落，保证章末统计完整。"""
        if self._buf.strip():
            self._process_sentence(self._buf)
            self._para_sents.append(self._buf)
            self._buf = ""
        if self._para_sents:
            self._flush_paragraph()

    def _flush_paragraph(self) -> None:
        self._buf = self._buf.lstrip("\n")
        self._para_sents = []
        if self._para_gain:
            self.silent_paragraphs = 0
            self.gain_paragraphs += 1
            self.stage_idx = min(self.stage_idx + 1, len(self.stages) - 1)
        else:
            self.silent_paragraphs += 1
        self._para_gain = False

    # ---------------- 单句处理：三层重复检测 ----------------
    def _process_sentence(self, sent: str) -> None:
        clean = _clean_sent(sent)
        if len(clean) < 6:
            return
        is_dup = self._is_duplicate(sent)
        if not is_dup and self._is_self_repeat(sent):
            # 句内复读（机器循环：同一片段在单句内反复出现）→ 直接判重并立即打断
            is_dup = True
            self._dup_streak = TRIP_DUP_STREAK
        unit_fired = self._count_and_check_units(sent)
        if is_dup or unit_fired:
            self._dup_streak += 1
            self.dup_chars += len(sent)
            self.dup_sentences.append(sent)
        else:
            self._dup_streak = 0
        self.sents_ref.append(sent)  # 本会话新句进入参照窗口（后续重复可被识别）
        self._state_from_sentence(sent, self.state_now)

    @staticmethod
    def _is_self_repeat(sent: str) -> bool:
        """句内自重复：5-gram 去重后占比低于阈值 → 单句内同一片段循环（机器复读特征）。"""
        clean = _clean_sent(sent)
        if len(clean) < 10:
            return False
        grams = [clean[i:i + 5] for i in range(len(clean) - 4)]
        return 1.0 - len(set(grams)) / len(grams) >= SELF_DUP_RATIO

    def _is_duplicate(self, sent: str) -> bool:
        grams = _char_ngrams(sent)
        words = set(_content_words(sent))
        best = 0.0
        cand: List[str] = []
        for ref in self.sents_ref[-60:]:  # 滚动窗口：基线 + 本会话
            r_clean = _clean_sent(ref)
            if r_clean == _clean_sent(sent):
                return True
            d = _dice(grams, _char_ngrams(ref))
            if d > best:
                best = d
            if d >= DUP_DICE_LOW:
                cand.append(ref)
        if best >= DUP_DICE_HIGH:
            return True  # 层 1 决定性：字符高度重合
        if words:
            jac = 0.0
            for ref in cand:
                rw = set(_content_words(ref))
                if not rw:
                    continue
                j = len(words & rw) / len(words | rw)
                if j > jac:
                    jac = j
            if jac >= DUP_JAC_HIGH:
                return True  # 层 1 决定性：实词高度重合
            if best >= DUP_DICE_LOW or jac >= DUP_JAC_LOW:
                pairs = [(sent, ref) for ref in cand]
                if self._semantic_check(pairs):
                    return True  # 层 2：语义复核（仅可疑句对）
        return False

    def _count_and_check_units(self, sent: str) -> bool:
        """层 3：叙事单元计数。同一单元出现次数 ≥ 阈值 → 判定重复（换词复述也命中）。
        同时维护当前段落的增益标记（出现未见过的新单元 = Narrative Gain）。"""
        fired = False
        for unit in self._units_in_sentence(sent):
            if unit not in self._seen_units:
                self._para_gain = True
            self.units[unit] += 1
            self._seen_units.add(unit)
            if self.units[unit] >= TRIP_UNIT_COUNT:
                fired = True
        return fired

    # ---------------- 语义复核（层 2，可选降级） ----------------
    def warm_sem(self) -> None:
        """启动时在后台线程预探（调用方视情况 await）。失败则本请求禁用层 2。"""
        self.sem_ok = _probe_sem()

    def _semantic_check(self, pairs: List[Tuple[str, str]]) -> bool:
        if not self.sem_ok or not pairs:
            return False
        try:
            from app.reader_v2.services import embedding_service
            fn = embedding_service._get_embed_fn()
            texts = [p[0] for p in pairs] + [p[1] for p in pairs]
            vecs = fn.embed_documents(texts)
            n = len(pairs)
            for i in range(n):
                a, b = vecs[i], vecs[i + n]
                sim = sum(x * y for x, y in zip(a, b))
                na = sum(x * x for x in a) ** 0.5
                nb = sum(x * x for x in b) ** 0.5
                if na and nb and sim / (na * nb) >= SEM_HIGH:
                    return True
        except Exception as e:
            logger.warning("[NarrativeEngine] 语义复核失败，降级: %s", e)
            self.sem_ok = False
        return False

    # ---------------- 叙事单元提取 ----------------
    def _actors_in(self, text: str) -> List[str]:
        out = []
        for w, pos in _pos_tags(text):
            if pos.startswith("nr") and len(w) >= 2 and w not in _STOP_WORDS:
                out.append(w)
        for n in self.names:
            if n in text and n not in out:
                out.append(n)
        return out

    def _units_in_sentence(self, sent: str) -> List[Tuple[str, str, str]]:
        """(人物, 事件族, 宾语实体|'')——只有状态/事件/情绪类信号词才成单元，防泛化误计。"""
        actors = self._actors_in(sent)
        if not actors:
            return []
        family = None
        obj = ""
        for w in _content_words(sent):
            f = _match_family(w)
            if f:
                family = f
                continue
            if not obj and len(w) >= 2 and w not in actors:
                obj = w
        units = []
        for a in actors:
            if family:
                units.append((a, family, obj))
            elif obj:
                units.append((a, "行动", obj))  # 无信号词但有明确宾语 → 行动锚点
        return units

    def _state_from_sentence(self, sent: str, table: Dict[str, set]) -> None:
        for actor in self._actors_in(sent):
            fam = table.setdefault(actor, set())
            for w in _content_words(sent):
                f = _match_family(w)
                if f and f in FAMILY_STATE:
                    fam.add(f)

    def _collect_names(self, text: str) -> None:
        for w, pos in _pos_tags(text):
            if pos.startswith("nr") and 2 <= len(w) <= 4 and w not in _STOP_WORDS:
                self.names.add(w)
        counter: Counter = Counter()
        for w in re.findall(r"[\u4e00-\u9fff]{2,4}", text):
            if w not in _STOP_WORDS:
                counter[w] += 1
        for w, c in counter.items():
            if c >= 4:
                self.names.add(w)

    # ---------------- 流中干预 ----------------
    def trip_reason(self) -> Optional[str]:
        if self._dup_streak >= TRIP_DUP_STREAK:
            return "duplicate"
        if self.silent_paragraphs >= SILENT_PARAGRAPH_LIMIT:
            return "no-gain"
        return None

    def current_stage(self) -> str:
        return self.stages[min(self.stage_idx, len(self.stages) - 1)]

    def reset_round(self) -> None:
        """新一轮生成前重置流内计数（防上一轮撞闸计数污染新轮）。"""
        self._dup_streak = 0
        self.silent_paragraphs = 0

    def steering(self, reason: str) -> str:
        stage = self.current_stage()
        if reason == "duplicate":
            return (
                "【系统干预·停止复述】你刚才输出的内容与正文已有信息重复"
                "（同一叙事单元或语句已多次出现）。立即停止复述与解释，推进情节："
                f"当前本章阶段为「{stage}」——引入新事件、切换视角/场景、或让冲突升级。"
                "从断点继续，只输出新内容，严禁重复已有语句。"
            )
        return (
            "【系统干预·推进模式】你连续两段未产生新信息（Narrative Gain 为空）。"
            "立即让故事发生变化：至少引入一项【新事件/新决策/新冲突/新线索/新风险/"
            "人物状态变化】之一。"
            f"当前本章阶段为「{stage}」，围绕该阶段推进。只输出新内容。"
        )

    # ---------------- 章末程序硬指标审计 ----------------
    def audit_sync(self) -> Dict:
        net_chars = max(self.total_chars - self.dup_chars, 0)
        dup_ratio = (self.dup_chars / self.total_chars) if self.total_chars else 0.0
        new_entities = sorted(self._new_entities())
        new_events = self._count_new_events()
        state_changed = False
        state_diff: List[str] = []
        for actor in sorted(set(self.state_before) | set(self.state_now)):
            a = self.state_before.get(actor, set())
            b = self.state_now.get(actor, set())
            if b and b - a:
                state_changed = True
                state_diff.append(f"{actor}:{''.join(sorted(a)) or '无'}→{''.join(sorted(b))}")
        hook_ok, hook_note = self._hook_check()
        gates: Dict = {
            "net_chars": net_chars,
            "total_chars": self.total_chars,
            "dup_ratio": round(dup_ratio, 4),
            "dup_sentences": len(self.dup_sentences),
            "new_events": new_events,
            "new_entities": len(new_entities),
            "state_changed": state_changed,
            "state_diff": state_diff[:6],
            "stage": self.current_stage(),
            "stage_idx": self.stage_idx,
            "stages_total": len(self.stages),
            "hook_ok": hook_ok,
            "hook_note": hook_note,
            "target": self.target,
        }
        gates["target_ok"] = (
            self.target <= 0 or net_chars >= int(self.target * MAX_NET_SHORTFALL)
        )
        # P0-3 第九门禁：段落结构与阅读节奏（程序硬指标，比对本书 Paragraph Style Profile）
        gates["para_rhythm"] = self._para_audit()
        # 长篇残留线C：爽点质检（免费化解压力/无兑现/编造前文，纯程序判定）
        from app.core.continuation_quality import check_continuation_quality
        gates["continuation_quality"] = check_continuation_quality(
            self.existing_text, self.session_text
        )
        return gates

    def _para_audit(self) -> Dict:
        from app.core.paragraph_engine import ParagraphEngine
        check = ParagraphEngine.check(self.session_text, self.para_profile)
        return {
            "verdict": check.get("verdict", "pass"),
            "checked": check.get("checked", False),
            "long_count": check.get("long_count", 0),
            "max_chain": check.get("max_chain", 0),
            "long_ratio": check.get("long_ratio", 0.0),
            "para_count": check.get("para_count", 0),
            "p50": check.get("p50", 0.0),
            "p90": check.get("p90", 0.0),
            "long_threshold": check.get("long_threshold", 0),
            "single_sent_ratio": check.get("single_sent_ratio", 0.0),
            "dialogue_ratio": check.get("dialogue_ratio", 0.0),
            "issues": check.get("issues", []),
            "stream_breaks": self.para_monitor.breaks if self.para_monitor else 0,
        }

    def _new_entities(self) -> set:
        return set(self.state_now.keys()) - set(self.state_before.keys())

    def _count_new_events(self) -> int:
        """新事件 = 本会话新增、基线未出现过的事件型叙事单元数。"""
        base_units = Counter()
        for sent in self.base_sents:
            for unit in self._units_in_sentence(sent):
                base_units[unit] += 1
        now_units = Counter()
        for sent in self._split_sents(self.session_text):
            for unit in self._units_in_sentence(sent):
                now_units[unit] += 1
        count = 0
        for unit, c in now_units.items():
            if unit[1] in FAMILY_EVENT and c > base_units.get(unit, 0):
                count += c - base_units.get(unit, 0)
        return count

    def _hook_check(self) -> Tuple[bool, str]:
        sents = [s for s in self._split_sents(self.session_text) if _clean_sent(s)]
        if not sents:
            return False, "无新增内容"
        last = sents[-1]
        hits = [s for s in HOOK_SIGNAL if s in last]
        cliches = [s for s in HOOK_CLICHE if s in last]
        score = len(hits) - len(cliches)
        if last.endswith(("？", "…", "……")):
            score += 1
        if score >= 1:
            return True, f"钩子信号: {'/'.join(hits) or '疑问收尾'}"
        if cliches:
            return False, f"空泛收尾: {'/'.join(cliches)}"
        return False, "结尾无新问题/新危机/新目标/新秘密/新反转"

    # ---------------- 缺陷 → 定向修正指令 ----------------
    def defects(self, audit: Dict, ai: Optional[Dict] = None) -> List[Tuple[str, str]]:
        """返回 [(缺陷码, 指令)]，按优先级排序，至多 3 项。"""
        found: List[Tuple[str, str]] = []
        # 爽点质检缺陷优先（至多 3 项截断时不能被钩子/状态挤掉）
        from app.core.continuation_quality import FIX_INSTRUCTIONS
        for issue in (audit.get("continuation_quality") or {}).get("issues", []):
            code = issue.get("code", "")
            if code in FIX_INSTRUCTIONS:
                found.append((code, FIX_INSTRUCTIONS[code]))
        if not audit.get("hook_ok"):
            found.append(("hook", (
                "【定向修正·结尾钩子】当前结尾空泛缺乏追读钩子。在不重复已有内容的前提下，"
                "在文末追加 1-3 句，制造明确的新危机/新目标/新悬念"
                "（新人物动向、未解之谜或迫近的威胁），直接收束本段。"
            )))
        if not audit.get("state_changed"):
            found.append(("state", (
                "【定向修正·人物状态】本章人物状态无变化。追加一段：让人物的态度/决策/情绪"
                "发生明确变化，并用动作与对话表现，承接现有情节。"
            )))
        para = audit.get("para_rhythm") or {}
        if para.get("verdict") == "fail":
            found.append(("para", (
                f"【定向修正·段落节奏】{ '；'.join(para.get('issues', [])) or '段落结构异常' }。"
                "把超长段落拆分为短段（按本书段落风格：动作/紧张短段、场景稍长、关键句可单句成段），"
                "生产新段落时严格遵守本书段落长度范围。"
            )))
        if audit.get("new_events", 0) < 2:
            found.append(("gain", (
                "【定向修正·叙事增量】本章新事件过少。追加一段：引入至少一个新事件/"
                "新线索/新风险，推动剧情进入新局面。"
            )))
        if audit.get("dup_ratio", 0) > DUP_RATIO_LIMIT:
            found.append(("pad", (
                "【定向修正·信息密度】检测到重复/注水内容。本轮只写新信息：新事件、"
                "新设定揭示或冲突推进，禁止任何复述与解释。"
            )))
        if ai:
            if ai.get("conflict_escalated") is False:
                found.append(("conflict", (
                    "【定向修正·冲突推进】本章冲突未升级。追加一段：让当前冲突升级或"
                    "决出阶段性结果（对抗升级/筹码变化/局势翻转）。"
                )))
            if ai.get("task_completed") is False:
                found.append(("task", (
                    "【定向修正·章节任务】本章创作任务尚未完成。围绕本章任务完成最后一块"
                    "剧情拼图，然后自然收束。"
                )))
        if (
            audit.get("target", 0) > 0
            and not audit.get("target_ok")
            and not any(d[0] in ("hook", "state", "gain") for d in found)
        ):
            found.append(("target", (
                "【定向修正·完成字数】有效字数未达目标。继续推进剧情至目标字数，"
                "禁止灌水与重复。"
            )))
        return found[:3]

    def audit_ai_messages(self, audit: Dict) -> List[Dict]:
        """章末 AI 语义评估的 messages（由调用方经 llm_helper.call_llm 执行）。"""
        text = self.session_text[-4000:] if self.session_text else ""
        sys = get_prompt(
            "narrative_chapter_evaluator",
            "你是一位严谨的网文编辑。请评估下面这段刚生成的章节正文（新生成部分），"
            "只输出 JSON，不要输出任何其他内容。",
        )
        user = (
            f"章节当前阶段: {audit.get('stage', '')}；有效字数: {audit.get('net_chars', 0)}；"
            f"重复率: {audit.get('dup_ratio', 0)}。\n\n正文（节选）：\n{text}\n\n"
            "请判断：\n"
            "1) conflict_escalated: 本章冲突是否升级或有阶段性结果（true/false）\n"
            "2) emotion_progressed: 情绪是否推进（紧张/压迫/爽点/新危机等，true/false）\n"
            "3) causal_actions: 人物行为是否有因果逻辑（true/false）\n"
            "4) task_completed: 是否完成了本章创作任务（true/false）\n"
            "5) padding_detected: 是否存在明显注水/重复表达（true/false）\n"
            "6) hook_value: 结尾钩子的追读价值（\"strong\" / \"weak\" / \"none\"）\n"
            "7) notes: 一句话说明主要问题（字符串）"
        )
        return [
            {"role": "system", "content": sys},
            {"role": "user", "content": user},
        ]