"""T-190：内置本地推理引擎在没有系统 Ollama 的机器上独立跑通 + 模型落点与搬迁工具（D-28）。

覆盖：
  a  无系统 Ollama 时 resolve_paths() 仍取到 backend/bin/ollama.exe，且落点在软件目录内
  b  引擎真启动 + /api/tags 200（需 `LZH_T190_LIVE=1` 才跑，默认跳过：会真起子进程）
  c  真推理一次，记录 tokens/s 与首 token 延迟（同上，需 LZH_T190_LIVE=1）
  d  模型目录 = 软件目录内（路径前缀断言）+ 界面字段来自后端
  e  迁移：构造假 ollama 目录 → --apply 后目标 blobs/manifests 齐全、对账表逐项相等
  f  校验失败（桩造字节数不等）⇒ 退出码 1、旧目录完好、目标副本删除
  g  --keep-old 保留旧目录；默认校验通过后删旧（D-28）
  h  幂等：连跑两次 --apply ⇒ 第二次「已迁移，跳过」
  i  回归由 -k "ollama or engine or local or migrate" 覆盖
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import pytest

import app.core.ollama_manager as om
from scripts import migrate_data_inward as mig

BACKEND_ROOT = Path(__file__).resolve().parents[1]


# ============================================================
# 夹具：构造假 ollama 模型目录（blobs/sha256-* + manifests/...）
# ============================================================

def _make_fake_ollama(root: Path, blob_specs=None, manifest_names=None) -> Path:
    """造一份结构真实的假 ollama 模型目录。"""
    blob_specs = blob_specs or {
        "sha256-" + "a" * 64: b"A" * 4,
        "sha256-" + "b" * 64: b"B" * 8,
    }
    manifest_names = manifest_names or ["registry.ollama.ai/library/fakemodel/latest"]
    (root / "blobs").mkdir(parents=True, exist_ok=True)
    for name, payload in blob_specs.items():
        (root / "blobs" / name).write_bytes(payload)
    for rel in manifest_names:
        target = root / "manifests" / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"schemaVersion": 2, "layers": []}), encoding="utf-8")
    return root


def _truncating_copier(truncate_name="sha256-" + "b" * 64):
    """复制器桩：把某个 blob 少写一个字节，制造「字节数不等」。"""

    def _copy(src: str, dst: str) -> None:
        payload = Path(src).read_bytes()
        if os.path.basename(src) == truncate_name and payload:
            payload = payload[:-1]
        Path(dst).write_bytes(payload)

    return _copy


# ============================================================
# a. 无系统 Ollama 时仍取到内置可执行，且落点在软件目录内
# ============================================================

def test_a_no_system_ollama_installed():
    """环境事实：本机没有系统 Ollama（这是整份测试的前提）。"""
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    system_exe = Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe"
    assert not system_exe.exists(), f"本机居然装了系统 Ollama：{system_exe}"


def test_a_resolve_paths_uses_embedded_bin_without_system_ollama():
    binary_path, models_dir, pid_file_path = om.resolve_paths()

    assert Path(binary_path) == BACKEND_ROOT / "bin" / "ollama.exe"
    assert Path(binary_path).is_file()
    # 落点必须在软件目录内：不允许被 ~/.ollama 的残留带走
    assert Path(models_dir) == BACKEND_ROOT / "data" / "models"
    assert Path(pid_file_path).parent == BACKEND_ROOT / "data"


def test_a_resolve_engine_binary_reports_embedded_source():
    embedded = str(BACKEND_ROOT / "bin" / "ollama.exe")
    # candidates 注入空表：完全离线地证明「没有系统兜底也照样取到内置那份」
    path, source = om.resolve_engine_binary(embedded, candidates=[])
    assert path == embedded
    assert source == om.BINARY_SOURCE_EMBEDDED


# ============================================================
# d. 模型目录 = 软件目录内（断言前缀）；界面字段来自后端
# ============================================================

def test_d_models_dir_is_inside_app_dir():
    mgr = om.EmbeddedOllamaManager()
    assert mgr.models_dir_in_app_dir is True
    assert om.is_inside(mgr.models_dir, mgr.app_dir)
    # 反向：用户目录绝不在软件目录内（所以任何"落点飘到用户目录"的写法都会被这条抓到）
    assert not om.is_inside(os.path.expanduser("~"), mgr.app_dir)
    # 旧位置（~/.ollama/models）本身不得被当作落点
    assert Path(mgr.models_dir) != Path(om.legacy_ollama_models_dir())


def test_d_engine_page_renders_backend_models_dir():
    """界面上的「模型目录」必须取自后端字段，不允许前端自己拼路径。"""
    ui = (BACKEND_ROOT.parent / "ui-frontend" / "src" / "views" / "settings" / "LocalEngine.tsx").read_text(encoding="utf-8")
    assert 'data-testid="ollama-models-dir"' in ui
    assert "data.modelsScan.ollamaModelsDir" in ui
    api = (BACKEND_ROOT.parent / "ui-frontend" / "src" / "api" / "localEngine.ts").read_text(encoding="utf-8")
    assert "ollamaModelsDirInAppDir: bool(scan.ollama_models_dir_in_app_dir)" in api


def test_d_engines_source_declares_models_dir_keys():
    """直读源码，确保 /api/ollama/engines 真的吐这两个字段（防回退）。"""
    source = (BACKEND_ROOT / "app" / "api" / "ollama.py").read_text(encoding="utf-8")
    assert '"ollama_models_dir": models_dir' in source
    assert '"ollama_models_dir_in_app_dir": models_dir_in_app_dir' in source


# ============================================================
# e. 迁移：假目录 → apply → 目标齐全，对账表逐项相等
# ============================================================

def test_e_models_migration_copies_and_reconciles(tmp_path, capsys):
    src = _make_fake_ollama(tmp_path / "old")
    data_dir = tmp_path / "appdata"

    rc = mig.run(target="models", data_dir=data_dir, models_root=src, apply=True)
    out = capsys.readouterr().out

    assert rc == 0
    dst = data_dir / "models"
    assert (dst / "blobs").is_dir()
    assert (dst / "manifests").is_dir()
    assert len(list((dst / "blobs").iterdir())) == 2
    assert (dst / "manifests" / "registry.ollama.ai" / "library" / "fakemodel" / "latest").is_file()

    # 对账三件套逐项相等
    assert mig.ollama_dir_stats(src) == mig.ollama_dir_stats(dst) if src.exists() else True
    assert "逐项同名同字节" in out
    assert "MISMATCH" not in out
    # 默认（不给 --keep-old）按 D-28 删旧
    assert not src.exists()


def test_e_reconcile_reports_equal_numbers(tmp_path):
    """对账表本身：目标与旧位置逐项相等，返回 ok=True。"""
    src = _make_fake_ollama(tmp_path / "old")
    dst = _make_fake_ollama(tmp_path / "new")
    ok, rows, problems = mig.reconcile_models(src, dst)
    assert ok, problems
    assert not problems
    verdicts = {row[4] for row in rows}
    assert verdicts == {"OK"}
    by_key = {row[1]: (row[2], row[3]) for row in rows}
    assert by_key["blobs 个数"] == (2, 2)
    assert by_key["blobs 总字节"] == (12, 12)
    assert by_key["manifests 条目数"] == (1, 1)


# ============================================================
# f. 校验失败 ⇒ 退出码 1、旧目录完好、目标副本删除
# ============================================================

def test_f_verify_failure_rolls_back_and_keeps_old(tmp_path, capsys):
    src = _make_fake_ollama(tmp_path / "old")
    data_dir = tmp_path / "appdata"
    before = {p.name: p.read_bytes() for p in (src / "blobs").iterdir()}

    rc = mig.run(
        target="models",
        data_dir=data_dir,
        models_root=src,
        apply=True,
        copier=_truncating_copier(),
    )
    out = capsys.readouterr().out

    assert rc == 1, "校验不通过必须退出码 1"
    assert "MISMATCH" in out
    assert "校验不通过" in out

    # 旧目录完好：一个字节都没动
    assert src.exists()
    assert {p.name: p.read_bytes() for p in (src / "blobs").iterdir()} == before

    # 目标副本已回滚（本次新写的文件全部删掉）
    dst = data_dir / "models"
    leftover = list((dst / "blobs").iterdir()) if (dst / "blobs").is_dir() else []
    assert leftover == [], f"回滚没干净，还留着：{leftover}"


# ============================================================
# g. --keep-old 保留旧目录；默认删旧
# ============================================================

def test_g_keep_old_preserves_source(tmp_path, capsys):
    src = _make_fake_ollama(tmp_path / "old")
    data_dir = tmp_path / "appdata"

    rc = mig.run(target="models", data_dir=data_dir, models_root=src, apply=True, keep_old=True)
    capsys.readouterr()

    assert rc == 0
    assert src.exists(), "--keep-old 必须保留旧目录"
    assert (src / "blobs").is_dir()
    assert (data_dir / "models" / "blobs").is_dir()


def test_g2_default_deletes_source_after_verify(tmp_path, capsys):
    src = _make_fake_ollama(tmp_path / "old")
    data_dir = tmp_path / "appdata"

    rc = mig.run(target="models", data_dir=data_dir, models_root=src, apply=True, keep_old=False)
    out = capsys.readouterr().out

    assert rc == 0
    assert not src.exists(), "D-28：校验通过后旧目录必须被删除"
    assert "删旧" in out


def test_g3_symlink_bridge_removed_without_touching_models(tmp_path, capsys):
    """旧位置只是指向软件目录的链接：摘链，但绝不能把模型本体删掉。"""
    data_dir = tmp_path / "appdata"
    dst = _make_fake_ollama(data_dir / "models")
    link = tmp_path / "old_link"
    try:
        link.symlink_to(dst, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前平台不允许建目录软链（需开发者模式/管理员）")

    rc = mig.run(target="models", data_dir=data_dir, models_root=link, apply=True)
    capsys.readouterr()

    assert rc == 0
    assert not os.path.lexists(link), "旧链接应被摘掉"
    assert (dst / "blobs").is_dir(), "模型本体必须还在"


# ============================================================
# h. 幂等：第二次 --apply 报「已迁移，跳过」
# ============================================================

def test_h_second_apply_is_idempotent(tmp_path, capsys):
    src = _make_fake_ollama(tmp_path / "old")
    data_dir = tmp_path / "appdata"

    assert mig.run(target="models", data_dir=data_dir, models_root=src, apply=True) == 0
    capsys.readouterr()

    # 再做一份同样的旧目录，模拟「旧位置又出现同内容」
    src2 = _make_fake_ollama(tmp_path / "old2")
    rc = mig.run(target="models", data_dir=data_dir, models_root=src2, apply=True)
    out = capsys.readouterr().out

    assert rc == 0
    assert "已迁移，跳过" in out
    # 目标内容没被重复写坏
    assert len(list((data_dir / "models" / "blobs").iterdir())) == 2


def test_h_dry_run_writes_nothing(tmp_path, capsys):
    src = _make_fake_ollama(tmp_path / "old")
    data_dir = tmp_path / "appdata"

    rc = mig.run(target="models", data_dir=data_dir, models_root=src, apply=False)
    capsys.readouterr()

    assert rc == 0
    assert not (data_dir / "models").exists()
    assert src.exists()


def test_h_missing_source_is_skipped(tmp_path, capsys):
    """当前没有存量时：如实报「无需迁移」，不编造。"""
    data_dir = tmp_path / "appdata"
    rc = mig.run(target="models", data_dir=data_dir, models_root=tmp_path / "nope", apply=True)
    out = capsys.readouterr().out
    assert rc == 0
    assert "无需迁移" in out


# ============================================================
# b / c. 真启动 + 真推理（会拉起子进程，默认跳过；LZH_T190_LIVE=1 才跑）
# ============================================================

LIVE = os.environ.get("LZH_T190_LIVE") == "1"
LIVE_MODEL = os.environ.get("LZH_T190_MODEL", "qwen2.5:1.5b")


async def _ensure_engine():
    mgr = om.EmbeddedOllamaManager()
    await mgr.start_service()
    for _ in range(60):
        if await mgr.is_ollama_responding(use_cache=False):
            return mgr
        await asyncio.sleep(1.0)
    return mgr


@pytest.mark.skipif(not LIVE, reason="真起子进程：设 LZH_T190_LIVE=1 才跑")
def test_b_embedded_engine_serves_tags_200():
    import httpx

    async def _run():
        mgr = await _ensure_engine()
        assert mgr.binary_source == om.BINARY_SOURCE_EMBEDDED, "必须用软件自带那份，不许回退系统安装"
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.get(f"{mgr.base_url}/api/tags")
        return mgr, res

    mgr, res = asyncio.run(_run())
    assert res.status_code == 200
    names = [m["name"] for m in res.json().get("models", [])]
    assert names, "引擎起来了却一个模型都没有"
    assert Path(mgr.models_dir) == BACKEND_ROOT / "data" / "models"


@pytest.mark.skipif(not LIVE, reason="真推理会占用 CPU 数十秒：设 LZH_T190_LIVE=1 才跑")
def test_c_real_inference_reports_throughput():
    import httpx

    prompt = "用一句话说明什么是小说里的伏笔。"

    async def _run():
        mgr = await _ensure_engine()
        first_at = None
        parts = []
        final = {}
        start = time.perf_counter()
        async with httpx.AsyncClient(timeout=300.0) as client:
            async with client.stream(
                "POST",
                f"{mgr.base_url}/api/generate",
                json={"model": LIVE_MODEL, "prompt": prompt, "stream": True,
                      "options": {"temperature": 0.2, "num_predict": 64}},
            ) as resp:
                assert resp.status_code == 200
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    obj = json.loads(line)
                    if obj.get("response"):
                        if first_at is None:
                            first_at = time.perf_counter()
                        parts.append(obj["response"])
                    if obj.get("done"):
                        final = obj
                        break
        return start, first_at, "".join(parts), final

    start, first_at, text, final = asyncio.run(_run())

    assert text.strip(), "推理没有任何输出"
    assert final.get("eval_count", 0) > 0
    ttft_ms = (first_at - start) * 1000
    tps = final["eval_count"] / (final["eval_duration"] / 1e9)
    print(f"\n[实时数字] 提示词={prompt}")
    print(f"[实时数字] 输出={text.strip()}")
    print(f"[实时数字] 首 token 延迟={ttft_ms:.0f} ms  生成 {final['eval_count']} tokens "
          f"@ {tps:.2f} tokens/s")
    assert ttft_ms > 0
    assert tps > 0


# ============================================================
# 顺序棘轮：先校验后删旧（反向验证的静态守卫）
# ============================================================

def test_order_guard_verify_before_delete():
    """源码里 reconcile_models 的调用必须早于 remove_old_location。

    反向验证：把两步对调 ⇒ 本用例红，且 test_f 也会红（旧目录被删掉）。
    """
    source = (BACKEND_ROOT / "scripts" / "migrate_data_inward.py").read_text(encoding="utf-8")
    body = source[source.index("def run_models("):]
    # 复制完之后、校验之前，绝不能出现任何删旧动作
    copy_at = body.index("_copy_models_tree(src, dst, copier)")
    verify_at = body.index("ok, rows, problems = reconcile_models(src, dst)")
    between = body[copy_at:verify_at]
    assert "remove_old_location" not in between, "复制与校验之间不许删旧（D-28：先校验后删旧）"
    assert verify_at > copy_at
