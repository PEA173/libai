"""交付物预览白名单回归：一个缺失的路径常量不许把全部根目录清零。"""
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.api.ai_subroutes import artifact_preview as mod


def test_allowed_roots_not_empty_and_mcp_adapter_previewable(monkeypatch, tmp_path):
    # 复刻安装版事实：旧 paths.py 没有 EXPORTS_DIR，但 mcp_adapters 仍必须可预览
    monkeypatch.setattr(mod, "_data_roots", lambda: [tmp_path])
    roots = mod._allowed_roots()
    assert roots, "白名单不能为空，否则所有交付物预览都会 403"

    adapter_dir = tmp_path / "mcp_adapters"
    adapter_dir.mkdir()
    adapter = adapter_dir / "wechat-chat.py"
    adapter.write_text("print('ok')\n", encoding="utf-8")

    resolved = mod._resolve_safe_file(str(adapter))
    assert resolved == adapter.resolve()


def test_resolve_safe_file_rejects_outside_roots(monkeypatch, tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("secret", encoding="utf-8")

    monkeypatch.setattr(mod, "_data_roots", lambda: [allowed])
    with pytest.raises(HTTPException) as exc:
        mod._resolve_safe_file(str(outside))
    assert exc.value.status_code == 403


def test_installed_app_mcp_adapter_is_allowed(monkeypatch):
    """安装版真实落盘：<app_root>/mcp/wechat-chat.py 必须能过白名单。"""
    app_exe = Path(r"D:\libai\libai-desktop\resources\backend\libai-backend.exe")
    target = Path(r"D:\libai\libai-desktop\mcp\wechat-chat.py")
    if not app_exe.exists() or not target.exists():
        pytest.skip("本机未安装该版本，跳过安装版路径回归")

    monkeypatch.setattr(sys, "executable", str(app_exe))
    resolved = mod._resolve_safe_file(str(target))
    assert resolved == target.resolve()
