"""migrate_daily_snapshots_v2.py — daily_ranking_snapshots 约束升级与多平台扩展。

升级内容：
1. channel CHECK 扩充为 ('male', 'female', 'all', 'mixed')；
2. 新增 list_key 与 param_signature 字段；
3. 唯一约束由 (snapshot_date, platform, board_name, category_name, book_id)
   升级为 (snapshot_date, platform, channel, board_name, category_name, list_key, book_id, param_signature)，
   彻底杜绝男女频同榜同书、或不同参数周期撞键的问题；
4. 备份数据库并无损迁移全量存量快照。
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.paths import CRAWLER_DB_PATH  # noqa: E402


def main() -> int:
    db = Path(CRAWLER_DB_PATH)
    if not db.exists():
        print(f"[ABORT] 找不到 {db}")
        return 1

    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = db.with_name(f"crawler.db.snapshots-bak-{ts}")
    print(f"[1/4] 备份 {db} -> {backup}")
    shutil.copy2(db, backup)

    con = sqlite3.connect(str(db), timeout=30)
    try:
        before = con.execute("SELECT COUNT(*) FROM daily_ranking_snapshots").fetchone()[0]
        print(f"[2/4] 重建 daily_ranking_snapshots（现存 {before} 行快照）...")
        con.executescript(
            """
            ALTER TABLE daily_ranking_snapshots RENAME TO daily_ranking_snapshots_old_v1;
            CREATE TABLE daily_ranking_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_date DATE NOT NULL DEFAULT (date('now')),
                platform VARCHAR(50) NOT NULL,
                channel VARCHAR(20) NOT NULL CHECK (channel IN ('male', 'female', 'all', 'mixed')),
                board_name VARCHAR(50) NOT NULL,
                category_name VARCHAR(50) NOT NULL,
                book_id VARCHAR(100) NOT NULL,
                title VARCHAR(255) NOT NULL,
                author_name VARCHAR(100) NOT NULL DEFAULT '',
                synopsis TEXT DEFAULT '',
                tags TEXT DEFAULT '[]',
                current_rank INT NOT NULL,
                yesterday_rank INT,
                rank_delta INT DEFAULT 0,
                chapter_count INT DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                snapshot_at TIMESTAMP,
                fingerprint TEXT,
                fetched_at TIMESTAMP,
                source TEXT DEFAULT 'html',
                list_key VARCHAR(80) DEFAULT '',
                param_signature VARCHAR(120) DEFAULT '',
                UNIQUE(snapshot_date, platform, channel, board_name, category_name, list_key, book_id, param_signature)
            );
            INSERT INTO daily_ranking_snapshots
                (id, snapshot_date, platform, channel, board_name, category_name, book_id,
                 title, author_name, synopsis, tags, current_rank, yesterday_rank, rank_delta,
                 chapter_count, created_at, snapshot_at, fingerprint, fetched_at, source,
                 list_key, param_signature)
            SELECT id, snapshot_date, platform, channel, board_name, category_name, book_id,
                 title, author_name, synopsis, tags, current_rank, yesterday_rank, rank_delta,
                 chapter_count, created_at, snapshot_at, fingerprint, fetched_at, source,
                 board_name, ''
            FROM daily_ranking_snapshots_old_v1;
            DROP TABLE daily_ranking_snapshots_old_v1;
            CREATE INDEX idx_snapshots_date_category ON daily_ranking_snapshots(snapshot_date, category_name, rank_delta DESC);
            CREATE INDEX idx_snapshots_book_date ON daily_ranking_snapshots(book_id, snapshot_date);
            """
        )
        con.commit()

        after = con.execute("SELECT COUNT(*) FROM daily_ranking_snapshots").fetchone()[0]
        print(f"[3/4] 校验：before={before} after={after}")
        if after != before:
            print("[ROLLBACK] 行数不一致，立即回滚！")
            con.close()
            shutil.copy2(backup, db)
            return 1
        print("[4/4] PASS — daily_ranking_snapshots 迁移完成！")
        return 0
    finally:
        try:
            con.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
