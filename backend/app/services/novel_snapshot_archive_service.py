"""
novel_snapshot_archive_service.py
作品全维度零中断热快照归档与完整性校验自愈服务（极端容灾体系 K.1 & K.2）

支持将指定小说全要素资产一键归档为标准的 .lzhbook 文件：
1. 元数据与规范清单（manifest.json，包含软件版本、作品摘要、各模块条数统计与散列映射）
2. 全维度关系拓扑与数据包（data.json：含作品、正文章节、大纲、人物档案、角色关系、伏笔、因果链）
3. 纯文本可读章节流（chapters/chapter_0001.txt ...，无特定软件环境下任意记事本可直接阅读）
4. 本地静态多模态资产（assets/cover.*，封面图片等）
5. 全文件散列防篡改自检（checksum.sha256，标准 sha256sum 散列清单）
6. 完整性自检校验与损坏自愈降级恢复机制（verify_archive & restore_archive）
"""

import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core import locality
from app.core.config import settings
from app.core.database import get_standalone_db
from app.reader_v2.services import export_path_service as eps

logger = logging.getLogger(__name__)

ARCHIVE_FORMAT_VERSION = "2.0.0"
MAX_ARCHIVE_UNCOMPRESSED_SIZE = 500 * 1024 * 1024  # 500MB 防 Zip 炸弹安全阈值


def _compute_sha256(data: bytes) -> str:
    """计算字节流的 SHA256 十六进制摘要。"""
    hasher = hashlib.sha256()
    hasher.update(data)
    return hasher.hexdigest()


def _safe_filename(name: str) -> str:
    """将字符串转换为跨平台安全的文件名。"""
    cleaned = re.sub(r'[\\/*?:"<>|]', "", name).strip()
    return cleaned or "untitled"


