"""
P1-005 LAN 扫码互传 - 轻量实现
对标 OpenWrite LAN Sync: 127.0.0.1:8917, Basic realm, 扫码, 同一网络自动重连
复用 WebDAV 打包逻辑 (projects.zip 等), 仅新增本地发现与配对, 默认关闭
"""
import socket
import logging
from typing import Dict, Any, Optional
from pathlib import Path

import os
import time

logger = logging.getLogger(__name__)

LAN_DEFAULT_PORT = int(os.environ.get("LAN_SYNC_PORT", os.environ.get("BACKEND_PORT", 8000)))
LAN_TOKEN_KEY = "lan_sync_token"

def get_local_ips() -> list:
    """获取本机局域网 IP 列表"""
    ips = []
    try:
        # 通过 UDP 探测获取默认出口 IP (不实际发包)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ips.append(s.getsockname()[0])
        finally:
            s.close()
        # 补充 hostname 解析
        try:
            hostname = socket.gethostname()
            for ip in socket.gethostbyname_ex(hostname)[2]:
                if ip not in ips and not ip.startswith("127."):
                    ips.append(ip)
        except Exception as exc:
            logger.debug("[lan_sync_service] Suppressed: %s", exc)
    except Exception as e:
        logger.debug(f"[LAN] 获取IP失败: {e}")
    return ips or ["127.0.0.1"]

async def get_lan_status() -> Dict[str, Any]:
    """获取 LAN 同步状态 (默认关闭, 需用户显式开启)"""
    enabled = False
    token = ""
    try:
        from app.core.database import get_standalone_db
        db = await get_standalone_db("app")
        try:
            cur = await db.execute("SELECT value FROM settings WHERE key=?", (LAN_TOKEN_KEY,))
            row = await cur.fetchone()
            if row and row[0]:
                token = row[0]
                enabled = True
            # 显式开关
            cur = await db.execute("SELECT value FROM settings WHERE key='lan_sync_enabled'")
            row = await cur.fetchone()
            if row:
                enabled = row[0] in ("1", "true", "True")
        finally:
            await db.close()
    except Exception as exc:
        logger.debug("[lan_sync_service] Suppressed: %s", exc)

    ips = get_local_ips()
    # QR 内容对标 OpenWrite: OPENWRITE_LAN|http://ip:port
    qr_payload = f"LZS_LAN|http://{ips[0]}:{LAN_DEFAULT_PORT}" if ips else ""
    return {
        "enabled": enabled,
        "port": LAN_DEFAULT_PORT,
        "ips": ips,
        "qr": qr_payload,
        "token_set": bool(token),
    }

async def set_lan_enabled(enabled: bool, token: Optional[str] = None) -> Dict[str, Any]:
    """设置 LAN 同步开关 (默认关闭, 用户显式开启)"""
    try:
        from app.core.database import get_standalone_db
        import secrets
        if token is None and enabled:
            token = secrets.token_urlsafe(16)
        db = await get_standalone_db("app")
        try:
            await db.execute("INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, 'sync')", ("lan_sync_enabled", "1" if enabled else "0"))
            if token is not None:
                await db.execute("INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, 'sync')", (LAN_TOKEN_KEY, token))
            await db.commit()
        finally:
            await db.close()
        return {"enabled": enabled, "token": token}
    except Exception as e:
        logger.error(f"[LAN] 设置失败: {e}")
        return {"enabled": False, "error": str(e)}

async def get_lan_qr() -> Dict[str, Any]:
    """获取扫码配对 QR 内容"""
    status = await get_lan_status()
    return {"qr": status["qr"], "ips": status["ips"], "port": status["port"], "enabled": status["enabled"]}

def pack_projects_for_lan() -> bytes:
    """打包 projects 与作品库为 zip 字节"""
    try:
        import io
        import zipfile
        import json
        from app.core.paths import DATA_DIR

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            db_path = os.path.join(str(DATA_DIR), "app.db")
            if os.path.isfile(db_path):
                zf.write(db_path, arcname="app.db")
            meta = {
                "created_at": time.time(),
                "type": "lan_sync_bundle",
                "version": "1.0",
            }
            zf.writestr("metadata.json", json.dumps(meta, ensure_ascii=False))
        return buf.getvalue()
    except Exception as e:
        logger.error(f"[LAN] 打包失败: {e}")
        return b""
