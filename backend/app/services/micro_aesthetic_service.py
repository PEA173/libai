"""
微观文字美学审读矩阵服务 (Micro-Aesthetic Review Service)
对标超越 WinkNovel 6大专项审读引擎 (official_voice_homogeneity / official_repetition / official_structure_pattern)
提供：
1. 角色对白声音同质化检测 (Dialogue Voice Homogeneity & Flatness)
2. 句式同构率检测 (Syntactic Isomorphism & Patterned Syntax)
3. 段首/句首高频复现扫描 (Leading-Word Echo & Repetitive Openers)
4. AI腔消融与去机械化重构建议 (Actionable De-homogenization Suggestions)
"""

import re
import math
import logging
from typing import Dict, Any, List, Tuple, Optional

logger = logging.getLogger(__name__)

# 常见语气词与口癖词汇表
MODAL_PARTICLES = {
    "啊", "呢", "吧", "吗", "么", "呀", "哇", "哈", "呵", "哼", 
    "啧", "呸", "嘻", "嘿", "哦", "哎", "唉", "咯", "嘛", "罢了",
    "可恶", "岂有此理", "本座", "在下", "老夫", "弟子", "属下", "小的"
}

# 常见段首/句首套话连词与AI高频状语
COMMON_OPENERS = [
    "然而", "但是", "只见", "此时", "就在这时", "这一刻", "随着", 
    "伴随着", "不多时", "下一秒", "突然", "忽然", "不得不说", 
    "毫无疑问", "总而言之", "与此同时", "紧接着", "眨眼间", "放眼望去"
]


