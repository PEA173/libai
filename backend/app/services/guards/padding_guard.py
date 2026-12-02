"""
水文检测 Guard - 共享 ProseForge 统一模式库
检测AI生成文本中的水文、凑字、重复解释等问题
"""

import re
from typing import Dict, List, Any


# ========== 水文检测模式（与 ProseForge 模式对齐） ==========

# 重复解释模式
REPETITION_EXPLAIN_PATTERNS = [
    r'(也就是说|简单来说|换句话说|换言之|说白了|意味着)',
    r'(也就是说|简单来说|换句话说).{0,30}(也就是说|简单来说|换句话说)',
]

# 设定关键词（高频出现）
SETTING_KEYWORDS = [
    '灵气', '灵根', '灵矿', '修炼', '境界', '功法', '丹药', '法宝', '阵法', '符文',
    '灵石', '宗门', '弟子', '长老', '掌门', '天才', '废物', '规则', '定律', '原理',
]

# 空转心理活动
EMPTY_THOUGHT_PATTERNS = [
    r'他(知道|明白|意识到|理解|懂得|觉得|感觉|想到)',
    r'她(知道|明白|意识到|理解|懂得|觉得|感觉|想到)',
    r'他(心中|心里|内心)(明白|清楚|知道|觉得)',
    r'她(心中|心里|内心)(明白|清楚|知道|觉得)',
]

# 对话回声模式（双方关键词重叠）
DIALOGUE_ECHO_MIN_LENGTH = 15

# 无推进段落标记
NO_PROGRESS_MARKERS = [
    r'他(站|坐|躺|走|站)在(那里|这里|原地)',
    r'她(站|坐|躺|走|站)在(那里|这里|原地)',
    r'他(看着|望着|盯着)',
    r'她(看着|望着|盯着)',
]

# 尾部灌水模式
TAIL_PADDING_PATTERNS = [
    r'(总之|综上所述|总的来说|总而言之)',
    r'(不管怎样|无论如何|无论如何)',
    r'(或许|也许|可能).{0,10}(是吧|罢)',
]


