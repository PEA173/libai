"""Full data backup / restore — ZIP archive with all novels.

Export: SQLite → per-novel JSON + manifest → ZIP
Import: ZIP → validate → per-novel import (with conflict detection)

范围只覆盖 reader_v2 自己的库（novels / chapters / 分析结果 / 阅读进度 / 地图与
对话），**不含任何设置项**——早先的注释写着 "novels and settings" 是不实的，
manifest 里从来没有 settings。也不含创作侧的 novel_assistant.db / app.db /
incubation.db。
"""

import io
import json
import logging
import zipfile
from datetime import datetime

from app.reader_v2.db.sqlite_db import get_connection
from app.reader_v2.services.export_service import export_novel, import_novel

logger = logging.getLogger(__name__)


# v2：撞车判定与身份解析改用 novel id（旧版按 title，而标题在本库里不唯一——
# 实测 22 本只有 9 个不同标题），并且导入时沿用包里的 id 而不是无条件换新 uuid。
# 旧行为下"覆盖"会随机删掉同名多本里的某一整本（外键 CASCADE 连带清空章节与实体
# 词典），"恢复"会把 `bridge-<创作侧作品id>` 换成随机 uuid 从而静默打断创作侧的别名
# 查询。这两点都不是能靠兼容层留住的坑，所以 v1 包直接拒收。
BACKUP_FORMAT_VERSION = 2


def _require_supported_format(manifest: dict) -> None:
    got = manifest.get("backup_format_version")
    if got != BACKUP_FORMAT_VERSION:
        raise ValueError(
            f"不支持的备份格式版本 {got!r}（当前只认 v{BACKUP_FORMAT_VERSION}）。"
            "v1 包按标题判撞车、导入时会改写 novel id，恢复后创作侧的 "
            "bridge-<作品id> 别名查询会静默失效，因此不接受——请重新导出。"
        )


def _get_app_version() -> str:
    """Get app version from package metadata, fallback to unknown."""
    try:
        from importlib.metadata import version
        return version("ai-reader-v2-backend")
    except Exception:
        try:
            import importlib.resources
            import tomllib
            # Fallback: read pyproject.toml
            import pathlib
            pyproject = pathlib.Path(__file__).parent.parent.parent / "pyproject.toml"
            if pyproject.exists():
                with open(pyproject, "rb") as f:
                    data = tomllib.load(f)
                return data.get("project", {}).get("version", "unknown")
        except Exception as exc:
            logger.debug("[backup_service] Suppressed: %s", exc)
    return "unknown"


