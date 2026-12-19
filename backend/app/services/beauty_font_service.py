"""
ADOPT-010 美观字体一键应用（增量，不碰 PUA 字体能力）
- 合法可控来源：仅 OFL 开源字体，官方仓库可确认授权
- 不复制 OpenWrite 的 openwrite-fonts 源；使用 Fontsource/Google Fonts 官方分发
- 网络失败自动回退，下载失败不阻塞编辑器，不改正文数据
"""
import json
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional

import httpx

logger = logging.getLogger(__name__)

# 合法开源字体清单（OFL，可在官方仓库确认授权）
BEAUTY_FONTS: List[Dict] = [
    {
        "id": "lxgw-wenkai",
        "name": "霞鹜文楷",
        "license": "OFL-1.1",
        "source": "https://github.com/lxgw/LxgwWenKai",
        "url": "https://github.com/lxgw/LxgwWenKai/releases/download/v1.530/LXGWWenKai-Regular.ttf",
        "fallback_url": "https://raw.githubusercontent.com/google/fonts/main/ofl/lxgwwenkaisc/LXGWWenKaiSC-Regular.ttf",
        "family": "'LXGW WenKai', serif",
    },
    {
        "id": "smiley-sans",
        "name": "得意黑",
        "license": "OFL-1.1",
        "source": "https://github.com/atelier-anchor/smiley-sans",
        "url": "https://github.com/atelier-anchor/smiley-sans/releases/download/v2.0.1/smiley-sans-v2.0.1.zip",
        "family": "'Smiley Sans', sans-serif",
    },
    {
        "id": "noto-serif-sc",
        "name": "思源宋体",
        "license": "OFL-1.1",
        "source": "https://github.com/notofonts/noto-cjk",
        "url": "https://raw.githubusercontent.com/google/fonts/main/ofl/notoserifsc/NotoSerifSC%5Bwght%5D.ttf",
        "fallback_url": "https://cdn.jsdelivr.net/gh/google/fonts@main/ofl/notoserifsc/NotoSerifSC%5Bwght%5D.ttf",
        "family": "'Noto Serif SC', serif",
    },
]

MAX_FONT_BYTES = 50 * 1024 * 1024
HTTP_TIMEOUT = 30.0


def _font_dir() -> Path:
    from app.core.paths import DATA_DIR
    d = Path(DATA_DIR) / "fonts" / "beauty"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _manifest_path() -> Path:
    return _font_dir() / "font_installed.json"


def _load_manifest() -> Dict:
    try:
        if _manifest_path().exists():
            return json.loads(_manifest_path().read_text(encoding="utf-8"))
    except Exception as exc:
        logger.debug("[beauty_font_service] Suppressed: %s", exc)
    return {}


def _save_manifest(m: Dict) -> None:
    try:
        _manifest_path().write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as e:
        logger.warning(f"[BeautyFont] 保存清单失败: {e}")


_FONT_MAGICS = (b"\x00\x01\x00\x00", b"OTTO", b"true", b"ttcf", b"wOFF", b"wOF2")


def is_valid_font_file(path: Path) -> bool:
    """真字体才算已下载：文件存在且文件头是字体签名（README/HTML 改名不算）。"""
    try:
        if not path.is_file() or path.stat().st_size < 1024:
            return False
        with open(path, "rb") as fh:
            return fh.read(4) in _FONT_MAGICS
    except OSError:
        return False


def font_file_path(font_id: str) -> Optional[Path]:
    if font_id not in [f["id"] for f in BEAUTY_FONTS]:
        return None
    p = _font_dir() / f"{font_id}.ttf"
    return p if is_valid_font_file(p) else None


def list_fonts() -> List[Dict]:
    manifest = _load_manifest()
    out = []
    for f in BEAUTY_FONTS:
        fid = f["id"]
        st = manifest.get(fid, {})
        installed = is_valid_font_file(_font_dir() / f"{fid}.ttf")
        out.append({**{k: v for k, v in f.items() if k not in ("url", "fallback_url")},
                    "installed": installed,
                    "active": bool(st.get("active")) and installed,
                    "cached": installed})
    return out


