"""
反AI腔检测 Guard - 共享 ProseForge 统一模式库 (anti_ai_patterns v0.4.5)
检测AI生成文本中的典型模式，帮助作者去除AI痕迹
"""

import re
from typing import Dict, List, Any

from app.services.proseforge.guards.anti_ai_guard import (
    NOT_A_B_PATTERNS,
    AI_CLICHE_PATTERNS,
    FALSE_AGENCY_PATTERNS,
    THROAT_CLEARING_PATTERNS,
    DRAMATIC_FRAGMENTATION_PATTERNS,
    NARRATOR_DISTANCE_PATTERNS as PF_NARRATOR_DISTANCE_PATTERNS,
    LAZY_EXTREME_PATTERNS,
)


# ========== 反AI腔正则模式（从 ProseForge 统一套件派生，避免硬编码重复） ==========

# "不是A而是B" 密度评分
NOT_BUT_PATTERNS = list(dict.fromkeys(
    [p for p, _ in NOT_A_B_PATTERNS] + [
        r'不是.{1,40}而是',
        r'并非.{1,40}而是',
        r'不.{1,20}而是.{1,20}',
        r'与其说.{1,30}不如说',
    ]
))

# AI套话模式
AI_Cliche_PATTERNS = list(dict.fromkeys(
    [p for p, _ in AI_CLICHE_PATTERNS] + [
        r'那一刻[，,]?[^。]{0,20}(终于|忽然|突然)',
        r'她?终于明白[了]?',
        r'他?深深地吸了一口气',
        r'时间仿佛凝固了',
        r'空气中弥漫着',
        r'不知为何',
        r'在这一刻',
        r'一切都变得',
        r'命运的齿轮',
        r'心中涌起一股',
        r'眼眶不禁',
        r'嘴角微微上扬',
        r'目光中带着',
    ]
))

# 假人动作模式（非人类行为）
FAKE_ACTION_PATTERNS = list(dict.fromkeys(
    [p for p, _ in FALSE_AGENCY_PATTERNS] + [
        r'(灵气|灵力).{1,10}(活跃|躁动|沸腾|涌动)',
        r'(空气|气氛).{1,10}(凝重|凝固|沉重)',
        r'(时间|空间).{1,10}(扭曲|碎裂|崩塌)',
        r'(力量|能量).{1,10}(汇聚|爆发|涌)',
        r'(意志|精神).{1,10}(坚定|动摇|崩溃)',
    ]
))

# 白话开头模式
COLLOQUIAL_OPENING_PATTERNS = list(dict.fromkeys(
    [p for p, _ in THROAT_CLEARING_PATTERNS] + [
        r'(说白了|实话实说|坦白讲)',
        r'(不得不说|不得不承认)',
        r'(简单来说|换句话说)',
        r'(众所周知|大家都知道)',
    ]
))

# 碎片化句式
FRAGMENT_PATTERNS = list(dict.fromkeys(
    [p for p, _ in DRAMATIC_FRAGMENTATION_PATTERNS] + [
        r'[^。]{2,8}。\s*就(这样|那样)。',
        r'[^。]{2,8}。\s*他想。',
        r'[^。]{2,8}。\s*她想。',
    ]
))

# 旁白距离感
NARRATOR_DISTANCE_PATTERNS = list(dict.fromkeys(
    [p for p, _ in PF_NARRATOR_DISTANCE_PATTERNS] + [
        r'没人(注意|察觉|发现)',
        r'人们(总是|往往|常常)',
        r'世人(皆|都)',
        r'众生(皆|都)',
    ]
))

# 绝对化表述
ABSOLUTE_PATTERNS = list(dict.fromkeys(
    [p for p, _ in LAZY_EXTREME_PATTERNS] + [
        r'一切(都|似乎|好像)',
        r'所有(人都|的人)',
        r'永远(不会|无法|不可能)',
        r'绝对(是|不是|会|不会)',
        r'从来(没有|不|未曾)',
    ]
))


