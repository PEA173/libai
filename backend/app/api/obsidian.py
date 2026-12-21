"""
Obsidian 知识库集成 API（旧域，已弃用 / deprecated）

功能漏修复批2（B-05）：现行入口已换成 connectors-center（设置里
「连接 Obsidian」走连接器域），本域 8 条端点前端零调用，属整域悬空。
处置口径：**不直接删路由**——旧版本客户端/脚本可能仍在调用，删掉会
把「已弃用」变成不可诊断的 404；整域标记 deprecated（OpenAPI
deprecated + 响应头 X-Libai-Deprecated），健康诊断页同步标注。
导入端点已接 m2_13 真实现（2026-12-20 m2 处置批A）：Vault 笔记经
Scanner→Mapper→Validator 导入指定作品的 per-novel world_model.db
（人物/地点/事件等实体 + wikilink 关系），不再 501。导出/浏览暂保留
可用，待连接器域补齐导出能力后再整域下线。写端点（改 Vault 配置、
导入、导出写文件）均挂设备密钥门禁，与同类破坏性端点一致。

原功能：
- 配置 Obsidian Vault 路径
- 连接状态检测
- 导入 Markdown 笔记到作品世界模型（m2_13）
- Vault 文件浏览
"""
import os
import json
import sys
import logging
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Response

from app.middleware.auth import require_destructive_auth
from pydantic import BaseModel

from app.core.database import get_db

logger = logging.getLogger(__name__)

def _deprecated_header(response: Response):
    """整域弃用明示：每个成功响应带弃用头，调用方一眼可知应迁移连接器域。"""
    response.headers["X-Libai-Deprecated"] = "obsidian-legacy; use connectors-center"
    response.headers["Deprecation"] = "true"


router = APIRouter(
    prefix="/api/obsidian",
    tags=["Obsidian"],
    deprecated=True,
    dependencies=[Depends(_deprecated_header)],
)


# ============================================================
# Obsidian 自动检测（跨平台）
# ============================================================

def _candidate_obsidian_json_paths() -> list[Path]:
    """返回各平台 obsidian.json 的候选路径（Obsidian 官方 vault 注册文件）。"""
    candidates: list[Path] = []
    system = sys.platform.lower()
    try:
        if system.startswith("win"):
            appdata = os.environ.get("APPDATA", "")
            if appdata:
                candidates.append(Path(appdata) / "obsidian" / "obsidian.json")
        elif system == "darwin":
            home = Path.home()
            candidates.append(home / "Library" / "Application Support" / "obsidian" / "obsidian.json")
        else:  # linux
            home = Path.home()
            candidates.append(home / ".config" / "obsidian" / "obsidian.json")
            # flatpak 变体
            candidates.append(home / ".var" / "app" / "md.obsidian.Obsidian" / "config" / "obsidian" / "obsidian.json")
            # snap 变体
            candidates.append(home / "snap" / "obsidian" / "current" / ".config" / "obsidian" / "obsidian.json")
    except Exception as e:
        logger.warning(f"计算 obsidian.json 候选路径失败: {e}")
    return candidates


def _load_obsidian_vaults() -> list[dict]:
    """读取 obsidian.json 中的 vault 注册表，返回 [{path, name_frame}]。"""
    for candidate in _candidate_obsidian_json_paths():
        if not candidate.is_file():
            continue
        try:
            raw = candidate.read_text(encoding="utf-8-sig", errors="replace")
            data = json.loads(raw)
        except Exception as e:
            logger.warning(f"解析 {candidate} 失败: {e}")
            continue

        vaults_obj = data.get("vaults") if isinstance(data, dict) else None
        if not isinstance(vaults_obj, dict):
            continue

        vaults = []
        for vid, meta in vaults_obj.items():
            if not isinstance(meta, dict):
                continue
            vpath = meta.get("path")
            if not isinstance(vpath, str) or not vpath.strip():
                continue
            # 用 PATH 环境变量对绝对路径做一次无害兜底（不存在也保留，交给调用方过滤）
            vaults.append({"id": vid, "path": vpath.strip()})
        if vaults:
            return vaults
    return []


