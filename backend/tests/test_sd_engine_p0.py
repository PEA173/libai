"""封面创作 P0（本地生图引擎按需下载 + 显存分档 + 启动超时 + 三级 OOM 自愈）定向单测。"""

from __future__ import annotations

import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.core import sd_server_runtime as sdr


def test_typo_ggml_file_removed():
    repo_sd_dir = Path(__file__).resolve().parents[1] / "bin" / "sd-server"
    assert not (repo_sd_dir / "ggml.d l").exists()


def test_binary_and_model_manifests_have_direct_urls_and_sha256():
    for variant in ("vulkan", "cuda", "cpu"):
        assert variant in sdr.SD_BINARY_MANIFEST
        archives = sdr.SD_BINARY_MANIFEST[variant]["archives"]
        assert len(archives) >= 1
        for arc in archives:
            assert arc["url"].startswith("https://")
            assert arc["size"] > 10_000_000
            assert len(arc["sha256"]) == 64

    ids = {m["id"] for m in sdr.RECOMMENDED_SD_MODELS}
    assert {"flux2_klein_4b_q4", "z_image_turbo_q4", "illustrious_xl_sdxl"} <= ids
    for rec in sdr.RECOMMENDED_SD_MODELS:
        assert len(rec["files"]) >= 1
        for f in rec["files"]:
            assert "/resolve/master/" in f["url"]
            assert f["size"] > 100_000_000
            assert len(f["sha256"]) == 64


@pytest.mark.parametrize(
    "nvidia_out,expected_model,expected_low_vram,expected_tier",
    [
        ("NVIDIA GeForce GTX 1060 6GB, 6144\n", "flux2_klein_4b_q4", True, "6GB"),
        ("NVIDIA GeForce RTX 3070, 8192\n", "z_image_turbo_q4", False, "8GB"),
        ("NVIDIA GeForce RTX 4070 Ti, 12282\n", "illustrious_xl_sdxl", False, "12GB+"),
    ],
)
def test_detect_gpu_profile_vram_tiers(monkeypatch, nvidia_out, expected_model, expected_low_vram, expected_tier):
    monkeypatch.setattr(sdr.subprocess, "check_output", lambda *a, **kw: nvidia_out)
    prof = sdr.detect_gpu_profile(force_refresh=True)
    assert prof["recommended_model_id"] == expected_model
    assert prof["low_vram_recommended"] is expected_low_vram
    assert prof["vram_tier"] == expected_tier
    assert prof["has_nvidia"] is True


def test_detect_gpu_profile_fallback_on_error(monkeypatch):
    def _boom(*a, **kw):
        raise FileNotFoundError("nvidia-smi not found")

    monkeypatch.setattr(sdr.subprocess, "check_output", _boom)
    prof = sdr.detect_gpu_profile(force_refresh=True)
    assert prof["low_vram_recommended"] is True
    assert prof["recommended_model_id"] == "flux2_klein_4b_q4"
    assert prof["has_nvidia"] is False


def test_startup_timeout_and_oom_detection():
    assert sdr._startup_timeout_for("flux-2-klein-4b-Q4_K_M.gguf", True) == 90.0
    assert sdr._startup_timeout_for("z_image_turbo-Q4_0.gguf", True) == 120.0
    assert sdr._startup_timeout_for("Illustrious-XL-v0.1.safetensors", False) == 120.0

    assert sdr._is_oom_text("CUDA out of memory while allocating 1.2 GiB")
    assert sdr._is_oom_text("VK_ERROR_OUT_OF_DEVICE_MEMORY")
    assert sdr._is_oom_text("ggml_backend_cuda_buffer_type_alloc_buffer failed")
    assert sdr._is_oom_text("fatal OOM during decode")
    assert not sdr._is_oom_text("invalid prompt syntax")
    assert not sdr._is_oom_text("zoom lens in dark room of doom")


def test_sd_engine_mutating_endpoints_require_destructive_auth():
    from app.api.sd_engine import router
    from app.middleware.auth import require_destructive_auth

    mutating_paths = {
        "/sd-engine/start",
        "/sd-engine/stop",
        "/sd-engine/download-binary",
        "/sd-engine/download",
        "/sd-engine/download/cancel",
        "/sd-engine/open-models-dir",
    }
    checked = set()
    for r in router.routes:
        if r.path in mutating_paths:
            dep_calls = [d.call for d in r.dependant.dependencies]
            assert require_destructive_auth in dep_calls, f"{r.path} 缺少 require_destructive_auth"
            checked.add(r.path)
    assert checked == mutating_paths


