"""T-245 · 风格预设真样张的一致性测试。

断言**磁盘上的真实产物**与 /cover/style-presets 返回的 thumbnail 一致：
  · 有样张 => thumbnail 非空且文件真实存在、>10KB、Pillow 可解码、3:4 ±5%、文件名=预设 id；
  · 没有样张 => thumbnail 必须为空串（绝不给死链）；
  · 生成脚本默认幂等（已存在的图不会被重写），--force 才会重生。

样张本身由 scripts/gen_style_presets.py 真实调用本机生图接口产出，这些测试不联网、不生成图片。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from app.api import cover as cover_mod
from app.api.cover import STYLE_PRESETS, STYLE_PRESET_PREVIEW_DIR, style_preset_thumbnail

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = BACKEND_DIR / "scripts"
REPO_ROOT = BACKEND_DIR.parent
PUBLIC_DIR = REPO_ROOT / "ui-frontend" / "public" / "style-presets"

MIN_BYTES = 10 * 1024
MAX_BYTES = 500 * 1024          # 单张上限（脚本压缩后必须落在这个线以内）
RATIO_TOLERANCE = 0.05          # 3:4 = 0.75，允许 ±5%


def _sample_files() -> list[Path]:
    """目录里所有样张文件：.png 且不是备份。"""
    if not PUBLIC_DIR.is_dir():
        return []
    return sorted(
        p for p in PUBLIC_DIR.iterdir()
        if p.is_file() and p.suffix.lower() == ".png" and not p.name.endswith(".bak")
    )


def _pixel_size(path: Path) -> tuple[int, int]:
    from PIL import Image

    with Image.open(path) as img:
        return img.width, img.height


# ---------- a. thumbnail 非空 => 文件真实存在且 >10KB ----------

def test_non_empty_thumbnail_points_at_real_file_over_10kb():
    for preset_id in STYLE_PRESETS:
        thumb = style_preset_thumbnail(preset_id)
        if not thumb:
            continue
        assert thumb == "/style-presets/" + preset_id + ".png", preset_id
        path = STYLE_PRESET_PREVIEW_DIR / (preset_id + ".png")
        assert path.is_file(), preset_id + ": thumbnail 指向的文件不存在（死链）"
        assert path.stat().st_size > MIN_BYTES, preset_id + ": 文件过小"


# ---------- b. 文件不存在 / 文件过小 => thumbnail 为空（不给死链） ----------

def test_missing_file_yields_empty_thumbnail(monkeypatch, tmp_path):
    monkeypatch.setattr(cover_mod, "STYLE_PRESET_PREVIEW_DIR", tmp_path)
    assert style_preset_thumbnail("cinematic_realism") == ""


def test_tiny_file_yields_empty_thumbnail(monkeypatch, tmp_path):
    monkeypatch.setattr(cover_mod, "STYLE_PRESET_PREVIEW_DIR", tmp_path)
    (tmp_path / "cinematic_realism.png").write_bytes(b"x" * (MIN_BYTES - 1))
    assert style_preset_thumbnail("cinematic_realism") == ""


def test_big_enough_file_yields_url(monkeypatch, tmp_path):
    monkeypatch.setattr(cover_mod, "STYLE_PRESET_PREVIEW_DIR", tmp_path)
    (tmp_path / "cinematic_realism.png").write_bytes(b"x" * (MIN_BYTES + 1))
    assert style_preset_thumbnail("cinematic_realism") == "/style-presets/cinematic_realism.png"


@pytest.mark.parametrize("bad_id", ["", "../cover", "a/b", "..", "x" + chr(92) + "y"])
def test_traversal_and_empty_ids_are_refused(bad_id):
    assert style_preset_thumbnail(bad_id) == ""


# ---------- c. 真图可解码、比例 3:4 ±5%、体积 <=500KB ----------

def test_samples_decode_and_match_three_by_four_ratio():
    files = _sample_files()
    if not files:
        pytest.skip("尚无已生成的样张（运行 scripts/gen_style_presets.py 后此测试才有输入）")
    for path in files:
        width, height = _pixel_size(path)
        ratio = width / height
        assert abs(ratio - 0.75) <= 0.75 * RATIO_TOLERANCE, (
            path.name + ": " + str(width) + "x" + str(height) + " 偏离 3:4 超过 5%"
        )
        assert path.stat().st_size <= MAX_BYTES, path.name + ": 超过 500KB 上限"


# ---------- d. 文件名与预设 id 一一对应（无多余 / 缺失） ----------

def test_sample_filenames_correspond_to_preset_ids():
    files = _sample_files()
    assert len({p.stem for p in files}) == len(files), "存在同名样张"
    stray = [p.name for p in files if p.stem not in STYLE_PRESETS]
    assert not stray, "这些样张没有对应的预设 id: " + str(stray)


def test_thumbnail_and_files_are_consistent_both_ways():
    """有图就有 thumbnail；没有图就必须没有 thumbnail。反方向（id 无图）允许，
    代表那张还没生成成功——如实留空，而不是给死链。"""
    for preset_id in STYLE_PRESETS:
        path = STYLE_PRESET_PREVIEW_DIR / (preset_id + ".png")
        thumb = style_preset_thumbnail(preset_id)
        if path.is_file() and path.stat().st_size > MIN_BYTES:
            assert thumb, preset_id + ": 图存在却没有 thumbnail"
        elif not path.is_file():
            assert thumb == "", preset_id + ": 没有图却给了 thumbnail（死链）"


# ---------- e. 脚本幂等：默认跳过已有图，--force 才重生 ----------

class _FakeResp:
    status_code = 200
    text = "{}"

    def raise_for_status(self) -> None:
        return None

    def json(self):
        return dict(data={})


class _FakeClient:
    """只用于 preflight 的 GET /api/cover/style-presets，不碰网络。"""

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, *args, **kwargs):
        return _FakeResp()


def _import_script():
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    import gen_style_presets as mod

    return mod


@pytest.fixture()
def gen_script(monkeypatch, tmp_path):
    mod = _import_script()
    monkeypatch.setattr(mod, "PUBLIC_DIR", tmp_path)
    monkeypatch.setattr(mod.httpx, "Client", _FakeClient)
    sample = tmp_path / "cinematic_realism.png"
    sample.write_bytes(b"PNG" + b"0" * (MIN_BYTES + 1))
    return mod, tmp_path, sample


def _run_main(mod, monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["gen_style_presets.py"] + list(argv))
    return mod.main()


def test_default_run_skips_existing_sample(gen_script, monkeypatch):
    mod, _tmp, sample = gen_script
    before = os.stat(sample).st_mtime_ns
    calls: list[str] = []

    def _boom(*args, **kwargs):
        calls.append("called")
        raise AssertionError("默认模式不应重新生成已存在的样张")

    monkeypatch.setattr(mod, "generate_one", _boom)
    rc = _run_main(mod, monkeypatch, ["--only", "cinematic_realism"])
    assert rc == 0
    assert calls == []
    assert os.stat(sample).st_mtime_ns == before, "默认模式改动了已有文件（不幂等）"


def test_force_regenerates_existing_sample(gen_script, monkeypatch):
    mod, _tmp, _sample = gen_script
    calls: list[str] = []

    def _fake_generate(client, base_url, preset_id, preset, *args, **kwargs):
        calls.append(preset_id)
        return dict(
            id=preset_id, label=preset.get("label", ""), file="x/" + preset_id + ".png",
            model_id="fake", model_name="fake", ok=True, bytes=MIN_BYTES + 1,
            elapsed_s=0.1, error="", http_status=200, response_message="",
            served_image_url="", size="512x680", compress="未压缩",
        )

    monkeypatch.setattr(mod, "generate_one", _fake_generate)
    rc = _run_main(mod, monkeypatch, ["--only", "cinematic_realism", "--force"])
    assert rc == 0
    assert calls == ["cinematic_realism"], "--force 必须重新生成"


def test_unknown_only_id_is_rejected(gen_script, monkeypatch):
    mod, _tmp, _sample = gen_script
    with pytest.raises(SystemExit):
        _run_main(mod, monkeypatch, ["--only", "not_a_preset"])


# ---------- 提示词构造：主体统一、禁文字、负向约束齐全 ----------

def test_prompt_carries_unified_subject_preset_style_and_no_text():
    mod = _import_script()
    for preset_id, preset in STYLE_PRESETS.items():
        prompt = mod.build_prompt(preset)
        assert mod.NEUTRAL_SUBJECT in prompt, preset_id
        assert "no text" in prompt and "no letters" in prompt and "no watermark" in prompt, preset_id
        # 风格完全来自预设自己的 prompt 段
        assert preset["prompt"].strip() in prompt, preset_id
        negative = mod.build_negative(preset)
        assert preset["negative"].strip() in negative, preset_id
        assert "watermark" in negative and "logo" in negative, preset_id


def test_v2_payload_puts_style_in_preset_and_subject_in_concept():
    """风格必须完全由 style_preset 承担（style_strength=1.0 => 后端注入完整预设提示词），
    主体/构图由概念字段承担，两者不混在同一个字符串里。"""
    mod = _import_script()
    for preset_id, preset in STYLE_PRESETS.items():
        payload = mod.build_v2_payload(preset_id, preset, 512, 680, "mid")
        assert payload["style_preset"] == preset_id, preset_id
        assert payload["style_strength"] == 1.0, preset_id
        assert payload["model_id"] == "mid", preset_id
        assert payload["width"] == 512 and payload["height"] == 680, preset_id
        concept = payload["concept"]
        assert mod.NEUTRAL_SUBJECT in concept["visual_story"], preset_id
        assert "no text" in concept["visual_story"], preset_id
        assert "strictly avoid:" in concept["visual_story"], preset_id
        # 不传书名/作者：后端 _compose_cover_text 见到空标题原样返回，图上不会被叠字
        assert "title" not in payload and "author" not in payload, preset_id


# ---------- 凭据判定：第三方兜底图（pollinations）绝不当成功 ----------

def _png_bytes() -> bytes:
    from io import BytesIO

    from PIL import Image

    out = BytesIO()
    Image.new("RGB", (16, 16), (120, 120, 120)).save(out, format="PNG")
    return out.getvalue()


def _jpeg_bytes() -> bytes:
    from io import BytesIO

    from PIL import Image

    out = BytesIO()
    Image.new("RGB", (16, 16), (120, 120, 120)).save(out, format="JPEG")
    return out.getvalue()


def test_provenance_accepts_png_from_local_model():
    mod = _import_script()
    assert mod.check_provenance(_png_bytes()) == ""


def test_provenance_rejects_jpeg_fallback_image():
    mod = _import_script()
    reason = mod.check_provenance(_jpeg_bytes())
    assert reason.startswith("拒收"), reason
    assert "JPEG" in reason


def test_provenance_rejects_non_image():
    mod = _import_script()
    assert mod.check_provenance(b"not an image at all") != ""


def test_kept_samples_are_png_not_fallback_jpeg():
    """磁盘上的样张必须是真 PNG——JPEG 就是 pollinations 兜底图（带水印），不该存在。"""
    from PIL import Image

    for path in _sample_files():
        with Image.open(path) as im:
            assert im.format == "PNG", path.name + " 不是 PNG，疑似第三方兜底图"


# ---------- f. 后端可导入 ----------

def test_backend_app_imports():
    import app.main  # noqa: F401

    print("IMPORT_OK")
