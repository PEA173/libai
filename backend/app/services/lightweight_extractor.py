"""
轻量级实体/关系抽取器 — jieba分词 + 正则规则 + 可选spaCy NER
不依赖LLM，纯代码实现，与graph_extractor/relationship_service输出格式兼容
"""
import re
import logging
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

import jieba
import jieba.posseg as pseg

logger = logging.getLogger(__name__)

# spaCy 惰性备用（默认不载入，避免启动阻塞数秒）
_spacy = None
_NLP = None

# jieba 常误标为 nr（人名）的常见非人名词汇黑名单
PERSON_NAME_BLACKLIST = frozenset((
    # 代词/指示词
    "我们", "你们", "他们", "她们", "自己", "大家", "别人", "人家",
    "不是", "是我", "是我", "不是我", "是你", "是他", "是她",
    # 副词/连词/助词
    "还是", "已经", "只是", "就是", "但是", "可是", "然而", "虽然",
    "因为", "所以", "如果", "即使", "无论", "不管", "何况", "况且",
    "难道", "莫非", "何必", "何况", "与其", "宁可", "宁愿",
    # 动词/形容词短语
    "怒吼", "咆哮", "嘶吼", "低吼", "狂吼", "怒喝", "大喝",
    "怎么", "怎样", "如何", "为何", "为什么", "干什么", "做什么",
    "刚要", "正要", "想要", "需要", "不要", "只要", "必要",
    "知道", "不知", "我知", "你知", "他知", "她知", "谁知",
    "没人", "有人", "无人", "何人", "谁人",
    # 常见误识别短语
    "话还没", "还没", "还没有", "没想", "没想到", "不料",
    "谁不知", "没人知", "无人知", "不得知",
    "一道", "一起", "一边", "一旁", "一侧",
    "也就是", "不过是", "不过是", "正是", "正是",
    "那你", "那我", "那他", "那她",
    # 时间/方位/数量
    "今天", "明天", "昨天", "现在", "当时", "此时", "此刻",
    "上面", "下面", "前面", "后面", "左边", "右边", "中间",
    "第一", "第二", "第三", "最后", "最初",
    # 其他高频误识别
    "一声", "一声", "一声不", "一声不吭",
    "话说", "却说", "但说", "且说", "再说",
    "只见", "但见", "忽见", "遥见",
    "心中", "心头", "心底", "心里",
    "如此", "这般", "那样", "这样",
))

PERSON_SUFFIXES = (
    "王", "李", "张", "刘", "陈", "杨", "黄", "赵", "周", "吴",
    "徐", "孙", "马", "朱", "胡", "郭", "林", "何", "高", "罗",
    "郑", "梁", "谢", "宋", "唐", "韩", "许", "邓", "冯", "曹",
    "彭", "曾", "萧", "田", "董", "袁", "潘", "蔡", "蒋", "余",
    "于", "杜", "叶", "程", "魏", "苏", "吕", "丁", "任", "卢",
    "姚", "沈", "钟", "姜", "崔", "谭", "陆", "范", "汪", "廖",
    "石", "金", "韦", "贾", "夏", "付", "方", "邹", "熊", "白",
    "孟", "秦", "邱", "侯", "江", "尹", "薛", "闫", "龙", "雷",
    "史", "陶", "贺", "顾", "毛", "郝", "龚", "邵", "万", "钱",
    "严", "覃", "武", "戴", "莫", "孔", "向", "汤", "温", "戴",
)

PERSON_TITLES = (
    "师父", "师傅", "师兄", "师姐", "师弟", "师妹",
    "长老", "掌门", "宗主", "峰主", "殿主", "阁主",
    "前辈", "晚辈", "道友", "真人", "仙人", "尊者",
    "少主", "公主", "王子", "皇帝", "皇后", "将军",
    "公子", "小姐", "老爷", "夫人", "大人", "首长",
    "老", "小", "大",
)

