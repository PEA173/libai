"""
梨最好食小说创作软件 - 独立书库导出/导入服务
.lybook 格式：ZIP 压缩包，内含 JSON 元数据 + 章节文本 + 资源文件
"""

import json
import zipfile
import os
import shutil
import tempfile
import logging
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Any, Optional

import aiosqlite

from app.core import locality
from app.core.config import settings
from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


class BookExporter:
    """
    书库导出/导入器

    .lybook 格式结构：
        novel.json      - 小说元数据
        chapters/       - 章节文本文件（按章节号命名）
        assets/         - 封面等资源文件
    """

    def __init__(self):
        self.version = "1.0"

    async def export(self, novel_id: str, output_path: Optional[str] = None) -> str:
        """
        导出小说为 .lybook 格式

        Args:
            novel_id: 小说ID
            output_path: 输出文件路径（可选，默认保存到 data/exports/）

        Returns:
            导出的文件路径
        """
        db = await get_standalone_db()
        try:
            # 1. 获取小说元数据
            async with db.execute(
                "SELECT id, title, description, genre, tags, status, word_count, author, created_at, updated_at FROM novels WHERE id=?",
                (novel_id,),
            ) as cursor:
                row = await cursor.fetchone()
                if not row:
                    raise ValueError(f"小说不存在: {novel_id}")

            novel_meta = {
                "id": row[0],
                "title": row[1],
                "description": row[2] or "",
                "genre": row[3] or "",
                "tags": self._safe_json_loads(row[4], []),
                "status": row[5] or "draft",
                "word_count": row[6] or 0,
                "author": row[7] or "",
                "created_at": row[8] or datetime.now().isoformat(),
                "updated_at": row[9] or datetime.now().isoformat(),
                "export_version": self.version,
                "exported_at": datetime.now().isoformat(),
            }

            # 2. 获取所有章节
            async with db.execute(
                "SELECT id, title, content, chapter_number, word_count, status, created_at, updated_at FROM chapters WHERE novel_id=? ORDER BY chapter_number ASC",
                (novel_id,),
            ) as cursor:
                chapter_rows = await cursor.fetchall()

            chapters = []
            for r in chapter_rows:
                chapters.append({
                    "id": r[0],
                    "title": r[1],
                    "content": r[2] or "",
                    "chapter_number": r[3],
                    "word_count": r[4] or 0,
                    "status": r[5] or "draft",
                    "created_at": r[6] or datetime.now().isoformat(),
                    "updated_at": r[7] or datetime.now().isoformat(),
                })

            novel_meta["chapter_count"] = len(chapters)

            # 3. 创建临时目录并写入文件（落点固定在软件目录内：审计 A7）
            temp_dir = Path(tempfile.mkdtemp(prefix="lybook_export_", dir=str(locality.tmp_dir())))
            try:
                # 写入 novel.json
                novel_json_path = temp_dir / "novel.json"
                with open(novel_json_path, "w", encoding="utf-8") as f:
                    json.dump(novel_meta, f, ensure_ascii=False, indent=2)

                # 写入章节文件
                chapters_dir = temp_dir / "chapters"
                chapters_dir.mkdir(exist_ok=True)
                for ch in chapters:
                    ch_file = chapters_dir / f"chapter_{ch['chapter_number']:04d}.txt"
                    with open(ch_file, "w", encoding="utf-8") as f:
                        f.write(f"# {ch['title']}\n\n")
                        f.write(ch["content"])

                # 4. 复制封面资源
                assets_dir = temp_dir / "assets"
                assets_dir.mkdir(exist_ok=True)
                upload_dir = settings.data_path / "uploads"
                for ext in ("jpg", "jpeg", "png", "webp"):
                    cover_path = upload_dir / f"cover_{novel_id}.{ext}"
                    if cover_path.exists():
                        shutil.copy2(cover_path, assets_dir / f"cover.{ext}")
                        novel_meta["cover_ext"] = ext
                        break

                # 更新 novel.json（可能增加了 cover_ext）
                with open(novel_json_path, "w", encoding="utf-8") as f:
                    json.dump(novel_meta, f, ensure_ascii=False, indent=2)

                # 5. 打包为 ZIP（.lybook）
                if output_path is None:
                    exports_dir = settings.data_path / "exports"
                    exports_dir.mkdir(parents=True, exist_ok=True)
                    safe_title = self._safe_filename(novel_meta["title"]) or "untitled"
                    output_path = str(exports_dir / f"{safe_title}_{novel_id}.lybook")

                output_path = str(output_path)
                if not output_path.endswith(".lybook"):
                    output_path += ".lybook"

                # 确保输出目录存在
                Path(output_path).parent.mkdir(parents=True, exist_ok=True)

                with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
                    for file_path in temp_dir.rglob("*"):
                        if file_path.is_file():
                            arcname = str(file_path.relative_to(temp_dir))
                            zf.write(file_path, arcname)

                logger.info(f"[BookExporter] 导出成功: {output_path}")
                return output_path

            finally:
                # 清理临时目录
                shutil.rmtree(temp_dir, ignore_errors=True)

        finally:
            await db.close()

    async def import_book(self, file_path: str) -> Dict[str, Any]:
        """
        导入 .lybook 文件

        Args:
            file_path: .lybook 文件路径

        Returns:
            导入结果信息
        """
        file_path = str(file_path)
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"文件不存在: {file_path}")

        temp_dir = Path(tempfile.mkdtemp(prefix="lybook_import_", dir=str(locality.tmp_dir())))
        try:
            # 1. 安全解压 ZIP（V13.0 防目录穿越 + 防 ZIP 炸弹）
            _safe_extract_zip(file_path, str(temp_dir))

            # 2. 读取 novel.json
            novel_json_path = temp_dir / "novel.json"
            if not novel_json_path.exists():
                raise ValueError("无效的 .lybook 文件: 缺少 novel.json")

            with open(novel_json_path, "r", encoding="utf-8") as f:
                novel_meta = json.load(f)

            # 3. 读取章节
            chapters_dir = temp_dir / "chapters"
            chapters = []
            if chapters_dir.exists():
                ch_files = sorted(chapters_dir.glob("chapter_*.txt"))
                for ch_file in ch_files:
                    with open(ch_file, "r", encoding="utf-8") as f:
                        content = f.read()
                    # 解析标题（第一行 # 标题）
                    lines = content.split("\n", 2)
                    title = lines[0].lstrip("# ").strip() if lines else ch_file.stem
                    body = lines[2] if len(lines) > 2 else (lines[1] if len(lines) > 1 else "")
                    # 从文件名提取章节号
                    ch_num = int(ch_file.stem.split("_")[1])
                    chapters.append({
                        "title": title,
                        "content": body,
                        "chapter_number": ch_num,
                        "word_count": len(body),
                    })

            # 4. 写入数据库
            db = await get_standalone_db()
            try:
                await db.execute("BEGIN")
                now = datetime.now().isoformat()
                novel_id = novel_meta.get("id") or str(int(datetime.now().timestamp() * 1000))

                # 插入小说
                await db.execute(
                    """INSERT OR REPLACE INTO novels
                       (id, title, description, genre, tags, status, word_count, author, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        novel_id,
                        novel_meta.get("title", "未命名作品"),
                        novel_meta.get("description", ""),
                        novel_meta.get("genre", ""),
                        json.dumps(novel_meta.get("tags", []), ensure_ascii=False),
                        novel_meta.get("status", "draft"),
                        sum(ch["word_count"] for ch in chapters),
                        novel_meta.get("author", ""),
                        novel_meta.get("created_at", now),
                        now,
                    ),
                )

                # 删除旧章节（如果存在）
                await db.execute("DELETE FROM chapters WHERE novel_id=?", (novel_id,))

                # 插入新章节
                for i, ch in enumerate(chapters):
                    ch_id = f"{novel_id}_ch_{i+1}"
                    await db.execute(
                        """INSERT INTO chapters
                           (id, novel_id, title, content, chapter_number, word_count, status, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, 'draft', ?, ?)""",
                        (
                            ch_id,
                            novel_id,
                            ch["title"],
                            ch["content"],
                            ch["chapter_number"],
                            ch["word_count"],
                            now,
                            now,
                        ),
                    )

                await db.execute("COMMIT")

                # 5. 复制封面资源
                assets_dir = temp_dir / "assets"
                if assets_dir.exists():
                    upload_dir = settings.data_path / "uploads"
                    upload_dir.mkdir(parents=True, exist_ok=True)
                    for ext in ("jpg", "jpeg", "png", "webp"):
                        cover_file = assets_dir / f"cover.{ext}"
                        if cover_file.exists():
                            dest = upload_dir / f"cover_{novel_id}.{ext}"
                            shutil.copy2(cover_file, dest)
                            break

                logger.info(f"[BookExporter] 导入成功: {novel_id}, 共 {len(chapters)} 章")
                return {
                    "novel_id": novel_id,
                    "title": novel_meta.get("title", "未命名作品"),
                    "chapter_count": len(chapters),
                    "total_words": sum(ch["word_count"] for ch in chapters),
                }

            finally:
                await db.close()

        finally:
            # 清理临时目录
            shutil.rmtree(temp_dir, ignore_errors=True)

    @staticmethod
    def _safe_json_loads(value: Any, default: Any = None) -> Any:
        """安全的 JSON 解析"""
        if default is None:
            default = []
        if not value:
            return default
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return default

    @staticmethod
    def _safe_filename(title: str) -> str:
        """将标题转换为安全的文件名"""
        import re
        safe = re.sub(r'[\\/*?:"<>|]', "_", title)
        safe = safe.strip()
        return safe[:50]  # 限制长度


# ============================================================
# V13.0 安全解压：防目录穿越 + 防 ZIP 炸弹
# ============================================================

_MAX_EXTRACT_SIZE = 100 * 1024 * 1024  # 100MB 解压总大小上限
_MAX_FILE_COUNT = 1000                  # 最多 1000 个文件
_MAX_COMPRESSION_RATIO = 100            # 压缩比超过 100:1 视为 ZIP 炸弹


def _safe_extract_zip(zip_path: str, dest_dir: str) -> None:
    """
    V13.0 安全解压：防目录穿越 + 防 ZIP 炸弹。

    校验项：
    1. 文件数量上限
    2. 解压后总大小上限
    3. 压缩比异常检测（ZIP 炸弹）
    4. 逐条目路径穿越检测（../../ 攻击）
    5. 绝对路径禁止
    """
    dest = Path(dest_dir).resolve()

    with zipfile.ZipFile(zip_path, 'r') as zf:
        infolist = zf.infolist()

        # 1. 文件数量检查
        if len(infolist) > _MAX_FILE_COUNT:
            raise ValueError(
                f".lybook 文件数量超限: {len(infolist)} > {_MAX_FILE_COUNT}，"
                f"可能为恶意打包"
            )

        # 2. 解压后总大小 + 压缩比检查
        total_uncompressed = sum(i.file_size for i in infolist)
        total_compressed = sum(i.compress_size for i in infolist)

        if total_uncompressed > _MAX_EXTRACT_SIZE:
            raise ValueError(
                f".lybook 解压后体积超限: {total_uncompressed / 1024 / 1024:.1f}MB "
                f"> {_MAX_EXTRACT_SIZE / 1024 / 1024:.0f}MB"
            )

        if total_compressed > 0:
            ratio = total_uncompressed / total_compressed
            if ratio > _MAX_COMPRESSION_RATIO:
                raise ValueError(
                    f".lybook 压缩比异常: {ratio:.0f}:1 > {_MAX_COMPRESSION_RATIO}:1，"
                    f"疑似 ZIP 炸弹"
                )

        # 3. 逐条目路径穿越检测
        for member in infolist:
            # 禁止绝对路径
            if member.filename.startswith('/') or member.filename.startswith('\\'):
                raise ValueError(f".lybook 包含绝对路径条目: {member.filename}")

            # 解析目标路径并校验是否在 dest_dir 内
            member_path = (dest / member.filename).resolve()
            if not str(member_path).startswith(str(dest)):
                raise ValueError(
                    f".lybook 目录穿越检测: {member.filename!r} → {member_path}"
                )

            # 显式检查 .. 组件
            parts = member.filename.replace('\\', '/').split('/')
            if '..' in parts:
                raise ValueError(f".lybook 路径穿越禁止: {member.filename}")

        # 4. 全部校验通过，执行解压
        zf.extractall(dest_dir)
        logger.info(
            f"[BookExporter] 安全解压完成: {len(infolist)} 文件, "
            f"{total_uncompressed / 1024:.1f}KB"
        )


# 便捷函数
async def export_novel(novel_id: str, output_path: Optional[str] = None) -> str:
    """导出小说"""
    exporter = BookExporter()
    return await exporter.export(novel_id, output_path)


async def import_novel(file_path: str) -> Dict[str, Any]:
    """导入小说"""
    exporter = BookExporter()
    return await exporter.import_book(file_path)