async def export_all() -> io.BytesIO:
    """Export all novels and settings as a ZIP archive.

    Structure:
        manifest.json          — metadata + novel list
        novels/<novel_id>.json — per-novel export (reuses export_service format)
    """
    conn = await get_connection()
    try:
        cur = await conn.execute("SELECT id, title FROM novels ORDER BY title")
        novels = [dict(r) for r in await cur.fetchall()]
        # export_novel 会主动过滤掉 entity_type='unknown' 的词典行（分析噪声）。
        # 过滤本身是对的，但"包里比库里少几百行"必须能解释得清，否则恢复完看到
        # entity_dictionary 从 510 掉到 12，没人分得清这是设计还是这个包坏了。
        cur = await conn.execute(
            "SELECT COUNT(*) AS n FROM entity_dictionary WHERE entity_type = 'unknown'"
        )
        excluded_unknown = (await cur.fetchone())["n"]
    finally:
        await conn.close()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        exported_novels = []
        # 导出失败必须留痕。原先这里是 `except Exception: pass`——某本书导出炸了
        # 就直接不在包里，manifest 只记成功的那些，用户以为备了 21 本、其实 18 本。
        # 备份工具最不该有的行为就是静默少给：宁可报"这个包不完整"。
        failed: list[dict] = []

        for novel in novels:
            try:
                data = await export_novel(novel["id"])
                zf.writestr(
                    f"novels/{novel['id']}.json",
                    json.dumps(data, ensure_ascii=False, indent=None),
                )
                exported_novels.append({
                    "id": novel["id"],
                    "title": novel["title"],
                    "total_chapters": data["novel"].get("total_chapters", 0),
                })
            except Exception as e:
                logger.error(
                    "备份导出跳过《%s》(id=%s): %s", novel["title"], novel["id"], e,
                    exc_info=True,
                )
                failed.append({
                    "id": novel["id"],
                    "title": novel["title"],
                    "error": f"{type(e).__name__}: {e}",
                })

        manifest = {
            "backup_format_version": BACKUP_FORMAT_VERSION,
            "exported_at": datetime.now().isoformat(),
            "app_version": _get_app_version(),
            "novel_count": len(exported_novels),
            "novels": exported_novels,
            # 读库时的总书数与失败清单一并写进包，事后能判断这个包完不完整
            "source_novel_count": len(novels),
            "failed": failed,
            # 有意排除的内容也记一笔：恢复后行数对不上时，这里就是解释
            "excluded": {"entity_dictionary_unknown_rows": excluded_unknown},
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    if failed:
        logger.warning("备份不完整：%d/%d 本导出失败 —— %s",
                       len(failed), len(novels),
                       "、".join(f["title"] for f in failed[:5]))
    buf.seek(0)
    return buf


def read_backup_failures(buf: io.BytesIO) -> list[dict]:
    """从刚生成的备份包里读回失败清单（包是内存里的，重开一次很便宜）。"""
    pos = buf.tell()
    try:
        buf.seek(0)
        with zipfile.ZipFile(buf, "r") as zf:
            return list(json.loads(zf.read("manifest.json")).get("failed") or [])
    except Exception:
        logger.warning("备份包 manifest 读不回失败清单，按未知处理")
        return []
    finally:
        buf.seek(pos)


async def preview_backup_import(data: bytes) -> dict:
    """Preview what a backup ZIP contains without importing.

    Returns manifest + per-novel conflict status.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile:
        raise ValueError("无效的 ZIP 文件")

    manifest_raw = zf.read("manifest.json")
    manifest = json.loads(manifest_raw)

    _require_supported_format(manifest)

    # Check each novel for conflicts —— **按 id 判，不按标题**。
    # 旧写法把库里的书收成 {title: id} 字典，22 本同名书会塌成 9 个键，
    # 于是 preview 报"21 条全部冲突"，把内容完全不同的书也算成撞车。
    conn = await get_connection()
    try:
        cur = await conn.execute("SELECT id, title FROM novels")
        existing = {row["id"]: row["title"] for row in await cur.fetchall()}
    finally:
        await conn.close()

    novels_preview = []
    for entry in manifest.get("novels", []):
        title = entry.get("title", "")
        nid = entry.get("id")
        novels_preview.append({
            "id": nid,
            "title": title,
            "total_chapters": entry.get("total_chapters", 0),
            "conflict": nid in existing,
            "existing_id": nid if nid in existing else None,
            # 标题相同但 id 不同：恢复后会得到两本同名书。不算冲突（不能擅自删），
            # 但必须让用户看见，否则只会觉得"导入怎么多出几本"。
            "same_title_exists": bool(title) and title in set(existing.values()),
        })

    return {
        "backup_format_version": manifest.get("backup_format_version"),
        "exported_at": manifest.get("exported_at"),
        "novel_count": len(novels_preview),
        "novels": novels_preview,
        "conflict_count": sum(1 for n in novels_preview if n["conflict"]),
        "zip_size_bytes": len(data),
        # 旧包没有这两个字段时给空值，不能让恢复一个不完整备份看起来是干净的
        "source_novel_count": manifest.get("source_novel_count", len(novels_preview)),
        "failed": manifest.get("failed", []),
        # 恢复前就该看到"这个包故意不含哪些内容"，而不是恢复完才发现少了一批行
        "excluded": manifest.get("excluded", {}),
    }


async def import_all(
    data: bytes, conflict_mode: str = "skip"
) -> dict:
    """Import all novels from a backup ZIP.

    Args:
        data: Raw ZIP bytes
        conflict_mode: "skip" (default) or "overwrite"

    Returns summary of import results.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except zipfile.BadZipFile:
        raise ValueError("无效的 ZIP 文件")

    manifest_raw = zf.read("manifest.json")
    manifest = json.loads(manifest_raw)

    _require_supported_format(manifest)

    # 撞车判定按 id（真身份），不按标题。
    # 旧写法有两个问题：① 标题不唯一（22 本只有 9 个不同标题），同名但内容不同的
    # 书会被整片跳过，而 overwrite 模式下 import_novel 又会随机删掉其中一本；
    # ② existing_titles 是循环前一次性取的集合，循环里从不更新，所以同一个包里
    # 两本同名书都判"不冲突"、都插入 —— 导入一次就自己造出一对重名，
    # 下一轮再导入时又放大一次。这两条是互相喂养的。
    conn = await get_connection()
    try:
        cur = await conn.execute("SELECT id FROM novels")
        existing_ids = {row["id"] for row in await cur.fetchall()}
    finally:
        await conn.close()

    created = 0
    skipped = 0
    overwritten = 0
    errors: list[str] = []

    novel_files = [n for n in zf.namelist() if n.startswith("novels/") and n.endswith(".json")]

    for path in novel_files:
        try:
            novel_data = json.loads(zf.read(path))
            packed_id = novel_data.get("novel", {}).get("id")

            if packed_id and packed_id in existing_ids:
                if conflict_mode == "skip":
                    skipped += 1
                    continue
                result = await import_novel(novel_data, overwrite=True)
                overwritten += 1
            else:
                result = await import_novel(novel_data, overwrite=False)
                created += 1
            # 关键：写进去一条就把它的身份补进集合，同一个包里的后续条目才看得见它
            if result.get("id"):
                existing_ids.add(result["id"])
        except Exception as e:
            errors.append(f"{path}: {str(e)}")

    return {
        "total": len(novel_files),
        "imported": created + overwritten,
        "created": created,
        "skipped": skipped,
        "overwritten": overwritten,
        "errors": errors,
    }
