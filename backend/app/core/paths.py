"""
梨最好食小说创作软件 - 路径与文件工具中心 (v9.8)
所有文件操作必须通过本模块，禁止使用相对路径。

职责:
  1. 锚定所有目录为绝对路径（兼容开发环境 + PyInstaller 打包）
  2. 提供 safe_save_json() 原子化保存（写临时文件 → fsync → 重命名）
  3. 提供 safe_load_json() 安全读取（文件不存在或损坏时返回默认值）
  4. 确保关键目录在首次使用时自动创建
"""

import json
import os
import sys
import tempfile
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

logger = logging.getLogger(__name__)

# ============================================================
# 根目录锚定（唯一真理来源）
# ============================================================

if getattr(sys, 'frozen', False):
    # PyInstaller 打包后：可执行文件所在目录
    ROOT_DIR = Path(sys.executable).parent.absolute()
    REPO_ROOT = ROOT_DIR
else:
    # 开发环境：backend/app/core/paths.py → backend/
    ROOT_DIR = Path(__file__).parent.parent.parent.absolute()
    # 仓库主工作区（Monorepo Root）：涵盖 backend/、ui-frontend/、scripts/ 等
    _candidate_repo = ROOT_DIR.parent.absolute()
    if (_candidate_repo / "package.json").exists() or (_candidate_repo / "start-all.ps1").exists() or (_candidate_repo / "ui-frontend").exists():
        REPO_ROOT = _candidate_repo
    else:
        REPO_ROOT = ROOT_DIR

# 所有子目录（绝对路径，无相对路径）
APP_ROOT = ROOT_DIR  # 别名，兼容外部引用
# LIZUI_DATA_DIR / LIZUI_VAULTS_DIR：把可写数据整体搬到别处的唯一开关。
# app.db / crawler.db / incubation.db 全部挂在 DATA_DIR 下，所以改这一处就全搬走
# （e2e 独立数据目录靠它）。没设环境变量时与历史上的 ROOT_DIR/... 逐字节相同。
DATA_DIR       = Path(os.getenv("LIZUI_DATA_DIR") or (ROOT_DIR / "data"))
CONFIG_DIR     = Path(
    os.getenv("LIZUI_CONFIG_DIR")
    or (DATA_DIR / "config" if os.getenv("LIZUI_PACKAGED") == "1" else (ROOT_DIR / "config"))
)
LOG_DIR        = ROOT_DIR / "logs"
UPLOAD_DIR     = ROOT_DIR / "uploads"
CACHE_DIR      = ROOT_DIR / "cache"
CRASH_LOG_PATH = ROOT_DIR / "crash_report.log"

# ============================================================
# 软件目录内的运行期临时/缓存落点（T-183 = T-171 阶段 0；审计 A3/A4/A6-A11 + C1/C2/C3/C5）
# 用户规矩 D-25：一切数据只在软件目录内，唯一例外是用户自己在界面上选路径导出。
# 这里全是"每次运行重新生成、用完即删"的中间产物，所以搬动没有迁移动作。
# 改道方式（测试/E2E）：monkeypatch.setattr(paths, "TMP_DIR", tmp_path)。
# 因此**写入点一律在调用时取 module 属性**（paths.TMP_DIR），不要 from-import 常量。
# ============================================================
TMP_DIR                 = DATA_DIR / "tmp"            # A6/A7/A8/A9/A10 中转文件与工作目录
AGENT_REACH_DIR         = DATA_DIR / "agent-reach"    # A3 Agent-Reach 渠道配置目录
TOOL_RESULTS_DIR        = CACHE_DIR / "tool_results"  # A4 超长工具结果落盘二级存储
FONT_TMP_DIR            = CACHE_DIR / "fonts-tmp"     # A11 字形指纹比对临时字体
PLAYWRIGHT_BROWSERS_DIR = CACHE_DIR / "ms-playwright" # C1 Playwright 内核（安装期写入）
NPM_CACHE_DIR           = CACHE_DIR / "npm"           # C2 npm 包缓存
PNPM_STORE_DIR          = CACHE_DIR / "pnpm-store"    # C3 pnpm store（仓库内 .npmrc 同步）

# ============================================================
# T-192（审计 A5 + C6）：内置浏览器的「浏览数据」落点（登录状态 / cookie / 本地存储）
# 用户规矩 D-25：数据只在软件目录内 -> 从 %TEMP%\lzh_chrome_<随机> 搬到 DATA_DIR 下。
# 代价是里面就是番茄/起点等站点的登录 cookie，所以**整目录禁止备份/打包**
#（目录内有 DO-NOT-BACKUP.txt，备份脚本 backup_data.py 与 .gitignore 都要显式排除）。
# 同 A5/C6：内核自己的临时目录没有专用变量，只能靠子进程 TMP/TEMP 改道到 TMP_DIR。
# 改道方式（测试/E2E）：monkeypatch.setattr(paths, "DATA_DIR", tmp_path)，
# 所以**读取点一律在调用时取 module 属性**（paths.browser_profile_dir()）。
# ============================================================
BROWSER_PROFILE_DIR = DATA_DIR / "browser-profile"  # A5 浏览数据默认落点


def browser_profile_dir() -> Path:
    """内置浏览器的浏览数据根目录（调用时取 DATA_DIR，禁止 from-import 常量）。"""
    return DATA_DIR / "browser-profile"

# ============================================================
# T-184 = T-171 阶段 1：情节记忆 / AI-Reader-V2 的落点（审计 A1 / A2）
# 用户规矩 D-25：数据只在软件目录内。这两个曾经靠 ~/.novel_assistant、
# ~/.ai-reader-v2 兜底，现在一律落在 DATA_DIR 下。
# 下面的常量只是**默认值**：读写请走 episodic_memory_db_path() / ai_reader_data_dir()，
# 由它们在**调用时**取 module 属性 —— 这样 LIZUI_DATA_DIR 改道、
# monkeypatch.setattr(paths, "DATA_DIR", ...) 都能生效（禁止 from-import 常量）。
# ============================================================
EPISODIC_MEMORY_DB_PATH = DATA_DIR / "episodic_memory.db"   # A1 情节记忆库
AI_READER_DATA_DIR      = DATA_DIR                          # A2 reader.db / reader-chroma / reader-geonames
AI_READER_LEGACY_ARCHIVE_DIR = DATA_DIR / "legacy-ai-reader-v2"  # 旧版 ~/.ai-reader-v2 的存档落点

