"""
叙事工程学引擎（Narrative Engineering Engine）
基于 Ponytail YAGNI 哲学 + Matt Pocock 工程规范

核心功能：
1. YAGNI 叙事减负门禁（设定剪枝、角色复用、叙事精简）
2. 剧情重构 RFC 引擎（术语契约、因果传导、自愈修复）
"""

import json
import logging
from typing import List, Dict, Optional
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class YagniCheckResult:
    """YAGNI 检查结果"""
    is_redundant: bool
    redundancy_score: float  # 0-1, 越高越冗余
    reason: str
    suggestions: List[str] = field(default_factory=list)


@dataclass
class NarrativeTerm:
    """叙事术语"""
    term_name: str
    category: str  # character/item/location/realm/technique/other
    definition: str
    rules: Dict = field(default_factory=dict)


@dataclass
class RefactorPlan:
    """剧情重构计划"""
    target_chapter_no: int
    original_event: str
    new_event: str
    affected_chapters: List[int]
    conflicts: List[Dict]
    repair_steps: List[Dict]
    confidence_score: float


class NarrativeEngine:
    """
    叙事工程学引擎
    
    核心理念：
    - Ponytail: 最好的剧情是你不需要写出来的剧情（YAGNI）
    - Matt Pocock: 大长篇必须有严密的叙事契约约束（DDD）
    """
    
    def __init__(self, db):
        self.db = db
    
    # ==================== YAGNI 叙事减负门禁 ====================
    
    async def check_worldbuilding_yagni(
        self, novel_id: int, setting_name: str, setting_category: str
    ) -> YagniCheckResult:
        """
        YAGNI 设定剪枝检查
        
        当作者录入新设定时，检查是否与现有设定重复或在近期剧情中不需要
        """
        try:
            # 1. 检查语义重合度
            similar_settings = await self._find_similar_settings(
                novel_id, setting_name, setting_category
            )
            
            if similar_settings:
                max_similarity = max(s['similarity'] for s in similar_settings)
                if max_similarity > 0.7:
                    return YagniCheckResult(
                        is_redundant=True,
                        redundancy_score=max_similarity,
                        reason=f"检测到与现有设定「{similar_settings[0]['name']}」语义重合度 {max_similarity:.0%}",
                        suggestions=[
                            f"建议复用已有设定「{similar_settings[0]['name']}」",
                            "避免增加读者的记忆负担",
                            "如确需独立设定，请修改定义以明确差异"
                        ]
                    )
            
            # 2. 检查时空窗口期（检查近期章节是否需要此设定）
            recent_chapters = await self._get_recent_chapters(novel_id, window=50)
            relevance = await self._check_setting_relevance(
                setting_name, setting_category, recent_chapters
            )
            
            if relevance < 0.3:
                return YagniCheckResult(
                    is_redundant=True,
                    redundancy_score=1 - relevance,
                    reason=f"此设定在未来 50 章内无涉及情节，属于远期冗余",
                    suggestions=[
                        "建议归入「灵感沙盒」暂不载入真相文件",
                        "避免占用 AI 写作窗口的上下文 Token",
                        "待剧情推进到相关章节时再正式启用"
                    ]
                )
            
            return YagniCheckResult(
                is_redundant=False,
                redundancy_score=0,
                reason="设定与现有内容无冲突，且近期剧情需要"
            )
            
        except Exception as e:
            logger.error(f"YAGNI 设定检查失败: {e}")
            return YagniCheckResult(
                is_redundant=False, redundancy_score=0,
                reason="检查失败，建议手动审核"
            )
    
    async def find_character_reuse_opportunity(
        self, novel_id: int, new_character_role: str, personality: str
    ) -> Dict:
        """
        YAGNI 角色复用检索
        
        检查是否有闲置角色可以替代新角色的创建
        """
        try:
            # 获取所有角色
            async with self.db.execute(
                "SELECT id, name, alias, description, personality FROM characters WHERE novel_id=?",
                (novel_id,)
            ) as cursor:
                characters = await cursor.fetchall()
            
            candidates = []
            for char in characters:
                char_id, name, alias, desc, char_personality = char
                
                # 计算角色重合度
                similarity = self._calculate_role_similarity(
                    new_character_role, personality,
                    desc or '', char_personality or ''
                )
                
                if similarity > 0.6:
                    # 检查该角色最近是否活跃
                    last_active = await self._get_character_last_active(novel_id, char_id)
                    candidates.append({
                        'character_id': char_id,
                        'name': name,
                        'alias': alias or '',
                        'similarity': similarity,
                        'last_active_chapter': last_active,
                        'suggestion': f"建议让「{name}」重返舞台，替代新角色创建"
                    })
            
            # 按相似度排序
            candidates.sort(key=lambda x: x['similarity'], reverse=True)
            
            if candidates:
                return {
                    'has_opportunity': True,
                    'best_candidate': candidates[0],
                    'all_candidates': candidates[:5]
                }
            
            return {'has_opportunity': False, 'message': '未发现可复用的闲置角色'}
            
        except Exception as e:
            logger.error(f"角色复用检索失败: {e}")
            return {'has_opportunity': False, 'message': '检索失败'}
    
    async def prune_narrative_bloat(
        self, novel_id: int, chapter_no: int, content: str
    ) -> Dict:
        """
        YAGNI 极简叙事剪枝
        
        检测并裁剪冗长的过渡段落、华丽但空洞的描写
        """
        try:
            original_length = len(content)
            
            # 识别注水模式
            bloat_patterns = [
                (r'【环境描写冗余】', '过度华丽的环境描写，可精简为 1-2 句'),
                (r'【内心独白过长】', '内心独白超过 200 字，建议提取核心冲突'),
                (r'【过渡段落注水】', '章节间过渡段落无实质剧情推进'),
            ]
            
            # 分析内容结构
            paragraphs = content.split('\n')
            pruned_paragraphs = []
            pruned_count = 0
            reasons = []
            
            for para in paragraphs:
                is_bloat, reason = self._analyze_paragraph_bloat(para)
                if is_bloat and len(para) > 100:
                    # 尝试精简
                    pruned = self._compress_paragraph(para)
                    if len(pruned) < len(para) * 0.6:  # 精简超过 40%
                        pruned_paragraphs.append(pruned)
                        pruned_count += 1
                        reasons.append(reason)
                        continue
                pruned_paragraphs.append(para)
            
            pruned_content = '\n'.join(pruned_paragraphs)
            pruned_length = len(pruned_content)
            
            return {
                'has_bloat': pruned_count > 0,
                'original_length': original_length,
                'pruned_length': pruned_length,
                'saved_chars': original_length - pruned_length,
                'pruned_paragraphs': pruned_count,
                'reasons': reasons,
                'pruned_content': pruned_content if pruned_count > 0 else None
            }
            
        except Exception as e:
            logger.error(f"叙事剪枝失败: {e}")
            return {'has_bloat': False, 'error': str(e)}
    
    # ==================== 剧情重构 RFC 引擎 ====================
    
    async def register_narrative_term(
        self, novel_id: int, term: NarrativeTerm
    ) -> bool:
        """注册叙事术语到契约表"""
        try:
            await self.db.execute("""
                INSERT OR REPLACE INTO narrative_terms 
                (novel_id, term_name, category, definition, rules_json, updated_at)
                VALUES (?, ?, ?, ?, ?, datetime('now'))
            """, (novel_id, term.term_name, term.category, term.definition, 
                  json.dumps(term.rules, ensure_ascii=False)))
            await self.db.commit()
            return True
        except Exception as e:
            logger.error(f"注册叙事术语失败: {e}")
            return False
    
    async def check_narrative_contradiction(
        self, novel_id: int, text: str, chapter_no: int
    ) -> List[Dict]:
        """
        检查文本中的叙事矛盾（基于术语契约）
        
        例如：角色在第 10 章是筑基期，但在第 50 章使用了元婴期才能使用的法宝
        """
        contradictions = []
        
        try:
            # 获取所有术语契约
            async with self.db.execute(
                "SELECT term_name, category, definition, rules_json FROM narrative_terms WHERE novel_id=?",
                (novel_id,)
            ) as cursor:
                terms = await cursor.fetchall()
            
            for term_name, category, definition, rules_json in terms:
                rules = json.loads(rules_json) if rules_json else {}
                
                # 检查术语是否在文本中被使用
                if term_name in text:
                    # 检查使用条件是否满足
                    if 'min_level' in rules:
                        # 需要检查角色当前境界
                        char_level = await self._get_character_level_at_chapter(
                            novel_id, rules.get('owner', ''), chapter_no
                        )
                        if char_level and self._level_below(char_level, rules['min_level']):
                            contradictions.append({
                                'term': term_name,
                                'type': 'level_mismatch',
                                'message': f"「{term_name}」需要 {rules['min_level']} 才能使用",
                                'current_level': char_level,
                                'required_level': rules['min_level'],
                                'severity': 'high'
                            })
            
            return contradictions
            
        except Exception as e:
            logger.error(f"叙事矛盾检查失败: {e}")
            return []
    
    async def generate_refactor_plan(
        self, novel_id: int, target_chapter_no: int,
        original_event: str, new_event: str
    ) -> RefactorPlan:
        """
        生成剧情重构计划（RFC 报告）
        
        基于因果链追踪，分析修改历史章节的影响范围
        """
        try:
            # 1. 查找依赖目标章节事件的所有后续节点
            affected_chapters = await self._find_dependent_chapters(
                novel_id, target_chapter_no, original_event
            )
            
            # 2. 识别叙事冲突
            conflicts = []
            for ch_no in affected_chapters:
                ch_conflicts = await self._check_chapter_conflicts(
                    novel_id, ch_no, original_event, new_event
                )
                conflicts.extend(ch_conflicts)
            
            # 3. 生成修复步骤
            repair_steps = self._generate_repair_steps(
                target_chapter_no, original_event, new_event,
                affected_chapters, conflicts
            )
            
            # 4. 计算置信度
            confidence = self._calculate_refactor_confidence(
                len(affected_chapters), len(conflicts), len(repair_steps)
            )
            
            return RefactorPlan(
                target_chapter_no=target_chapter_no,
                original_event=original_event,
                new_event=new_event,
                affected_chapters=affected_chapters,
                conflicts=conflicts,
                repair_steps=repair_steps,
                confidence_score=confidence
            )
            
        except Exception as e:
            logger.error(f"生成重构计划失败: {e}")
            return RefactorPlan(
                target_chapter_no=target_chapter_no,
                original_event=original_event,
                new_event=new_event,
                affected_chapters=[],
                conflicts=[{'message': f'生成失败: {str(e)}'}],
                repair_steps=[],
                confidence_score=0
            )
    
    # ==================== 内部辅助方法 ====================
    
    async def _find_similar_settings(self, novel_id: int, name: str, category: str) -> List[Dict]:
        """查找相似的已有设定"""
        similar = []
        async with self.db.execute(
            "SELECT id, term_name, category, definition FROM narrative_terms WHERE novel_id=? AND category=?",
            (novel_id, category)
        ) as cursor:
            terms = await cursor.fetchall()
        
        for term_id, term_name, term_cat, definition in terms:
            similarity = self._text_similarity(name + (definition or ''), term_name + (definition or ''))
            if similarity > 0.5:
                similar.append({'id': term_id, 'name': term_name, 'similarity': similarity})
        
        return sorted(similar, key=lambda x: x['similarity'], reverse=True)
    
    async def _get_recent_chapters(self, novel_id: int, window: int = 50) -> List[Dict]:
        """获取最近的章节"""
        async with self.db.execute(
            "SELECT chapter_number, title FROM chapters WHERE novel_id=? ORDER BY chapter_number DESC LIMIT ?",
            (novel_id, window)
        ) as cursor:
            rows = await cursor.fetchall()
        return [{'chapter_no': r[0], 'title': r[1]} for r in rows]
    
    async def _check_setting_relevance(self, name: str, category: str, chapters: List[Dict]) -> float:
        """检查设定与近期章节的相关性（简化版，实际应使用 LLM）"""
        # 简化实现：检查关键词匹配
        keywords = set(name.lower().split())
        relevance = 0.0
        for ch in chapters[:10]:  # 只检查最近 10 章
            title_lower = (ch.get('title', '') or '').lower()
            if any(kw in title_lower for kw in keywords):
                relevance += 0.1
        return min(relevance, 1.0)
    
    def _calculate_role_similarity(self, role1: str, desc1: str, role2: str, desc2: str) -> float:
        """计算角色功能相似度"""
        # 简化实现：基于关键词匹配
        keywords1 = set((role1 + ' ' + desc1).lower().split())
        keywords2 = set((role2 + ' ' + desc2).lower().split())
        if not keywords1 or not keywords2:
            return 0.0
        intersection = keywords1 & keywords2
        union = keywords1 | keywords2
        return len(intersection) / len(union) if union else 0.0
    
    async def _get_character_last_active(self, novel_id: int, character_id: int) -> Optional[int]:
        """获取角色最后活跃的章节"""
        # 简化实现
        return None
    
    def _analyze_paragraph_bloat(self, paragraph: str) -> tuple:
        """分析段落是否注水"""
        if len(paragraph) > 200:
            # 检查是否包含过多形容词
            adj_count = paragraph.count('的') + paragraph.count('地')
            if adj_count > len(paragraph) // 20:
                return True, '形容词堆砌，建议精简'
            # 检查是否缺少动词
            verb_count = len([c for c in paragraph if c in '行走跑跳冲攻击'])
            if verb_count < len(paragraph) // 50:
                return True, '动作感不足，建议增加动词'
        return False, ''
    
    def _compress_paragraph(self, paragraph: str) -> str:
        """精简段落"""
        # 简化实现：移除冗余的"的"和空格
        import re
        compressed = re.sub(r'的的+', '的', paragraph)
        compressed = re.sub(r'\s+', ' ', compressed)
        return compressed.strip()
    
    def _text_similarity(self, text1: str, text2: str) -> float:
        """计算文本相似度（简化版）"""
        words1 = set(text1.lower().split())
        words2 = set(text2.lower().split())
        if not words1 or not words2:
            return 0.0
        intersection = words1 & words2
        union = words1 | words2
        return len(intersection) / len(union) if union else 0.0
    
    async def _find_dependent_chapters(self, novel_id: int, chapter_no: int, event: str) -> List[int]:
        """查找依赖指定事件的后续章节"""
        # 从 chapter_graphs 表查询
        try:
            async with self.db.execute(
                """SELECT chapter_no FROM chapter_graphs 
                   WHERE novel_id=? AND chapter_no > ? 
                   AND (entities_json LIKE ? OR relationships_json LIKE ?)
                   ORDER BY chapter_no""",
                (novel_id, chapter_no, f'%{event}%', f'%{event}%')
            ) as cursor:
                rows = await cursor.fetchall()
            return [r[0] for r in rows]
        except:
            return []
    
    async def _check_chapter_conflicts(
        self, novel_id: int, chapter_no: int, 
        old_event: str, new_event: str
    ) -> List[Dict]:
        """检查章节中的叙事冲突"""
        conflicts = []
        try:
            async with self.db.execute(
                "SELECT content FROM chapters WHERE novel_id=? AND chapter_number=?",
                (novel_id, chapter_no)
            ) as cursor:
                row = await cursor.fetchone()
            
            if row and row[0]:
                content = row[0]
                if old_event in content:
                    conflicts.append({
                        'chapter_no': chapter_no,
                        'type': 'event_reference',
                        'message': f'第 {chapter_no} 章仍引用旧事件「{old_event}」',
                        'severity': 'high'
                    })
        except Exception as exc:
            logger.debug("[narrative_engine] Suppressed: %s", exc)
        return conflicts
    
    def _generate_repair_steps(
        self, target_chapter: int, old_event: str, new_event: str,
        affected: List[int], conflicts: List[Dict]
    ) -> List[Dict]:
        """生成修复步骤"""
        steps = []
        
        # 步骤 1：修改目标章节
        steps.append({
            'step': 1,
            'action': 'modify_chapter',
            'chapter_no': target_chapter,
            'description': f'将「{old_event}」修改为「{new_event}」',
            'priority': 'critical'
        })
        
        # 步骤 2：修复受影响章节
        for i, ch_no in enumerate(affected[:10]):  # 限制最多 10 个
            ch_conflicts = [c for c in conflicts if c.get('chapter_no') == ch_no]
            if ch_conflicts:
                steps.append({
                    'step': i + 2,
                    'action': 'repair_chapter',
                    'chapter_no': ch_no,
                    'description': f'修复第 {ch_no} 章中的 {len(ch_conflicts)} 处冲突',
                    'conflicts': ch_conflicts,
                    'priority': 'high'
                })
        
        return steps
    
    def _calculate_refactor_confidence(
        self, affected_count: int, conflict_count: int, steps_count: int
    ) -> float:
        """计算重构置信度"""
        if affected_count == 0:
            return 1.0
        
        # 影响范围越小、冲突越少、步骤越少，置信度越高
        base = 1.0
        base -= affected_count * 0.05  # 每个受影响章节 -5%
        base -= conflict_count * 0.1    # 每个冲突 -10%
        return max(0.1, min(1.0, base))
    
    async def _get_character_level_at_chapter(
        self, novel_id: int, character_name: str, chapter_no: int
    ) -> Optional[str]:
        """获取角色在指定章节的境界（简化版）"""
        # 实际实现需要查询角色状态历史
        return None
    
    def _level_below(self, current: str, required: str) -> bool:
        """检查境界是否低于要求"""
        levels = ['炼气', '筑基', '金丹', '元婴', '化神', '渡劫', '大乘', '仙']
        try:
            current_idx = levels.index(current)
            required_idx = levels.index(required)
            return current_idx < required_idx
        except ValueError:
            return False


# 全局单例
narrative_engine = None


def get_narrative_engine(db=None):
    """获取叙事引擎实例"""
    global narrative_engine
    if narrative_engine is None and db is not None:
        narrative_engine = NarrativeEngine(db)
    return narrative_engine
