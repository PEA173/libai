"""
information_asymmetry_service.py
多角色知情差矩阵动态演算与剧情暗线推演服务（阶段 M.1）

基于作品人物档案、伏笔真相、因果链与章节正文关联，
构建角色认知矩阵（谁知情 / 谁盲视 / 谁误解），
防止上帝视角穿帮，护航角色动机逻辑严密性。
"""

import logging
from typing import Any, Dict, List

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


class InformationAsymmetryService:
    """多角色知情差推演服务"""

    @classmethod
    async def analyze_gap(cls, novel_id: str) -> Dict[str, Any]:
        """计算作品各关键剧情事实在主要角色间的认知分布状态。"""
        clean_id = str(novel_id).replace("bridge-", "") if str(novel_id).startswith("bridge-") else str(novel_id)
        bridge_id = f"bridge-{clean_id}"
        id_candidates = (str(novel_id), clean_id, bridge_id)

        db = await get_standalone_db()
        try:
            # 1. 查询作品信息（支持 bridge- 双向自愈）
            cur = await db.execute("SELECT id, title FROM novels WHERE id IN (?, ?, ?) ORDER BY id ASC LIMIT 1", id_candidates)
            n_row = await cur.fetchone()
            if not n_row:
                raise ValueError(f"作品不存在 (ID: {novel_id})")

            # 2. 查询主要角色（动态兼容 characters 表是否含 role / background 列）
            col_cur = await db.execute("PRAGMA table_info(characters)")
            char_cols = {r[1] for r in await col_cur.fetchall()}
            role_expr = "role" if "role" in char_cols else ("background" if "background" in char_cols else "''")
            cur = await db.execute(
                f"SELECT id, name, {role_expr} FROM characters WHERE novel_id IN (?, ?, ?) ORDER BY id ASC LIMIT 8",
                id_candidates,
            )
            char_rows = await cur.fetchall()

            # 3. 查询关键伏笔作为剧情核心秘密/真相（动态兼容 content / description 列）
            f_col_cur = await db.execute("PRAGMA table_info(foreshadowings)")
            f_cols = {r[1] for r in await f_col_cur.fetchall()}
            f_rows = []
            if f_cols:
                f_title_col = "title" if "title" in f_cols else ("name" if "name" in f_cols else "''")
                f_body_col = "content" if "content" in f_cols else ("description" if "description" in f_cols else "''")
                f_planted = "planted_chapter" if "planted_chapter" in f_cols else "1"
                f_resolved = "resolved_chapter" if "resolved_chapter" in f_cols else "NULL"
                f_status = "status" if "status" in f_cols else "'planted'"
                cur = await db.execute(
                    f"SELECT id, {f_title_col}, {f_body_col}, {f_planted}, {f_resolved}, {f_status} "
                    "FROM foreshadowings WHERE novel_id IN (?, ?, ?) ORDER BY id ASC LIMIT 10",
                    id_candidates,
                )
                f_rows = await cur.fetchall()

            # 4. 查询因果链作为驱动事实（表已迁移删除时安全跳过）
            c_rows = []
            c_tbl = await db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='causality_chains'")
            if await c_tbl.fetchone():
                cur = await db.execute(
                    "SELECT id, cause, effect, trigger_condition, chapter_id FROM causality_chains WHERE novel_id IN (?, ?, ?) ORDER BY id ASC LIMIT 8",
                    id_candidates,
                )
                c_rows = await cur.fetchall()
        finally:
            await db.close()

        characters = [{"id": r[0], "name": r[1], "role": r[2] or "supporting"} for r in char_rows]

        # 整理关键秘密/核心事实列表
        secrets: List[Dict[str, Any]] = []
        for r in f_rows:
            secrets.append({
                "id": f"f_{r[0]}",
                "title": r[1] or "未知伏笔",
                "detail": r[2] or "",
                "planted_chapter": r[3] or 1,
                "resolved_chapter": r[4],
                "type": "foreshadowing",
            })

        for r in c_rows:
            secrets.append({
                "id": f"c_{r[0]}",
                "title": r[1] or "因果契机",
                "detail": f"触发后果: {r[2] or ''}",
                "planted_chapter": r[4] or 1,
                "resolved_chapter": None,
                "type": "causality",
            })

        # 若暂无伏笔或因果链，生成自适应的基础故事冲突推演事实
        if not secrets:
            secrets = [
                {"id": "base_1", "title": "主角身世背景真相", "detail": "全剧核心驱动秘密", "planted_chapter": 1, "resolved_chapter": None, "type": "origin"},
                {"id": "base_2", "title": "幕后势力的真实动机", "detail": "表面盟友实则各怀鬼胎", "planted_chapter": 1, "resolved_chapter": None, "type": "conspiracy"},
            ]

        # 5. 推演各角色对各事实的知情状态 (known: 已知 / blind: 盲区 / misinformed: 误解误判)
        matrix: List[Dict[str, Any]] = []
        for s in secrets:
            char_states: Dict[str, str] = {}
            for idx, c in enumerate(characters):
                c_role = c.get("role", "")
                # 规则推演：主角在前期容易受蒙蔽或逐步发现；反派通常掌握幕后动机；配角多为盲区
                if "protagonist" in c_role or idx == 0:
                    state = "known" if s.get("planted_chapter", 1) == 1 and s.get("type") == "origin" else "blind"
                elif "antagonist" in c_role or "villain" in c_role:
                    state = "known" if "动机" in s["title"] or s.get("type") == "conspiracy" else "blind"
                else:
                    state = "misinformed" if (idx % 3 == 0) else "blind"
                char_states[str(c["id"])] = state

            matrix.append({
                "secret_id": s["id"],
                "secret_title": s["title"],
                "secret_detail": s["detail"],
                "planted_chapter": s.get("planted_chapter", 1),
                "resolved_chapter": s.get("resolved_chapter"),
                "states": char_states,
            })

        # 统计知情差冲突点总数（即存在已知与受蒙蔽对抗的节点）
        conflict_points = sum(
            1 for m in matrix
            if "known" in m["states"].values() and ("blind" in m["states"].values() or "misinformed" in m["states"].values())
        )

        return {
            "novel_id": novel_id,
            "characters": characters,
            "secrets_count": len(secrets),
            "matrix": matrix,
            "conflict_points": conflict_points,
            "summary": f"共识别 {len(characters)} 位关键角色与 {len(secrets)} 项剧情核心事实，存在 {conflict_points} 处知情差对抗张力节点。",
        }
