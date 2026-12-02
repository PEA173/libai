"""
迁移脚本：将 download_book_sources 表中明文存储的 API Key 加密。
运行方式：cd backend && python scripts/migrate_encrypt_api_keys.py

安全特性：
- 自动检测已加密的 Fernet 格式（跳过，避免重复加密）
- 只加密明文数据
- 事务性写入（出错回滚）
- 运行前打印将要修改的记录数，要求确认
"""
import sys
import os
import asyncio

# 确保 backend 目录在 sys.path 中
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aiosqlite
from app.core.crypto import encrypt_api_key, decrypt_api_key
from app.core.paths import DATABASE_PATH


def is_fernet_encrypted(value: str) -> bool:
    """判断是否为 Fernet 加密格式（gAAAAA 前缀）"""
    return bool(value and value.startswith("gAAAAA"))


async def migrate():
    db_path = str(DATABASE_PATH)
    if not os.path.exists(db_path):
        print(f"[错误] 数据库不存在: {db_path}")
        return

    async with aiosqlite.connect(db_path) as db:
        # 1. 查询所有 api_key
        cursor = await db.execute(
            "SELECT id, name, api_key FROM download_book_sources WHERE api_key IS NOT NULL AND api_key != ''"
        )
        rows = await cursor.fetchall()

        if not rows:
            print("[信息] 没有需要迁移的 API Key")
            return

        # 2. 分类：明文 vs 已加密
        plaintext_rows = []
        encrypted_rows = []
        for row in rows:
            source_id, name, api_key = row
            if is_fernet_encrypted(api_key):
                encrypted_rows.append(row)
            else:
                plaintext_rows.append(row)

        print(f"=== API Key 迁移报告 ===")
        print(f"总记录数: {len(rows)}")
        print(f"已加密（跳过）: {len(encrypted_rows)}")
        print(f"待加密（明文）: {len(plaintext_rows)}")
        print()

        if not plaintext_rows:
            print("[信息] 所有 API Key 已加密，无需迁移")
            return

        # 3. 显示待迁移记录
        for row in plaintext_rows:
            source_id, name, api_key = row
            preview = api_key[:12] + "..." if len(api_key) > 12 else api_key
            print(f"  - {name} (id={source_id}): {preview}")

        print()
        response = input("确认加密以上记录？(y/N): ").strip().lower()
        if response != 'y':
            print("[取消] 迁移已取消")
            return

        # 4. 执行加密（事务性）
        success_count = 0
        for row in plaintext_rows:
            source_id, name, api_key = row
            try:
                encrypted = encrypt_api_key(api_key)
                # 验证：解密后与原值一致
                decrypted = decrypt_api_key(encrypted)
                if decrypted != api_key:
                    print(f"[错误] {name}: 加密验证失败，跳过")
                    continue

                await db.execute(
                    "UPDATE download_book_sources SET api_key = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (encrypted, source_id)
                )
                success_count += 1
                print(f"  [OK] {name}")
            except Exception as e:
                print(f"[错误] {name}: {e}")

        await db.commit()
        print(f"\n=== 迁移完成: {success_count}/{len(plaintext_rows)} 条记录已加密 ===")


if __name__ == "__main__":
    asyncio.run(migrate())