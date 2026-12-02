"""两阶段渐进式 Ollama GPU 运行库补齐器（Vulkan → CUDA）离线单元测试。"""

import io
import os
import zipfile

from app.core import ollama_manager as om
from app.services import ollama_gpu_runtime as gr


def test_select_cuda_tier_by_gpu_and_driver():
    # GTX 1060 (SM 6.1, driver 582.53) -> cuda_v12（CUDA 13 不支持 SM < 7.5）
    assert gr.select_cuda_tier("nvidia", "582.53", "6.1") == "cuda_v12"
    # RTX 4090 (SM 8.9, driver 582.53) -> cuda_v13（更小更快）
    assert gr.select_cuda_tier("nvidia", "582.53", "8.9") == "cuda_v13"
    # RTX 3060 (SM 8.6, driver 560.70) -> cuda_v12（驱动低于 580.65）
    assert gr.select_cuda_tier("nvidia", "560.70", "8.6") == "cuda_v12"
    # AMD / Intel -> None（只用 Vulkan）
    assert gr.select_cuda_tier("amd", "24.10", "") is None
    assert gr.select_cuda_tier("intel", "31.0", "") is None


def test_parse_zip_central_directory_and_tier_filter():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("lib/ollama/ggml-base.dll", b"base" * 100)
        zf.writestr("lib/ollama/vulkan/ggml-vulkan.dll", b"vk" * 200)
        zf.writestr("lib/ollama/cuda_v12/ggml-cuda.dll", b"cu12" * 300)
        zf.writestr("lib/ollama/cuda_v13/ggml-cuda.dll", b"cu13" * 250)
        zf.writestr("ollama.exe", b"exe" * 50)
    raw = buf.getvalue()
    eocd = raw.rfind(b"PK\x05\x06")
    assert eocd >= 0
    import struct
    cd_size, cd_offset = struct.unpack_from("<II", raw, eocd + 12)
    entries = gr.parse_zip_central_directory(raw[cd_offset : cd_offset + cd_size])
    names = {e.name for e in entries}
    assert "lib/ollama/vulkan/ggml-vulkan.dll" in names

    vk_names = {e.name for e in gr._filter_entries_for_tier(entries, "vulkan")}
    assert vk_names == {"lib/ollama/ggml-base.dll", "lib/ollama/vulkan/ggml-vulkan.dll"}

    cu12_names = {e.name for e in gr._filter_entries_for_tier(entries, "cuda_v12")}
    assert cu12_names == {"lib/ollama/ggml-base.dll", "lib/ollama/cuda_v12/ggml-cuda.dll"}


def test_probe_engine_libraries_detects_ollama_vulkan_subdir(tmp_path):
    fake_exe = tmp_path / "ollama.exe"
    fake_exe.write_bytes(b"MZ")
    vk_dir = tmp_path / "lib" / "ollama" / "vulkan"
    vk_dir.mkdir(parents=True)
    (vk_dir / "ggml-vulkan.dll").write_bytes(b"DLL")

    info = om.probe_engine_libraries("ollama", str(fake_exe))
    assert info["libraries"][om.ACCEL_LIB_VULKAN] is True
    assert info["libraries"][om.ACCEL_LIB_CUDA] is False
    assert info["cuda_major"] is None
    assert om._ollama_binary_has_gpu_libs(str(fake_exe)) is True


def test_resolve_engine_binary_prefers_gpu_system_ollama_over_cpu_embedded(tmp_path):
    emb = tmp_path / "emb" / "ollama.exe"
    emb.parent.mkdir(parents=True)
    emb.write_bytes(b"MZ")

    sys_bin = tmp_path / "sys" / "ollama.exe"
    cu_dir = tmp_path / "sys" / "lib" / "ollama" / "cuda_v12"
    cu_dir.mkdir(parents=True)
    sys_bin.write_bytes(b"MZ")
    (cu_dir / "ggml-cuda.dll").write_bytes(b"DLL")

    resolved, source = om.resolve_engine_binary(str(emb), candidates=[str(sys_bin)])
    assert resolved == str(sys_bin)
    assert source == om.BINARY_SOURCE_SYSTEM


def test_runtime_manifest_roundtrip(tmp_path):
    data_dir = str(tmp_path)
    assert gr.read_runtime_manifest(data_dir) is None
    gr.write_runtime_manifest(data_dir, "0.30.11", ["vulkan", "cuda_v12"])
    m = gr.read_runtime_manifest(data_dir)
    assert m is not None
    assert m["ollama_version"] == "0.30.11"
    assert set(m["installed_tiers"]) == {"vulkan", "cuda_v12"}
    assert os.path.isdir(gr.runtime_root_dir(data_dir))