def run_anti_ai_check(text: str, chapter_no: int = 1) -> Dict[str, Any]:
    """
    运行反AI腔检测
    
    Args:
        text: 章节文本内容
        chapter_no: 章节号
        
    Returns:
        检测报告字典
    """
    findings = []
    metrics = {}
    
    # 1. 检测"不是A而是B"模式
    not_but_matches = []
    for pattern in NOT_BUT_PATTERNS:
        matches = re.findall(pattern, text)
        not_but_matches.extend(matches)
    
    if not_but_matches:
        density = len(not_but_matches) / max(len(text) / 1000, 1)
        metrics['not_but_density'] = round(density, 2)
        if density > 3:
            findings.append({
                'level': 'warning',
                'category': 'ai_pattern',
                'message': f'"不是A而是B"模式密度过高: {len(not_but_matches)}处 (密度{density:.1f}/千字)',
                'evidence': not_but_matches[:3],
                'suggestion': '尝试用更自然的转折方式，如直接陈述或用"其实"、"实际上"替代'
            })
    
    # 2. 检测AI套话
    cliche_matches = []
    for pattern in AI_Cliche_PATTERNS:
        matches = re.findall(pattern, text)
        cliche_matches.extend(matches)
    
    if cliche_matches:
        metrics['cliche_count'] = len(cliche_matches)
        if len(cliche_matches) > 5:
            findings.append({
                'level': 'warning',
                'category': 'ai_pattern',
                'message': f'AI套话过多: {len(cliche_matches)}处',
                'evidence': cliche_matches[:5],
                'suggestion': '减少"深深地"、"仿佛"、"终于"等AI常用表达，用具体动作替代'
            })
    
    # 3. 检测假人动作
    fake_action_matches = []
    for pattern in FAKE_ACTION_PATTERNS:
        matches = re.findall(pattern, text)
        fake_action_matches.extend(matches)
    
    if fake_action_matches:
        metrics['fake_action_count'] = len(fake_action_matches)
        if len(fake_action_matches) > 3:
            findings.append({
                'level': 'warning',
                'category': 'ai_pattern',
                'message': f'假人动作过多: {len(fake_action_matches)}处',
                'evidence': fake_action_matches[:3],
                'suggestion': '用具体的身体反应替代抽象的能量/气氛描写'
            })
    
    # 4. 检测白话开头
    colloquial_matches = []
    for pattern in COLLOQUIAL_OPENING_PATTERNS:
        matches = re.findall(pattern, text)
        colloquial_matches.extend(matches)
    
    if colloquial_matches:
        metrics['colloquial_count'] = len(colloquial_matches)
        if len(colloquial_matches) > 3:
            findings.append({
                'level': 'info',
                'category': 'ai_pattern',
                'message': f'白话开头过多: {len(colloquial_matches)}处',
                'evidence': colloquial_matches[:3],
                'suggestion': '减少"说白了"、"不得不说"等口头禅式开头'
            })
    
    # 5. 检测碎片化句式
    fragment_matches = []
    for pattern in FRAGMENT_PATTERNS:
        matches = re.findall(pattern, text)
        fragment_matches.extend(matches)
    
    if fragment_matches:
        metrics['fragment_count'] = len(fragment_matches)
        if len(fragment_matches) > 5:
            findings.append({
                'level': 'warning',
                'category': 'ai_pattern',
                'message': f'碎片化句式过多: {len(fragment_matches)}处',
                'evidence': fragment_matches[:3],
                'suggestion': '合并短句，增加句子的连贯性和信息密度'
            })
    
    # 6. 检测旁白距离感
    narrator_matches = []
    for pattern in NARRATOR_DISTANCE_PATTERNS:
        matches = re.findall(pattern, text)
        narrator_matches.extend(matches)
    
    if narrator_matches:
        metrics['narrator_distance_count'] = len(narrator_matches)
        if len(narrator_matches) > 3:
            findings.append({
                'level': 'info',
                'category': 'ai_pattern',
                'message': f'旁白距离感过强: {len(narrator_matches)}处',
                'evidence': narrator_matches[:3],
                'suggestion': '用具体角色视角替代全知视角的概括性描述'
            })
    
    # 7. 检测绝对化表述
    absolute_matches = []
    for pattern in ABSOLUTE_PATTERNS:
        matches = re.findall(pattern, text)
        absolute_matches.extend(matches)
    
    if absolute_matches:
        metrics['absolute_count'] = len(absolute_matches)
        if len(absolute_matches) > 5:
            findings.append({
                'level': 'info',
                'category': 'ai_pattern',
                'message': f'绝对化表述过多: {len(absolute_matches)}处',
                'evidence': absolute_matches[:3],
                'suggestion': '用"几乎"、"大多数"、"似乎"等限定词替代绝对化表述'
            })
    
    # 8. 可判定检查：套话密度（每2000字）/句长起伏/防御性解释段（机械查，带证据）
    from .prose_checks import (check_cliche_density, check_sentence_rhythm,
                               check_defensive_exposition)
    for res, label in [(check_cliche_density(text), '套话密度'),
                       (check_sentence_rhythm(text), '句长起伏'),
                       (check_defensive_exposition(text), '防御性解释段')]:
        metrics[res['check']] = {k: v for k, v in res.items()
                                 if k in ('status', 'count', 'per_2000', 'cv', 'sentences')}
        if res['status'] in ('warning', 'fail'):
            findings.append({
                'level': 'warning' if res['status'] == 'fail' else 'info',
                'category': 'ai_pattern',
                'message': f"{label}机械查{res['status']}：{res.get('threshold', '')}",
                'evidence': [e.get('quote', '') for e in res.get('evidence', [])][:5]
                            or [f.get('quote', '') for f in res.get('flagged', [])][:3],
                'suggestion': res.get('fix', ''),
            })

    # 计算总分
    total_score = 0
    for finding in findings:
        if finding['level'] == 'warning':
            total_score += 15
        else:
            total_score += 5
    
    # 判定状态
    if total_score == 0:
        status = 'pass'
    elif total_score <= 20:
        status = 'pass'
    elif total_score <= 40:
        status = 'warning'
    else:
        status = 'fail'
    
    return {
        'guard': 'anti_ai',
        'status': status,
        'score': total_score,
        'max_score': 100,
        'findings': findings,
        'metrics': metrics,
        'summary': f'反AI腔检测: {status.upper()} (得分: {total_score}/100)'
    }
