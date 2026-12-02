# -*- coding: utf-8 -*-
"""
P0-4 AI 增强策略系统：OutputValidator（输出校验）+ 程序化「为什么这样改」（V2）。

校验判定序（验收优先级，高不可被低覆盖，V2 §10 四类检查全落位）：
  1. 锁定 span 原文保护（P0-4-A 最高）—— 破坏即 FAIL，输出作废（后端丢弃，正文保持原文）
  2. Prompt 泄漏（「当然可以」「以下是优化后的内容」等元话语）—— FAIL，输出作废
  3. 异常输出/格式（Markdown 代码块 / JSON 包裹 / 标记残留）—— FAIL，输出作废
  4. 内容完整性（空输出 / 疑似截断）—— FAIL，输出作废
  5. 视角一致性                                        —— WARN（尽力而为）
  6. 新增实体检测（剧情/设定一致性）                    —— WARN（尽力而为）
  7. 段落结构（ParagraphEngine + 段落节奏档 paragraph_policy）—— FAIL 触发第二次定向 LLM 请求
  8. 改动幅度                                           —— 仅 WARN（永不 FAIL，P0-4 v2 修正#1）

锁定 span 比对不是朴素 substring：先做「去空白逐字比对」→ 仅标点差异记 preserved+提示 →
实词/字差异 → FAIL。锁定内容破坏后不提供任何可采纳输出（P0-4-A）。
"""
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from app.core.paragraph_engine import ParagraphEngine

logger = logging.getLogger(__name__)

# ---------------- V2 §10：Prompt 泄漏 / 异常输出 / 内容完整性检测 ----------------

# 全文强标记（出现在正文任意位置即判定泄漏）：LLM 元话语/提示词回声
_STRONG_LEAK_PATTERNS = (
    "以下是优化后的内容", "以下是我为您", "以下是为您", "这是我为您", "这是为您",
    "根据您的要求", "按照您的要求", "根据你的要求", "按照你的要求",
    "作为ai", "作为一个人工智能", "作为智能助手", "我是ai", "我是一个ai",
    "为您润色", "为您改写", "以下是修改后的内容", "以下是增强后的内容",
)

# 开头寒暄（仅输出前 24 字符内命中才判定）：对话台词式的「好的。」不误杀
_PREFIX_LEAK_PATTERNS = (
    "当然可以", "当然，可以", "好的，我", "好嘞，我", "没问题，我",
    "我来为您", "我来帮你", "下面是我为您", "希望这个版本",
    "当然没问题", "马上为您",
)

_LEAK_PREFIX_WINDOW = 24

# 异常格式：Markdown 代码块 / JSON 包裹 / 工具性标题残留
_FORMAT_MARKDOWN = re.compile(r"^```|```(?:markdown|json|text)?\s*$")
_FORMAT_JSON_WRAP = re.compile(r'^\s*[{[]\s*"(?:content|text|revised|result)"')
_FORMAT_RESIDUAL = ("【优化后", "【修改后", "【增强后", "【改写后", "【ai建议", "【建议】")


def check_prompt_leak(text: str) -> Dict[str, Any]:
    """Prompt 泄漏检测（V2 §10）：寒暄/元话语/提示词回声 → FAIL 门。"""
    if not text:
        return {"ok": False, "message": "输出为空"}
    lowered = text.lower()
    for pat in _STRONG_LEAK_PATTERNS:
        if pat in lowered:
            return {"ok": False, "message": f"输出包含提示词回声/元话语（「{pat}」），疑似 Prompt 泄漏"}
    head = text[:_LEAK_PREFIX_WINDOW]
    for pat in _PREFIX_LEAK_PATTERNS:
        if pat in head:
            return {"ok": False, "message": f"输出以寒暄式元话语「{pat}」开头，疑似 Prompt 泄漏"}
    return {"ok": True, "message": None}


