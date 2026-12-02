"""
测试公共配置与 Fixtures
提供数据库内存实例、Mock 数据、共享工具
"""
import os
import sys
import pytest
import asyncio
import sqlite3
import tempfile
from pathlib import Path
from typing import Optional
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

# 将 backend 目录与项目根同时加入 Python 路径：
# - 多数测试 `from app.xxx` 导入（需要 backend 目录）
# - world_model 系列 17 个测试 `from backend.app.xxx` 导入（需要项目根）
BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(PROJECT_ROOT))

# 彻底修复测试数据库隔离（P0-1 核心防护）：
# 在单测执行期间，必须在业务模块导入前准备独立的临时数据目录、临时 vault 目录及小说辅助数据库路径。
# 严禁任何数据库连接指向真实生产目录 (backend/data/* 或 backend/vaults/*)。
os.environ["TESTING"] = "1"
_prod_data_dir = (BACKEND_DIR / "data").resolve()
_prod_vaults_dir = (BACKEND_DIR / "vaults").resolve()

_env_data_dir = os.environ.get("LIZUI_DATA_DIR")
if not _env_data_dir or Path(_env_data_dir).resolve() == _prod_data_dir:
    _SESSION_TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="lizui_pytest_data_"))
    os.environ["LIZUI_DATA_DIR"] = str(_SESSION_TEST_DATA_DIR)
else:
    _SESSION_TEST_DATA_DIR = Path(_env_data_dir)

_env_vaults_dir = os.environ.get("LIZUI_VAULTS_DIR")
if not _env_vaults_dir or Path(_env_vaults_dir).resolve() == _prod_vaults_dir:
    _SESSION_TEST_VAULTS_DIR = Path(tempfile.mkdtemp(prefix="lizui_pytest_vaults_"))
    os.environ["LIZUI_VAULTS_DIR"] = str(_SESSION_TEST_VAULTS_DIR)
else:
    _SESSION_TEST_VAULTS_DIR = Path(_env_vaults_dir)

_env_novel_db = os.environ.get("NOVEL_ASSISTANT_DB_PATH")
if not _env_novel_db or Path(_env_novel_db).resolve().parent == _prod_data_dir:
    os.environ["NOVEL_ASSISTANT_DB_PATH"] = str(_SESSION_TEST_DATA_DIR / "novel_assistant.db")

# 同步初始化 app.core.paths 变量（若已导入或首次导入）
try:
    import app.core.paths as _paths
    _paths.DATA_DIR = _SESSION_TEST_DATA_DIR
    _paths.DATABASE_PATH = _SESSION_TEST_DATA_DIR / "app.db"
    _paths.CRAWLER_DB_PATH = _SESSION_TEST_DATA_DIR / "crawler.db"
    _paths.VAULTS_DIR = _SESSION_TEST_VAULTS_DIR
    _paths.NOVEL_ASSISTANT_DB_PATH = _SESSION_TEST_DATA_DIR / "novel_assistant.db"
except Exception:
    pass

try:
    import app.core.inference_journal as _ij
    _ij.JOURNAL_DIR = _SESSION_TEST_DATA_DIR / "inference_journal"
except Exception:
    pass

try:
    from app.services.novel_database import NovelDatabase
    NovelDatabase.reset_instance()
except Exception:
    pass

# 全局拦截 sqlite3.connect 与 aiosqlite.connect，测试模式下任何触碰生产数据库的操作一律 fail-closed
_orig_sqlite3_connect = sqlite3.connect
def _guarded_sqlite3_connect(database, *args, **kwargs):
    try:
        from app.core.paths import assert_not_production_db
        assert_not_production_db(database)
    except ImportError:
        pass
    return _orig_sqlite3_connect(database, *args, **kwargs)
sqlite3.connect = _guarded_sqlite3_connect