def test_safe_extract_zip_prevents_path_traversal(tmp_path):
    zpath = tmp_path / "pkg.zip"
    out_dir = tmp_path / "extracted"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("../../sd-server.exe", b"MZ_FAKE_EXE")
        zf.writestr("nested/ggml-vulkan.dll", b"MZ_FAKE_DLL")
        zf.writestr("README.txt", b"ignored")

    names = sdr._safe_extract_zip(zpath, out_dir)
    assert set(names) == {"sd-server.exe", "ggml-vulkan.dll"}
    assert (out_dir / "sd-server.exe").read_bytes() == b"MZ_FAKE_EXE"
    assert (out_dir / "ggml-vulkan.dll").read_bytes() == b"MZ_FAKE_DLL"
    assert not (tmp_path / "sd-server.exe").exists()
    assert not (out_dir / "README.txt").exists()


@pytest.mark.asyncio
async def test_oom_tier1_enables_low_vram_and_retries():
    rt = sdr.SDServerRuntime()
    rt._active_model = "/tmp/Illustrious-XL-v0.1.safetensors"
    rt._active_model_name = "Illustrious-XL-v0.1.safetensors"
    rt._active_low_vram = False

    calls = []

    async def fake_post(prompt, **kwargs):
        calls.append((rt._active_low_vram, kwargs["width"], kwargs["height"]))
        if len(calls) == 1:
            raise RuntimeError("sd-server 生图失败（HTTP 500）：CUDA out of memory")
        return b"PNG_BYTES_OK"

    async def fake_start(model_path, *, vae_path="", llm_path="", low_vram=None):
        rt._active_low_vram = bool(low_vram)
        return {"success": True}

    with patch.object(rt, "is_running", return_value=True), \
         patch.object(rt, "_post_generate_once", side_effect=fake_post), \
         patch.object(rt, "start", side_effect=fake_start):
        img = await rt.generate_image("book cover", width=1024, height=1536)

    assert img == b"PNG_BYTES_OK"
    assert calls == [(False, 1024, 1536), (True, 1024, 1536)]
    assert "低显存" in rt._last_error


@pytest.mark.asyncio
async def test_oom_tier2_downscales_resolution():
    rt = sdr.SDServerRuntime()
    rt._active_model = "/tmp/Illustrious-XL-v0.1.safetensors"
    rt._active_model_name = "Illustrious-XL-v0.1.safetensors"
    rt._active_low_vram = True

    sizes = []

    async def fake_post(prompt, **kwargs):
        sizes.append((kwargs["width"], kwargs["height"]))
        if kwargs["width"] >= 1024:
            raise RuntimeError("VK_ERROR_OUT_OF_DEVICE_MEMORY")
        return b"PNG_768_OK"

    with patch.object(rt, "is_running", return_value=True), \
         patch.object(rt, "_post_generate_once", side_effect=fake_post):
        img = await rt.generate_image("book cover", width=1024, height=1536)

    assert img == b"PNG_768_OK"
    assert sizes == [(1024, 1536), (768, 1024)]
    assert "768×1024" in rt._last_error


@pytest.mark.asyncio
async def test_oom_tier3_switches_to_smaller_model():
    rt = sdr.SDServerRuntime()
    rt._active_model = "/tmp/Illustrious-XL-v0.1.safetensors"
    rt._active_model_name = "Illustrious-XL-v0.1.safetensors"
    rt._active_low_vram = True

    switched = []

    async def fake_post(prompt, **kwargs):
        if "Illustrious" in rt._active_model_name:
            raise RuntimeError("CUDA out of memory")
        return b"PNG_KLEIN_OK"

    async def fake_start(model_path, *, vae_path="", llm_path="", low_vram=None):
        switched.append(Path(model_path).name)
        rt._active_model = model_path
        rt._active_model_name = Path(model_path).name
        return {"success": True}

    with patch.object(rt, "is_running", return_value=True), \
         patch.object(rt, "_post_generate_once", side_effect=fake_post), \
         patch.object(rt, "_find_smaller_local_model", return_value=("/tmp/flux-2-klein-4b-Q4_K_M.gguf", "", "")), \
         patch.object(rt, "start", side_effect=fake_start):
        img = await rt.generate_image("book cover", width=1024, height=1536)

    assert img == b"PNG_KLEIN_OK"
    assert switched == ["flux-2-klein-4b-Q4_K_M.gguf"]
    assert "flux-2-klein-4b-Q4_K_M.gguf" in rt._last_error


def test_download_manager_rejects_unknown_model_and_variant():
    dm = sdr.SDDownloadManager()
    r1 = dm.start_model_download("nonexistent_model")
    assert r1["success"] is False
    r2 = dm.start_binary_download("nonexistent_variant")
    assert r2["success"] is False
