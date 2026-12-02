"""T-107：四个"模拟榜单"平台下线 —— 平台清单、源码棘轮、番茄链路、清理脚本。

事实（T-107 审计）：起点 / 晋江 / 飞卢 / 七猫 的 get_ranking **一次网络请求都没有**，
书单是源码里写死的常量（原话：起点「由于反爬限制…返回模拟的真实数据格式」、
晋江「模拟晋江月榜」、飞卢「模拟飞卢天榜」、七猫「模拟七猫必读榜」）。
用户裁定 A：下线这四家，只留真采集的番茄。

本文件钉住四件事：
  a. 平台清单 / 注册表里不再有 qidian / jjwxc / feilu / qimao；
  b. 那四块写死书单的常量已经整块消失（反向验证：加回去 ⇒ 本文件立刻红）；
  c. 番茄的采集链路仍然能出书，且 heat 是真·在读（假响应驱动，不联网）；
  e. purge_simulated_boards.py --dry-run 能统计出数量，且一行都不删。

全部用例不联网、不碰生产库（e 用 tmp_path 里的临时 sqlite）。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

import app.services.crawler_simple as cs
from app.services.crawler_simple import FanqieCrawler, crawler_manager

BACKEND_DIR = Path(__file__).resolve().parent.parent
CRAWLER_SRC = Path(cs.__file__).read_text(encoding="utf-8")

REMOVED_PLATFORMS = ("qidian", "jjwxc", "feilu", "qimao")
REMOVED_NAMES = ("起点中文网", "晋江文学城", "飞卢小说", "七猫免费小说")
# 四块写死书单里的标志性书名（每个平台各取 1~2 条，都是原来那份常量里的原文）
SIMULATED_TITLES = (
    "宿命之环",        # 起点月票榜
    "武道！",          # 起点都市高武细分
    "偷偷藏不住",      # 晋江月榜
    "难哄",            # 晋江月榜
    "都市之最强狂兵",  # 飞卢天榜
    "天命神尊",        # 七猫必读榜
    "绝世龙神",        # 七猫必读榜
)

READERS = 12345


# ======================================================================
# a. 平台清单 / 注册表里不再有那四家
# ======================================================================
def test_a_crawler_registry_only_holds_fanqie():
    assert list(crawler_manager.crawlers.keys()) == ["fanqie"], (
        f"注册表里还有别的平台：{list(crawler_manager.crawlers.keys())}"
    )


def test_a_platform_list_only_holds_fanqie():
    from app.api.ranking import PLATFORMS

    assert list(PLATFORMS.keys()) == ["fanqie"], f"平台清单还列着：{list(PLATFORMS.keys())}"


async def test_a_platforms_endpoint_lists_only_fanqie():
    from app.api.ranking import get_platforms

    platforms = await get_platforms()
    ids = [p.id for p in platforms]
    names = [p.name for p in platforms]

    assert ids == ["fanqie"], f"/ranking/platforms 还返回：{ids}"
    for gone in REMOVED_PLATFORMS:
        assert gone not in ids, f"平台清单里还有 {gone}"
    for gone in REMOVED_NAMES:
        assert gone not in names, f"平台清单里还有「{gone}」"


async def test_a_unknown_platform_is_404_not_an_invented_board():
    """下线平台再被请求时要 404，不能回落成一份写死的书单。"""
    from fastapi import HTTPException

    from app.api.ranking import get_ranking

    for gone in REMOVED_PLATFORMS:
        with pytest.raises(HTTPException) as exc:
            await get_ranking(gone)
        assert exc.value.status_code == 404, f"{gone} 应 404，实际 {exc.value.status_code}"


# ======================================================================
# b. 源码棘轮：四块写死书单的常量已整块消失
# ======================================================================
def test_b_simulated_book_titles_are_gone_from_source():
    leftovers = [t for t in SIMULATED_TITLES if t in CRAWLER_SRC]
    assert not leftovers, f"crawler_simple.py 里还留着模拟书单的书名：{leftovers}"


def test_b_simulated_crawler_classes_are_gone():
    found = re.findall(r"^class\s+(Qidian|JJWXC|Feilu|Qimao)\w*\s*\(", CRAWLER_SRC, re.M)
    assert not found, f"这四个模拟平台的类还在：{found}"


def test_b_no_simulated_board_marker_text():
    for marker in ("模拟的真实数据格式", "模拟晋江月榜", "模拟飞卢天榜", "模拟七猫必读榜"):
        assert marker not in CRAWLER_SRC, f"源码里还留着「{marker}」这行注释/书单"


def test_b_ratchet_actually_bites():
    """(b) 不是空转：把书名拼进源码字符串，检测函数必须能抓到。"""
    fake = CRAWLER_SRC + '\n_MOCK = ["偷偷藏不住", "天命神尊", "都市之最强狂兵"]\n'
    leftovers = [t for t in SIMULATED_TITLES if t in fake]
    assert leftovers, "棘轮空转：拼进去的模拟书名竟然没被抓到"


# ======================================================================
# c. 番茄采集链路仍可用：假响应驱动，heat 是真·在读
# ======================================================================
class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200
        self.text = json.dumps(payload, ensure_ascii=False) + " " * 200

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, payload):
        self._payload = payload

    async def get(self, *args, **kwargs):
        return _FakeResponse(self._payload)


class _FakePage:
    """_fetch_ranking_page 的替身：假装 HTTP 抓回了榜单页。"""


def _fast_item(readers=READERS, category="玄幻脑洞"):
    """Playwright 拦截到的书单样本（主通道吃的就是这个形状）。"""
    return {
        "bookId": "7001",
        "bookName": "样本书",
        "author": "样本作者",
        "thumbUri": "",
        "read_count": str(readers),
        "wordNumber": "20万",
        "creationStatus": "1",
        "lastChapterTitle": "第425章 全员转生",
        "currentPos": 3,
        "rankPosDiff": 2,
        "category": category,
    }


@pytest.fixture()
def fanqie(monkeypatch):
    """一个不联网的 FanqieCrawler：主通道走假拦截，字体/PUA 全部旁路。"""
    crawler = FanqieCrawler()

    async def _scrape(**kwargs):
        return {"book_list": [dict(_fast_item())], "source": "playwright"}

    async def _noop(*a, **k):
        return None

    async def _no_json_api(*a, **k):
        return None

    async def _noop_verify(*a, **k):
        return None

    monkeypatch.setattr(cs, "async_scrape_fanqie_ranking", _scrape)
    monkeypatch.setattr(crawler, "_fetch_ranking_via_json_api", _no_json_api, raising=False)
    monkeypatch.setattr(crawler, "ensure_mapping_fresh", _noop)
    monkeypatch.setattr(crawler, "_verify_titles_post_decrypt", _noop_verify)
    monkeypatch.setattr(crawler, "_build_dynamic_mapping", _noop, raising=False)
    monkeypatch.setattr(crawler, "_save_dynamic_mapping", lambda *a, **k: None, raising=False)
    # 映射"新鲜且充足"→ 跳过重建，get_ranking 不再有任何网络分支
    crawler._pua_mapping = {chr(0xE000 + i): "x" for i in range(300)}
    monkeypatch.setattr(crawler, "_load_dynamic_mapping", lambda: {"k": "v"})
    return crawler


async def test_c_fanqie_get_ranking_produces_books_with_real_heat(fanqie):
    books = await fanqie.get_ranking(rank_type="阅读榜", gender="male", category="玄幻脑洞")

    assert books, "番茄主通道拿到假响应后必须产出条目"
    book = books[0]
    assert book.name == "样本书"
    assert book.heat == READERS, f"heat 必须是真·在读（read_count），实际 {book.heat}"
    assert book.weekly_clicks is None, "平台不给周点击，不许拿在读顶替"
    assert book.platform == "fanqie"


async def test_c_fanqie_get_ranking_fast_produces_books_with_real_heat(monkeypatch):
    crawler = FanqieCrawler()

    async def _scrape(**kwargs):
        return {"book_list": [dict(_fast_item())], "source": "playwright"}

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(cs, "async_scrape_fanqie_ranking", _scrape)
    monkeypatch.setattr(crawler, "ensure_mapping_fresh", _noop)
    monkeypatch.setattr(crawler, "_adjudicate_mapping_suspects", _noop)

    books = await crawler.get_ranking_fast(
        rank_type="阅读榜", gender="male", category="玄幻脑洞"
    )
    assert books, "番茄快速通道必须产出条目"
    assert books[0].heat == READERS


# ======================================================================
# e. 清理脚本：--dry-run 统计得出、且一行都不删
# ======================================================================
_PURGE = BACKEND_DIR / "scripts" / "purge_simulated_boards.py"


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("""
        CREATE TABLE ranking_books (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            book_id TEXT NOT NULL,
            rank INTEGER NOT NULL,
            name TEXT NOT NULL,
            author TEXT NOT NULL,
            category TEXT NOT NULL,
            sub_category TEXT,
            words INTEGER DEFAULT 0,
            status TEXT DEFAULT '连载中',
            platform TEXT NOT NULL,
            heat INTEGER DEFAULT 0,
            heat_trend TEXT DEFAULT 'stable',
            weekly_clicks INTEGER DEFAULT 0,
            collection_count INTEGER DEFAULT 0,
            rating REAL DEFAULT 0,
            tags TEXT DEFAULT '[]',
            description TEXT,
            cover_url TEXT,
            rank_type TEXT NOT NULL,
            gender TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(book_id, rank_type, gender, category)
        )
    """)
    rows = []
    for i, plat in enumerate(("qidian", "qidian", "jjwxc", "feilu", "qimao"), 1):
        rows.append((f"{plat}_{i}", i, "模拟书", "模拟作者", "玄幻", plat, "月票榜", "male"))
    rows.append(("fanqie_1", 1, "真书", "真作者", "玄幻脑洞", "fanqie", "阅读榜", "male"))
    conn.executemany(
        """INSERT INTO ranking_books
           (book_id, rank, name, author, category, platform, rank_type, gender)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )
    conn.commit()
    conn.close()