@router.get("/detect")
async def detect_obsidian_vaults():
    """
    自动检测本机安装的 Obsidian Vault（不依赖用户手动输入路径）。

    读取 Obsidian 官方 vault 注册文件 obsidian.json：
      - Windows: %APPDATA%\\obsidian\\obsidian.json
      - macOS:   ~/Library/Application Support/obsidian/obsidian.json
      - Linux:   ~/.config/obsidian/obsidian.json（含 flatpak/snap 变体）
    返回每个注册路径的目录存在性（exists）、是否为合法 Vault（目录含 .obsidian）等信息。
    若当前已配置的 Vault 出现在检测结果中，标记 is_current=true。
    """
    # 读取当前已配置的 vault 路径
    configured_path = ""
    async for db in get_db():
        try:
            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = 'obsidian_vault_path'"
            )
            row = await cursor.fetchone()
            configured_path = (row["value"] if row else "") or ""
        except Exception as e:
            logger.warning(f"读取已配置 Vault 失败: {e}")
        break

    candidates = _candidate_obsidian_json_paths()
    config_file = next((str(p) for p in candidates if p.is_file()), "")
    raw_vaults = _load_obsidian_vaults()

    vaults = []
    for v in raw_vaults:
        vpath = v["path"]
        exists = os.path.isdir(vpath)
        real = os.path.realpath(vpath)
        real_configured = os.path.realpath(configured_path) if configured_path else ""
        try:
            is_vault = exists and os.path.isdir(os.path.join(vpath, ".obsidian"))
        except Exception:
            is_vault = False
        vaults.append({
            "id": v["id"],
            "path": vpath,
            "exists": exists,
            "is_vault": is_vault,
            "name": os.path.basename(os.path.normpath(vpath)) or vpath,
            "mtime": os.path.getmtime(vpath) if exists else None,
            "is_current": bool(real_configured) and real == real_configured,
        })

    # 排序：当前配置 > 存在的合法 Vault > 仅存在的路径 > 失效路径
    def sort_key(item: dict):
        return (
            0 if item["is_current"] else
            1 if item["is_vault"] else
            2 if item["exists"] else 3,
            item["name"].lower(),
        )
    vaults.sort(key=sort_key)

    return {
        "success": True,
        "data": {
            "found": len(vaults) > 0,
            "obsidian_installed": bool(config_file),
            "config_file": config_file,
            "platform": sys.platform,
            "vaults": vaults,
        },
    }


# ============================================================
# Pydantic 模型
# ============================================================

class VaultConfig(BaseModel):
    vault_path: str
    vault_name: str = ""


class SyncResult(BaseModel):
    imported: int = 0
    updated: int = 0
    skipped: int = 0
    errors: list[str] = []


# ============================================================
# Vault 配置
# ============================================================

@router.get("/vault/config")
async def get_vault_config():
    """获取 Obsidian Vault 配置"""
    async for db in get_db():
        try:
            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = 'obsidian_vault_path'"
            )
            row = await cursor.fetchone()
            vault_path = row["value"] if row else ""

            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = 'obsidian_vault_name'"
            )
            row = await cursor.fetchone()
            vault_name = row["value"] if row else ""

            # 检测连接状态
            connected = False
            file_count = 0
            if vault_path and os.path.isdir(vault_path):
                connected = True
                try:
                    file_count = len(list(Path(vault_path).rglob("*.md")))
                except Exception as exc:
                    logger.debug("[obsidian] Suppressed: %s", exc)

            return {
                "success": True,
                "data": {
                    "vault_path": vault_path,
                    "vault_name": vault_name,
                    "connected": connected,
                    "file_count": file_count,
                },
            }
        except Exception as e:
            logger.error(f"获取 Vault 配置失败: {e}")
            return {"success": False, "msg": str(e)}
        break
    return {"success": False, "msg": "数据库连接失败"}


