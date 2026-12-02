"""世界模型迁移 CLI：旧 app.db → per-novel vault Markdown + world_model.db。

用法:
    python -m backend.scripts.migrate_to_world_model --novel-id <ID> --novel-name <名称>
    python -m backend.scripts.migrate_to_world_model --novel-id <ID> --novel-name <名称> --no-backup

可选:
    --app-db <path>      旧 app.db 路径（默认 backend/data/app.db）
    --vault-root <path>  vault 根目录（默认 <项目根>/vaults）
    --no-backup          跳过 app.db 备份

迁移特性：
- per-novel 独立 world_model.db（与 vault 文件夹对齐）
- deterministic id 映射（{prefix}_{old_id:012d}），幂等可续跑
- legacy 'related' 关系 → classification_status='unclassified'
- 旧表只读，全程原子事务
"""
import argparse
import sys
from pathlib import Path

# 确保项目根在 sys.path（支持 python -m 与直接运行）
_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from backend.app.world_model.migration import migrate_novel  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="迁移旧 app.db → per-novel vault Markdown + world_model.db"
    )
    parser.add_argument("--novel-id", required=True, help="小说唯一 id")
    parser.add_argument("--novel-name", required=True, help="小说名称")
    parser.add_argument("--app-db", default=None, help="旧 app.db 路径（默认 data/app.db）")
    parser.add_argument("--vault-root", default=None, help="vault 根目录")
    parser.add_argument(
        "--no-backup", action="store_true", help="跳过 app.db 备份"
    )
    args = parser.parse_args()

    app_db = Path(args.app_db) if args.app_db else None
    vault_root = Path(args.vault_root) if args.vault_root else None

    print(f"[migrate] 开始迁移: {args.novel_id} ({args.novel_name})")
    result = migrate_novel(
        novel_id=args.novel_id,
        novel_name=args.novel_name,
        app_db_path=app_db,
        vault_root=vault_root,
        backup=not args.no_backup,
    )

    print(f"[migrate] 迁移完成:")
    print(f"  db_path        = {result.db_path}")
    print(f"  vault_path     = {result.vault_path}")
    print(f"  backup_path    = {result.backup_path or '(skipped)'}")
    print(f"  entities       = {result.entities_migrated}")
    print(f"  relationships  = {result.relationships_migrated}")
    print(f"  chapters       = {result.chapters_migrated}")
    print(f"  events         = {result.events_migrated}")
    print(f"  positions      = {result.positions_migrated}")
    if result.errors:
        print(f"  errors         = {len(result.errors)}")
        for e in result.errors:
            print(f"    - {e}")
        return 1
    print("[migrate] ✓ 成功，无错误")
    return 0


if __name__ == "__main__":
    sys.exit(main())
