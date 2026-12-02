"""
可见后果词库 - 从 Novel-Forge 移植
四类可见后果的中文词库，用于检测场景是否有真实代价
"""

from typing import Dict, List, Set, Any


# ========== 四类可见后果词库 ==========

# 物理代价
PHYSICAL_COST = [
    # 身体反应
    "痉挛", "抽搐", "颤抖", "发抖", "战栗", "哆嗦",
    "手抖", "腿软", "脚软", "膝盖发软", "站立不稳",
    "冷汗", "大汗", "虚汗", "盗汗",
    "肿包", "淤青", "红肿", "肿胀",
    "渗血", "流血", "出血", "滴血",
    "酸痛", "刺痛", "剧痛", "钝痛", "灼痛",
    "眩晕", "头晕", "眼花", "耳鸣",
    "窒息", "呼吸困难", "喘不过气",
    # 感官描述
    "铁锈味", "血腥味", "焦糊味", "酸味",
    "眼前发黑", "视线模糊", "天旋地转",
    # 身体状态
    "脱力", "力竭", "精疲力竭", "筋疲力尽",
    "虚弱", "憔悴", "苍白", "惨白",
    "发烧", "高烧", "低烧", "寒战",
]

# 物品代价
OBJECT_COST = [
    # 损坏
    "裂纹", "裂开", "碎裂", "破碎", "碎屑",
    "卷刃", "崩刃", "缺口",
    "凹陷", "变形", "弯曲",
    "折断", "断裂", "断开", "断成两截",
    "磨损", "磨痕", "划痕",
    # 消耗
    "消耗", "耗尽", "用完", "燃尽",
    "枯竭", "干涸", "见底",
    # 状态变化
    "暗淡", "失去光泽", "蒙尘",
    "生锈", "腐蚀", "侵蚀",
]

# 社会代价
SOCIAL_COST = [
    # 处罚
    "记名", "记过", "通报批评",
    "扣饭", "禁足", "关禁闭",
    "罚款", "赔款", "赔偿",
    # 排斥
    "排挤", "孤立", "冷落",
    "嘲笑", "讥讽", "讽刺", "挖苦",
    "被赶", "驱逐", "逐出", "开除",
    # 名誉
    "名声扫地", "颜面尽失", "丢脸",
    "被人指点", "背后议论", "闲言碎语",
    # 关系
    "断交", "绝交", "决裂",
    "疏远", "冷淡", "不信任",
]

# 规则代价
RULE_COST = [
    # 违规
    "坏了规矩", "违反规定", "违规",
    "欠账", "欠债", "欠人情",
    # 惩罚
    "补考", "重修", "重考",
    "罚", "处罚", "惩罚", "惩戒",
    "不合格", "不达标", "未通过",
    # 限制
    "禁制", "封印", "压制", "限制",
    "代价", "反噬", "后遗症",
]


def find_all_consequences(text: str) -> Dict[str, List[str]]:
    """
    扫描文本中的所有可见后果
    
    Args:
        text: 文本内容
        
    Returns:
        四类后果的匹配结果
    """
    results = {
        'physical': [],
        'object': [],
        'social': [],
        'rule': []
    }
    
    for kw in PHYSICAL_COST:
        if kw in text:
            results['physical'].append(kw)
    
    for kw in OBJECT_COST:
        if kw in text:
            results['object'].append(kw)
    
    for kw in SOCIAL_COST:
        if kw in text:
            results['social'].append(kw)
    
    for kw in RULE_COST:
        if kw in text:
            results['rule'].append(kw)
    
    return results


def has_minimum_visible_cost(
    text: str,
    min_categories: int = 2,
    min_total: int = 3
) -> Dict[str, Any]:
    """
    检查文本是否有至少N个可见后果（去重）
    
    Args:
        text: 文本内容
        min_categories: 最少需要覆盖的后果类别数
        min_total: 最少需要的后果总数（去重后）
        
    Returns:
        检查结果字典
    """
    consequences = find_all_consequences(text)
    
    # 去重统计
    all_unique = set()
    categories_with_cost = []
    
    for category, items in consequences.items():
        if items:
            categories_with_cost.append(category)
            all_unique.update(items)
    
    total_unique = len(all_unique)
    categories_count = len(categories_with_cost)
    
    # 判定
    has_minimum = categories_count >= min_categories and total_unique >= min_total
    
    return {
        'has_minimum': has_minimum,
        'total_unique': total_unique,
        'categories_count': categories_count,
        'categories': categories_with_cost,
        'details': consequences,
        'summary': f'可见后果: {total_unique}个 (覆盖{categories_count}类)' + 
                   (' ✓' if has_minimum else f' (需要{min_categories}类{min_total}个)')
    }


def get_consequence_score(text: str) -> int:
    """
    计算可见后果得分（0-100）
    
    Args:
        text: 文本内容
        
    Returns:
        得分 (越高越好，表示场景代价越充分)
    """
    consequences = find_all_consequences(text)
    
    # 每类后果的权重
    weights = {
        'physical': 3,  # 物理代价最重要
        'object': 2,
        'social': 2,
        'rule': 1
    }
    
    score = 0
    for category, items in consequences.items():
        # 去重后计分，每类最多20分
        unique_items = len(set(items))
        category_score = min(unique_items * weights[category], 20)
        score += category_score
    
    return min(score, 100)
