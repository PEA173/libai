"""今日创作风向标：把榜单快照变成可执行的市场简报。

契约对齐炼字工坊 `/api/fanqie/writing-trends`（2026-10-23 实抓）：
- report: headline / overview / readerMood / laneTrend / topicOpportunity / commercialAdvice / riskNotes
- hotWords: word / reason / usage
- inspirations: title / hook / coreSetting / protagonist / conflict / goldenFinger / openingScene / sellingPoints / keywords
- writingToolkit: titlePatterns / openingHooks / characterArcs / plotDevices / avoidPitfalls

设计边界：
- 只读本地榜单快照，不抓站外数据；LLM 只做归纳，不允许编造榜单外的书。
- LLM 失败/超时/JSON 不合法时回退确定性启发式，并标注 source=heuristic。
- 缓存按“快照日期 + 平台/榜种/性别/分类 + 榜单指纹”失效。
- 同时输出前端兼容别名（headline/thesis/hot_terms/...），避免旧组件断。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parents[2] / "data" / "creation_trend"


def _resolve_cache_dir() -> Path:
    import os
    data_dir = os.environ.get("LIZUI_DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir) / "creation_trend"
    return CACHE_DIR


def _llm_timeout() -> float:
    import os
    try:
        v = float(os.getenv("CREATION_TREND_LLM_TIMEOUT", "180") or "180")
    except (TypeError, ValueError):
        v = 180.0
    return max(15.0, min(v, 300.0))


def _llm_model() -> tuple[str, str]:
    """获取风向标生成模型：优先使用系统当前活跃/默认模型，支持环境变量显式指定。"""
    import os
    if "CREATION_TREND_MODEL" in os.environ:
        return (
            os.environ["CREATION_TREND_MODEL"],
            os.environ.get("CREATION_TREND_PROVIDER", "nvidia"),
        )
    try:
        from app.core.llm_helper import get_default_model_from_config
        provider, model_id, api_key, base_url = get_default_model_from_config()
        if model_id and provider:
            return model_id, provider
    except Exception as exc:
        logger.debug("[CreationTrend] 获取默认模型配置失败: %s", exc)
    return (
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "nvidia",
    )

def _trend_backup_model(exclude: str = "") -> Optional[tuple]:
    """默认模型失败时的「备胎」：配置里第一个已启用、非图像、与失败模型不同的模型。

    只在调用方**没有显式指定模型**时启用（显式指定 = 就想用它，换掉会失去可复现性）。
    实测价值：默认 nvidia/glm-5.3-flash 生成大 JSON 常超时熔断，而 agnes-3.0-flash
    在同机握手只要 1.4s，一直是空着的。
    """
    try:
        from app.core.llm_helper import load_model_config

        cfg = load_model_config() or {}
        for m in cfg.get("models") or []:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "").strip()
            if not mid or mid == exclude or not m.get("enabled", True):
                continue
            prov = str(m.get("provider") or m.get("providerId") or "").strip()
            if not prov:
                continue
            caps = [str(c).lower() for c in (m.get("capabilities") or [])]
            inputs = [str(c).lower() for c in (m.get("inputTypes") or [])]
            name = str(m.get("name") or "").lower()
            if "image" in name or any("image" in c for c in caps + inputs):
                continue
            return (mid, prov)
    except Exception as exc:
        logger.debug("[CreationTrend] 选备胎模型失败: %s", exc)
    return None


_GENERIC_TAGS = {
    "小说", "作品", "男生", "女生", "男频", "女频", "连载", "完本", "免费",
    "热门", "推荐", "精品", "签约", "VIP", "都市", "玄幻",
}


def _safe_text(v: Any, limit: int = 240) -> str:
    s = str(v or "").strip()
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\s+", " ", s)
    # 扫榜书名/简介进入 AI 前也必须过同一套误映射纠偏，
    # 例如“神通老”必须纠正为“神通者”。
    try:
        from app.services.font_sync_reconciler import reconcile_text_encoding_artifacts
        s = reconcile_text_encoding_artifacts(s)
    except Exception:
        logger.debug('[creation_trend] 忽略异常', exc_info=True)
    return s[:limit]


def _clamp_title_15(title: Any) -> str:
    """将所有灵感推荐书名严格控制在 15 字以内（去书名号与尾部多余标点）。"""
    s = _safe_text(title, 60).strip("《》「」『』\"'“”‘’ ")
    if len(s) <= 15:
        return s
    cut = s[:15].rstrip("：:，,、；;—-· ")
    return cut or s[:15]


def _as_list(v: Any, limit: int = 8) -> List[str]:
    if isinstance(v, list):
        return [_safe_text(x, 200) for x in v if _safe_text(x, 200)][:limit]
    if isinstance(v, str) and v.strip():
        return [_safe_text(v, 200)][:limit]
    return []


def _parse_tags(raw: Any) -> List[str]:
    if isinstance(raw, list):
        return [_safe_text(t, 20) for t in raw if _safe_text(t, 20)]
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return []
        try:
            val = json.loads(s)
            if isinstance(val, list):
                return [_safe_text(t, 20) for t in val if _safe_text(t, 20)]
        except Exception:
            logger.debug('[creation_trend] 忽略异常', exc_info=True)
        return [_safe_text(t, 20) for t in re.split(r"[,，/|、\s]+", s) if _safe_text(t, 20)]
    return []


def _book_line(i: int, b: Dict[str, Any]) -> str:
    tags = "、".join(_parse_tags(b.get("tags"))[:6]) or "无标签"
    desc = _safe_text(b.get("description"), 160) or "无简介"
    return (
        f"{i + 1}. 《{_safe_text(b.get('name'), 40)}》 作者:{_safe_text(b.get('author'), 30)} "
        f"| 标签:{tags} | 热度:{b.get('weeklyClicks') or b.get('heat') or 0} "
        f"| 收藏:{b.get('collectionCount') or 0} | 简介:{desc}"
    )


def _top_tags(books: List[Dict[str, Any]], limit: int = 10) -> List[Tuple[str, int]]:
    counter: Dict[str, int] = {}
    for b in books:
        for t in _parse_tags(b.get("tags")):
            if t and t not in _GENERIC_TAGS and len(t) <= 12:
                counter[t] = counter.get(t, 0) + 1
    return sorted(counter.items(), key=lambda x: (-x[1], x[0]))[:limit]


_CONCEPT_RULES = [
    ("数值贬值", ("贬值", "物价", "亿倍", "商城", "降价", "通胀", "面板", "属性", "数值"),
     "把物价/战力折算成极端数字，读者一眼能看到阶层差。",
     "设定外界物价极高、主角系统物价极低，用微小付出换极道资源。"),
    ("降维养老", ("养老", "退休", "种田", "日常", "躺平", "经营", "无敌", "满级"),
     "满级大佬主动退守日常，用松弛感对冲高压竞争。",
     "主角开局是退役天花板，在现代/低武环境开小作坊，用漫不经心反衬周围惊骇。"),
    ("手搓工业", ("手搓", "作坊", "子弹", "工业", "军火", "机械", "黑火药", "工匠", "锻造", "炼器"),
     "废土/求生背景下，纯手工制造带来秩序重建与掌控感。",
     "从火药、弹壳、齿轮等基础消耗品切入，用参数优化逐步垄断资源。"),
    ("阵营搅局", ("汉东", "阵营", "派系", "空降", "官场", "名义", "势力", "家族", "王朝", "宗门", "朝堂"),
     "读者厌倦隐忍发育，更想看主角空降后直接掀桌。",
     "给主角不可动摇的官方/监察身份，开局撕破派系平衡，把两方大佬拖入自证。"),
    ("规则侵蚀", ("怪谈", "规则", "收容", "怪异", "克苏鲁", "诡异", "污染", "禁忌", "诅咒"),
     "怪谈流主角从逃生者变成规则本身，反向吞噬怪异。",
     "第一章完成生理/身份异变，让官方与邪祟同时误判，靠收容同类获得权柄。"),
    ("错位降临", ("错投", "错位", "重生", "年代", "投放", "求生", "千禧", "穿越", "转生", "召唤", "异世界"),
     "全民穿越/求生背景下，把主角投到错误但资源丰裕的时间点。",
     "同期宿主在荒野求生，主角在和平年代/上游时间线反向兜售资源，形成剪刀差。"),
]


_CATEGORY_TERMS = {
    "西方奇幻": ["领主种田", "种族战争", "西幻职业"],
    "东方仙侠": ["凡人流", "宗门内卷", "长生资源"],
    "科幻末世": ["废土求生", "载具升级", "末日囤货"],
    "都市日常": ["反内耗", "生活流", "烟火气"],
    "都市修真": ["都市长生", "灵气复苏", "扮猪吃虎"],
    "都市高武": ["武道面板", "高考武道", "气血堆叠"],
    "历史古代": ["权谋", "种田", "科举"],
    "战神赘婿": ["赘婿反转", "豪门打脸", "身份揭露"],
    "都市种田": ["年代经营", "物资差价", "返乡"],
    "传统玄幻": ["废柴逆袭", "血脉觉醒", "宗门大比"],
    "历史脑洞": ["历史推演", "工业革命", "制度降维"],
    "悬疑脑洞": ["规则怪谈", "副本", "信息差"],
    "都市脑洞": ["概念异能", "脑洞设定", "反套路"],
    "玄幻脑洞": ["金手指错位", "设定流", "诸天"],
    "悬疑灵异": ["民俗", "收容", "灵异调查"],
    "抗战谍战": ["谍战", "情报", "阵营"],
    "游戏体育": ["电竞", "副本", "体育竞技"],
    "动漫衍生": ["同人", "综漫", "角色收集"],
    "男频衍生": ["诸天", "影视", "角色扮演"],
}


_CONCEPT_CARDS = {
    "手搓工业": {
        "title": "废土黑作坊：从搓子弹开始",
        "hook": "别人抢物资，我在废墟里搓军火。",
        "coreSetting": "废土方舟底层没有工厂，只有黑作坊；主角用最原始的手工台，把弹壳、火药、齿轮做成可交易的硬通货。",
        "protagonist": "方舟最底层的军械修理工，手指有旧伤，算料比算账还快。",
        "conflict": "上层垄断图纸与原料，主角只能用废料反向仿制，还要防同行举报。",
        "goldenFinger": "手工台自带公差修正：只要亲手拆过一遍，就能用废料复刻并优化 5% 性能；代价是每批只能做 3 件。",
        "openingScene": "第一章主角在漏雨的工棚里搓出第一颗合格子弹，被帮派按头收保护费；第二章他当众用这颗子弹打穿帮派的刀，换来第一笔订单；第三章军方采购员循着弹道找来，要求一个月内交一万发。",
        "sellingPoints": ["废料变军火的逆袭", "参数优化的硬核爽感", "从作坊到军火寡头"],
        "keywords": ["废土", "手搓", "军火"],
    },
    "错位降临": {
        "title": "错位降临：我在80年代进货",
        "hook": "全民被投放求生，只有我落在了物资过剩的年代。",
        "coreSetting": "全民求生游戏把宿主投放到荒野，主角却被错投到 80 年代；他用年代差价囤货，再反向卖回求生区。",
        "protagonist": "在 80 年代街头长大的倒爷，鼻子比狗灵，最会看供需。",
        "conflict": "求生区物资越来越贵，主角的年代渠道却被官方注意，必须解释货源。",
        "goldenFinger": "错位背包：能把 80 年代普通商品标记为“求生区稀缺物资”，但每次只能带一箱，且要付双倍运费。",
        "openingScene": "第一章主角在 80 年代供销社门口醒来，发现求生区弹幕在求一瓶淡水；第二章他用两块钱买下一箱汽水，换回求生区一块金子；第三章求生区排行榜第一的工会找上门，要包下他所有货。",
        "sellingPoints": ["年代差价的暴利", "两界倒卖的爽感", "被大佬抢着合作的排面"],
        "keywords": ["年代", "求生", "倒卖"],
    },
    "数值贬值": {
        "title": "物价贬值十亿倍，我靠商城成神",
        "hook": "别人买不起一粒丹，我的商城标价零点零零零六。",
        "coreSetting": "全球绑定玩家模板，外界物价高到离谱；主角的商城物价贬值十亿倍，用零钱买神装。",
        "protagonist": "被分到最危险堂口的外门弟子，穷得只剩一枚铜板，但会算汇率。",
        "conflict": "主角的低价货源打破宗门经济秩序，长老要查他的账，反派要抢他的商城。",
        "goldenFinger": "贬值商城：所有商品按十亿分之一计价，但每日限购 3 件，且不能转卖同一件物品。",
        "openingScene": "第一章主角在伏妖堂领到第一枚铜板，随手买下史诗级纯阳剑；第二章他用一把剑换光整条街的疗伤丹，被同门举报；第三章宗门长老亲自查账，却发现他的购买记录合法得可怕。",
        "sellingPoints": ["一块钱买神装的暴爽", "合法合规气死反派", "从外门弟子到宗门供应商"],
        "keywords": ["商城", "贬值", "面板"],
    },
    "降维养老": {
        "title": "满级之后，我回村种田",
        "hook": "别人争榜一，我把满级号开回了新手村。",
        "coreSetting": "高武世界人人内卷，主角在巅峰后隐退，回村开小卖部；村里的鸡毛蒜皮，在高手眼里全是降维打击。",
        "protagonist": "退役的天下第一，腰间挂着旧剑，日常只关心菜价和天气。",
        "conflict": "旧敌与新一代天才不断上门试探，主角只想关门午睡，却总被逼出手。",
        "goldenFinger": "满级感知：能一眼看穿任何人的境界与破绽，但出手一次要消耗三天“养老心情”。",
        "openingScene": "第一章主角在村口小卖部找零，被路过的宗门天才当成凡人；第二章天才的护道者认出了他腰间的旧剑，当场跪下；第三章旧敌的徒弟带人围村，主角用一根竹竿把所有人挑进河里。",
        "sellingPoints": ["满级装凡人的反差", "种田日常与降维打击", "大佬排队送资源的排面"],
        "keywords": ["养老", "无敌", "种田"],
    },
    "规则侵蚀": {
        "title": "我把怪谈收容成员工",
        "hook": "别人被怪谈追杀，我给怪谈发工牌。",
        "coreSetting": "怪谈降临现实，官方收容失效；主角能把怪谈收进自己的“异常事务所”，让它们按规则打工。",
        "protagonist": "刚转正的实习调查员，胆子小但记规则极快，随身带着一本员工手册。",
        "conflict": "怪谈想反噬，官方想收编，主角必须在两套规则之间保住事务所。",
        "goldenFinger": "异常劳动合同：只要让怪谈亲口承认一条规则，就能把它收为员工；员工违约会被规则反噬。",
        "openingScene": "第一章主角在凶宅里被无脸怪谈堵门，掏出劳动合同让对方签字；第二章无脸怪谈成了前台，把上门挑衅的怨灵吓哭；第三章官方清理局上门，要求主角交出所有员工。",
        "sellingPoints": ["怪谈打工的荒诞感", "用规则反杀规则", "事务所逐渐壮大的经营爽"],
        "keywords": ["怪谈", "规则", "收容"],
    },
    "阵营搅局": {
        "title": "空降第一天，我把两派全掀了",
        "hook": "别人站队，我直接把棋盘掀了。",
        "coreSetting": "派系林立的权力场，主角带着一纸调令空降；他不站队，只按规则办事，谁挡路就查谁。",
        "protagonist": "从外地调来的纪检干部，履历干净，笑起来温和，下手极狠。",
        "conflict": "本地两派试探、拉拢、威胁，主角用一份旧账把双方都拖下水。",
        "goldenFinger": "过目不忘的账本：只要看过一遍的票据，就能在脑内还原资金链；代价是每用一次都会头痛。",
        "openingScene": "第一章主角到任，两派在接风宴上轮流敬酒；第二章他当众念出一张被销毁的报销单，满桌安静；第三章两派连夜结盟，准备把他调走。",
        "sellingPoints": ["空降掀桌的爽感", "账本打脸的硬核", "两派大佬集体破防"],
        "keywords": ["阵营", "空降", "官场"],
    },
}


def _market_concepts(books: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    out = []
    for word, kws, reason, usage in _CONCEPT_RULES:
        hit = 0
        for b in books:
            text = f"{b.get('name', '')} {b.get('description', '')} {' '.join(_parse_tags(b.get('tags')))}"
            if any(k in text for k in kws):
                hit += 1
        if hit:
            out.append({
                "word": word,
                "reason": reason,
                "usage": usage,
                "evidence": f"{hit} 本上榜作品命中",
            })
    return out


def _dedupe_hot(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    seen = set()
    for item in items:
        word = (item.get("word") or "").strip()
        if not word or word in seen:
            continue
        seen.add(word)
        out.append(item)
        if len(out) >= 7:
            break
    return out


def _fingerprint(books: List[Dict[str, Any]]) -> str:
    h = hashlib.sha256()
    for b in books[:30]:
        h.update(str(b.get("name", "")).encode("utf-8", "ignore"))
        h.update(b"|")
        h.update(str(b.get("author", "")).encode("utf-8", "ignore"))
        h.update(b"|")
        h.update(str(b.get("weeklyClicks") or b.get("heat") or "").encode("utf-8", "ignore"))
    return h.hexdigest()[:16]


def _close_json_tail(head: str) -> Optional[str]:
    """把一段被截断的 JSON 头补成可解析文本：补未闭合字符串 + 逆序补齐括号。"""
    stack: List[str] = []
    in_str = False
    esc = False
    for ch in head:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            stack.append("}")
        elif ch == "[":
            stack.append("]")
        elif ch in "}]":
            if not stack or stack[-1] != ch:
                return None
            stack.pop()
    if in_str:
        # 截断在字符串中间：先闭合引号（去掉悬挂的反斜杠，避免把转义引号当成真引号）
        if esc:
            head = head[:-1]
        head += '"'
    if not stack:
        return None
    return head + "".join(reversed(stack))


def _repair_truncated_json(raw: str) -> Optional[dict]:
    """截断修复：模型在 max_tokens 处被硬切时，尽量救回已经完整输出的部分。

    实测（2026-12-11，本机 agnes-3.0-flash）：输出正好吃满 8192 token 被截断，
    JSON 缺尾部括号 → 整份丢掉、降级成启发式。这里按「先丢尾部不完整元素、
    再原位补括号」的顺序尝试，至少保住 report / hotWords 这些先输出的段落。
    """
    s = raw[raw.find("{"):] if "{" in raw else raw
    if not s.startswith("{"):
        return None
    marks: List[int] = []
    for token in (",", "}", "]"):
        idx = s.rfind(token)
        while idx > 0 and len(marks) < 60:
            marks.append(idx)
            idx = s.rfind(token, 0, idx)
    for idx in sorted(marks, reverse=True):
        head = re.sub(r",\s*$", "", s[:idx].rstrip())
        repaired = _close_json_tail(head)
        if not repaired:
            continue
        try:
            obj = json.loads(repaired)
        except Exception:
            continue
        if isinstance(obj, dict) and obj:
            return obj
    return None


def _extract_json(text: str) -> Optional[dict]:
    if not text:
        return None
    s = text.strip()
    # 剥离思考模型可能输出的推理块，避免内部花括号干扰 JSON 定位
    s = re.sub(r"<think>[\s\S]*?</think>", "", s, flags=re.I).strip()
    candidates: List[str] = []
    # 优先尝试 markdown ```json ... ``` 围栏块
    for m in re.finditer(r"```(?:json)?\\s*([\\s\\S]*?)```", s, flags=re.I):
        candidates.append(m.group(1).strip())
    s_unfenced = re.sub(r"^```(?:json)?\\s*", "", s, flags=re.I)
    s_unfenced = re.sub(r"\\s*```$", "", s_unfenced)
    start, end = s_unfenced.find("{"), s_unfenced.rfind("}")
    if start >= 0 and end > start:
        candidates.append(s_unfenced[start:end + 1])
    # 被 max_tokens 硬切的输出没有收尾 }，上面的切片不会产生候选；从起始 { 截到末尾仍可修
    if start >= 0:
        candidates.append(s_unfenced[start:])

    for raw_json in candidates:
        if not raw_json:
            continue
        for attempt in (raw_json, re.sub(r",\\s*([}\\]])", r"\\1", raw_json)):
            try:
                obj = json.loads(attempt)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue
        # T-427：解析不了 ≠ 没内容 —— 截断的 JSON 先做截断修复，别整份丢成启发式
        repaired = _repair_truncated_json(raw_json)
        if repaired:
            logger.info(
                "[CreationTrend] LLM 输出被截断，已修复尾部并保留 %d 个顶层键: %s",
                len(repaired), "、".join(list(repaired)[:6]),
            )
            return repaired
    return None


def _heuristic(books: List[Dict[str, Any]], tag_names: List[str], category: str = "") -> dict:
    """确定性兜底：只从榜单标题/标签/简介/品类取词，不编造具体书目。"""
    concepts = _market_concepts(books)
    cwords = [c["word"] for c in concepts]
    cat_terms = _CATEGORY_TERMS.get((category or "").strip(), [])
    tags = list(dict.fromkeys(cat_terms + list(tag_names)))[:7]
    if not tags:
        tags = ["强冲突", "即时反馈", "身份反差"]
    # 品类词/榜单标签常常不足 7 个；补足可解释的通用创作概念，
    # 但每个都标成“通用概念”，不伪装成榜单实证。
    for _c in ["规则具象化", "即时反馈", "身份反差", "降维打击", "反内耗", "复利机制"]:
        if len(tags) >= 7:
            break
        if _c not in tags:
            tags.append(_c)
    top = books[:4]
    h0 = tags[0] if tags else (cwords[0] if cwords else t0)
    h1 = tags[1] if len(tags) > 1 else (cwords[1] if len(cwords) > 1 else t1)
    names = [(_safe_text(b.get("name"), 24), _parse_tags(b.get("tags"))) for b in top]
    t0 = tags[0]
    t1 = tags[1] if len(tags) > 1 else "强冲突"
    # 兜底只给经过结构筛选的灵感，不为了凑数硬生成 4 条。
    protagonists = [
        "被体系低估的边缘人，手里有一张别人看不懂的底牌。",
        "刚拿到编制的新人，遇事极度冷静，坚信组织力量大于个人英雄主义。",
        "带着前世记忆重生的普通人，戒断虚荣，只算长期账。",
        "在底层讨生活的匠人，靠一门被看不起的手艺吃饭。",
    ]
    title_tpls = [
        "{a}：开局把{b}反过来用",
        "我把{b}存成了永久账户",
        "{a}判官：给{b}定个刑期",
        "重生后，我靠{b}只做长期账",
    ]
    hook_tpls = [
        "用《{n}》的题材外壳，换一个‘收益立刻到账’的机制。",
        "别人拼死拼活，我的{b}正在吃利息。",
        "不装少爷之后，全世界都以为我是隐形巨鳄。",
        "规则越狠，我越能用它反杀。",
    ]
    openings = [
        "第一段主角正在被规则惩罚，读者先看到损失；第二段主角用一个小动作让规则反向生效，收益当场到账。",
        "主角在众人面前被羞辱，系统/账本弹出只有他能看到的收益；他当场用这笔收益买下第一个筹码。",
        "主角接到必死任务，没有逃跑，而是把任务面板拍在官方桌上，要求按规则结算。",
        "主角在豪华专柜前退掉撑场面的奢侈品，用省下的钱盘下即将拆迁的铺面。",
    ]
    mechanisms = [
        "把{a}的代价转嫁给对手，把{b}的收益留给自己；每次使用都要有可见代价。",
        "把{b}做成可存储的账户，每日结算未用额度，按复利滚存。",
        "把{a}拆成可验证的规则条款，指出对手触犯的那一条，强行降维。",
        "用{b}做抵押，向更高一级的体系借资源，再用对手的规则还债。",
    ]
    inspirations = []
    cat_prefix = (category or "").strip()
    for i in range(3):
        n, btags = names[i] if i < len(names) else ("", [])
        a = btags[0] if btags else tags[i % len(tags)]
        b = btags[1] if len(btags) > 1 else tags[(i + 1) % len(tags)]
        genre_label = cat_prefix or a
        inspirations.append({
            "title": _clamp_title_15(title_tpls[i].format(a=genre_label, b=b)),
            "hook": hook_tpls[i].format(n=n or f"{genre_label}热榜样本", b=b),
            "coreSetting": f"围绕「{genre_label}」赛道高频卖点「{a} × {b}」，把核心代价转嫁给对手、收益即时兑现。",
            "protagonist": protagonists[i],
            "conflict": "体系用规则惩罚主角，主角用同一套规则反向执法。",
            "goldenFinger": mechanisms[i].format(a=a, b=b),
            "openingScene": openings[i],
            "sellingPoints": ["即时反馈", "规则反差", "降维打击"],
            "keywords": [a, b, "即时反馈"],
        })
    return {
        "report": {
            "headline": f"{h0}与{h1}主导，读者要的是即时反馈",
            "overview": f"本期榜单里 {h0}、{h1} 的密度最高；上榜作品普遍把‘被低估的身份’和‘可立即验证的收益’放在前三章，先给结果再补解释。",
            "readerMood": f"读者在为{h0}带来的确定性买单，同时厌倦‘先受苦后成长’的延迟满足；更想看到主角当场拿回主动权。",
            "laneTrend": f"{h0}与{h1}正在合流：用可验证的机制替代空泛的境界说明。",
            "topicOpportunity": "把‘降维/错位/规则反转’做成可视化机制：每一章都给一次可验证的收益，同时保留一个更大的代价。",
            "commercialAdvice": "书名直接点出核心金手指与冲突；简介第一屏写清主角处境、金手指、第一章要发生的具体事件；前三章至少完成一次跨阶收益。",
            "riskNotes": "前三章不要铺世界观、不要写群像、不要用长段心理独白；不要给主角设置道德包袱过重的‘圣母’选择。",
        },
        "hotWords": _dedupe_hot(
            [{"word": t, "reason": "当前品类的市场概念", "usage": "按该品类的读者预期落地"}
             for t in cat_terms]
            + [{"word": c["word"], "reason": c["reason"], "usage": c["usage"]} for c in concepts]
            + [
                {"word": t, "reason": ("榜单标签/标题高频出现" if c > 0 else "通用创作概念（非榜单实证）"),
                 "usage": (f"{c} 本上榜作品命中" if c > 0 else "作为可执行方向，需结合本书设定落地")}
                for t, c in [(t, dict(_top_tags(books, 7)).get(t, 0)) for t in tags[:7]]
            ]
        ),
        "tags": tags,
        "sentimentKeywords": ["即时反馈", "安全感", "反内耗", "降维", "身份反差", "确定性"],
        "inspirations": inspirations,
        "writingToolkit": {
            "titlePatterns": [
                "从[基础手艺/微小资源]开始，我垄断了[庞大体系/整个行业]",
                "全球[绝境求生/大逃杀]：只有我[技能/视角]",
                "说好[隐忍养老/做个杂役]，你却把[核心资源/主力]全抓了？",
                "武道通天：从[一次性消耗品]到[永久被动词条]",
            ],
            "openingHooks": [
                "开局给出一个看似必死的极端倒计时，主角用违背常理但合乎底层逻辑的操作瞬间逆转判定。",
                "主角正在吃垃圾/被羞辱，眼前弹窗/系统/账本显示所有人都看不到的收益。",
                "系统开局发布反人类新手任务，主角立刻亮明证件或拨打报警电话，将个人危机转嫁给社会系统。",
                "展现一个具有绝对神圣感的恐怖实体，主角却拿出菜刀或律法文书，将其视为可拆解的耗材或罪犯。",
            ],
            "characterArcs": [
                "从被动受制于死亡规则的恐慌逃生者，成长为制定并利用规则反噬副本的幕后判官。",
                "从盲目追逐名利虚荣的内耗庸人，蜕变为主宰自身节奏、享受清净生活的精神掌控者。",
                "从单打独斗随时可能被抹杀的系统宿主，转变为指挥组织资源、反向榨干外挂的战略专家。",
                "从敬畏古老神明的边缘凡人，进化为视邪神为进阶养分、以杀戮打破神话垄断的破壁人。",
            ],
            "plotDevices": [
                "规则漏洞卡点：在规则判定的最后一秒，利用语言歧义或物理隔绝强行规避负面惩罚。",
                "组织协同降维：当主角遭遇无法逾越的技术壁垒时，通过后方智囊团数万份演算报告直接抄近道。",
                "他人疯狂脑补：主角做出最朴实无华的选择，周围利益集团却因恐惧其背景而自动脑补出惊天棋局。",
                "复利数值显现：每隔十到二十章进行一次储蓄资源盘点，用具体直观的数字增长给读者即时爽感反馈。",
            ],
            "avoidPitfalls": [
                "切忌把智斗写成降智光环，所有配角必须具备符合其身份的本能反应与求生欲。",
                "切忌都市生活流滑向无事生非的家庭伦理撕逼，主角的核心必须是自洽与赚钱搞建设。",
                "切忌前三章铺世界观/写群像/长段心理独白；读者要先看到事件。",
                "切忌给主角设置道德包袱过重的‘圣母’选择；读者会直接弃书。",
            ],
        },
    }


def _normalize_hot(obj: dict, fallback: list) -> list:
    raw = obj.get("hotWords") or obj.get("hot_terms") or []
    out = []
    for item in raw:
        if isinstance(item, dict):
            word = _safe_text(item.get("word") or item.get("term"), 20)
            if word:
                out.append({
                    "word": word,
                    "reason": _safe_text(item.get("reason") or item.get("why"), 180),
                    "usage": _safe_text(item.get("usage") or item.get("evidence"), 180),
                })
        elif isinstance(item, str) and item.strip():
            out.append({"word": _safe_text(item, 20), "reason": "", "usage": ""})
    return (out or fallback)[:7]


def _normalize_inspirations(obj: dict, fallback: list) -> list:
    raw = obj.get("inspirations") or []
    out = []
    seen_titles = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = _clamp_title_15(item.get("title"))
        if not title or title in seen_titles:
            continue
        # 宁缺毋滥：标题、卖点、主角、金手指至少 3 项成立才算“可写灵感”。
        strength = sum(1 for value in (
            item.get("hook") or item.get("one_liner"),
            item.get("coreSetting"),
            item.get("protagonist"),
            item.get("goldenFinger") or item.get("mechanism"),
            item.get("conflict"),
        ) if _safe_text(value, 260))
        if strength < 3:
            continue
        seen_titles.add(title)
        opening = item.get("openingScene") or item.get("opening")
        if isinstance(opening, list):
            opening = " ".join(_as_list(opening, 4))
        out.append({
            "title": title,
            "hook": _safe_text(item.get("hook") or item.get("one_liner"), 160),
            "coreSetting": _safe_text(item.get("coreSetting"), 300),
            "protagonist": _safe_text(item.get("protagonist"), 160),
            "conflict": _safe_text(item.get("conflict"), 220),
            "goldenFinger": _safe_text(item.get("goldenFinger") or item.get("mechanism"), 260),
            "openingScene": _safe_text(opening, 360),
            "sellingPoints": _as_list(item.get("sellingPoints") or item.get("tags"), 5),
            "keywords": _as_list(item.get("keywords"), 5),
        })
    # 最多保留 5 条；质量不够就返回更少，绝不补足固定条数。
    if out:
        return out[:5]
    return [x for x in fallback if x.get("title") and x.get("hook")][:2]


def _normalize(obj: dict, books: List[Dict[str, Any]], source: str, category: str = "") -> dict:
    top = _top_tags(books)
    fallback = _heuristic(books, [t for t, _ in top], category)
    report = obj.get("report") if isinstance(obj.get("report"), dict) else {}
    report = {
        "headline": _safe_text(report.get("headline") or obj.get("headline"), 80) or fallback["report"]["headline"],
        "overview": _safe_text(report.get("overview") or obj.get("thesis"), 400) or fallback["report"]["overview"],
        "readerMood": _safe_text(report.get("readerMood") or obj.get("reader_emotion"), 300) or fallback["report"]["readerMood"],
        "laneTrend": _safe_text(report.get("laneTrend"), 300) or fallback["report"]["laneTrend"],
        "topicOpportunity": _safe_text(report.get("topicOpportunity") or obj.get("market_opportunity"), 320) or fallback["report"]["topicOpportunity"],
        "commercialAdvice": _safe_text(report.get("commercialAdvice") or " ".join(_as_list(obj.get("writing_advice"), 4)), 400) or fallback["report"]["commercialAdvice"],
        "riskNotes": _safe_text(report.get("riskNotes") or " ".join(_as_list(obj.get("risk_alerts"), 4)), 400) or fallback["report"]["riskNotes"],
    }
    toolkit = obj.get("writingToolkit") if isinstance(obj.get("writingToolkit"), dict) else {}
    toolkit = {
        "titlePatterns": _as_list(toolkit.get("titlePatterns") or obj.get("title_patterns"), 6) or fallback["writingToolkit"]["titlePatterns"],
        "openingHooks": _as_list(toolkit.get("openingHooks") or obj.get("opening_hooks"), 6) or fallback["writingToolkit"]["openingHooks"],
        "characterArcs": _as_list(toolkit.get("characterArcs"), 6) or fallback["writingToolkit"]["characterArcs"],
        "plotDevices": _as_list(toolkit.get("plotDevices") or obj.get("plot_devices"), 6) or fallback["writingToolkit"]["plotDevices"],
        "avoidPitfalls": _as_list(toolkit.get("avoidPitfalls") or obj.get("pitfalls"), 6) or fallback["writingToolkit"]["avoidPitfalls"],
    }
    hot_words = _normalize_hot(obj, fallback["hotWords"])
    data = {
        "report": report,
        "hotWords": hot_words,
        "tags": _as_list(obj.get("tags"), 10) or fallback["tags"],
        "sentimentKeywords": _as_list(obj.get("sentimentKeywords"), 8) or fallback["sentimentKeywords"],
        "inspirations": _normalize_inspirations(obj, fallback["inspirations"]),
        "writingToolkit": toolkit,
        "source": source,
    }
    # 前端兼容别名（旧组件/旧缓存）
    data.update({
        "headline": report["headline"],
        "thesis": report["overview"],
        "reader_emotion": report["readerMood"],
        "market_opportunity": report["topicOpportunity"],
        "lane_trend": report["laneTrend"],
        "writing_advice": [report["commercialAdvice"]] if report["commercialAdvice"] else [],
        "risk_alerts": [report["riskNotes"]] if report["riskNotes"] else [],
        "hot_terms": [{"term": x["word"], "why": x["reason"], "evidence": x["usage"]} for x in hot_words],
        "title_patterns": toolkit["titlePatterns"],
        "opening_hooks": toolkit["openingHooks"],
        "plot_devices": toolkit["plotDevices"],
        "pitfalls": toolkit["avoidPitfalls"],
        "character_arcs": toolkit["characterArcs"],
        "inspirations_compat": [{
            "title": x["title"], "one_liner": x["hook"], "protagonist": x["protagonist"],
            "mechanism": x["goldenFinger"], "opening": [x["openingScene"]] if x["openingScene"] else [],
            "tags": x["sellingPoints"],
        } for x in data["inspirations"]],
    })
    return data


def _cache_path(key: str) -> Path:
    cache_dir = _resolve_cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{key}.json"


def _read_cache(key: str, max_age_seconds: int = 6 * 3600) -> Optional[dict]:
    p = _cache_path(key)
    if not p.exists():
        return None
    try:
        if (datetime.now().timestamp() - p.stat().st_mtime) > max_age_seconds:
            return None
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_cache(key: str, data: dict) -> None:
    try:
        _cache_path(key).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.warning("[CreationTrend] 缓存写入失败: %s", exc)


# 响应里 unavailable_reason 的合法取值（前端逐条有对应人话，禁止再糊成一句"样本不足"）
UNAVAILABLE_REASONS = (
    "empty_corpus",
    "too_few_samples",
    "ai_not_configured",
    "upstream_failed",
    "structure_changed",
)

# T-225：LLM 这一条链路会以三种方式不产出 AI 简报，必须分开说。
# 以前三种都塌成 source=heuristic（界面只有一句"本地兜底"），用户看不出
# "这台机器没接 AI" 和 "模型这次报了错" —— 未知被说成了某个具体状态。
AI_UNAVAILABLE_REASONS = ("ai_not_configured", "ai_timeout", "ai_error")


def _ai_channel_ready(model: str, provider: str, feature_domain: Optional[str] = "market_radar") -> Optional[bool]:
    """这台机器有没有可用的 AI 凭据——只回答有无，读不到就返回 None（不猜）。

    问的是 call_llm 自己用的那条解析路径（白名单 + 凭据），所以答案与真正
    调用时一致；换成"看环境变量"会漏掉模型配置里存的 key。

    feature_domain=None 时不做功能域映射，确保用户显式选择的模型不会被
    featureModelMapping 静默顶替。
    """
    try:
        from app.core.llm_helper import validate_and_resolve_model

        r_provider, _r_model, api_key, base_url, _cid = validate_and_resolve_model(
            model_id=model, provider=provider, feature_domain=feature_domain,
        )
    except ValueError as exc:
        # 白名单里一个可用模型都没有：这就是"没配置 AI"，不是未知
        logger.info("[CreationTrend] 没有可用模型，判为未接入 AI: %s", exc)
        return False
    except Exception as exc:  # 配置本身读不到：未知，绝不冒充"没配置"
        logger.info("[CreationTrend] AI 凭据状态读不到: %s", exc)
        return None
    if r_provider in ("ollama", "llama_server"):
        return True  # 本地模型不需要 key
    return bool(api_key and base_url)


def _min_sample() -> int:
    try:
        from app.services.commercial_benchmark import MIN_SAMPLE
        return int(MIN_SAMPLE)
    except Exception:  # 阈值读不到也不许编一个数出来
        logger.warning("[CreationTrend] 读取 MIN_SAMPLE 失败")
        return 0


def _in_board_count(category: str, platform: str = "") -> Optional[int]:
    """该分类在本机榜单库里真实在榜的条数（现算，不是字面量）；读不到返回 None。

    T-225：异常不许变成 0——0 在调用方等于"这个分类没语料"，那是把"读不到"
    说成了具体结论。
    """
    try:
        from app.services.commercial_benchmark import category_sample_count
        n = category_sample_count(category, platform or None)
    except Exception as exc:
        logger.warning("[CreationTrend] 在榜条数读取失败（不当成 0 本）: %s", exc)
        return None
    return None if n is None else int(n)


def build_availability(
    snapshot_count: int, category: str, platform: str = "", *, reason: Optional[str] = None
) -> dict:
    """把"这份报告到底可用不可用、为什么"显式写进响应。

    T-222：以前响应只有 source（llm/heuristic），前端拿不到"没生成 / 样本不足 / 取数失败"
    的区别，于是把 undefined 也渲染成"样本不足"——状态撒谎。这里一次说清四件事：
    available / sample_count / min_sample / unavailable_reason。

    sample_count 口径：crawler.db 里该分类真实在榜条数（新旧书榜一起算）；
    库里查不到（分类名对不上等）才退回快照条数，避免"有数据却报没数据"。
    """
    min_sample = _min_sample()
    db_count = _in_board_count(category, platform)
    if db_count is None:
        # 在榜条数读不到：只报这一期快照里真拿到的书数，绝不把"读不到"写成 0 本
        logger.info("[CreationTrend] 在榜条数读不到，sample_count 退回快照条数")
        sample_count = int(snapshot_count or 0)
    else:
        sample_count = db_count if db_count > 0 else int(snapshot_count or 0)
    available = bool(snapshot_count) and sample_count >= min_sample
    if reason in UNAVAILABLE_REASONS:
        available = False
    elif not available:
        reason = "empty_corpus" if sample_count <= 0 else "too_few_samples"
    else:
        reason = None
    return {
        "available": available,
        "sample_count": int(sample_count),
        "min_sample": min_sample,
        "unavailable_reason": reason,
        "snapshot_count": int(snapshot_count or 0),
    }


async def generate_creation_trend(
    books: List[Dict[str, Any]],
    *,
    platform: str,
    rank_type: str,
    gender: str,
    category: str,
    data_as_of: str = "",
    force: bool = False,
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> dict:
    raw_books = [b for b in (books or []) if isinstance(b, dict)]
    snapshot_count = len(raw_books)
    books = raw_books[:30]
    if not books:
        return {
            "success": False,
            "message": "当前分类没有榜单快照，请先同步榜单数据。",
            "source": "empty",
            **build_availability(0, category, platform, reason="empty_corpus"),
        }

    latest = data_as_of or datetime.now().strftime("%Y-%m-%d")
    fp = _fingerprint(books)
    # 缓存版本号随契约升级：v10 的旧缓存没有 available/sample_count，不能再拿来当"没问题"
    # v13：静默 AI 解读增强 + 所有灵感推荐书名严格 <=15 字
    key = f"v13_{latest}_{platform}_{rank_type}_{gender}_{category}_{fp}".replace("/", "_").replace("\\", "_")
    if not force:
        cached = _read_cache(key)
        if cached and "available" in cached:
            # 如果缓存的是历史报错降级数据 (source=heuristic 且存在错误原因)，允许重新尝试真实 AI 生成
            if cached.get("source") != "heuristic" or not cached.get("ai_unavailable_reason"):
                cached["cached"] = True
                return cached

    top_tags = _top_tags(books, 10)
    prompt_books = "\n".join(_book_line(i, b) for i, b in enumerate(books[:30]))
    prompt_tags = "、".join(f"{t}({c})" for t, c in top_tags) or "无标签"

    schema = {
        "report": {
            "headline": "一句话总判断，<=40字",
            "overview": "市场主叙事，120-180字，必须引用榜单里的题材/标签",
            "readerMood": "读者情绪，80-140字",
            "laneTrend": "赛道变化，80-140字",
            "topicOpportunity": "可切入的机会，80-140字",
            "commercialAdvice": "写作建议，80-160字，具体到书名/简介/前三章",
            "riskNotes": "风险提醒，80-160字，具体到不能写什么",
        },
        "hotWords": [{"word": "热词", "reason": "为什么热", "usage": "怎么用"}],
        "tags": ["7个题材标签"],
        "sentimentKeywords": ["6个读者情绪词"],
        "inspirations": [{
            "title": "新书标题，严格<=15字",
            "hook": "一句话卖点，<=40字",
            "coreSetting": "世界/核心设定，80-160字",
            "protagonist": "主角身份/性格/处境，60-120字",
            "conflict": "核心冲突，60-120字",
            "goldenFinger": "金手指/机制，60-140字",
            "sellingPoints": ["3个爽点/反差"],
            "keywords": ["3个标签"],
        }],
        "writingToolkit": {
            "titlePatterns": ["4条可套用标题句式"],
            "openingHooks": ["4条开篇钩子"],
            "characterArcs": ["4条人物弧线"],
            "plotDevices": ["4个剧情装置"],
            "avoidPitfalls": ["4条避坑提醒"],
        },
    }
    default_system = (
        "你是中文网文市场分析师，只根据用户给出的榜单快照归纳，不编造不存在的书或数据。"
        "你的输出必须是严格 JSON，不要 Markdown 代码围栏，不要解释。"
        "所有结论都要能回指到榜单里的书名、标签或排名；没有证据就写‘样本不足’。"
        "inspirations 不写开局/前三章，不要生成 openingScene。"
    )
    try:
        from app.core.prompt_registry import get_prompt
        system = get_prompt("trend_wind_vane", default_system)
    except Exception:
        system = default_system
    user = f"""【榜单】{platform} / {rank_type} / {gender} / {category} / {latest}
