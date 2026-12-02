"""
幻觉拦截 Guard - 共享 ProseForge 统一模式库
检测AI生成文本中的幻觉问题，如人物状态突变、关系突变、新设定未授权等
"""

import re
from typing import Dict, List, Any

from app.services.proseforge.guards.hallucination_guard import (
    REALM_PATTERNS,
    RELATION_PATTERNS,
    NEW_FACTION_PATTERNS,
    NEW_POWER_PATTERNS,
    PREMISE_PATTERNS,
)


# ========== 幻觉检测正则模式（与 ProseForge 统一模式库对齐） ==========

# 境界突变检测
REALM_CHANGE_PATTERNS = list(dict.fromkeys(
    REALM_PATTERNS + [
        r'(突破|晋升|踏入|进阶).{0,10}(境界|层次|级别|阶段)',
        r'(成为|变成|化作).{0,10}(强者|高手|大师|宗师)',
        r'(修为|境界).{0,10}(暴涨|飙升|提升|精进)',
        r'(实力|力量).{0,10}(大增|猛增|剧增)',
    ]
))

# 关系突变检测
RELATION_CHANGE_PATTERNS = list(dict.fromkeys(
    RELATION_PATTERNS + [
        r'(忽然|突然).{0,5}(爱上|喜欢上|倾心)',
        r'(变成|成为).{0,5}(敌人|仇人|死敌)',
        r'(反目|决裂|断交|翻脸)',
        r'(背叛|出卖|欺骗).{0,5}(了)?(他|她|他们|她们)',
    ]
))

# 新设定出现检测
NEW_SETTING_PATTERNS = list(dict.fromkeys(
    NEW_FACTION_PATTERNS + NEW_POWER_PATTERNS + [
        r'(宗门|教派|势力).{2,8}?(出现|现身|崛起|登场)',
        r'(从未听过)的(宗门|势力|组织)',
        r'(传说中|失传|上古).{0,10}(功法|秘术|宝物)',
        r'(突然|忽然)出现(了)?(新的|一个|一位)',
    ]
))

# 伏笔兑现检测（提前兑现）
PREMATURE_PAYOFF_PATTERNS = list(dict.fromkeys(
    PREMISE_PATTERNS + [
        r'(终于|总算).{0,5}(恢复|找回|突破)',
        r'(伏笔|悬念).{0,5}(揭开|解开|揭晓)',
        r'(秘密|真相).{0,5}(大白|揭露|曝光)',
        r'(谜团|疑惑).{0,5}(解开|解决|消除)',
    ]
))

# 状态遗忘检测（上章状态未继承）
STATE遗忘_KEYWORDS = [
    '伤势', '伤痕', '疲惫', '虚弱', '中毒', '受伤',
    '昏迷', '沉睡', '封印', '限制', '禁制',
]


