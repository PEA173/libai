"""导出路径管理服务（V23）

突破「纯流式下载」：导出文件写入后端本地导出目录，落 export_records 历史记录。
- 导出根目录：默认 backend/data/exports/（可经 GET/PUT /settings/export-root 覆盖，
  覆盖值持久化到 app_settings 表，重启不丢）
- 每本书导出到根目录下 {安全书名}/ 子目录；路径做防穿越校验，禁止逃逸出导出根目录
- 写文件 + 落一条 export_records 记录（export_type / filename / filepath / size_bytes / created_at）

供设定集（series_bible）、.air 数据包与可读报告（export_import）共用；
records 查询 / 单文件下载 / zip 打包 / 打开本地目录 见 api/routes/export_records.py。
"""

from __future__ import annotations

import logging
import os
import re
import zipfile
from io import BytesIO
from pathlib import Path

from app.reader_v2.infra.config import DATA_DIR

logger = logging.getLogger(__name__)

# 默认导出根目录：backend/data/exports/
DEFAULT_EXPORT_ROOT = DATA_DIR / "exports"

# app_settings 表中持久化导出根目录覆盖值的 key
_SETTINGS_KEY = "export_root_dir"

# 文件名净化：去掉 Windows 非法字符，避免路径穿越 / 分隔符注入
_UNSAFE_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


async def get_export_root_dir() -> Path:
    """获取导出根目录（app_settings 覆盖值优先，否则默认 backend/data/exports/）。"""
    try:
        from app.reader_v2.db.sqlite_db import get_connection

        conn = await get_connection()
        try:
            row = await conn.execute(
                "SELECT value FROM app_settings WHERE key = ?", (_SETTINGS_KEY,)
            )
            result = await row.fetchone()
        finally:
            await conn.close()
        if result and result[0]:
            return Path(str(result[0])).resolve()
    except Exception as e:
        logger.debug("export root db read fallback: %s", e)
    return DEFAULT_EXPORT_ROOT


