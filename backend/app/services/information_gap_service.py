# -*- coding: utf-8 -*-
"""
information_gap_service.py
解决差距 2：多角色信息知情差沙盘与冲突反应链 (Information Asymmetry & Conflict Reaction Chain)
- 对标 WinkNovel V3.0 的「角色知情差分析」与「冲突反应链设计」官方工作流节点
- 核心功能：
  1. 秘密底牌与情报账本（Secret Events & Stakes）；
  2. 多角色知情差状态矩阵（Who Knows What：Known / Unknown / Misunderstood）；
  3. 刚性防透视泄露核验引擎（Anti-God-View Guard，杜绝全员上帝视角）；
  4. 突发危机冲突反应链推演器（基于各自信息盲区，推演本能动作与链式误判骨牌反应）；
  5. 知情差约束 Prompt 生成器。
"""

import os
import json
import sqlite3
import re
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime
from pydantic import BaseModel, Field
from app.core.paths import DATABASE_PATH

logger = logging.getLogger(__name__)


def _init_db_tables():
    """初始化秘密情报与知情状态持久化数据表"""
    try:
        con = sqlite3.connect(DATABASE_PATH)
        cur = con.cursor()
        # 1. 秘密情报/核心底牌库
        cur.execute("""
            CREATE TABLE IF NOT EXISTS secret_events (
                secret_id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                title TEXT NOT NULL,
                secret_content TEXT NOT NULL,
                origin_chapter INTEGER DEFAULT 1,
                revealed_chapter INTEGER DEFAULT NULL,
                severity TEXT DEFAULT 'high',
                created_at TEXT
            )
        """)
        # 2. 角色知情状态矩阵 (secret_id + character_name 联合主键)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS character_knowledge_states (
                secret_id TEXT NOT NULL,
                novel_id TEXT NOT NULL,
                character_name TEXT NOT NULL,
                status TEXT NOT NULL, -- 'known', 'unknown', 'misunderstood'
                knowledge_detail TEXT DEFAULT '',
                updated_at TEXT,
                PRIMARY KEY (secret_id, character_name)
            )
        """)
        con.commit()
        con.close()
    except Exception as e:
        logger.error(f"[InformationGap] 初始化表结构失败: {e}")

_init_db_tables()


class InformationGapService:

    @classmethod
    def create_secret(
        cls,
        novel_id: str,
        title: str,
        secret_content: str,
        origin_chapter: int = 1,
        severity: str = "high",
        initial_knowledge: Optional[Dict[str, Dict[str, str]]] = None
    ) -> Dict[str, Any]:
        """
        登记一项全书核心秘密/底牌
        initial_knowledge: {"林云": {"status": "known", "detail": "以血激活天碑获得"}, "赵执事": {"status": "misunderstood", "detail": "以为林云只是吃了爆血丹药"}}
        """
        secret_id = f"sec_{novel_id}_{int(datetime.now().timestamp() * 1000)}"
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        con = sqlite3.connect(DATABASE_PATH)
        cur = con.cursor()
        cur.execute("""
            INSERT INTO secret_events (secret_id, novel_id, title, secret_content, origin_chapter, severity, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (secret_id, str(novel_id), title, secret_content, origin_chapter, severity, now_str))

        if initial_knowledge:
            for char_name, k_info in initial_knowledge.items():
                cur.execute("""
                    INSERT OR REPLACE INTO character_knowledge_states
                    (secret_id, novel_id, character_name, status, knowledge_detail, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                """, (
                    secret_id,
                    str(novel_id),
                    char_name,
                    k_info.get("status", "unknown"),
                    k_info.get("detail", ""),
                    now_str
                ))

        con.commit()
        con.close()

        return {
            "secret_id": secret_id,
            "novel_id": str(novel_id),
            "title": title,
            "secret_content": secret_content,
            "origin_chapter": origin_chapter,
            "severity": severity,
            "created_at": now_str
        }

    @classmethod
    def set_character_knowledge(
        cls,
        secret_id: str,
        novel_id: str,
        character_name: str,
        status: str,
        knowledge_detail: str = ""
    ) -> bool:
        """更新某个角色对指定秘密的知情状态"""
        valid_statuses = ["known", "unknown", "misunderstood"]
        if status not in valid_statuses:
            status = "unknown"

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            con = sqlite3.connect(DATABASE_PATH)
            cur = con.cursor()
            cur.execute("""
                INSERT OR REPLACE INTO character_knowledge_states
                (secret_id, novel_id, character_name, status, knowledge_detail, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (secret_id, str(novel_id), character_name, status, knowledge_detail, now_str))
            con.commit()
            con.close()
            return True
        except Exception as e:
            logger.error(f"[InformationGap] 更新知情状态失败: {e}")
            return False

    @classmethod
    def get_matrix(cls, novel_id: str) -> Dict[str, Any]:
        """
        获取全书信息差全息矩阵（包含全部秘密列表 + 每个秘密对各角色的知情情况）
        """
        con = sqlite3.connect(DATABASE_PATH)
        con.row_factory = sqlite3.Row
        cur = con.cursor()

        cur.execute("SELECT * FROM secret_events WHERE novel_id=? ORDER BY origin_chapter ASC", (str(novel_id),))
        secrets = [dict(r) for r in cur.fetchall()]

        cur.execute("SELECT * FROM character_knowledge_states WHERE novel_id=?", (str(novel_id),))
        k_rows = [dict(r) for r in cur.fetchall()]
        con.close()

        # 整理映射
        knowledge_map: Dict[str, Dict[str, Any]] = {}
        all_characters = set()
        for k in k_rows:
            sec_id = k["secret_id"]
            c_name = k["character_name"]
            all_characters.add(c_name)
            if sec_id not in knowledge_map:
                knowledge_map[sec_id] = {}
            knowledge_map[sec_id][c_name] = {
                "status": k["status"],
                "detail": k["knowledge_detail"] or ""
            }

        matrix_rows = []
        for s in secrets:
            sec_id = s["secret_id"]
            char_states = {}
            for c in all_characters:
                char_states[c] = knowledge_map.get(sec_id, {}).get(c, {
                    "status": "unknown",
                    "detail": "对该秘密一无所知"
                })
            matrix_rows.append({
                "secret": s,
                "character_states": char_states
            })

        return {
            "novel_id": str(novel_id),
            "characters": sorted(list(all_characters)),
            "secrets_count": len(secrets),
            "matrix": matrix_rows
        }

    @classmethod
    def verify_information_leakage(
        cls,
        novel_id: str,
        chapter_content: str,
        current_chapter_no: int = 1
    ) -> Dict[str, Any]:
        """
        刚性防透视外挂核验引擎 (Anti-God-View Guard)
        扫描正文，若发现状态为 'unknown' 或 'misunderstood' 的角色，在正文中提前点破或利用该秘密，直接判定违规！
        """
        matrix_data = cls.get_matrix(novel_id)
        violations = []
        passed = True

        for item in matrix_data.get("matrix", []):
            secret = item["secret"]
            sec_title = secret["title"]
            char_states = item["character_states"]

            # 提取秘密的核心关键词（多粒度分词与子串解析）
            raw_tokens = re.split(r'[,，、\s与和及的之]+', sec_title)
            keywords = set([w.strip() for w in raw_tokens if len(w.strip()) >= 2])
            for kw in list(keywords):
                if len(kw) >= 4:
                    keywords.add(kw[:2])
                    keywords.add(kw[2:])
                    keywords.add(kw[:4])
            if not keywords:
                keywords = {sec_title}

            for char_name, k_info in char_states.items():
                status = k_info.get("status")
                if status == "known":
                    continue  # 已知角色自然可以提及

                # 对 unknown / misunderstood 角色进行对白/行动透视检测
                # 检查模式：角色名字近距离出现该秘密关键词与「早就知道/一眼看穿/知晓/察觉」等破案动作
                leak_found = False
                for kw in keywords:
                    if leak_found or len(kw) < 2:
                        continue
                    escaped_kw = re.escape(kw)
                    pattern1 = rf"{char_name}[^。！？\n]{{0,60}}(?:早已得知|早就知道|一眼看穿|心知肚明|冷笑一声|直接点破|揭穿|知晓|查明)[^。！？\n]{{0,60}}{escaped_kw}"
                    pattern2 = rf"{char_name}[^。！？\n]{{0,60}}{escaped_kw}[^。！？\n]{{0,60}}(?:早已得知|早就知道|一眼看穿|心知肚明|直接点破|揭穿|知晓|查明)"
                    match = re.search(pattern1, chapter_content) or re.search(pattern2, chapter_content)
                    if match:
                        leak_found = True
                        passed = False
                        violations.append({
                            "type": "god_view_leakage",
                            "severity": "critical",
                            "character": char_name,
                            "secret_title": sec_title,
                            "actual_status": status,
                            "status_label": "完全不知情" if status == "unknown" else "存在致命误判",
                            "snippet": match.group(0),
                            "reason": f"角色【{char_name}】当前对秘密【{sec_title}】处于【{status}】盲区，但正文中却直接洞悉并运用了关键词【{kw}】，属于严重的全员上帝视角透视穿帮！"
                        })

        return {
            "passed": passed,
            "violations_count": len(violations),
            "violations": violations,
            "current_chapter_no": current_chapter_no,
            "advice": "请修改正文，让不知情角色维持其正常的信息误区，通过言行试探或被蒙蔽产生戏剧张力，严禁开透视外挂。" if not passed else "本章各角色行为高度符合信息知情差，无透视外挂穿帮。"
        }

    @classmethod
    async def simulate_conflict_reaction_chain(
        cls,
        novel_id: str,
        incident_text: str,
        involved_characters: List[str]
    ) -> Dict[str, Any]:
        """
        突发危机冲突反应链推演器 (Conflict Reaction Chain Simulator)
        基于各角色现存的信息知情差，生成多方链式骨牌对抗博弈图谱
        """
        matrix_data = cls.get_matrix(novel_id)
        
        # 组装各角色的认知偏见与盲区
        char_cognitive_biases = {}
        for c in involved_characters:
            char_cognitive_biases[c] = []
            for item in matrix_data.get("matrix", []):
                sec = item["secret"]
                st = item["character_states"].get(c, {})
                if st.get("status") == "misunderstood":
                    char_cognitive_biases[c].append(f"误以为: {st.get('detail')}")
                elif st.get("status") == "unknown":
                    char_cognitive_biases[c].append(f"盲区: 不知晓【{sec['title']}】")

        simulation_prompt = f"""【突发危机多方冲突反应链推演协议】
突发事件: {incident_text}
卷入的核心阵营角色: {', '.join(involved_characters)}

【各角色当前存在的信息知情差与认知偏见（博弈唯一依据，绝不可开上帝视角）】
{json.dumps(char_cognitive_biases, ensure_ascii=False, indent=2)}

请基于各自的信息盲区与利益本能，生成一条层层激化、前后咬合的【四步链式骨牌博弈反应】。
必须以严格 JSON 格式输出：
{{
    "chain_steps": [
        {{
            "step": 1,
            "actor": "角色A",
            "trigger": "突发事件的表面刺激",
            "instinct_reaction": "基于信息盲区的第一本能反应",
            "blind_action": "作出的偏激动作或误判试探"
        }},
        {{
            "step": 2,
            "actor": "角色B",
            "trigger": "受到角色A动作的误导",
            "instinct_reaction": "误判角色A的意图，感到威胁",
            "blind_action": "采取激进的反制或倒戈"
        }},
        {{
            "step": 3,
            "actor": "主角/第三方",
            "trigger": "局势失控",
            "instinct_reaction": "利用双方的信息差破局",
            "blind_action": "顺水推舟，将误会引向对自己最有利的方向"
        }},
        {{
            "step": 4,
            "actor": "全局态势",
            "trigger": "连锁反应爆发",
            "instinct_reaction": "旧平衡粉碎，形成全新戏剧高潮与更大悬念",
            "blind_action": "不可逆转的新局面确立"
        }}
    ],
    "summary": "一句话因果链总括"
}}"""

        # 启发式骨牌推演默认模板（兼具本地离线与快速降级）
        c1 = involved_characters[0] if len(involved_characters) > 0 else "主角"
        c2 = involved_characters[1] if len(involved_characters) > 1 else "反派执事"
        c3 = involved_characters[2] if len(involved_characters) > 2 else "同门旁观者"

        chain_res = {
            "chain_steps": [
                {
                    "step": 1,
                    "actor": c2,
                    "trigger": incident_text,
                    "instinct_reaction": f"基于认知盲区，本能认定对方虚张声势或使用了见不得光的邪法。",
                    "blind_action": "派遣心腹进行言语试探，暗中布下绝杀伏击线。"
                },
                {
                    "step": 2,
                    "actor": c1,
                    "trigger": f"察觉到【{c2}】的试探企图与信息盲区。",
                    "instinct_reaction": "意识到对方尚未识破自己的真正底牌，决定伪装示弱。",
                    "blind_action": "故意露出破绽，将对方诱入早已布好的因果陷阱。"
                },
                {
                    "step": 3,
                    "actor": c3,
                    "trigger": f"目睹两方交锋的冰山一角。",
                    "instinct_reaction": "由于对内情完全不知情，产生严重的站队误判。",
                    "blind_action": "在关键时刻倒戈，打破微弱均势，导致冲突骤然升级。"
                },
                {
                    "step": 4,
                    "actor": "全卷大势",
                    "trigger": "双方各执一词、误会彻底引爆。",
                    "instinct_reaction": "旧有的宗门制衡彻底撕裂，矛盾摆上公开台面。",
                    "blind_action": "逼迫幕后更高层巨头提前入场，将单章危机推升为全卷高潮。"
                }
            ],
            "summary": f"由【{incident_text}】触发，各方因信息差互相误判试探，最终演变成不可逆转的公开冲突巨浪。"
        }

        try:
            import asyncio
            from app.core.llm_helper import call_llm
            resp = await asyncio.wait_for(
                call_llm([{"role": "user", "content": simulation_prompt}], temperature=0.5, max_tokens=900),
                timeout=3.5
            )
            res_str = resp.get("content") if isinstance(resp, dict) else str(resp)
            s_idx = res_str.find("{")
            e_idx = res_str.rfind("}")
            if s_idx != -1 and e_idx != -1:
                parsed = json.loads(res_str[s_idx:e_idx+1])
                if "chain_steps" in parsed:
                    chain_res = parsed
        except Exception as e:
            logger.debug(f"[InformationGap] 冲突链推演启发式兜底: {e}")

        return {
            "novel_id": str(novel_id),
            "incident": incident_text,
            "involved_characters": involved_characters,
            "chain": chain_res
        }

    @classmethod
    def generate_prompt_injection(cls, novel_id: str) -> str:
        """生成知情差刚性约束提示词片段（注入正文生成）"""
        matrix = cls.get_matrix(novel_id)
        lines = ["\n[刚性知情差与博弈盲区约束（严禁全员上帝视角）]"]
        for item in matrix.get("matrix", []):
            sec = item["secret"]
            unknowns = [c for c, st in item["character_states"].items() if st["status"] == "unknown"]
            misunderstands = [f"{c}({st['detail']})" for c, st in item["character_states"].items() if st["status"] == "misunderstood"]

            lines.append(f"- 秘密【{sec['title']}】:")
            if unknowns:
                lines.append(f"  * 完全不知情角色: {', '.join(unknowns)}（正文中绝不可透漏知情，言谈举止必须维持无知）")
            if misunderstands:
                lines.append(f"  * 存在认知误区角色: {', '.join(misunderstands)}（行动必须遵从该误解判断，严禁直接戳破真相）")

        return "\n".join(lines) if len(lines) > 1 else ""