def run_hallucination_check(
    text: str,
    chapter_no: int = 1,
    known_characters: Dict[str, Any] = None,
    known_settings: List[str] = None,
    active_threads: List[Dict[str, Any]] = None,
    previous_chapter_state: Dict[str, Any] = None
) -> Dict[str, Any]:
    """
    运行幻觉拦截检测
    
    Args:
        text: 章节文本内容
        chapter_no: 章节号
        known_characters: 已知角色状态字典 {name: {realm, relationship, ...}}
        known_settings: 已知设定列表
        active_threads: 活跃伏笔列表 [{name, expected_payoff_chapter, payoff_keywords}]
        previous_chapter_state: 上一章的状态快照
        
    Returns:
        检测报告字典
    """
    findings = []
    metrics = {}
    
    if known_characters is None:
        known_characters = {}
    if known_settings is None:
        known_settings = []
    if active_threads is None:
        active_threads = []
    if previous_chapter_state is None:
        previous_chapter_state = {}
    
    # 1. 检测境界突变
    realm_changes = []
    for pattern in REALM_CHANGE_PATTERNS:
        matches = re.findall(pattern, text)
        realm_changes.extend(matches)
    
    if realm_changes:
        metrics['realm_changes'] = len(realm_changes)
        # 检查是否与已知状态矛盾
        for change in realm_changes:
            # 简化检查：如果变化过于剧烈，标记为警告
            if any(kw in change for kw in ['暴涨', '飙升', '剧增']):
                findings.append({
                    'level': 'warning',
                    'category': 'hallucination',
                    'subtype': 'realm_change',
                    'message': f'境界变化过于剧烈: "{change}"',
                    'evidence': change,
                    'suggestion': '境界提升应有合理的铺垫和过程，避免一步登天'
                })
    
    # 2. 检测关系突变
    relation_changes = []
    for pattern in RELATION_CHANGE_PATTERNS:
        matches = re.findall(pattern, text)
        relation_changes.extend(matches)
    
    if relation_changes:
        metrics['relation_changes'] = len(relation_changes)
        for change in relation_changes:
            if '突然' in change or '忽然' in change:
                findings.append({
                    'level': 'warning',
                    'category': 'hallucination',
                    'subtype': 'relation_change',
                    'message': f'关系突变缺乏铺垫: "{change}"',
                    'evidence': change,
                    'suggestion': '关系变化需要前文铺垫，避免突兀转折'
                })
    
    # 3. 检测新设定出现
    new_settings = []
    for pattern in NEW_SETTING_PATTERNS:
        matches = re.findall(pattern, text)
        new_settings.extend(matches)
    
    if new_settings:
        metrics['new_settings'] = len(new_settings)
        for setting in new_settings:
            # 检查是否在已知设定中
            is_known = any(s in setting for s in known_settings)
            if not is_known:
                findings.append({
                    'level': 'info',
                    'category': 'hallucination',
                    'subtype': 'new_setting',
                    'message': f'新设定出现未授权: "{setting}"',
                    'evidence': setting,
                    'suggestion': '新设定应在大纲或世界观中预先定义'
                })
    
    # 4. 检测伏笔提前兑现
    premature_payoffs = []
    for thread in active_threads:
        expected_chapter = thread.get('expected_payoff_chapter', 999)
        if chapter_no < expected_chapter - 5:  # 提前5章以上视为提前兑现
            keywords = thread.get('payoff_keywords', [])
            for kw in keywords:
                if kw in text:
                    premature_payoffs.append({
                        'thread': thread.get('name', 'unknown'),
                        'expected': expected_chapter,
                        'actual': chapter_no,
                        'keyword': kw
                    })
    
    if premature_payoffs:
        metrics['premature_payoffs'] = len(premature_payoffs)
        for payoff in premature_payoffs:
            findings.append({
                'level': 'warning',
                'category': 'hallucination',
                'subtype': 'premature_payoff',
                'message': f'伏笔"{payoff["thread"]}"提前兑现 (预期第{payoff["expected"]}章，实际第{payoff["actual"]}章)',
                'evidence': payoff['keyword'],
                'suggestion': '伏笔应按计划在指定章节附近兑现'
            })
    
    # 5. 检测状态遗忘
    if previous_chapter_state:
        missing_states = []
        for keyword in STATE遗忘_KEYWORDS:
            if keyword in previous_chapter_state and keyword not in text:
                # 检查是否在合理范围内被提及
                missing_states.append(keyword)
        
        if missing_states:
            metrics['forgotten_states'] = len(missing_states)
            findings.append({
                'level': 'warning',
                'category': 'hallucination',
                'subtype': 'state_forgotten',
                'message': f'上章状态未继承: {", ".join(missing_states[:3])}',
                'evidence': missing_states[:3],
                'suggestion': '确保角色状态在章节间保持连续性'
            })
    
    # 计算总分
    total_score = 0
    for finding in findings:
        if finding['level'] == 'warning':
            total_score += 20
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
        'guard': 'hallucination',
        'status': status,
        'score': total_score,
        'max_score': 100,
        'findings': findings,
        'metrics': metrics,
        'summary': f'幻觉拦截: {status.upper()} (得分: {total_score}/100)'
    }