def check_output_format(text: str) -> Dict[str, Any]:
    """异常输出/格式检测（V2 §10）：Markdown 代码块、JSON 包裹、工具性标题残留 → FAIL 门。"""
    if not text:
        return {"ok": False, "message": "输出为空"}
    stripped = text.lstrip()
    if _FORMAT_MARKDOWN.search(text) or stripped.startswith("```"):
        return {"ok": False, "message": "输出包含 Markdown 代码块标记，不是干净的正文"}
    if _FORMAT_JSON_WRAP.match(stripped):
        return {"ok": False, "message": "输出疑似 JSON 结构包裹，不是干净的正文"}
    for marker in _FORMAT_RESIDUAL:
        if marker in text:
            return {"ok": False, "message": f"输出残留工具性标题「{marker}」，不是干净的正文"}
    return {"ok": True, "message": None}


def check_content_completeness(original: str, revised: str, min_ratio: float = 0.45) -> Dict[str, Any]:
    """内容完整性检测（V2 §10）：空输出 / 明显截断（长度大幅缩水且原文较长）→ FAIL 门。"""
    if not (revised or "").strip():
        return {"ok": False, "message": "输出为空，未覆盖任何目标内容"}
    orig_len = len(original or "")
    rev_len = len(revised or "")
    if orig_len >= 400 and rev_len < orig_len * min_ratio:
        return {
            "ok": False,
            "message": f"输出疑似截断：仅 {rev_len} 字 / 原文 {orig_len} 字，未完整覆盖目标文本",
        }
    return {"ok": True, "message": None}

# ---------------- 视角检测（尽力而为） ----------------

_FIRST_PERSON = ("我", "我们", "咱们", "俺")
_THIRD_PERSON = ("他", "她", "他们", "她们", "它", "它们")
_DIALOGUE_QUOTES = ("“", "”", '"', "'", "「", "」")
_SURNAMES = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚程嵇邢滑裴陆荣翁荀羊於惠甄麹家封芮羿储靳汲邴糜松井段富巫乌焦巴弓牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘斜厉戎祖武符刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池乔阴胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍却璩桑桂濮牛寿通边扈燕冀郏浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓公"
)


def _strip_dialogue(text: str) -> str:
    """剔除引号内内容（只保留叙述部分做视角检测）。"""
    out: List[str] = []
    inside = False
    for ch in text:
        if ch in ("“", "「"):
            inside = True
            continue
        if ch in ("”", "」"):
            inside = False
            continue
        if ch == '"':
            inside = not inside
            continue
        if not inside:
            out.append(ch)
    return "".join(out)


def _pov_signal(text: str) -> Tuple[int, int]:
    """返回 (第一人称计数, 第三人称计数)——经对话剔除后的叙述部分。"""
    narrative = _strip_dialogue(text)
    c1 = sum(narrative.count(p) for p in ("我们", "咱们", "俺", "我"))
    c3 = sum(narrative.count(p) for p in ("他们", "她们", "它们", "他", "她", "它"))
    return c1, c3


def check_pov(original: str, revised: str) -> Optional[str]:
    """视角一致性尽力而为检测：原文主导人称 ↔ 改写后主导人称翻转 → WARN。"""
    o1, o3 = _pov_signal(original)
    r1, r3 = _pov_signal(revised)
    o_dom = "first" if o1 >= o3 else "third"
    r_dom = "first" if r1 >= r3 else "third"
    if o_dom != r_dom and (o1 + o3) >= 3 and (r1 + r3) >= 2:
        return f"叙事视角疑似从「{o_dom}」漂移到「{r_dom}」"
    return None


# ---------------- 新增实体检测（尽力而为） ----------------

# 作为候选名结尾几乎不可能是人名用字的字符（名词性/虚词性后缀），
# 用于压制「房间」「后来」「于是」「白色」等姓氏+常用字误报
_NAME_SUFFIX_BLACKLIST = set(
    "间后时候事情面前边上下来中前刻些个次回点儿子着过被把让在是和就都"
    "而且但并或及与于如当会能要想看听说道到的地去来很太多大小长短高低"
    "快慢新旧好坏行走跑坐站打叫玩哭开放找问答感受知觉教学给跟从对向比"
    "较话题目头身心眼耳血肉骨州岛村镇城市场色国终王口静"
)


