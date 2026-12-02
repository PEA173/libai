"""
状态增量版本机服务 (State Delta Machine Service)
对标超越 WinkNovel 的 trace_patch、word_state 与 state_update 机制。
提供：
1. 章节物理状态增量补丁（StateDeltaPatch）抽取与持久化
2. 跨章节多状态累加器（Accumulated State Snapshot）：修为境界、道具背包、伤势身体、敌友关系、时限倒计时
3. 刚性物理前置法则校验引擎（Physical Consistency Verifier），杜绝长篇小说“重伤秒愈”、“道具凭空复活”等物理吃书
4. 物理法则约束提示词生成器（Prompt Injector）
"""

import sqlite3
import json
import os
import re
import time
import logging
from typing import Dict, Any, List, Optional
from app.core.paths import DATABASE_PATH

logger = logging.getLogger(__name__)


def _get_db():
    os.makedirs(os.path.dirname(DATABASE_PATH), exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_state_delta_db():
    """初始化状态增量补丁表"""
    conn = _get_db()
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS state_delta_patches (
        patch_id TEXT PRIMARY KEY,
        novel_id TEXT NOT NULL,
        chapter_no INTEGER NOT NULL,
        chapter_title TEXT,
        realm_delta TEXT,
        inventory_delta TEXT,
        health_delta TEXT,
        social_delta TEXT,
        active_deadlines TEXT,
        summary TEXT,
        created_at TEXT,
        verified INTEGER DEFAULT 1
    )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_patch_novel_ch ON state_delta_patches(novel_id, chapter_no)")
    conn.commit()
    conn.close()


try:
    init_state_delta_db()
except Exception as e:
    logger.debug(f"模块加载期跳过即时建表: {e}")


# 关键词启发式正则
REALM_PATTERNS = [
    r'(突破|晋升|跨入|迈入|进阶|踏入|踏足|重修|跌落|废除)(?:至|到了|为|成了)?\s*([\u4e00-\u9fa5]{2,10}(?:境|期|层|重|级|品))',
    r'([\u4e00-\u9fa5]{2,6})\s*(?:突破到|达到了|踏入了)\s*([\u4e00-\u9fa5]{2,10}(?:境|期|层|重))'
]

INVENTORY_GAIN_PATTERNS = [
    r'(获得|收纳|取走|夺得|捡起|采摘|炼制成|买下|得到|收入囊中)\s*(?:了)?\s*([一两三四五六七八九十0-9]+[个枚把柄根株卷份件块张盒瓶条])?\s*([\u4e00-\u9fa5]{2,12}(?:丹|草|剑|令|符|鼎|珠|卷|经|诀|骨|石|弓|镜|甲|枪|印|盾|砂))',
]

INVENTORY_CONSUME_PATTERNS = [
    r'(消耗|用掉|服下|吞下|捏碎|祭出|毁坏|化为灰烬|耗尽)\s*(?:了)?\s*([一两三四五六七八九十0-9]+[个枚把柄根株卷份件块张盒瓶条])?\s*([\u4e00-\u9fa5]{2,12}(?:丹|草|剑|令|符|石|瓶))',
]

HEALTH_INJURY_PATTERNS = [
    r'(震碎|折断|斩断|粉碎|刺穿|重创|震伤|撕裂|洞穿)\s*(?:了)?\s*([\u4e00-\u9fa5]{1,4}(?:肩|臂|骨|腿|心脉|经脉|丹田|脏腑|气海|元神|右臂|左臂|胸膛))',
    r'(身中|中了|染上)\s*([\u4e00-\u9fa5]{2,8}(?:毒|煞|火毒|寒毒|死气|尸毒|蛊))',
    r'(重伤垂死|奄奄一息|吐血倒退|鲜血狂喷|灵力耗竭|神魂重创|气血翻涌)'
]

DEADLINE_PATTERNS = [
    r'(距离|距离那|只剩|还有)\s*([一两三四五六七八九十0-9]+(?:天|日|个月|年|个时辰))\s*(?:便是|就是|的)?\s*([\u4e00-\u9fa5]{2,12}(?:大比|拍卖|开启|之战|试炼|降临|之日|期限))',
]

SOCIAL_PATTERNS = [
    r'与\s*([\u4e00-\u9fa5]{2,6})\s*(反目成仇|结拜为兄|结拜为弟|结为道侣|立下死仇|断绝关系|誓不两立|定下婚约|收为徒弟|拜为师尊|化敌为友|结为盟友)',
    r'([\u4e00-\u9fa5]{2,6})\s*对\s*([\u4e00-\u9fa5]{2,6})\s*(动了杀心|心生敬佩|暗生情愫|恨之入骨|恩断义绝|杀之而后快)',
]


class StateDeltaService:
    """跨章节状态增量追踪与物理法则刚性约束引擎"""

    @classmethod
    def extract_delta_heuristic(
        cls,
        novel_id: str,
        chapter_no: int,
        content: str,
        chapter_title: str = ""
    ) -> Dict[str, Any]:
        """
        基于章节文本启发式抽取物理状态增量
        """
        realm_delta: Dict[str, str] = {}
        inventory_delta: List[Dict[str, str]] = []
        health_delta: List[str] = []
        social_delta: List[str] = []
        active_deadlines: List[str] = []

        if not content:
            return {
                "patch_id": f"patch_{novel_id}_{chapter_no}_{int(time.time())}",
                "novel_id": novel_id,
                "chapter_no": chapter_no,
                "chapter_title": chapter_title,
                "realm_delta": realm_delta,
                "inventory_delta": inventory_delta,
                "health_delta": health_delta,
                "social_delta": social_delta,
                "active_deadlines": active_deadlines,
                "summary": "本章无显著物理状态变迁"
            }

        # 1. 修为突破抽取
        for pat in REALM_PATTERNS:
            for match in re.finditer(pat, content):
                groups = match.groups()
                if len(groups) == 2:
                    action, realm = groups[0], groups[1]
                    realm_delta["主角"] = f"{action}{realm}"

        # 2. 物品道具获得
        for pat in INVENTORY_GAIN_PATTERNS:
            for match in re.finditer(pat, content):
                action, qty, item = match.groups()
                qty_str = qty or "1件"
                inventory_delta.append({
                    "action": "gain",
                    "item": item,
                    "quantity": qty_str,
                    "desc": f"获得 {qty_str}{item}"
                })

        # 3. 物品道具消耗
        for pat in INVENTORY_CONSUME_PATTERNS:
            for match in re.finditer(pat, content):
                action, qty, item = match.groups()
                qty_str = qty or "1件"
                inventory_delta.append({
                    "action": "consume",
                    "item": item,
                    "quantity": qty_str,
                    "desc": f"消耗/损毁 {qty_str}{item}"
                })

        # 4. 身体伤势与毒素
        for pat in HEALTH_INJURY_PATTERNS:
            for match in re.finditer(pat, content):
                part = match.group(0)
                if part not in health_delta:
                    health_delta.append(part)

        # 5. 紧急时限倒计时
        for pat in DEADLINE_PATTERNS:
            for match in re.finditer(pat, content):
                full_m = match.group(0)
                if full_m not in active_deadlines:
                    active_deadlines.append(full_m)

        # 6. 社交关系与好感度变迁 (G-04 角色图谱联动闭环)
        for pat in SOCIAL_PATTERNS:
            for match in re.finditer(pat, content):
                groups = match.groups()
                if len(groups) == 2:
                    first, second = groups[0], groups[1]
                    if any(k in second for k in ("仇", "死仇", "立下死仇", "誓不两立", "动了杀心", "恨之入骨", "断绝关系", "恩断义绝")):
                        social_delta.append({
                            "source": "主角",
                            "target": first,
                            "relation": second,
                            "affinity_delta": -60,
                            "desc": f"与{first}{second}"
                        })
                    elif any(k in second for k in ("友", "盟友", "情愫", "道侣", "兄", "弟", "师尊", "徒弟")):
                        social_delta.append({
                            "source": "主角",
                            "target": first,
                            "relation": second,
                            "affinity_delta": 40,
                            "desc": f"与{first}{second}"
                        })
                    else:
                        social_delta.append({
                            "source": "主角",
                            "target": first,
                            "relation": second,
                            "affinity_delta": 0,
                            "desc": f"与{first}{second}"
                        })
                elif len(groups) == 3:
                    src, tgt, rel = groups[0], groups[1], groups[2]
                    # 清理前缀修饰词（如“随后韩立又”提取出真正的名字）
                    src_clean = re.sub(r'^(随后|然后|接着|此时|当时|不料)?', '', src).replace('又', '').strip()
                    aff_delta = -60 if any(k in rel for k in ("杀心", "恨之入骨", "恩断义绝", "杀之而后快")) else 40
                    social_delta.append({
                        "source": src_clean or src,
                        "target": tgt,
                        "relation": rel,
                        "affinity_delta": aff_delta,
                        "desc": f"{src_clean or src}对{tgt}{rel}"
                    })

        # 生成本章一句话物理快照
        summary_parts = []
        if realm_delta:
            summary_parts.append(f"修为：{list(realm_delta.values())[0]}")
        if inventory_delta:
            gains = [i['item'] for i in inventory_delta if i['action'] == 'gain']
            consumes = [i['item'] for i in inventory_delta if i['action'] == 'consume']
            if gains:
                summary_parts.append(f"得物：{','.join(gains[:2])}")
            if consumes:
                summary_parts.append(f"损耗：{','.join(consumes[:2])}")
        if health_delta:
            summary_parts.append(f"伤情：{health_delta[0]}")
        if active_deadlines:
            summary_parts.append(f"时限：{active_deadlines[0]}")

        summary = "；".join(summary_parts) if summary_parts else "本章平稳过渡，主要为剧情铺垫与日常交互"

        patch_data = {
            "patch_id": f"patch_{novel_id}_{chapter_no}_{int(time.time())}",
            "novel_id": novel_id,
            "chapter_no": chapter_no,
            "chapter_title": chapter_title,
            "realm_delta": realm_delta,
            "inventory_delta": inventory_delta,
            "health_delta": health_delta,
            "social_delta": social_delta,
            "active_deadlines": active_deadlines,
            "summary": summary
        }
        return patch_data

    @classmethod
    def save_patch(cls, patch: Dict[str, Any]) -> Dict[str, Any]:
        """持久化保存章节状态补丁"""
        conn = _get_db()
        cursor = conn.cursor()
        now = time.strftime("%Y-%m-%d %H:%M:%S")

        cursor.execute("""
        INSERT OR REPLACE INTO state_delta_patches
        (patch_id, novel_id, chapter_no, chapter_title, realm_delta, inventory_delta, health_delta, social_delta, active_deadlines, summary, created_at, verified)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            patch.get("patch_id"),
            patch.get("novel_id"),
            patch.get("chapter_no"),
            patch.get("chapter_title", ""),
            json.dumps(patch.get("realm_delta") or {}, ensure_ascii=False),
            json.dumps(patch.get("inventory_delta") or [], ensure_ascii=False),
            json.dumps(patch.get("health_delta") or [], ensure_ascii=False),
            json.dumps(patch.get("social_delta") or [], ensure_ascii=False),
            json.dumps(patch.get("active_deadlines") or [], ensure_ascii=False),
            patch.get("summary", ""),
            now,
            1 if patch.get("verified", True) else 0
        ))
        conn.commit()
        conn.close()

        # 【G-04 角色图谱联动闭环】同步回写角色表与关系图谱
        try:
            cls.sync_state_delta_to_graph_db(patch)
        except Exception as sync_err:
            logger.warning(f"[StateDeltaService] 自动同步角色图谱异常: {sync_err}")

        return patch

    @classmethod
    def sync_state_delta_to_graph_db(cls, patch: Dict[str, Any]) -> None:
        """【G-04 角色图谱联动闭环】将状态补丁增量同步至角色表与关系图谱表"""
        novel_id = str(patch.get("novel_id") or "")
        if not novel_id:
            return

        try:
            conn = _get_db()
            cursor = conn.cursor()

            # 1. 查询该作品的角色名与 ID 映射
            cursor.execute(
                "SELECT id, name FROM characters WHERE CAST(novel_id AS TEXT) = ?",
                (novel_id,)
            )
            char_map = {row["name"]: row["id"] for row in cursor.fetchall()}

            # 确定主角名字（首个主角或取名字含有主/韩/主角的角色，或排第一位的）
            protagonist_id = None
            if "主角" in char_map:
                protagonist_id = char_map["主角"]
            elif len(char_map) > 0:
                protagonist_id = list(char_map.values())[0]

            # 2. 关系与好感度联动
            social_deltas = patch.get("social_delta") or []
            for s in social_deltas:
                if not isinstance(s, dict):
                    continue
                src_name = s.get("source", "")
                tgt_name = s.get("target", "")
                rel_type = s.get("relation", "关系变动")
                aff_delta = int(s.get("affinity_delta") or 0)
                desc = s.get("desc", "")

                src_id = char_map.get(src_name) or (protagonist_id if src_name == "主角" else None)
                tgt_id = char_map.get(tgt_name)

                if src_id and tgt_id and src_id != tgt_id:
                    # 检查已有关系
                    cursor.execute(
                        """
                        SELECT id, affinity_score FROM character_relationships
                        WHERE CAST(novel_id AS TEXT) = ? 
                          AND source_character_id = ? AND target_character_id = ?
                        """,
                        (novel_id, src_id, tgt_id)
                    )
                    existing = cursor.fetchone()
                    if existing:
                        new_score = (existing["affinity_score"] or 0) + aff_delta
                        cursor.execute(
                            """
                            UPDATE character_relationships
                            SET relation_type = ?, affinity_score = ?, description = ?, updated_at = CURRENT_TIMESTAMP
                            WHERE id = ?
                            """,
                            (rel_type, new_score, desc or rel_type, existing["id"])
                        )
                    else:
                        cursor.execute(
                            """
                            INSERT INTO character_relationships
                            (novel_id, source_character_id, target_character_id, relation_type, affinity_score, description, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                            """,
                            (novel_id, src_id, tgt_id, rel_type, aff_delta, desc or rel_type)
                        )

            # 3. 境界数值与状态联动
            realm_deltas = patch.get("realm_delta") or {}
            for char_name, realm_text in realm_deltas.items():
                target_cid = char_map.get(char_name) or (protagonist_id if char_name == "主角" else None)
                if target_cid:
                    cursor.execute(
                        """
                        UPDATE characters
                        SET description = description || '【当前境界: ' || ? || '】', updated_at = CURRENT_TIMESTAMP
                        WHERE id = ? AND description NOT LIKE ?
                        """,
                        (realm_text, target_cid, f"%{realm_text}%")
                    )

            conn.commit()
            conn.close()
        except Exception as e:
            logger.warning(f"[StateDeltaService] 联动角色图谱失败 novel_id={novel_id}: {e}", exc_info=True)

    @classmethod
    def get_patches_timeline(cls, novel_id: str) -> List[Dict[str, Any]]:
        """获取全书章节状态增量时间轴"""
        conn = _get_db()
        cursor = conn.cursor()
        cursor.execute("""
        SELECT * FROM state_delta_patches
        WHERE novel_id = ?
        ORDER BY chapter_no ASC
        """, (novel_id,))
        rows = cursor.fetchall()
        conn.close()

        patches = []
        for r in rows:
            patches.append({
                "patch_id": r["patch_id"],
                "novel_id": r["novel_id"],
                "chapter_no": r["chapter_no"],
                "chapter_title": r["chapter_title"],
                "realm_delta": json.loads(r["realm_delta"]) if r["realm_delta"] else {},
                "inventory_delta": json.loads(r["inventory_delta"]) if r["inventory_delta"] else [],
                "health_delta": json.loads(r["health_delta"]) if r["health_delta"] else [],
                "social_delta": json.loads(r["social_delta"]) if r["social_delta"] else [],
                "active_deadlines": json.loads(r["active_deadlines"]) if r["active_deadlines"] else [],
                "summary": r["summary"],
                "created_at": r["created_at"]
            })
        return patches

    @classmethod
    def get_accumulated_state(cls, novel_id: str, up_to_chapter_no: Optional[int] = None) -> Dict[str, Any]:
        """
        顺着章节链从第 1 章累加至第 N 章，计算当前世界的绝对物理状态镜像
        """
        all_patches = cls.get_patches_timeline(novel_id)
        if up_to_chapter_no is not None:
            all_patches = [p for p in all_patches if p["chapter_no"] <= up_to_chapter_no]

        accumulated_realms: Dict[str, str] = {}
        # 物品账本：item_name -> {"count": int, "desc": str, "last_op_chapter": int}
        inventory_ledger: Dict[str, Dict[str, Any]] = {}
        current_health_injuries: List[Dict[str, Any]] = []
        active_deadlines: List[Dict[str, Any]] = []

        for p in all_patches:
            ch = p["chapter_no"]

            # 1. 境界更新
            for who, r_desc in p["realm_delta"].items():
                accumulated_realms[who] = r_desc

            # 2. 道具进出
            for item_op in p["inventory_delta"]:
                name = item_op.get("item", "")
                if not name:
                    continue
                if name not in inventory_ledger:
                    inventory_ledger[name] = {"status": "available", "last_chapter": ch, "history": []}
                
                if item_op.get("action") == "consume":
                    inventory_ledger[name]["status"] = "consumed"
                    inventory_ledger[name]["history"].append(f"第{ch}章消耗")
                else:
                    inventory_ledger[name]["status"] = "held"
                    inventory_ledger[name]["history"].append(f"第{ch}章获得")
                inventory_ledger[name]["last_chapter"] = ch

            # 3. 伤势累加
            for inj in p["health_delta"]:
                current_health_injuries.append({
                    "injury": inj,
                    "from_chapter": ch
                })

            # 4. 时限倒计时
            for dl in p["active_deadlines"]:
                active_deadlines.append({
                    "deadline": dl,
                    "from_chapter": ch
                })

        # 保留最近 3 条未愈合重伤与最近 2 条时限
        return {
            "novel_id": novel_id,
            "evaluated_up_to_chapter": up_to_chapter_no or (all_patches[-1]["chapter_no"] if all_patches else 0),
            "current_realms": accumulated_realms,
            "inventory_ledger": inventory_ledger,
            "active_injuries": current_health_injuries[-3:],
            "active_deadlines": active_deadlines[-2:],
            "total_patches_applied": len(all_patches)
        }

    @classmethod
    def verify_physical_consistency(
        cls,
        novel_id: str,
        current_chapter_no: int,
        chapter_content: str
    ) -> Dict[str, Any]:
        """
        刚性物理前置法则拦截引擎
        校验本章是否违背截至上一章的物理状态（如重伤秒愈、已消耗道具复活等）
        """
        prev_state = cls.get_accumulated_state(novel_id, up_to_chapter_no=current_chapter_no - 1)
        violations = []

        if not chapter_content:
            return {"passed": True, "violations": [], "summary": "正文为空，跳过物理法则核验"}

        # 1. 道具复活校验：如果道具已被标记为 consumed，而在本章又被当作现成法宝使用且无重新获取动作
        for item_name, info in prev_state["inventory_ledger"].items():
            if info["status"] == "consumed":
                # 检查本章是否出现该道具的释放/使用动作（如“捏碎了天雷令”、“祭出大还丹”）
                use_pattern = re.compile(rf'(祭出|捏碎|掏出|服下|吞入|拿出|手持|催动)\s*(?:了)?\s*{re.escape(item_name)}')
                if use_pattern.search(chapter_content):
                    # 检查是否有重新获得的描写
                    re_gain = re.compile(rf'(重新得到|再次获得|买下|炼制出)\s*{re.escape(item_name)}')
                    if not re_gain.search(chapter_content):
                        violations.append({
                            "type": "item_resurrection",
                            "severity": "high",
                            "item": item_name,
                            "message": f"道具【{item_name}】已在第 {info['last_chapter']} 章被彻底消耗损毁，但在本章直接再次被调用，属于严重的物理道具吃书！",
                            "suggestion": f"建议修改为使用其他道具，或在正文中补充该道具的重新获取途径。"
                        })

        # 2. 伤势秒愈校验：若上一章身受骨碎/经脉断裂重伤，本章若出现猛烈剧烈运动且无治愈描写
        for inj_obj in prev_state["active_injuries"]:
            inj_text = inj_obj["injury"]
            if any(k in inj_text for k in ["碎", "断", "洞穿", "重创", "废", "重伤"]):
                # 检查是否有治愈/疗伤描述
                heal_pattern = re.compile(r'(服下生骨丹|运功疗伤|肉身重组|伤势痊愈|治愈|断肢重生|灵丹生效)')
                if not heal_pattern.search(chapter_content):
                    # 如果没有疗伤，却有剧烈爆发
                    action_pattern = re.compile(r'(全力施展|身形如电|龙行虎步|双臂一震|毫发无损|宛如未曾受伤)')
                    if action_pattern.search(chapter_content):
                        violations.append({
                            "type": "injury_amnesia",
                            "severity": "high",
                            "injury": inj_text,
                            "message": f"角色在第 {inj_obj['from_chapter']} 章遭受【{inj_text}】，本章无任何疗伤描写却直接爆发行动，违背生理连续性！",
                            "suggestion": "建议在动作前加上带伤作战的痛苦负荷描写，或插入长辈赐药疗伤过渡。"
                        })

        passed = len(violations) == 0
        return {
            "passed": passed,
            "violations_count": len(violations),
            "violations": violations,
            "accumulated_physical_snapshot": prev_state,
            "summary": "物理连续性核验全绿通过" if passed else f"发现 {len(violations)} 项物理吃书逻辑违规！"
        }

    @classmethod
    def generate_prompt_injection(cls, novel_id: str, next_chapter_no: int) -> str:
        """
        生成注入模型 Context 顶部的刚性物理法则约束
        """
        state = cls.get_accumulated_state(novel_id, up_to_chapter_no=next_chapter_no - 1)
        lines = ["[刚性物理状态法则约束（不可违背）]"]

        # 境界
        if state["current_realms"]:
            realm_items = [f"{k}: {v}" for k, v in state["current_realms"].items()]
            lines.append(f"- 当前人物境界锚点: {', '.join(realm_items)}")

        # 伤情
        if state["active_injuries"]:
            inj_items = [f"第{i['from_chapter']}章留存【{i['injury']}】" for i in state["active_injuries"]]
            lines.append(f"- 角色现有未愈身体状态: {', '.join(inj_items)}（必须体现负荷）")

        # 物品
        consumed = [name for name, info in state["inventory_ledger"].items() if info["status"] == "consumed"]
        if consumed:
            lines.append(f"- 物理已耗尽/损毁不可用道具: {', '.join(consumed[:3])}（严禁凭空复活）")

        # 倒计时
        if state["active_deadlines"]:
            dl_items = [d['deadline'] for d in state["active_deadlines"]]
            lines.append(f"- 紧迫时限危机: {', '.join(dl_items)}")

        return "\n".join(lines)
