# -*- coding: utf-8 -*-
"""百书熔炉·阶段一方案质量闸门。

契约、校验、续轮提示词必须同批对齐（2026-12-18 四批改造）：
阶段感知校验——按本轮实际产出的最高阶段查对应清单，不再「任一阶段
齐全即过」（方向判断写得再好，也不能替假候选/缺包装的扩写过关）：
  · 方向判断：可迁移基因 + 关键分歧 + 读者承诺 a/b + 欲望终点 + 标签一致性
  · 候选清单：≥8 个真差异（或少列并说明）+ 灵感类型/五项变量表 + 差异度程序检
  · 单方案扩写：核心脑洞 + 书名自评 + 简介 + 微试演 + 循环表 + 三轮预演
    + ≥2 交叉点 + ≥3 漏洞 + 基因三列映射 + 语义自检证据句
程序只查字段、计数与重复度；语义判断（情绪 a/b 是否成立、是否机制换皮）
不假装程序化，进续轮提示词要求模型给证据句自检。
本模块只做确定性文本检查，不调模型、不碰数据库。
"""
from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher

_PLAN_HEADING_RE = re.compile(
    r"(?:^|\n)\s*(?:#{1,4}\s*)?(?:\*\*)?(?:方案|方向)\s*"
    r"([一二三四五六七八九十百0-9A-Za-z]{1,3})(?:\*\*)?"
)
_TABLE_LINE_RE = re.compile(r"^\s*\|.+\|\s*$", re.MULTILINE)
# 源书角色标签的通用形态（不写死人名）：「老油条：某某型，」或「某某型角色」。
# 引擎类型如「逆向改造试错型」不在此列（字数与句式都不同）。
_SOURCE_TYPE_RE = re.compile(
    r"(?:[：:]\s*[\u4e00-\u9fff]{2,3}型[，。；]|[\u4e00-\u9fff]{2,3}型(?:角色|人物|主角|对手|盟友|反派))"
)
# 伪精确数值：物理单位类（65000N / ±0.2mm）+ 叙事数值类（系数/封顶/冷却/配比）。
_FAKE_PRECISION_RE = re.compile(
    r"(?<![A-Za-z0-9])\d+(?:\.\d+)?\s*(?:N|mm|cm|毫米|厘米|℃|°C|毫升|ml)(?![A-Za-z])"
)
_NARRATIVE_NUMBER_RES = [
    re.compile(r"(?:折算)?系数\s*(?:为|是|=|:|：)?\s*\d+(?:\.\d+)?"),
    re.compile(r"封顶\s*\+?\d+(?:\.\d+)?\s*(?:阶|级|层|次)?"),
    re.compile(r"冷却\s*\d+(?:\.\d+)?\s*(?:章|天|小时|分钟|次)"),
    re.compile(r"(?:压抑|释放|爽点|配比|比例)[^。\n]{0,10}?\d+\s*[:：]\s*\d+"),
]
_JUSTIFY_WORDS = ("推导", "依据", "试演", "测算", "因为", "按前", "实测", "改定性", "作废", "更正")
# 候选标题实际形态（accept1 实测模型输出 **候选 1｜灵感类型：设定**，
# 旧正则只认 1. **标题**，抽块为 0 后差异度检被短路）：
#   1. **标题** / **候选 1｜标题** / **候选1：标题** / ### 候选 1 标题
_CANDIDATE_RE = re.compile(
    r"(?m)^\s*(?:#{1,4}\s*)?(?:"
    r"\d{1,2}[.、]\s*\*\*([^*]{2,60})\*\*"
    r"|\*\*\s*候选\s*\d{1,2}\s*[｜|:：、.]\s*([^*]{2,60}?)\s*\*\*"
    r"|\*\*\s*候选\s*\d{1,2}\s+([^*]{2,60}?)\s*\*\*"
    r"|候选\s*\d{1,2}\s*[｜|:：、.]\s*(.{2,60}?)\s*$"
    r")"
)
# 通用机制词表（查候选是否同一发动机换场景，不绑定具体源书）
_MECHANISM_LEXICON = (
    "合成", "系统", "面板", "签到", "抽奖", "模拟", "推演", "规则怪谈", "拍卖",
    "交易", "经营", "领地", "召唤", "御兽", "副本", "直播", "迪化", "词条",
    "觉醒", "职业", "拾荒", "复制", "吞噬", "进化", "重生", "空间", "读心",
    "预知", "回档", "炼金", "锻造", "种植", "养殖", "收徒", "宗门",
)
_VARIABLE_FIELDS = ("机制", "欲望", "冲突", "回报", "舞台")
_SEMANTIC_CHECKS = ("情绪 a/b", "精准打脸", "计划—意外", "创新三问")


