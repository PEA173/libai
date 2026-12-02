# backend/app/services/swarm_co_draft.py
# V14.0 核心：多智能体群落协作共创（Co-Drafting Swarm）引擎

import logging
import uuid
from app.core.database import get_standalone_db
from app.core.llm_helper import call_llm

logger = logging.getLogger("app")


class SwarmCoDraftEngine:
    """
    V14.0 核心：多智能体群落协作共创（Co-Drafting Swarm）引擎

    将大模型算力解耦为"协同共创流水线"：
    1. PlotAgent 规划骨架（剧情策划）
    2. CharacterAgent 注入动机与声纹约束（人设管理）
    3. ProseAgent 执笔撰写初稿（文笔生成）
    4. ChiefEditor 审阅、质检与去痕（主编定稿）
    5. 沙盒落盘：最终定稿写入 pf_workspace_slots 的 -1 号预览槽位
    """

    @staticmethod
    async def execute_co_draft(novel_id: int, chapter_no: int, instruction: str) -> dict:
        """
        协调 Plot, Character, Prose, ChiefEditor 串行设计与交叉修正，
        最终生成草稿写入 -1 预览沙盒。

        Args:
            novel_id: 小说 ID
            chapter_no: 章节序号
            instruction: 写作意图/指令（如"写一个男主角在雨夜遭遇追杀的场景"）

        Returns:
            dict: 包含 success, draft_text, plot_plan, character_plan
        """
        db = await get_standalone_db("app")

        try:
            # 1. 获取小说背景作为公共上下文
            cursor = await db.execute(
                "SELECT title FROM novels WHERE id = ?",
                (novel_id,)
            )
            novel_info = await cursor.fetchone()
            await cursor.close()

            if not novel_info:
                return {"success": False, "error": "小说不存在"}

            novel_title = novel_info["title"] if "title" in novel_info.keys() else "未命名"

            # T3 全链人物化（GPT 7.3 解锁）：公共上下文一次预取，四个 Agent 复用；
            # 每项独立 try-except 降级为空——上下文缺失绝不阻断共创流程
            beliefs_block = ""
            try:
                from app.services.methodology.context_provider import build_character_beliefs_block
                beliefs_block = await build_character_beliefs_block(
                    str(novel_id), hint_text=instruction or "")
            except Exception as e:
                logger.warning(f"[CoDraft] 角色信条预取失败（降级）: {e}")

            outline_text = ""
            try:
                ocur = await db.execute(
                    "SELECT content FROM outlines WHERE novel_id = ? "
                    "AND (deleted_at IS NULL OR deleted_at = '') "
                    "ORDER BY sort_order, created_at LIMIT 1",
                    (str(novel_id),),
                )
                orow = await ocur.fetchone()
                if orow and orow[0]:
                    outline_text = str(orow[0])[:800]
            except Exception as e:
                logger.debug(f"[CoDraft] 大纲读取跳过: {e}")

            # 2. 步骤一：Plot Agent 规划骨架（剧情策划）
            plot_prompt = f"""
当前小说: 《{novel_title}》
写作指令: {instruction}
你作为【剧情策划 Agent】，请根据黄金三章张力曲线，设计本次协作章节的：
1. 剧情转折骨架
2. 张力最高峰位置
3. 节奏强弱点分布
4. 核心冲突节点
请以简洁的要点形式输出，不要写正文。
"""
            # T3：剧情规划对齐已有大纲与角色认知（转折不得凭空造）
            if outline_text:
                plot_prompt += f"\n# 当前大纲（剧情规划不得与之冲突）\n{outline_text}\n"
            if beliefs_block:
                plot_prompt += f"\n{beliefs_block}\n（设计转折时以此为准，禁止凭空编造角色立场）\n"
            plot_plan = await call_llm(
                [{"role": "user", "content": plot_prompt}],
                model="meituan-longcat"
            )

            # 3. 步骤二：Character Agent 注入动机与声纹约束（人设管理）
            char_prompt = f"""
针对以下剧情规划：
{plot_plan}

你作为【人设管理 Agent】，请根据小说中相关主角的性格特征，注入：
1. 此时此刻角色的生理压力状态
2. 情感起伏曲线
3. 对话口吻约束（声纹包特征）
4. 行为动机分析
请以简洁的要点形式输出，不要写正文。
"""
            # P6-D 实践论接入：注入角色当前信条（认知轨迹落库数据），
            # 修复 CharacterAgent 无人物数据凭空编人格的幻觉；预取失败降级为空。
            # GPT 7.6①：instruction 作为出场提示参与 Top6 智能排序（0 token）
            if beliefs_block:
                char_prompt += "\n" + beliefs_block
            char_plan = await call_llm(
                [{"role": "user", "content": char_prompt}],
                model="meituan-longcat"
            )

            # 4. 步骤三：Prose Agent 执笔撰写初稿（文笔生成）
            prose_prompt = f"""
结合以下剧情与人设规划，撰写章节正文初稿：

【剧情策划】:
{plot_plan}

【人设/声纹约束】:
{char_plan}

要求：
1. 感官细节（Sensory Details）丰富，画面表现力强
2. 符合网络文学精品阅读水准
3. 直接输出正文，不要加任何说明性前缀
"""
            # T3：执笔正文的人物言行须符合认知轨迹（与主入口 /ai/write/stream 同语义）
            if beliefs_block:
                prose_prompt += f"\n{beliefs_block}\n"
            prose_draft = await call_llm(
                [{"role": "user", "content": prose_prompt}],
                model="meituan-longcat"
            )

            # 5. 步骤四：ChiefEditor 审阅、质检与去痕（主编定稿）
            editor_prompt = f"""
作为【主编 Agent】，请对以下章节初稿进行润色与质量优化：

{prose_draft}

优化要求：
1. 消除机械式的 AI 写作痕迹（如"值得注意的是"、"不禁让人"等套话）
2. 词汇级润色，提升文学质感
3. 保持原有剧情走向不变
4. 直接输出润色后的正文，不要加任何说明
"""
            # T3：主编按角色当前信条质检人物言行一致性（突变式觉醒一律修正）
            if beliefs_block:
                editor_prompt += f"\n{beliefs_block}\n（额外质检：人物言行是否偏离其当前信条；若出现无事件支撑的突变式觉醒/顿悟，请修正为符合信条的言行）\n"
            final_text = await call_llm(
                [{"role": "user", "content": editor_prompt}],
                model="meituan-longcat"
            )

            # 6. 物理落盘：写入 -1 号预览沙盒槽位（与 docstring 约定一致，
            #    前端经 /revision/apply-preview 定位 slot_id='-1'）
            slot_id = '-1'
            await db.execute(
                """INSERT OR REPLACE INTO pf_workspace_slots
                   (slot_id, novel_id, slug, title, content, status)
                   VALUES (?, ?, ?, ?, ?, 'preview')""",
                (slot_id, novel_id, f"co-draft-ch{chapter_no}", f"第 {chapter_no} 章 协作定稿草案", final_text)
            )
            await db.commit()

            logger.info(f"V14.0 协作共创完成: novel_id={novel_id}, chapter_no={chapter_no}, slot_id={slot_id}")

            return {
                "success": True,
                "draft_text": final_text,
                "slot_id": slot_id,
                "plot_plan": plot_plan,
                "character_plan": char_plan
            }

        except Exception as e:
            logger.error(f"V14.0 协作共创执行失败: {str(e)}")
            return {"success": False, "error": str(e)}
        finally:
            await db.close()
