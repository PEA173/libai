"""
梨最好食小说创作软件 - .lzhupd 增量差分热更新引擎
===================================================
提供纯本地与内网可用的增量差分热更新、验签与安全回滚能力：
1. 采用标准 zip 容器封装的 .lzhupd 二进制热更包格式；
2. 根目录包含带有 SHA256 完整性摘要与版本约束的 manifest.json；
3. 更新前校验最低兼容版本、校验和与操作原语（add, patch, delete）；
4. 应用过程实施快照备份，若遇异常自动原子回滚，杜绝系统文件损坏。
"""

import hashlib
import json
import logging
import os
import shutil
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

def _read_app_version() -> str:
    """真实版本真源：desktop/package.json（发版版本号只维护这一处）。"""
    env_v = os.environ.get("LZH_APP_VERSION", "").strip()
    if env_v:
        return env_v.lstrip("v")
    for parent in Path(__file__).resolve().parents:
        pkg = parent / "desktop" / "package.json"
        if pkg.is_file():
            try:
                v = str(json.loads(pkg.read_text(encoding="utf-8")).get("version") or "").strip()
                if v:
                    return v.lstrip("v")
            except Exception:
                pass
    return "0.0.0"


CURRENT_APP_VERSION = _read_app_version()


class UpdateAction(BaseModel):
    action: str = Field(description="操作类型: add, patch, delete")
    path: str = Field(description="相对根目录的文件路径，以正斜杠分割")


class UpdateManifest(BaseModel):
    version: str = Field(description="更新目标版本号，如 1.1.0")
    min_supported_version: str = Field(default="1.0.0", description="最低支持升级的基础版本")
    release_notes: str = Field(default="", description="版本更新说明")
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(), description="构建时间戳")
    checksums: Dict[str, str] = Field(default_factory=dict, description="文件相对路径到 SHA256 的映射")
    signature: str = Field(default="", description="Ed25519 签名（base64），签 manifest 其余字段的规范 JSON")
    actions: List[UpdateAction] = Field(default_factory=list, description="要执行的操作清单")


class UpdateCheckResult(BaseModel):
    has_update: bool
    current_version: str
    latest_version: str
    download_url: Optional[str] = None
    release_notes: Optional[str] = ""
    is_compatible: bool = True
    error_message: Optional[str] = None


class UpdateVerificationError(Exception):
    """更新包校验失败异常（验签或哈希不匹配）"""
    pass


class UpdateApplyError(Exception):
    """更新包应用失败异常（写入或执行出错，已触发回滚）"""
    pass


def _calculate_sha256(data: bytes) -> str:
    """计算字节数据的 SHA256 十六进制摘要"""
    return hashlib.sha256(data).hexdigest()


def _calculate_file_sha256(file_path: Path) -> str:
    """计算本地文件的 SHA256 十六进制摘要"""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _compare_versions(v1: str, v2: str) -> int:
    """
    语义化版本比较：
    若 v1 > v2 返回 1；v1 < v2 返回 -1；v1 == v2 返回 0。
    """
    def parse_part(p: str) -> int:
        try:
            return int(p)
        except ValueError:
            return 0

    p1 = [parse_part(x) for x in v1.split(".")]
    p2 = [parse_part(x) for x in v2.split(".")]

    # 补齐长度
    max_len = max(len(p1), len(p2))
    p1.extend([0] * (max_len - len(p1)))
    p2.extend([0] * (max_len - len(p2)))

    for a, b in zip(p1, p2):
        if a > b:
            return 1
        elif a < b:
            return -1
    return 0


def _safe_rel_path(raw: str) -> str:
    """更新包内路径必须为相对、正斜杠、无穿越；否则拒绝整包。"""
    p = str(raw or "").replace("\\", "/")
    if not p or p.startswith("/") or ":" in p.split("/")[0]:
        raise UpdateVerificationError(f"更新包路径不合法: {raw}")
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts or any(x == ".." for x in parts):
        raise UpdateVerificationError(f"更新包路径不合法: {raw}")
    return "/".join(parts)


def _safe_join(root: Path, rel: str) -> Path:
    root = root.resolve()
    target = (root / _safe_rel_path(rel)).resolve()
    if target != root and root not in target.parents:
        raise UpdateVerificationError(f"更新包路径越界: {rel}")
    return target