def _plan_numbers(text: str) -> list[str]:
    seen: list[str] = []
    for match in _PLAN_HEADING_RE.finditer(text):
        value = match.group(1)
        if value.isascii() and value.isalpha():
            value = value.upper()
        if value not in seen:
            seen.append(value)
    return seen


def fusion_plan_count(text: str) -> int:
    """当前文本可识别的方案套数（方案一 / 方向二 / 方案 A 都算一套）。"""
    return len(_plan_numbers(str(text or "")))


def _candidate_blocks(body: str) -> list[tuple[str, str]]:
    """抽编号加粗标题的候选块：[(标题, 块正文)]，去重同名标题（续轮拼接防重复计数）。"""
    matches = list(_CANDIDATE_RE.finditer(body))
    blocks: list[tuple[str, str]] = []
    seen_titles: set[str] = set()
    for idx, m in enumerate(matches):
        raw = next((g for g in m.groups() if g), "")
        # **候选 N｜灵感类型：设定** 形态的捕获组是类型标注不是标题，
        # 用序号兜底成唯一标题，避免同类型候选被去重误杀。
        title = raw.strip().strip("《》")
        if title.startswith("灵感类型"):
            title = f"候选{idx + 1}·{title}"
        if title in seen_titles:
            continue
        seen_titles.add(title)
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        blocks.append((title, body[m.start():end]))
    return blocks


def _dominant_term(blocks: list[tuple[str, str]]) -> tuple[str, int]:
    best, best_n = "", 0
    for term in _MECHANISM_LEXICON:
        n = sum(1 for _t, text in blocks if term in text)
        if n > best_n:
            best, best_n = term, n
    return best, best_n


def _variable_values(blocks: list[tuple[str, str]], field: str) -> list[str]:
    values = []
    for _t, text in blocks:
        m = re.search(field + r"\s*[=：:]\s*([^；;，,。\n|]{1,30})", text)
        if m:
            values.append(m.group(1).strip())
    return values


def _candidate_issues(body: str, blocks: list[tuple[str, str]]) -> list[str]:
    issues: list[str] = []
    n = len(blocks)
    if n == 0:
        # 抽不到候选块不许被「凑不满」短路放行（accept1：格式不匹配抽块 0，
        # 正文含凑不满即过关，变量表/差异度检实际没运行）。
        issues.append("未识别到候选清单：按「**候选 N｜标题**」逐个列候选，"
                      "每个标灵感类型+变量表；凑不满也要把已有的逐个列清")
        return issues
    if n < 8 and not any(k in body for k in ("凑不满", "真差异不足", "少列")):
        issues.append(f"候选只有 {n} 个且未说明真差异不足：列满 8-12 个真差异，或少列并说明差在哪")
    with_vars = sum(
        1 for _t, text in blocks
        if sum(1 for f in _VARIABLE_FIELDS if f in text) >= 4
    )
    if with_vars < (n + 1) // 2:
        issues.append("候选缺变量表：每个候选须标灵感类型（高潮/情绪/设定）+ 机制/欲望/冲突/回报/舞台五项")
    if not any("灵感类型" in text or re.search(r"[（(](设定|情绪|高潮)[）)]", text)
               for _t, text in blocks):
        issues.append("候选未标灵感类型（高潮/情绪/设定）")
    # 三处续看点（合同4.23）：每个候选逐个答清，缺任一处不算选题完成
    try:
        from app.core.wangwen_checks import retention_point_missing
        lack = [title for title, text in blocks if retention_point_missing(text)]
        if lack:
            issues.append(
                f"候选缺三处续看点：{len(lack)}/{n} 个未答清开篇钩/中段追更点/结尾回收"
                f"（如「{lack[0]}」）；每个候选逐项写具体场面或承诺，答不出明示不假过")
    except Exception:
        pass
    # 差异度：同一机制词覆盖绝大多数候选，且变量表证明不了欲望/回报差异 => 换皮灌水
    term, hits = _dominant_term(blocks)
    if n >= 6 and hits >= max(6, int(n * 0.7 + 0.5)):
        desires = _variable_values(blocks, "欲望")
        returns = _variable_values(blocks, "回报")
        varied = (
            len(desires) >= n // 2 and len(set(desires)) >= max(4, n // 2)
            and len(returns) >= n // 2 and len(set(returns)) >= max(4, n // 2)
        )
        if not varied:
            issues.append(
                f"候选差异度不足：「{term}」出现在 {hits}/{n} 个候选中，"
                "只换场景道具地图按同一个计；重列真差异候选（主发动机/行动单位/胜利判定至少错开两项）"
            )
    # 标题相似度：多对高度相似同样是灌水信号
    titles = [re.sub(r"[《》\s：:·\-—]", "", t) for t, _x in blocks
              if not re.match(r"候选\d+·灵感类型", t)]
    similar_pairs = 0
    for i in range(len(titles)):
        for j in range(i + 1, len(titles)):
            if SequenceMatcher(None, titles[i], titles[j]).ratio() > 0.75:
                similar_pairs += 1
    if similar_pairs >= 3:
        issues.append(f"候选标题高度相似 {similar_pairs} 对：疑似同一脑洞换名灌水，重列")
    # 近亲换皮：机制+欲望+回报三项变量组合相同（或两项同且主发动机词同）
    # 的候选对过多 = 同一脑洞换场景（accept1 的 1/5/9/11、2/8/10 型）。
    combos = []
    for _t, text in blocks:
        vals = []
        for f in ("机制", "欲望", "回报"):
            m = re.search(f + r"\s*[=：:]\s*([^；;，,。\n|]{1,30})", text)
            vals.append(re.sub(r"\s+", "", m.group(1)) if m else "")
        combos.append(tuple(vals))
    kin_pairs = 0
    for i in range(len(combos)):
        for j in range(i + 1, len(combos)):
            same = sum(1 for a, b in zip(combos[i], combos[j]) if a and a == b)
            if same >= 3:
                kin_pairs += 1
    if kin_pairs >= 3:
        issues.append(f"候选近亲换皮 {kin_pairs} 对（机制/欲望/回报组合相同）："
                      "只换场景道具按同一个计，重列真差异")
    return issues