def _child_env(**override: str) -> dict:
    """子进程环境：默认把 PYTHONIOENCODING 摘掉，让脚本自己负责编码。

    父进程若带着 PYTHONIOENCODING=utf-8，脚本"看起来"是对的——这正是
    "只在我机器上过"的来源。所以测试主动去掉它，再单独用 gbk 反向压一次。
    """
    env = {k: v for k, v in os.environ.items() if k != "PYTHONIOENCODING"}
    env.update(override)
    return env


def _run_purge_raw(db: Path, *extra: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """跑脚本，stdout/stderr 一律按 UTF-8 解（errors=replace 防止半截字节直接炸）。"""
    return subprocess.run(
        [sys.executable, str(_PURGE), "--db", str(db), *extra],
        cwd=str(BACKEND_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_child_env() if env is None else env,
    )


def _run_purge(db: Path, *extra: str, env: dict | None = None) -> dict:
    proc = _run_purge_raw(db, "--json", *extra, env=env)
    assert proc.returncode == 0, f"脚本退出码 {proc.returncode}: {proc.stderr}"
    assert "\ufffd" not in proc.stdout, f"输出里有编码残渣（说明没走 UTF-8）: {proc.stdout[:200]}"
    return json.loads(proc.stdout)


def _table_rows(db: Path) -> int:
    conn = sqlite3.connect(str(db))
    try:
        return int(conn.execute("SELECT COUNT(*) FROM ranking_books").fetchone()[0])
    finally:
        conn.close()


def test_e_purge_dry_run_counts_simulated_rows_and_deletes_nothing(tmp_path):
    db = tmp_path / "app.db"
    _make_db(db)
    before = _table_rows(db)

    out = _run_purge(db, "--dry-run")

    assert out["mode"] == "dry-run"
    assert out["simulated_total"] == 5, f"应统计出 5 行模拟书，实际 {out['simulated_total']}"
    assert out["deleted"] == 0
    assert _table_rows(db) == before, "dry-run 竟然删了行"

    res = out["results"][0]
    assert res["before_total"] == 6
    assert dict(res["per_platform"]) == {
        "qidian": 2, "jjwxc": 1, "feilu": 1, "qimao": 1, "fanqie": 1,
    }, res["per_platform"]
    assert {s["platform"] for s in res["samples"]} <= set(REMOVED_PLATFORMS)
    # 番茄绝不在清理范围内
    assert res["kept"]["fanqie"] == 1


def test_e_purge_forces_utf8_even_when_console_encoding_is_gbk(tmp_path):
    """脚本自己钉 UTF-8：把 PYTHONIOENCODING 设成 gbk，输出仍是干净的 UTF-8 中文。

    中文 Windows 控制台默认 GBK，若脚本跟着 locale 走，人读输出就是
    "��ԴΪ qidian..." 这种半截乱码，而调用方按 UTF-8 解就会 UnicodeDecodeError。
    """
    db = tmp_path / "app.db"
    _make_db(db)

    for override in ({"PYTHONIOENCODING": "gbk"}, {"PYTHONIOENCODING": "utf-8"}, {}):
        env = _child_env(**override)
        proc = _run_purge_raw(db, "--dry-run", "--samples", "3", env=env)
        assert proc.returncode == 0, proc.stderr
        assert "\ufffd" not in proc.stdout, f"env={override} 时人读输出有编码残渣"
        assert "模拟榜单，待清理" in proc.stdout, (
            f"env={override} 时中文标记没原样输出（说明编码没钉住）: {proc.stdout[:300]}"
        )
        assert "《" in proc.stdout, f"env={override} 时书名号丢了"
        # 反向压测下番茄仍未被删
        assert _table_rows(db) == 6


def test_e_purge_apply_deletes_only_simulated_rows(tmp_path):
    """--apply 只在临时库上验证：删干净四个模拟平台，番茄一行不动。"""
    db = tmp_path / "app.db"
    _make_db(db)

    out = _run_purge(db, "--apply")

    assert out["deleted"] == 5, f"应删 5 行，实际 {out['deleted']}"
    assert _table_rows(db) == 1
    conn = sqlite3.connect(str(db))
    try:
        left = [r[0] for r in conn.execute("SELECT platform FROM ranking_books").fetchall()]
    finally:
        conn.close()
    assert left == ["fanqie"], f"番茄被误删了：{left}"
