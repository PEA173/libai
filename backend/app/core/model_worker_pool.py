"""
模型工作池 (ModelWorkerPool)

按需加载 + 冷热交换 + 并发锁 机制：
- 同一时刻只有一个本地模型驻留显存
- 任务切换时自动卸载旧模型、加载新模型
- 并发请求排队等待，防止 OOM
"""

import asyncio
import logging
import time
from typing import Dict, Optional, Any

logger = logging.getLogger(__name__)


class ModelWorkerPool:
    """
    本地模型工作池：管理 Ollama 模型的加载/卸载/并发。

    核心机制：
    1. 同一时刻只允许一个模型驻留显存（_active_model）
    2. 切换模型时先卸载旧模型再加载新模型（冷热交换）
    3. 所有推理请求通过 asyncio.Lock 串行化（防 OOM）
    """

    def __init__(self):
        self._active_model: Optional[str] = None
        self._active_model_loaded_at: float = 0
        self._lock = asyncio.Lock()
        self._swap_lock = asyncio.Lock()
        self._request_count: int = 0
        self._total_swap_time: float = 0

    @property
    def active_model(self) -> Optional[str]:
        return self._active_model

    @property
    def stats(self) -> Dict[str, Any]:
        return {
            "active_model": self._active_model,
            "request_count": self._request_count,
            "total_swap_time_s": round(self._total_swap_time, 2),
            "loaded_at": self._active_model_loaded_at,
        }

    async def ensure_model_loaded(self, model_name: str, base_url: str = "") -> bool:
        """
        确保指定模型已加载到显存。
        如果当前驻留的是其他模型，先卸载再加载。

        Returns: True=模型已就绪，False=加载失败
        """
        import re as _re

        norm_name = self._norm_model_name(model_name)
        if self._active_model and self._norm_model_name(self._active_model) == norm_name:
            return True

        async with self._swap_lock:
            # 双重检查（防止并发 swap）
            if self._active_model and self._norm_model_name(self._active_model) == norm_name:
                return True

            # 1. 卸载当前模型
            if self._active_model:
                await self._unload_model(self._active_model, base_url)

            # 2. 加载目标模型（_load_model 内部会自动回退到可用模型）
            ok = await self._load_model(model_name, base_url)
            if ok:
                self._active_model_loaded_at = time.time()
                logger.info(f"[WorkerPool] 模型已加载: {self._active_model}")
            return ok

    async def execute_with_model(
        self,
        model_name: str,
        func,
        base_url: str = "",
        *args,
        **kwargs,
    ) -> Any:
        """
        在指定模型上执行推理函数（自动管理加载/卸载 + 并发锁）。

        用法：
            result = await pool.execute_with_model("qwen2.5-3b", my_inference_func, msg="hello")
        """
        # 确保模型已加载
        ok = await self.ensure_model_loaded(model_name, base_url)
        if not ok:
            raise RuntimeError(f"模型 {model_name} 加载失败")

        # 串行化推理（防 OOM）
        async with self._lock:
            self._request_count += 1
            try:
                return await func(*args, **kwargs)
            except Exception as e:
                logger.error(f"[WorkerPool] 推理失败 ({model_name}): {e}")
                raise

    async def _unload_model(self, model_name: str, base_url: str) -> None:
        """卸载模型（keep_alive=0）"""
        try:
            import httpx
            import re as _re

            # 归一化模型名：保留冒号作为 Ollama 命名空间分隔符
            _m = model_name.lower().replace(':latest', '').replace('_', '-').rstrip('-')
            normalized_model = _re.sub(r'[^a-z0-9./:-]', '', _m)
            normalized_model = _re.sub(r'-{2,}', '-', normalized_model).rstrip('-')

            # 始终使用 Ollama native API 端口（与 _load_model 一致）
            ollama_base = self._resolve_ollama_base_url(base_url)

            async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
                await client.post(
                    f"{ollama_base}/api/generate",
                    json={"model": normalized_model, "keep_alive": 0},
                )
            logger.info(f"[WorkerPool] 已卸载: {model_name}")
            await asyncio.sleep(0.3)
        except Exception as e:
            logger.warning(f"[WorkerPool] 卸载 {model_name} 失败: {e}")

    @staticmethod
    def _norm_model_name(name: str) -> str:
        """归一化模型名用于比较（保留 Ollama 冒号命名空间分隔符）"""
        import re as _re
        _m = name.lower().replace(':latest', '').replace('_', '-').rstrip('-')
        _m = _re.sub(r'[^a-z0-9./:-]', '', _m)
        return _re.sub(r'-{2,}', '-', _m).rstrip('-')

    @staticmethod
    def _resolve_ollama_base_url(base_url: str) -> str:
        """
        将任意 base_url 解析为 Ollama native API 基础 URL（/api/tags、/api/chat、/api/generate）。

        PHASE 5-E 修复：llama-server 与 Ollama 是两个独立 Runtime / Provider。
        - llama-server 走 OpenAI 兼容 /v1/chat/completions，由 LLM Helper 的
          llama_server 分支处理，绝不回退到 Ollama 11434。
        - 本函数仅服务于 Ollama native API：若 base_url 带 /v1 后缀则剥离
          （Ollama native API 位于根路径），否则原样使用。
        - 空 base_url 时回退到统一 Runtime 配置中的 Ollama endpoint（禁止硬编码）。
        """
        stripped = (base_url or "").rstrip("/")
        # Ollama native API 位于根路径：剥离 OpenAI 兼容的 /v1 后缀
        if stripped.endswith("/v1"):
            stripped = stripped[:-3]
        try:
            from app.core.llm_helper import get_runtime_base_url
            runtime_url = get_runtime_base_url("ollama").rstrip("/")
        except Exception:
            runtime_url = "http://127.0.0.1:11434"
        # 桌面端内置/纳管 Ollama 跑在动态端口（如 11435），老配置或旧弹窗遗留的 11434 自动纠偏
        if not stripped or (stripped in ("http://127.0.0.1:11434", "http://localhost:11434") and runtime_url != stripped):
            return runtime_url
        return stripped


    async def _load_model(self, model_name: str, base_url: str) -> bool:
        """预加载模型（发送空 prompt 触发加载）

        先检查模型是否已安装，未安装时自动回退到可用模型（避免 Ollama 自动拉取大模型导致超时）。
        """
        try:
            import httpx
            import re as _re

            # 归一化模型名：保留冒号作为 Ollama 命名空间分隔符
            _m = model_name.lower().replace(':latest', '').replace('_', '-').rstrip('-')
            normalized_model = _re.sub(r'[^a-z0-9./:-]', '', _m)
            normalized_model = _re.sub(r'-{2,}', '-', normalized_model).rstrip('-')

            # 先检查模型是否已安装（始终使用 Ollama native API 端口 11434）
            # llama-server 的 /v1 端点没有 /api/tags，必须用 Ollama 原生端口
            ollama_base = self._resolve_ollama_base_url(base_url)
            available = await self._list_available_models(ollama_base)
            norm_available = [self._norm_model_name(m) for m in available]

            if normalized_model not in norm_available:
                # 模型未安装，使用回退模型
                logger.warning(f"[WorkerPool] 模型 {normalized_model} 未安装，可用模型: {available}")

                if not available:
                    logger.error(f"[WorkerPool] Ollama 中无可用模型")
                    return False

                # 优先选择 instruct/chat 类模型
                fallback = None
                for m in available:
                    ml = m.lower()
                    if any(kw in ml for kw in ['instruct', 'chat', 'qwen', 'llama']):
                        fallback = m
                        break
                if not fallback:
                    fallback = available[0]

                logger.info(f"[WorkerPool] 回退到可用模型: {fallback}")
                normalized_model = _re.sub(r'[^a-z0-9./:-]', '', fallback.lower().replace(':latest', '').replace('_', '-').rstrip('-'))
                normalized_model = _re.sub(r'-{2,}', '-', normalized_model).rstrip('-')

            start = time.time()
            async with httpx.AsyncClient(timeout=300.0, trust_env=False) as client:
                resp = await client.post(
                    f"{ollama_base}/api/chat",
                    json={
                        "model": normalized_model,
                        "messages": [{"role": "user", "content": ""}],
                        "keep_alive": "5m",
                        "stream": False,
                        "options": {"num_gpu": 999},
                    },
                )

            elapsed = time.time() - start
            self._total_swap_time += elapsed
            if resp.status_code == 200:
                self._active_model = normalized_model
                logger.info(f"[WorkerPool] 模型 {normalized_model} 加载耗时: {elapsed:.1f}s")
                return True
            else:
                logger.error(f"[WorkerPool] 模型 {normalized_model} 加载失败 (HTTP {resp.status_code})")
                return False

        except Exception as e:
            logger.error(f"[WorkerPool] 加载 {model_name} 失败: {e}")
            return False

    async def _list_available_models(self, base_url: str = "") -> list:
        """获取 Ollama 中已安装的模型列表"""
        try:
            import httpx
            resolved = self._resolve_ollama_base_url(base_url)
            async with httpx.AsyncClient(timeout=10.0, trust_env=False) as client:
                resp = await client.get(f"{resolved}/api/tags")
                logger.info(f"[WorkerPool] _list_available_models: GET {base_url}/api/tags → HTTP {resp.status_code}")
                if resp.status_code == 200:
                    raw_text = resp.text
                    data = resp.json()
                    logger.info(f"[WorkerPool] _list_available_models: 响应长度={len(raw_text)}, keys={list(data.keys())}")
                    models = [m.get("name", "") for m in data.get("models", [])]
                    # 过滤空名并去 :latest 后缀
                    models = [m.replace(":latest", "") for m in models if m]
                    logger.info(f"[WorkerPool] Ollama 可用模型: {models}")
                    return models
                else:
                    logger.warning(f"[WorkerPool] _list_available_models: 非 200 响应, body={resp.text[:200]}")
        except Exception as e:
            logger.error(f"[WorkerPool] 获取模型列表失败: {e}")
        return []

    async def unload_current(self, base_url: str = "") -> None:
        """手动卸载当前模型"""
        async with self._swap_lock:
            if self._active_model:
                await self._unload_model(self._active_model, base_url)
                self._active_model = None


# 全局单例
_worker_pool: Optional[ModelWorkerPool] = None


def get_worker_pool() -> ModelWorkerPool:
    global _worker_pool
    if _worker_pool is None:
        _worker_pool = ModelWorkerPool()
    return _worker_pool