class MicroAestheticService:
    """微观文字美学审读引擎"""

    @classmethod
    def analyze_dialogue_homogeneity(cls, text: str) -> Dict[str, Any]:
        """
        分析角色对白声音同质化
        提取引号对白及其说话者归属，计算语气偏好、句长离散度、感叹/反问偏好
        """
        if not text or not text.strip():
            return {
                "character_count": 0,
                "active_character_count": 0,
                "dialogue_total": 0,
                # 无对白数据：不评分（None），不拿 0/满分冒充已测（P0-3）
                "homogeneity_score": None,
                "data_status": "insufficient_dialogue",
                "character_profiles": {},
                "pair_comparisons": [],
                "warnings": []
            }

        # 匹配对白模式：说话人 + 引导动词 + 引号内容 或 引号内容 + 提示语
        # 常见对话正则：(人物)(说|道|问|叹|笑|喝|冷笑)?：“(...)”
        dialogue_pattern = re.compile(
            r'(?:([\u4e00-\u9fa5]{2,6})(?:[：:]|\s*(?:冷笑|叹|笑|轻声|低声|沉声|喝|怒|幽幽|淡然|咬牙)?(?:道|说|问|语|叹|喝|答|回))?\s*[：“"]([^”"\n]+)[”"])'
        )

        matches = dialogue_pattern.findall(text)
        
        # 说话人聚合台词
        speaker_quotes: Dict[str, List[str]] = {}
        for speaker, quote in matches:
            speaker = speaker.strip() if speaker else "未知说话人"
            # 过滤非人名的常见引导词误匹配
            if speaker in ["然而", "只见", "此时", "随着", "接着", "忽然", "这时"]:
                continue
            if len(speaker) > 6:
                continue
            if speaker not in speaker_quotes:
                speaker_quotes[speaker] = []
            speaker_quotes[speaker].append(quote)

        # 过滤发言次数小于 2 次的边缘角色，仅保留主要说话人进行横向对比
        active_speakers = {k: v for k, v in speaker_quotes.items() if len(v) >= 2}
        
        profiles: Dict[str, Dict[str, Any]] = {}
        for sp, quotes in active_speakers.items():
            lengths = [len(q) for q in quotes]
            avg_len = sum(lengths) / len(lengths) if lengths else 0
            
            # 语气词统计
            all_text = "".join(quotes)
            particle_counts = {p: all_text.count(p) for p in MODAL_PARTICLES if all_text.count(p) > 0}
            exclamation_count = all_text.count("！") + all_text.count("!")
            question_count = all_text.count("？") + all_text.count("?")
            
            profiles[sp] = {
                "quote_count": len(quotes),
                "avg_sentence_length": round(avg_len, 1),
                "exclamation_ratio": round(exclamation_count / max(1, len(quotes)), 2),
                "question_ratio": round(question_count / max(1, len(quotes)), 2),
                "particle_distribution": particle_counts,
                "sample_quotes": quotes[:3]
            }

        # 计算主要说话人两两之间的口吻相似度
        speakers_list = list(profiles.keys())
        pair_comparisons: List[Dict[str, Any]] = []
        warnings: List[str] = []
        
        if len(speakers_list) >= 2:
            for i in range(len(speakers_list)):
                for j in range(i + 1, len(speakers_list)):
                    s1, s2 = speakers_list[i], speakers_list[j]
                    p1, p2 = profiles[s1], profiles[s2]
                    
                    # 句长差异比 (0~1, 差异越大值越低)
                    len_diff = abs(p1["avg_sentence_length"] - p2["avg_sentence_length"])
                    len_sim = max(0.0, 1.0 - (len_diff / max(15.0, (p1["avg_sentence_length"] + p2["avg_sentence_length"]) / 2)))
                    
                    # 标点偏好差异比
                    punc_sim = 1.0 - min(1.0, abs(p1["exclamation_ratio"] - p2["exclamation_ratio"]) + abs(p1["question_ratio"] - p2["question_ratio"]))
                    
                    # 综合口吻重合度 (0~100)
                    pair_sim = round((len_sim * 0.5 + punc_sim * 0.5) * 100, 1)
                    
                    pair_comparisons.append({
                        "speaker_a": s1,
                        "speaker_b": s2,
                        "similarity_percentage": pair_sim,
                        "is_homogenous": pair_sim >= 82.0
                    })
                    
                    if pair_sim >= 82.0:
                        warnings.append(
                            f"【声音千人一面预警】角色「{s1}」与「{s2}」对白模式高度雷同（相似度 {pair_sim}%），平均句长与语气起伏几乎完全一致，缺乏角色口吻反差。"
                        )
        
        # 整体同质化指数：无可比对白对（说话人<2 或每人台词<2）时不评分，
        # 不得据此判「性格反差明显」或给满分（P0-3：0 位说话人判反差明显）。
        avg_homogeneity = (
            round(sum(c["similarity_percentage"] for c in pair_comparisons) / len(pair_comparisons), 1)
            if pair_comparisons else None
        )

        return {
            "character_count": len(speaker_quotes),
            "active_character_count": len(active_speakers),
            "dialogue_total": len(matches),
            "homogeneity_score": avg_homogeneity,
            "data_status": "ok" if pair_comparisons else "insufficient_dialogue",
            "character_profiles": profiles,
            "pair_comparisons": pair_comparisons,
            "warnings": warnings
        }

    @classmethod
    def analyze_syntactic_isomorphism(cls, text: str) -> Dict[str, Any]:
        """
        分析句式同构率 (Syntactic Isomorphism)
        检测连续段落是否存在结构同模、标点停顿排比、AI流水线模版
        """
        paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
        if len(paragraphs) < 3:
            return {
                "paragraph_count": len(paragraphs),
                "isomorphic_clusters": [],
                "isomorphism_rate": 0.0,
                "warnings": []
            }

        # 提取每段的句法抽象骨架：各分句字数长度分布 + 是否以转折词起承
        skeletons = []
        for idx, para in enumerate(paragraphs):
            # 按中文标点分句：，。！？；
            clauses = [c.strip() for c in re.split(r'[，。！？；]', para) if c.strip()]
            clause_lens = [len(c) for c in clauses]
            has_transition = any(para.startswith(w) or "，然而" in para or "，但是" in para for w in ["然而", "但是", "只见", "随着"])
            skeletons.append({
                "para_index": idx + 1,
                "clause_count": len(clauses),
                "clause_lengths": clause_lens,
                "has_transition": has_transition,
                "text_preview": para[:40] + ("..." if len(para) > 40 else "")
            })

        # 扫描连续 3 段的句法模式相似度
        isomorphic_clusters = []
        warnings = []
        isomorphic_para_count = 0

        for i in range(len(skeletons) - 2):
            w1, w2, w3 = skeletons[i], skeletons[i+1], skeletons[i+2]
            
            # 条件1：三段分句数量完全一致 (例如都是 3 个分句)
            same_clause_count = (w1["clause_count"] == w2["clause_count"] == w3["clause_count"]) and (w1["clause_count"] >= 2)
            
            # 条件2：分句长度方差极小（平均差异 <= 4 字）
            if same_clause_count and len(w1["clause_lengths"]) >= 2:
                lens1, lens2, lens3 = w1["clause_lengths"], w2["clause_lengths"], w3["clause_lengths"]
                diffs = [
                    abs(lens1[k] - lens2[k]) + abs(lens2[k] - lens3[k])
                    for k in range(len(lens1))
                ]
                avg_diff = sum(diffs) / (len(lens1) * 2)
                
                if avg_diff <= 5.0:
                    cluster = {
                        "start_para": i + 1,
                        "end_para": i + 3,
                        "clause_pattern": w1["clause_count"],
                        "avg_length_variance": round(avg_diff, 1),
                        "paragraphs": [
                            {"para": w1["para_index"], "preview": w1["text_preview"]},
                            {"para": w2["para_index"], "preview": w2["text_preview"]},
                            {"para": w3["para_index"], "preview": w3["text_preview"]}
                        ]
                    }
                    isomorphic_clusters.append(cluster)
                    isomorphic_para_count += 3
                    warnings.append(
                        f"【句式同构报警】第 {i+1} 至 {i+3} 段句式结构高度同模（连续 {w1['clause_count']} 分句等长排比，平均句长方差仅 {avg_diff:.1f} 字），呈现机械化AI八股文韵律。"
                    )

        total_paras = max(1, len(paragraphs))
        isomorphism_rate = round(min(100.0, (isomorphic_para_count / total_paras) * 100), 1)

        return {
            "paragraph_count": total_paras,
            "isomorphic_clusters": isomorphic_clusters,
            "isomorphism_rate": isomorphism_rate,
            "warnings": warnings
        }

    @classmethod
    def analyze_leading_word_echo(
        cls, text: str, whitelist_patterns: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        分析段首/句首高频复现 (Leading-Word Echo)
        检测连续段首撞车（如连续3段以'然而'、'只见'开头）与全章套话滥用
        支持用户自定义免检白名单 (whitelist_patterns) 过滤角色名、常用特定描写的正常起笔
        """
        paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
        if not paragraphs:
            return {
                "leading_echo_clusters": [],
                "abnormal_freq_openers": {},
                "warnings": []
            }

        wl = [p.strip() for p in (whitelist_patterns or []) if p.strip()]

        # 提取每段前 2~4 个有效汉字
        para_openers = []
        for idx, para in enumerate(paragraphs):
            clean = re.sub(r'^[“"‘\'（(\[\s]+', '', para)
            opener = clean[:4] if len(clean) >= 4 else clean
            para_openers.append((idx + 1, opener, para[:35]))

        # 1. 扫描连续 2 段及以上段首完全雷同（前 2 字相同）
        consecutive_echoes = []
        warnings = []
        i = 0
        while i < len(para_openers) - 1:
            idx1, op1, prev1 = para_openers[i]
            echo_group = [(idx1, op1, prev1)]
            j = i + 1
            while j < len(para_openers):
                idx2, op2, prev2 = para_openers[j]
                if op1[:2] == op2[:2] and len(op1[:2]) >= 2:
                    echo_group.append((idx2, op2, prev2))
                    j += 1
                else:
                    break
            
            if len(echo_group) >= 2:
                prefix = echo_group[0][1][:2]
                # 若前缀在作者免检白名单中（例如主角姓名或特定文风），直接跳过不误报
                if any(p in prefix or prefix in p for p in wl):
                    i = j
                    continue

                consecutive_echoes.append({
                    "prefix": prefix,
                    "repeat_count": len(echo_group),
                    "paras": [g[0] for g in echo_group],
                    "details": [{"para": g[0], "preview": g[2]} for g in echo_group]
                })
                warnings.append(
                    f"【段首连环撞车】第 {', '.join(str(g[0]) for g in echo_group)} 段连续以「{prefix}...」起笔，造成严重的阅读节奏重复感。"
                )
                i = j
            else:
                i += 1

        # 2. 全章段首套话频次异常统计
        opener_stats: Dict[str, int] = {}
        for _, op, _ in para_openers:
            matched_key = None
            for common in COMMON_OPENERS:
                if op.startswith(common):
                    matched_key = common
                    break
            if not matched_key and len(op) >= 2:
                matched_key = op[:2]
            
            if matched_key:
                opener_stats[matched_key] = opener_stats.get(matched_key, 0) + 1

        # 超过 3 次且占段落数 > 12% 的视为异常高频（过滤白名单）
        abnormal_openers = {}
        for k, v in opener_stats.items():
            if v >= 3 and (v / max(1, len(paragraphs))) >= 0.12:
                if any(p in k or k in p for p in wl):
                    continue
                abnormal_openers[k] = v

        for word, cnt in abnormal_openers.items():
            warnings.append(
                f"【段首词滥用】全篇共有 {cnt} 处段落以「{word}」起笔（占比 {cnt/len(paragraphs):.1%}），建议改用直接动作描写入手或打破句首状语。"
            )

        return {
            "leading_echo_clusters": consecutive_echoes,
            "abnormal_freq_openers": abnormal_openers,
            "warnings": warnings
        }

    @classmethod
    def audit_text(
        cls, text: str, whitelist_patterns: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """
        微观文字美学全方位综合体检（支持免检白名单）
        """
        d_res = cls.analyze_dialogue_homogeneity(text)
        s_res = cls.analyze_syntactic_isomorphism(text)
        e_res = cls.analyze_leading_word_echo(text, whitelist_patterns)

        all_warnings = d_res["warnings"] + s_res["warnings"] + e_res["warnings"]

        wl = [p.strip() for p in (whitelist_patterns or []) if p.strip()]
        if wl:
            all_warnings = [w for w in all_warnings if not any(p in w for p in wl)]

        # 计算综合文字美学健康分 (0~100)
        # 扣分项：
        # - 对白同质化扣分（超标时最高扣 30 分）
        # - 句式同构扣分（最高扣 35 分）
        # - 段首撞车扣分（最高扣 25 分）
        score = 100.0

        if d_res["homogeneity_score"] is not None and d_res["homogeneity_score"] > 80.0:
            score -= (d_res["homogeneity_score"] - 80.0) * 1.5
        
        score -= min(35.0, s_res["isomorphism_rate"] * 0.7)
        score -= min(25.0, len(e_res["leading_echo_clusters"]) * 8.0)
        score -= min(15.0, len(e_res["abnormal_freq_openers"]) * 4.0)

        final_score = max(10.0, round(score, 1))
        # 分数口径（P0-3）：对白维度无数据时该维不评分，综合分只是句式/段首
        # 两维的部分分，封顶 89 不给满分/优秀；正文太短三维都测不准时整体不评分。
        dialogue_unscored = d_res.get("data_status") != "ok"
        score_status = "ok"
        if dialogue_unscored:
            final_score = min(final_score, 89.0)
            score_status = "partial_dialogue_unscored"
        if len((text or "").strip()) < 50 and dialogue_unscored:
            final_score = None
            score_status = "insufficient_data"

        # 生成可操作的去同质化建议
        suggestions = []
        if d_res["warnings"]:
            suggestions.append("为相似角色引入个性化口癖、专属叹词或长短句反差（例如让暴躁角色单句在 8 字以内，智囊角色单句在 25 字以上）。")
        if s_res["warnings"]:
            suggestions.append("打破连续排比，在同模段落之间插入单句成段的动作短句、环境白描或感官特写。")
        if e_res["warnings"]:
            suggestions.append("删除段首多余的连接词（如'然而'、'只见'、'此时'），直接以主语或承接动词开启叙述。")

        return {
            "aesthetic_score": final_score,
            "score_status": score_status,
            "score_note": "句段节奏启发式分（对白同质/句式同构/段首复现），与本地文风体检、AI 审稿分不同维度，不可直接比较，非过签预测",
            "level": (
                "unscored" if final_score is None
                else "excellent" if final_score >= 85 and score_status == "ok"
                else "good" if final_score >= 70 else "warning"
            ),
            "dialogue_analysis": d_res,
            "syntax_analysis": s_res,
            "leading_echo_analysis": e_res,
            "warning_count": len(all_warnings),
            "warnings": all_warnings,
            "whitelisted_patterns": wl,
            "actionable_suggestions": suggestions
        }
