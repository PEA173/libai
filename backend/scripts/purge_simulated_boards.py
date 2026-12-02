"""T-107：清理历史脏数据 —— 四个"模拟榜单"平台存进库的假书。

背景：起点 / 晋江 / 飞卢 / 七猫 的 get_ranking 从来没发过一次网络请求，书单是
源码里写死的常量。库里的 ranking_books 若还留着这四个平台的平台名，界面/对标
分析会把它当成真榜单。本体已在 crawler_simple.py 删掉，这个脚本只负责把存量
脏行清走。

默认 --dry-run：只统计 + 列样例，一行都不删。
显式 --apply：先复核再删，删完再复核一次行数。

只用标准库（sqlite3 / argparse），不 import app，不会拉起整个后端。

编码：中文 Windows 的控制台默认是 GBK，脚本**自己**把 stdout/stderr 钉成 UTF-8，
不依赖 PYTHONIOENCODING 之类的环境变量（谁调它都不会拿到半截乱码）。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Optional

# 只有这四个平台是"模拟榜单"来源；番茄是真采集，永不在清理范围内。
SIMULATED_PLATFORMS = ("qidian", "jjwxc", "feilu", "qimao")
KEEP_PLATFORMS = ("fanqie",)

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DBS = (BACKEND_DIR / "data" / "app.db", BACKEND_DIR / "data" / "crawler.db")


def _force_utf8_stdio() -> None:
    """把 stdout/stderr 钉成 UTF-8 —— 不靠环境变量，中文输出在任何控制台都不乱码。

    Windows 下 sys.stdout 默认走 locale（GBK），中文和「←」这类符号会半截乱码，
    而调用方（测试、CI、别的脚本）通常按 UTF-8 解析。这里在入口统一改写。
    reconfigure 可能不存在或被替换成不支持的对象（例如被测试塞了 StringIO），
    那种情况直接跳过——不能因为改编码把脚本搞崩。
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError, TypeError):
            continue


def _out(text: str = "") -> None:
    """所有正常输出都走这里（同一套编码口径）。"""
    sys.stdout.write(text + "\n")


def _err(text: str) -> None:
    sys.stderr.write(text + "\n")


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def _has_table(conn: sqlite3.Connection) -> bool:
    cur = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='ranking_books'"
    )
    return cur.fetchone() is not None


def _count(conn: sqlite3.Connection, where: str, params: tuple = ()) -> int:
    cur = conn.execute(f"SELECT COUNT(*) AS n FROM ranking_books WHERE {where}", params)
    return int(cur.fetchone()["n"])