# 旧版落点：**只作为一次性迁移的只读源**，任何写入路径都不得引用。
LEGACY_EPISODIC_DIR = Path.home() / ".novel_assistant"
LEGACY_AI_READER_DIR = Path.home() / ".ai-reader-v2"

# ============================================================
# T-194 = T-171 阶段 2：DSH 内核 home（审计 A14）
# 用户规矩 D-25：会话记录 / profile 配置 / 插件安装位置 / 工作区都只在软件目录内。
# 这四类数据曾经写在软件目录之外的探针目录里，现在默认落在 DATA_DIR/dsh-home。
# 改道方式：LIZUI_DATA_DIR（整体搬数据根）或 DSH_HOME（只搬内核 home），
# 所以**读取一律调用 dsh_home_dir()**，在调用时取 DATA_DIR —— 禁止 from-import 常量
# （from-import 会把路径钉死在 import 时刻，monkeypatch.setattr(paths, "DATA_DIR") 就失效）。
# ============================================================
DSH_HOME_DIR = DATA_DIR / "dsh-home"          # A14 DSH 内核 home（默认值）


def dsh_home_dir() -> Path:
    """DSH 内核 home 的默认落点（调用时取 DATA_DIR，禁止 from-import 常量）。"""
    return DATA_DIR / "dsh-home"


def episodic_memory_db_path() -> Path:
    """情节记忆库路径（调用时取 DATA_DIR，禁止 from-import 常量）。"""
    return DATA_DIR / "episodic_memory.db"


def ai_reader_data_dir() -> Path:
    """AI-Reader-V2 数据目录（调用时取 DATA_DIR，禁止 from-import 常量）。"""
    return DATA_DIR


def ai_reader_legacy_archive_dir() -> Path:
    """旧版 ~/.ai-reader-v2 数据搬入软件目录后的存档目录。"""
    return DATA_DIR / "legacy-ai-reader-v2"


# 关键文件
# MODEL_CONFIG_PATH 只是**默认值**常量。读写必须调用 model_config_path()：
# 那个函数是唯一入口，LZH_MODEL_CONFIG_PATH 可整体改道（测试隔离 / e2e / 多实例）。
MODEL_CONFIG_PATH = CONFIG_DIR / "model_config.json"
DATABASE_PATH     = DATA_DIR / "app.db"
CRAWLER_DB_PATH   = DATA_DIR / "crawler.db"
ENV_FILE_PATH     = ROOT_DIR / ".env"

def model_config_path() -> Path:
    """模型配置文件（用户真实配置）路径的**唯一入口**。

    优先级：LZH_MODEL_CONFIG_PATH 环境变量 → backend/config/model_config.json。
    这个文件被 .gitignore 忽略（内含加密的 API key），是用户在「设置 → 模型管理」
    里配的全部模型；测试/夹具一律通过该变量改道到 tmp，禁止各自拼路径。
    """
    override = (os.getenv("LZH_MODEL_CONFIG_PATH") or "").strip()
    if override:
        return Path(os.path.abspath(os.path.expanduser(override)))
    return MODEL_CONFIG_PATH


def get_novel_assistant_db_path() -> Path:
    """获取小说辅助数据库路径，优先读取环境变量 NOVEL_ASSISTANT_DB_PATH 与 LIZUI_DATA_DIR"""
    custom = os.getenv("NOVEL_ASSISTANT_DB_PATH")
    if custom:
        return Path(custom)
    return DATA_DIR / "novel_assistant.db"

NOVEL_ASSISTANT_DB_PATH = get_novel_assistant_db_path()

# 世界模型 per-novel 独立 db 根目录（vaults/{novel_id}/world_model.db）
# 它不在 DATA_DIR 下面（历史上就是 ROOT_DIR/vaults），所以要单独一个变量；
# e2e 隔离时两个都要设。没设时与改动前逐字节相同。
VAULTS_DIR = Path(os.getenv("LIZUI_VAULTS_DIR") or (ROOT_DIR / "vaults"))

# ============================================================
# 技能数据根目录（2026-10-23 用户口径：必须落在**软件根目录下的 skills/ 文件夹**）
# 这是技能数据的唯一真源：内置技能包 / 自定义技能 / 自动学习技能全部在此，
# 不再分散到 backend/app/config/skills、~/.novel_assistant/skills、GEPA 私有目录。
# 目录结构（扁平）：skills/<skill_id>/SKILL.md（frontmatter 携带 source=builtin|curator|gepa）
# LIZUI_SKILLS_DIR 是把它整体搬到别处的唯一开关（e2e 隔离用）。
# ============================================================
SKILLS_ROOT = Path(os.getenv("LIZUI_SKILLS_DIR") or (REPO_ROOT / "skills"))


def is_test_environment() -> bool:
    """判定当前是否处于测试/自动化环境"""
    return (
        "PYTEST_CURRENT_TEST" in os.environ
        or os.getenv("TESTING") == "1"
        or os.getenv("E2E_ISOLATED") == "1"
        or "pytest" in sys.modules
    )


def is_in_memory_db(db_path: Any) -> bool:
    """判定是否为内存数据库"""
    if not db_path:
        return True
    s = str(db_path).strip()
    return s == ":memory:" or s.startswith("file::memory:") or "mode=memory" in s