【Top30】
{prompt_books}

【标签分布】
{prompt_tags}

【任务】
生成“今日创作风向标”，面向正在决定下一本书写什么的作者。
0. **硬性体积约束**：整份 JSON 总字数（含键名）控制在 4200 字以内。宁可少写一条灵感、少一条工具条目，也不要把输出堆到被 max_tokens 截断 —— 截断一次，整份报告就作废。
   要求：
1. report.headline 一句话总判断；overview 说明市场主叙事，必须写出“哪两类/三类分流”，不要空泛。
2. 提炼 6 个 hotWords：必须是 3-6 字的**市场概念**（如“数值贬值/降维养老/手搓工业/阵营搅局/规则侵蚀/错位降临”），不要用“玄幻/穿越/系统”这种题材标签。每个给 reason（为什么现在有效）与 usage（具体怎么写）。
3. 只给真正达到可写标准的原创灵感，1-3 个即可；宁缺毋滥，不要为了凑数编造。不要直接抄榜单书名；**每条灵感的书名 title 必须严格控制在 15 字以内**；每个含 title/hook/coreSetting/protagonist/conflict/goldenFinger/sellingPoints/keywords；**不要写开局/前三章，不要生成 openingScene**。
   - protagonist 必须是具体职业/身份（如“基层法官助理/退役军工工匠/刚转正的实习调查员”），不能只写“底层少年”。
   - goldenFinger 必须有代价或限制，不能无脑无敌。
   - sellingPoints 是 3 条读者爽点，不是标签堆砌。