try:
    import aiosqlite
    _orig_aiosqlite_connect = aiosqlite.connect
    def _guarded_aiosqlite_connect(database, *args, **kwargs):
        try:
            from app.core.paths import assert_not_production_db
            assert_not_production_db(database)
        except ImportError:
            pass
        return _orig_aiosqlite_connect(database, *args, **kwargs)
    aiosqlite.connect = _guarded_aiosqlite_connect
except ImportError:
    pass


def pytest_sessionstart(session):
    """仅当**显式**给了 --basetemp 时预删该目录（带重试）。

    Windows 下 SQLite 句柄释放有瞬时占用，pytest 单次尝试不重试 → 数百个 setup 错误。
    但默认路径已从 pytest.ini 去掉：并行会话共用同一个 basetemp 时，后起的运行会删掉
    前一次正在用的临时库，直接 INTERNALERROR，整轮一个结果都不报——那是比红更糟的假信号。
    删除失败只告警，绝不向上抛：清理失败不该变成测试失败。
    """
    import shutil
    import time

    bt_opt = session.config.getoption("basetemp")
    if not bt_opt:
        return
    bt = Path(bt_opt)
    if not bt.exists():
        return
    for attempt in range(6):
        try:
            shutil.rmtree(bt)
            return
        except OSError as exc:
            if attempt == 5:
                print(f"[conftest] 警告：basetemp 预删除未完成（{bt}）：{exc}；"
                      f"tmp_path 用例可能报 setup 错误，必要时换 --basetemp 指向空目录")
                return
            time.sleep(2)

# ========== 榜单语料（T-080：测试环境必须有一份真语料）==========
# 为什么必须在 conftest 层面装：全新安装（用户还没扫过榜）时 crawler.db 不存在，
# 商业基准层的每个判据都会退化成"看起来正常的假数据"——
#   _title_rate 返回 1.0（语义变成"榜上都有先例"，判据全部放行）、
#   load_profile 恒 None（生成侧形状清单与游戏化先例整族静默失效）、
#   讲述腔算出"0 条 / 0.00%"（把没数据印成现场实测）。
# 所以测试环境统一把 tests/fixtures/crawler_board_snapshot.json.gz（真库 2210 本原样导出）
# 装成隔离的 crawler.db，让 services 层在"有语料"的真实条件下跑。
# 绝不回读 backend/data/crawler.db：那是活爬取产物（.gitignore *.db），且同目录测试明文禁止。
#
# 装在哪、给谁用：**单独一份语料库**，由 tests/services/conftest.py 逐用例指向它。
# 不写进默认的 CRAWLER_DB_PATH：那个位置是 app 自己 init_crawler_tables() 要建的库，
# 先把文件占住会让建表变成 no-op（tests/test_db_split.py 实测 no such column: platform）。
BOARD_SNAPSHOT = BACKEND_DIR / "tests" / "fixtures" / "crawler_board_snapshot.json.gz"
BOARD_SNAPSHOT_COLUMNS = ("book_id", "rank", "rank_type", "name", "category",
                          "words", "description", "updated_at")

# 商业基准层按 db 路径做进程级缓存；换库必须清，否则上一份语料的数字会跟着走。
_BOARD_CACHE_NAMES = (
    "_EVIDENCE_CACHE", "_BOARD_INTRO_CACHE", "_BOARD_TITLE_CACHE", "_BOARD_EN_CACHE",
    "_VOICE_RATE_CACHE", "_TITLE_RATE_CACHE",
)


def reset_board_caches(sample_n: int = 0) -> None:
    """清空商业基准层的语料缓存（换库 / 换语言环境后必须调用）。"""
    try:
        from app.services import commercial_benchmark as cb
    except Exception:
        return
    for name in _BOARD_CACHE_NAMES:
        getattr(cb, name, {}).clear()
    if hasattr(cb, "_VOICE_SAMPLE_N"):
        cb._VOICE_SAMPLE_N[0] = sample_n


