import json
import time
import pytest
from pathlib import Path
from unittest.mock import patch
from app.services.backup_health_service import BackupHealthService


def test_backup_health_inspect_target(tmp_path):
    """测试单个备份盘目标状态与衰减检测"""
    # 1. 目录不存在
    not_exist = tmp_path / "not_exist_backup"
    res1 = BackupHealthService.inspect_target(not_exist)
    assert res1["exists"] is False
    assert res1["level"] == "CRITICAL"

    # 2. 目录存在但无 latest.txt
    empty_dir = tmp_path / "empty_backup"
    empty_dir.mkdir(parents=True, exist_ok=True)
    res2 = BackupHealthService.inspect_target(empty_dir)
    assert res2["exists"] is True
    assert res2["latest_stamp"] is None
    assert res2["level"] == "CRITICAL"

    # 3. 目录存在且有最新备份 (2 天前)
    fresh_dir = tmp_path / "fresh_backup"
    fresh_stamp = "20261110_120000"
    fresh_target = fresh_dir / fresh_stamp
    fresh_target.mkdir(parents=True, exist_ok=True)
    (fresh_dir / "latest.txt").write_text(fresh_stamp, encoding="utf-8")
    (fresh_target / "manifest.json").write_text(json.dumps({"total_bytes": 10485760}), encoding="utf-8")
    
    # 修改 mtime 为 2 天前
    two_days_ago = time.time() - (2 * 86400)
    import os
    os.utime(fresh_target, (two_days_ago, two_days_ago))
    
    res3 = BackupHealthService.inspect_target(fresh_dir)
    assert res3["level"] == "HEALTHY"
    assert res3["latest_stamp"] == fresh_stamp
    assert res3["age_days"] <= 3.0
    assert res3["size_mb"] == 10.0

    # 4. 衰减备份 (10 天前) -> WARNING
    ten_days_ago = time.time() - (10 * 86400)
    os.utime(fresh_target, (ten_days_ago, ten_days_ago))
    res4 = BackupHealthService.inspect_target(fresh_dir)
    assert res4["level"] == "WARNING"

    # 5. 严重衰减备份 (25 天前) -> CRITICAL
    twenty_five_days_ago = time.time() - (25 * 86400)
    os.utime(fresh_target, (twenty_five_days_ago, twenty_five_days_ago))
    res5 = BackupHealthService.inspect_target(fresh_dir)
    assert res5["level"] == "CRITICAL"


def test_backup_health_overall_evaluation(tmp_path):
    """测试多盘汇总健康评估"""
    disk_a = tmp_path / "disk_a"
    disk_b = tmp_path / "disk_b"
    
    # 两个盘都不存在 -> CRITICAL
    rep_crit = BackupHealthService.check_backup_health([disk_a, disk_b])
    assert rep_crit["overall_level"] == "CRITICAL"
    assert len(rep_crit["reports"]) == 2

    # A 盘健康，B 盘缺失 -> WARNING (单点故障提示)
    stamp = "20261112_010000"
    target_a = disk_a / stamp
    target_a.mkdir(parents=True, exist_ok=True)
    (disk_a / "latest.txt").write_text(stamp, encoding="utf-8")
    (target_a / "manifest.json").write_text(json.dumps({"total_bytes": 2048}), encoding="utf-8")

    rep_single = BackupHealthService.check_backup_health([disk_a, disk_b])
    assert rep_single["overall_level"] == "WARNING"

    # A 盘与 B 盘皆健康 -> HEALTHY
    target_b = disk_b / stamp
    target_b.mkdir(parents=True, exist_ok=True)
    (disk_b / "latest.txt").write_text(stamp, encoding="utf-8")
    (target_b / "manifest.json").write_text(json.dumps({"total_bytes": 2048}), encoding="utf-8")

    rep_dual = BackupHealthService.check_backup_health([disk_a, disk_b])
    assert rep_dual["overall_level"] == "HEALTHY"


def test_backup_trigger_success_and_permission_denied(tmp_path):
    """测试一键在线备份执行以及异常防御"""
    # 模拟数据源
    fake_data = tmp_path / "fake_data"
    fake_data.mkdir(parents=True, exist_ok=True)
    
    # 模拟一个 SQLite 数据库文件
    import sqlite3
    db_file = fake_data / "app.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE test_tbl (id INT, name TEXT)")
    conn.execute("INSERT INTO test_tbl VALUES (1, 'demo')")
    conn.commit()
    conn.close()

    dest_backup = tmp_path / "backup_dest"

    # 1. 成功备份
    res = BackupHealthService.trigger_backup(dest_root=dest_backup, data_dir=fake_data, light=True)
    assert res["success"] is True
    assert (dest_backup / "latest.txt").exists()
    assert res["total_bytes"] > 0
    assert (Path(res["dest"]) / "manifest.json").exists()

    # 2. 目标盘异常/不可写防御（模拟 PermissionError）
    with patch.object(Path, "mkdir", side_effect=PermissionError("拒绝访问")):
        bad_res = BackupHealthService.trigger_backup(dest_root=Path("Z:/locked_disk"), data_dir=fake_data)
        assert bad_res["success"] is False
        assert "无法写入" in bad_res["message"] or "拒绝访问" in bad_res["error"]