def _manifest_signing_bytes(manifest: "UpdateManifest") -> bytes:
    data = manifest.model_dump()
    data.pop("signature", None)
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _load_public_key():
    """验签公钥 provisioning（fail-closed，未配/配错一律拒绝热更新）：

    1. 环境变量 LZH_UPDATE_PUBLIC_KEY（base64 原始 32 字节 Ed25519 公钥）优先；
    2. 否则读 backend/config/update_public_key.txt（同格式，随安装包分发）。
    生成密钥对：python backend/scripts/generate_update_keys.py --private-out <仓库外路径>
    私钥只在打包机上经环境变量 LZH_UPDATE_SIGNING_KEY 注入，绝不进仓库/安装包。
    """
    import base64
    raw = os.environ.get("LZH_UPDATE_PUBLIC_KEY", "").strip()
    if not raw:
        candidates = []
        meipass = getattr(__import__("sys"), "_MEIPASS", None)
        if meipass:
            # PyInstaller 冻结版：spec datas 把公钥放到 _internal/backend/config/
            candidates.append(Path(meipass) / "backend" / "config" / "update_public_key.txt")
        candidates += [
            parent / "backend" / "config" / "update_public_key.txt"
            for parent in Path(__file__).resolve().parents
        ]
        for f in candidates:
            if f.is_file():
                raw = f.read_text(encoding="utf-8").strip()
                break
    if not raw:
        return None
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        key_bytes = base64.b64decode(raw, validate=True)
        return Ed25519PublicKey.from_public_bytes(key_bytes)
    except Exception as exc:
        raise UpdateVerificationError(
            "更新包验签公钥配置无效（须为 base64 的 32 字节 Ed25519 公钥），拒绝应用热更新包"
        ) from exc


def _verify_signature(manifest: "UpdateManifest") -> None:
    """无公钥或无签名一律拒绝（fail-closed）；checksums 只防损坏不防伪造。"""
    import base64
    pub = _load_public_key()
    if pub is None:
        raise UpdateVerificationError("未配置更新包验签公钥，拒绝应用热更新包")
    if not manifest.signature:
        raise UpdateVerificationError("更新包缺少签名，拒绝应用")
    try:
        pub.verify(base64.b64decode(manifest.signature), _manifest_signing_bytes(manifest))
    except Exception as exc:
        raise UpdateVerificationError("更新包签名校验失败") from exc