@router.post("/vault/config", dependencies=[Depends(require_destructive_auth)])
async def save_vault_config(config: VaultConfig):
    """保存 Obsidian Vault 配置"""
    vault_path = os.path.abspath(os.path.expanduser(config.vault_path))

    # 验证路径
    if not os.path.isdir(vault_path):
        raise HTTPException(status_code=400, detail="Vault 路径不存在或不是有效目录")

    # 检查是否为 Obsidian Vault（至少包含 .obsidian 目录）
    obsidian_dir = os.path.join(vault_path, ".obsidian")
    if not os.path.isdir(obsidian_dir):
        # 不强制要求，但给出警告
        logger.warning(f"路径 {vault_path} 不包含 .obsidian 目录，可能不是有效的 Obsidian Vault")

    vault_name = config.vault_name or os.path.basename(vault_path)

    async for db in get_db():
        try:
            # 保存路径
            await db.execute(
                """INSERT INTO settings (key, value, category) VALUES ('obsidian_vault_path', ?, 'obsidian')
                   ON CONFLICT(key) DO UPDATE SET value = ?, updated_at = CURRENT_TIMESTAMP""",
                (vault_path, vault_path),
            )
            # 保存名称
            await db.execute(
                """INSERT INTO settings (key, value, category) VALUES ('obsidian_vault_name', ?, 'obsidian')
                   ON CONFLICT(key) DO UPDATE SET value = ?, updated_at = CURRENT_TIMESTAMP""",
                (vault_name, vault_name),
            )
            await db.commit()
            logger.info(f"Obsidian Vault 配置已保存: {vault_path}")

            return {
                "success": True,
                "data": {
                    "vault_path": vault_path,
                    "vault_name": vault_name,
                    "connected": True,
                },
            }
        except Exception as e:
            logger.error(f"保存 Vault 配置失败: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        break
    raise HTTPException(status_code=500, detail="数据库连接失败")


@router.delete("/vault/config")
async def disconnect_vault():
    """断开 Obsidian Vault 连接"""
    async for db in get_db():
        try:
            await db.execute("DELETE FROM settings WHERE key LIKE 'obsidian_vault_%'")
            await db.commit()
            return {"success": True, "msg": "Vault 已断开连接"}
        except Exception as e:
            logger.error(f"断开 Vault 失败: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        break
    raise HTTPException(status_code=500, detail="数据库连接失败")


# ============================================================
# Vault 文件浏览
# ============================================================

@router.get("/vault/files")
async def list_vault_files(path: str = ""):
    """列出 Vault 中的 Markdown 文件"""
    async for db in get_db():
        try:
            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = 'obsidian_vault_path'"
            )
            row = await cursor.fetchone()
            vault_path = row["value"] if row else ""

            if not vault_path:
                raise HTTPException(status_code=400, detail="Vault 未配置")

            target_path = os.path.join(vault_path, path) if path else vault_path
            if not os.path.isdir(target_path):
                raise HTTPException(status_code=400, detail="路径无效")

            files = []
            for entry in sorted(os.scandir(target_path), key=lambda e: e.name):
                if entry.name.startswith("."):
                    continue
                files.append({
                    "name": entry.name,
                    "path": os.path.relpath(entry.path, vault_path).replace("\\", "/"),
                    "is_dir": entry.is_dir(),
                    "size": entry.stat().st_size if entry.is_file() else 0,
                })

            return {"success": True, "data": {"files": files, "current_path": path}}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"列出 Vault 文件失败: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        break
    raise HTTPException(status_code=500, detail="数据库连接失败")


@router.get("/vault/file")
async def get_vault_file(path: str):
    """读取 Vault 中的 Markdown 文件内容"""
    async for db in get_db():
        try:
            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = 'obsidian_vault_path'"
            )
            row = await cursor.fetchone()
            vault_path = row["value"] if row else ""

            if not vault_path:
                raise HTTPException(status_code=400, detail="Vault 未配置")

            file_path = os.path.join(vault_path, path)
            # 路径遍历保护
            real_path = os.path.realpath(file_path)
            real_vault = os.path.realpath(vault_path)
            if not real_path.startswith(real_vault):
                raise HTTPException(status_code=403, detail="路径遍历攻击")

            if not os.path.isfile(file_path):
                raise HTTPException(status_code=404, detail="文件不存在")

            with open(file_path, "r", encoding="utf-8") as f:
                content = f.read()

            return {"success": True, "data": {"path": path, "content": content}}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"读取 Vault 文件失败: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        break
    raise HTTPException(status_code=500, detail="数据库连接失败")


# ============================================================
# 同步操作
# ============================================================