LOCATION_KEYWORDS = (
    "山", "峰", "谷", "洞", "湖", "河", "江", "海", "城", "镇",
    "村", "岛", "关", "堡", "殿", "宫", "阁", "楼", "寺", "庙",
    "庄", "园", "林", "森", "原", "丘", "崖", "潭", "泉", "涧",
    "峡", "湾", "崖", "塔", "桥", "亭", "台", "轩", "苑",
    "界", "域", "境", "天", "地", "世界", "位面", "虚空",
    "门", "派", "宗", "教", "盟", "帮", "会", "府",
)

PLACE_PREFIXES = (
    "青云", "天剑", "玄天", "紫霄", "碧落", "苍穹", "九天",
    "幽冥", "修罗", "龙渊", "凤鸣", "凌云", "落霞", "听雨",
    "沧海", "明月", "长风", "破晓", "星辰", "万象",
)

RELATION_PATTERNS: List[Tuple[re.Pattern, str, str]] = [
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(师父|师傅|弟子|徒弟|学生)"), "师徒", "work"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(师兄|师姐|师弟|师妹)"), "同门", "work"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(父亲|母亲|父亲|爹|娘|父|母|爸|妈|爸爸|妈妈)"), "亲属", "family"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(儿子|女儿|孩子|后代)"), "亲属", "family"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(妻子|丈夫|夫君|娘子|老婆|老公|爱人|伴侣)"), "夫妻", "family"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(兄|弟|姐|妹|兄弟|姐妹|哥哥|弟弟|姐姐|妹妹|兄长)"), "亲属", "family"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(祖父|祖母|爷爷|奶奶|外公|外婆|祖父|祖母)"), "亲属", "family"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(朋友|挚友|知己|知音|好友)"), "友情", "social"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(敌人|对手|仇人|仇敌|死敌)"), "敌对", "conflict"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(上司|领导|上级|主公|君主|主人)"), "上下级", "work"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(下属|手下|仆人|随从|护卫)"), "上下级", "work"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(恋人|爱人|心上人|意中人|喜欢的人)"), "恋爱", "romance"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})(喜欢|爱慕|倾心|心仪|暗恋)了?([\u4e00-\u9fa5]{1,6})"), "单恋", "romance"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})(和|与|跟|同)([\u4e00-\u9fa5]{1,6})(成亲|结婚|拜堂|洞房)"), "夫妻", "family"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})(和|与|跟)([\u4e00-\u9fa5]{1,6})(决斗|大战|开战|对峙|拼命)"), "敌对", "conflict"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})(拜入|加入|投入|进入)([\u4e00-\u9fa5]{2,8}(门|派|宗|教|盟|帮|会|府))"), "加入", "work"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})(统治|掌管|管理|治理|掌控)([\u4e00-\u9fa5]{2,8})"), "统治", "work"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})的(法宝|兵器|武器|宝物|灵器|神器|道具)"), "拥有", "ownership"),
    (re.compile(r"([\u4e00-\u9fa5]{1,6})(住在|居住|位于|坐落于|位于|地处)([\u4e00-\u9fa5]{2,10})"), "居住", "locates"),
]

CHAPTER_PERSON_PATTERN = re.compile(
    r"(?:^|(?<=[。！？\n]))[\s]*"
    r"([\u4e00-\u9fa5]{2,4})(?:"
    r"(?:说道|道|问|答|叹|笑|怒|喝|喊|叫|喝道|笑道|怒道|叹道|冷道|叹道|低声道|轻声道|大声道|淡淡道|冷冷道|缓缓道|淡淡说道|冷冷说道))"
)

CHAPTER_DIALOGUE_PATTERN = re.compile(
    r"[\"\"「」『』]([\u4e00-\u9fa5]{0,30})[\"\"「」『』]"
)