class LzhUpdater:
    """增量差分热更新器"""

    @classmethod
    def check_update_from_feed(
        cls,
        current_version: str,
        feed_data: Dict[str, Any],
    ) -> UpdateCheckResult:
        """从 Feed 元数据对象检查是否存在兼容的可用更新"""
        latest_version = feed_data.get("latest_version", current_version)
        min_supported = feed_data.get("min_supported_version", "1.0.0")
        notes = feed_data.get("release_notes", "")
        download_url = feed_data.get("download_url")

        # 检查是否版本更高
        if _compare_versions(latest_version, current_version) > 0:
            # 检查当前版本是否满足最低兼容要求
            compatible = _compare_versions(current_version, min_supported) >= 0
            return UpdateCheckResult(
                has_update=True,
                current_version=current_version,
                latest_version=latest_version,
                download_url=download_url,
                release_notes=notes,
                is_compatible=compatible,
                error_message=None if compatible else f"当前版本 {current_version} 低于最低支持版本 {min_supported}，需完整重装",
            )

        return UpdateCheckResult(
            has_update=False,
            current_version=current_version,
            latest_version=latest_version,
            download_url=None,
            release_notes=notes,
            is_compatible=True,
        )

    @classmethod
    def create_bundle(
        cls,
        files_map: Dict[str, bytes],
        manifest_data: Dict[str, Any],
        output_path: Path,
    ) -> Path:
        """
        构建打包 .lzhupd 差分更新包：
        :param files_map: 相对路径 -> 文件字节内容
        :param manifest_data: manifest 元数据
        :param output_path: 输出文件路径
        """
        output_path.parent.mkdir(parents=True, exist_ok=True)
        checksums = {}
        actions = []

        for rel_path, content in files_map.items():
            norm_path = rel_path.replace("\\", "/").lstrip("/")
            checksums[norm_path] = _calculate_sha256(content)
            actions.append({"action": "patch", "path": norm_path})

        # 允许外部额外传入 delete 操作
        for extra_act in manifest_data.get("actions", []):
            if extra_act.get("action") == "delete":
                actions.append(extra_act)

        manifest = UpdateManifest(
            version=manifest_data.get("version", "1.1.0"),
            min_supported_version=manifest_data.get("min_supported_version", "1.0.0"),
            release_notes=manifest_data.get("release_notes", ""),
            checksums=checksums,
            actions=[UpdateAction(**a) for a in actions],
        )

        _sign_key = os.environ.get("LZH_UPDATE_SIGNING_KEY", "").strip()
        if _sign_key:
            import base64
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            _priv = Ed25519PrivateKey.from_private_bytes(base64.b64decode(_sign_key))
            manifest.signature = base64.b64encode(
                _priv.sign(_manifest_signing_bytes(manifest))).decode("ascii")

        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            # 写入 manifest.json
            zf.writestr("manifest.json", manifest.model_dump_json(indent=2))
            # 写入各更新文件
            for rel_path, content in files_map.items():
                norm_path = rel_path.replace("\\", "/").lstrip("/")
                zf.writestr(f"payload/{norm_path}", content)

        logger.info("[LzhUpdater] 成功打包差分更新包: %s, 包含 %d 个文件", output_path, len(files_map))
        return output_path

    @classmethod
    def verify_bundle(cls, bundle_path: Path, current_version: Optional[str] = None, require_signature: bool = True, enforce_patch_whitelist: bool = False) -> UpdateManifest:
        """
        严格校验 .lzhupd 更新包：
        1. 验证 zip 文件结构；
        2. 验证 manifest.json 格式与版本兼容性；
        3. 遍历 payload 中所有文件，逐一比对 SHA256。
        """
        if not bundle_path.exists():
            raise UpdateVerificationError(f"更新包文件不存在: {bundle_path}")

        try:
            with zipfile.ZipFile(bundle_path, "r") as zf:
                namelist = zf.namelist()
                if "manifest.json" not in namelist:
                    raise UpdateVerificationError("更新包损坏：缺少 manifest.json 清单文件")

                manifest_raw = zf.read("manifest.json").decode("utf-8")
                manifest_dict = json.loads(manifest_raw)
                manifest = UpdateManifest(**manifest_dict)
                if require_signature:
                    _verify_signature(manifest)
                for _a in manifest.actions:
                    _safe_rel_path(_a.path)
                    if enforce_patch_whitelist:
                        validate_patch_path(_a.path)
                for _p in manifest.checksums:
                    _safe_rel_path(_p)
                for _name in namelist:
                    if _name.startswith("payload/"):
                        _safe_rel_path(_name[len("payload/"):])

                # 兼容性检查
                if current_version and _compare_versions(current_version, manifest.min_supported_version) < 0:
                    raise UpdateVerificationError(
                        f"版本不兼容：当前版本 {current_version} 低于更新包最低支持基线 {manifest.min_supported_version}"
                    )

                # 校验每一个在 payload 里的文件 SHA256
                for rel_path, expected_sha in manifest.checksums.items():
                    payload_zip_path = f"payload/{rel_path}"
                    if payload_zip_path not in namelist:
                        raise UpdateVerificationError(f"更新包缺失文件: {payload_zip_path}")
                    actual_bytes = zf.read(payload_zip_path)
                    actual_sha = _calculate_sha256(actual_bytes)
                    if actual_sha != expected_sha:
                        raise UpdateVerificationError(
                            f"文件哈希校验失败 ({rel_path}): 期望 {expected_sha[:8]}, 实际 {actual_sha[:8]}"
                        )

                return manifest
        except zipfile.BadZipFile as e:
            raise UpdateVerificationError(f"无效的 ZIP 容器格式: {e}")
        except json.JSONDecodeError as e:
            raise UpdateVerificationError(f"manifest.json 解析失败: {e}")

    @classmethod
    def apply_bundle(
        cls,
        bundle_path: Path,
        target_root: Path,
        current_version: Optional[str] = None,
        create_backup: bool = True,
        require_signature: bool = True,
        enforce_patch_whitelist: bool = False,
    ) -> Dict[str, Any]:
        """
        原子安全应用更新包：
        1. 校验更新包及哈希；
        2. 备份即将被修改或删除的文件到临时备份目录；
        3. 执行文件写入与删除；
        4. 若遇到任何错误，自动从备份恢复，确保绝对不破坏用户环境；
        5. 成功后清除临时备份目录。
        """
        manifest = cls.verify_bundle(bundle_path, current_version=current_version, require_signature=require_signature, enforce_patch_whitelist=enforce_patch_whitelist)
        target_root = target_root.resolve()

        backup_dir = None
        applied_files = []
        deleted_files = []
        added_files = []  # 原本不存在、补丁新建的文件：回滚时必须删掉

        try:
            if create_backup:
                backup_dir = Path(tempfile.mkdtemp(prefix="lzh_update_backup_"))

            with zipfile.ZipFile(bundle_path, "r") as zf:
                # 第一阶段：备份所有被动刀的文件
                for action in manifest.actions:
                    target_file = _safe_join(target_root, action.path)
                    if target_file.exists() and backup_dir:
                        backup_target = _safe_join(backup_dir, action.path)
                        backup_target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(target_file, backup_target)

                # 第二阶段：应用动作
                for action in manifest.actions:
                    target_file = _safe_join(target_root, action.path)
                    if action.action in ("add", "patch"):
                        payload_path = f"payload/{_safe_rel_path(action.path)}"
                        content = zf.read(payload_path)
                        if not target_file.exists():
                            added_files.append(action.path)
                        target_file.parent.mkdir(parents=True, exist_ok=True)
                        # 写入目标文件
                        target_file.write_bytes(content)
                        applied_files.append(action.path)
                    elif action.action == "delete":
                        if target_file.is_dir():
                            raise UpdateApplyError(f"热更新不允许删除目录: {action.path}")
                        if target_file.exists():
                            target_file.unlink()
                            deleted_files.append(action.path)

            logger.info(
                "[LzhUpdater] 热更新成功升级至 v%s: 修改/新增 %d 文件, 删除 %d 文件",
                manifest.version,
                len(applied_files),
                len(deleted_files),
            )

            # 成功后清理备份
            if backup_dir and backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)

            return {
                "success": True,
                "version": manifest.version,
                "applied_files": applied_files,
                "deleted_files": deleted_files,
                "release_notes": manifest.release_notes,
            }

        except Exception as e:
            logger.error("[LzhUpdater] 更新应用失败，开始自动回滚: %s", e)
            # 触发回滚：先删补丁新建的文件，再恢复被改/被删的原文件
            try:
                for _added in added_files:
                    _added_file = _safe_join(target_root, _added)
                    if _added_file.is_file():
                        _added_file.unlink()
            except Exception as added_err:
                logger.critical("[LzhUpdater] 回滚删除新建文件异常: %s", added_err)
            if backup_dir and backup_dir.exists():
                try:
                    for root, _, files in os.walk(backup_dir):
                        for f in files:
                            backed_file = Path(root) / f
                            rel = backed_file.relative_to(backup_dir)
                            restore_target = _safe_join(target_root, rel.as_posix())
                            restore_target.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(backed_file, restore_target)
                    logger.info("[LzhUpdater] 已成功从备份目录全量恢复")
                except Exception as restore_err:
                    logger.critical("[LzhUpdater] 回滚恢复阶段发生严重异常: %s", restore_err)
                finally:
                    shutil.rmtree(backup_dir, ignore_errors=True)

            raise UpdateApplyError(f"更新应用失败并已执行回滚: {e}") from e


