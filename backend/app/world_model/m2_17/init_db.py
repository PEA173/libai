# backend/app/world_model/m2_17/init_db.py
import sqlite3
from pathlib import Path
from .schema import SCHEMA_SQL


def get_m2_17_db_path(novel_id: str) -> Path:
    """Get per-novel M2.17 database path."""
    from app.core.paths import get_vault_dir
    vault_path = get_vault_dir(novel_id)
    return vault_path / "m2_17_narrative_enhancement.db"


def init_m2_17_db(db_path: str | Path) -> None:
    """Initialize M2.17 database (idempotent)."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        # Execute DDL in an explicit transaction so rollback works
        # (executescript() auto-commits, making rollback ineffective for DDL)
        conn.execute("BEGIN;")
        for statement in SCHEMA_SQL.split(';'):
            stmt = statement.strip()
            if stmt:
                conn.execute(stmt)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_m2_17_db_by_novel(novel_id: str) -> Path:
    """Initialize M2.17 database for a novel. Returns the DB path."""
    db_path = get_m2_17_db_path(novel_id)
    init_m2_17_db(db_path)
    return db_path