def _platform_counts(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    cur = conn.execute(
        "SELECT platform, COUNT(*) AS n FROM ranking_books GROUP BY platform ORDER BY n DESC"
    )
    return [(str(r["platform"]), int(r["n"])) for r in cur.fetchall()]


def report_db(db_path: Path, apply: bool, samples: int) -> dict:
    """统计/清理一个库，返回结构化结果（供测试与报告复用）。"""
    result: dict = {
        "db": str(db_path),
        "exists": db_path.exists(),
        "has_table": False,
        "before_total": 0,
        "per_platform": [],
        "simulated_total": 0,
        "samples": [],
        "deleted": 0,
        "after_total": 0,
        "kept": {},
        "applied": apply,
    }
    if not db_path.exists():
        return result

    conn = _connect(db_path)
    try:
        if not _has_table(conn):
            return result
        result["has_table"] = True
        result["before_total"] = _count(conn, "1=1")
        result["per_platform"] = _platform_counts(conn)

        placeholders = ",".join("?" for _ in SIMULATED_PLATFORMS)
        where = f"platform IN ({placeholders})"
        result["simulated_total"] = _count(conn, where, SIMULATED_PLATFORMS)

        if samples > 0:
            cur = conn.execute(
                f"""SELECT platform, name, author, category, words, rank_type, gender
                    FROM ranking_books WHERE {where}
                    ORDER BY platform, rank LIMIT ?""",
                SIMULATED_PLATFORMS + (samples,),
            )
            result["samples"] = [
                {
                    "platform": r["platform"],
                    "name": r["name"],
                    "author": r["author"],
                    "category": r["category"],
                    "words": r["words"],
                    "rank_type": r["rank_type"],
                    "gender": r["gender"],
                }
                for r in cur.fetchall()
            ]

        if apply and result["simulated_total"] > 0:
            cur = conn.execute(f"DELETE FROM ranking_books WHERE {where}", SIMULATED_PLATFORMS)
            conn.commit()
            result["deleted"] = int(cur.rowcount or 0)

        result["after_total"] = _count(conn, "1=1")
        # 收尾复核：番茄的行数必须一格不少
        for plat in KEEP_PLATFORMS:
            result["kept"][plat] = _count(conn, "platform = ?", (plat,))
        return result
    finally:
        conn.close()


def _print_db_result(res: dict, samples: int) -> None:
    _out(f"\n===== {res['db']} =====")
    if not res["exists"]:
        _out("（库文件不存在，跳过）")
        return
    if not res["has_table"]:
        _out("（没有 ranking_books 表，跳过）")
        return

    _out(f"ranking_books 现有行数: {res['before_total']}")
    if res["per_platform"]:
        _out("按平台分组:")
        for plat, n in res["per_platform"]:
            mark = "  ← 模拟榜单，待清理" if plat in SIMULATED_PLATFORMS else ""
            _out(f"  {plat:<10} {n:>6}{mark}")
    else:
        _out("按平台分组: （空表）")

    _out(f"来源为 {('/'.join(SIMULATED_PLATFORMS))} 的行数: {res['simulated_total']}")
    if res["samples"]:
        _out(f"样例（最多 {samples} 条）:")
        for row in res["samples"]:
            _out(
                f"  [{row['platform']}] 《{row['name']}》 作者:{row['author']} "
                f"分类:{row['category']} 字数:{row['words']} "
                f"{row['rank_type']}/{row['gender']}"
            )
    elif res["simulated_total"] == 0:
        _out("样例: （没有这类行，无需清理）")


def main(argv: Optional[list[str]] = None) -> int:
    _force_utf8_stdio()

    parser = argparse.ArgumentParser(
        description="清理四个模拟榜单平台（qidian/jjwxc/feilu/qimao）在 ranking_books 里的存量行",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只统计并列样例，不删任何行（默认）")
    mode.add_argument("--apply", action="store_true", help="真的删除这些行")
    parser.add_argument("--db", action="append", default=None, help="指定库文件（可重复）；默认 app.db + crawler.db")
    parser.add_argument("--samples", type=int, default=10, help="每个库最多列几条样例（默认 10）")
    parser.add_argument("--json", action="store_true", help="以 JSON 输出（脚本/测试用）")
    args = parser.parse_args(argv)

    apply = bool(args.apply)
    dbs = [Path(p) for p in args.db] if args.db else list(DEFAULT_DBS)

    results = [report_db(p, apply=apply, samples=args.samples) for p in dbs]

    total = sum(r["simulated_total"] for r in results)
    deleted = sum(r["deleted"] for r in results)

    if args.json:
        # ensure_ascii=False + 单次行尾换行：调用方按 UTF-8 一行读，不会撕成两半
        payload = {
            "mode": "apply" if apply else "dry-run",
            "results": results,
            "simulated_total": total,
            "deleted": deleted,
        }
        _out(json.dumps(payload, ensure_ascii=False))
    else:
        _out("模式: " + ("APPLY（会真的删除）" if apply else "DRY-RUN（只统计，不删任何行）"))
        for res in results:
            _print_db_result(res, args.samples)
        _out("\n===== 汇总 =====")
        _out(f"待清理行数合计: {total}")
        if apply:
            _out(f"实际删除行数: {deleted}")
        else:
            _out("未删除任何行（要清就显式 --apply）")

    if apply and deleted < total:
        _err(f"[警告] 计划删 {total} 行、实际删 {deleted} 行，请人工复核")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