# ============================================================
# 热补丁分发：白名单 / 安装布局 / 自动查-下-验-应用客户端
# ============================================================
# 补丁 payload 路径 = 安装版 resources/ 相对路径。只允许真能生效的：
# - frontend/**            前端构建产物（resources/frontend，后端静态托管）
# - skills/**              技能库（resources/skills，LIZUI_SKILLS_DIR 指向它）
# - backend/_internal/contracts/**、config/contracts/**  产品/底座合同（运行时读盘）
# - backend/_internal/dsh/lzh-plugin/**                  DSH 插件模板（读盘）
# - backend/_internal/app/** 非 .py 数据文件（prompts/yaml/json/mjs，读盘）
# - backend/hotpatch_overlay/app/**/*.py  后端代码（启动期 overlay 加载，见 hotpatch_boot）
# 其余一律拒绝：桌面壳 asar、二进制 exe/dll/pyd、backend/bin、用户数据、
# model_config、验签公钥（换钥匙走整包）都不能热更。
_PATCH_WHITELIST_PREFIXES = (
    "frontend/",
    "skills/",
    "backend/_internal/contracts/",
    "backend/_internal/config/contracts/",
    "backend/_internal/dsh/lzh-plugin/",
    "backend/_internal/app/",
    "backend/hotpatch_overlay/app/",
)
_PATCH_FORBIDDEN_EXTS = (".exe", ".dll", ".pyd", ".msi", ".bat", ".cmd", ".ps1")