def install_board_corpus(target: Optional[Path] = None) -> Path:
    """把入库的真榜快照装成一份可查询的 crawler.db，返回其路径。"""
    import gzip
    import json

    target = Path(target) if target else (_SESSION_TEST_DATA_DIR / "board_corpus" / "crawler.db")
    if target.is_file() and target.stat().st_size > 0:
        return target
    if not BOARD_SNAPSHOT.is_file():
        raise RuntimeError(f"缺榜单语料快照：{BOARD_SNAPSHOT}（测试环境没有语料会跑出假绿）")
    with gzip.open(BOARD_SNAPSHOT, "rt", encoding="utf-8") as f:
        snapshot = json.load(f)
    columns = tuple(snapshot["columns"])
    if columns != BOARD_SNAPSHOT_COLUMNS:
        raise RuntimeError(f"榜单快照列变了：{columns}")
    target.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(target))
    try:
        con.execute("create table if not exists ranking_books (%s)"
                    % ", ".join('"%s"' % c for c in columns))
        con.executemany("insert into ranking_books values (%s)" % ",".join("?" * len(columns)),
                        snapshot["rows"])
        con.commit()
    finally:
        con.close()
    return target


# LIZUI_TEST_NO_BOARD_CORPUS=1 用来模拟"全新安装、还没扫榜"：三态语义就靠它验证。
_BOARD_CORPUS_PATH = None


def board_corpus_db() -> Path:
    """本次会话那份语料库的路径（首次调用时装配，全程复用同一份）。"""
    global _BOARD_CORPUS_PATH
    if os.environ.get("LIZUI_TEST_NO_BOARD_CORPUS") == "1":
        pytest.skip("LIZUI_TEST_NO_BOARD_CORPUS=1：本次按「全新安装、无榜单语料」运行")
    if _BOARD_CORPUS_PATH is None:
        _BOARD_CORPUS_PATH = install_board_corpus()
    return _BOARD_CORPUS_PATH


def board_corpus_path_or_none() -> Optional[Path]:
    """不跳过的版本：给需要在收集阶段就知道"有没有语料"的模块用。"""
    if os.environ.get("LIZUI_TEST_NO_BOARD_CORPUS") == "1":
        return None
    try:
        return board_corpus_db()
    except Exception:
        return None


@pytest.fixture(scope="session")
def board_corpus_path():
    """本次会话使用的 crawler.db（含真榜语料）。"""
    return board_corpus_db()


@pytest.fixture
def no_board_corpus(tmp_path, monkeypatch):
    """把商业基准层指到一个不存在的 crawler.db——模拟全新安装、还没扫榜。
    用于验证"没语料"必须被判成"未检查"，而不是伪装成通过。"""
    from app.core import paths

    empty = tmp_path / "no_corpus" / "crawler.db"
    empty.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(paths, "CRAWLER_DB_PATH", empty)
    reset_board_caches(0)
    try:
        yield empty
    finally:
        reset_board_caches(0)


# ============================================================
# T-116：用户真实数据硬隔离 + 硬熔断（模型配置 / DSH profile）
#
# 事故（2026-10-27）：测试走 PUT /api/ai/model-config → save_model_config()，
# 把用户真实的 backend/config/model_config.json 覆盖成只剩 1 条虚构模型
# （provider=nvidia / modelId=vendor-unlisted-model-9000），原有 7 条真实模型全部消失。
# 该文件被 .gitignore 忽略（含加密 key），丢了就是"用户所有模型消失、AI 全不可用"。
# 同族风险：DSH profile 会被 _build_env() 真写到 DSH_HOME（T-114 已踩过一次）。
#
# 两道防线：
#   1. 硬隔离 —— 每个用例把 LZH_MODEL_CONFIG_PATH / DSH_HOME 指到 tmp_path；
#   2. 硬熔断 —— 任何用例解析出的配置路径**等于**真实仓库路径，直接 pytest.fail；
#      另加"真实文件 sha256 前后必须一致"，兜住绕过入口直接 open(真实路径) 的写法。
# ============================================================