def _candidate_names(text: str, known: List[str], max_len: int = 3) -> List[str]:
    """抽取疑似人名：姓氏开头 + 最多 2 个汉字（名长 2..3），且不在已知人名集合。

    尽力而为检测（WARN 不阻断）：宁可漏报也不误报常用词。
    """
    known_set = set(known)
    surname_set = set(_SURNAMES)
    found = set()
    # 常见版式词（副词/连词/动词短语），避免「然后缓缓」→「后缓缓」式误报
    _NOISE = ("然后", "随后", "之后", "以后", "很快", "缓缓", "慢慢",
              "轻轻", "默默", "微微", "徐徐", "悄悄", "渐渐", "逐渐", "终于")
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in surname_set:
            name = ch
            j = i + 1
            while j < n and len(name) < max_len and "\u4e00" <= text[j] <= "\u9fff":
                name += text[j]
                j += 1
            if 2 <= len(name) <= max_len and name not in known_set:
                ok = True
                if len(set(name)) == 1:                       # 全叠字（缓缓）
                    ok = False
                if any(w in name for w in _NOISE):            # 版式词
                    ok = False
                if name[-1] in _NAME_SUFFIX_BLACKLIST:        # 名词/虚词后缀
                    ok = False
                if any(p in name[1:] for p in "他她它你我"):   # 名内含人称代词
                    ok = False
                if name[1] in "也在了是":                      # 姓氏后直接跟语气字
                    ok = False
                if ok:
                    found.add(name)
            i = j  # 跳过已消费的名部分
        else:
            i += 1
    return sorted(found)


def check_new_entities(original: str, revised: str, known_names: Optional[List[str]] = None) -> Optional[str]:
    """改写后出现原文不存在且不在角色名单里的疑似人名 → WARN（新增设定风险）。"""
    known = list(known_names or [])
    base = _candidate_names(original, known)
    new = [n for n in _candidate_names(revised, known + base) if n not in base]
    if new:
        return f"改写后疑似出现原文未出现的人物名：{'、'.join(new[:5])}"
    return None


def _extract_known_names(chars_text: str) -> List[str]:
    """从上下文人物块提取已知人名（每行开头到「（｜：」为止）。"""
    names: List[str] = []
    for line in (chars_text or "").splitlines():
        if not line.strip():
            continue
        name = re.split(r"[（｜：]", line, maxsplit=1)[0].strip()
        if 2 <= len(name) <= 8:
            names.append(name)
    return names


# ---------------- 锁定 span 比对（P0 原文保护） ----------------