def validate_patch_path(raw: str) -> str:
    """校验补丁内路径在白名单内，返回规范化路径；不在则拒绝整包。"""
    p = _safe_rel_path(raw)
    if p.lower().endswith(_PATCH_FORBIDDEN_EXTS):
        raise UpdateVerificationError(f"热更新不允许二进制/脚本文件: {p}")
    if not any(p.startswith(prefix) for prefix in _PATCH_WHITELIST_PREFIXES):
        raise UpdateVerificationError(f"热更新路径不在白名单内（该文件热更不生效或不允许）: {p}")
    if p.startswith("backend/hotpatch_overlay/") and not p.endswith(".py"):
        raise UpdateVerificationError(f"overlay 只允许 .py 后端代码: {p}")
    if p.startswith("backend/_internal/app/") and p.endswith(".py"):
        raise UpdateVerificationError(
            f"冻结包内 .py 不会被 import，后端代码须走 overlay: {p}"
        )
    return p


def hotpatch_install_root() -> Path:
    """补丁应用根 = 安装版 resources/。测试/E2E 用 LZH_HOTPATCH_ROOT 改道。"""
    override = os.environ.get("LZH_HOTPATCH_ROOT", "").strip()
    if override:
        return Path(override)
    import sys

    if getattr(sys, "frozen", False):
        # sys.executable = resources/backend/libai-backend.exe
        return Path(sys.executable).parent.parent
    # 开发环境：仓库根（payload 仍是安装版布局，开发机应用仅供联调）
    return Path(__file__).resolve().parents[3]


def _hotpatch_state_path(root: Path) -> Path:
    return root / "backend" / "hotpatch_state.json"


