"""
WebDAV 云同步服务 — 通过坚果云等 WebDAV 服务同步创作数据。
支持上传/下载/自动同步四类数据包。
"""
import io
import zipfile
import logging
from typing import Optional
import httpx

logger = logging.getLogger(__name__)


class WebDavSyncService:
    def __init__(self, base_url: str, username: str, password: str):
        self.base_url = base_url.rstrip('/')
        self.auth = httpx.BasicAuth(username, password)

    async def upload(self, scope: str, data: bytes) -> bool:
        """上传数据包到 WebDAV"""
        # zip 打包
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{scope}.db", data)
        # PUT 请求
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.put(
                f"{self.base_url}/{scope}.zip",
                content=zip_buf.getvalue(),
                auth=self.auth,
            )
        return resp.status_code in (200, 201, 204)

    async def download(self, scope: str) -> Optional[bytes]:
        """从 WebDAV 下载数据包"""
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.get(
                f"{self.base_url}/{scope}.zip",
                auth=self.auth,
            )
        if resp.status_code != 200:
            return None
        # 解压
        zip_buf = io.BytesIO(resp.content)
        with zipfile.ZipFile(zip_buf, 'r') as zf:
            return zf.read(f"{scope}.db")

    async def test_connection(self) -> bool:
        """测试 WebDAV 连接"""
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.request(
                    "PROPFIND",
                    self.base_url,
                    auth=self.auth,
                    headers={"Depth": "0"},
                )
            return resp.status_code in (200, 207)
        except Exception as e:
            logger.error(f"[WebDAV] 连接测试失败: {e}")
            return False
