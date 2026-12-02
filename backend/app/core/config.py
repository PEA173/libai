"""
梨最好食小说创作软件 - 配置管理模块
使用 pydantic-settings 管理应用配置

v9.8 路径全部委托给 paths.py（唯一真理来源）
"""

import secrets
from pathlib import Path
from typing import List, Optional

from pydantic_settings import BaseSettings

# v9.8 从 paths.py 导入绝对路径锚定（消除重复计算）
from app.core.paths import ROOT_DIR, DATA_DIR as _DATA_DIR, ENV_FILE_PATH


class Settings(BaseSettings):
    """应用配置"""

    # 应用基础配置
    APP_NAME: str = "梨最好食小说创作软件"
    DEBUG: bool = True

    # 数据库路径的唯一来源是 app/core/paths.py（DATABASE_PATH / LIZUI_DATA_DIR）。
    # 这里以前挂过一个 settings.DATABASE_URL：全仓零消费者，是死配置——
    # 它让人以为"改这个字段就能换库"，实际改了没有任何效果。已删。

    # 服务配置（安全修复：默认仅绑定 localhost）
    API_HOST: str = "127.0.0.1"
    # T-396：8000 是这套部署的**真实监听端口**（start-all.ps1 与各处 uvicorn 命令都是
    # --port 8000）。以前这里写 8001，非 uvicorn 进程（自检脚本 / 单测）里
    # dsh_bridge.resolve_gate_url 没有 --port 可读，只能读配置 ⇒ 门禁地址被算成
    # 没人监听的 8001 ⇒ spawn 前自检必失败 ⇒ 内核从不启动，
    # 用户侧表现成「AI 不会用工具」/「读取服务暂时不可用」。
    API_PORT: int = 8000

    # ---------- T-130：门禁地址（内核子进程回梨侧的唯一通道） ----------
    # 谁在设：部署者/安装器（写 backend/.env，本文件的 env_file 就指向它）或环境变量。
    # 干什么：dsh_bridge 在 **spawn 内核时**把它翻成 LZH_GATE_URL 注入子进程，
    #        内核侧插件只读那个注入值，插件里**不再写死 8000**。
    # 默认怎么算：两个字段都留空 ⇒ 由 dsh_bridge 按**后端实际监听地址**推导
    #        （LZH_BACKEND_PORT > GATE_PORT > uvicorn --port > API_PORT），
    #        优先级与来源说明的唯一真源是 dsh_bridge.resolve_gate_url。
    # 为什么不是代码常量：换端口是部署问题，不该需要改源码；而猜错端口比明确失败更糟
    #        ——内核会把每次工具调用判成「门禁不可达 ⇒ 拒绝」，模型于是对用户说「我做不到」。
    GATE_BASE_URL: str = ""  # 完整基地址，形如 http://127.0.0.1:8011（给了就赢过端口）
    GATE_PORT: int = 0  # 只给端口；0 = 不表态（交给实际监听地址）

    # CORS 配置
    CORS_ORIGINS: List[str] = ["*"]

    # 安全配置
    SECRET_KEY: str = secrets.token_urlsafe(32)

    # 数据目录（v9.8 使用 paths.py 绝对路径）
    DATA_DIR: str = str(_DATA_DIR)

    # LLM API Keys（通过 .env 文件注入）
    DEEPSEEK_API_KEY: Optional[str] = None
    OPENROUTER_API_KEY: Optional[str] = None
    MIMO_API_KEY: Optional[str] = None

    model_config = {
        "env_file": str(ENV_FILE_PATH),
        "env_file_encoding": "utf-8",
        "case_sensitive": True,
        "extra": "ignore",
    }

    @property
    def data_path(self) -> Path:
        """获取数据目录的 Path 对象（绝对路径）"""
        return Path(self.DATA_DIR)

    @property
    def root_path(self) -> Path:
        """获取项目根目录"""
        return ROOT_DIR


# 全局配置单例
settings = Settings()

# 安全修复：持久化 SECRET_KEY 到 .env（防止每次重启重新生成导致已签发 token 失效）
if not ENV_FILE_PATH.exists() or "SECRET_KEY" not in ENV_FILE_PATH.read_text(encoding="utf-8"):
    import logging as _logging_mod
    _sec_logger = _logging_mod.getLogger(__name__)
    try:
        with open(ENV_FILE_PATH, "a", encoding="utf-8") as _f:
            _f.write(f"\n# 安全密钥（自动生成，请勿删除）\nSECRET_KEY={settings.SECRET_KEY}\n")
        _sec_logger.info("[安全] SECRET_KEY 已持久化到 .env 文件")
    except Exception as _e:
        _sec_logger.warning(f"[安全] SECRET_KEY 持久化失败: {_e}")
