from app.services.font_sync_reconciler import reconcile_text_encoding_artifacts
from app.services.creation_trend_service import _safe_text


def test_reconcile_shentongzhe_mapping():
    assert "神通者" in reconcile_text_encoding_artifacts("神通老")
    assert "身具骨者" in reconcile_text_encoding_artifacts("身具骨老")


def test_creation_trend_safe_text_reconciles():
    assert _safe_text("神通老") == "神通者"