REAL_MODEL_CONFIG_PATH = (BACKEND_DIR / "config" / "model_config.json").resolve()
_EMPTY_MODEL_CONFIG = {"models": [], "defaultModelId": ""}


def resolve_model_config_path() -> Path:
    """按生产同一入口解析"当前生效"的模型配置路径。"""
    from app.core.paths import model_config_path

    return Path(model_config_path())


def _real_dsh_home() -> Path:
    """真实 DSH_HOME 的默认值（与本 fixture 改过的环境变量无关）。"""
    try:
        from app.core.dsh_bridge import DEFAULT_DSH_HOME

        return Path(DEFAULT_DSH_HOME)
    except Exception:  # 桥接层导入失败时不镜像，退化成空 home
        return Path("__no_such_dsh_home__")


def _sha256(path: Path) -> Optional[str]:
    import hashlib

    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def assert_model_config_isolated() -> Path:
    """熔断：模型配置路径一旦等于真实用户配置，立刻 fail（fail-closed）。

    这是给"绕过 fixture / 不经 conftest 直接跑 / 自己 setenv 回真实路径"兜底的。
    """
    target = resolve_model_config_path()
    try:
        resolved = target.resolve()
    except OSError:
        resolved = target
    if resolved == REAL_MODEL_CONFIG_PATH:
        pytest.fail(
            "[T-116 熔断] 模型配置路径解析成了真实用户配置："
            f"{resolved}。测试必须让它指向 tmp（tests/conftest.py 的 autouse "
            "fixture 负责设置 LZH_MODEL_CONFIG_PATH）；不要 monkeypatch 回真实路径，"
            "也不要绕过这个入口自己拼路径。"
        )
    return target


@pytest.fixture(autouse=True)
def isolate_user_model_config_and_dsh_home(tmp_path, monkeypatch):
    """每个用例：模型配置 → tmp 副本；DSH_HOME → tmp；前后两道熔断。"""
    import json
    import shutil

    cfg_copy = tmp_path / "lzh-tmp-model_config.json"
    if REAL_MODEL_CONFIG_PATH.is_file():
        # 读真值、只写副本：测试看到的仍是用户的真实模型集（行为等价），
        # 但任何写入都落在 tmp，碰不到真实文件。
        shutil.copy2(REAL_MODEL_CONFIG_PATH, cfg_copy)
    else:
        cfg_copy.write_text(
            json.dumps(_EMPTY_MODEL_CONFIG, ensure_ascii=False), encoding="utf-8"
        )
    monkeypatch.setenv("LZH_MODEL_CONFIG_PATH", str(cfg_copy))
    # 显式覆盖槽归零：防止别的用例直接赋值把路径指回真实文件（monkeypatch 会在
    # 本用例结束时自动还原，这里只处理"已导入才归零"，不制造假模块）。
    _llm = sys.modules.get("app.core.llm_helper")
    if _llm is not None:
        monkeypatch.setattr(_llm, "MODEL_CONFIG_FILE", None, raising=False)

    # 只设变量、不预建 profiles/ 本身：别的用例会自己 mkdir(parents=True)，
    # 预建那层会让它们撞 FileExistsError（Windows 上尤其明显）。
    # 但 profile **名字**要按真实 home 镜像出来（空目录即可）：dsh_available() 判的
    # 就是"目录在不在"，不给镜像就等于把"本机装过 DSH"这件事从测试环境里抽走了，
    # 依赖它的既有用例会假红。文件内容一律不复制——读真值、只写 tmp。
    # 目录名故意不叫 "dsh-home"：很多既有 fixture 自己就是
    # tmp_path/"dsh-home" 再 mkdir(parents=True)（不带 exist_ok），撞名会让它们
    # 直接 FileExistsError。换个名字，两边互不干扰。
    home = tmp_path / "t116-dsh-home"
    (home / "profiles").mkdir(parents=True, exist_ok=True)
    _real_profiles = _real_dsh_home() / "profiles"
    if _real_profiles.is_dir():
        for _p in _real_profiles.iterdir():
            if _p.is_dir():
                (home / "profiles" / _p.name).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DSH_HOME", str(home))

    # 防线 1：起来就验一次（此时真实文件尚未被任何代码碰过）
    assert_model_config_isolated()
    real_hash_before = _sha256(REAL_MODEL_CONFIG_PATH)

    yield cfg_copy

    # 防线 2：跑完再验——路径不许是真实的，真实文件一个字节都不许变
    real_hash_after = _sha256(REAL_MODEL_CONFIG_PATH)
    if real_hash_before != real_hash_after:
        pytest.fail(
            "[T-116 熔断] 本用例把真实用户配置 backend/config/model_config.json "
            f"写坏了（sha256 {real_hash_before} → {real_hash_after}）。"
            "读写必须走 app.core.paths.model_config_path() / llm_helper.model_config_file()。"
        )


