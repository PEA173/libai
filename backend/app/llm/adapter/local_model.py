# backend/app/llm/adapter/local_model.py
"""LocalLlamaAdapter - 本地 Llama 模型适配器"""
import asyncio
import logging
import queue
import threading
from pathlib import Path
from typing import Optional, AsyncIterator

logger = logging.getLogger(__name__)


class LocalLlamaAdapter:
    """
    本地 Llama 模型 Adapter (通过 llama-cpp-python)

    支持加载本地 GGUF 格式模型进行推理。
    llama-cpp-python 是同步的，通过 run_in_executor 转为异步。
    """

    def __init__(self, model_path: str, n_ctx: int = 4096):
        """
        初始化 LocalLlamaAdapter

        Args:
            model_path: 本地模型文件路径 (GGUF 格式)
            n_ctx: 上下文窗口大小 (默认 4096)
        """
        self._model_path = model_path
        self._n_ctx = n_ctx
        self._model_name = f"local-{Path(model_path).stem}"

        # I-1 Fix: 模型在初始化时加载一次，后续所有调用复用 self._model
        try:
            from llama_cpp import Llama
        except ImportError:
            raise ImportError(
                "llama-cpp-python package is required for LocalLlamaAdapter. "
                "Install it with: pip install llama-cpp-python"
            )

        self._model = Llama(model_path=model_path, n_ctx=n_ctx)
        logger.info("LocalLlamaAdapter 初始化完成: model=%s, n_ctx=%d", model_path, n_ctx)

    @property
    def model_name(self) -> str:
        """返回当前使用的模型名称"""
        return self._model_name

    @property
    def max_tokens(self) -> int:
        """返回模型支持的最大 token 数（即上下文窗口大小）"""
        return self._n_ctx

    async def generate(
        self,
        prompt: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        response_format: Optional[dict] = None,
    ) -> str:
        """
        同步生成

        Args:
            prompt: 输入提示词
            temperature: 采样温度
            max_tokens: 最大生成 token 数
            response_format: 响应格式 (本地模型可能不支持)

        Returns:
            生成的文本
        """
        loop = asyncio.get_event_loop()

        # 复用 self._model，不再每次创建新实例
        result = await loop.run_in_executor(
            None,
            lambda: self._model(
                prompt,
                temperature=temperature,
                max_tokens=max_tokens or self._n_ctx // 2,
            )
        )
        return result["choices"][0]["text"]

    async def generate_stream(
        self,
        prompt: str,
        temperature: float = 0.7,
    ) -> AsyncIterator[str]:
        """
        流式生成 (真正的逐块 yield，使用 Queue + 后台线程实现)

        Args:
            prompt: 输入提示词
            temperature: 采样温度

        Yields:
            生成的文本片段
        """
        # I-2 Fix: 使用 queue.Queue + 线程实现真正的流式 yield
        # llama-cpp-python 是同步的，通过后台线程推送 token 到 Queue，
        # 异步生成器从 Queue 中逐块取出 yield
        sync_queue: queue.Queue = queue.Queue()
        sentinel = object()  # 哨兵对象，标记流结束

        def _worker():
            """后台线程：将 llama-cpp-python 的流式输出推入 Queue"""
            try:
                for chunk in self._model(prompt, temperature=temperature, stream=True):
                    text = chunk["choices"][0]["text"]
                    if text:
                        sync_queue.put(text)
            except Exception as exc:
                logger.error("流式生成后台线程异常: %s", exc)
                sync_queue.put(exc)
            finally:
                sync_queue.put(sentinel)

        # 启动后台线程
        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

        # 异步迭代：从 Queue 中逐块取出 yield
        while True:
            # 使用 run_in_executor 非阻塞地从同步 Queue 中获取
            item = await asyncio.get_event_loop().run_in_executor(
                None, sync_queue.get
            )
            if item is sentinel:
                break
            if isinstance(item, Exception):
                raise item
            yield item

    async def embed(self, text: str) -> list[float]:
        """
        获取嵌入向量

        Args:
            text: 输入文本

        Returns:
            嵌入向量
        """
        loop = asyncio.get_event_loop()

        # 复用 self._model，不再每次创建新实例
        embedding = await loop.run_in_executor(
            None,
            lambda: self._model.embed(text)
        )
        return list(embedding)
