"""本地流式语音识别引擎（sherpa-onnx）。

为什么必须本地：Electron 里的 Web Speech API 不可用（Chromium 不带 Google 语音密钥），
云端 ASR 既要联网又要计费，都不是「内置 + 免费」。sherpa-onnx 是 Apache-2.0 的离线
流式引擎，模型随安装包下发，说到一半就能出字，不联网、不花钱。

模型纪律：
- 只认 `DATA_DIR/asr/<模型目录名>/` 下的 onnx 模型与 tokens.txt，缺任一文件即
  `is_available()=False` —— 调用方据此决定是否展示语音入口（能用的才展示）。
- 引擎是进程级单例且**首次调用才加载**（加载 1~3 秒），不拖慢后端启动。
- 运行时不静默降级：模型缺失给明确错误，不假装识别成功。
"""
from __future__ import annotations

import logging
import os
import sys
import threading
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
_DECODER_CANDIDATES = ("decoder-epoch-99-avg-1.onnx",)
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


def model_dir() -> Path:
    """模型目录：只读资源，安装版随包下发，不写进用户 data 目录。

    查找顺序（第一处存在即用）：
      1. `LIZUI_ASR_DIR` —— 显式覆盖，测试与自定义部署用；
      2. `sys._MEIPASS/asr/<模型>` —— 打包后随 `_internal` 下发的只读资源；
      3. `backend/data/asr/<模型>` —— 源码/开发模式（本文件在 app/services 下）；
      4. `DATA_DIR/asr/<模型>` —— 兜底：用户把模型放进数据目录也能用。
    前两处找不到时仍返回第 3 处路径（不存在就由 resolve_model_files 明确报错）。
    """
    candidates: List[Path] = []

    override = os.getenv("LIZUI_ASR_DIR")
    if override:
        candidates.append(Path(override) / MODEL_DIR_NAME)

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "asr" / MODEL_DIR_NAME)

    candidates.append(Path(__file__).resolve().parents[2] / "data" / "asr" / MODEL_DIR_NAME)

    from app.core.paths import DATA_DIR

    candidates.append(Path(DATA_DIR) / "asr" / MODEL_DIR_NAME)

    for candidate in candidates:
        if candidate.is_dir():
            return candidate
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


def is_available() -> bool:
    """语音输入是否可用：sherpa-onnx 装好了 + 模型四件套齐。只读，不加载模型。"""
    try:
        import sherpa_onnx  # noqa: F401
    except Exception:  # noqa: BLE001 - 依赖缺失属于「能力不可用」，不是错误
        return False
    try:
        resolve_model_files()
    except FileNotFoundError:
        return False
    return True


def get_recognizer() -> Any:
    """进程级单例；首次调用加载模型（约 1~3 秒）。失败后不再重复重试爆日志。"""
    global _recognizer, _load_error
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
            logger.info("[ASR] 流式识别引擎已加载：%s", files["encoder"].name)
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
