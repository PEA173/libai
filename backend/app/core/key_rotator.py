"""多 API Key 密钥池与自动轮换（KeyRotator）

同一 baseUrl 共享密钥池；429/401/403 时自动轮换到下一个密钥；
冷却状态仅存进程内存，密钥列表（含 keyId/label/enabled）持久化在 model_config.json。
"""
import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional

# 错误码 → 冷却时长（秒）
COOLDOWN_SECONDS = {
    429: 60,   # 限流
    401: 600,  # 密钥无效
    403: 600,  # 权限异常
}

STATUS_NORMAL = "normal"
STATUS_COOLDOWN = "cooldown"
STATUS_INVALID = "invalid"
STATUS_PERMISSION = "permission"

# 状态 → 中文标注（UI 展示）
STATUS_LABEL_CN = {
    STATUS_NORMAL: "正常",
    STATUS_COOLDOWN: "限流冷却中",
    STATUS_INVALID: "密钥无效",
    STATUS_PERMISSION: "权限异常",
}


def mask_key(key: str) -> str:
    """掩码密钥：sk-abc...xyz（模型卡片/密钥池列表展示用）"""
    if not key:
        return ""
    if len(key) <= 8:
        return key[:2] + "****"
    return key[:5] + "****" + key[-4:]


def normalize_base_url(base_url: str) -> str:
    """归一化 baseUrl：去尾部斜杠 + 协议/主机小写"""
    if not base_url:
        return ""
    url = base_url.strip().rstrip("/")
    if "://" in url:
        scheme, rest = url.split("://", 1)
        if "/" in rest:
            host, path = rest.split("/", 1)
            url = f"{scheme.lower()}://{host.lower()}/{path}"
        else:
            url = f"{scheme.lower()}://{rest.lower()}"
    return url


@dataclass
class KeyState:
    key_id: str
    key: str
    label: str = ""
    enabled: bool = True
    status: str = STATUS_NORMAL
    cooldown_until: float = 0.0
    fail_count: int = 0
    last_error: str = ""
    last_used_at: float = 0.0

    @property
    def masked_key(self) -> str:
        return mask_key(self.key)

    def is_available(self, now: float) -> bool:
        """是否可参与轮换；冷却到期自动恢复为 normal"""
        if not self.enabled:
            return False
        if self.status != STATUS_NORMAL:
            if self.cooldown_until and now < self.cooldown_until:
                return False
            self.status = STATUS_NORMAL
            self.cooldown_until = 0.0
        return True