def run_padding_check(text: str, chapter_no: int = 1) -> Dict[str, Any]:
    """
    运行水文检测
    
    Args:
        text: 章节文本内容
        chapter_no: 章节号
        
    Returns:
        检测报告字典
    """
    findings = []
    metrics = {}
    total_score = 0
    
    # 1. 检测重复解释
    repetition_count = 0
    for pattern in REPETITION_EXPLAIN_PATTERNS:
        matches = re.findall(pattern, text)
        repetition_count += len(matches)
    
    if repetition_count > 2:
        score = min(repetition_count * 5, 25)
        total_score += score
        metrics['repetition_explain'] = repetition_count
        findings.append({
            'level': 'warning',
            'category': 'padding',
            'subtype': 'repetition',
            'message': f'重复解释过多: {repetition_count}处',
            'evidence': re.findall(r'(?:也就是说|简单来说|换句话说).{0,20}', text)[:3],
            'suggestion': '减少"也就是说"、"简单来说"等解释性表述，用情节推进替代'
        })
    
    # 2. 检测设定关键词高频出现
    keyword_counts = {}
    for kw in SETTING_KEYWORDS:
        count = len(re.findall(kw, text))
        if count > 8:
            keyword_counts[kw] = count
    
    if keyword_counts:
        # 检查是否伴随解释性信号
        explain_signals = re.findall(r'(也就是说|简单来说|换句话说)', text)
        if len(explain_signals) > 2:
            score = min(len(keyword_counts) * 5, 20)
            total_score += score
            metrics['setting_keyword_repetition'] = keyword_counts
            top_keywords = sorted(keyword_counts.items(), key=lambda x: x[1], reverse=True)[:3]
            findings.append({
                'level': 'warning',
                'category': 'padding',
                'subtype': 'keyword_repetition',
                'message': f'设定关键词重复解释: {", ".join([f"{k}({v}次)" for k, v in top_keywords])}',
                'evidence': [f'{k}: {v}次' for k, v in top_keywords],
                'suggestion': '设定信息应在首次出现时充分解释，后续直接使用'
            })
    
    # 3. 检测空转心理活动
    empty_thought_count = 0
    for pattern in EMPTY_THOUGHT_PATTERNS:
        matches = re.findall(pattern, text)
        empty_thought_count += len(matches)
    
    if empty_thought_count > 3:
        score = min(empty_thought_count * 3, 20)
        total_score += score
        metrics['empty_thought'] = empty_thought_count
        findings.append({
            'level': 'warning',
            'category': 'padding',
            'subtype': 'empty_thought',
            'message': f'空转心理活动过多: {empty_thought_count}处',
            'evidence': re.findall(r'他(知道|明白|意识到).{0,10}', text)[:3],
            'suggestion': '用具体行动或对话替代心理描写，避免"他知道..."、"她明白..."的套话'
        })
    
    # 4. 检测对话回声（双方关键词重叠）
    dialogues = re.findall(r'[""「]([^""」]{5,200})[""」]', text)
    if len(dialogues) >= 2:
        echo_count = 0
        for i in range(len(dialogues) - 1):
            words1 = set(re.findall(r'[\u4e00-\u9fa5]{2,4}', dialogues[i]))
            words2 = set(re.findall(r'[\u4e00-\u9fa5]{2,4}', dialogues[i+1]))
            overlap = words1 & words2
            if len(overlap) > 5:
                echo_count += 1
        
        if echo_count > 2:
            score = min(echo_count * 4, 15)
            total_score += score
            metrics['dialogue_echo'] = echo_count
            findings.append({
                'level': 'warning',
                'category': 'padding',
                'subtype': 'dialogue_echo',
                'message': f'对话回声过多: {echo_count}处',
                'evidence': [f'对话{i+1}-{i+2}关键词重叠' for i in range(min(echo_count, 3))],
                'suggestion': '对话应有信息增量，避免重复对方的关键词'
            })
    
    # 5. 检测无推进段落
    paragraphs = text.split('\n')
    no_progress_count = 0
    for para in paragraphs:
        if len(para.strip()) < 20:
            continue
        # 检查是否有动作/对话/感知/转折/变化标记
        has_progress = bool(re.search(r'(说|问|答|喊|叫|走|跑|打|砍|劈|踢|推|拉|拿|放|看|听|闻|摸)', para))
        has_dialogue = bool(re.search(r'[""「]', para))
        has_transition = bool(re.search(r'(但是|然而|不过|却|忽然|突然|于是)', para))
        
        if not has_progress and not has_dialogue and not has_transition and len(para) > 50:
            no_progress_count += 1
    
    if no_progress_count > 5:
        score = min((no_progress_count - 5) * 2, 25)
        total_score += score
        metrics['no_progress_paragraphs'] = no_progress_count
        findings.append({
            'level': 'warning',
            'category': 'padding',
            'subtype': 'no_progress',
            'message': f'无推进段落过多: {no_progress_count}段',
            'evidence': [f'第{i+1}段无动作/对话/转折' for i in range(min(no_progress_count, 3))],
            'suggestion': '每个段落应推进情节或揭示信息，删除纯描写无推进的段落'
        })
    
    # 6. 检测尾部灌水
    tail_matches = []
    for pattern in TAIL_PADDING_PATTERNS:
        matches = re.findall(pattern, text[-500:])  # 只检查最后500字
        tail_matches.extend(matches)
    
    if len(tail_matches) > 2:
        score = 15
        total_score += score
        metrics['tail_padding'] = len(tail_matches)
        findings.append({
            'level': 'warning',
            'category': 'padding',
            'subtype': 'tail_padding',
            'message': f'尾部灌水: {len(tail_matches)}处总结性表述',
            'evidence': tail_matches[:3],
            'suggestion': '章节结尾应以悬念或钩子收尾，避免"总之"、"综上所述"等总结'
        })
    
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
        'guard': 'padding',
        'status': status,
        'score': total_score,
        'max_score': 100,
        'findings': findings,
        'metrics': metrics,
        'summary': f'水文检测: {status.upper()} (得分: {total_score}/100)'
    }