# ============================================================
# T-116 追加：进程级单例的用例级隔离（快照 → 复原）
#
# 同一个"测试污染全局状态"主题的第二个实例：
#   AgentToolRegistry._registry 是进程级字典，用例注册的探针工具
#   （test.edit / test.read / wf_read_probe …）没注销就漏给后面的用例，
#   于是 test_tool_primitives 的「真实注册表规模 173」漂移成 176/177。
#   agent_tier._INDEX_CACHE 是同一条链上的第二层缓存。
# 原则：只做快照与复原，不动生产语义（一个用例跑完，世界回到它进来时的样子）。
# ============================================================

def _clear_transient_caches() -> None:
    """清掉"依赖当前配置 / 上一次 HTTP 探测"的进程级缓存（已导入才清）。"""
    llm = sys.modules.get("app.core.llm_helper")
    if llm is not None:
        for name in ("_FALLBACK_CHAIN_CACHE", "_FALLBACK_CONFIG_CACHE"):
            if hasattr(llm, name):
                setattr(llm, name, None)
    ai_mod = sys.modules.get("app.api.ai")
    cache = getattr(ai_mod, "_MODEL_TEST_CACHE", None) if ai_mod is not None else None
    if isinstance(cache, dict):
        cache.clear()


@pytest.fixture(autouse=True)
def isolate_process_singletons():
    """用例结束把 AgentToolRegistry / tier 索引缓存还原到用例开始时的快照。"""
    from app.core import dsh_bridge
    from app.core.agent_tool_registry import AgentToolRegistry

    # T-396：失败候选冷却是**进程内**状态（生产里那正是它该有的寿命）。用例之间必须清零，
    # 否则"上一条用例里 410 的候选"会让下一条用例的候选顺序整体变化（真实但与本用例无关）。
    dsh_bridge.reset_cooldowns()

    registry = AgentToolRegistry._registry
    snapshot = {name: dict(info) for name, info in registry.items()}
    tier = sys.modules.get("app.core.agent_tier")
    tier_cache = getattr(tier, "_INDEX_CACHE", None) if tier is not None else None
    index_snapshot = dict(tier_cache) if isinstance(tier_cache, dict) else None

    _clear_transient_caches()
    try:
        yield
    finally:
        # 原地改回（保持 dict 身份，别的模块持有的是同一个引用）
        registry.clear()
        registry.update(snapshot)
        if isinstance(tier_cache, dict) and index_snapshot is not None:
            tier_cache.clear()
            tier_cache.update(index_snapshot)
        dsh_bridge.reset_cooldowns()
        _clear_transient_caches()


# ========== 事件循环 Fixture ==========

@pytest.fixture(scope="session")
def event_loop():
    """为整个测试会话创建一个事件循环"""
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


# ========== 内存数据库 Fixture ==========