async def download_font(font_id: str) -> Dict:
    meta = next((f for f in BEAUTY_FONTS if f["id"] == font_id), None)
    if not meta:
        return {"success": False, "msg": f"未知字体: {font_id}"}
    dest = _font_dir() / f"{font_id}.ttf"
    tmp_dest = _font_dir() / f"{font_id}.tmp"

    urls = [meta["url"]]
    if meta.get("fallback_url"):
        urls.append(meta["fallback_url"])

    last_err = ""
    for target_url in urls:
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT, follow_redirects=True) as client:
                async with client.stream("GET", target_url) as resp:
                    if resp.status_code != 200:
                        last_err = f"HTTP {resp.status_code}"
                        continue
                    total = 0
                    first_chunk = True
                    is_zip = target_url.endswith(".zip")
                    with open(tmp_dest, "wb") as fh:
                        async for chunk in resp.aiter_bytes(65536):
                            if first_chunk:
                                first_chunk = False
                                if chunk.startswith(b"PK\x03\x04"):
                                    is_zip = True
                            total += len(chunk)
                            if total > MAX_FONT_BYTES:
                                fh.close()
                                if tmp_dest.exists():
                                    tmp_dest.unlink(missing_ok=True)
                                return {"success": False, "msg": "字体过大，已中止并回退"}
                            fh.write(chunk)

                    if is_zip:
                        import zipfile
                        with zipfile.ZipFile(tmp_dest, "r") as zf:
                            ttf_names = [n for n in zf.namelist() if n.lower().endswith((".ttf", ".otf"))]
                            if ttf_names:
                                with open(dest, "wb") as f_out:
                                    f_out.write(zf.read(ttf_names[0]))
                                total = dest.stat().st_size
                            else:
                                if tmp_dest.exists():
                                    tmp_dest.unlink(missing_ok=True)
                                continue
                        if tmp_dest.exists():
                            tmp_dest.unlink(missing_ok=True)
                    else:
                        if dest.exists():
                            dest.unlink(missing_ok=True)
                        tmp_dest.rename(dest)

            if not is_valid_font_file(dest):
                dest.unlink(missing_ok=True)
                last_err = "下载到的不是字体文件"
                continue
            manifest = _load_manifest()
            manifest[font_id] = {**manifest.get(font_id, {}), "installed": True}
            _save_manifest(manifest)
            logger.info(f"[BeautyFont] 下载成功: {font_id} {total}B")
            return {"success": True, "font_id": font_id, "size": total}
        except Exception as e:
            last_err = str(e)
            if tmp_dest.exists():
                tmp_dest.unlink(missing_ok=True)
            logger.warning(f"[BeautyFont] 尝试下载 {font_id} via {target_url} 失败: {e}")

    return {"success": False, "msg": f"当前网络环境无法直连官方字体源（{last_err}），已安全回退默认字体"}


async def apply_font(font_id: Optional[str]) -> Dict:
    """font_id 为空表示恢复默认"""
    from app.core.database import get_standalone_db
    manifest = _load_manifest()
    if font_id and font_id not in [f["id"] for f in BEAUTY_FONTS]:
        return {"success": False, "msg": "未知字体"}
    # 要求已安装（默认恢复除外）
    if font_id and not is_valid_font_file(_font_dir() / f"{font_id}.ttf"):
        return {"success": False, "msg": "请先下载该字体"}
    for k in list(manifest.keys()):
        manifest[k]["active"] = (k == font_id)
    _save_manifest(manifest)
    try:
        db = await get_standalone_db("app")
        try:
            await db.execute("INSERT OR REPLACE INTO settings (key, value, category) VALUES (?, ?, 'theme')", ("theme_font", font_id or ""))
            await db.commit()
        finally:
            await db.close()
    except Exception as e:
        logger.warning(f"[BeautyFont] 持久化失败: {e}")
    return {"success": True, "active": font_id or "default"}


async def get_active_font() -> Optional[Dict]:
    """active 必须真校验文件：文件缺失/损坏或 id 未知时如实报 invalid，
    不再无条件 installed=True（前端据此自动清除回退默认并明示）。
    这里不直接清 manifest——清掉就没法告诉用户是哪款字体坏了；
    前端收到 invalid 后调 reset 清除。"""
    manifest = _load_manifest()
    for fid, st in manifest.items():
        if st.get("active"):
            meta = next((f for f in BEAUTY_FONTS if f["id"] == fid), None)
            if meta is None:
                return {"id": fid, "name": fid, "family": "",
                        "installed": False, "active": True, "invalid": True,
                        "reason": "未知字体"}
            installed = is_valid_font_file(_font_dir() / f"{fid}.ttf")
            return {**{k: v for k, v in meta.items() if k not in ("url", "fallback_url")},
                    "installed": installed, "active": True,
                    "invalid": not installed,
                    **({} if installed else {"reason": "字体文件缺失或已损坏"})}
    return None