def _direction_issues(body: str) -> list[str]:
    missing = []
    if "可迁移基因" not in body:
        missing.append("可迁移基因")
    if "关键分歧" not in body:
        missing.append("关键分歧")
    if not any(k in body for k in ("读者承诺", "想看的 a", "a/b", "情绪 a")):
        missing.append("读者承诺 a/b 一句")
    if not ("欲望" in body and "终点" in body):
        missing.append("主角欲望与终点一句")
    if "标签一致性" not in body:
        missing.append("标签一致性自查")
    return [f"方向判断缺：{'、'.join(missing)}"] if missing else []


def _question_text(questions) -> str:
    """提问卡题面+选项拼成可查文本（dict/list/str 兼容）。"""
    parts: list[str] = []
    for q in questions or []:
        if isinstance(q, dict):
            parts.append(str(q.get("question") or q.get("title") or ""))
            for opt in q.get("options") or []:
                parts.append(str(opt.get("label") if isinstance(opt, dict)
                                 else opt))
        else:
            parts.append(str(q))
    return " ".join(parts)


def direction_question_issues(questions) -> list[str]:
    """方向题卡面检查（批4）：a/b、欲望终点、标签取舍必须直接问作者，
    只在正文含关键词不算。questions=None 表示未知（旧调用兼容不查）。"""
    if questions is None:
        return []
    text = _question_text(questions)
    missing = []
    if not any(k in text for k in ("a/b", "情绪", "读者想看", "恐惧")):
        missing.append("情绪 a/b 题（读者想看的 a / 恐惧的 b 二选一主项）")
    if not ("欲望" in text and "终点" in text):
        missing.append("主角欲望终点题")
    if "标签" not in text:
        missing.append("标签取舍题（冲突选边/主标签保留）")
    return [f"方向题卡面未直接问：{'、'.join(missing)}"
            "（须在 ask_user_question 题面问作者，不许只在正文自填）"] if missing else []


_RECOMMEND_WORDS = ("最强", "最贴", "推荐", "首选", "最优", "最好")