@dataclass
class KeyPool:
    base_url: str
    keys: List[KeyState] = field(default_factory=list)
    round_robin_index: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class KeyPoolManager:
    """按 baseUrl 聚合密钥池 + round-robin 轮换 + 冷却状态管理（并发安全）"""

    def __init__(self):
        self._pools: Dict[str, KeyPool] = {}
        self._lock = asyncio.Lock()

    def invalidate(self) -> None:
        """配置变更后清空缓存池（下次 get_pool 重建）"""
        self._pools.clear()

    def get_all_pools_status(self) -> Dict[str, dict]:
        """全部已建密钥池的只读状态快照（健康深检探针用）。

        只报掩码与状态，绝不带明文 key。冷却已到期的按 normal 报
        （与 is_available 的自动恢复同一口径，但不在快照里改状态）。
        尚未建池的 baseUrl 不出现——探针只关心运行时真在冷却的池。
        """
        now = time.time()
        out: Dict[str, dict] = {}
        for base_url, pool in list(self._pools.items()):
            keys = []
            for ks in pool.keys:
                status = ks.status
                remaining = 0.0
                if status != STATUS_NORMAL:
                    if ks.cooldown_until and now < ks.cooldown_until:
                        remaining = round(ks.cooldown_until - now, 1)
                    else:
                        status = STATUS_NORMAL
                keys.append({
                    "key_id": ks.key_id,
                    "label": ks.label,
                    "enabled": bool(ks.enabled),
                    "status": status,
                    "status_label": STATUS_LABEL_CN.get(status, status),
                    "masked_key": ks.masked_key,
                    "cooldown_until": ks.cooldown_until or 0.0,
                    "cooldown_remaining_s": remaining,
                    "fail_count": ks.fail_count,
                    "last_used_at": ks.last_used_at or 0.0,
                })
            enabled_keys = [k for k in keys if k["enabled"]]
            out[base_url] = {
                "base_url": base_url,
                "keys": keys,
                "total": len(keys),
                "enabled_total": len(enabled_keys),
                "available": sum(1 for k in enabled_keys if k["status"] == STATUS_NORMAL),
                "cooled": sum(1 for k in enabled_keys if k["status"] != STATUS_NORMAL),
            }
        return out

    async def get_pool(self, base_url: str) -> KeyPool:
        """获取（或按当前配置构建）指定 baseUrl 的密钥池"""
        base_url = normalize_base_url(base_url)
        async with self._lock:
            if base_url in self._pools:
                return self._pools[base_url]
            from app.core.llm_helper import load_model_config
            config = load_model_config()
            models = config.get("models", [])
            providers = config.get("providers", [])
            pool = self._build_pool(base_url, models, providers)
            self._pools[base_url] = pool
            return pool

    def _build_pool(
        self,
        base_url: str,
        models: List[dict],
        providers: Optional[List[dict]] = None,
    ) -> KeyPool:
        """从模型配置 + 提供商账本聚合密钥：按 baseUrl 归并 + 按内容去重 + 保持首次顺序。

        providers 里 0 模型的条目也要能建池（P1：provider-only 密钥可测/可轮换）。
        """
        pool = KeyPool(base_url=base_url)

        def _add_entries(api_keys) -> None:
            for entry in api_keys or []:
                if isinstance(entry, dict):
                    key = entry.get("key") or ""
                    key_id = entry.get("keyId") or ""
                    label = entry.get("label", "")
                    enabled = entry.get("enabled", True)
                else:
                    key = entry or ""
                    key_id = ""
                    label = ""
                    enabled = True
                if not key:
                    continue
                # 去重：按密钥内容。同值多副本时，只要有一份启用就按启用处理——
                # 否则「用户禁用第一条重复项」会让整把 key 在运行时被当成不可用。
                existing = next((k for k in pool.keys if k.key == key), None)
                if existing is not None:
                    if enabled and not existing.enabled:
                        existing.enabled = True
                    if key_id and not existing.key_id:
                        existing.key_id = key_id
                    continue
                pool.keys.append(KeyState(
                    key_id=key_id or str(uuid.uuid4()),
                    key=key,
                    label=label,
                    enabled=enabled,
                ))

        for m in models:
            if normalize_base_url(m.get("baseUrl", "")) != base_url:
                continue
            api_keys = m.get("apiKeys") or []
            # 兼容旧配置：apiKeys 为空时用 apiKey 生成单元素池
            if not api_keys and m.get("apiKey"):
                api_keys = [{"key": m["apiKey"], "label": "主密钥", "enabled": True}]
            _add_entries(api_keys)

        for provider in providers or []:
            if not isinstance(provider, dict):
                continue
            if normalize_base_url(provider.get("baseUrl", "")) != base_url:
                continue
            _add_entries(provider.get("apiKeys") or [])

        return pool

    async def next_key(self, pool: KeyPool) -> Optional[KeyState]:
        """round-robin 返回下一个可用密钥；全部不可用返回 None"""
        async with pool.lock:
            if not pool.keys:
                return None
            now = time.time()
            n = len(pool.keys)
            for _ in range(n):
                idx = pool.round_robin_index % n
                pool.round_robin_index = (pool.round_robin_index + 1) % n
                ks = pool.keys[idx]
                if ks.is_available(now):
                    ks.last_used_at = now
                    return ks
            return None

    async def mark_failure(self, pool: KeyPool, key_id: str, status_code: int, error: str) -> None:
        """按错误码标记失败并设置冷却：429→cooldown 60s，401→invalid 600s，403→permission 600s"""
        async with pool.lock:
            for ks in pool.keys:
                if ks.key_id == key_id:
                    ks.fail_count += 1
                    ks.last_error = error
                    cooldown = COOLDOWN_SECONDS.get(status_code, 60)
                    ks.cooldown_until = time.time() + cooldown
                    if status_code == 401:
                        ks.status = STATUS_INVALID
                    elif status_code == 403:
                        ks.status = STATUS_PERMISSION
                    else:
                        ks.status = STATUS_COOLDOWN
                    return

    async def mark_success(self, pool: KeyPool, key_id: str) -> None:
        """恢复 normal，清除冷却与失败计数"""
        async with pool.lock:
            for ks in pool.keys:
                if ks.key_id == key_id:
                    ks.status = STATUS_NORMAL
                    ks.cooldown_until = 0.0
                    ks.fail_count = 0
                    ks.last_error = ""
                    return

    async def reset_key(self, pool: KeyPool, key_id: str) -> None:
        """手动解除标记（用户点击"重试/解除标记"）"""
        await self.mark_success(pool, key_id)


_manager: Optional[KeyPoolManager] = None


def get_key_pool_manager() -> KeyPoolManager:
    """模块级单例"""
    global _manager
    if _manager is None:
        _manager = KeyPoolManager()
    return _manager