def read_hotpatch_state(root: Optional[Path] = None) -> Dict[str, Any]:
    root = root or hotpatch_install_root()
    try:
        data = json.loads(_hotpatch_state_path(root).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _base_of(version: str) -> str:
    parts = str(version or "").strip().lstrip("v").split(".")
    return ".".join(parts[:3]) if len(parts) >= 3 else str(version or "")


def hotpatch_status() -> Dict[str, Any]:
    """当前补丁状态：整包版本 / 已应用补丁 / 生效版本。"""
    state = read_hotpatch_state()
    applied = str(state.get("applied_patch_version") or "")
    # 补丁只对同基线整包有效；整包升级后旧补丁自动失效（overlay 不再计入）
    if applied and _base_of(applied) != _base_of(CURRENT_APP_VERSION):
        applied = ""
    effective = applied or CURRENT_APP_VERSION
    return {
        "stage": "applied" if applied else "idle",
        "current_version": CURRENT_APP_VERSION,
        "effective_version": effective,
        "applied_patch_version": applied or None,
        "base_version": _base_of(CURRENT_APP_VERSION),
        "needs_restart": bool(state.get("needs_restart")) and bool(applied),
        "message": state.get("message") or "",
        "release_notes": state.get("release_notes") or "",
    }


_DEFAULT_PROXY_BASE = "https://libai-feedback.915376513.workers.dev/updates"
_MAX_PATCH_BYTES = 200 * 1024 * 1024
# 查补丁元信息超时/重试：整包检查是多节点并发探测+失败换节点，补丁只有一个
# Worker 节点，口径不能比整包苛刻——给足 60 秒，网络失败自动重试 1 次。
# （2026-12-22 实测：服务器 1 秒内回 404，用户本机到 workers.dev 慢，
# 旧口径单次 20 秒直接 timed out 并把英文甩给用户。）
_HOT_META_TIMEOUT = 60.0
_HOT_META_ATTEMPTS = 2
_HOT_META_RETRY_DELAY = 2.0
_HOT_DOWNLOAD_TIMEOUT = 120.0


def _hot_meta_url() -> str:
    override = os.environ.get("LZH_HOTPATCH_META_URL", "").strip()
    if override:
        return override
    base = os.environ.get("LZH_UPDATE_PROXY_BASE", "").strip() or _DEFAULT_PROXY_BASE
    return base.rstrip("/") + "/hot-meta"


def _resolve_download_url(meta: Dict[str, Any], meta_url: str) -> str:
    from urllib.parse import urljoin, urlparse

    raw = str(meta.get("download_url") or "").strip()
    if not raw and meta.get("file"):
        raw = "/updates/" + str(meta["file"])
    if not raw:
        raise UpdateVerificationError("补丁元信息缺少下载地址")
    url = urljoin(meta_url, raw)
    parsed = urlparse(url)
    meta_host = urlparse(meta_url).hostname
    allowed = {meta_host, "libai-feedback.915376513.workers.dev",
               "github.com", "objects.githubusercontent.com"}
    if parsed.hostname not in allowed:
        raise UpdateVerificationError(f"补丁下载地址不在允许域名内: {parsed.hostname}")
    if parsed.scheme != "https" and parsed.hostname not in ("127.0.0.1", "localhost"):
        raise UpdateVerificationError("补丁下载必须走 https")
    return url


def _friendly_hotpatch_network_error(err: Exception, phase: str) -> str:
    """网络异常翻成大白话中文，绝不把 httpx 英文原文（timed out 等）甩给用户。

    phase: "meta"（查补丁）/ "download"（下补丁）。原始异常只进日志。
    """
    import httpx

    if isinstance(err, httpx.TimeoutException):
        if phase == "download":
            return "补丁下载超时：网络慢，请稍后重试"
        return "查补丁超时：网络慢，已自动重试一次仍未连上，稍后会自动再试"
    if isinstance(err, httpx.TransportError):
        if phase == "download":
            return "补丁下载失败：连不上更新服务器，请检查网络后重试"
        return "查补丁失败：连不上更新服务器，请检查网络，稍后会自动再试"
    if phase == "download":
        return "补丁下载失败：网络异常，请稍后重试"
    return "查补丁失败：网络异常，稍后会自动再试"


def _fetch_hot_meta(meta_url: str):
    """查 hot-meta：60 秒超时，网络失败/服务器 5xx 自动重试 1 次。

    404 是正常应答（暂无补丁），不重试、不算失败，直接返回给调用方区分。
    """
    import httpx

    last_err: Optional[Exception] = None
    for attempt in range(_HOT_META_ATTEMPTS):
        try:
            with httpx.Client(timeout=_HOT_META_TIMEOUT,
                              follow_redirects=True) as client:
                resp = client.get(meta_url, headers={"Cache-Control": "no-cache"})
            if resp.status_code >= 500 and attempt + 1 < _HOT_META_ATTEMPTS:
                logger.warning("[HotPatch] 查补丁服务器返回 %s，自动重试",
                               resp.status_code)
                time.sleep(_HOT_META_RETRY_DELAY)
                continue
            return resp
        except httpx.TransportError as err:  # 含超时/连接失败
            last_err = err
            if attempt + 1 < _HOT_META_ATTEMPTS:
                logger.warning("[HotPatch] 查补丁网络失败（%s），自动重试", err)
                time.sleep(_HOT_META_RETRY_DELAY)
    assert last_err is not None
    raise last_err


def check_and_apply_hot_patch(apply: bool = True) -> Dict[str, Any]:
    """查 Worker hot-meta → 兼容判断 → 下载 → sha256 → 验签 → 应用。

    返回 stage: up-to-date / available / applied / incompatible / error。
    任何失败都如实返回 error + 中文原因，绝不假成功。
    优先级：补丁只服务同基线整包的小修；有整包新版时由前端先走整包，
    本函数只在整包无新版时被调用（基线不一致直接 incompatible）。
    """
    status = hotpatch_status()
    result: Dict[str, Any] = {
        "stage": "error",
        "current_version": CURRENT_APP_VERSION,
        "effective_version": status["effective_version"],
        "version": None,
        "base_version": status["base_version"],
        "release_notes": "",
        "message": "",
        "needs_restart": status["needs_restart"],
    }
    phase = "meta"
    try:
        import httpx

        meta_url = _hot_meta_url()
        resp = _fetch_hot_meta(meta_url)
        if resp.status_code == 404:
            result.update(stage="up-to-date", message="暂无热更新补丁")
            return result
        if resp.status_code != 200:
            result.update(
                message=f"查补丁失败：更新服务器暂时不可用（{resp.status_code}），稍后会自动再试",
                retryable=True)
            return result
        try:
            meta = resp.json()
        except ValueError:
            meta = None
        if not isinstance(meta, dict) or not meta.get("version"):
            result.update(message="查补丁失败：补丁元信息无效")
            return result

        patch_version = str(meta["version"]).lstrip("v")
        base_version = str(meta.get("base_version") or _base_of(patch_version)).lstrip("v")
        result.update(version=patch_version, base_version=base_version,
                      release_notes=str(meta.get("release_notes") or ""))

        if _base_of(base_version) != _base_of(CURRENT_APP_VERSION):
            result.update(
                stage="incompatible",
                message=f"补丁 v{patch_version} 面向 v{base_version}，当前 v{CURRENT_APP_VERSION} 不适用，请走整包更新",
            )
            return result
        if _compare_versions(patch_version, status["effective_version"]) <= 0:
            result.update(stage="up-to-date",
                          message=f"已是最新（v{status['effective_version']}）")
            return result
        if not apply:
            result.update(stage="available", message=f"发现补丁 v{patch_version}")
            return result

        download_url = _resolve_download_url(meta, meta_url)
        expected_sha = str(meta.get("sha256") or "").strip().lower()
        if not expected_sha:
            result.update(message="补丁元信息缺少 sha256，拒绝下载")
            return result

        phase = "download"
        root = hotpatch_install_root()
        tmp_dir = Path(tempfile.mkdtemp(prefix="lzh_hotpatch_"))
        bundle_path = tmp_dir / "patch.lzhupd"
        try:
            with httpx.Client(timeout=_HOT_DOWNLOAD_TIMEOUT,
                              follow_redirects=True) as client:
                with client.stream("GET", download_url) as dl:
                    if dl.status_code != 200:
                        result.update(message=f"补丁下载失败：服务器返回 {dl.status_code}")
                        return result
                    total = 0
                    with open(bundle_path, "wb") as fh:
                        for chunk in dl.iter_bytes(65536):
                            total += len(chunk)
                            if total > _MAX_PATCH_BYTES:
                                result.update(message="补丁包过大，拒绝应用")
                                return result
                            fh.write(chunk)
            actual_sha = _calculate_file_sha256(bundle_path)
            if actual_sha != expected_sha:
                result.update(message="补丁包校验失败（sha256 不一致），已拒绝应用")
                return result

            applied = LzhUpdater.apply_bundle(
                bundle_path,
                root,
                current_version=CURRENT_APP_VERSION,
                enforce_patch_whitelist=True,
            )
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        state = {
            "applied_patch_version": patch_version,
            "base_version": base_version,
            "applied_at": datetime.now().isoformat(),
            "needs_restart": True,
            "release_notes": result["release_notes"],
            "message": f"补丁 v{patch_version} 已应用，重启软件后生效",
            "applied_files": applied.get("applied_files", []),
            "deleted_files": applied.get("deleted_files", []),
        }
        state_path = _hotpatch_state_path(root)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        result.update(stage="applied", needs_restart=True,
                      effective_version=patch_version,
                      message=state["message"],
                      applied_files=state["applied_files"])
        return result
    except (UpdateVerificationError, UpdateApplyError) as err:
        result.update(message=f"补丁应用失败：{err}")
        return result
    except Exception as err:  # noqa: BLE001 - 网络等异常如实报，不静默
        # 原始异常（含英文 timed out 等）只进日志，给用户大白话中文；
        # retryable 让前端区分「网络问题稍后自动再试」与真失败。
        logger.warning("[HotPatch] 查/应用补丁异常(phase=%s): %s", phase, err)
        result.update(message=_friendly_hotpatch_network_error(err, phase),
                      retryable=True)
        return result