def candidate_question_issues(body: str, blocks, questions) -> list[str]:
    """候选挑选题卡与正文一致性（线A实测：质检续轮重列8候选后，
    旧卡仍写10个、选项含已不存在的候选且描述带推荐语，作者挑的是
    过期卡）。卡面选项须能在正文候选标题中找到，题面候选数须与正文
    一致，选项描述禁止推荐语（禁止自己推荐自己拍板）。"""
    if questions is None:
        return []
    issues: list[str] = []
    titles = [t for t, _ in blocks]
    norm = lambda s: re.sub(r"[\s《》「」『』【】（）()：:·\-—–,.，。!！?？、/\\|“”\"'‘’]+", "", str(s or "")).lower()
    body_norm = norm(body)
    for q in questions or []:
        if not isinstance(q, dict):
            continue
        qtext = str(q.get("question") or "")
        m = re.search(r"(\d{1,2})\s*个候选", qtext)
        if m and titles and int(m.group(1)) != len(titles):
            issues.append(
                f"挑选题卡候选数与正文不一致：卡面 {m.group(1)} 个、正文 {len(titles)} 个，"
                "须按本轮正文重新调用 ask_user_question 发卡")
        for opt in q.get("options") or []:
            if not isinstance(opt, dict):
                continue
            label = str(opt.get("label") or "")
            desc = str(opt.get("description") or "")
            # 选项标签去掉「候选N｜」前缀后须出现在正文候选标题中
            core = re.sub(r"^候选\s*\d{1,2}\s*[｜|:：、.]\s*", "", label).strip()
            if core and norm(core) not in body_norm:
                issues.append(
                    f"挑选题卡选项「{label}」不在本轮正文候选中（过期卡），"
                    "须按本轮正文重新调用 ask_user_question 发卡")
            if any(w in desc or w in label for w in _RECOMMEND_WORDS):
                issues.append(
                    f"挑选题卡选项「{label}」含推荐语：禁止自己推荐自己拍板，"
                    "选项只写机制/舞台/代价的客观区别")
    return issues


def _expansion_issues(body: str) -> list[str]:
    checks = [
        ("核心脑洞", "核心脑洞" in body),
        ("书名（100 分表自评）", "书名" in body and any(k in body for k in ("自评", "100 分", "100分"))),
        ("简介", "简介" in body),
        ("第 1 章微试演", "微试演" in body),
        ("一卷循环表", "循环表" in body),
        ("三轮升级预演", any(k in body for k in ("三轮升级", "三轮预演"))),
        ("≥2 个交叉点", body.count("交叉点") >= 2),
        ("≥3 类漏洞", body.count("漏洞") >= 3),
        ("基因三列映射", any(k in body for k in ("三列映射", "抽象内核"))),
        ("语义自检证据句", sum(1 for k in _SEMANTIC_CHECKS if k in body or k.replace(" ", "") in body) >= 3),
        ("八股+悬念线（金手指首秀悬念源，合同4.14）",
         any(k in body for k in ("悬念线", "悬念源"))),
    ]
    missing = [name for name, ok in checks if not ok]
    issues = [f"单方案扩写缺交付项：{'、'.join(missing)}（缺任一不算扩写完成）"] if missing else []
    # 脑洞九模块机械检查（合同4.13）：扩写与对话写脑洞同口径，P1 项进质检续轮
    try:
        from app.core.wangwen_checks import (check_brainhole_framework,
                                             check_payoff_ledger)
        for it in check_brainhole_framework(body):
            if it.get("level") == "P1":
                # 质检补齐段是服务端追加的接缝：补件模块必然出现在
                # 已写模块之后，顺序检按首次出现判会误杀补齐合并；
                # 缺模块仍拦，只豁免接缝造成的顺序项
                if "【质检补齐】" in body and "九模块顺序" in it["rule"]:
                    continue
                issues.append(f"{it['rule']}：{it['evidence']}。{it['fix']}")
        if "爽点" in body and "章" in body:
            for it in check_payoff_ledger(body):
                issues.append(f"{it['rule']}：{it['evidence']}。{it['fix']}")
    except Exception:
        pass
    return issues


def _stage_of(body: str, blocks: list[tuple[str, str]]) -> str:
    """按实际产出的最高阶段判定：candidates / expansion / direction / none。"""
    if len(blocks) >= 8:
        return "candidates"
    is_expansion = (
        "核心脑洞" in body
        or ("交叉点" in body and "漏洞" in body
            and any(k in body for k in ("微试演", "循环表", "书名")))
    )
    if is_expansion:
        return "expansion"
    if blocks or "候选" in body:
        return "candidates"
    if any(k in body for k in ("可迁移基因", "关键分歧", "方向判断")):
        return "direction"
    return "none"


