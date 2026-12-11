"""ranking_sources — 多平台榜单来源注册表与适配器（P1/P2 六平台账本）。

纪律（方案 docs/AI扫榜与排行榜优化方案_v2 · 第七节健康门）：
- 只读公开榜页，不登录、不破解验证码；
- 失败即 fail closed：解析不出完整榜单就抛错，绝不返回半份假榜；
- status 阶梯：planned（未实施）→ active（实机 dry-run 通过即上主界面）；
- 注册表恰好 6 家：起点 / 番茄 / 七猫 / 飞卢 / 晋江 / 知乎盐言；38 个榜单元型。
"""

from .registry import PLATFORM_SOURCES, SOURCES_DIR, get_source, iter_lists
from .status import load_status, record_dryrun, ui_status_of
from .sync_service import sync_all_active_sources, sync_source_list

__all__ = [
    "PLATFORM_SOURCES",
    "SOURCES_DIR",
    "get_source",
    "iter_lists",
    "load_status",
    "record_dryrun",
    "ui_status_of",
    "sync_source_list",
    "sync_all_active_sources",
]
