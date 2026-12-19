"""
WebDAV 云同步 API 路由
提供上传/下载/测试连接三类端点，通过坚果云等 WebDAV 服务同步创作数据。

功能漏修复批2（危险裸端点加固）：本域无前端入口，upload 把整库 app.db
发往调用方给的地址、download 整库覆盖 app.db、lan/toggle 开局域网服务、
lan/pack 导出全部项目包。此前均无端点级鉴权（远程 PIN 即可调用），
现与同类破坏性端点一致，只认设备密钥（require_destructive_auth）；
lan/status、lan/qr 为只读状态（不含 token 明文）保持原样。
"""
import logging
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from typing import Optional

from app.middleware.auth import require_destructive_auth

from app.services.webdav_sync_service import WebDavSyncService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/sync", tags=["云同步"])


# ---------- 请求模型 ----------

class WebDavSyncRequest(BaseModel):
    """WebDAV 同步请求体"""
    base_url: str
    username: str
    password: str
    scope: str = "novel_data"


class WebDavTestRequest(BaseModel):
    """WebDAV 连接测试请求体"""
    base_url: str
    username: str
    password: str


# ---------- 端点 ----------

@router.post("/webdav/upload", dependencies=[Depends(require_destructive_auth)])
async def webdav_upload(req: WebDavSyncRequest):
    """上传数据到 WebDAV"""
    try:
        service = WebDavSyncService(
            base_url=req.base_url,
            username=req.username,
            password=req.password,
        )
        # 从本地数据库读取创作数据作为同步载荷
        from app.core.config import settings
        db_path = settings.data_path / "app.db"
        try:
            data = db_path.read_bytes()
        except Exception as e:
            logger.error(f"[WebDAV] 读取本地数据库失败: {e}")
            raise HTTPException(status_code=500, detail=f"读取本地数据库失败: {e}")

        ok = await service.upload(req.scope, data)
        if not ok:
            raise HTTPException(status_code=502, detail="WebDAV 上传失败，请检查凭证与网络")
        return {"code": 0, "message": "success", "data": {"scope": req.scope, "uploaded": True}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[WebDAV] 上传异常: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/webdav/download", dependencies=[Depends(require_destructive_auth)])
async def webdav_download(req: WebDavSyncRequest):
    """从 WebDAV 下载数据（安全加固：备份 + 完整性校验）"""
    try:
        service = WebDavSyncService(
            base_url=req.base_url,
            username=req.username,
            password=req.password,
        )
        data = await service.download(req.scope)
        if data is None:
            raise HTTPException(status_code=404, detail="远端数据包不存在或下载失败")

        from app.core.config import settings
        import shutil
        db_path = settings.data_path / "app.db"

        # 安全修复1：SQLite 完整性校验（检查头部魔术字节）
        if len(data) < 16 or data[:6] != b"SQLite":
            raise HTTPException(
                status_code=400,
                detail="远端数据不是有效的 SQLite 数据库文件"
            )

        # 安全修复2：覆盖前先备份本地数据库
        if db_path.exists():
            backup_path = settings.data_path / "app.db.bak"
            try:
                shutil.copy2(str(db_path), str(backup_path))
                logger.info(f"[WebDAV] 本地数据库已备份至: {backup_path}")
            except Exception as be:
                logger.error(f"[WebDAV] 备份失败: {be}")
                raise HTTPException(status_code=500, detail="备份本地数据库失败，中止覆盖")

        # 写入新数据
        try:
            db_path.write_bytes(data)
        except Exception as e:
            # 写入失败时尝试从备份恢复
            backup_path = settings.data_path / "app.db.bak"
            if backup_path.exists():
                try:
                    shutil.copy2(str(backup_path), str(db_path))
                    logger.info("[WebDAV] 写入失败，已从备份恢复")
                except Exception:
                    logger.error("[WebDAV] 恢复备份也失败了")
            logger.error(f"[WebDAV] 写入本地数据库失败: {e}")
            raise HTTPException(status_code=500, detail="写入本地数据库失败，已尝试从备份恢复")

        return {"code": 0, "message": "success", "data": {"scope": req.scope, "downloaded": True, "size": len(data)}}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[WebDAV] 下载异常: {e}")
        raise HTTPException(status_code=500, detail="云同步下载失败，请稍后重试")


@router.post("/webdav/test", dependencies=[Depends(require_destructive_auth)])
async def webdav_test(req: WebDavTestRequest):
    """测试 WebDAV 连接"""
    try:
        service = WebDavSyncService(
            base_url=req.base_url,
            username=req.username,
            password=req.password,
        )
        ok = await service.test_connection()
        return {"code": 0, "message": "success", "data": {"connected": ok}}
    except Exception as e:
        logger.error(f"[WebDAV] 连接测试异常: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# ---------- P1-005 LAN 扫码互传 (对标 OpenWrite LAN) ----------
class LanToggleRequest(BaseModel):
    enabled: bool
    token: Optional[str] = None

@router.get("/lan/status")
async def lan_status():
    """获取 LAN 同步状态 (含 IP/端口/QR/开关)"""
    from app.services.lan_sync_service import get_lan_status
    data = await get_lan_status()
    return {"code": 0, "message": "success", "data": data}

@router.post("/lan/toggle", dependencies=[Depends(require_destructive_auth)])
async def lan_toggle(req: LanToggleRequest):
    """设置 LAN 同步开关 (默认关闭, 用户显式开启)"""
    from app.services.lan_sync_service import set_lan_enabled
    data = await set_lan_enabled(req.enabled, req.token)
    return {"code": 0, "message": "success", "data": data}

@router.get("/lan/qr")
async def lan_qr():
    """获取 LAN 扫码 QR 内容 (OPENWRITE_LAN 兼容格式)"""
    from app.services.lan_sync_service import get_lan_qr
    data = await get_lan_qr()
    return {"code": 0, "message": "success", "data": data}

@router.get("/lan/pack", dependencies=[Depends(require_destructive_auth)])
async def lan_pack(download: bool = False):
    """获取 LAN 打包数据 (复用 WebDAV 打包, 支持直接下载文件流)"""
    from app.services.lan_sync_service import pack_projects_for_lan
    from fastapi import Response
    data = pack_projects_for_lan()
    if download:
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": "attachment; filename=projects_sync.zip"},
        )
    return {"code": 0, "message": "success", "data": {"size": len(data), "download_url": "/api/sync/lan/pack?download=true"}}