def _global_issues(body: str) -> list[str]:
    issues: list[str] = []
    if _SOURCE_TYPE_RE.search(body):
        issues.append("出现源书角色标签：改写成原创欲望/恐惧/缺陷，并自检是否沿用源书人名/地名/金手指原名/原样桥段（机制换皮）")
    if _FAKE_PRECISION_RE.search(body):
        issues.append("出现伪精确数值：改成定性代价")
    seam = body.find("【质检补齐】")
    supplement = body[seam:] if seam >= 0 else ""
    for pattern in _NARRATIVE_NUMBER_RES:
        for m in pattern.finditer(body):
            window = body[max(0, m.start() - 60):m.end() + 60]
            # 补件已声明该数值改定性/作废：基底旧值靠更正段纠正，
            # 追加补件删不掉基底文本，不无限续轮（复测A实测）
            core = re.sub(r"\s+", "", m.group(0))
            if seam >= 0 and core in re.sub(
                    r"\s+", "", supplement) and any(
                    w in supplement for w in ("改定性", "作废", "更正")):
                continue
            if not any(w in window for w in _JUSTIFY_WORDS):
                issues.append(f"叙事数值无依据：「{m.group(0)}」须附推导或试演位置，无依据改定性")
                return issues
    return issues


def validate_fusion_stage1(text: str, expected_stage: str = "", questions=None) -> list[str]:
    """阶段感知校验：查本轮最高阶段的清单，低阶段齐全不能替高阶段过关。

    expected_stage 来自落库状态机时以它为准（expansion 阶段即使文本含
    「候选」也按扩写清单查，拒绝补读/重列候选的文本过不了扩写关）；
    为空才按文本推断（冷启动兼容）。
    """
    body = str(text or "")
    if expected_stage in ("blueprint", "done"):
        # 阶段二蓝图不走阶段一清单（accept2 round4 实测：蓝图文本被
        # 文本推断成 candidates，质检续轮把流程拉回重列候选）。
        # 但章纲承诺-兑现账要查（线C：爽点兑现最大短板，章纲弱兑现/
        # 只吊不给在蓝图阶段拦下，不等正文写完才发现）。
        issues = _global_issues(body)
        if "爽点" in body and "章" in body:
            try:
                from app.core.wangwen_checks import check_payoff_ledger
                for it in check_payoff_ledger(body):
                    issues.append(f"{it['rule']}：{it['evidence']}。{it['fix']}")
            except Exception:
                pass
        return issues
    issues = _global_issues(body)
    blocks = _candidate_blocks(body)
    stage = expected_stage if expected_stage in (
        "direction", "candidates", "expansion") else _stage_of(body, blocks)
    if expected_stage == "expansion" and len(blocks) >= 4:
        # 编号加粗标题（九模块/漏洞编号等）会被误抽成候选块；
        # 扩写交付项齐全时不判回退，补齐接缝后基底块数也不再阻断
        # （追加补件删不掉基底，复测A实测合并校验永远不过）。
        # 只有扩写缺项且未进补齐时才判重列，并同时报缺项不掩盖。
        exp_issues = _expansion_issues(body)
        if exp_issues and "【质检补齐】" not in body:
            issues.append("已挑定候选后重列了候选清单：禁止回退，只扩写挑定的那一个并补齐交付项")
            issues += exp_issues
            return issues
    if stage == "candidates":
        issues += _candidate_issues(body, blocks)
        issues += candidate_question_issues(body, blocks, questions)
    elif stage == "expansion":
        issues += _expansion_issues(body)
    elif stage == "direction":
        issues += _direction_issues(body)
        issues += direction_question_issues(questions)
    else:
        issues.append("阶段一未产出方向判断、候选清单（≥8）或单方案扩写")
    return issues


_SEMANTIC_TAIL = (
    "语义自检（给证据句，不许空喊）：情绪 a/b 是否只有一个主项、精准打脸是否成立"
    "（轻视先落到主角、主角主动兑现、反应分层）、计划—意外是否成立、创新三问"
    "（元素频率/设定是否绑非它不可的冲突/读者群是否定位）；"
    "并自检机制换皮：抽掉源书专名后与源书推进动作是否仍一致，一致即重写。"
)