async def set_export_root_dir(value: str) -> Path:
    """设置导出根目录（校验路径可写并持久化到 app_settings，返回规范化后的根目录）。"""
    raw = str(value or "").strip().strip('"').strip("'")
    if not raw:
        raise ValueError("导出根目录不能为空")
    root = Path(raw).expanduser().resolve()
    # 防误配：禁止把导出根目录指到文件上
    if root.exists() and not root.is_dir():
        raise ValueError(f"导出根目录不是目录: {root}")
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ValueError(f"导出根目录不可创建: {e}")
    if not os.access(str(root), os.W_OK):
        raise ValueError(f"导出根目录不可写: {root}")

    from app.reader_v2.db.sqlite_db import get_connection

    conn = await get_connection()
    try:
        await conn.execute(
            """INSERT INTO app_settings (key, value, updated_at)
               VALUES (?, ?, datetime('now'))
               ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
            (_SETTINGS_KEY, str(root)),
        )
        await conn.commit()
    finally:
        await conn.close()
    logger.info("[导出] 导出根目录已更新为 %s", root)
    return root


def safe_filename(title: str) -> str:
    """书名 → 安全目录名（去非法字符、去首尾空白，超长截断）。"""
    cleaned = _UNSAFE_RE.sub("_", title or "未命名作品").strip().strip(".")
    return (cleaned[:80] if len(cleaned) > 80 else cleaned) or "未命名作品"


async def resolve_novel_export_dir(novel_title: str) -> Path:
    """解析一本书的导出子目录（根目录 / 安全书名/），防路径穿越校验。"""
    root = await get_export_root_dir()
    sub = safe_filename(novel_title)
    target = (root / sub).resolve()
    if not str(target).startswith(str(root.resolve())):
        raise ValueError("导出路径越界，已拒绝")
    target.mkdir(parents=True, exist_ok=True)
    return target


async def record_export(
    novel_id: str,
    export_type: str,
    filename: str,
    filepath: str,
    size_bytes: int,
    novel_title: str = "",
) -> dict:
    """落一条导出历史记录，返回记录 dict（含自增 id）。"""
    from app.reader_v2.db.sqlite_db import get_connection

    conn = await get_connection()
    try:
        # 兼容跨库协同：若 reader.db 中尚无此小说主键（例如创作域直接导出），自动补齐占位记录满足外键约束
        await conn.execute(
            """INSERT OR IGNORE INTO novels (id, title, purpose, created_at, updated_at)
               VALUES (?, ?, 'creative', datetime('now'), datetime('now'))""",
            (novel_id, novel_title or "创作作品"),
        )
        cur = await conn.execute(
            """INSERT INTO export_records (novel_id, export_type, filename, filepath, size_bytes, created_at)
               VALUES (?, ?, ?, ?, ?, datetime('now'))""",
            (novel_id, export_type, filename, filepath, size_bytes),
        )
        await conn.commit()
        record_id = cur.lastrowid
    finally:
        await conn.close()
    return {
        "id": record_id,
        "novel_id": novel_id,
        "export_type": export_type,
        "filename": filename,
        "filepath": filepath,
        "size_bytes": size_bytes,
    }


async def write_export_file(
    novel_id: str,
    novel_title: str,
    export_type: str,
    filename: str,
    content: bytes | str,
) -> dict:
    """写导出文件到 根目录/{书名}/ 并落记录，返回 {filename, path, size_bytes, record_id}。"""
    export_dir = await resolve_novel_export_dir(novel_title)
    data = content.encode("utf-8") if isinstance(content, str) else content
    filepath = export_dir / filename
    try:
        filepath.write_bytes(data)
    except OSError as e:
        raise RuntimeError(f"导出文件写入失败: {e}")
    rec = await record_export(
        novel_id=novel_id,
        export_type=export_type,
        filename=filename,
        filepath=str(filepath),
        size_bytes=len(data),
        novel_title=novel_title,
    )
    return {
        "filename": filename,
        "path": str(filepath),
        "size_bytes": len(data),
        "record_id": rec["id"],
    }


async def list_export_records(novel_id: str) -> list[dict]:
    """查询一本书的导出历史（新→旧）。"""
    from app.reader_v2.db.sqlite_db import get_connection

    conn = await get_connection()
    try:
        # 兼容 readerNovelId（bridge-{id}）与原生创作小说 id 互查
        clean_id = novel_id.replace("bridge-", "") if str(novel_id).startswith("bridge-") else str(novel_id)
        bridge_id = f"bridge-{clean_id}"
        cur = await conn.execute(
            """SELECT id, novel_id, export_type, filename, filepath, size_bytes, created_at
               FROM export_records WHERE novel_id IN (?, ?, ?) ORDER BY created_at DESC, id DESC""",
            (str(novel_id), clean_id, bridge_id),
        )
        rows = await cur.fetchall()
        return [
            {
                "id": r["id"],
                "novel_id": r["novel_id"],
                "export_type": r["export_type"],
                "filename": r["filename"],
                "filepath": r["filepath"],
                "size_bytes": r["size_bytes"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    finally:
        await conn.close()


async def get_export_record(record_id: int) -> dict | None:
    """按 id 查一条导出记录（不存在返回 None）。"""
    from app.reader_v2.db.sqlite_db import get_connection

    conn = await get_connection()
    try:
        cur = await conn.execute(
            """SELECT id, novel_id, export_type, filename, filepath, size_bytes, created_at
               FROM export_records WHERE id = ?""",
            (record_id,),
        )
        row = await cur.fetchone()
    finally:
        await conn.close()
    if not row:
        return None
    return {
        "id": row["id"],
        "novel_id": row["novel_id"],
        "export_type": row["export_type"],
        "filename": row["filename"],
        "filepath": row["filepath"],
        "size_bytes": row["size_bytes"],
        "created_at": row["created_at"],
    }


def _guard_path(filepath: str, root: Path | None = None) -> Path:
    """校验文件在导出根目录内（防路径穿越），返回规范化 Path。"""
    resolved = Path(filepath).resolve()
    base = (root or DEFAULT_EXPORT_ROOT).resolve()
    if not str(resolved).startswith(str(base)):
        raise ValueError("文件不在导出根目录内，已拒绝访问")
    return resolved


async def build_zip(record_ids: list[int]) -> BytesIO:
    """将若干导出记录打包为 zip（内存流，UTF-8 文件名）。"""
    records = []
    for rid in record_ids:
        rec = await get_export_record(int(rid))
        if not rec:
            raise ValueError(f"导出记录不存在: {rid}")
        records.append(rec)

    root = await get_export_root_dir()
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for rec in records:
            src = _guard_path(rec["filepath"], root)
            if not src.is_file():
                continue
            zf.write(str(src), arcname=f"{rec['filename']}")
    buf.seek(0)
    return buf


async def open_export_dir(novel_title: str) -> dict:
    """打开一本书的导出目录（仅本地运行可用：Windows os.startfile）。"""
    export_dir = await resolve_novel_export_dir(novel_title)
    if not export_dir.is_dir():
        return {"opened": False, "message": f"导出目录不存在: {export_dir}"}
    try:
        if os.name == "nt":
            os.startfile(str(export_dir))  # noqa: S606 - 本地运行打开资源管理器
        else:
            import subprocess

            subprocess.Popen(["xdg-open", str(export_dir)])
        return {"opened": True, "path": str(export_dir)}
    except Exception as e:
        return {"opened": False, "message": f"打开目录失败: {e}"}