class NovelSnapshotArchiveService:
    """作品全维度热快照归档与容灾恢复服务"""

    @classmethod
    async def archive(
        cls,
        novel_id: str,
        output_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """对指定作品执行全维度一致性热快照归档，生成 .lzhbook 包。"""
        clean_id = str(novel_id).replace("bridge-", "") if str(novel_id).startswith("bridge-") else str(novel_id)
        bridge_id = f"bridge-{clean_id}"
        id_candidates = (str(novel_id), clean_id, bridge_id)

        db = await get_standalone_db()
        try:
            # 1. 查询作品核心元数据（兼容 bridge- 与纯数字 ID，按实际表列动态读取避免缺列 500）
            cur = await db.execute(
                """SELECT * FROM novels WHERE id IN (?, ?, ?) ORDER BY id ASC LIMIT 1""",
                id_candidates,
            )
            novel_row = await cur.fetchone()
            if not novel_row:
                raise ValueError(f"小说不存在 (ID: {novel_id})")
            novel_cols = [d[0] for d in (cur.description or [])]
            novel_map = dict(zip(novel_cols, novel_row))

            novel_data = {
                "id": str(novel_map.get("id") or novel_id),
                "title": novel_map.get("title") or "未命名作品",
                "description": novel_map.get("description") or "",
                "genre": novel_map.get("genre") or "小说",
                "tags": cls._safe_json_parse(novel_map.get("tags"), []),
                "status": novel_map.get("status") or "draft",
                "word_count": novel_map.get("word_count") or 0,
                "author": novel_map.get("author") or "佚名",
                "cover_url": novel_map.get("cover_url") or "",
                "settings": cls._safe_json_parse(novel_map.get("settings"), {}),
                "created_at": novel_map.get("created_at") or datetime.now().isoformat(),
                "updated_at": novel_map.get("updated_at") or datetime.now().isoformat(),
            }

            # 2. 查询章节列表
            cur = await db.execute(
                """SELECT id, title, content, chapter_number, word_count, status, created_at, updated_at
                   FROM chapters WHERE novel_id IN (?, ?, ?)
                   ORDER BY chapter_number ASC, id ASC""",
                id_candidates,
            )
            chapter_rows = await cur.fetchall()
            chapters_data = []
            for r in chapter_rows:
                chapters_data.append({
                    "id": r[0],
                    "title": r[1] or f"第{r[3]}章",
                    "content": r[2] or "",
                    "chapter_number": r[3] or 1,
                    "word_count": r[4] or len(r[2] or ""),
                    "status": r[5] or "draft",
                    "created_at": r[6] or datetime.now().isoformat(),
                    "updated_at": r[7] or datetime.now().isoformat(),
                })

            # 3. 容错采集衍生创作资产（大纲、人物、关系、伏笔、因果链）
            outlines_data = await cls._fetch_table_safe(
                db,
                "SELECT id, title, description, order_num, status, target_words, chapter_number, act_number FROM outlines WHERE novel_id IN (?, ?, ?) ORDER BY order_num ASC",
                id_candidates,
                ["id", "title", "description", "order_num", "status", "target_words", "chapter_number", "act_number"],
            )

            characters_data = await cls._fetch_table_safe(
                db,
                "SELECT id, name, role, description, personality, appearance, background, avatar_url FROM characters WHERE novel_id IN (?, ?, ?)",
                id_candidates,
                ["id", "name", "role", "description", "personality", "appearance", "background", "avatar_url"],
            )

            relations_data = await cls._fetch_table_safe(
                db,
                "SELECT id, source_character_id, target_character_id, relation_type, description, strength FROM character_relations WHERE novel_id IN (?, ?, ?)",
                id_candidates,
                ["id", "source_character_id", "target_character_id", "relation_type", "description", "strength"],
            )

            foreshadowings_data = await cls._fetch_table_safe(
                db,
                "SELECT id, title, content, planted_chapter, resolved_chapter, status FROM foreshadowings WHERE novel_id IN (?, ?, ?)",
                id_candidates,
                ["id", "title", "content", "planted_chapter", "resolved_chapter", "status"],
            )

            causality_data = await cls._fetch_table_safe(
                db,
                "SELECT id, cause, effect, trigger_condition, chapter_id, status FROM causality_chains WHERE novel_id IN (?, ?, ?)",
                id_candidates,
                ["id", "cause", "effect", "trigger_condition", "chapter_id", "status"],
            )
        finally:
            await db.close()

        # 4. 组装全量数据包 data.json
        full_payload = {
            "schema_version": ARCHIVE_FORMAT_VERSION,
            "novel": novel_data,
            "chapters": chapters_data,
            "outlines": outlines_data,
            "characters": characters_data,
            "character_relations": relations_data,
            "foreshadowings": foreshadowings_data,
            "causality_chains": causality_data,
        }

        # 5. 在临时目录中构建归档目录结构并生成各资产文件
        temp_dir = Path(tempfile.mkdtemp(prefix="lzh_archive_", dir=str(locality.tmp_dir())))
        try:
            # 5.1 写入 data.json
            data_json_bytes = json.dumps(full_payload, ensure_ascii=False, indent=2).encode("utf-8")
            data_json_path = temp_dir / "data.json"
            data_json_path.write_bytes(data_json_bytes)

            # 5.2 写入纯文本章节 chapters/chapter_0001.txt
            chapters_dir = temp_dir / "chapters"
            chapters_dir.mkdir(parents=True, exist_ok=True)
            for ch in chapters_data:
                c_num = ch["chapter_number"]
                c_filename = f"chapter_{c_num:04d}.txt"
                c_content = f"# {ch['title']}\n\n{ch['content']}"
                (chapters_dir / c_filename).write_text(c_content, encoding="utf-8")

            # 5.3 采集封面等资源 assets/
            assets_dir = temp_dir / "assets"
            assets_dir.mkdir(parents=True, exist_ok=True)
            cover_ext = None
            upload_dir = settings.data_path / "uploads"
            if upload_dir.exists():
                for ext in ("png", "jpg", "jpeg", "webp"):
                    cand = upload_dir / f"cover_{novel_id}.{ext}"
                    if cand.exists() and cand.is_file():
                        shutil.copy2(cand, assets_dir / f"cover.{ext}")
                        cover_ext = ext
                        break

            # 5.4 遍历所有非元数据文件并计算 SHA256 摘要
            checksum_lines = []
            files_manifest = []
            for file_path in sorted(temp_dir.rglob("*")):
                if file_path.is_file():
                    rel_path = file_path.relative_to(temp_dir).as_posix()
                    file_bytes = file_path.read_bytes()
                    sha = _compute_sha256(file_bytes)
                    checksum_lines.append(f"{sha}  {rel_path}")
                    files_manifest.append({
                        "path": rel_path,
                        "sha256": sha,
                        "size_bytes": len(file_bytes),
                    })

            # 5.5 写入 checksum.sha256
            checksum_str = "\n".join(checksum_lines) + "\n"
            (temp_dir / "checksum.sha256").write_text(checksum_str, encoding="utf-8")

            # 5.6 构造并写入 manifest.json
            total_words = sum(ch.get("word_count", 0) for ch in chapters_data)
            manifest = {
                "archive_version": ARCHIVE_FORMAT_VERSION,
                "format": "lzhbook_snapshot",
                "created_at": datetime.now().isoformat(),
                "novel_id": novel_id,
                "novel_title": novel_data["title"],
                "author": novel_data["author"],
                "genre": novel_data["genre"],
                "cover_ext": cover_ext,
                "stats": {
                    "total_chapters": len(chapters_data),
                    "total_words": total_words,
                    "total_outlines": len(outlines_data),
                    "total_characters": len(characters_data),
                    "total_relations": len(relations_data),
                    "total_foreshadowings": len(foreshadowings_data),
                    "total_causality_chains": len(causality_data),
                },
                "files": files_manifest,
            }
            (temp_dir / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            # 6. 打包成 ZIP（.lzhbook）
            now_tag = datetime.now().strftime("%Y%m%d_%H%M%S")
            safe_title = _safe_filename(novel_data["title"])
            default_filename = f"{safe_title}_{novel_id}_全维度容灾快照_{now_tag}.lzhbook"

            zip_buffer = io.BytesIO()
            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zf:
                for file_path in sorted(temp_dir.rglob("*")):
                    if file_path.is_file():
                        arcname = file_path.relative_to(temp_dir).as_posix()
                        zf.write(file_path, arcname)

            archive_bytes = zip_buffer.getvalue()

            # 7. 落盘并登记到导出历史
            saved = await eps.write_export_file(
                novel_id=novel_id,
                novel_title=novel_data["title"],
                export_type="archive_lzhbook",
                filename=default_filename,
                content=archive_bytes,
            )

            archive_sha256 = _compute_sha256(archive_bytes)
            return {
                "record_id": saved["record_id"],
                "filename": saved["filename"],
                "filepath": saved["path"],
                "file_size": saved["size_bytes"],
                "sha256": archive_sha256,
                "stats": manifest["stats"],
                "novel_title": novel_data["title"],
                "download_url": f"/api/reader/export/records/{saved['record_id']}/download",
            }
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    @classmethod
    def verify_archive(cls, file_path: str) -> Dict[str, Any]:
        """校验 .lzhbook 归档文件的安全性、结构完备度与 SHA256 散列一致性。"""
        p = Path(file_path)
        if not p.exists() or not p.is_file():
            return {
                "is_valid": False,
                "errors": [f"归档文件不存在: {file_path}"],
                "verified_files": 0,
            }

        errors = []
        verified_count = 0
        manifest_data = {}

        try:
            with zipfile.ZipFile(p, "r") as zf:
                # 1. 结构与 Zip 炸弹防护
                total_uncompressed = sum(info.file_size for info in zf.infolist())
                if total_uncompressed > MAX_ARCHIVE_UNCOMPRESSED_SIZE:
                    return {
                        "is_valid": False,
                        "errors": [f"解压后体积超出安全上限 ({total_uncompressed} > {MAX_ARCHIVE_UNCOMPRESSED_SIZE})"],
                        "verified_files": 0,
                    }

                names = set(zf.namelist())
                # 检查目录穿越
                for name in names:
                    if name.startswith("/") or ".." in name or "\\" in name:
                        errors.append(f"检测到非法或穿越路径: {name}")

                if "manifest.json" not in names:
                    errors.append("缺少清单文件 manifest.json")
                if "data.json" not in names:
                    errors.append("缺少全量数据文件 data.json")
                if "checksum.sha256" not in names:
                    errors.append("缺少散列清单 checksum.sha256")

                if errors:
                    return {
                        "is_valid": False,
                        "errors": errors,
                        "verified_files": 0,
                    }

                # 2. 读取 manifest.json
                manifest_bytes = zf.read("manifest.json")
                try:
                    manifest_data = json.loads(manifest_bytes.decode("utf-8"))
                except Exception as e:
                    errors.append(f"manifest.json 格式损坏: {e}")

                # 3. 校验 checksum.sha256
                checksum_text = zf.read("checksum.sha256").decode("utf-8")
                checksum_map = {}
                for line in checksum_text.strip().splitlines():
                    parts = line.strip().split(None, 1)
                    if len(parts) == 2:
                        checksum_map[parts[1]] = parts[0]

                for arcname, expected_sha in checksum_map.items():
                    if arcname not in names:
                        errors.append(f"散列清单记录的文件缺失: {arcname}")
                        continue
                    file_content = zf.read(arcname)
                    actual_sha = _compute_sha256(file_content)
                    if actual_sha != expected_sha:
                        errors.append(f"文件散列值不匹配: {arcname} (期望 {expected_sha[:8]}..., 实测 {actual_sha[:8]}...)")
                    else:
                        verified_count += 1

        except zipfile.BadZipFile:
            return {
                "is_valid": False,
                "errors": ["无效或损坏的 ZIP 文件"],
                "verified_files": 0,
            }
        except Exception as e:
            return {
                "is_valid": False,
                "errors": [f"校验过程发生异常: {str(e)}"],
                "verified_files": verified_count,
            }

        return {
            "is_valid": len(errors) == 0,
            "errors": errors,
            "manifest": manifest_data,
            "total_files": len(names),
            "verified_files": verified_count,
        }

    @classmethod
    async def restore_archive(
        cls,
        file_path: str,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        """从 .lzhbook 快照中恢复作品全维度数据，支持事务保护与损坏降级自愈。"""
        # 1. 先做完整性校验
        verify_res = cls.verify_archive(file_path)
        if not verify_res["is_valid"]:
            # 若关键文件 data.json 仍完好，提供损坏自愈降级恢复
            errors_str = "；".join(verify_res["errors"])
            logger.warning(f"[SnapshotRestore] 归档完整性校验未完全通过，尝试自愈降级恢复: {errors_str}")

        p = Path(file_path)
        with zipfile.ZipFile(p, "r") as zf:
            if "data.json" not in zf.namelist():
                raise ValueError("归档包损坏：未找到核心数据文件 data.json")
            data_bytes = zf.read("data.json")
            payload = json.loads(data_bytes.decode("utf-8"))

            # 提取封面（若存在）
            cover_ext = None
            cover_bytes = None
            for name in zf.namelist():
                if name.startswith("assets/cover."):
                    cover_ext = name.split(".")[-1]
                    cover_bytes = zf.read(name)
                    break

        novel_info = payload.get("novel", {})
        novel_id = str(novel_info.get("id") or int(datetime.now().timestamp() * 1000))
        chapters = payload.get("chapters", [])
        outlines = payload.get("outlines", [])
        characters = payload.get("characters", [])
        relations = payload.get("character_relations", [])
        foreshadowings = payload.get("foreshadowings", [])
        causality_chains = payload.get("causality_chains", [])

        # 2. 数据库事务落库
        db = await get_standalone_db()
        try:
            await db.execute("BEGIN")

            # 检查作品是否存在
            async with db.execute("SELECT id FROM novels WHERE id = ?", (novel_id,)) as cur:
                existing = await cur.fetchone()

            if existing and not overwrite:
                # 自动为还原作品分配新 ID 避免覆盖
                novel_id = f"{novel_id}_restored_{int(datetime.now().timestamp())}"
                novel_info["title"] = f"{novel_info.get('title', '未命名作品')} (已恢复)"

            now_iso = datetime.now().isoformat()

            # 动态按实际 novels 表列写入（兼容不含 cover_url / settings 列的库结构）
            info_cur = await db.execute("PRAGMA table_info(novels)")
            existing_novel_cols = {r[1] for r in await info_cur.fetchall()}
            candidate_fields = [
                ("id", novel_id),
                ("title", novel_info.get("title", "已恢复作品")),
                ("description", novel_info.get("description", "")),
                ("genre", novel_info.get("genre", "小说")),
                ("tags", json.dumps(novel_info.get("tags", []), ensure_ascii=False)),
                ("status", novel_info.get("status", "draft")),
                ("word_count", novel_info.get("word_count", 0)),
                ("author", novel_info.get("author", "佚名")),
                ("cover_url", novel_info.get("cover_url", "")),
                ("settings", json.dumps(novel_info.get("settings", {}), ensure_ascii=False)),
                ("created_at", novel_info.get("created_at", now_iso)),
                ("updated_at", now_iso),
            ]
            insert_fields = [(k, v) for k, v in candidate_fields if k in existing_novel_cols]
            col_sql = ", ".join(k for k, _ in insert_fields)
            val_sql = ", ".join("?" for _ in insert_fields)
            await db.execute(
                f"INSERT OR REPLACE INTO novels ({col_sql}) VALUES ({val_sql})",
                tuple(v for _, v in insert_fields),
            )

            # 写入章节 chapters
            for ch in chapters:
                await db.execute(
                    """INSERT OR REPLACE INTO chapters
                       (novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        novel_id,
                        ch.get("title", "未命名章节"),
                        ch.get("content", ""),
                        ch.get("chapter_number", 1),
                        ch.get("word_count", len(ch.get("content", ""))),
                        ch.get("status", "draft"),
                        ch.get("created_at", now_iso),
                        now_iso,
                    ),
                )

            # 尝试恢复 outlines
            for out in outlines:
                try:
                    await db.execute(
                        """INSERT OR REPLACE INTO outlines
                           (novel_id, title, description, order_num, status, target_words, chapter_number, act_number)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            novel_id,
                            out.get("title", ""),
                            out.get("description", ""),
                            out.get("order_num", 0),
                            out.get("status", "draft"),
                            out.get("target_words", 0),
                            out.get("chapter_number", 1),
                            out.get("act_number", 1),
                        ),
                    )
                except Exception as _suppressed_out:
                    logger.debug("[SnapshotRestore] outlines restore skip: %s", _suppressed_out)

            # 尝试恢复 characters
            for c in characters:
                try:
                    await db.execute(
                        """INSERT OR REPLACE INTO characters
                           (novel_id, name, role, description, personality, appearance, background, avatar_url)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            novel_id,
                            c.get("name", "未命名"),
                            c.get("role", "supporting"),
                            c.get("description", ""),
                            c.get("personality", ""),
                            c.get("appearance", ""),
                            c.get("background", ""),
                            c.get("avatar_url", ""),
                        ),
                    )
                except Exception as _suppressed_char:
                    logger.debug("[SnapshotRestore] characters restore skip: %s", _suppressed_char)

            # 尝试恢复 foreshadowings
            for f in foreshadowings:
                try:
                    await db.execute(
                        """INSERT OR REPLACE INTO foreshadowings
                           (novel_id, title, content, planted_chapter, resolved_chapter, status)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (
                            novel_id,
                            f.get("title", ""),
                            f.get("content", ""),
                            f.get("planted_chapter", 1),
                            f.get("resolved_chapter"),
                            f.get("status", "planted"),
                        ),
                    )
                except Exception as _suppressed_f:
                    logger.debug("[SnapshotRestore] foreshadowings restore skip: %s", _suppressed_f)

            # 尝试恢复 causality_chains
            for cc in causality_chains:
                try:
                    await db.execute(
                        """INSERT OR REPLACE INTO causality_chains
                           (novel_id, cause, effect, trigger_condition, chapter_id, status)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        (
                            novel_id,
                            cc.get("cause", ""),
                            cc.get("effect", ""),
                            cc.get("trigger_condition", ""),
                            cc.get("chapter_id"),
                            cc.get("status", "active"),
                        ),
                    )
                except Exception as _suppressed_cc:
                    logger.debug("[SnapshotRestore] causality_chains restore skip: %s", _suppressed_cc)

            await db.execute("COMMIT")

            # 3. 恢复封面静态文件
            if cover_bytes and cover_ext:
                upload_dir = settings.data_path / "uploads"
                upload_dir.mkdir(parents=True, exist_ok=True)
                cover_dest = upload_dir / f"cover_{novel_id}.{cover_ext}"
                cover_dest.write_bytes(cover_bytes)
                # 仅在 novels 表包含 cover_url 列时回写
                if "cover_url" in existing_novel_cols:
                    await db.execute(
                        "UPDATE novels SET cover_url = ? WHERE id = ?",
                        (f"/api/uploads/cover_{novel_id}.{cover_ext}", novel_id),
                    )
                    await db.commit()

        except Exception as e:
            try:
                await db.execute("ROLLBACK")
            except Exception as _suppressed_rb:
                logger.debug("[SnapshotRestore] rollback skip: %s", _suppressed_rb)
            logger.error(f"[SnapshotRestore] 恢复作品异常失败: {e}", exc_info=True)
            raise ValueError(f"快照恢复失败: {str(e)}")
        finally:
            await db.close()

        return {
            "novel_id": novel_id,
            "novel_title": novel_info.get("title", ""),
            "restored_chapters": len(chapters),
            "restored_outlines": len(outlines),
            "restored_characters": len(characters),
            "restored_relations": len(relations),
            "restored_foreshadowings": len(foreshadowings),
            "restored_causality_chains": len(causality_chains),
        }

    @staticmethod
    def _safe_json_parse(raw: Any, default: Any) -> Any:
        if not raw:
            return default
        if isinstance(raw, (dict, list)):
            return raw
        try:
            return json.loads(raw)
        except Exception as _suppressed_json:
            logger.debug("[SnapshotArchive] json parse skip: %s", _suppressed_json)
            return default

    @classmethod
    async def _fetch_table_safe(
        cls,
        db: Any,
        sql: str,
        params: Tuple[Any, ...],
        col_names: List[str],
    ) -> List[Dict[str, Any]]:
        """安全查询扩展表，若表不存在或查询失败则安全静默返回空列表。"""
        try:
            cur = await db.execute(sql, params)
            rows = await cur.fetchall()
            result = []
            for r in rows:
                item = {}
                for idx, col in enumerate(col_names):
                    if idx < len(r):
                        val = r[idx]
                        item[col] = val
                result.append(item)
            return result
        except Exception as _suppressed_tbl:
            logger.debug("[SnapshotArchive] table fetch skip: %s", _suppressed_tbl)
            return []
