"""T-317：冷启动惰性化回归测试。

锁定两件事：
1. 模型不在本地时，embedding 服务**不再**为 sentence_transformers 付导入代价
   （该导入链含 torch/transformers，本机实测 31.8s；旧实现是必然失败的分支）。
2. ddddocr 只在真正需要 OCR 回退时才导入（旧实现放在模块顶层，拖进 onnxruntime/cv2）。

这两条都是「启动时序 / 惰性化」的实现约定，不是业务行为；业务行为断言见
test_health_status.py 与下面的端点测试。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]


class _ImportCounter:
    """统计某个模块被真正执行导入的次数（不改变导入结果）。"""

    def __init__(self, name: str) -> None:
        self.name = name
        self.count = 0

    def find_module(self, fullname, path=None):  # pragma: no cover - 兼容旧协议
        return None

    def find_spec(self, fullname, path=None, target=None):
        if fullname == self.name or fullname.startswith(self.name + "."):
            import importlib.machinery
            import importlib.util

            self.count += 1
            # 交给标准机制真正去导入：返回 None 会让后续 finder 接手，
            # 所以这里显式用 PathFinder，避免递归到自己。
            return importlib.machinery.PathFinder.find_spec(fullname, path)
        return None


@pytest.fixture
def import_counter():
    """安装一个只计数的 meta path finder，退出时移除。"""

    def _install(name: str) -> _ImportCounter:
        counter = _ImportCounter(name)
        sys.meta_path.insert(0, counter)
        return counter

    installed = []

    def _factory(name: str) -> _ImportCounter:
        counter = _install(name)
        installed.append(counter)
        return counter

    yield _factory
    for counter in installed:
        try:
            sys.meta_path.remove(counter)
        except ValueError:
            pass


# --------------------------------------------------------------------------
# 1) embedding：模型不在本地 → 不导入 sentence_transformers，直接 ONNX
# --------------------------------------------------------------------------


def test_embed_fn_skips_sentence_transformers_when_model_absent(monkeypatch, import_counter):
    from app.reader_v2.services import embedding_service as es

    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.setattr(es, "EMBEDDING_MODEL", "BAAI/t317-model-definitely-not-present")
    monkeypatch.setattr(es, "_embed_fn", None)

    assert es._sentence_transformers_worth_loading() is False

    counter = import_counter("sentence_transformers")
    fn = es._get_embed_fn()

    assert counter.count == 0, "模型不在本地时不应导入 sentence_transformers"
    assert type(fn).__name__ == "ONNXMiniLM_L6_V2", "应回退到 ChromaDB 内置 ONNX 模型"


def test_embed_fn_singleton_initialised_once(monkeypatch):
    from app.reader_v2.services import embedding_service as es

    import chromadb.utils.embedding_functions as cef

    monkeypatch.setattr(es, "_embed_fn", None)
    calls = {"n": 0}

    class _Boom(Exception):
        pass

    def _spy(*args, **kwargs):
        calls["n"] += 1
        raise _Boom("stop after counting")

    # 让重依赖路径确定性地失败，确保走 ONNX 分支并且只构造一次。
    # 注意：ONNXMiniLM_L6_V2 是在函数体内 from-import 的，必须打在源模块上。
    monkeypatch.setattr(es, "_sentence_transformers_worth_loading", lambda: False)
    monkeypatch.setattr(cef, "ONNXMiniLM_L6_V2", _spy)

    with pytest.raises(_Boom):
        es._get_embed_fn()
    assert calls["n"] == 1

    monkeypatch.setattr(es, "_embed_fn", None)


def test_sentence_transformers_tried_when_download_allowed(monkeypatch):
    """显式允许联网下载时保持旧行为（不因惰性化而失去高质量模型能力）。"""
    from app.reader_v2.services import embedding_service as es

    monkeypatch.setenv("HF_HUB_OFFLINE", "0")
    monkeypatch.setattr(es, "EMBEDDING_MODEL", "BAAI/t317-model-definitely-not-present")
    assert es._sentence_transformers_worth_loading() is True


# --------------------------------------------------------------------------
# 2) glyph_hash_engine：ddddocr 惰性
# --------------------------------------------------------------------------


def test_ddddocr_not_imported_at_module_import(import_counter):
    import importlib

    from app.services import glyph_hash_engine as g

    counter = import_counter("ddddocr")
    sys.modules.pop("ddddocr", None)
    importlib.reload(g)

    assert counter.count == 0, "导入 glyph_hash_engine 时不应连带导入 ddddocr"


def test_has_dddocr_is_memoised(monkeypatch):
    from app.services import glyph_hash_engine as g

    calls = {"n": 0}
    original = g._get_ddddocr

    def _spy():
        calls["n"] += 1
        return original()

    monkeypatch.setattr(g, "_ddddocr_module", None)
    monkeypatch.setattr(g, "_ddddocr_probed", False)
    monkeypatch.setattr(g, "_get_ddddocr", _spy)

    first = g.has_dddocr()
    second = g.has_dddocr()
    assert first == second
    # has_dddocr 每次都会问一次 _get_ddddocr，但真正导入由 _ddddocr_probed 挡住
    assert g._ddddocr_probed is True
    assert calls["n"] == 2


def test_ddddocr_lazy_import_happens_on_first_use(import_counter):
    import importlib

    from app.services import glyph_hash_engine as g

    sys.modules.pop("ddddocr", None)
    importlib.reload(g)
    counter = import_counter("ddddocr")

    first = g.has_dddocr()
    after_first = counter.count
    second = g.has_dddocr()

    assert first is second
    if first:
        assert after_first == 1, "首次使用时导入一次"
        assert counter.count == after_first, "第二次不应重复导入"


# --------------------------------------------------------------------------
# 3) 首次访问必须能真的自己初始化并成功（惰性化不许把能力弄丢）
# --------------------------------------------------------------------------


def test_embed_fn_produces_vector_on_first_use(monkeypatch):
    """第一次真正要用向量时，服务自己把 embedding 建起来并真的算得出向量。"""
    from app.reader_v2.services import embedding_service as es

    monkeypatch.setattr(es, "_embed_fn", None)
    fn = es._get_embed_fn()
    vectors = fn(["梨最好食：一句测试文本"])

    assert len(vectors) == 1
    assert len(vectors[0]) > 0
    # numpy 标量也算数：只要每个分量都能无损转成 float（顺带排除 NaN）
    for value in list(vectors[0])[:5]:
        assert float(value) == float(value)
    # 第二次直接复用单例，不重复初始化
    assert es._get_embed_fn() is fn


def test_ddddocr_first_use_can_construct_engine():
    """第一次要用 OCR 回退时，ddddocr 能自己导入并构造出识别器。"""
    from app.services import glyph_hash_engine as g

    ddddocr = g._get_ddddocr()
    if ddddocr is None:
        pytest.skip("本机未安装 ddddocr（能力本就降级，不算回归）")
    engine = ddddocr.DdddOcr(show_ad=False)
    assert hasattr(engine, "classification")


# --------------------------------------------------------------------------
# 4) 启动语义不变
# --------------------------------------------------------------------------


def test_import_app_main_still_ok():
    result = subprocess.run(
        [sys.executable, "-c", "import app.main; print('IMPORT_OK')"],
        cwd=str(BACKEND),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert "IMPORT_OK" in result.stdout, result.stderr[-2000:]


def test_health_200_and_warming_up_503_semantics():
    from fastapi.testclient import TestClient

    from app.core import startup_state
    from app.main import app

    client = TestClient(app)

    resp = client.get("/api/health")
    assert resp.status_code == 200

    url = "/api/t317-never-mounted"
    startup_state.set_flag("routes_ready", False)
    try:
        warming = client.get(url)
        assert warming.status_code == 503
        assert warming.json().get("detail") == "warming_up"
        assert warming.json().get("retry_after") == 1
        assert warming.headers.get("Retry-After") == "1"
    finally:
        startup_state.set_flag("routes_ready", True)

    after = client.get(url)
    assert after.status_code == 404, "路由就绪后恢复真实 404（行为不变）"