_WS_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[，。！？；：、,.!?;:'\"“”‘’（）()【】\[\]—…\s]+")


def _normalize(text: str, strip_punct: bool = False) -> str:
    t = _WS_RE.sub("", text)
    if strip_punct:
        t = _PUNCT_RE.sub("", t)
    return t


def _find_fuzzy(haystack: str, needle: str) -> Optional[int]:
    """去空白后子串匹配，返回 haystack 中匹配区间的起始近似偏移（不能定位时返回 None）。"""
    nh = _normalize(haystack)
    nn = _normalize(needle)
    idx = nh.find(nn)
    if idx < 0:
        return None
    # 换算回原始偏移：统计原始文本中 idx 之前有多少字符（含空白）
    cnt, pos = 0, 0
    for pos, ch in enumerate(haystack):
        if cnt >= idx:
            break
        if not ch.isspace():
            cnt += 1
    return pos


def check_locked_spans(original: str, revised: str, locked_spans: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    锁定 span 精确比对。返回：
      {ok: bool, items: [{index, text, preserved, note, revised_offset}], reason: str}
    note: "exact"（逐字保留）| "punct"（仅标点/空白微调，视为保留）| "violated"（实词改动 → FAIL）
    """
    items: List[Dict[str, Any]] = []
    ok = True
    for span in locked_spans or []:
        text = str(span.get("text") or "").strip()
        if not text:
            continue
        note = "exact"
        offset = _find_fuzzy(revised, text)
        if offset is not None:
            # 去空白后逐字命中 → 完全保留（含空格/换行变化的情形）
            note = "exact"
        else:
            # 去空白未命中 → 尝试「仅标点/空白差异」比对
            nr = _normalize(revised, strip_punct=True)
            nt = _normalize(text, strip_punct=True)
            if nt and nt in nr:
                note = "punct"
            else:
                note = "violated"
                ok = False
        items.append({
            "index": span.get("index", 0),
            "text": text,
            "preserved": note != "violated",
            "note": note,
            "revised_offset": offset,
        })
    reason = "" if ok else "AI 输出破坏了作者锁定内容（锁定 span 原文必须逐字保留）"
    return {"ok": ok, "items": items, "reason": reason}


# ---------------- 改动幅度（仅 WARN） ----------------

def _change_ratio(original: str, revised: str) -> float:
    """字符级改动占比：1 - 最长公共子序列比例（近似用 difflib ratio）。"""
    import difflib
    sm = difflib.SequenceMatcher(None, original, revised)
    return round(1.0 - sm.ratio(), 4)


# ---------------- 程序化「为什么这样改」（analyze_issues） ----------------


# ---------------- AI 味检测（专项诊断与校验：覆盖 14 大核心维度） ----------------

_AI_SUBLIMATION_PATTERNS = (
    re.compile(r"这一刻.*(?:终于明白|终于懂得|才真正明白)"),
    re.compile(r"命运的齿轮"),
    re.compile(r"未来的路还很长"),
    re.compile(r"仿佛在预示着"),
    re.compile(r"不仅是.*更是心灵"),
    re.compile(r"生命的真谛"),
    re.compile(r"悄然埋下了.*种子"),
)

_AI_CLICHE_WORDS = (
    "殊不知", "微微一窒", "倒吸一口凉气", "瞳孔骤缩",
    "嘴角勾起一抹", "空气仿佛凝固", "眼中闪过一丝",
    "心中掀起惊涛骇浪", "微不可察地", "不知不觉间",
)

_AI_OVER_RIGOROUS_WORDS = (
    "显而易见", "客观而言", "从某种意义上", "毋庸置疑",
    "不得不承认", "根据常理推断",
)

_AI_TRANSITION_PATTERNS = (
    re.compile(r"不是.*而是"),
    re.compile(r"与其说是.*倒不如说是"),
    re.compile(r"与其说是.*不如说是"),
    re.compile(r"并非.*仅仅是"),
    re.compile(r"并非.*而是"),
    re.compile(r"非但没有.*反而"),
    re.compile(r"不在于.*而在于"),
    re.compile(r"这不是.*这分明是"),
)

_AI_SENSORY_PATTERNS = (
    re.compile(r"空气中弥漫着.*(?:香|味道|气息)"),
    re.compile(r"隐隐传来.*声音"),
    re.compile(r"微弱的虫鸣"),
    re.compile(r"淡淡的草木清香"),
    re.compile(r"夹杂着一丝若有若无的"),
)

_AI_INNER_DRAMA_PATTERNS = (
    re.compile(r"无数念头.*脑海中闪过"),
    re.compile(r"心底深处.*声音"),
    re.compile(r"一股莫名的.*涌上心头"),
    re.compile(r"不知为何，心中竟泛起"),
    re.compile(r"陷入了深深的沉思"),
    re.compile(r"心中微沉"),
)

_AI_SENTENCE_STARTERS = ("下一刻，", "与此同时，", "不知过了多久，", "就在这时，", "刹那间，", "伴随着一声")

_AI_NAMING_PATTERNS = re.compile(r"青云宗|天玄门|暗影殿|幽冥阁|太虚门|九幽阁|万剑阁|合欢宗|落霞宗|焚天谷|叶天|楚凡|陆轩|苏清歌|夜无极|林峰|萧炎|顾长歌|沈清秋")

_AI_METAPHOR_PATTERNS = (
    "宛如断线的风筝", "如同一头暴怒的", "仿佛风中残烛",
    "宛如离弦之箭", "如同一道闪电",
)

_AI_CLICHE_DIALOGUES = (
    re.compile(r"你.*究竟是谁"),
    re.compile(r"呵，有点意思"),
    re.compile(r"既然你找死"),
    re.compile(r"给过你机会了"),
    re.compile(r"真是不自量力"),
)

_AI_FILLER_PATTERNS = (
    re.compile(r"不知过了多久.*时间仿佛在此刻停滞"),
    re.compile(r"天地间仿佛只剩下"),
    re.compile(r"气氛一时间有些微妙"),
    re.compile(r"思绪渐渐飘远"),
)

_AI_REPEAT_PATTERNS = (
    re.compile(r"静静地躺在.*泛着.*光泽"),
    re.compile(r"阳光透过.*斑驳的"),
)

_AI_LOGIC_FLAW_PATTERNS = (
    re.compile(r"然而与此同时"),
    re.compile(r"面无表情.*冷冷一笑"),
)

def check_ai_smell(text: str) -> List[str]:
    """检测文本中的 AI 味特征（返回发现的提示列表）"""
    if not text:
        return []
    findings = []

    # 1. 破折号滥用
    dash_count = text.count("——")
    if dash_count >= 3:
        findings.append(f"破折号过多（出现 {dash_count} 次），易打断网文行文节奏")

    # 2. 章末刻意升华（检测末尾 300 字）
    tail = text[-300:] if len(text) > 300 else text
    for pat in _AI_SUBLIMATION_PATTERNS:
        if pat.search(tail):
            findings.append("章末疑似出现刻意升华或虚浮哲理感慨，建议戛然而止在具体情境")
            break

    # 3. 常用转折句式（不是而是变体）
    for pat in _AI_TRANSITION_PATTERNS:
        if pat.search(text):
            findings.append("包含 AI 典型辩证转折句式（「不是...而是...」变体），建议直接陈述事实")
            break

    # 4. 声音/气味公式化堆砌
    for pat in _AI_SENSORY_PATTERNS:
        if pat.search(text):
            findings.append("包含公式化声音/气味描写（如「空气中弥漫.../隐隐传来...」），建议剔除无用感官堆砌")
            break

    # 5. 虚浮内心戏
    for pat in _AI_INNER_DRAMA_PATTERNS:
        if pat.search(text):
            findings.append("包含虚浮内心戏（如「无数念头闪过/莫名的情绪涌上」），应落实为微动作或即时抉择")
            break

    # 6. 万能开头与机械断句
    starter_hits = [s for s in _AI_SENTENCE_STARTERS if s in text]
    if len(starter_hits) >= 2:
        findings.append(f"高频出现 AI 万能切入开头（「{'、'.join(starter_hits)}」），建议自然衔接段落")

    # 7. 典型 AI 套词
    cliche_hits = [w for w in _AI_CLICHE_WORDS if w in text]
    if cliche_hits:
        findings.append(f"包含典型 AI 套词（「{'、'.join(cliche_hits[:3])}」等），建议替换为自然白描")

    # 8. 过度严谨/论文说明腔
    rigorous_hits = [w for w in _AI_OVER_RIGOROUS_WORDS if w in text]
    if rigorous_hits:
        findings.append(f"出现论文说明腔词汇（「{'、'.join(rigorous_hits[:2])}」），小说叙述应更口语具象")

    # 9. 多此一举的俗套比喻
    metaphor_hits = [w for w in _AI_METAPHOR_PATTERNS if w in text]
    if metaphor_hits:
        findings.append(f"包含多此一举的俗套比喻（「{'、'.join(metaphor_hits[:2])}」），直接陈述事实更具力量")

    # 10. 套路版反派/嘲讽对话
    for pat in _AI_CLICHE_DIALOGUES:
        if pat.search(text):
            findings.append("出现模板化反派嘲讽台词，建议改写为贴合人物性格的自然对话")
            break

    # 11. AI 滥俗命名
    if _AI_NAMING_PATTERNS.search(text):
        findings.append("命中 AI 高频滥俗人物/宗门命名特征（如天玄/暗影/叶天等），建议起名更具辨识度")

    # 12. 水文充数/无实质剧情推进
    for pat in _AI_FILLER_PATTERNS:
        if pat.search(text):
            findings.append("出现典型水文填充句式（如「时间仿佛在此刻停滞/天地间只剩下」），未推进有效剧情信息")
            break

    # 13. 无关道具与环境反复描写
    for pat in _AI_REPEAT_PATTERNS:
        if pat.search(text):
            findings.append("检出无关道具或静物光影公式化描写，建议聚焦情节核心")
            break

    # 14. 逻辑漏洞与矛盾
    for pat in _AI_LOGIC_FLAW_PATTERNS:
        if pat.search(text):
            findings.append("检出疑似神态或逻辑衔接矛盾（如「然而与此同时」），请核对上下文连贯性")
            break

    return findings

def analyze_issues(
    original: str,
    profile: Optional[Dict[str, Any]] = None,
    known_names: Optional[List[str]] = None,
    paragraph_policy: str = "smart",
) -> List[Dict[str, Any]]:
    """
    纯程序检测目标文本的缺陷，产出「为什么这样改」解释项（确定性可复算）；
    每项 {code, severity, message, fix_hint}。Value 顺序与章节质量公式对齐：
    情绪不足 → 增强动作与心理反应；节奏偏慢 → 压缩重复描写；段落过密 → 按节点重新分段。
    paragraph_policy 决定段落判定的调档（与分析链路的段落节奏档一致）。
    """
    issues: List[Dict[str, Any]] = []

    # 1) 段落结构（第九门禁复用，随段落节奏档调档）
    para = ParagraphEngine.check(original, profile, paragraph_policy)
    if para.get("checked"):
        if para.get("verdict") == "fail":
            issues.append({
                "code": "para_density",
                "severity": "high",
                "message": f"段落过密：{'；'.join(para.get('issues', [])[:2])}",
                "fix_hint": "按动作/信息节点重新分段，段落长度贴合本书习惯",
            })
        elif para.get("verdict") == "warn":
            issues.append({
                "code": "para_rhythm",
                "severity": "medium",
                "message": f"段落节奏偏弱：{'；'.join(para.get('issues', [])[:2])}",
                "fix_hint": "调整段落疏密，让动作/对话/心理独立成段",
            })
        # 无换行长文（checked=false 且文本偏长）→ 提示分段
        elif not para.get("checked") and len(original) > 120:
            issues.append({
                "code": "para_block",
                "severity": "medium",
                "message": "文本为无换行长文，移动端阅读体验差",
                "fix_hint": "按动作/对话/环境/情绪转折切分段落",
            })

    # 2) 情绪密度（复用 benchmark 情绪词表 + narrative 情感词族）
    try:
        from app.services.chapter_benchmark import _EMOTION_WORDS
        from app.core import narrative_engine as ne
        words = [w for w in ne._content_words(original)]
        emotion_hits = sum(1 for w in words if ne._match_family(w) == "情感" or w in _EMOTION_WORDS)
        density = emotion_hits * 1000 / max(len(original), 1)
        if density < 2.0 and len(original) >= 80:
            issues.append({
                "code": "emotion_weak",
                "severity": "medium",
                "message": f"情绪密度偏低（{density:.1f} 词/千字）",
                "fix_hint": "增强人物动作与心理反应，让情绪可感知",
            })
    except Exception as exc:
        logger.debug("[EnhancementValidator] Suppressed: %s", exc)

    # 3) 节奏：句均长 + 单句占比
    try:
        from app.core import narrative_engine as ne
        sents = [s for s in ne.NarrativeEngine._split_sents(original) if ne._clean_sent(s)]
        if sents:
            avg = sum(len(ne._clean_sent(s)) for s in sents) / len(sents)
            if avg > 45 and len(sents) >= 3:
                issues.append({
                    "code": "rhythm_slow",
                    "severity": "medium",
                    "message": f"句均长 {avg:.0f} 字，叙述偏拖沓",
                    "fix_hint": "压缩重复描写，长短句错落",
                })
    except Exception as exc:
        logger.debug("[EnhancementValidator] Suppressed: %s", exc)

    # 4) 重复检测（句子级 5-gram Dice 自重复，复用 narrative 引擎原语）
    try:
        from app.core import narrative_engine as ne
        sents = [s for s in ne.NarrativeEngine._split_sents(original) if ne._clean_sent(s)]
        if len(sents) >= 3:
            cases = 0
            hits = 0
            for i in range(len(sents)):
                for j in range(i + 1, min(i + 4, len(sents))):
                    a, b = ne._char_ngrams(sents[i]), ne._char_ngrams(sents[j])
                    if a and b and ne._dice(a, b) >= 0.55:
                        hits += 1
                    cases += 1
            ratio = hits / max(cases, 1)
            if ratio > 0.12:
                issues.append({
                    "code": "repetition",
                    "severity": "medium",
                    "message": f"句子间重复偏高（{ratio:.0%} 的相邻句对高度相似）",
                    "fix_hint": "改写重复表述，用更经济的表达",
                })
    except Exception as exc:
        logger.debug("[EnhancementValidator] Suppressed: %s", exc)

    # 5) AI 味综合体检（章末升华/破折号/套词/比喻/过度严谨）
    try:
        ai_findings = check_ai_smell(original)
        for finding in ai_findings[:3]:
            issues.append({
                "code": "ai_smell",
                "severity": "medium",
                "message": finding,
                "fix_hint": "执行「去除AI味」增强，消除机器腔调与套话",
            })
    except Exception as e:
        logger.warning(f"[EnhancementValidator] AI味诊断异常: {e}")

    return issues


# ---------------- 主校验入口 ----------------

def validate_output(
    original: str,
    revised: str,
    locked_spans: Optional[List[Dict[str, Any]]] = None,
    profile: Optional[Dict[str, Any]] = None,
    known_names: Optional[List[str]] = None,
    change_limit: float = 0.35,
    intensity_label: str = "标准",
    paragraph_policy: str = "smart",
) -> Dict[str, Any]:
    """
    统一校验（V2 §10 四类检查全落位）。返回 {verdict: pass|warn|fail, gates, issues}。

    verdict = fail 触发条件（按优先级）：
      锁定破坏 / Prompt 泄漏 / 异常格式 / 内容完整性 —— 调用方直接作废（不重试）；
      段落 fail —— 调用方做二次定向修正（仍保留内容、无泄漏、格式正确的前提）。
    POV/实体/改动率只影响 warn。
    """
    gates: Dict[str, Any] = {}
    issues: List[str] = []

    # 1) 锁定 span（最高优先）
    locked = check_locked_spans(original, revised, locked_spans or [])
    gates["locked"] = locked

    # 2) Prompt 泄漏（V2 FAIL 门）
    leak = check_prompt_leak(revised or "")
    gates["prompt_leak"] = leak
    if not leak.get("ok"):
        issues.append(leak["message"])

    # 3) 异常输出/格式（V2 FAIL 门）
    fmt = check_output_format(revised or "")
    gates["format"] = fmt
    if not fmt.get("ok"):
        issues.append(fmt["message"])

    # 4) 内容完整性（V2 FAIL 门）
    comp = check_content_completeness(original or "", revised or "")
    gates["completeness"] = comp
    if not comp.get("ok"):
        issues.append(comp["message"])

    # 5) 视角（WARN）
    pov_msg = check_pov(original, revised)
    gates["pov"] = {"ok": pov_msg is None, "message": pov_msg}
    if pov_msg:
        issues.append(pov_msg)

    # 6) 新增实体（WARN）
    ent_msg = check_new_entities(original, revised, known_names or [])
    gates["entities"] = {"ok": ent_msg is None, "message": ent_msg}
    if ent_msg:
        issues.append(ent_msg)

    # 7) 段落结构（FAIL → 二次修正；随段落节奏档调档）
    para = ParagraphEngine.check(revised, profile, paragraph_policy)
    gates["paragraph"] = para
    if para.get("checked") and para.get("verdict") == "fail":
        issues.append("；".join(para.get("issues", [])[:2]))

    # 8) 改动幅度（仅 WARN）
    ratio = _change_ratio(original or "", revised or "")
    gates["change_ratio"] = ratio
    if ratio > change_limit:
        issues.append(f"改动幅度 {ratio:.0%} 超过「{intensity_label}」建议上限 {change_limit:.0%}（提示，不阻断）")

    # 9) AI 味专项后置体检（WARN）
    ai_findings = check_ai_smell(revised or "")
    gates["ai_smell"] = {"ok": len(ai_findings) == 0, "findings": ai_findings}
    for f in ai_findings:
        issues.append(f)

    if not locked.get("ok"):
        verdict = "fail"
    elif not leak.get("ok") or not fmt.get("ok") or not comp.get("ok"):
        verdict = "fail"
    elif para.get("checked") and para.get("verdict") == "fail":
        verdict = "fail"
    elif issues:
        verdict = "warn"
    else:
        verdict = "pass"

    return {
        "verdict": verdict,
        "gates": gates,
        "issues": issues,
        "paragraph_policy": paragraph_policy,
    }