LOCATION_CONTEXT_PATTERN = re.compile(
    r"(?:来到|到达|进入|离开|抵达|前往|走过|路过|经过|站在|坐在|位于|身处|置身)"
    r"(?:了)?"
    r"([\u4e00-\u9fa5]{2,10}(?:山|峰|谷|洞|湖|河|江|海|城|镇|村|殿|宫|阁|楼|寺|庙|关|堡|岛|庄|园|林|界|域|境))"
)

FACTION_PATTERN = re.compile(
    r"([\u4e00-\u9fa5]{2,6})(?:门|派|宗|教|盟|帮|会|府|殿|阁|堂)"
)


def _is_person_name(word: str) -> bool:
    if not word or len(word) < 2 or len(word) > 4:
        return False
    if not all('\u4e00' <= c <= '\u9fa5' for c in word):
        return False
    if word in PERSON_NAME_BLACKLIST:
        return False
    if word in LOCATION_KEYWORDS:
        return False
    if word[:1] in PERSON_SUFFIXES:
        return True
    if any(word.endswith(t) for t in ("儿", "子")) and len(word) >= 3:
        return True
    return False


def _is_location_name(word: str, context: str = "") -> bool:
    if not word or len(word) < 2:
        return False
    if not any(k in word for k in LOCATION_KEYWORDS):
        return False
    if any(p in word for p in PLACE_PREFIXES):
        return True
    if context:
        ctx_kw = ("来到", "到达", "进入", "离开", "前往", "位于", "身处", "置身", "走过", "路过", "站在", "坐在")
        if any(kw in context for kw in ctx_kw):
            return True
    return True


def _is_faction_name(word: str) -> bool:
    if not word or len(word) < 3 or len(word) > 8:
        return False
    suffixes = ("门", "派", "宗", "教", "盟", "帮", "会", "府", "殿", "阁", "堂")
    return any(word.endswith(s) for s in suffixes)


