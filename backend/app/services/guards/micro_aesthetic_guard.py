"""
微观文字美学审读 Guard (Micro-Aesthetic Guard)
对标 WinkNovel 专项审读矩阵，集成：
- 对白千人一面（声音同质化）拦截
- 句式同构率（连续3段句式同模排比）报警
- 段首套话连环撞车与高频起笔词扫描
"""

import logging
from typing import Dict, Any, List, Optional
from ..micro_aesthetic_service import MicroAestheticService

logger = logging.getLogger(__name__)


def run_micro_aesthetic_check(
    text: str,
    chapter_no: int = 1,
    known_characters: Optional[Dict[str, Any]] = None,
    **kwargs
) -> Dict[str, Any]:
    """
    运行微观文字美学审读
    """
    if not text or not text.strip():
        return {
            'guard': 'micro_aesthetic',
            'status': 'pass',
            'score': 0,
            'max_score': 100,
            'findings': [],
            'metrics': {},
            'summary': '微观文字美学审读: PASS (内容为空)'
        }

    whitelist_patterns = kwargs.get('whitelist_patterns')
    audit_result = MicroAestheticService.audit_text(text, whitelist_patterns=whitelist_patterns)
    findings: List[Dict[str, Any]] = []

    # 1. 对白声音同质化 Findings
    d_res = audit_result["dialogue_analysis"]
    for pair in d_res["pair_comparisons"]:
        if pair["is_homogenous"]:
            findings.append({
                'level': 'warning',
                'category': 'dialogue_homogeneity',
                'message': f"角色「{pair['speaker_a']}」与「{pair['speaker_b']}」台词风格高度同质化（相似度 {pair['similarity_percentage']}%）",
                'evidence': [
                    f"{pair['speaker_a']} 样本: {d_res['character_profiles'].get(pair['speaker_a'], {}).get('sample_quotes', [])[:1]}",
                    f"{pair['speaker_b']} 样本: {d_res['character_profiles'].get(pair['speaker_b'], {}).get('sample_quotes', [])[:1]}"
                ],
                'suggestion': '建议为角色定制反差口癖、长短句差异或专属叹词，避免所有人物共用同一AI腔调'
            })

    # 2. 句式同构 Findings
    s_res = audit_result["syntax_analysis"]
    for cl in s_res["isomorphic_clusters"]:
        findings.append({
            'level': 'warning',
            'category': 'syntactic_isomorphism',
            'message': f"第 {cl['start_para']} 至 {cl['end_para']} 段句式结构严重同模（连续 {cl['clause_pattern']} 分句等长排比）",
            'evidence': [p["preview"] for p in cl["paragraphs"]],
            'suggestion': '建议在同模段落之间插入单句动作描写、环境白描或打破分句长度'
        })

    # 3. 段首撞车 Findings
    e_res = audit_result["leading_echo_analysis"]
    for group in e_res["leading_echo_clusters"]:
        findings.append({
            'level': 'warning',
            'category': 'leading_word_echo',
            'message': f"第 {', '.join(str(g['para']) for g in group['details'])} 段连续以「{group['prefix']}」开头起笔",
            'evidence': [g["preview"] for g in group["details"]],
            'suggestion': '建议直接删除段首虚词连接词，改用动词或环境视觉起笔'
        })

    for word, cnt in e_res["abnormal_freq_openers"].items():
        findings.append({
            'level': 'info',
            'category': 'leading_word_overuse',
            'message': f"全篇共有 {cnt} 处段落以「{word}」起笔",
            'evidence': [f"前缀「{word}」频次: {cnt}"],
            'suggestion': '建议减少AI高频转折词起首，增强动作推进紧凑感'
        })

    # 综合状态与扣分计算
    warning_count = sum(1 for f in findings if f['level'] == 'warning')
    info_count = sum(1 for f in findings if f['level'] == 'info')
    
    # 违规惩罚得分 (0=完美, 越高违规越严重)
    penalty_score = min(100, warning_count * 20 + info_count * 5)
    
    if penalty_score == 0:
        status = 'pass'
    elif penalty_score <= 25:
        status = 'pass'
    elif penalty_score <= 60:
        status = 'warning'
    else:
        status = 'fail'

    return {
        'guard': 'micro_aesthetic',
        'status': status,
        'score': penalty_score,
        'aesthetic_score': audit_result["aesthetic_score"],
        'max_score': 100,
        'findings': findings,
        'metrics': {
            'dialogue_homogeneity_score': d_res["homogeneity_score"],
            'syntax_isomorphism_rate': s_res["isomorphism_rate"],
            'consecutive_echo_count': len(e_res["leading_echo_clusters"]),
            'abnormal_opener_count': len(e_res["abnormal_freq_openers"]),
            'aesthetic_score': audit_result["aesthetic_score"]
        },
        'actionable_suggestions': audit_result["actionable_suggestions"],
        'summary': f"微观文字美学审读: {status.upper()} (美学健康分: {audit_result['aesthetic_score'] if audit_result['aesthetic_score'] is not None else '数据不足不评分'}, 发现 {len(findings)} 项优化点)"
    }