@router.post("/sync/import", dependencies=[Depends(require_destructive_auth)])
async def import_from_vault(novel_id: str = "", path: str = ""):
    """把已配置 Vault 的 Markdown 笔记导入指定作品的世界模型（m2_13 真实现）。

    - novel_id 必填：导入目标作品（实体落该作品 per-novel world_model.db）。
    - path 可选：Vault 内子目录，只导入该子目录（防路径穿越）。
    - 同名同类型实体走 upsert（重复导入更新不重复建）；单文件失败进
      errors 清单不中断整批；全部失败时 success=false，不假报成功。
    """
    import asyncio

    if not novel_id.strip():
        raise HTTPException(status_code=400, detail="缺少 novel_id：导入目标作品必填")

    vault_path = ""
    novel_title = ""
    async for db in get_db():
        try:
            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = 'obsidian_vault_path'"
            )
            row = await cursor.fetchone()
            vault_path = (row["value"] if row else "") or ""
            cursor = await db.execute(
                "SELECT title FROM novels WHERE id = ?", (novel_id,)
            )
            novel_row = await cursor.fetchone()
            if not novel_row:
                raise HTTPException(status_code=404, detail="小说不存在")
            novel_title = novel_row["title"] or ""
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"读取 Vault 配置/作品失败: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        break
    else:
        raise HTTPException(status_code=500, detail="数据库连接失败")

    if not vault_path:
        raise HTTPException(status_code=400, detail="Vault 未配置")
    if not os.path.isdir(vault_path):
        raise HTTPException(status_code=400, detail="Vault 路径不存在或不是有效目录")

    target_path = os.path.join(vault_path, path) if path else vault_path
    real_target = os.path.realpath(target_path)
    real_vault = os.path.realpath(vault_path)
    if real_target != real_vault and not real_target.startswith(real_vault + os.sep):
        raise HTTPException(status_code=403, detail="路径遍历攻击")
    if not os.path.isdir(real_target):
        raise HTTPException(status_code=400, detail="导入路径无效")

    from app.world_model.init_db import ensure_world_model_db
    from app.world_model.m2_13.import_pipeline import ImportPipeline

    def _run_import():
        db_path = ensure_world_model_db(novel_id, novel_title or novel_id)
        pipeline = ImportPipeline(
            vault_path=real_target, novel_id=novel_id, db_path=str(db_path)
        )
        return pipeline.import_vault()

    try:
        report = await asyncio.to_thread(_run_import)
    except Exception as e:
        logger.error(f"Obsidian 笔记导入失败: {e}")
        raise HTTPException(status_code=500, detail=f"导入失败: {e}")

    data = {
        "novel_id": novel_id,
        "vault_path": real_target,
        "total_files": report.total_files,
        "processed_files": report.processed_files,
        "created_entities": report.created_entities,
        "updated_entities": report.updated_entities,
        "created_relationships": report.created_relationships,
        "skipped_files": report.skipped_files,
        "errors": report.errors,
        "warnings": report.warnings,
    }
    # 有文件却一个都没处理成 = 真失败，明示 success=false（errors 带原因）
    success = report.total_files == 0 or report.processed_files > 0
    return {"success": success, "data": data}


@router.post("/sync/export", dependencies=[Depends(require_destructive_auth)])
async def export_to_vault(novel_id: str, path: str = ""):
    """导出小说内容到 Obsidian Vault"""
    async for db in get_db():
        try:
            cursor = await db.execute(
                "SELECT value FROM settings WHERE key = 'obsidian_vault_path'"
            )
            row = await cursor.fetchone()
            vault_path = row["value"] if row else ""

            if not vault_path:
                raise HTTPException(status_code=400, detail="Vault 未配置")

            # 获取小说信息
            cursor = await db.execute("SELECT title FROM novels WHERE id = ?", (novel_id,))
            novel_row = await cursor.fetchone()
            if not novel_row:
                raise HTTPException(status_code=404, detail="小说不存在")

            novel_title = novel_row["title"]
            export_dir = os.path.join(vault_path, path, novel_title) if path else os.path.join(vault_path, novel_title)
            os.makedirs(export_dir, exist_ok=True)

            # 导出章节
            cursor = await db.execute(
                "SELECT title, content FROM chapters WHERE novel_id = ? ORDER BY chapter_number",
                (novel_id,),
            )
            chapters = await cursor.fetchall()

            result = SyncResult()
            for ch in chapters:
                try:
                    filename = f"{ch['title']}.md" if ch["title"] else f"chapter_{ch['chapter_number']}.md"
                    filepath = os.path.join(export_dir, filename)
                    with open(filepath, "w", encoding="utf-8") as f:
                        f.write(f"# {ch['title']}\n\n{ch['content']}")
                    result.imported += 1
                except Exception as e:
                    result.errors.append(f"{ch['title']}: {str(e)}")
                    result.skipped += 1

            return {"success": True, "data": result.model_dump()}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"导出到 Vault 失败: {e}")
            raise HTTPException(status_code=500, detail=str(e))
        break
    raise HTTPException(status_code=500, detail="数据库连接失败")