def assert_not_production_db(db_path: Any) -> None:
    """在自动化测试/E2E环境下，严格禁止连接真实生产数据库。
    任何数据库连接只要解析到真实生产数据路径 (backend/data/* 或 backend/vaults/*)，
    立即抛出致命异常阻断测试，严禁静默回退或继续。无法解析或检测不到隔离标记时明确失败。
    """
    if is_test_environment():
        if is_in_memory_db(db_path):
            return

        prod_data = (ROOT_DIR / "data").resolve()
        prod_vaults = (ROOT_DIR / "vaults").resolve()

        try:
            raw_path = str(db_path).strip()
            if raw_path.startswith("file:"):
                raw_path = raw_path[5:].split("?")[0]
            if not raw_path or raw_path == ":memory:":
                return
            target = Path(raw_path).resolve()
        except Exception as e:
            raise RuntimeError(
                f"[DATABASE ISOLATION VIOLATION] 数据库路径无法解析为安全目标: {db_path} ({e})"
            )

        if target == prod_data or prod_data in target.parents:
            raise RuntimeError(
                f"[DATABASE ISOLATION VIOLATION] 检测到测试进程试图连接真实生产数据目录下的数据库: {target} (原入参: {db_path})。"
                f"单测与E2E必须在临时数据库 (tmp_path / :memory: / 隔离目录) 中运行，严禁污染生产数据！"
            )
        if target == prod_vaults or prod_vaults in target.parents:
            raise RuntimeError(
                f"[DATABASE ISOLATION VIOLATION] 检测到测试进程试图连接真实生产 vaults 目录下的数据库: {target} (原入参: {db_path})。"
                f"单测与E2E必须在临时 vaults (tmp_path / 隔离目录) 中运行，严禁污染生产数据！"
            )

# ============================================================
# 目录自愈：首次使用时自动创建
# ============================================================

def ensure_dirs():
    """确保所有关键目录存在（启动时调用一次即可）"""
    for d in [DATA_DIR, CONFIG_DIR, LOG_DIR, UPLOAD_DIR, CACHE_DIR, VAULTS_DIR, SKILLS_ROOT]:
        d.mkdir(parents=True, exist_ok=True)

# 启动时立即创建
ensure_dirs()


# ============================================================
# 世界模型 per-novel 路径访问（vaults/{novel_id}/...）
# ============================================================

def get_world_model_db_path(novel_id: str) -> Path:
    """获取 per-novel world_model.db 绝对路径"""
    p = VAULTS_DIR / novel_id / "world_model.db"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def get_vault_dir(novel_id: str) -> Path:
    """获取 per-novel vault 目录绝对路径"""
    p = VAULTS_DIR / novel_id
    p.mkdir(parents=True, exist_ok=True)
    return p


# ============================================================
# 原子化 JSON 保存（写临时文件 → fsync → 重命名）
# ============================================================

