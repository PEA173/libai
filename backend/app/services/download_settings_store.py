"""
download_settings_store.py - 小说下载与导出全局配置存储（唯一真源）

覆盖 4 大分组 + 默认保存目录：
1. 段评导出（开关 / 最低点赞 / 每段条数 / EPUB 标记样式 / 分隔线 / 标题格式 / 导出说明 / 实际条数 / 书评页）
2. EPUB 排版（卷目录分组 / 内嵌插图 / 图片兼容模式 / 分册导出 / 行距 / 段间距 / 封面首页）
3. 封面（导出时另存封面图片）
4. 出错重试与通知（重试次数 / 重试间隔 / 下载失败系统通知）
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from typing import Any, Dict, Literal, Optional
from loguru import logger
from pydantic import BaseModel, Field

from app.services.novel_downloader import NOVELS_EXPORT_DIR

SOFTWARE_ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
DEFAULT_NOVELS_DOWNLOAD_DIR = os.path.join(SOFTWARE_ROOT_DIR, "novels")
DEFAULT_EXPORTS_DIR = os.path.join(SOFTWARE_ROOT_DIR, "exports")
_PERSIST_DATA_DIR = os.environ.get("LIZUI_DATA_DIR", "").strip() or os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "data")
)
PREFERENCES_FILE = os.path.abspath(
    os.path.join(_PERSIST_DATA_DIR, "download_preferences.json")
)

LEGACY_DEFAULT_DOWNLOAD_DIRS = {
    r"F:\Users\91537\Downloads\FanqieNovels",
    SOFTWARE_ROOT_DIR,
    os.path.abspath(NOVELS_EXPORT_DIR),
}


def ensure_root_novels_dir() -> str:
    """确保软件根目录下的 novels 专属目录存在，并与 backend/data/novels 连通。"""
    root_novels = DEFAULT_NOVELS_DOWNLOAD_DIR
    data_novels = os.path.abspath(NOVELS_EXPORT_DIR)
    os.makedirs(data_novels, exist_ok=True)
    if not os.path.exists(root_novels):
        try:
            if os.name == "nt":
                subprocess.run(
                    ["cmd", "/c", "mklink", "/J", root_novels, data_novels],
                    capture_output=True,
                    check=False,
                )
        except Exception as exc:
            logger.debug(f"[DownloadSettings] 建立 novels 联接异常: {exc}")
    if not os.path.exists(root_novels):
        os.makedirs(root_novels, exist_ok=True)
    return root_novels


def ensure_root_exports_dir() -> str:
    """确保软件根目录下的 exports 专属目录存在（对话导出与桌面端默认下载目录）。"""
    os.makedirs(DEFAULT_EXPORTS_DIR, exist_ok=True)
    return DEFAULT_EXPORTS_DIR


class DownloadExportSettings(BaseModel):
    """下载与导出完整配置"""

    # 基础目录（默认全部落在软件根目录内）
    download_dir: str = Field(default_factory=ensure_root_novels_dir)
    export_dir: str = Field(
        default_factory=ensure_root_exports_dir,
        description="对话记录与通用导出/下载的默认目录（默认位于软件根目录 exports 文件夹）",
    )
    export_ask_save_path: bool = Field(
        default=True,
        description="导出对话或下载文件时弹出“另存为”对话框自选目录",
    )

    # 1. 段评导出
    export_include_comments: bool = Field(default=False, description="导出 TXT / EPUB 时附带热门段评")
    comment_min_likes: int = Field(default=0, ge=0, le=1000000, description="段评最低点赞数")
    comment_max_per_paragraph: int = Field(default=5, ge=1, le=20, description="每段最多导出段评条数")
    comment_marker_style: Literal["blue_badge", "bubble_count", "plain_bracket"] = Field(
        default="blue_badge", description="EPUB 段评标记样式"
    )
    comment_divider: Literal["none", "dashed", "solid", "blank_line"] = Field(
        default="none", description="每条段评之间的分隔线"
    )
    comment_heading_style: Literal["index_with_orig", "index_only", "none"] = Field(
        default="index_with_orig", description="段评标题格式"
    )
    comment_write_chapter_note: bool = Field(default=True, description="每章写入“段评导出说明”")
    comment_show_exported_count: bool = Field(default=False, description="单独显示实际导出的段评数量")
    epub_include_book_reviews: bool = Field(default=False, description="EPUB 附带书评页")

    # 2. EPUB 排版
    epub_keep_volume_toc: bool = Field(default=True, description="导出 EPUB 时保留卷目录分组")
    epub_embed_illustrations: bool = Field(default=True, description="导出 EPUB 时下载并内嵌插图")
    epub_image_compat_mode: Literal["off", "jpeg", "png"] = Field(
        default="off", description="EPUB 图片兼容模式（将 WebP 转为 JPEG/PNG）"
    )
    epub_split_mode: Literal["none", "by_chapters_500", "by_chapters_1000", "by_size_10mb", "by_size_20mb"] = Field(
        default="none", description="EPUB 分册导出模式"
    )
    epub_line_height: Literal["default", "1.5", "1.6", "1.8", "2.0"] = Field(
        default="default", description="EPUB 行距"
    )
    epub_paragraph_spacing: Literal["default", "0", "0.4", "0.6", "0.8", "1.0"] = Field(
        default="default", description="EPUB 段间距（em）"
    )
    epub_embed_cover: bool = Field(default=True, description="将封面内嵌到 EPUB 并作为第一页")

    # 3. 封面
    export_save_cover_image: bool = Field(default=False, description="导出时同时保存封面图片")

    # 4. 出错重试与通知
    retry_count: int = Field(default=0, ge=0, le=10, description="下载出错自动重试次数")
    retry_interval_seconds: int = Field(default=30, ge=5, le=3600, description="每次重试前等待秒数")
    notify_on_download_failure: bool = Field(default=False, description="下载失败时弹系统通知")



class DownloadExportSettingsUpdate(BaseModel):
    """部分更新载荷"""

    download_dir: Optional[str] = None
    export_dir: Optional[str] = None
    export_ask_save_path: Optional[bool] = None
    export_include_comments: Optional[bool] = None
    comment_min_likes: Optional[int] = Field(default=None, ge=0, le=1000000)
    comment_max_per_paragraph: Optional[int] = Field(default=None, ge=1, le=20)
    comment_marker_style: Optional[Literal["blue_badge", "bubble_count", "plain_bracket"]] = None
    comment_divider: Optional[Literal["none", "dashed", "solid", "blank_line"]] = None
    comment_heading_style: Optional[Literal["index_with_orig", "index_only", "none"]] = None
    comment_write_chapter_note: Optional[bool] = None
    comment_show_exported_count: Optional[bool] = None
    epub_include_book_reviews: Optional[bool] = None
    epub_keep_volume_toc: Optional[bool] = None
    epub_embed_illustrations: Optional[bool] = None
    epub_image_compat_mode: Optional[Literal["off", "jpeg", "png"]] = None
    epub_split_mode: Optional[
        Literal["none", "by_chapters_500", "by_chapters_1000", "by_size_10mb", "by_size_20mb"]
    ] = None
    epub_line_height: Optional[Literal["default", "1.5", "1.6", "1.8", "2.0"]] = None
    epub_paragraph_spacing: Optional[Literal["default", "0", "0.4", "0.6", "0.8", "1.0"]] = None
    epub_embed_cover: Optional[bool] = None
    export_save_cover_image: Optional[bool] = None
    retry_count: Optional[int] = Field(default=None, ge=0, le=10)
    retry_interval_seconds: Optional[int] = Field(default=None, ge=5, le=3600)
    notify_on_download_failure: Optional[bool] = None


# 读-改-写必须串行：设置页每个字段独立 PUT，并发到达时无锁会互相覆盖丢改动
_SETTINGS_LOCK = threading.RLock()


def _save_settings_to_disk(settings: DownloadExportSettings) -> None:
    os.makedirs(os.path.dirname(PREFERENCES_FILE), exist_ok=True)
    # 原子落盘：先写临时文件再替换，防并发/崩溃写出半截 JSON
    tmp_path = f"{PREFERENCES_FILE}.tmp-{os.getpid()}-{threading.get_ident()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(settings.model_dump(), f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, PREFERENCES_FILE)


def get_download_settings() -> DownloadExportSettings:
    """读取当前下载与导出设置，缺失字段自动用默认值补全。"""
    default_dir = ensure_root_novels_dir()
    default_export_dir = ensure_root_exports_dir()
    if os.path.exists(PREFERENCES_FILE):
        try:
            with open(PREFERENCES_FILE, "r", encoding="utf-8") as f:
                raw: Dict[str, Any] = json.load(f) or {}
            saved_dir = str(raw.get("download_dir") or "").strip()
            if not saved_dir or saved_dir in LEGACY_DEFAULT_DOWNLOAD_DIRS:
                raw["download_dir"] = default_dir
            saved_export_dir = str(raw.get("export_dir") or "").strip()
            if not saved_export_dir:
                raw["export_dir"] = default_export_dir
            return DownloadExportSettings(**raw)
        except Exception as exc:
            logger.warning(f"[DownloadSettings] 读取配置失败，回退默认值: {exc}")
    return DownloadExportSettings(download_dir=default_dir, export_dir=default_export_dir)


def update_download_settings(patch: Dict[str, Any]) -> DownloadExportSettings:
    """合并更新并落盘保存下载与导出设置（加锁串行，防并发 PUT 互相覆盖）。"""
    with _SETTINGS_LOCK:
        current = get_download_settings().model_dump()
        for k, v in patch.items():
            if v is not None:
                current[k] = v
        if not str(current.get("download_dir") or "").strip():
            current["download_dir"] = ensure_root_novels_dir()
        if not str(current.get("export_dir") or "").strip():
            current["export_dir"] = ensure_root_exports_dir()
        updated = DownloadExportSettings(**current)
        _save_settings_to_disk(updated)
        return updated


def reset_download_settings() -> DownloadExportSettings:
    """恢复全部下载与导出设置为默认值并落盘。"""
    with _SETTINGS_LOCK:
        defaults = DownloadExportSettings(
            download_dir=ensure_root_novels_dir(),
            export_dir=ensure_root_exports_dir(),
        )
        _save_settings_to_disk(defaults)
        return defaults


def get_configured_download_dir() -> str:
    """用户在设置里选的小说下载目录（下载管线与 TXT/EPUB 导出共用此落点）。"""
    return get_download_settings().download_dir


def get_configured_export_dir() -> str:
    """用户在设置里选的通用导出目录（对话导出等）。"""
    return get_download_settings().export_dir
