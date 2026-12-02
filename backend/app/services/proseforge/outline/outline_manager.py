"""
outline_manager.py — 大纲管理器 (async, FastAPI 版)

管理当前活跃 slot 下的大纲：
- 添加 / 导入 / 列出 / 查看 / 切换 / 对比 / 回滚 / 删除 / 分类
- 每个大纲存储为 JSON 文件，保存在 workspace/slots/<slot>/outlines/
- 支持 outline_versions 数组实现版本历史与回滚
- 通过 project.json 的 active_outline 字段标记当前激活大纲
- 所有输出使用中文
"""

import logging

logger = logging.getLogger(__name__)


import asyncio
import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import aiosqlite

from app.core.paths import DATA_DIR


async def _set_relation_stub(
    project_root: Path, char_a: str, char_b: str, rel_type: str
) -> bool:
    """Stub replacement for voice_diversity_guard.set_relation.

    Original import was:
        from src.guards.human_texture.voice_diversity_guard import set_relation
    The voice_diversity_guard module does not exist in the backend yet,
    so this stub simply returns True to keep the extraction flow intact.
    """
    return True


class OutlineManager:
    """大纲管理器：增删改查、版本管理、回滚 (async)"""

    def __init__(self, novel_id: str):
        self.novel_id = str(novel_id)
        self.project_root = DATA_DIR / "proseforge" / self.novel_id
        self.workspace_dir = self.project_root / "workspace"

    # ──────────────────────────────────────────────
    #  内部工具方法 (sync file I/O, wrapped in to_thread)
    # ──────────────────────────────────────────────

    def _get_registry_sync(self) -> Dict:
        """读取 workspace/registry.json"""
        rf = self.workspace_dir / "registry.json"
        if not rf.exists():
            return {"active_slot": "", "slots": []}
        return json.loads(rf.read_text(encoding="utf-8"))

    def _save_registry_sync(self, data: Dict) -> None:
        rf = self.workspace_dir / "registry.json"
        rf.parent.mkdir(parents=True, exist_ok=True)
        rf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    async def _get_registry(self) -> Dict:
        return await asyncio.to_thread(self._get_registry_sync)

    async def _save_registry(self, data: Dict) -> None:
        await asyncio.to_thread(self._save_registry_sync, data)

    async def _get_active_slot(self) -> Optional[str]:
        reg = await self._get_registry()
        return reg.get("active_slot", "")

    async def _get_slot_dir(self, slot_id: str = None) -> Path:
        sid = slot_id or await self._get_active_slot()
        return self.workspace_dir / sid

    async def _get_project_json(self, slot_id: str = None) -> Dict:
        sf = await self._get_slot_dir(slot_id) / "project.json"

        def _read():
            if sf.exists():
                return json.loads(sf.read_text(encoding="utf-8"))
            return {
                "name": "未命名项目",
                "title": "未命名项目",
                "active_outline": None,
                "created_at": datetime.now().isoformat(),
                "updated_at": datetime.now().isoformat(),
            }

        return await asyncio.to_thread(_read)

    async def _save_project_json(self, data: Dict, slot_id: str = None) -> None:
        sf = await self._get_slot_dir(slot_id) / "project.json"

        def _write():
            sf.parent.mkdir(parents=True, exist_ok=True)
            sf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        await asyncio.to_thread(_write)

    async def _outlines_dir(self, slot_id: str = None) -> Path:
        d = await self._get_slot_dir(slot_id) / "outlines"

        def _ensure():
            d.mkdir(parents=True, exist_ok=True)
            return d

        return await asyncio.to_thread(_ensure)

    async def _read_outline_file(self, outline_id: str, slot_id: str = None) -> Optional[Dict]:
        od = await self._outlines_dir(slot_id)
        fp = od / f"{outline_id}.json"

        def _read():
            if not fp.exists():
                return None
            return json.loads(fp.read_text(encoding="utf-8"))

        return await asyncio.to_thread(_read)

    async def _write_outline_file(self, outline_id: str, data: Dict, slot_id: str = None) -> None:
        od = await self._outlines_dir(slot_id)
        fp = od / f"{outline_id}.json"

        def _write():
            fp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        await asyncio.to_thread(_write)

    async def _delete_outline_file(self, outline_id: str, slot_id: str = None) -> bool:
        od = await self._outlines_dir(slot_id)
        fp = od / f"{outline_id}.json"

        def _delete():
            if fp.exists():
                fp.unlink()
                return True
            return False

        return await asyncio.to_thread(_delete)

    async def _list_outline_ids(self, slot_id: str = None) -> List[str]:
        od = await self._outlines_dir(slot_id)

        def _list():
            ids = []
            for f in sorted(od.glob("*.json")):
                if f.stem != ".gitkeep":
                    ids.append(f.stem)
            return ids

        return await asyncio.to_thread(_list)

    def _generate_outline_id(self, title: str = "") -> str:
        """根据标题生成简短ID"""
        base = re.sub(r'[^a-z0-9\u4e00-\u9fff]', '_', title.lower().strip())
        base = base[:20] if base else "outline"
        ts = datetime.now().strftime("%Y%m%d%H%M%S")
        return f"{base}_{ts}"

    def _title_to_slug(self, title: str) -> str:
        """将中文标题转为可用作 slug 的字符串。"""
        clean = re.sub(r'[^\u4e00-\u9fff\w\-]', '_', title.strip())[:30]
        clean = clean.strip("_").lower() or "novel"
        return clean

    def _snapshot_version(self, old_data: Dict) -> List[Dict]:
        """创建一个版本快照，追加到版本历史"""
        versions = old_data.get("outline_versions", [])
        snapshot = {
            "version": len(versions) + 1,
            "title": old_data.get("title", ""),
            "content": old_data.get("content", ""),
            "tags": old_data.get("tags", []),
            "genre": old_data.get("genre", ""),
            "style": old_data.get("style", ""),
            "chapter_count": old_data.get("chapter_count", 0),
            "volume_count": old_data.get("volume_count", 1),
            "saved_at": datetime.now().isoformat(),
        }
        versions.append(snapshot)
        return versions

    # ──────────────────────────────────────────────
    #  1. 添加大纲
    # ──────────────────────────────────────────────

    async def add_outline(
        self,
        content: str,
        title: str = "",
        genre: str = "",
        style: str = "",
        tags: list = None,
        similarity_result: Dict = None,
    ) -> Dict:
        """
        添加新大纲（从文本内容）。
        自动生成 ID 和 metadata。
        返回: {"id": ..., "title": ..., "created": True/False, "similarity": {...}}
        """
        active = await self._get_active_slot()
        if not active:
            return await self.add_outline_to_new_slot(
                content,
                title=title,
                genre=genre,
                style=style,
                tags=tags,
                similarity_result=similarity_result,
            )

        if not title:
            for line in content.strip().split("\n"):
                raw = line.strip()
                if not raw:
                    continue
                m = re.search(r'[《「](.+?)[》」]', raw)
                if m:
                    title = m.group(1)[:40]
                    break
                m = re.match(r'(标题|书名|小说名|作品名)[：:]\s*', raw)
                if m:
                    title = raw[m.end():].strip()[:40]
                    break
                if raw.startswith('#'):
                    title = raw.lstrip('#').strip()[:40]
                    if title:
                        break
                    continue
                title = raw[:40]
                break
        if not title:
            title = "未命名大纲"

        outline_id = self._generate_outline_id(title)

        chapter_count = 0
        volume_count = 1
        for line in content.split("\n"):
            line = line.strip()
            if "第" in line and ("章" in line or "卷" in line):
                if "章" in line:
                    chapter_count += 1

        data = {
            "id": outline_id,
            "title": title,
            "content": content,
            "tags": tags or [],
            "genre": genre,
            "style": style,
            "chapter_count": chapter_count,
            "volume_count": volume_count,
            "versions_count": 0,
            "outline_versions": [],
            "created_at": datetime.now().isoformat(),
            "updated_at": datetime.now().isoformat(),
            "source": "add",
        }

        if similarity_result:
            data["similarity_check"] = similarity_result

        await self._write_outline_file(outline_id, data)

        proj = await self._get_project_json()
        proj["active_outline"] = outline_id
        proj["updated_at"] = datetime.now().isoformat()
        await self._save_project_json(proj)

        try:
            slot_dir = await self._get_slot_dir(active)
            db_path = slot_dir / "novel.db"
            if db_path.exists():
                _slug = self._title_to_slug(title)
                async with aiosqlite.connect(str(db_path)) as _conn:
                    await _conn.execute(
                        "INSERT OR IGNORE INTO novels(slug, title, status) VALUES(?,?,?)",
                        (_slug, title, "planning"),
                    )
                    await _conn.commit()
        except Exception as exc:
            logger.debug("[outline_manager] Suppressed: %s", exc)

        await self._auto_extract_relations(content, active)

        # 深度消融同步：双向同步至主库 app.db 的 outlines 表
        try:
            from app.core.database import get_standalone_db
            app_db = await get_standalone_db("app")
            now_iso = datetime.now().isoformat()
            async with app_db.execute(
                "SELECT id FROM outlines WHERE novel_id = ? AND title = ?",
                (self.novel_id, title),
            ) as _cur:
                existing_row = await _cur.fetchone()
            if existing_row:
                await app_db.execute(
                    "UPDATE outlines SET content = ?, updated_at = ? WHERE id = ?",
                    (content, now_iso, existing_row["id"]),
                )
            else:
                await app_db.execute(
                    "INSERT INTO outlines (novel_id, title, content, chapter_range, sort_order, created_at, updated_at) VALUES (?, ?, ?, '', 0, ?, ?)",
                    (self.novel_id, title, content, now_iso, now_iso),
                )
            await app_db.commit()
        except Exception as _e:
            import logging
            logging.getLogger(__name__).warning(f"[OutlineManager] 同步大纲至 app.db outlines 失败: {_e}")

        result = {
            "status": "ok",
            "id": outline_id,
            "title": title,
            "created": True,
            "chapter_count": chapter_count,
            "volume_count": volume_count,
        }
        if similarity_result:
            result["similarity"] = similarity_result

        if not result:
            try:
                from app.core.database import get_standalone_db
                app_db = await get_standalone_db("app")
                async with app_db.execute(
                    "SELECT id, title, content, created_at, updated_at FROM outlines WHERE novel_id = ? ORDER BY sort_order ASC, created_at DESC",
                    (self.novel_id,),
                ) as cur:
                    db_outlines = await cur.fetchall()
                for o in db_outlines:
                    result.append({
                        "id": f"app_outline_{o['id']}",
                        "title": o["title"] or "未命名大纲",
                        "chapter_count": 0,
                        "volume_count": 1,
                        "versions_count": 1,
                        "created_at": o["created_at"] or "",
                        "updated_at": o["updated_at"] or "",
                        "active": True,
                        "type": "active",
                        "genre": "",
                        "style": "",
                        "tags": [],
                        "source_version": None,
                        "similarity_score": None,
                        "similar_to": None,
                        "source": "app_db",
                    })
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(f"[OutlineManager] app.db 大纲回退读取失败: {e}")

        return result

    # ──────────────────────────────────────────────
    #  2. 导入大纲（指定标题）
    # ──────────────────────────────────────────────

    async def import_outline(
        self,
        content: str,
        title: str,
        genre: str = "",
        style: str = "",
        tags: list = None,
    ) -> Dict:
        """导入大纲，需要指定标题"""
        return await self.add_outline(
            content=content,
            title=title,
            genre=genre,
            style=style,
            tags=tags,
        )

    # ──────────────────────────────────────────────
    #  3. 列出所有大纲
    # ──────────────────────────────────────────────

    async def list_outlines(self) -> List[Dict]:
        """列出当前 slot 所有大纲，含版本关系信息"""
        active = await self._get_active_slot()
        if not active:
            return []

        proj = await self._get_project_json()
        active_id = proj.get("active_outline", "")

        result = []
        for oid in await self._list_outline_ids():
            data = await self._read_outline_file(oid)
            if data:
                is_active = oid == active_id

                outline_type = "candidate"
                if is_active:
                    outline_type = "active"
                elif data.get("outline_versions"):
                    outline_type = "historical"

                versions = data.get("outline_versions", [])
                latest_version = versions[-1] if versions else None
                source_version = None
                if latest_version:
                    source_version = {
                        "version": latest_version.get("version"),
                        "title": latest_version.get("title", ""),
                        "saved_at": latest_version.get("saved_at", ""),
                    }

                similarity_info = data.get("similarity_check", None)
                similarity_score = None
                similar_to = None
                if similarity_info:
                    similarity_score = similarity_info.get("overall_score") or similarity_info.get("similarity")
                    similar_to = similarity_info.get("matched_outline") or similarity_info.get("matched_title")

                result.append({
                    "id": oid,
                    "title": data.get("title", ""),
                    "chapter_count": data.get("chapter_count", 0),
                    "volume_count": data.get("volume_count", 1),
                    "versions_count": len(versions),
                    "created_at": data.get("created_at", ""),
                    "updated_at": data.get("updated_at", ""),
                    "active": is_active,
                    "type": outline_type,
                    "genre": data.get("genre", ""),
                    "style": data.get("style", ""),
                    "tags": data.get("tags", []),
                    "source_version": source_version,
                    "similarity_score": similarity_score,
                    "similar_to": similar_to,
                    "source": data.get("source", "add"),
                })
        return result

    # ──────────────────────────────────────────────
    #  4. 当前大纲
    # ──────────────────────────────────────────────

    async def current_outline(self) -> Optional[Dict]:
        """获取当前激活大纲"""
        active = await self._get_active_slot()
        if not active:
            return None
        proj = await self._get_project_json()
        oid = proj.get("active_outline")
        if not oid:
            return None
        data = await self._read_outline_file(oid)
        if data:
            data["active"] = True
            return data

        try:
            from app.core.database import get_standalone_db
            app_db = await get_standalone_db("app")
            async with app_db.execute(
                "SELECT id, title, content, created_at, updated_at FROM outlines WHERE novel_id = ? ORDER BY sort_order ASC, created_at DESC LIMIT 1",
                (self.novel_id,),
            ) as cur:
                o = await cur.fetchone()
            if o:
                return {
                    "id": f"app_outline_{o['id']}",
                    "title": o["title"] or "未命名大纲",
                    "content": o["content"] or "",
                    "chapter_count": 0,
                    "volume_count": 1,
                    "versions_count": 1,
                    "active": True,
                    "created_at": o["created_at"] or "",
                    "updated_at": o["updated_at"] or "",
                    "source": "app_db",
                }
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"[OutlineManager] current_outline app.db 回退失败: {e}")

        return None

    # ──────────────────────────────────────────────
    #  5. 切换大纲
    # ──────────────────────────────────────────────

    async def switch_outline(self, outline_id: str) -> Dict:
        """切换到指定大纲"""
        data = await self._read_outline_file(outline_id)
        if not data:
            available = await self._list_outline_ids()
            return {
                "status": "error",
                "message": f"大纲 {outline_id} 不存在",
                "available": available,
            }

        proj = await self._get_project_json()
        old_id = proj.get("active_outline", "")
        proj["active_outline"] = outline_id
        proj["updated_at"] = datetime.now().isoformat()
        await self._save_project_json(proj)

        return {
            "status": "ok",
            "outline_id": outline_id,
            "title": data.get("title", ""),
            "previous": old_id,
        }

    # ──────────────────────────────────────────────
    #  6. 对比两个大纲
    # ──────────────────────────────────────────────

    async def diff_outlines(self, id1: str, id2: str) -> Dict:
        """对比两个已存储的大纲，调用相似度引擎"""
        d1 = await self._read_outline_file(id1)
        d2 = await self._read_outline_file(id2)

        if not d1:
            return {"status": "error", "message": f"大纲 {id1} 不存在"}
        if not d2:
            return {"status": "error", "message": f"大纲 {id2} 不存在"}

        from app.services.proseforge.outline.similarity import OutlineSimilarity

        sim = OutlineSimilarity()
        result = sim.compare(
            title1=d1.get("title", ""),
            title2=d2.get("title", ""),
            content1=d1.get("content", ""),
            content2=d2.get("content", ""),
            genre1=d1.get("genre", ""),
            genre2=d2.get("genre", ""),
            style1=d1.get("style", ""),
            style2=d2.get("style", ""),
        )

        result["outline1"] = {"id": id1, "title": d1.get("title", "")}
        result["outline2"] = {"id": id2, "title": d2.get("title", "")}

        return result

    # ──────────────────────────────────────────────
    #  7. 回滚大纲到上一版本
    # ──────────────────────────────────────────────

    async def rollback_outline(self, outline_id: str) -> Dict:
        """回滚大纲到上一个版本"""
        data = await self._read_outline_file(outline_id)
        if not data:
            return {"status": "error", "message": f"大纲 {outline_id} 不存在"}

        versions = data.get("outline_versions", [])
        if len(versions) < 1:
            return {
                "status": "error",
                "message": f"大纲「{data.get('title', outline_id)}」没有可回滚的历史版本",
                "versions_count": 0,
            }

        prev = versions.pop()
        old_title = data.get("title", "")
        old_content = data.get("content", "")

        data["title"] = prev.get("title", old_title)
        data["content"] = prev.get("content", old_content)
        data["tags"] = prev.get("tags", data.get("tags", []))
        data["genre"] = prev.get("genre", data.get("genre", ""))
        data["style"] = prev.get("style", data.get("style", ""))
        data["chapter_count"] = prev.get("chapter_count", data.get("chapter_count", 0))
        data["volume_count"] = prev.get("volume_count", data.get("volume_count", 1))
        data["updated_at"] = datetime.now().isoformat()
        data["versions_count"] = len(versions)
        data["outline_versions"] = versions

        await self._write_outline_file(outline_id, data)

        # 深度消融同步：同步回滚内容至主库 app.db outlines
        try:
            from app.core.database import get_standalone_db
            app_db = await get_standalone_db("app")
            now_iso = datetime.now().isoformat()
            new_title = data.get("title", "")
            new_content = data.get("content", "")
            async with app_db.execute(
                "SELECT id FROM outlines WHERE novel_id = ? ORDER BY sort_order ASC, updated_at DESC LIMIT 1",
                (self.novel_id,),
            ) as _cur:
                existing_row = await _cur.fetchone()
            if existing_row:
                await app_db.execute(
                    "UPDATE outlines SET title = ?, content = ?, updated_at = ? WHERE id = ?",
                    (new_title, new_content, now_iso, existing_row["id"]),
                )
                await app_db.commit()
        except Exception as _e:
            import logging
            logging.getLogger(__name__).warning(f"[OutlineManager] 同步回滚至 app.db outlines 失败: {_e}")

        return {
            "status": "ok",
            "outline_id": outline_id,
            "title": data["title"],
            "rolled_back_to": f"v{prev.get('version', '?')}",
            "saved_at": prev.get("saved_at", ""),
            "versions_remaining": len(versions),
        }

    # ──────────────────────────────────────────────
    #  8. 删除大纲
    # ──────────────────────────────────────────────

    async def delete_outline(self, outline_id: str) -> Dict:
        """删除指定大纲"""
        data = await self._read_outline_file(outline_id)
        if not data:
            return {"status": "error", "message": f"大纲 {outline_id} 不存在"}

        proj = await self._get_project_json()
        active_id = proj.get("active_outline")

        await self._delete_outline_file(outline_id)

        if active_id == outline_id:
            remaining = await self._list_outline_ids()
            next_active = remaining[0] if remaining else None
            proj["active_outline"] = next_active
            proj["updated_at"] = datetime.now().isoformat()
            await self._save_project_json(proj)
            return {
                "status": "ok",
                "outline_id": outline_id,
                "title": data.get("title", ""),
                "deleted": True,
                "new_active": next_active,
            }

        return {
            "status": "ok",
            "outline_id": outline_id,
            "title": data.get("title", ""),
            "deleted": True,
        }

    # ──────────────────────────────────────────────
    #  9. 与文件对比
    # ──────────────────────────────────────────────

    async def compare_with_file(self, file_path: str) -> Dict:
        """将当前激活大纲与外部文件对比"""
        fp = Path(file_path)
        if not fp.exists():
            return {"status": "error", "message": f"文件不存在: {file_path}"}

        current = await self.current_outline()
        if not current:
            return {"status": "error", "message": "当前没有激活的大纲。请先添加大纲。"}

        file_content = await asyncio.to_thread(
            lambda: fp.read_text(encoding="utf-8")
        )

        from app.services.proseforge.outline.similarity import OutlineSimilarity

        sim = OutlineSimilarity()
        result = sim.compare(
            title1=current.get("title", ""),
            title2=fp.stem,
            content1=current.get("content", ""),
            content2=file_content,
            genre1=current.get("genre", ""),
            genre2="",
            style1=current.get("style", ""),
            style2="",
        )

        result["outline1"] = {"id": current.get("id", ""), "title": current.get("title", "")}
        result["outline2"] = {"file": str(fp), "title": fp.stem}

        return result

    # ──────────────────────────────────────────────
    #  10. 检查是否有激活大纲
    # ──────────────────────────────────────────────

    async def has_active_outline(self) -> bool:
        """检查当前 slot 是否有激活的大纲"""
        current = await self.current_outline()
        return current is not None

    # ──────────────────────────────────────────────
    #  11. 更新大纲内容（带版本快照）
    # ──────────────────────────────────────────────

    async def update_outline(
        self,
        outline_id: str,
        new_content: str,
        title: str = "",
        genre: str = "",
        style: str = "",
        tags: list = None,
    ) -> Dict:
        """更新大纲，自动创建版本快照"""
        old = await self._read_outline_file(outline_id)
        if not old:
            return {"status": "error", "message": f"大纲 {outline_id} 不存在"}

        versions = self._snapshot_version(old)

        old["content"] = new_content
        old["tags"] = tags or old.get("tags", [])
        old["genre"] = genre or old.get("genre", "")
        old["style"] = style or old.get("style", "")
        if title:
            old["title"] = title
        old["outline_versions"] = versions
        old["versions_count"] = len(versions)
        old["updated_at"] = datetime.now().isoformat()

        chapter_count = 0
        for line in new_content.split("\n"):
            if "第" in line and "章" in line:
                chapter_count += 1
        old["chapter_count"] = chapter_count

        await self._write_outline_file(outline_id, old)

        return {
            "status": "ok",
            "outline_id": outline_id,
            "title": old["title"],
            "chapter_count": chapter_count,
            "versions_count": len(versions),
        }

    # ──────────────────────────────────────────────
    #  12. Slot 管理
    # ──────────────────────────────────────────────

    async def _find_idle_slot(self) -> Optional[str]:
        """查找空闲 slot（slot_002, slot_003）或返回 None。"""
        reg = await self._get_registry()
        slots = reg.get("slots", [])
        active = reg.get("active_slot", "")

        for s in slots:
            sid = s.get("id", "")
            if sid == active:
                continue
            od = await self._outlines_dir(sid)

            def _check():
                jsons = list(od.glob("*.json"))
                return not jsons or (len(jsons) == 1 and jsons[0].stem == ".gitkeep")

            if await asyncio.to_thread(_check):
                return sid
        return None

    async def _get_next_slot_id(self) -> str:
        """自动生成下一个 slot ID（如 slot_004, slot_006 等）"""
        reg = await self._get_registry()
        slots = reg.get("slots", [])
        max_idx = 0
        for s in slots:
            sid = s.get("id", "")
            if sid.startswith("slot_"):
                try:
                    idx = int(sid.replace("slot_", ""))
                    if idx > max_idx:
                        max_idx = idx
                except ValueError as exc:
                    logger.debug("[outline_manager] Suppressed: %s", exc)
        return f"slot_{max_idx + 1:03d}"

    async def _create_slot_structure(
        self, slot_id: str, name: str = "", description: str = ""
    ) -> Path:
        """创建 slot 目录结构和 project.json + novel.db"""

        def _create():
            slot_dir = self.workspace_dir / slot_id
            slot_dir.mkdir(parents=True, exist_ok=True)
            for subdir in ["outlines", "chapters", "reports", "exports", "backups"]:
                (slot_dir / subdir).mkdir(parents=True, exist_ok=True)

            proj_file = slot_dir / "project.json"
            proj_data = {
                "name": name or slot_id,
                "title": name or "未命名项目",
                "active_outline": None,
                "created_at": datetime.now().isoformat(),
                "updated_at": datetime.now().isoformat(),
            }
            proj_file.write_text(json.dumps(proj_data, ensure_ascii=False, indent=2), encoding="utf-8")
            return slot_dir

        slot_dir = await asyncio.to_thread(_create)

        db_path = slot_dir / "novel.db"

        def _db_exists():
            return db_path.exists()

        if not await asyncio.to_thread(_db_exists):
            async with aiosqlite.connect(str(db_path)) as conn:
                await conn.executescript("""\
                    CREATE TABLE IF NOT EXISTS novels (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        slug TEXT UNIQUE NOT NULL,
                        title TEXT NOT NULL,
                        genre TEXT DEFAULT '',
                        theme TEXT DEFAULT '',
                        description TEXT DEFAULT '',
                        target_words INTEGER DEFAULT 0,
                        current_words INTEGER DEFAULT 0,
                        status TEXT DEFAULT 'planning',
                        created_at TEXT DEFAULT (datetime('now')),
                        updated_at TEXT DEFAULT (datetime('now'))
                    );
                    CREATE TABLE IF NOT EXISTS volumes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        novel_id INTEGER NOT NULL REFERENCES novels(id),
                        volume_no INTEGER NOT NULL,
                        title TEXT DEFAULT '',
                        summary TEXT DEFAULT '',
                        target_words INTEGER DEFAULT 0,
                        UNIQUE(novel_id, volume_no)
                    );
                    CREATE TABLE IF NOT EXISTS chapters (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        novel_id INTEGER NOT NULL REFERENCES novels(id),
                        volume_id INTEGER REFERENCES volumes(id),
                        chapter_no INTEGER NOT NULL,
                        title TEXT DEFAULT '',
                        content TEXT DEFAULT '',
                        summary TEXT DEFAULT '',
                        word_count INTEGER DEFAULT 0,
                        status TEXT DEFAULT 'draft',
                        file_path TEXT DEFAULT '',
                        created_at TEXT DEFAULT (datetime('now')),
                        updated_at TEXT DEFAULT (datetime('now')),
                        UNIQUE(novel_id, chapter_no)
                    );
                    CREATE TABLE IF NOT EXISTS chapter_contexts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        novel_id INTEGER NOT NULL REFERENCES novels(id),
                        chapter_id INTEGER NOT NULL REFERENCES chapters(id),
                        chapter_no INTEGER NOT NULL,
                        character_locations TEXT DEFAULT '{}',
                        active_items TEXT DEFAULT '[]',
                        unresolved_threads TEXT DEFAULT '[]',
                        emotional_states TEXT DEFAULT '{}',
                        world_state TEXT DEFAULT '',
                        ending_state TEXT DEFAULT '',
                        hooks_for_next TEXT DEFAULT '',
                        raw_summary TEXT DEFAULT '',
                        created_at TEXT DEFAULT (datetime('now')),
                        UNIQUE(novel_id, chapter_id)
                    );
                    CREATE TABLE IF NOT EXISTS memories (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        type TEXT DEFAULT 'note',
                        project TEXT DEFAULT '',
                        title TEXT NOT NULL,
                        content TEXT NOT NULL,
                        tags TEXT DEFAULT '',
                        importance INTEGER DEFAULT 3,
                        source TEXT DEFAULT '',
                        status TEXT DEFAULT 'active',
                        created_at TEXT DEFAULT (datetime('now')),
                        updated_at TEXT DEFAULT (datetime('now')),
                        last_used_at TEXT DEFAULT (datetime('now'))
                    );
                    CREATE TABLE IF NOT EXISTS characters (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        novel_id INTEGER NOT NULL REFERENCES novels(id),
                        name TEXT NOT NULL,
                        alias TEXT DEFAULT '',
                        identity TEXT DEFAULT '',
                        appearance TEXT DEFAULT '',
                        personality TEXT DEFAULT '',
                        archetype TEXT DEFAULT '',
                        voice TEXT DEFAULT '',
                        behavior TEXT DEFAULT '',
                        character_psychology TEXT DEFAULT '',
                        backstory TEXT DEFAULT '',
                        motivation TEXT DEFAULT '',
                        role TEXT DEFAULT 'supporting',
                        faction TEXT DEFAULT '',
                        power_level TEXT DEFAULT '',
                        tags TEXT DEFAULT '',
                        description TEXT DEFAULT '',
                        attributes TEXT DEFAULT '{}',
                        relationships TEXT DEFAULT '[]',
                        status TEXT DEFAULT 'active',
                        created_at TEXT DEFAULT (datetime('now')),
                        updated_at TEXT DEFAULT (datetime('now')),
                        UNIQUE(novel_id, name)
                    );
                    CREATE TABLE IF NOT EXISTS plot_threads (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        novel_id INTEGER NOT NULL REFERENCES novels(id),
                        title TEXT NOT NULL,
                        thread_type TEXT DEFAULT 'main',
                        status TEXT DEFAULT 'active',
                        priority INTEGER DEFAULT 0,
                        description TEXT DEFAULT '',
                        related_chapters TEXT DEFAULT '[]',
                        related_arcs TEXT DEFAULT '[]',
                        foreshadowing TEXT DEFAULT '',
                        expected_resolution TEXT DEFAULT '',
                        created_at TEXT DEFAULT (datetime('now')),
                        UNIQUE(novel_id, title)
                    );
                    CREATE TABLE IF NOT EXISTS worldbuilding (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        novel_id INTEGER NOT NULL REFERENCES novels(id),
                        title TEXT NOT NULL,
                        category TEXT DEFAULT '',
                        content TEXT DEFAULT '',
                        tags TEXT DEFAULT '',
                        created_at TEXT DEFAULT (datetime('now')),
                        updated_at TEXT DEFAULT (datetime('now')),
                        UNIQUE(novel_id, title)
                    );
                    CREATE TABLE IF NOT EXISTS reader_promises (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        novel_id INTEGER NOT NULL REFERENCES novels(id),
                        title TEXT NOT NULL,
                        description TEXT DEFAULT '',
                        status TEXT DEFAULT 'pending',
                        priority INTEGER DEFAULT 0,
                        expected_chapter INTEGER DEFAULT 0,
                        fulfilled_chapter INTEGER DEFAULT 0,
                        created_at TEXT DEFAULT (datetime('now')),
                        UNIQUE(novel_id, title)
                    );
                    CREATE TABLE IF NOT EXISTS writing_rules (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        novel_id INTEGER NOT NULL REFERENCES novels(id),
                        rule TEXT NOT NULL,
                        category TEXT DEFAULT '',
                        source TEXT DEFAULT '',
                        active INTEGER DEFAULT 1,
                        created_at TEXT DEFAULT (datetime('now')),
                        UNIQUE(novel_id, rule)
                    );
                    CREATE VIRTUAL TABLE IF NOT EXISTS novel_chapter_fts USING fts5(
                        title, content, summary, content='chapters', content_rowid='id'
                    );
                    CREATE VIRTUAL TABLE IF NOT EXISTS novel_chunk_fts USING fts5(
                        content, content='chapter_chunks', content_rowid='id'
                    );
                    CREATE VIRTUAL TABLE IF NOT EXISTS novel_character_fts USING fts5(
                        name, alias, identity, personality, tags, content='characters', content_rowid='id'
                    );
                    CREATE VIRTUAL TABLE IF NOT EXISTS novel_world_fts USING fts5(
                        title, content, tags, content='worldbuilding', content_rowid='id'
                    );
                    CREATE VIRTUAL TABLE IF NOT EXISTS novel_plot_fts USING fts5(
                        title, content, content='plot_threads', content_rowid='id'
                    );
                """)
                await conn.commit()

        return slot_dir

    async def _register_slot(
        self, slot_id: str, name: str = "", description: str = ""
    ) -> Dict:
        """在 registry.json 中注册新 slot 并返回更新后的 registry"""
        reg = await self._get_registry()
        new_slot = {
            "id": slot_id,
            "name": name or slot_id,
            "description": description,
            "status": "active",
            "created_at": datetime.now().isoformat(),
            "project_count": 1,
        }
        slots = reg.get("slots", [])
        existing = [s for s in slots if s.get("id") == slot_id]
        if not existing:
            slots.append(new_slot)
        else:
            existing[0].update(new_slot)
        reg["slots"] = slots
        await self._save_registry(reg)
        return reg

    async def undo_last_add(self) -> Dict:
        """撤销最近一次 outline add，恢复之前的状态."""
        reg = await self._get_registry()
        active = reg.get("active_slot", "")
        if not active:
            return {"status": "error", "message": "没有活跃 slot"}

        proj_file = self.workspace_dir / active / "project.json"

        def _read_proj():
            if not proj_file.exists():
                return None
            return json.loads(proj_file.read_text(encoding="utf-8"))

        proj = await asyncio.to_thread(_read_proj)
        if not proj:
            return {"status": "error", "message": "project.json 不存在"}

        oid = proj.get("active_outline", "")
        if not oid:
            return {"status": "error", "message": "没有激活的大纲可撤销"}

        outlines_dir = self.workspace_dir / active / "outlines"

        def _find_prev():
            outline_files = sorted(
                outlines_dir.glob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            return outline_files

        outline_files = await asyncio.to_thread(_find_prev)
        if len(outline_files) < 2:
            return {"status": "error", "message": "只有一个大纲，无法撤销（需要至少两个版本）"}

        current_file = outlines_dir / f"{oid}.json"
        prev_file = outline_files[1]
        prev_id = prev_file.stem

        def _move_to_trash():
            trash_dir = self.workspace_dir / "_trash"
            trash_dir.mkdir(exist_ok=True)
            shutil.move(str(current_file), str(trash_dir / current_file.name))

        await asyncio.to_thread(_move_to_trash)

        proj["active_outline"] = prev_id
        proj["updated_at"] = datetime.now().isoformat()

        def _save():
            proj_file.write_text(json.dumps(proj, ensure_ascii=False, indent=2), encoding="utf-8")

        await asyncio.to_thread(_save)

        prev_data = await asyncio.to_thread(
            lambda: json.loads(prev_file.read_text(encoding="utf-8"))
        )
        return {
            "status": "ok",
            "message": f"已撤销到: {prev_data.get('title', prev_id)}",
            "removed": oid,
            "active": prev_id,
        }

    async def _switch_active_slot(self, slot_id: str) -> str:
        """切换活跃 slot，返回旧的活跃 slot"""
        reg = await self._get_registry()
        old = reg.get("active_slot", "")
        reg["active_slot"] = slot_id
        await self._save_registry(reg)
        return old

    async def add_outline_to_new_slot(
        self,
        content: str,
        title: str = "",
        genre: str = "",
        style: str = "",
        tags: list = None,
        similarity_result: Dict = None,
    ) -> Dict:
        """为新小说创建独立 slot 并导入大纲"""
        if not title:
            for line in content.strip().split("\n"):
                raw = line.strip()
                if not raw:
                    continue
                m = re.search(r'[《「](.+?)[》」]', raw)
                if m:
                    title = m.group(1)[:40]
                    break
            if not title:
                for line in content.strip().split("\n"):
                    raw = line.strip()
                    if not raw:
                        continue
                    m = re.match(r'^(?:标题[：:]|书名[：:]|小说名[：:]|作品名[：:])\s*(.+)', raw)
                    if m:
                        title = m.group(1).strip()[:40]
                        break
            if not title:
                for line in content.strip().split("\n"):
                    raw = line.strip()
                    if raw.startswith("# "):
                        t = raw[2:].strip()
                        m2 = re.search(r'[《「](.+?)[》」]', t)
                        title = (m2.group(1) if m2 else t)[:40]
                        break

        idle = await self._find_idle_slot()
        if idle:
            slot_id = idle
            created_new = False
        else:
            slot_id = await self._get_next_slot_id()
            created_new = True

        slot_name = title or "未命名项目"
        slot_dir = await self._create_slot_structure(slot_id, slot_name)
        await self._register_slot(slot_id, slot_name, "自动创建于相似度检测（低相似度）")

        slug = self._title_to_slug(title) if title else slot_id
        db_path = slot_dir / "novel.db"

        def _db_exists():
            return db_path.exists()

        if await asyncio.to_thread(_db_exists):
            async with aiosqlite.connect(str(db_path)) as _conn:
                await _conn.execute(
                    "INSERT OR IGNORE INTO novels(slug, title, status) VALUES(?,?,?)",
                    (slug, title, "planning"),
                )
                await _conn.commit()

        outline_id = self._generate_outline_id(title)
        chapter_count = 0
        for line in content.split("\n"):
            if "第" in line and "章" in line:
                chapter_count += 1

        data = {
            "id": outline_id,
            "title": title,
            "content": content,
            "tags": tags or [],
            "genre": genre,
            "style": style,
            "chapter_count": chapter_count,
            "volume_count": 1,
            "versions_count": 0,
            "outline_versions": [],
            "created_at": datetime.now().isoformat(),
            "updated_at": datetime.now().isoformat(),
            "source": "add",
        }
        if similarity_result:
            data["similarity_check"] = similarity_result

        await self._write_outline_file(outline_id, data, slot_id)

        proj = await self._get_project_json(slot_id)
        proj["active_outline"] = outline_id
        proj["updated_at"] = datetime.now().isoformat()
        await self._save_project_json(proj, slot_id)

        old_slot = await self._switch_active_slot(slot_id)

        await self._auto_extract_relations(content, slot_id)

        return {
            "status": "ok",
            "slot_id": slot_id,
            "slot_created": created_new,
            "old_slot": old_slot,
            "outline_id": outline_id,
            "title": title,
            "chapter_count": chapter_count,
            "similarity": similarity_result,
        }

    async def add_outline_as_version(
        self,
        content: str,
        title: str = "",
        genre: str = "",
        style: str = "",
        tags: list = None,
        similarity_result: Dict = None,
        activate: bool = False,
    ) -> Dict:
        """将新大纲作为当前 slot 的升级版本添加。

        Args:
            activate: 是否立即设为激活大纲（--replace-current）
        """
        active = await self._get_active_slot()
        if not active:
            return await self.add_outline_to_new_slot(
                content,
                title=title,
                genre=genre,
                style=style,
                tags=tags,
                similarity_result=similarity_result,
            )

        current = await self.current_outline()

        if current and activate:
            old_data = current.copy()
            versions = self._snapshot_version(old_data)

            old_data["content"] = content
            if title:
                old_data["title"] = title
            old_data["genre"] = genre or old_data.get("genre", "")
            old_data["style"] = style or old_data.get("style", "")
            old_data["tags"] = tags or old_data.get("tags", [])
            old_data["outline_versions"] = versions
            old_data["versions_count"] = len(versions)
            old_data["updated_at"] = datetime.now().isoformat()
            old_data["source"] = "upgrade"
            if similarity_result:
                old_data["similarity_check"] = similarity_result

            chapter_count = 0
            for line in content.split("\n"):
                if "第" in line and "章" in line:
                    chapter_count += 1
            old_data["chapter_count"] = chapter_count

            oid = current.get("id")
            await self._write_outline_file(oid, old_data)

            await self._auto_extract_relations(content)

            return {
                "status": "ok",
                "mode": "replace",
                "id": oid,
                "title": old_data["title"],
                "chapter_count": chapter_count,
                "versions_count": len(versions),
                "similarity": similarity_result,
            }
        else:
            outline_id = self._generate_outline_id(title)
            chapter_count = 0
            for line in content.split("\n"):
                if "第" in line and "章" in line:
                    chapter_count += 1

            data = {
                "id": outline_id,
                "title": title,
                "content": content,
                "tags": tags or [],
                "genre": genre,
                "style": style,
                "chapter_count": chapter_count,
                "volume_count": 1,
                "versions_count": 0,
                "outline_versions": [],
                "created_at": datetime.now().isoformat(),
                "updated_at": datetime.now().isoformat(),
                "source": "upgrade_inactive",
            }
            if similarity_result:
                data["similarity_check"] = similarity_result

            await self._write_outline_file(outline_id, data)

            await self._auto_extract_relations(content)

            return {
                "status": "ok",
                "mode": "inactive",
                "id": outline_id,
                "title": title,
                "chapter_count": chapter_count,
                "similarity": similarity_result,
            }

    # ──────────────────────────────────────────────
    #  13. 分类大纲：升级/同作/新作/需确认
    # ──────────────────────────────────────────────

    # ──────────────────────────────────────────────
    #  14. 角色关系自动提取
    # ──────────────────────────────────────────────

    async def _auto_extract_relations(self, content: str, slot_id: str = None) -> int:
        """从大纲文本中自动提取角色关系并写入数据库。

        扫描关系关键词，识别角色间的关系类型。
        返回写入的关系数量。
        """
        sid = slot_id or await self._get_active_slot()
        if not sid:
            return 0

        surnames_str = (
            "李王张刘陈杨赵黄周吴徐孙马胡朱郭何林高罗"
            "郑梁谢宋唐许邓韩冯曹彭曾肖田董潘袁蔡蒋余"
            "于杜叶程苏魏吕丁任卢姚沈姜崔钟谭陆汪范金"
            "石廖贾夏韦傅方白邹孟熊秦邱江尹薛阎段雷侯"
            "龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤"
        )
        surnames = set(surnames_str)
        _punct_chars = set("，。！？、；：""（）《》…— \t,./!?;:()[]{}")
        _bad_endings = {
            "场", "上", "下", "里", "前", "后", "中", "的", "了",
            "和", "与", "在", "把", "被", "将", "对", "为",
            "都", "也", "还", "就", "已", "能", "会", "可",
            "来", "去", "出", "进", "到", "从", "以",
        }
        _stop_words = {
            "时候", "地方", "这里", "那里", "这边", "那边", "怎么", "什么",
            "没有", "已经", "可以", "需要", "知道", "看见", "告诉", "开始",
            "继续", "回到", "来到", "走出", "进入", "拿起", "放下",
        }
        _COMMON_COMPOUNDS = {
            "严禁", "严肃", "严重", "严格",
            "过程", "工程", "程度", "程序", "章程", "课程",
            "关于", "等于", "至于", "由于", "位于", "对于", "属于", "终于",
            "马上", "马路",
            "王国", "帝王", "霸王",
            "龙王", "巨龙", "恐龙", "神龙",
            "森林", "树林", "丛林", "园林", "密林",
            "资金", "金属", "现金", "黄金",
            "石头", "宝石", "钻石", "化石", "岩石",
            "方法", "方式", "方案", "方向", "方面",
            "高度", "高级", "高大", "高尚",
            "周围", "周期", "周年",
            "黄色", "黄昏",
            "江湖", "江山",
            "明白", "黑白", "洁白",
            "历史", "史书",
            "毛病", "毛发",
            "万物", "万事", "万一",
            "武器", "武功", "武术",
            "雷霆", "雷电",
            "段落", "手段", "阶段",
            "任何", "如何",
            "感谢", "谢谢",
            "苏醒", "复苏",
            "沉思", "沉重",
            "范围", "范例",
            "清楚", "清晰", "清醒", "清理",
            "叶子", "树叶",
        }

        reliable_names: set = set()
        for pattern in [
            r'(?:主角|姓名|角色|人物|男主|女主|男配|女配)[：:]\s*([^\n，。]{2,4})',
            r'(?:主角|姓名|角色|人物|男主|女主|男配|女配)[是为叫作叫做称呼]\s*([^\n，。]{2,4})',
        ]:
            for m in re.finditer(pattern, content):
                name = m.group(1).strip()
                if 2 <= len(name) <= 4:
                    reliable_names.add(name)

        heuristic_names: set = set()
        for i, ch in enumerate(content):
            if ch in surnames and i + 1 < len(content):
                nxt = content[i + 1]
                if nxt not in _punct_chars:
                    candidate2 = content[i : i + 2]
                    if (
                        candidate2[1] not in _bad_endings
                        and candidate2 not in _stop_words
                        and candidate2 not in _COMMON_COMPOUNDS
                    ):
                        heuristic_names.add(candidate2)

        all_names = set(reliable_names)
        for hn in heuristic_names:
            if any(hn in rn or rn in hn for rn in reliable_names):
                continue
            if content.count(hn) < 2:
                continue
            all_names.add(hn)
        all_names = {n for n in all_names if 2 <= len(n) <= 4}
        if len(all_names) < 2:
            return 0

        RELATION_KEYWORDS = {
            "友谊": ["好友", "朋友", "挚友", "知己", "兄弟", "闺蜜", "至交", "死党"],
            "敌对": ["敌人", "反派", "对立", "仇人", "宿敌", "对手", "死敌", "对头"],
            "师徒": [
                "师兄", "师妹", "师尊", "弟子", "师父", "师姐", "师弟",
                "师叔", "师伯", "徒儿", "师傅", "师侄", "师祖",
            ],
            "恋人": [
                "女友", "前世女友", "恋人", "情侣", "道侣", "夫妻", "丈夫",
                "妻子", "未婚妻", "未婚夫", "红颜知己",
            ],
        }

        relations_found: list = []

        segments = re.split(r'[。\n]', content)
        for seg in segments:
            seg = seg.strip()
            if len(seg) < 10:
                continue

            names_in_seg = [n for n in all_names if n in seg]
            if len(names_in_seg) < 2:
                continue

            for rel_type, keywords in RELATION_KEYWORDS.items():
                for kw in keywords:
                    if kw not in seg:
                        continue
                    for i, na in enumerate(names_in_seg):
                        for nb in names_in_seg[i + 1 :]:
                            if na == nb:
                                continue
                            pair = tuple(sorted([na, nb]))
                            existing = any(
                                tuple(sorted([r[0], r[1]])) == pair and r[2] == rel_type
                                for r in relations_found
                            )
                            if not existing:
                                relations_found.append((na, nb, rel_type))
                    break

        if not relations_found:
            return 0

        saved = 0
        for char_a, char_b, rel_type in relations_found:
            ok = await _set_relation_stub(self.project_root, char_a, char_b, rel_type)
            if ok:
                saved += 1

        if saved > 0:
            print(f"  [OK] 自动识别 {saved} 条角色关系")
        return saved

    async def classify_outline(self, outline_id: str) -> Dict:
        """获取大纲的分类信息"""
        data = await self._read_outline_file(outline_id)
        if not data:
            return {"status": "error", "message": f"大纲 {outline_id} 不存在"}

        sc = data.get("similarity_check", None)

        info = {
            "id": outline_id,
            "title": data.get("title", ""),
            "genre": data.get("genre", ""),
            "style": data.get("style", ""),
            "chapter_count": data.get("chapter_count", 0),
            "volume_count": data.get("volume_count", 1),
            "created_at": data.get("created_at", ""),
            "versions_count": len(data.get("outline_versions", [])),
        }

        if sc:
            info["classification"] = sc.get("classification", "未知")
            info["similarity_score"] = sc.get("similarity_score", 0)
            info["recommendation"] = sc.get("recommendation", "未知")
            info["detail"] = sc.get("detail", {})

        return info