4. writingToolkit 的 5 个数组各 4 条；每条用“名称：解释”的结构，解释要具体到动作/场景，禁止“要写好人物”这类空话。
5. 严禁编造数据；没有证据的字段用“样本不足”而不是猜；不要复用榜单书名作为灵感标题。

【JSON 结构】
{json.dumps(schema, ensure_ascii=False, indent=2)}
"""
    # T-225：AI 这一环没成，也得说清是哪一种没成（未配置 / 超时 / 模型报错）。
    # 三种都仍然给本地兜底内容（source=heuristic），但原因必须能分开读。
    # T-427：默认模型失败后允许换一次「备胎」（仅限用户没显式指定模型时）——
    # 实测默认模型 nvidia/glm-5.3-flash 在生成长 JSON 时经常 120s 超时并熔断，
    # 而配置里同时启用着 agnes-3.0-flash（握手 1.4s），却没人用它。
    source = "llm"
    ai_unavailable_reason: Optional[str] = None
    eff_model = model or ""
    eff_provider = provider or None
    used_model = ""
    try:
        from app.core.llm_helper import call_llm
        cfg_model, cfg_provider = _llm_model()
        eff_model = model or cfg_model
        # 当调用方显式传了 model 但未传 provider 时，交由 call_llm 按 model 自动解析对应 provider，避免错配
        eff_provider = provider if provider else (None if model else cfg_provider)
        # 用户显式选了模型时，禁止功能域映射把它顶替成别的模型（Token 大盘也按真实模型记账）
        domain = None if model else "market_radar"
        if _ai_channel_ready(eff_model, eff_provider or cfg_provider, feature_domain=domain) is False:
            logger.info("[CreationTrend] AI 通道未配置，直接用本地兜底")
            ai_unavailable_reason = "ai_not_configured"
            data = _normalize({}, books, source="heuristic", category=category)
        else:
            # 与 llm_helper 的读超时对齐；原来 120s 上限会让慢模型在后台被提前判死
            eff_timeout = max(float(_llm_timeout()), 240.0)
            # 候选链：显式指定模型 → 只打它（尊重调用方，结论可复现）；
            # 走系统默认 → 失败后可以换一个已启用的其它文本模型再试一次。
            attempts: List[tuple] = [(eff_model, eff_provider)]
            if not model:
                _backup = _trend_backup_model(exclude=eff_model)
                if _backup:
                    attempts.append(_backup)
            obj = None
            last_error = ""
            for idx, (try_model, try_provider) in enumerate(attempts):
                try:
                    raw = await asyncio.wait_for(
                        call_llm(
                            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                            model=try_model,
                            provider=try_provider,
                            temperature=0.55,
                            max_tokens=6144,
                            novel_id="system_market_radar",
                            feature_domain=domain,
                            skip_auto_injection=True,
                            use_cache=False,
                        ),
                        timeout=eff_timeout,
                    )
                    obj = _extract_json(str(raw or ""))
                    if not obj and str(raw or "").strip():
                        # 首次返回自然语言分析时，静默补跑一次结构化整理（不落 AI 解读历史表）
                        reformat_raw = await asyncio.wait_for(
                            call_llm(
                                messages=[
                                    {
                                        "role": "system",
                                        "content": "你是结构化整理助手。请把用户提供的榜单 AI 解读文本严格整理成指定的 JSON 对象，不要输出任何解释或 Markdown 围栏；所有 inspirations[].title 必须严格控制在 15 字以内。",
                                    },
                                    {
                                        "role": "user",
                                        "content": f"【榜单解读原文】\n{str(raw)[:6000]}\n\n【目标 JSON 结构】\n{json.dumps(schema, ensure_ascii=False)}",
                                    },
                                ],
                                model=try_model,
                                provider=try_provider,
                                temperature=0.2,
                                max_tokens=4096,
                                novel_id="system_market_radar",
                                feature_domain=domain,
                                skip_auto_injection=True,
                                use_cache=False,
                            ),
                            timeout=min(eff_timeout, 120.0),
                        )
                        obj = _extract_json(str(reformat_raw or ""))
                    if obj:
                        used_model = try_model
                        break
                    last_error = "非 JSON"
                except asyncio.TimeoutError:
                    last_error = "超时"
                except Exception as exc:
                    last_error = "%s: %s" % (type(exc).__name__, exc)
                logger.warning(
                    "[CreationTrend] 第 %d/%d 个模型 %s 未成（%s），%s",
                    idx + 1, len(attempts), try_model, last_error,
                    "换备胎重试" if idx + 1 < len(attempts) else "回退启发式",
                )
            if obj:
                data = _normalize(obj, books, source="llm", category=category)
            else:
                ai_unavailable_reason = "ai_timeout" if last_error == "超时" else "ai_error"
                data = _normalize({}, books, source="heuristic", category=category)
    except Exception as exc:
        logger.warning(
            "[CreationTrend] LLM 失败（model=%s provider=%s，%s: %s），回退启发式",
            eff_model, eff_provider, type(exc).__name__, exc,
        )
        ai_unavailable_reason = "ai_error"
        data = _normalize({}, books, source="heuristic", category=category)

    data.update({
        "success": True,
        "version": 1,
        "platform": platform,
        "rank_type": rank_type,
        "gender": gender,
        "category": category,
        "data_as_of": latest,
        "issue": latest.replace("-", ""),
        "books_count": len(books),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "cached": False,
        # None = 这一次真的用上了 AI；否则说明是哪一种没成（前端逐条有人话）
        "ai_unavailable_reason": ai_unavailable_reason,
        **build_availability(snapshot_count, category, platform),
    })
    _write_cache(key, data)
    return data
