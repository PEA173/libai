# backend/app/services/spatiotemporal_engine.py
# V13.1 核心：4D 时空图谱与平行分支世界线冲突解析引擎

import logging
from app.core.database import get_standalone_db

logger = logging.getLogger("app")


class SpatiotemporalEngine:
    """
    V13.1 核心：4D 时空图谱与平行分支世界线冲突解析引擎

    职责：
    1. resolve_active_world_state — 根据当前章节所属的时间线分支和章节号，
       递归向上获取所有父祖分支链条，以"子分支事实覆盖父分支事实"的动态合并算法，
       还原指定章节在特定世界线上的真实"角色状态与事实地图"。
    2. detect_temporal_contradictions — 时空守卫质检，检测当前章节文本中
       是否写入了与该世界线事实完全相悖的冲突（如死亡角色在正文中出现）。
    """

    @staticmethod
    async def resolve_active_world_state(novel_id: int, branch_id: str, current_chapter_no: int) -> dict:
        """
        根据当前章节所属的时间线分支和章节号，自适应解析出当前世界线上
        真实的"角色状态与事实地图"。

        算法：
        1. 递归向上获取该分支的所有父祖分支链条（沿袭父时间线事实）
        2. 沿时间链条倒序合并所有 spatiotemporal_facts
           （子分支属性覆盖父分支，实现分歧演变）
        """
        db = await get_standalone_db("app")
        try:
            # 1. 递归向上获取该分支的所有父祖分支链条
            branch_chain: list[str] = []
            curr_branch = branch_id
            visited = set()  # 防止环形引用死循环

            while curr_branch and curr_branch not in visited:
                visited.add(curr_branch)
                branch_chain.append(curr_branch)

                cursor = await db.execute(
                    "SELECT parent_branch_id FROM timeline_branches WHERE id = ?",
                    (curr_branch,)
                )
                row = await cursor.fetchone()
                await cursor.close()

                curr_branch = row["parent_branch_id"] if row else None

            if not branch_chain:
                return {}

            # 2. 沿时间链条合并所有 spatiotemporal_facts
            #    子分支事实覆盖父分支（祖先分支最早处理，当前分支最后处理）
            placeholders = ",".join(["?"] * len(branch_chain))

            query = f"""
                SELECT entity_type, entity_id, attribute_name, attribute_value, branch_id
                FROM spatiotemporal_facts
                WHERE novel_id = ?
                  AND branch_id IN ({placeholders})
                  AND ? >= valid_from_chapter
                  AND ? <= valid_to_chapter
            """
            params = [novel_id] + branch_chain + [current_chapter_no, current_chapter_no]

            cursor = await db.execute(query, params)
            facts = await cursor.fetchall()
            await cursor.close()

            # 3. 子分支事实覆盖父分支
            #    排序规则：祖先分支最早处理，当前分支最后处理（覆盖）
            active_facts: dict[str, str] = {}

            for b_id in reversed(branch_chain):
                # reversed: branch_chain 是 [当前, 父, 祖父...]
                # reversed: [祖父..., 父, 当前] → 祖父先写入，当前最后覆盖
                branch_facts = [f for f in facts if f["branch_id"] == b_id]
                for fact in branch_facts:
                    key = f"{fact['entity_type']}_{fact['entity_id']}_{fact['attribute_name']}"
                    active_facts[key] = fact["attribute_value"]

            return active_facts
        finally:
            await db.close()

    @staticmethod
    async def detect_temporal_contradictions(
        novel_id: int, branch_id: str, current_chapter_no: int, text: str
    ) -> list[dict]:
        """
        时空守卫质检：检测当前章节文本中，是否写入了与该世界线事实完全相悖的冲突。
        例如：在 B 线女主已死，正文中她却在说话。

        算法：
        1. 解析当前世界线真实状态
        2. 提取出所有被标记为 "dead"（死亡）状态的角色
        3. 扫描正文中是否出现了该死者的主动动作，若出现则判定为严重时空漏洞
        """
        # 1. 解析当前世界线真实状态
        world_state = await SpatiotemporalEngine.resolve_active_world_state(
            novel_id, branch_id, current_chapter_no
        )

        contradictions: list[dict] = []

        if not text or not world_state:
            return contradictions

        # 2. 提取出所有被标记为 "dead"（死亡）状态的角色
        db = await get_standalone_db("app")
        try:
            for key, val in world_state.items():
                if "character_" in key and "status" in key and val == "dead":
                    # key 格式: character_{entity_id}_status
                    parts = key.split("_")
                    if len(parts) < 3:
                        continue
                    char_id = parts[1]

                    # 查询角色真实名称
                    # characters 表的 id 可能是 TEXT 或 INTEGER，统一用 TEXT 查询
                    cursor = await db.execute(
                        "SELECT name FROM characters WHERE id = ? OR CAST(id AS TEXT) = ?",
                        (char_id, char_id)
                    )
                    row = await cursor.fetchone()
                    await cursor.close()

                    char_name = row["name"] if row else None

                    # 3. 扫描正文中是否出现了该死者的主动动作
                    if char_name and char_name in text:
                        contradictions.append({
                            "source": "Spatiotemporal",
                            "severity": "critical",
                            "title": "时空世界线矛盾",
                            "detail": f"角色【{char_name}】在当前时间线分支({branch_id})已被设定为死亡，"
                                      f"但正文中出现了该角色。",
                            "suggestion": "请修正该角色的出场，或者将当前章节切换至其他"
                                          "她仍存活的平行分支世界线。"
                        })
        finally:
            await db.close()

        return contradictions

    @staticmethod
    async def create_timeline_branch(
        novel_id: int,
        branch_id: str,
        branch_name: str,
        parent_branch_id: str = None,
        split_chapter_no: int = 0
    ) -> dict:
        """
        创建一条新的平行时间线分支。

        Args:
            novel_id: 小说 ID
            branch_id: 分支唯一标识（如 "branch_rebirth_01"）
            branch_name: 分支名称（如 "重生逆袭线"）
            parent_branch_id: 父分支 ID（从哪条线分裂出来的）
            split_chapter_no: 分裂时的章节序号
        """
        db = await get_standalone_db("app")
        try:
            await db.execute(
                """INSERT INTO timeline_branches (id, novel_id, branch_name, parent_branch_id, split_chapter_no)
                   VALUES (?, ?, ?, ?, ?)""",
                (branch_id, novel_id, branch_name, parent_branch_id, split_chapter_no)
            )
            await db.commit()
            return {
                "success": True,
                "branch_id": branch_id,
                "branch_name": branch_name,
                "parent_branch_id": parent_branch_id,
                "split_chapter_no": split_chapter_no
            }
        except Exception as e:
            logger.error(f"创建时间线分支失败: {e}")
            return {"success": False, "error": str(e)}
        finally:
            await db.close()

    @staticmethod
    async def list_timeline_branches(novel_id: int) -> list[dict]:
        """
        列出指定小说的所有平行时间线分支，附带父分支名称。
        """
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute(
                """SELECT b.*, p.branch_name as parent_name
                   FROM timeline_branches b
                   LEFT JOIN timeline_branches p ON b.parent_branch_id = p.id
                   WHERE b.novel_id = ?
                   ORDER BY b.split_chapter_no ASC""",
                (novel_id,)
            )
            rows = await cursor.fetchall()
            await cursor.close()

            branches = []
            for row in rows:
                branches.append({
                    "id": row["id"],
                    "novel_id": row["novel_id"],
                    "branch_name": row["branch_name"],
                    "parent_branch_id": row["parent_branch_id"],
                    "parent_name": row["parent_name"] if row["parent_name"] else None,
                    "split_chapter_no": row["split_chapter_no"],
                    "created_at": row["created_at"] if "created_at" in row.keys() else None
                })
            return branches
        finally:
            await db.close()

    @staticmethod
    async def add_spatiotemporal_fact(
        novel_id: int,
        branch_id: str,
        entity_type: str,
        entity_id: str,
        attribute_name: str,
        attribute_value: str,
        valid_from_chapter: int = 1,
        valid_to_chapter: int = 9999
    ) -> dict:
        """
        向指定时间线分支写入一条 4D 时空事实。
        """
        db = await get_standalone_db("app")
        try:
            await db.execute(
                """INSERT INTO spatiotemporal_facts
                   (novel_id, branch_id, entity_type, entity_id, attribute_name, attribute_value,
                    valid_from_chapter, valid_to_chapter)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (novel_id, branch_id, entity_type, entity_id, attribute_name, attribute_value,
                 valid_from_chapter, valid_to_chapter)
            )
            await db.commit()
            return {"success": True, "message": "时空事实已写入"}
        except Exception as e:
            logger.error(f"写入时空事实失败: {e}")
            return {"success": False, "error": str(e)}
        finally:
            await db.close()