def build_fusion_retry_prompt(issues: list[str]) -> str:
    """方向阶段补全：只补缺项，不重复已写内容，不进候选/扩写。"""
    lines = "\n".join(f"- {item}" for item in issues) or "- 阶段一输出未达契约"
    return (
        "阶段一还缺下面这些内容，请按「先讨论方向、再出方案、后拍板」的顺序输出完整版方向判断全文（上一遍已被系统撤回，作者看不到，只补缺件引用上文等于缺失）：\n"
        f"{lines}\n\n"
        "补全硬要求：先给我不超过 15 行的方向判断（可迁移基因 + 关键分歧 + 读者承诺 a/b 一句 + "
        "主角欲望与终点一句 + 标签一致性自查），基因用三列映射（源书机制带章节证据位标[事实]/"
        "抽象内核标[推断]/新映射），并立即调用 ask_user_question 提 3-4 个方向选择题，"
        "卡面必须直接问：①情绪 a/b（读者想看的 a / 恐惧的 b 二选一主项，题面写明 a/b）"
        "②主角欲望终点（最终要得到什么）③标签取舍（冲突选边或主标签保留哪个，题面写明标签）"
        "④金手指形态 / 世界规则基调 / 爽点重心 / 主角底色任选一题，每题 2-4 个选项，"
        "提完结束本轮等我回答，禁止只在正文末尾问一句，也禁止替我选推荐项继续。"
        "不要列候选、不要扩写方案、不要进入阶段二，不要提前展开 20 项，"
        "不要用源书角色标签，不要写无依据的精确数值。\n" + _SEMANTIC_TAIL
    )


def build_fusion_plan_prompt(issues: list[str]) -> str:
    """方向已确认但候选未达标：重列真差异候选，不重复方向判断。"""
    lines = "\n".join(f"- {item}" for item in issues) or "- 阶段一候选清单未完成"
    return (
        "方向已经通过前面的选项卡确认过了，不要再重复方向判断，也不要再发方向选择题。"
        "请列 8-12 个真差异候选脑洞：每个以「**候选 N｜标题**」起头，标灵感类型（高潮/情绪/设定）+ 变量表"
        "（机制/欲望/冲突/回报/舞台）+ 主发动机 + 源书基因 + 赛道标签对应；"
        "只换场景道具地图的按同一个计，凑不满 8 个真差异就少列并说明，不许灌水；"
        "禁止自己推荐自己拍板、禁止同时扩写多套；评分必须给依据，无依据不打分；"
        "每本源书必须交代基因或弃用理由。列完调用 ask_user_question 让我挑 1 个，"
        "提完结束本轮等我回答，禁止只在正文末尾问一句。\n"
        f"当前未达标项：\n{lines}\n"
        "不要重复已经写过的读后拆解，不要进入阶段二，不要提前展开 20 项，"
        "不要用源书角色标签，不要写无依据的精确数值。\n" + _SEMANTIC_TAIL
    )


def build_fusion_expansion_prompt(issues: list[str]) -> str:
    """扩写缺交付项：只补缺件，不重列候选、不重复已写方案。"""
    lines = "\n".join(f"- {item}" for item in issues) or "- 单方案扩写未完成"
    return (
        "挑定的单方案还缺交付项。上一遍已被系统撤回、作者看不到：请输出补齐后的完整扩写全文（全部交付项都在这一遍里），不要只写缺件、不要引用「上轮已交付」，不要重列候选、不要重复方向判断、不要换方案：\n"
        f"{lines}\n"
        "篇幅纪律（线A实测扩写在约3000字处截断丢书名简介）：全文控制在4500字内，"
        "每模块只写结论句不展开论证，书名+简介放在全文最前面先交付，"
        "写完全部交付项之前禁止调用 ask_user_question（提前发卡=截断）；"
        "补全标准：书名按认知合同 100 分表逐项自评 + 简介（卖点/主角/当前矛盾）；"
        "第 1 章微试演（300 字立主角与危机、1000 字内爽点或强期待、人物≤3、"
        "首冲突主动用金手指且首秀带悬念线（合同4.14八股+：异常信息绑亲近之人/身份、过悬念四问、第一章只抛不解），6-9 步节拍 + 变量清单）；一卷循环表（大循环主题 + "
        "实力/地位/宝物三中循环 + 地图势力三层）+ 三轮升级预演；≥2 个五段式交叉点；"
        "≥3 类漏洞各给修复 A/B；基因三列映射表（带章节证据位与[事实]/[推断]标注）；"
        "数字规则附推导或试演位置，无依据改定性；章纲逐章过承诺-兑现账：每章爽点须有结算"
        "（对手付出代价/主角拿到回报，围观变色、算清规则、倒计时亮起不算兑现），大兑现延期须明示"
        "到第几章/何时到期且本章仍给小兑现，兑现须落在主角身上由其主动触发（合同EC-08/4.5/4.14）。"
        "补完调用 ask_user_question 让我拍板"
        "（进入阶段二 / 换备选候选 / 微调），提完结束本轮等我回答。\n" + _SEMANTIC_TAIL
    )