def extract_entities_lightweight(text: str) -> Dict[str, Any]:
    """
    基于jieba分词+正则的轻量级实体抽取

    Returns:
        {"entities": [...], "relationships": [...]}
    """
    if not text or not text.strip():
        return {"entities": [], "relationships": []}

    entities_map: Dict[str, Dict[str, Any]] = {}
    relationships: List[Dict[str, Any]] = []

    words_with_pos = pseg.cut(text)

    for word, flag in words_with_pos:
        word = word.strip()
        if not word:
            continue
        # 人名识别：_is_person_name 通过，或 jieba 标注 nr 且不在黑名单中且首字为常见姓氏
        is_person = _is_person_name(word)
        if not is_person and flag in ("nr", "nr1", "nr2"):
            # jieba 误标率高，额外校验：必须在黑名单外且首字为姓氏
            if word not in PERSON_NAME_BLACKLIST and word[:1] in PERSON_SUFFIXES:
                is_person = True
        if is_person:
            if word not in entities_map:
                entities_map[word] = {
                    "name": word,
                    "type": "person",
                    "aliases": [],
                    "description": "",
                }
        elif _is_faction_name(word):
            if word not in entities_map:
                entities_map[word] = {
                    "name": word,
                    "type": "faction",
                    "aliases": [],
                    "description": "",
                }

    for m in LOCATION_CONTEXT_PATTERN.finditer(text):
        loc = m.group(1)
        if loc and len(loc) >= 2 and loc not in entities_map:
            if _is_location_name(loc, text[m.start():m.end()]):
                entities_map[loc] = {
                    "name": loc,
                    "type": "location",
                    "aliases": [],
                    "description": "",
                }

    for m in FACTION_PATTERN.finditer(text):
        f = m.group(1)
        if f and len(f) >= 2 and f not in entities_map:
            entities_map[f] = {
                "name": f,
                "type": "faction",
                "aliases": [],
                "description": "",
            }

    # 后处理：过滤仅出现一次且首字非姓氏的"人名"（jieba误标产物）
    person_names = [name for name, e in entities_map.items() if e["type"] == "person"]
    for name in person_names:
        if name[:1] in PERSON_SUFFIXES:
            continue  # 首字为姓氏，保留
        occurrence = text.count(name)
        if occurrence <= 1:
            del entities_map[name]

    for pattern, rel_label, rel_type in RELATION_PATTERNS:
        for m in pattern.finditer(text):
            groups = m.groups()
            if len(groups) == 3:
                src, _, tgt = groups
            elif len(groups) == 2:
                src, tgt = groups
            else:
                continue
            src = src.strip() if isinstance(src, str) else ""
            tgt = tgt.strip() if isinstance(tgt, str) else ""
            if not src or not tgt or src == tgt:
                continue
            if len(src) > 6 or len(tgt) > 6:
                continue

            if src not in entities_map:
                entities_map[src] = {
                    "name": src, "type": "person",
                    "aliases": [], "description": "",
                }
            if tgt not in entities_map:
                is_loc = _is_location_name(tgt) or _is_faction_name(tgt)
                entities_map[tgt] = {
                    "name": tgt,
                    "type": "location" if is_loc else "person",
                    "aliases": [], "description": "",
                }

            evidence = text[max(0, m.start() - 20):min(len(text), m.end() + 20)].strip()
            relationships.append({
                "source": src,
                "target": tgt,
                "relation": rel_label,
                "type": rel_type,
                "weight": 3,
                "evidence": evidence,
            })

    persons = [e for e in entities_map.values() if e["type"] == "person"]
    if len(persons) >= 2:
        for i in range(len(persons)):
            for j in range(i + 1, min(i + 5, len(persons))):
                p1, p2 = persons[i]["name"], persons[j]["name"]
                pattern_re = re.compile(
                    re.escape(p1) + r".{0,30}" + re.escape(p2)
                    + r"|" + re.escape(p2) + r".{0,30}" + re.escape(p1)
                )
                matches = list(pattern_re.finditer(text))
                if matches and len(matches) >= 2:
                    exists = any(
                        r["source"] in (p1, p2) and r["target"] in (p1, p2)
                        for r in relationships
                    )
                    if not exists:
                        evidence = matches[0].group()[:80]
                        relationships.append({
                            "source": p1,
                            "target": p2,
                            "relation": "互动",
                            "type": "social",
                            "weight": min(2 + len(matches), 6),
                            "evidence": evidence,
                        })

    result_entities = list(entities_map.values())
    for e in result_entities:
        if e["aliases"] is None:
            e["aliases"] = []

    return {"entities": result_entities, "relationships": relationships}


def extract_chapter_lightweight(text: str, chapter_no: int) -> Dict[str, Any]:
    """
    章节级抽取：结合上下文的轻量级抽取

    Args:
        text: 章节全文
        chapter_no: 章节号

    Returns:
        {"entities": [...], "relationships": [...]}
    """
    if not text or not text.strip():
        return {"entities": [], "relationships": []}

    base_result = extract_entities_lightweight(text)

    speaker_mentions: Dict[str, int] = defaultdict(int)
    for m in CHAPTER_PERSON_PATTERN.finditer(text):
        name = m.group(1)
        if _is_person_name(name):
            speaker_mentions[name] += 1

    for name, count in speaker_mentions.items():
        found = False
        for e in base_result["entities"]:
            if e["name"] == name:
                e["description"] = f"第{chapter_no}章中对话{count}次"
                found = True
                break
        if not found:
            base_result["entities"].append({
                "name": name,
                "type": "person",
                "aliases": [],
                "description": f"第{chapter_no}章中对话{count}次",
            })

    location_mentions: Dict[str, int] = defaultdict(int)
    for m in LOCATION_CONTEXT_PATTERN.finditer(text):
        loc = m.group(1)
        if loc and len(loc) >= 2:
            location_mentions[loc] += 1

    for loc, count in location_mentions.items():
        found = False
        for e in base_result["entities"]:
            if e["name"] == loc:
                found = True
                break
        if not found and _is_location_name(loc):
            base_result["entities"].append({
                "name": loc,
                "type": "location",
                "aliases": [],
                "description": f"第{chapter_no}章中出现{count}次",
            })

    paragraphs = re.split(r'\n\s*\n', text)
    for para in paragraphs:
        para = para.strip()
        if len(para) < 10:
            continue
        persons_in_para = [
            e["name"] for e in base_result["entities"]
            if e["type"] == "person" and e["name"] in para
        ]
        locs_in_para = [
            e["name"] for e in base_result["entities"]
            if e["type"] == "location" and e["name"] in para
        ]
        for loc in locs_in_para:
            for person in persons_in_para:
                exists = any(
                    r["source"] == person and r["target"] == loc
                    for r in base_result["relationships"]
                )
                if not exists:
                    base_result["relationships"].append({
                        "source": person,
                        "target": loc,
                        "relation": "位于",
                        "type": "locates",
                        "weight": 2,
                        "evidence": para[:100],
                    })

    return base_result


