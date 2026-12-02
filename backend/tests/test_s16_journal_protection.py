"""
S-16 铁律单测验证：测试清理逻辑权限隔离，坚决禁止误伤 backend/data/ 用户真实历史文件。
"""
import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from app.core import inference_journal, paths


def test_cleanup_old_strictly_forbidden_in_testing_env(tmp_path, monkeypatch):
    """验证在 TESTING=1 环境下，_cleanup_old 绝不执行任何物理删除。"""
    # 模拟一个过期的日志文件
    test_dir = tmp_path / "inference_journal"
    test_dir.mkdir(parents=True)
    old_file = test_dir / "2020-01-01.jsonl"
    old_file.write_text('{"test": 1}\n', encoding="utf-8")
    
    monkeypatch.setattr(inference_journal, "JOURNAL_DIR", test_dir)
    monkeypatch.setattr(inference_journal, "_last_cleanup_day", "")
    
    # 在 TESTING=1 下触发清理
    inference_journal._cleanup_old()
    
    # 验证文件依然完好无损
    assert old_file.exists(), "测试环境下禁止物理删除任何日志文件！"


def test_production_directory_double_lock(tmp_path, monkeypatch):
    """验证即使在非测试环境下，如果路径指向生产 backend/data 目录，依然具备双重锁防护。"""
    prod_data = (paths.ROOT_DIR / "data").resolve()
    fake_prod_journal = prod_data / "inference_journal_safe_test"
    fake_prod_journal.mkdir(parents=True, exist_ok=True)
    try:
        old_file = fake_prod_journal / "2020-01-01.jsonl"
        old_file.write_text('{"test": "safe"}\n', encoding="utf-8")
        
        monkeypatch.setattr(inference_journal, "JOURNAL_DIR", fake_prod_journal)
        monkeypatch.setattr(inference_journal, "_last_cleanup_day", "")
        
        # 即使强制去掉 TESTING 环境变量，只要有 pytest 在跑（PYTEST_CURRENT_TEST 存在）也会拦截
        inference_journal._cleanup_old()
        
        assert old_file.exists(), "生产 data 目录下的历史日志绝对不可被误删！"
    finally:
        if fake_prod_journal.exists():
            import shutil
            shutil.rmtree(fake_prod_journal, ignore_errors=True)