def safe_save_json(path: Path, data: dict) -> bool:
    """
    原子化保存 JSON 文件。

    流程:
      1. 在目标目录创建临时文件
      2. 写入 JSON 内容
      3. flush + fsync 强制刷入磁盘硬件
      4. os.replace 原子化重命名覆盖原文件

    优点:
      - 写入中断不会损坏原文件（临时文件会被丢弃）
      - os.replace 在 Windows/Linux 均为原子操作
      - 其他进程读取原文件时始终看到完整内容

    返回: True 成功 / False 失败
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)

        temp_fd, temp_path = tempfile.mkstemp(
            suffix=".json.tmp",
            dir=str(path.parent),
        )
        try:
            with os.fdopen(temp_fd, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, str(path))
            return True
        except Exception:
            # 清理临时文件
            try:
                os.unlink(temp_path)
            except OSError as exc:
                logger.debug("[paths] Suppressed: %s", exc)
            raise
    except Exception as e:
        logger.error(f"[paths] 原子化保存失败: {path} → {e}")
        return False


# D-16：配置损坏回默认的留痕登记（进程内）。健康诊断读它明示
# 「哪份配置坏了、已回退默认、原文件备份在哪」，不再只有一行日志。
_CONFIG_RECOVERIES: list[dict] = []
_CONFIG_RECOVERY_KEYS: set[tuple[str, int, int]] = set()


def config_recovery_events() -> list[dict]:
    """本进程内发生过的配置损坏回默认事件（副本）。"""
    return [dict(e) for e in _CONFIG_RECOVERIES]


def _backup_corrupt_config(path: Path, error: Exception) -> Optional[Path]:
    """把损坏的配置文件原样备份为 <名>.corrupt-<时间戳>.bak 并登记事件。

    同一文件同一 mtime/size 只备份一次，避免高频读取刷出一堆备份；
    备份失败不阻断回默认，但事件里 backup=None 如实标注。
    """
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        key = (str(path), 0, 0)
    if key in _CONFIG_RECOVERY_KEYS:
        for event in _CONFIG_RECOVERIES:
            if event.get("path") == str(path):
                return Path(event["backup"]) if event.get("backup") else None
        return None
    _CONFIG_RECOVERY_KEYS.add(key)
    backup: Optional[Path] = None
    try:
        import datetime as _dt
        import shutil as _shutil

        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = path.with_name(f"{path.name}.corrupt-{stamp}.bak")
        _shutil.copy2(path, backup)
    except OSError as exc:
        logger.error(f"[paths] 损坏配置备份失败: {path} → {exc}")
        backup = None
    import datetime as _dt2

    _CONFIG_RECOVERIES.append({
        "path": str(path),
        "backup": str(backup) if backup else None,
        "error": f"{type(error).__name__}: {error}",
        "at": _dt2.datetime.now().isoformat(timespec="seconds"),
    })
    return backup


def safe_load_json(path: Path, default: dict = None) -> dict:
    """
    安全读取 JSON 文件。

    - 文件不存在 → 返回 default
    - JSON 解析失败 → 原文件备份 .corrupt-*.bak + 登记恢复事件（健康页明示）
      + 返回 default（D-16：不再静默回默认让用户以为配置凭空消失）
    - IO 读取失败 → 返回 default + 记录警告（不备份，可能只是暂时不可读）
    - 成功 → 返回解析后的 dict
    """
    if default is None:
        default = {}

    if not path.exists():
        return default

    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        backup = _backup_corrupt_config(path, e)
        logger.error(
            f"[paths] 配置文件损坏，已回退默认值: {path} → {e}"
            + (f"；原文件已备份到 {backup}" if backup else "；备份失败"))
        return default
    except IOError as e:
        logger.warning(f"[paths] JSON 读取失败，返回默认值: {path} → {e}")
        return default


def normalize_cross_platform_path(path_input: Union[str, Path]) -> Path:
    """
    跨平台规范化路径，清理 Windows 常见粘连引号、混用斜杠等。
    """
    if isinstance(path_input, Path):
        return path_input
    s = str(path_input).strip()
    if (s.startswith('"') and s.endswith('"')) or (s.startswith("'") and s.endswith("'")):
        s = s[1:-1].strip()
    return Path(s)


def safe_move_file(src: Union[str, Path], dst: Union[str, Path]) -> bool:
    """
    Windows 跨盘符安全移动文件：
    解决 os.replace 在跨卷（如从 C: 移至 D: 或 E:）时抛出 [WinError 17] 的系统缺陷。
    优先同卷原子 replace，跨卷自动回退至复制并删除。
    """
    import shutil
    src_p = Path(src)
    dst_p = Path(dst)
    if not src_p.exists():
        logger.warning(f"[paths] 源文件不存在无法移动: {src_p}")
        return False

    try:
        dst_p.parent.mkdir(parents=True, exist_ok=True)
        # 1. 优先尝试原子重命名（同物理卷下速度最快且原子化）
        try:
            os.replace(src_p, dst_p)
            return True
        except OSError as os_err:
            # 捕获 Windows WinError 17 (跨盘符移动) 或 POSIX EXDEV
            if getattr(os_err, "winerror", None) == 17 or getattr(os_err, "errno", None) == 18 or src_p.drive != dst_p.drive:
                logger.info(f"[paths] 检测到跨磁盘卷移动: {src_p.drive} -> {dst_p.drive}，启用流式复制回退")
                if dst_p.exists():
                    dst_p.unlink()
                shutil.copy2(src_p, dst_p)
                src_p.unlink()
                return True
            raise
    except Exception as e:
        logger.error(f"[paths] 跨卷移动文件失败: {src_p} -> {dst_p}, 错误: {e}")
        return False


# ============================================================
# 便捷路径访问（供其他模块 import）
# ============================================================

def get_data_path(sub: str = "") -> Path:
    """获取 data/ 下的子路径，自动创建目录"""
    p = DATA_DIR / sub if sub else DATA_DIR
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


# ============================================================================
# T-259 可选本地引擎（strata）的**固定路径**：唯一真源
# ============================================================================
# 纪律：引擎本体与本地模型都必须待在**软件目录内**（数据就地，D-25），
# 不许读用户任意路径、不许写系统目录。全项目只在这里定义这两个落点，
# 业务代码一律通过 app.core.paths 取，禁止散落硬编码。
STRATA_ENGINE_SUBDIR = Path("data") / "engines" / "strata"
STRATA_MODEL_SUBDIR = Path("data") / "models" / "strata"


def strata_engine_root() -> Path:
    """引擎根目录：data/engines/strata（下面是按 GPU 变体分的子目录）。"""
    return DATA_DIR / "engines" / "strata"


def strata_engine_dir(variant: str = "") -> Path:
    """某个 GPU 变体的引擎目录；variant 为空时返回根目录。"""
    root = strata_engine_root()
    return root / variant if variant else root


def strata_models_dir() -> Path:
    """本地模型的**唯一**目录：data/models/strata/<模型名>/。"""
    return DATA_DIR / "models" / "strata"


def strata_data_dir() -> Path:
    """引擎自己的运行数据目录（上游默认写用户本地应用数据目录，我们强制改到这里）。

    启动时通过 STRATA_DATA_DIR / STRATA_COMPONENTS_DIR 注入给子进程，数据就地（D-25）。
    """
    return DATA_DIR / "strata-data"


def strata_ready_file() -> Path:
    """上游 --ready-file 的落点：引擎自己写它表示「起来了」。"""
    return strata_data_dir() / "engine-ready.json"


def strata_models_subdir() -> str:
    return STRATA_MODEL_SUBDIR.as_posix()


def path_readable(path: Any) -> bool:
    """目录/文件是否真的可读（存在且能列举 / 能打开）。"""
    try:
        probe_path = Path(path)
        if probe_path.is_file():
            with open(probe_path, "rb") as fh:
                fh.read(1)
            return True
        return probe_path.is_dir() and any(True for _ in probe_path.iterdir())
    except OSError:
        return False


def path_writable(path: Any) -> bool:
    """目录是否可写：真的建一个临时文件再删掉，不靠权限位猜。"""
    try:
        probe_dir = Path(path)
        probe_dir.mkdir(parents=True, exist_ok=True)
        probe_file = probe_dir / ".write_probe"
        probe_file.write_bytes(b"1")
        probe_file.unlink()
        return True
    except OSError:
        return False


def is_inside_app_dir(path: Any) -> bool:
    """路径是否落在软件数据目录内（固定路径方案的硬约束）。"""
    try:
        return Path(path).resolve().is_relative_to(DATA_DIR.resolve())
    except (OSError, ValueError):
        return False


def strata_paths_report() -> Dict[str, Any]:
    """两个固定落点的实况（给状态页与验收看，路径不猜）。"""
    engines = strata_engine_root()
    models = strata_models_dir()
    return {
        "engines_dir": str(engines),
        "engines_dir_relative": STRATA_ENGINE_SUBDIR.as_posix(),
        "engines_dir_exists": engines.is_dir(),
        "engines_dir_readable": path_readable(engines),
        "engines_dir_writable": path_writable(engines),
        "models_dir": str(models),
        "models_dir_relative": STRATA_MODEL_SUBDIR.as_posix(),
        "models_dir_exists": models.is_dir(),
        "models_dir_readable": path_readable(models),
        "models_dir_writable": path_writable(models),
        "inside_app_dir": is_inside_app_dir(models) and is_inside_app_dir(engines),
    }


def get_config_path(sub: str = "") -> Path:
    """获取 config/ 下的子路径，自动创建目录"""
    p = CONFIG_DIR / sub if sub else CONFIG_DIR
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


# ============================================================
# 工作区信任模型与物理边界解析 (VS Code / Claude Code 对标)
# ============================================================

_WINDOWS_RESERVED_NAMES: Set[str] = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(10)),
    *(f"LPT{i}" for i in range(10)),
}


def get_trusted_workspace_roots(novel_id: Any = None) -> List[Path]:
    """
    对标 VS Code / Claude Code 工作区信任模型（Workspace Trust）。
    返回当前受信任的所有工作区物理根目录列表：
      1. REPO_ROOT (Monorepo 代码仓库主目录，涵盖前端/后端/根脚本)
      2. ROOT_DIR (backend/ 目录)
      3. DATA_DIR (应用数据目录)
      4. VAULTS_DIR (小说库与世界模型目录；若指定 novel_id，优先包含特定小说目录)
    """
    roots: List[Path] = []
    candidates = [REPO_ROOT, ROOT_DIR, DATA_DIR, VAULTS_DIR]
    if novel_id:
        novel_vault = VAULTS_DIR / str(novel_id)
        try:
            novel_vault.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.debug(f"[paths] 创建 novel vault 目录失败: {e}")
        candidates.append(novel_vault)

    for r in candidates:
        if r and r.exists():
            resolved = r.resolve()
            if resolved not in roots:
                roots.append(resolved)
    return roots


def resolve_workspace_path(
    target_path_str: Union[str, Path],
    base_dir: Optional[Union[str, Path]] = None,
    novel_id: Any = None,
) -> Tuple[bool, Path, str]:
    """
    规范化物理路径解析与边界安全校验（对标 Claude Code / VS Code 安全沙箱）。
    防范风险：
      1. 路径穿越逃逸（../ 穿越）
      2. 符号链接逃逸（symlink / junction / hardlink）
      3. Windows 设备名注入 (CON, PRN, NUL 等) 与数据流注入 (::$DATA)
      4. UNC 外部网络共享路径 (\\\\server\\share)
    
    返回: (is_trusted, resolved_path, reason)
    """
    if not target_path_str or not str(target_path_str).strip():
        fallback = (Path(base_dir).resolve() if base_dir else REPO_ROOT.resolve())
        return True, fallback, "空路径回退至基础工作区"

    clean_str = str(target_path_str).strip()

    # 1. 拦截 UNC 外部网络路径
    if clean_str.startswith(("\\\\", "//")):
        return False, Path(clean_str), f"安全拦截：禁止访问 UNC 网络路径 '{clean_str}'"

    # 2. 拦截 Windows 备用数据流 (Alternate Data Streams)
    if "::$DATA" in clean_str or ":$DATA" in clean_str:
        return False, Path(clean_str), f"安全拦截：禁止使用 NTFS 数据流语法 '{clean_str}'"

    # 3. 拦截 Windows 保留设备文件名
    raw_path = Path(clean_str)
    for part in raw_path.parts:
        base_name = part.split(".")[0].upper()
        if base_name in _WINDOWS_RESERVED_NAMES:
            return False, raw_path, f"安全拦截：路径包含 Windows 保留设备名 '{base_name}'"

    # 4. 解析绝对物理路径 (resolve 消除 .. 与符号链接)
    try:
        if not raw_path.is_absolute():
            anchor = Path(base_dir).resolve() if base_dir else REPO_ROOT.resolve()
            resolved = (anchor / raw_path).resolve()
        else:
            resolved = raw_path.resolve()
    except Exception as e:
        return False, raw_path, f"安全拦截：路径规范化解析异常: {e}"

    # 5. 校验是否属于受信任的工作区根目录之一
    trusted_roots = get_trusted_workspace_roots(novel_id=novel_id)
    is_trusted = False
    matched_root = None
    for tr in trusted_roots:
        try:
            resolved.relative_to(tr)
            is_trusted = True
            matched_root = tr
            break
        except ValueError:
            continue

    if not is_trusted:
        return False, resolved, f"安全拦截：指定工作目录 '{clean_str}' 超出允许的项目边界，执行被阻止。"

    return True, resolved, f"受信任路径（归属工作区: {matched_root}）"


# ============================================================
# 系统文件强制保护层 (Claude Code bypassPermissions / Trae SOS 对标)
# 该层独立于工作区信任模型与任何权限档位，完全权限下同样强制生效，
# 不可通过 agent_security_policy 的任何配置关闭。
# ============================================================

# 凭据/密钥类敏感文件匹配（文件名小写精确匹配 + 后缀匹配）
_SENSITIVE_FILE_NAMES: Set[str] = {
    ".env", ".env.local", ".env.production", "credentials.json",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519",
    ".npmrc", ".pypirc", "wallet.dat", "known_hosts",
}
_SENSITIVE_FILE_SUFFIXES: Tuple[str, ...] = (
    ".pem", ".key", ".pfx", ".p12", ".kdbx", ".keystore", ".jks",
)


def get_protected_system_paths() -> List[Path]:
    """
    返回操作系统关键目录保护清单（即使完全权限也不可写、不可被终端命令破坏）。
    覆盖：Windows 系统目录、Program Files、ProgramData、用户凭据目录（.ssh/.aws/.gnupg）。
    """
    protected: List[Path] = []

    def _add(p: Optional[Path]) -> None:
        if not p:
            return
        try:
            resolved = p.resolve()
        except Exception:
            return
        if resolved not in protected:
            protected.append(resolved)

    # 1. Windows 系统目录（WINDIR，通常 C:\Windows，含 System32）
    windir = os.environ.get("WINDIR") or os.environ.get("winDir")
    if windir:
        _add(Path(windir))
    else:
        _add(Path("C:/Windows"))

    # 2. 程序安装目录
    for env_key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        pf = os.environ.get(env_key)
        if pf:
            _add(Path(pf))
    _add(Path("C:/Program Files"))
    _add(Path("C:/Program Files (x86)"))

    # 3. ProgramData 全局配置
    program_data = os.environ.get("ProgramData")
    if program_data:
        _add(Path(program_data))

    # 4. 用户凭据目录（.ssh / .aws / .gnupg）
    user_home = Path(os.environ.get("USERPROFILE") or os.path.expanduser("~"))
    for cred_dir in (".ssh", ".aws", ".gnupg", ".azure", ".kube"):
        _add(user_home / cred_dir)

    return protected


def is_protected_system_path(target: Union[str, Path]) -> Tuple[bool, str]:
    """
    判定路径是否命中系统关键目录保护清单。
    返回: (is_protected, reason)
    """
    if not target:
        return False, ""
    try:
        resolved = Path(str(target)).resolve()
    except Exception:
        return False, ""

    for protected in get_protected_system_paths():
        try:
            resolved.relative_to(protected)
            return True, f"路径 '{resolved}' 位于受保护系统目录 '{protected}' 内"
        except ValueError:
            continue
    return False, ""


def is_sensitive_file(target: Union[str, Path]) -> Tuple[bool, str]:
    """
    判定路径是否为凭据/密钥类敏感文件（.env、SSH 私钥、证书、密码库等）。
    对标 Claude Code 默认 deny .env 读取的策略。
    返回: (is_sensitive, reason)
    """
    if not target:
        return False, ""
    try:
        p = Path(str(target))
        name_lower = p.name.lower()
    except Exception:
        return False, ""

    if name_lower in _SENSITIVE_FILE_NAMES:
        return True, f"文件 '{p.name}' 属于凭据/密钥类敏感文件"
    if name_lower.startswith(".env"):
        return True, f"文件 '{p.name}' 属于环境变量凭据文件"
    if any(name_lower.endswith(suffix) for suffix in _SENSITIVE_FILE_SUFFIXES):
        return True, f"文件 '{p.name}' 属于密钥/证书类敏感文件"
    return False, ""
# ============================================================
# T-453 · D1：隔离自检（不信环境变量，只认实际生效的落点）
# ------------------------------------------------------------
# 由来（T-450 事故第 ① 步）：llm_helper 曾在 import 期
# `load_dotenv(ENV_FILE_PATH, override=True)`，把 backend/.env 里的 DSH_HOME
# 强写回 os.environ，覆盖测试栈当场设的隔离值 —— 于是「我设了环境变量」变成一句
# 假话，测试栈写进用户的 backend/data/dsh-home，内核路由被改成早已不存在的测试桩。
# 所以这里不再接受「环境变量说了算」：自检读的是**调用时真正生效**的路径，并在
# 「声明了隔离、落点却在用户真实目录」时让进程立即死掉（不许带病运行）。
# 调用方：app/main.py 启动自检 + e2e 测试栈启动自检（ui-frontend/e2e/loops/stack.ts）。
# ============================================================

#: 声明「本次运行是隔离实例」的开关。strict/1/on/true/yes 才算**严格**声明。
ISOLATION_MODE_ENV = "LIZUI_ISOLATION"
ISOLATION_STRICT_VALUES = frozenset({"strict", "1", "on", "true", "yes"})
# 「弱隔离」= 允许 DSH_HOME / model_config 落在真实目录，只有 DATA_DIR 必须隔离。
ISOLATION_WEAK_VALUES = frozenset({"weak", "isolated"})

#: 会把写入落点搬走的变量。dotenv 只许补齐缺失值，不许覆盖调用方已给的这些值。
ISOLATION_PATH_ENVS = (
    "LIZUI_DATA_DIR",
    "DSH_HOME",
    "LZH_MODEL_CONFIG_PATH",
    "LIZUI_VAULTS_DIR",
    "LIZUI_SKILLS_DIR",
)


class IsolationViolation(RuntimeError):
    """声明了隔离，实际落点却在用户真实目录 —— 调用方必须立即终止进程。"""


def real_data_dir() -> Path:
    """用户真实数据目录（仓库 backend/data）。锚定值，不读环境变量。"""
    return ROOT_DIR / "data"


def real_config_dir() -> Path:
    """用户真实配置目录（仓库 backend/config）。锚定值，不读环境变量。"""
    return CONFIG_DIR


def effective_isolation_paths() -> Dict[str, str]:
    """三个落点的**实际生效值**。

    口径与真实读写点一致：DATA_DIR 取本模块属性（monkeypatch 生效），
    DSH_HOME 取 dsh_bridge._dsh_home 的同一条规则（env 优先，否则 DATA_DIR/dsh-home），
    model_config 取唯一入口 model_config_path()。
    """
    dsh_env = (os.getenv("DSH_HOME") or "").strip()
    return {
        "DATA_DIR": str(DATA_DIR),
        "DSH_HOME": str(Path(dsh_env)) if dsh_env else str(dsh_home_dir()),
        "model_config": str(model_config_path()),
    }


def isolation_claim() -> Tuple[str, str]:
    """调用方是否声称自己是隔离实例：返回 (级别, 依据)。级别 = "" / "weak" / "strict"。"""
    raw = (os.getenv(ISOLATION_MODE_ENV) or "").strip().lower()
    if raw in ISOLATION_STRICT_VALUES:
        return "strict", f"{ISOLATION_MODE_ENV}={raw}"
    # 注意：不能只看"路径环境变量是否已设置"就当成隔离声明 ——
    # `.env` 里本来就写着部署默认值（DSH_HOME=backend/data/dsh-home 等），
    # load_dotenv 之后它们必然出现在 os.environ 里，于是生产启动会被误判成
    # "声明了隔离但落在真实目录"而拒绝启动（2026-11-04 实测 exit 3）。
    # 因此只认「显式声明」：LIZUI_ISOLATION=weak/strict、TESTING=1、E2E_ISOLATED=1；
    # 隔离栈按 T-453 的约定必须显式带 LIZUI_ISOLATION=strict。
    if raw in ISOLATION_WEAK_VALUES:
        return "weak", f"{ISOLATION_MODE_ENV}={raw}"
    if os.getenv("TESTING") == "1":
        return "weak", "TESTING=1"
    if os.getenv("E2E_ISOLATED") == "1":
        return "weak", "E2E_ISOLATED=1"
    return "", "未声明隔离"


def _lands_in(path: str, root: Path) -> bool:
    """path 是否落在 root 之下（解析符号链接；解析失败按「不在」处理）。"""
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def selfcheck_isolation(context: str = "startup") -> Dict[str, Any]:
    """打印实际生效的三个落点，并在隔离不合时抛 IsolationViolation（拒绝启动）。

    返回自检报告，可被测试直接断言：
        {context, claim, claim_source, paths, violations, warnings, ok}

    判定规则（**只看实际落点，不看环境变量怎么说**）：
      · strict（LIZUI_ISOLATION=strict）：DATA_DIR / DSH_HOME / model_config **任何一个**
        落在 backend/data 或 backend/config 之下 ⇒ 违约，立即拒绝启动。e2e 与测试栈
        用这一档，因为它要防的正是「环境声称隔离、实际写进用户目录」。
      · weak（LIZUI_DATA_DIR / DSH_HOME / LZH_MODEL_CONFIG_PATH 已设置，或
        TESTING=1 / E2E_ISOLATED=1）：只有 DATA_DIR 落在真实数据目录才算违约
        （用户的作品库、app.db、dsh-home、sessions 全在它下面）；DSH_HOME 与
        model_config 落在真实目录只记 WARNING —— 存量 pytest 套件确实还读真实
        model_config（历史债，见 docs/T-453-数据污染防线.md「已知遗留」）。
      · ""（未声明隔离，正常生产运行）：只打印，不拦。

    为什么用 print 而不是只走 logger：这一行是自证材料，必须在没有 logging 配置的
    场景（裸 import / 子进程 stdout）也留下痕迹，不允许静默。
    """
    claim, source = isolation_claim()
    paths = effective_isolation_paths()
    line = (
        f"[隔离自检] context={context} claim={claim or 'none'}({source}) "
        f"DATA_DIR={paths['DATA_DIR']} DSH_HOME={paths['DSH_HOME']} "
        f"model_config={paths['model_config']}"
    )
    print(line, flush=True)
    logger.info(line)

    violations: List[str] = []
    warnings: List[str] = []
    real_data, real_config = real_data_dir(), real_config_dir()
    for key in ("DATA_DIR", "DSH_HOME", "model_config"):
        where = ""
        if _lands_in(paths[key], real_data):
            where = str(real_data)
        elif _lands_in(paths[key], real_config):
            where = str(real_config)
        if not where:
            continue
        text = f"{key}={paths[key]} 落在用户真实目录 {where}"
        if claim == "strict" or (claim == "weak" and key == "DATA_DIR"):
            violations.append(text)
        else:
            warnings.append(text)

    for text in warnings:
        logger.warning("[隔离自检] 声明=%s(%s) 但 %s —— 本次按「仅告警」处理", claim, source, text)

    if violations:
        detail = "；".join(violations)
        logger.error(
            "[隔离自检] 拒绝启动：声明了隔离（%s，依据 %s），实际落点却命中用户真实目录：%s。"
            "典型原因：backend/.env 的 load_dotenv 覆盖了调用方设置的隔离变量。"
            "继续运行会污染用户数据，故立即退出。",
            claim,
            source,
            detail,
        )
        raise IsolationViolation(
            f"[隔离自检/{context}] 声明了隔离（{claim}，依据 {source}），"
            f"但实际落点命中用户真实目录：{detail}"
        )

    return {
        "context": context,
        "claim": claim,
        "claim_source": source,
        "paths": paths,
        "violations": violations,
        "warnings": warnings,
        "ok": True,
    }




# ============================================================
# 迁移遗留绝对路径自愈（2026-12-16，批次 DS 补丁）
# ------------------------------------------------------------
# 背景：工程从 G: 搬到 D: 后，backend/.env 的 DSH_HOME、harness.json 的插件
# install_path、dsh-home/profile 的 file: 依赖里都残留旧盘符绝对路径；运行期
# 它们会盖掉代码默认值，导致 profile/插件找不到。这里在启动期（import paths）
# 对固定白名单内的项目自有配置做一次幂等重映射：旧绝对路径在本机不存在时，
# 把路径里「backend 之后的相对段」按当前软件目录重算；找不到对应目标的保持原样。
# 只改白名单文件、只改确实失效的路径；隔离环境 / 单测 / LZH_DISABLE_PATH_HEAL=1 不跑。
# ============================================================

_ISOLATION_ENV_KEYS = ("LIZUI_DATA_DIR", "LIZUI_VAULTS_DIR", "DSH_HOME", "LZH_MODEL_CONFIG_PATH")
_ENV_PATH_KEYS = {
    "DSH_HOME",
    "LIZUI_DATA_DIR",
    "LIZUI_VAULTS_DIR",
    "LIZUI_CONFIG_DIR",
    "LZH_MODEL_CONFIG_PATH",
    "NOVEL_ASSISTANT_DB_PATH",
    "LIZUI_SKILLS_DIR",
}


def _stale_to_current_path(raw_path: str, *, root_dir: Path, repo_root: Path, data_dir: Path, config_dir: Path) -> Optional[Path]:
    """把旧盘符绝对路径映射到当前软件目录下的同类路径；无对应目标返回 None。"""
    text = (raw_path or "").strip()
    if not text or len(text) < 3 or text[1] != ":" or text[2] not in ("\\", "/"):
        return None
    try:
        if Path(text).exists():
            return None
    except OSError:
        return None
    segs = [s for s in text[3:].replace("\\", "/").split("/") if s]
    if not segs:
        return None
    lower = [s.lower() for s in segs]

    def _candidate_is_valid(cand: Path) -> bool:
        try:
            return cand.exists()
        except OSError:
            return False

    # 规则 1：路径含 backend 段 → 按 backend 之后的相对段映射到当前 root/data/config
    if "backend" in lower:
        idx = lower.index("backend")
        after = segs[idx + 1:]
        if after:
            head = after[0].lower()
            if head == "data" and len(after) > 1:
                cand = Path(data_dir).joinpath(*after[1:])
            elif head == "config" and len(after) > 1:
                cand = Path(config_dir).joinpath(*after[1:])
            else:
                cand = Path(root_dir).joinpath(*after)
            if _candidate_is_valid(cand):
                return cand

    # 规则 2：按当前锚点目录逐级尝试后缀（至少 2 段，避免把单个通用词误认成项目路径）
    for base in (root_dir, repo_root, data_dir, config_dir):
        base = Path(base)
        for cut in range(0, max(1, len(segs) - 1)):
            tail = segs[cut:]
            if len(tail) < 2:
                break
            cand = base.joinpath(*tail)
            if _candidate_is_valid(cand):
                return cand
    return None


def _remap_path_like_string(text: str, **anchors) -> str:
    """对单个字符串值做旧路径重映射（支持裸绝对路径与 file: 依赖前缀）。"""
    if not isinstance(text, str) or not text:
        return text
    prefix = ""
    raw = text
    if text.startswith("file:"):
        prefix = "file:"
        raw = text[len("file:"):]
    cand = _stale_to_current_path(raw, **anchors)
    if cand is None:
        return text
    use_forward = ("/" in raw and "\\" not in raw)
    rendered = cand.as_posix() if use_forward else str(cand)
    # 原始值带引号等包裹时只替换路径主体（本项目配置里都是纯值，这里保守处理）
    return prefix + rendered


def _remap_json_value(value: Any, changed_ref: List[bool], **anchors) -> Any:
    if isinstance(value, str):
        new_value = _remap_path_like_string(value, **anchors)
        if new_value != value:
            changed_ref[0] = True
        return new_value
    if isinstance(value, list):
        return [_remap_json_value(v, changed_ref, **anchors) for v in value]
    if isinstance(value, dict):
        return {k: _remap_json_value(v, changed_ref, **anchors) for k, v in value.items()}
    return value


def _write_text_atomic(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError as exc:
                logger.debug("[paths] 清理临时文件失败 %s: %s", tmp_name, exc)


def heal_stale_project_paths(
    *,
    root_dir: Optional[Path] = None,
    repo_root: Optional[Path] = None,
    data_dir: Optional[Path] = None,
    config_dir: Optional[Path] = None,
    env_file: Optional[Path] = None,
) -> List[str]:
    """把迁移遗留的旧绝对路径重写到当前软件目录，返回实际改动的文件路径列表。

    幂等：已是当前路径或目标在本机不存在的值一律不动。
    """
    anchors = {
        "root_dir": Path(root_dir) if root_dir is not None else ROOT_DIR,
        "repo_root": Path(repo_root) if repo_root is not None else REPO_ROOT,
        "data_dir": Path(data_dir) if data_dir is not None else DATA_DIR,
        "config_dir": Path(config_dir) if config_dir is not None else CONFIG_DIR,
    }
    touched: List[str] = []

    # 1) backend/.env：只处理路径类变量的裸绝对路径值
    env_path = Path(env_file) if env_file is not None else ENV_FILE_PATH
    try:
        if env_path.is_file():
            old_text = env_path.read_text(encoding="utf-8")
            out_lines: List[str] = []
            env_changed = False
            for line in old_text.splitlines(keepends=True):
                body = line.rstrip("\r\n")
                ending = line[len(body):]
                stripped = body.strip()
                if stripped and not stripped.startswith("#") and "=" in body:
                    key, _, value = body.partition("=")
                    key_clean = key.strip()
                    val_clean = value.strip()
                    if key_clean in _ENV_PATH_KEYS and val_clean and not val_clean.startswith(("{", "[")):
                        new_val = _remap_path_like_string(val_clean, **anchors)
                        if new_val != val_clean:
                            body = f"{key}={new_val}"
                            env_changed = True
                out_lines.append(body + ending)
            if env_changed:
                _write_text_atomic(env_path, "".join(out_lines))
                touched.append(str(env_path))
    except Exception as exc:  # noqa: BLE001 - 自愈失败不影响主流程
        logger.warning("[路径自愈] .env 处理失败：%s", exc)

    # 2) 配置 JSON + profile package.json
    json_targets: List[Path] = [anchors["config_dir"] / "harness.json"]
    profiles_dir = anchors["data_dir"] / "dsh-home" / "profiles"
    try:
        if profiles_dir.is_dir():
            json_targets.extend(sorted(profiles_dir.glob("*/package.json")))
    except OSError as exc:
        logger.debug("[路径自愈] 读取 profiles 目录失败 %s: %s", profiles_dir, exc)
    for target in json_targets:
        try:
            if not target.is_file():
                continue
            raw_text = target.read_text(encoding="utf-8")
            data = json.loads(raw_text)
            flag = [False]
            new_data = _remap_json_value(data, flag, **anchors)
            if flag[0]:
                _write_text_atomic(target, json.dumps(new_data, ensure_ascii=False, indent=2) + "\n")
                touched.append(str(target))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[路径自愈] %s 处理失败：%s", target, exc)

    return touched


def _auto_heal_stale_paths() -> None:
    """启动期自动执行（import paths 时）：隔离/测试环境跳过，避免污染真实配置。"""
    if (os.getenv("LZH_DISABLE_PATH_HEAL") or "").strip() == "1":
        return
    if "pytest" in sys.modules:
        return
    if any((os.getenv(k) or "").strip() for k in _ISOLATION_ENV_KEYS):
        return
    try:
        touched = heal_stale_project_paths()
        if touched:
            logger.info("[路径自愈] 已把旧绝对路径重映射到当前目录：%s", ", ".join(touched))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[路径自愈] 跳过：%s", exc)


_auto_heal_stale_paths()