def fast_merge_extractions(
    extractions: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    代码级快速合并多段抽取结果（去重+聚合），不调用LLM

    与 graph_extractor._fast_merge 输出格式兼容
    """
    if not extractions:
        return {"entities": [], "relationships": []}

    merged_entities: Dict[str, Dict] = {}
    alias_to_name: Dict[str, str] = {}
    merged_rels: Dict[tuple, Dict] = {}

    for ext in extractions:
        for e in ext.get("entities", []):
            name = e.get("name")
            if not name:
                continue
            target_name = alias_to_name.get(name, name)
            if target_name not in merged_entities:
                merged_entities[target_name] = {
                    "name": target_name,
                    "type": e.get("type", "person"),
                    "aliases": set(e.get("aliases", []) or []),
                    "description": e.get("description", ""),
                }
            else:
                existing = merged_entities[target_name]
                desc = e.get("description", "")
                if desc and desc not in existing["description"]:
                    existing["description"] = (
                        (existing["description"] + " " + desc).strip()
                    )
                existing["aliases"].update(e.get("aliases", []) or [])
            for alias in merged_entities[target_name]["aliases"]:
                alias_to_name[alias] = target_name
            alias_to_name[name] = target_name

    for ext in extractions:
        for rel in ext.get("relationships", []):
            src = alias_to_name.get(rel.get("source"), rel.get("source"))
            tgt = alias_to_name.get(rel.get("target"), rel.get("target"))
            if not src or not tgt or src == tgt:
                continue
            rtype = (rel.get("type") or "social").lower()
            key = tuple(sorted([src, tgt])) + (rtype,)
            weight = rel.get("weight") or 1
            try:
                weight = int(weight)
            except (ValueError, TypeError):
                weight = 1

            if key not in merged_rels:
                merged_rels[key] = {
                    "source": src,
                    "target": tgt,
                    "relation": rel.get("relation") or "互动",
                    "type": rtype,
                    "weight": min(weight, 10),
                    "evidence": [rel.get("evidence")] if rel.get("evidence") else [],
                }
            else:
                m = merged_rels[key]
                m["weight"] = min((m.get("weight") or 1) + weight, 10)
                ev = rel.get("evidence")
                if ev and ev not in m["evidence"]:
                    m["evidence"].append(ev)
                rname = rel.get("relation") or "互动"
                if rname != m["relation"] and rname not in m["relation"]:
                    m["relation"] += "、" + rname

    final_entities = []
    for e in merged_entities.values():
        e["aliases"] = list(e["aliases"])
        final_entities.append(e)

    final_rels = []
    for rel in merged_rels.values():
        rel["evidence"] = " | ".join(rel["evidence"][:3])
        final_rels.append(rel)

    return {"entities": final_entities, "relationships": final_rels}
