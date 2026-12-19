"""本地流式语音识别引擎（sherpa-onnx）。

为什么必须本地：Electron 里的 Web Speech API 不可用（Chromium 不带 Google 语音密钥），
云端 ASR 既要联网又要计费，都不是「内置 + 免费」。sherpa-onnx 是 Apache-2.0 的离线
流式引擎，模型随安装包下发，说到一半就能出字，不联网、不花钱。

模型纪律：
- 模型四件套（encoder/decoder/joiner/tokens）缺任一即 `is_available()=False`，
  且 `status_detail()` 明示缺哪件——前端按钮常驻，点按说明缺什么并一键补齐
  （补齐走 optional_engines 的 asr 引擎，只下载缺的文件）。
  历史教训（2026-12-19）：本机只有 decoder int8 版、引擎只认 fp32 名，
  打包 spec 也只带 fp32 名静默漏包，available 恒 false、按钮整块消失。
  故 decoder 候选 fp32 优先、int8 兜底（官方不推荐 int8 decoder，兜底时
  status 明示 decoder_int8_fallback，补齐下载带来 fp32 后自动优先用 fp32）。
- 引擎是进程级单例且**首次调用才加载**（加载 1~3 秒），不拖慢后端启动。
- 运行时不静默降级：模型缺失给明确错误，不假装识别成功。
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 中文 + 英文流式模型（int8 量化版，安装包内约 100~150MB）
MODEL_DIR_NAME = "sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20"

# 模型文件优先级：int8 优先（体积小、速度快），退而用 fp32
_ENCODER_CANDIDATES = (
    "encoder-epoch-99-avg-1.int8.onnx",
    "encoder-epoch-99-avg-1.onnx",
)
# decoder 官方推荐 fp32（int8 掉精度）；int8 仅兜底，避免只有 int8 时整功能消失
_DECODER_CANDIDATES = (
    "decoder-epoch-99-avg-1.onnx",
    "decoder-epoch-99-avg-1.int8.onnx",
)
_JOINER_CANDIDATES = (
    "joiner-epoch-99-avg-1.int8.onnx",
    "joiner-epoch-99-avg-1.onnx",
)
_TOKENS_NAME = "tokens.txt"

# 采集参数：前端固定按 16kHz 单声道 float32 推流，后端不做重采样
SAMPLE_RATE = 16000
FEATURE_DIM = 80

_lock = threading.Lock()
_recognizer: Any = None
_load_error: str = ""
# 预热状态（2026-12-20 语音打开慢修复）：模型首次加载 1~3 秒原先全压在
# 用户点击后的串行链上（开麦→连 WS→加载→ready）。改为 status 探测时
# 后台预热常驻，点击时通常已加载完。预热失败不钉死 _load_error，
# 点击路径仍可重试；但同一进程内不反复预热失败的模型。
_warming = False
_prewarm_failed = False
_load_ms: Optional[float] = None


def model_dir_candidates() -> List[Path]:
    """模型目录候选（按优先级）：

      1. `LIZUI_ASR_DIR` —— 显式覆盖，测试与自定义部署用；
      2. `DATA_DIR/engines/asr/<模型>` —— 一键补齐下载落点（随更新保留）；
      3. `sys._MEIPASS/asr/<模型>` —— 打包后随 `_internal` 下发的只读资源；
      4. `backend/data/asr/<模型>` —— 源码/开发模式（本文件在 app/services 下）；
      5. `DATA_DIR/asr/<模型>` —— 兜底：用户把模型放进数据目录也能用。
    """
    candidates: List[Path] = []

    override = os.getenv("LIZUI_ASR_DIR")
    if override:
        candidates.append(Path(override) / MODEL_DIR_NAME)

    from app.core.paths import DATA_DIR

    candidates.append(Path(DATA_DIR) / "engines" / "asr" / MODEL_DIR_NAME)
    # optional_engines 的落点口径（backend/data/engines）；与 DATA_DIR 不一致时也认
    candidates.append(
        Path(__file__).resolve().parents[2] / "data" / "engines" / "asr" / MODEL_DIR_NAME
    )

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "asr" / MODEL_DIR_NAME)

    candidates.append(Path(__file__).resolve().parents[2] / "data" / "asr" / MODEL_DIR_NAME)
    candidates.append(Path(DATA_DIR) / "asr" / MODEL_DIR_NAME)
    return candidates


def _missing_in(base: Path) -> List[str]:
    """该目录缺的四件套（人话文件名）；目录不存在视为全缺。"""
    if not base.is_dir():
        return [
            _ENCODER_CANDIDATES[0],
            _DECODER_CANDIDATES[0],
            _JOINER_CANDIDATES[0],
            _TOKENS_NAME,
        ]
    missing: List[str] = []
    if _first_existing(base, _ENCODER_CANDIDATES) is None:
        missing.append(_ENCODER_CANDIDATES[0])
    if _first_existing(base, _DECODER_CANDIDATES) is None:
        missing.append(_DECODER_CANDIDATES[0])
    if _first_existing(base, _JOINER_CANDIDATES) is None:
        missing.append(_JOINER_CANDIDATES[0])
    if not (base / _TOKENS_NAME).is_file():
        missing.append(_TOKENS_NAME)
    return missing


def model_dir() -> Path:
    """选第一个四件套齐全的候选目录；都不齐时选缺得最少的已存在目录。

    残缺的随包目录（如 1.0.70 漏了 decoder）绝不能遮蔽一键补齐下载的完整副本。
    """
    candidates = model_dir_candidates()
    for candidate in candidates:
        if candidate.is_dir() and not _missing_in(candidate):
            return candidate
    existing = [c for c in candidates if c.is_dir()]
    if existing:
        return min(existing, key=lambda c: len(_missing_in(c)))
    return candidates[0]


def _first_existing(base: Path, names: tuple[str, ...]) -> Optional[Path]:
    for name in names:
        candidate = base / name
        if candidate.is_file():
            return candidate
    return None


def resolve_model_files() -> Dict[str, Path]:
    """返回模型四件套的实际路径；缺文件时抛 FileNotFoundError（带缺哪件）。"""
    base = model_dir()
    if not base.is_dir():
        raise FileNotFoundError(f"语音模型目录不存在：{base}")

    encoder = _first_existing(base, _ENCODER_CANDIDATES)
    decoder = _first_existing(base, _DECODER_CANDIDATES)
    joiner = _first_existing(base, _JOINER_CANDIDATES)
    tokens = base / _TOKENS_NAME

    missing: List[str] = []
    if encoder is None:
        missing.append("/".join(_ENCODER_CANDIDATES))
    if decoder is None:
        missing.append("/".join(_DECODER_CANDIDATES))
    if joiner is None:
        missing.append("/".join(_JOINER_CANDIDATES))
    if not tokens.is_file():
        missing.append(_TOKENS_NAME)
    if missing:
        raise FileNotFoundError(f"语音模型缺少文件：{', '.join(missing)}（目录 {base}）")

    return {"encoder": encoder, "decoder": decoder, "joiner": joiner, "tokens": tokens}


def _dependency_ok() -> bool:
    try:
        import sherpa_onnx  # noqa: F401
    except Exception:  # noqa: BLE001 - 依赖缺失属于「能力不可用」，不是错误
        return False
    return True


def is_available() -> bool:
    """语音输入是否可用：sherpa-onnx 装好了 + 模型四件套齐。只读，不加载模型。"""
    if not _dependency_ok():
        return False
    try:
        resolve_model_files()
    except FileNotFoundError:
        return False
    return True


def status_detail() -> Dict[str, Any]:
    """能力详情：前端按钮常驻，靠它明示缺什么、能不能一键补齐。

    reason: ok | dependency_missing（补齐下载救不了，需更新软件）| model_missing。
    missing: 缺的模型文件名（补齐时只下载这些；本机已有的文件复用不重下）。
    decoder_int8_fallback: 当前只能用 int8 decoder 兜底（精度略差，补齐可换 fp32）。
    """
    base = model_dir()
    missing = _missing_in(base)
    dep_ok = _dependency_ok()
    decoder = _first_existing(base, _DECODER_CANDIDATES) if base.is_dir() else None
    available = dep_ok and not missing
    return {
        "available": available,
        "engine_loaded": _recognizer is not None,
        "engine_warming": _warming,
        "reason": "ok" if available else ("dependency_missing" if not dep_ok else "model_missing"),
        "missing": missing,
        "model_dir": str(base),
        "decoder_int8_fallback": bool(decoder and decoder.name.endswith(".int8.onnx")),
        # int8 decoder 兜底可用但实测 CER 27.5%（fp32 3.9%）：也算可补齐，
        # 一键补齐只下 fp32 decoder 约 13MB，补完自动优先用 fp32。
        "can_repair": dep_ok and bool(
            missing or (decoder and decoder.name.endswith(".int8.onnx"))
        ),
        "repair_engine_id": "asr",
    }


def reset_recognizer() -> None:
    """模型补齐/更换后清掉单例与失败缓存，下次调用按新文件重新加载（热可用）。"""
    global _recognizer, _load_error, _prewarm_failed, _load_ms
    with _lock:
        _recognizer = None
        _load_error = ""
        _prewarm_failed = False
        _load_ms = None


def prewarm_async() -> bool:
    """后台预热加载 recognizer（不阻塞调用方）。返回是否新启动了预热线程。

    触发点：/asr/status 探测（面板挂载即探，用户点击前通常已加载完）、
    模型补齐后。已加载/正在预热/预热曾失败/能力缺失时不重复启动。
    """
    global _warming
    if _recognizer is not None or _warming or _prewarm_failed or _load_error:
        return False
    if not is_available():
        return False
    with _lock:
        if _recognizer is not None or _warming or _prewarm_failed or _load_error:
            return False
        _warming = True

    def _run() -> None:
        global _warming, _prewarm_failed, _load_error
        try:
            get_recognizer()
        except Exception:  # noqa: BLE001 - 预热失败不钉死，点击时再试并报人话
            with _lock:
                _prewarm_failed = True
                _load_error = ""
            logger.warning("[ASR] 引擎预热失败，点击语音时将重试加载")
        finally:
            with _lock:
                _warming = False

    threading.Thread(target=_run, name="asr-prewarm", daemon=True).start()
    return True


def get_recognizer() -> Any:
    """进程级单例；首次调用加载模型（约 1~3 秒）。失败后不再重复重试爆日志。"""
    global _recognizer, _load_error, _load_ms
    if _recognizer is not None:
        return _recognizer
    with _lock:
        if _recognizer is not None:
            return _recognizer
        if _load_error:
            raise RuntimeError(_load_error)
        try:
            import sherpa_onnx

            files = resolve_model_files()
            started = time.perf_counter()
            _recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
                encoder=str(files["encoder"]),
                decoder=str(files["decoder"]),
                joiner=str(files["joiner"]),
                tokens=str(files["tokens"]),
                num_threads=2,
                sample_rate=SAMPLE_RATE,
                feature_dim=FEATURE_DIM,
                decoding_method="greedy_search",
            )
            _load_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "[ASR] 流式识别引擎已加载：%s（%.0f ms）", files["encoder"].name, _load_ms
            )
            return _recognizer
        except Exception as exc:  # noqa: BLE001 - 加载失败要能被上层转成人话
            _load_error = f"语音引擎加载失败：{exc}"
            logger.error("[ASR] %s", _load_error, exc_info=True)
            raise RuntimeError(_load_error) from exc


def create_stream() -> Any:
    return get_recognizer().create_stream()


def accept_and_decode(stream: Any, samples: List[float]) -> str:
    """喂一段 PCM 并解码出当前（可能还在变的）文字。空结果返回空串。"""
    recognizer = get_recognizer()
    stream.accept_waveform(SAMPLE_RATE, samples)
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    return (recognizer.get_result(stream) or "").strip()


def flush(stream: Any, tail_padding_sec: float = 0.5) -> str:
    """收尾：补一段静音把缓冲里剩下的音推完，再取最终文本。"""
    recognizer = get_recognizer()
    padding = [0.0] * int(SAMPLE_RATE * tail_padding_sec)
    stream.accept_waveform(SAMPLE_RATE, padding)
    stream.input_finished()
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    return (recognizer.get_result(stream) or "").strip()
