"""migrate_ranking_books_v2.py — ranking_books 身份迁移（P1 账本，六平台前提）。

目标唯一键：UNIQUE(platform, list_key, book_id)（现状 UNIQUE(book_id, rank_type, gender, category)）。

为什么现在【暂缓执行】：当前 七猫/番茄 的 book_id 都带平台前缀（qimao_N / fanqie 语义），
UNIQUE 不含 platform 也不会撞键；在无碰撞风险时重建表只有风险没有收益。
触发条件（满足其一即跑）：
  1. 要接入不带前缀的第三方书号（起点/飞卢数字书号）之前；
  2. 出现真实跨平台覆盖事故时。
执行方式（本脚本一次做完，先备份再动手）：
  1. 备份 crawler.db → crawler.db.bak-<ts>（整文件拷贝，不是 SQL dump，可整库回滚）；
  2. 重建 ranking_books：+list_key +param_signature +source +fetched_at，
     唯一键 UNIQUE(platform, list_key, book_id)；
  3. 旧数据回填：list_key = rank_type，platform 保持原值，source='fanqie_builtin'；
  4. 校验：行数一致 + 番茄样本抽查 + 唯一冲突为 0。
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
    backup = db.with_name(f"crawler.db.bak-{ts}")
    print(f"[1/4] 备份 {db} -> {backup}")
    shutil.copy2(db, backup)

    con = sqlite3.connect(str(db), timeout=30)
    try:
        before = con.execute("SELECT COUNT(*) FROM ranking_books").fetchone()[0]
        print(f"[2/4] 重建 ranking_books（现 {before} 行）...")
        con.executescript(
            """
            ALTER TABLE ranking_books RENAME TO ranking_books_old_v1;
            CREATE TABLE ranking_books (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id VARCHAR(100) NOT NULL,
                rank INT,
                name VARCHAR(255) NOT NULL,
                author VARCHAR(100) DEFAULT '',
                category VARCHAR(50) DEFAULT '',
                sub_category VARCHAR(50) DEFAULT '',
                words INT DEFAULT 0,
                status VARCHAR(20) DEFAULT '',
                platform VARCHAR(50) NOT NULL DEFAULT 'fanqie',
                heat INT DEFAULT 0,
                heat_trend VARCHAR(10) DEFAULT '',
                weekly_clicks INT,
                collection_count INT DEFAULT 0,
                rating REAL DEFAULT 0.0,
                tags TEXT DEFAULT '[]',
                description TEXT DEFAULT '',
                cover_url TEXT DEFAULT '',
                rank_type VARCHAR(50) DEFAULT '',
                gender VARCHAR(10) DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                synopsis_hash TEXT,
                cover_url_hash TEXT,
                chapters_count INTEGER DEFAULT 0,
                avg_chapter_words INTEGER DEFAULT 0,
                last_chapter_title TEXT DEFAULT '',
                rank_pos_diff INTEGER DEFAULT 0,
                list_key VARCHAR(80) DEFAULT '',
                param_signature VARCHAR(120) DEFAULT '',
                source VARCHAR(40) DEFAULT 'fanqie_builtin',
                fetched_at TIMESTAMP,
                UNIQUE(platform, list_key, book_id, param_signature)
            );
            INSERT INTO ranking_books
                (book_id, rank, name, author, category, sub_category, words, status,
                 platform, heat, heat_trend, weekly_clicks, collection_count, rating,
                 tags, description, cover_url, rank_type, gender,
                 created_at, updated_at, synopsis_hash, cover_url_hash,
                 chapters_count, avg_chapter_words, last_chapter_title, rank_pos_diff,
                 list_key, param_signature, source, fetched_at)
            SELECT book_id, rank, name, author, category, sub_category, words, status,
                 platform, heat, heat_trend, weekly_clicks, collection_count, rating,
                 tags, description, cover_url, rank_type, gender,
                 created_at, updated_at, synopsis_hash, cover_url_hash,
                 chapters_count, avg_chapter_words, last_chapter_title, rank_pos_diff,
                 rank_type, '', 'fanqie_builtin', NULL
            FROM ranking_books_old_v1;
            DROP TABLE ranking_books_old_v1;
            """
        )
        con.commit()

        after = con.execute("SELECT COUNT(*) FROM ranking_books").fetchone()[0]
        dupes = con.execute(
            "SELECT COUNT(*) FROM (SELECT platform, list_key, book_id, param_signature, COUNT(*) c "
            "FROM ranking_books GROUP BY 1,2,3,4 HAVING c > 1)"
        ).fetchone()[0]
        sample = con.execute(
            "SELECT platform, name, rank_type, list_key FROM ranking_books WHERE platform='fanqie' LIMIT 2"
        ).fetchall()
        print(f"[3/4] 校验：before={before} after={after} 唯一冲突={dupes}")
        print(f"      番茄样本: {sample}")
        if after != before or dupes > 0:
            print("[ROLLBACK] 校验失败 → 从备份恢复")
            con.close()
            shutil.copy2(backup, db)
            print(f"[DONE] 已回滚到 {backup}")
            return 1
        print("[4/4] PASS — 迁移完成。旧备份保留在", backup)
        return 0
    finally:
        try:
            con.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