@pytest.fixture
def in_memory_db():
    """提供一个纯 sqlite3 内存数据库（同步），用于 test_learning_loops
    自动创建 learning_records 表，测试结束后关闭
    """
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS learning_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        content TEXT DEFAULT '',
        category TEXT DEFAULT 'general',
        mastery_level INTEGER DEFAULT 0,
        review_count INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )""")
    conn.commit()
    yield conn
    conn.close()


# ========== Mock 脏数据手稿 ==========

# ========== S4 权限初始化 ==========

@pytest.fixture(scope="session", autouse=True)
def s4_permission_init():
    """S4：在测试会话开始时初始化 AgentToolRegistry，
    模拟 FastAPI startup_event 中 initialize_permissions() 的调用。
    
    确保 AgentToolRegistry._registry 已填充，
    使得 PermissionRegistry.get_level() 的委托链能够正确工作。
    """
    from app.core import agent_permission
    from app.core.agent_tool_registry import AgentToolRegistry
    
    # 调用生产级别的权限初始化
    # 这会注册核心工具的 permission_level 等级
    agent_permission.initialize_permissions()
    
    # S4：确定性注册测试所需的核心工具（与生产注册值一致：
    # main.py skill.save=WRITE/skill；creative_crud terminal=SYSTEM、character.*=WRITE/DELETE）。
    # initialize_permissions() 只写 PermissionRegistry 分类/精确注册，不填充
    # AgentToolRegistry._registry，故此处按生产值补齐。
    AgentToolRegistry._registry.setdefault("skill.save", {
        "name": "skill.save", "permission_level": "WRITE", "category": "skill",
        "description": "S4 测试注册（生产值见 main.py）",
        "schema": {"type": "object", "properties": {}},
    })
    AgentToolRegistry._registry.setdefault("terminal", {
        "name": "terminal", "permission_level": "SYSTEM", "category": "terminal",
        "description": "S4 测试注册（生产值见 creative_crud_tools）",
        "schema": {"type": "object", "properties": {}},
    })
    AgentToolRegistry._registry.setdefault("character.create", {
        "name": "character.create", "permission_level": "WRITE", "category": "character",
        "description": "S4 测试注册（生产值见 creative_crud_tools）",
        "schema": {"type": "object", "properties": {}},
    })
    AgentToolRegistry._registry.setdefault("character.update", {
        "name": "character.update", "permission_level": "WRITE", "category": "character",
        "description": "S4 测试注册（生产值见 creative_crud_tools）",
        "schema": {"type": "object", "properties": {}},
    })
    AgentToolRegistry._registry.setdefault("character.delete", {
        "name": "character.delete", "permission_level": "DELETE", "category": "character",
        "description": "S4 测试注册（生产值见 creative_crud_tools）",
        "schema": {"type": "object", "properties": {}},
    })
    
    # 验证 registry 已填充
    registry_count = len(AgentToolRegistry._registry)
    yield
    
    # 测试结束后可以选择清理，但保持 registry 完整以便后续测试
    # 如需清理，可在此处添加：AgentToolRegistry._registry.clear()


# ========== 辅助工具函数 ==========

def insert_learning_record(conn, title, content="", category="general",
                           mastery_level=0, review_count=0):
    """向内存数据库插入一条学习记录"""
    conn.execute(
        """INSERT INTO learning_records (title, content, category, mastery_level, review_count)
           VALUES (?, ?, ?, ?, ?)""",
        (title, content, category, mastery_level, review_count)
    )
    conn.commit()


def get_learning_records(conn, category=None):
    """查询学习记录"""
    if category:
        rows = conn.execute(
            "SELECT * FROM learning_records WHERE category = ?", (category,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM learning_records").fetchall()
    return [dict(row) for row in rows]


# ========== AI 审计 Mock 响应 ==========

@pytest.fixture
def mock_audit_response_good():
    """模拟高阶 LLM 返回的良好审计结果（去 AI 味成功）"""
    return [
        {"dimension": "情节连贯性", "score": 9, "comment": "情节自然流畅，无 AI 拼接痕迹"},
        {"dimension": "人物塑造", "score": 8, "comment": "角色动机合理，对话自然"},
        {"dimension": "对话自然度", "score": 9, "comment": "对话口语化程度高，无人工痕迹"},
        {"dimension": "创新性", "score": 8, "comment": "有个人风格，非常见 AI 套路"},
        {"dimension": "可读性", "score": 9, "comment": "节奏感好，阅读体验自然"},
    ]


@pytest.fixture
def mock_audit_response_bad():
    """模拟高阶 LLM 返回的低质量审计结果（AI 味明显）"""
    return [
        {"dimension": "情节连贯性", "score": 3, "comment": "情节衔接生硬，有明显模板化痕迹"},
        {"dimension": "人物塑造", "score": 4, "comment": "角色扁平，对话生硬不自然"},
        {"dimension": "对话自然度", "score": 2, "comment": "大量使用'不禁'、'竟然'等AI高频词"},
        {"dimension": "创新性", "score": 3, "comment": "内容高度套路化，为典型AI生成文本"},
        {"dimension": "可读性", "score": 5, "comment": "结构完整但缺乏个人风格"},
    ]


# ========== 深水区共享数据表 Schema 对齐 (P0 基线保障) ==========

@pytest.fixture(autouse=True)
def _ensure_deep_gaps_schema_alignment():
    """保障 11 大深水区跨用例批量并发运行时的共享表字段一致性"""
    import sqlite3
    from app.core.paths import DATABASE_PATH
    if not DATABASE_PATH.exists():
        return
    try:
        conn = _orig_sqlite3_connect(DATABASE_PATH)
        cur = conn.cursor()

        # 1. chapters 补齐 word_count
        cur.execute("PRAGMA table_info(chapters)")
        ch_cols = {r[1] for r in cur.fetchall()}
        if ch_cols and "word_count" not in ch_cols:
            try:
                cur.execute("ALTER TABLE chapters ADD COLUMN word_count INTEGER DEFAULT 0")
            except Exception:
                pass

        # 2. foreshadowings 补齐各字段
        cur.execute("PRAGMA table_info(foreshadowings)")
        f_cols = {r[1] for r in cur.fetchall()}
        if f_cols:
            for col, spec in [
                ("created_chapter", "INTEGER DEFAULT 1"),
                ("target_chapter", "INTEGER DEFAULT 10"),
                ("plant_chapter", "TEXT DEFAULT ''"),
                ("resolve_chapter", "TEXT DEFAULT ''"),
                ("resolved_chapter", "INTEGER DEFAULT NULL"),
                ("last_active_chapter", "INTEGER DEFAULT 1"),
                ("status", "TEXT DEFAULT 'active'"),
                ("created_at", "TEXT DEFAULT ''"),
                ("updated_at", "TEXT DEFAULT ''"),
            ]:
                if col not in f_cols:
                    try:
                        cur.execute(f"ALTER TABLE foreshadowings ADD COLUMN {col} {spec}")
                    except Exception:
                        pass

        # 3. three_tier_outlines 补齐各字段
        cur.execute("PRAGMA table_info(three_tier_outlines)")
        t_cols = {r[1] for r in cur.fetchall()}
        if t_cols:
            for col, spec in [
                ("plan_data", "TEXT DEFAULT ''"),
                ("outline_id", "TEXT DEFAULT ''"),
                ("chapter_number", "INTEGER DEFAULT 0"),
                ("surface_events", "TEXT DEFAULT ''"),
                ("inner_intents", "TEXT DEFAULT ''"),
                ("core_causality", "TEXT DEFAULT ''"),
                ("emotional_shift", "TEXT DEFAULT ''"),
                ("updated_at", "TEXT DEFAULT ''"),
                ("created_at", "TEXT DEFAULT ''"),
            ]:
                if col not in t_cols:
                    try:
                        cur.execute(f"ALTER TABLE three_tier_outlines ADD COLUMN {col} {spec}")
                    except Exception:
                        pass

        conn.commit()
        conn.close()
    except Exception:
        pass