def build_fusion_completion_prompt(issues: list[str], plan_count: int) -> str:
    """已写成旧多套方案形态：停掉旧形态，回到候选制，不补拍板卡。"""
    lines = "\n".join(f"- {item}" for item in issues) or "- 阶段一输出未达候选制契约"
    return (
        f"你本轮写成了 {plan_count} 套方案的旧形态，这不是现在的交付形态，不要再补拍板对比卡，"
        "也不要重新问方向。请回到候选制：列 8-12 个真差异候选（每个标灵感类型 + "
        "机制/欲望/冲突/回报/舞台变量表 + 主发动机 + 源书基因 + 赛道标签对应），"
        "只换场景道具地图的按同一个计，禁止自己推荐自己拍板、禁止同时扩写多套；"
        "列完调用 ask_user_question 让我挑 1 个，提完结束本轮等我回答。\n"
        f"当前未达标项：\n{lines}\n"
        "不要重复已有方案正文，不要进入阶段二，不要提前展开 20 项。\n" + _SEMANTIC_TAIL
    )


# 假通读宣称：源书无正文章节（只有简介样本/骨架）时，正文里出现
# 「已通读/通读第N章」即假报。否定式（未通读/没有通读）是诚实明示，不拦。
_FALSE_READ_RE = re.compile(
    r"(?<!未)(?<!没)(?<!无)(?:已通读|通读了|通读第|通读完|读完了第|已读完第)"
)


def false_readthrough_issues(text: str, degraded_titles) -> list[str]:
    """无正文源书被宣称通读 => 质检问题（线A：简介样本切成「片段1」
    记 lo=hi=1，模型称「已通读第1-1章」）。degraded_titles 为服务端
    判定无正文章节的源书名清单；为空不查。"""
    titles = [str(t).strip() for t in (degraded_titles or []) if str(t).strip()]
    if not titles:
        return []
    body = str(text or "")
    if not _FALSE_READ_RE.search(body):
        return []
    # 补齐接缝后的显式更正（【更正】…未通读）使合并文本整体诚实：
    # 旧宣称保留在上文时靠更正段纠正，不再无限续轮
    seam = body.rfind("【质检补齐】")
    if seam >= 0 and "更正" in body[seam:] and "未通读" in body[seam:]:
        return []
    return [
        "假通读宣称：源书《" + "》《".join(titles) + "》无正文章节"
        "（只有简介样本/骨架），未通读；删除「已通读」表述，"
        "明示降级为样本级/骨架级判断，基因标注[推断]不得标章节证据[事实]"
    ]


def build_fusion_supplement_prompt(issues: list[str], expected_stage: str = "") -> str:
    """只补缺项续写：上一遍正文保留在作者眼前，不整篇重写。

    线A实测整篇重写在同一位置再次截断（每轮约3050字）；补缺项篇幅
    短得多，且已写部分不丢。"""
    lines = "\n".join(f"- {item}" for item in issues) or "- 阶段一交付项未齐"
    return (
        "上一遍正文已保留、作者看得到，不要重写已写部分，不要重复已交付的模块，"
        "不要重列候选、不要重复方向判断、不要换方案。本轮只补下面缺失/不合格的项，"
        "每项以小标题起头写结论句即可，控制篇幅、先补最靠前的缺项：\n"
        f"{lines}\n"
        "补齐标准与原契约一致（书名100分表自评/简介/微试演/循环表/三轮预演/"
        "≥2交叉点/≥3漏洞/基因三列映射/语义自检证据句等缺哪项补哪项）。"
        "没补齐之前禁止调用 ask_user_question、禁止宣称「已全项交付/已完成」；"
        "若缺项含假通读宣称，在补件开头写「【更正】源书无正文章节、未通读，此前通读表述作废，基因均为样本级[推断]」再补其余缺项。"
        "全部补齐并自检无缺后，才可调用 ask_user_question 让作者拍板"
        "（进入阶段二 / 换备选候选 / 微调），提完结束本轮等我回答。\n"
        + _SEMANTIC_TAIL
    )


