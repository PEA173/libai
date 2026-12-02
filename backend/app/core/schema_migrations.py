"""Schema 版本与迁移前快照（T-047）。

背景（实测）：
- 本项目**没有** alembic，也没有 schema 版本号（未用 PRAGMA user_version）。
- 现有迁移 = 散落在各模块的**幂等 ALTER TABLE** + database.py 的 run_schema_migrations()
  （靠 PRAGMA table_info 判断列是否存在）。能用，但没有版本标记、没有顺序保证、
  **迁移失败后没有可回退的数据快照**。
- app.db 已达 485MB，所以快照必须走 SQLite 的 backup API（不 block 太久），不能每次启动全量 copy。

本模块只做三件事，且**不改变现有迁移行为**：
1. 用 PRAGMA user_version 记录 schema 版本（从今天开始盖章）。
2. 提供有序迁移注册表；v1 = 基线（只盖章，不做 DDL）—— 现有幂等迁移暂时仍是
   schema 的事实来源，后续再逐个吸收进注册表（见 T-047 后续）。
3. 迁移前做数据库快照，保留最近 N 份；迁移失败时**版本不前进**，快照保留。

CLI：
  python -m app.core.schema_migrations --status
  python -m app.core.schema_migrations --migrate [--db PATH] [--no-snapshot]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence

logger = logging.getLogger(__name__)

KEEP_SNAPSHOTS = 3


@dataclass
class MigrationResult:
    from_version: int
    to_version: int
    applied: List[str] = field(default_factory=list)
    snapshot: Optional[str] = None
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.error is None

    def as_dict(self) -> dict:
        return {
            "ok": self.ok, "from_version": self.from_version, "to_version": self.to_version,
            "applied": self.applied, "snapshot": self.snapshot, "error": self.error,
        }


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    apply: Optional[Callable[[sqlite3.Connection], None]] = None


# v1 = 基线：只盖版本号，不做 DDL。
# 现有散落的幂等 ALTER TABLE 仍按原样在启动时执行（本模块不接管，避免一次改太多）。
MIGRATIONS: Sequence[Migration] = (
    Migration(1, "baseline-stamp"),
)

LATEST_VERSION = max(m.version for m in MIGRATIONS)


def _resolve_db(explicit: Optional[str]) -> Path:
    if explicit:
        return Path(explicit)
    try:
        from app.core.database import settings  # 延迟导入，避免 CLI 时拉起整套应用
        return Path(settings.data_path) / "app.db"
    except Exception:
        here = Path(__file__).resolve()
        return here.parents[2] / "data" / "app.db"


def get_version(conn: sqlite3.Connection) -> int:
    cur = conn.execute("PRAGMA user_version")
    row = cur.fetchone()
    return int(row[0]) if row else 0


def _set_version(conn: sqlite3.Connection, version: int) -> None:
    # PRAGMA 不接受参数绑定，version 已由注册表（整型常量）来，做一次强制转型即可。
    conn.execute(f"PRAGMA user_version={int(version)}")


def snapshot_db(db_path: Path, keep: int = KEEP_SNAPSHOTS) -> Optional[str]:
    """用 SQLite backup API 做一致性快照；返回快照路径（失败返回 None）。"""
    if not db_path.is_file():
        return None
    out_dir = db_path.parent / "backups"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = out_dir / f"app-before-migrate-{stamp}.db"
    try:
        # 必须显式 close：`with sqlite3.connect(...)` 只提交事务、不关连接，
        # 连接活到函数返回，Windows 下本函数随后的 unlink 就会一直撞 WinError 32（旧快照永远收不掉）。
        with closing(sqlite3.connect(str(db_path))) as src, closing(
            sqlite3.connect(str(target))
        ) as dst:
            src.backup(dst)
            dst.commit()
    except Exception as exc:  # noqa: BLE001 - 快照失败必须显式暴露，不能静默
        print(f"[snapshot] 失败: {exc}", file=sys.stderr)
        return None
    snaps = sorted(out_dir.glob("app-before-migrate-*.db"))
    for old in snaps[:-keep] if len(snaps) > keep else []:
        try:
            old.unlink()
        except OSError as exc:  # 旧快照删不掉不影响本次迁移，但必须留痕才能定位磁盘/权限问题
            logger.warning(f"[snapshot] 旧快照回收失败，需手工清理: {old}: {exc}")
    return str(target)


def migrate(db_path: Optional[Path] = None, do_snapshot: bool = True,
            keep: int = KEEP_SNAPSHOTS) -> MigrationResult:
    path = Path(db_path) if db_path else _resolve_db(None)
    result = MigrationResult(from_version=0, to_version=0)
    if not path.is_file():
        result.error = f"数据库不存在: {path}"
        return result

    conn = sqlite3.connect(str(path))
    # 显式事务模式：默认 isolation_level 下 Python 的 sqlite3 不保证 DDL 可回滚，
    # 而迁移里几乎全是 DDL（CREATE/ALTER），所以必须自己 BEGIN/ROLLBACK。
    conn.isolation_level = None
    try:
        current = get_version(conn)
        result.from_version = result.to_version = current
        pending = [m for m in MIGRATIONS if m.version > current]
        if not pending:
            return result

        if do_snapshot:
            result.snapshot = snapshot_db(path, keep=keep)
            if result.snapshot is None:
                result.error = "迁移前快照失败，已中止（不冒险改数据）"
                return result

        for m in pending:
            try:
                conn.execute("BEGIN")
                if m.apply is not None:
                    m.apply(conn)
                _set_version(conn, m.version)
                conn.execute("COMMIT")
                result.applied.append(f"{m.version}:{m.name}")
                result.to_version = m.version
            except Exception as exc:  # noqa: BLE001 - 失败要留痕并停在该版本
                try:
                    conn.execute("ROLLBACK")
                except Exception as rb_exc:  # noqa: BLE001 - 回滚失败更要留痕
                    print(
                        f"[migrate] {m.version}:{m.name} 回滚失败: {rb_exc}",
                        file=sys.stderr,
                    )
                    logger.error(
                        f"[migrate] 回滚 {m.version}:{m.name} 失败，版本停在前一版: {rb_exc}"
                    )
                result.error = f"{m.version}:{m.name} 失败: {exc}"
                return result
        return result
    finally:
        conn.close()


def status(db_path: Optional[Path] = None) -> dict:
    path = Path(db_path) if db_path else _resolve_db(None)
    info = {"db": str(path), "exists": path.is_file(), "latest": LATEST_VERSION,
            "current": None, "pending": [], "size_mb": None}
    if not path.is_file():
        return info
    info["size_mb"] = round(path.stat().st_size / (1024 * 1024), 1)
    conn = sqlite3.connect(str(path))
    try:
        v = get_version(conn)
    finally:
        conn.close()
    info["current"] = v
    info["pending"] = [f"{m.version}:{m.name}" for m in MIGRATIONS if m.version > v]
    return info


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="schema 版本与迁移（供安装器/自检调用）")
    ap.add_argument("--db", default=None, help="数据库路径（默认 backend/data/app.db）")
    ap.add_argument("--status", action="store_true", help="只打印状态")
    ap.add_argument("--migrate", action="store_true", help="执行迁移（默认先做快照）")
    ap.add_argument("--no-snapshot", action="store_true", help="跳过快照（不建议）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.status or not args.migrate:
        info = status(args.db)
        print(json.dumps(info, ensure_ascii=False) if args.json else "\n".join(f"{k}: {v}" for k, v in info.items()))
        return 0

    res = migrate(args.db, do_snapshot=not args.no_snapshot)
    if args.json:
        print(json.dumps(res.as_dict(), ensure_ascii=False))
    else:
        print(f"版本 {res.from_version} -> {res.to_version}；已执行 {res.applied or '无'}")
        if res.snapshot:
            print(f"迁移前快照: {res.snapshot}")
        if res.error:
            print(f"[FAIL] {res.error}", file=sys.stderr)
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
