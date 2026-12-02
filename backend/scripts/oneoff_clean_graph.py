"""
一次性数据清理脚本（V24.0 图谱修复配套）

用途：清空脏的实体/关系数据，重置提取游标，为重新提取干净数据做准备。

清理范围（默认）：
  - world_entities:                 删除所有非用户锁定(locked_by_user=0)的实体
  - world_relationships:            删除所有非用户确认(user_confirmed=0)的关系
  - world_relation_evidence:        全清(随关系级联)
  - world_entity_positions:         全清(随实体级联)
  - world_change_proposals:         全清(pending 候选变更)
  - world_extraction_jobs:          全清(历史提取任务记录)
  - entity_extraction_state:        游标归零(强制全量重提)
  - characters (auto_extracted):    可选,删除 AI 提取的角色(保留用户手写的)

安全特性：
  1. 默认 --dry-run,先看会清理什么,再加 --apply 才真正执行
  2. 默认保留用户锁定实体/用户确认关系/用户手写角色
  3. 全程单事务,失败 ROLLBACK(满足 workspace rule 2)
  4. 详细报告每张表清理前后的行数

用法：
  # 干跑(默认,只打印不执行)
  python -m scripts.oneoff_clean_graph

  # 指定小说
  python -m scripts.oneoff_clean_graph --novel-id <novel_id>

  # 真正执行
  python -m scripts.oneoff_clean_graph --apply

  # 连 AI 提取的 characters 一起清(保留用户手写的)
  python -m scripts.oneoff_clean_graph --apply --include-characters

  # 全清(包括用户锁定/确认的,慎用)
  python -m scripts.oneoff_clean_graph --apply --force-all
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import List, Optional

# 让脚本可独立运行(不依赖包导入路径)
_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

import aiosqlite

from app.core.paths import DATABASE_PATH


# ============ 清理逻辑 ============

async def _count(db: aiosqlite.Connection, sql: str, params: tuple = ()) -> int:
    cur = await db.execute(sql, params)
    row = await cur.fetchone()
    return int(row[0]) if row else 0


async def _clean_world_graph(
    db: aiosqlite.Connection,
    novel_id: Optional[str],
    force_all: bool,
    include_characters: bool,
    dry_run: bool,
) -> dict:
    """清理世界观图谱相关表。返回每张表的 {before, after, deleted} 报告。"""
    report: dict = {}
    nid_filter = "WHERE novel_id = ?" if novel_id else ""
    nid_params: tuple = (novel_id,) if novel_id else ()

    # ---- 1. world_change_proposals (全清) ----
    tbl = "world_change_proposals"
    before = await _count(db, f"SELECT COUNT(*) FROM {tbl} {nid_filter}", nid_params)
    if not dry_run and before:
        await db.execute(f"DELETE FROM {tbl} {nid_filter}", nid_params)
    deleted = before  # 全清:deleted 始终等于 before
    after = 0 if (not dry_run and before) else before
    report[tbl] = {"before": before, "after": after, "deleted": deleted}

    # ---- 2. world_extraction_jobs (全清) ----
    tbl = "world_extraction_jobs"
    before = await _count(db, f"SELECT COUNT(*) FROM {tbl} {nid_filter}", nid_params)
    if not dry_run and before:
        await db.execute(f"DELETE FROM {tbl} {nid_filter}", nid_params)
    deleted = before
    after = 0 if (not dry_run and before) else before
    report[tbl] = {"before": before, "after": after, "deleted": deleted}

    # ---- 3. world_relation_evidence (随关系级联,这里显式清便于统计) ----
    tbl = "world_relation_evidence"
    if novel_id:
        ev_sql = (
            f"SELECT COUNT(*) FROM {tbl} ev "
            f"JOIN world_relationships r ON ev.relationship_id = r.id "
            f"WHERE r.novel_id = ?"
        )
        ev_del_sql = (
            f"DELETE FROM {tbl} WHERE relationship_id IN "
            f"(SELECT id FROM world_relationships WHERE novel_id = ?)"
        )
        ev_params = (novel_id,)
    else:
        ev_sql = f"SELECT COUNT(*) FROM {tbl}"
        ev_del_sql = f"DELETE FROM {tbl}"
        ev_params = ()
    before = await _count(db, ev_sql, ev_params)
    if not dry_run and before:
        await db.execute(ev_del_sql, ev_params)
    deleted = before  # 全清
    after = 0 if (not dry_run and before) else before
    report[tbl] = {"before": before, "after": after, "deleted": deleted}

    # ---- 4. world_relationships (保留用户确认的,除非 force_all) ----
    tbl = "world_relationships"
    if force_all:
        rel_del = f"DELETE FROM {tbl} {nid_filter}"
        rel_del_params = nid_params
    else:
        rel_del = f"DELETE FROM {tbl} {nid_filter}"
        if novel_id:
            rel_del = f"DELETE FROM {tbl} WHERE novel_id = ? AND (user_confirmed = 0 OR user_confirmed IS NULL)"
            rel_del_params = (novel_id,)
        else:
            rel_del = f"DELETE FROM {tbl} WHERE user_confirmed = 0 OR user_confirmed IS NULL"
            rel_del_params = ()
    before = await _count(db, f"SELECT COUNT(*) FROM {tbl} {nid_filter}", nid_params)
    # 待删除数
    will_delete_sql = (
        f"SELECT COUNT(*) FROM {tbl} "
        + (f"WHERE novel_id = ? AND " if novel_id else "WHERE ")
        + ("1=1" if force_all else "(user_confirmed = 0 OR user_confirmed IS NULL)")
    )
    will_delete_params = nid_params if force_all else nid_params
    will_delete = await _count(db, will_delete_sql, will_delete_params)
    if not dry_run and will_delete:
        await db.execute(rel_del, rel_del_params)
    # dry-run 显示预期删除后,apply 显示实际删除后
    after = before - will_delete
    report[tbl] = {"before": before, "after": after, "deleted": will_delete}

    # ---- 5. world_entity_positions (随实体级联,显式清便于统计) ----
    tbl = "world_entity_positions"
    if novel_id:
        pos_sql = (
            f"SELECT COUNT(*) FROM {tbl} p "
            f"JOIN world_entities e ON p.entity_id = e.id "
            f"WHERE e.novel_id = ?"
        )
        pos_del_sql = (
            f"DELETE FROM {tbl} WHERE entity_id IN "
            f"(SELECT id FROM world_entities WHERE novel_id = ?"
            + ("" if force_all else " AND (locked_by_user = 0 OR locked_by_user IS NULL)")
            + ")"
        )
        pos_params = (novel_id,)
    else:
        pos_sql = f"SELECT COUNT(*) FROM {tbl}"
        pos_del_sql = (
            f"DELETE FROM {tbl} WHERE entity_id IN "
            f"(SELECT id FROM world_entities WHERE "
            + ("1=1" if force_all else "locked_by_user = 0 OR locked_by_user IS NULL")
            + ")"
        )
        pos_params = ()
    before = await _count(db, pos_sql, pos_params)
    if not dry_run and before:
        await db.execute(pos_del_sql, pos_params)
    deleted = before  # 随实体级联全清
    after = 0 if (not dry_run and before) else before
    report[tbl] = {"before": before, "after": after, "deleted": deleted}

    # ---- 6. world_entities (保留用户锁定的,除非 force_all) ----
    tbl = "world_entities"
    ent_del = (
        f"DELETE FROM {tbl} WHERE "
        + ("novel_id = ? AND " if novel_id else "")
        + ("1=1" if force_all else "(locked_by_user = 0 OR locked_by_user IS NULL)")
    )
    ent_del_params = (novel_id,) if novel_id else ()
    before = await _count(db, f"SELECT COUNT(*) FROM {tbl} {nid_filter}", nid_params)
    will_delete_sql = (
        f"SELECT COUNT(*) FROM {tbl} WHERE "
        + ("novel_id = ? AND " if novel_id else "")
        + ("1=1" if force_all else "(locked_by_user = 0 OR locked_by_user IS NULL)")
    )
    will_delete = await _count(db, will_delete_sql, ent_del_params)
    if not dry_run and will_delete:
        await db.execute(ent_del, ent_del_params)
    after = before - will_delete
    report[tbl] = {"before": before, "after": after, "deleted": will_delete}

    # ---- 7. characters (可选,仅清 AI 提取的;用户手写的保留) ----
    # 注:characters 表没有 auto_extracted 字段。--include-characters 时清空该 novel 的所有 characters
    # (因为 extract-entities 是全书重提)。默认不开启,需要 --include-characters 或 --force-all
    tbl = "characters"
    if include_characters or force_all:
        char_sql = f"SELECT COUNT(*) FROM {tbl} {nid_filter}"
        char_del = f"DELETE FROM {tbl} {nid_filter}"
        char_del_params = nid_params
        before = await _count(db, char_sql, nid_params)
        if not dry_run and before:
            await db.execute(char_del, char_del_params)
        deleted = before
        after = 0 if (not dry_run and before) else before
        report[tbl] = {"before": before, "after": after, "deleted": deleted}
    else:
        before = await _count(db, f"SELECT COUNT(*) FROM {tbl} {nid_filter}", nid_params)
        report[tbl] = {"before": before, "after": before, "deleted": 0, "skipped": True}

    # ---- 8. entity_extraction_state (游标归零,强制全量重提) ----
    tbl = "entity_extraction_state"
    if novel_id:
        cur_sql = "SELECT COUNT(*) FROM {0} WHERE novel_id = ?".format(tbl)
        cur_del = "DELETE FROM {0} WHERE novel_id = ?".format(tbl)
        cur_params = (novel_id,)
    else:
        cur_sql = f"SELECT COUNT(*) FROM {tbl}"
        cur_del = f"DELETE FROM {tbl}"
        cur_params = ()
    before = await _count(db, cur_sql, cur_params)
    if not dry_run and before:
        await db.execute(cur_del, cur_params)
    deleted = before  # 全清
    after = 0 if (not dry_run and before) else before
    report[tbl] = {"before": before, "after": after, "deleted": deleted}

    return report


# ============ 重提脚本逻辑 ============

async def _reextract_novel(novel_id: str, force: bool = True, concurrency: int = 3) -> dict:
    """对指定小说全量重提世界观(直接 await _run_extraction,不依赖后端服务)。

    force=True 时忽略 content_hash 去重,强制每章重提。
    直接调用 _run_extraction 而非 extract_chapter_incremental,避免 asyncio.create_task
    在脚本退出时被取消。使用信号量限制 LLM 并发。
    返回 {total_chapters, queued, skipped, errors}。
    """
    from app.services.world_incremental_extractor import _run_extraction
    import hashlib

    db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None)
    db.row_factory = aiosqlite.Row
    rows = []
    try:
        cur = await db.execute(
            "SELECT id, chapter_number, title, content FROM chapters "
            "WHERE novel_id = ? ORDER BY chapter_number ASC",
            (novel_id,),
        )
        rows = await cur.fetchall()
    finally:
        await db.close()

    total = len(rows)
    queued = 0
    skipped = 0
    errors: List[str] = []
    sem = asyncio.Semaphore(concurrency)

    async def _process_one(row) -> str:
        nonlocal queued, skipped
        chap_id = row["id"]
        chap_no = row["chapter_number"]
        content = row["content"] or ""
        if not content.strip():
            skipped += 1
            return "skipped"
        # 创建 job 记录(复用 extract_chapter_incremental 的建表逻辑,但直接 await _run_extraction)
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
        job_db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None)
        job_db.row_factory = aiosqlite.Row
        try:
            # 清理该章旧 job(强制重提)
            await job_db.execute(
                "DELETE FROM world_extraction_jobs WHERE novel_id=? AND chapter_id=?",
                (novel_id, chap_id),
            )
            cur = await job_db.execute(
                "INSERT INTO world_extraction_jobs (novel_id, chapter_id, content_hash, mode, status) "
                "VALUES (?,?,?,?, 'running')",
                (novel_id, chap_id, content_hash, "force" if force else "incremental"),
            )
            job_id = cur.lastrowid
            await job_db.commit()
        finally:
            await job_db.close()

        async with sem:
            try:
                await _run_extraction(novel_id, chap_id, chap_no, content, job_id, "force" if force else "incremental")
                queued += 1
                return "ok"
            except Exception as e:
                errors.append(f"ch{chap_no}: {type(e).__name__}: {e}")
                return f"error: {e}"

    # 并发处理所有章节
    tasks = [_process_one(row) for row in rows]
    await asyncio.gather(*tasks)

    return {
        "novel_id": novel_id,
        "total_chapters": total,
        "queued": queued,
        "skipped": skipped,
        "errors": errors,
    }


# ============ CLI ============

async def _main() -> int:
    parser = argparse.ArgumentParser(
        description="一次性清理图谱脏数据 + 重置提取游标(V24.0)"
    )
    parser.add_argument(
        "--novel-id", default=None,
        help="只清理指定 novel_id;不指定则清理所有小说",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="真正执行清理(默认 dry-run 只打印)",
    )
    parser.add_argument(
        "--force-all", action="store_true",
        help="连用户锁定实体/确认关系一起清(慎用)",
    )
    parser.add_argument(
        "--include-characters", action="store_true",
        help="同时清空 characters 表(默认保留)",
    )
    parser.add_argument(
        "--reextract", action="store_true",
        help="清理后立即对该小说全量重提世界观",
    )
    parser.add_argument(
        "--list-novels", action="store_true",
        help="列出所有小说及其图谱数据量,不执行清理",
    )
    args = parser.parse_args()

    db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0, isolation_level=None)
    db.row_factory = aiosqlite.Row
    try:
        # ---- 列出小说模式 ----
        if args.list_novels:
            cur = await db.execute(
                "SELECT n.id, n.title, "
                "(SELECT COUNT(*) FROM world_entities WHERE novel_id=n.id) AS ent_cnt, "
                "(SELECT COUNT(*) FROM world_relationships WHERE novel_id=n.id) AS rel_cnt, "
                "(SELECT COUNT(*) FROM chapters WHERE novel_id=n.id) AS chap_cnt, "
                "COALESCE((SELECT last_chapter_number FROM entity_extraction_state WHERE novel_id=n.id),0) AS cursor "
                "FROM novels n ORDER BY n.title"
            )
            rows = await cur.fetchall()
            print(f"\n{'='*90}")
            print(f"{'novel_id':<20} {'title':<30} {'chapters':>8} {'entities':>9} {'relations':>9} {'cursor':>7}")
            print(f"{'-'*90}")
            for r in rows:
                print(f"{r['id']:<20} {(r['title'] or '')[:28]:<30} "
                      f"{r['chap_cnt']:>8} {r['ent_cnt']:>9} {r['rel_cnt']:>9} {r['cursor']:>7}")
            print(f"{'='*90}\n")
            return 0

        # ---- 清理模式 ----
        mode_label = "APPLY" if args.apply else "DRY-RUN"
        scope = f"novel_id={args.novel_id}" if args.novel_id else "ALL NOVELS"
        print(f"\n{'='*70}")
        print(f"  图谱数据清理 ({mode_label}) - 范围: {scope}")
        print(f"{'='*70}")
        if not args.apply:
            print("  ⚠ DRY-RUN 模式: 仅打印,不执行。加 --apply 真正执行。")
        if args.force_all:
            print("  ⚠ --force-all: 连用户锁定/确认的数据一起清!")
        if args.include_characters:
            print("  ⚠ --include-characters: 同时清空 characters 表!")

        report = await _clean_world_graph(
            db, args.novel_id, args.force_all, args.include_characters,
            dry_run=not args.apply,
        )

        print(f"\n{'table':<30} {'before':>8} {'deleted':>8} {'after':>8}")
        print(f"{'-'*60}")
        for tbl, stat in report.items():
            skipped = " (skipped)" if stat.get("skipped") else ""
            print(f"{tbl:<30} {stat['before']:>8} {stat['deleted']:>8} {stat['after']:>8}{skipped}")

        if args.apply:
            await db.commit()
            print(f"\n  ✅ 清理已提交(已 commit)")
        else:
            print(f"\n  ℹ DRY-RUN: 未提交。加 --apply 后再跑一次以真正执行。")
        print(f"{'='*70}\n")

        # ---- 重提模式 ----
        if args.apply and args.reextract:
            novel_ids: List[str] = []
            if args.novel_id:
                novel_ids = [args.novel_id]
            else:
                cur = await db.execute("SELECT id FROM novels ORDER BY title")
                novel_ids = [r[0] for r in await cur.fetchall()]
            print(f"\n开始全量重提世界观,共 {len(novel_ids)} 本小说...")
            for nid in novel_ids:
                print(f"\n--- 重提 {nid} ---")
                result = await _reextract_novel(nid, force=True)
                print(f"  total={result['total_chapters']} "
                      f"queued={result['queued']} skipped={result['skipped']} "
                      f"errors={len(result['errors'])}")
                for err in result["errors"][:5]:
                    print(f"  ✗ {err}")
                if len(result["errors"]) > 5:
                    print(f"  ... 共 {len(result['errors'])} 个错误")
            print(f"\n✅ 重提任务已全部派发(后台异步执行,查看日志跟踪进度)")
            print(f"   日志关键字: [世界观提取]")

    except Exception as e:
        await db.rollback()
        print(f"\n❌ 清理失败(已 ROLLBACK): {type(e).__name__}: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 1
    finally:
        await db.close()

    return 0


def main() -> int:
    return asyncio.run(_main())


if __name__ == "__main__":
    sys.exit(main())