def build_fusion_degraded_notice(issues: list[str], expected_stage: str = "") -> str:
    """质检重试耗尽后的服务端降级明示（拼在正文末尾落历史）。

    不是模型自述：系统明说未完成、缺什么、怎么续，拍板卡已撤，
    阶段不推进，禁止把本轮当完成交付。"""
    stage_label = {
        "direction": "方向判断", "candidates": "候选清单",
        "expansion": "单方案扩写",
    }.get(expected_stage or "", "本阶段")
    lines = "\n".join(f"- {item}" for item in issues) or "- 交付项未齐"
    return (
        f"\n\n---\n\n【系统质检未通过 · {stage_label}未完成（降级明示）】\n"
        "上面内容经系统质检仍缺项（可能被截断），不算完成交付，"
        "拍板/挑选卡已撤下，阶段不会自动推进。缺项：\n"
        f"{lines}\n"
        "回复「补齐」可只补缺项续写（不重写已写部分）；"
        "回复「不管缺项，就这样继续」则按现有内容强制推进，后果自负。"
    )


def build_fusion_ask_prompt(expected_stage: str = "") -> str:
    """本阶段内容已齐但整轮没调用过提问：强制用真选项卡确认当前阶段。
    方向阶段卡面必须直接问情绪 a/b、欲望终点、标签取舍（批4）。"""
    direction = (
        "方向判断后问 3-4 个方向题，卡面必须直接问：①情绪 a/b"
        "（读者想看的 a / 恐惧的 b 二选一主项，题面写明 a/b）"
        "②主角欲望终点 ③标签取舍（冲突选边/主标签保留，题面写明标签）"
        "④金手指形态/基调/爽点/底色任选一题；"
        if expected_stage in ("", "direction") else "方向判断后问方向选择题；")
    return (
        "本阶段内容已经给出，但你还没有用 ask_user_question 向我确认。"
        "请立刻调用 ask_user_question 确认当前这一步：" + direction +
        "候选清单后让我挑 1 个候选；单方案扩写后让我拍板（至少 3 个选项："
        "按这个方案进入阶段二 / 换备选候选 / 需要微调）。"
        "不要重复正文，不要重复方向判断或候选清单，不要进入阶段二，提完结束本轮等我回答。"
    )


def plan_fusion_stage1_retry(answer: str, asked_user: bool,
                             expected_stage: str = "", questions=None,
                             extra_issues=None) -> dict:
    """按阶段决定质检续轮动作（不调模型、不改状态）。

    complete / waiting_user（方向已问等答，禁止替作者选）/
    direction_pending / candidates_incomplete / expansion_incomplete /
    plans_incomplete（旧多套形态）。候选与扩写缺项即使已提问也续轮补件，
    否则假候选会带着选项卡直接交给作者挑。
    extra_issues 为服务端附加问题（如假通读宣称）：与清单问题同等
    阻断，不许被 waiting_user 吞掉。
    """
    body = str(answer or "")
    extra = [str(i) for i in (extra_issues or []) if str(i).strip()]
    issues = validate_fusion_stage1(body, expected_stage, questions=questions)
    if not issues and not extra:
        return {"issues": [], "stage": "complete", "prompt": "", "message": ""}
    plans = fusion_plan_count(body)
    stage = expected_stage if expected_stage in (
        "direction", "candidates", "expansion") else _stage_of(body, _candidate_blocks(body))
    if not issues and extra:
        # 清单齐全但有服务端问题（如假通读）：只修正问题处，不重写全文
        return {"issues": extra,
                "stage": f"{stage}_incomplete" if stage != "none" else "direction_pending",
                "prompt": build_fusion_supplement_prompt(extra, expected_stage),
                "message": "正在修正质检问题…"}
    issues = issues + extra
    if plans >= 2 and stage != "candidates":
        return {"issues": issues, "stage": "plans_incomplete",
                "prompt": build_fusion_completion_prompt(issues, plans),
                "message": "正在补齐阶段一方案缺少的内容…"}
    if stage == "candidates":
        return {"issues": issues, "stage": "candidates_incomplete",
                "prompt": build_fusion_plan_prompt(issues),
                "message": "正在重列真差异候选…"}
    if stage == "expansion":
        return {"issues": issues, "stage": "expansion_incomplete",
                "prompt": build_fusion_expansion_prompt(issues),
                "message": "正在补齐单方案交付项…"}
    if asked_user and not extra and not direction_question_issues(questions):
        return {"issues": [], "stage": "waiting_user", "prompt": "", "message": ""}
    # 卡面没直接问 a/b/欲望终点/标签：即使已提问也续轮重问（批4），
    # 否则作者拍的是形态/基调，情绪承诺与标签取舍被模型自填。
    return {"issues": issues, "stage": "direction_pending",
            "prompt": build_fusion_retry_prompt(issues),
            "message": "正在补全阶段一缺少的方案内容…"}
