"""
双轨制 Token/性能结算 API
根据当前默认模型自动切换云端计费 / 本地性能展示
"""

import logging
from datetime import datetime, timedelta
from typing import Optional
from fastapi import APIRouter
from pydantic import BaseModel

from app.core.database import get_standalone_db
from app.core.llm_helper import load_model_config, get_default_model_from_config
from app.core.vram_detector import get_vram_status_bar
from app.core.ollama_manager import get_manager

logger = logging.getLogger(__name__)
router = APIRouter(tags=["billing"])

# 云端模型价格映射（元/百万 Token）
PRICE_MAP = {
    "deepseek": {"input": 0.14, "output": 0.28},
    "openai": {"input": 2.5, "output": 10.0},
    "anthropic": {"input": 3.0, "output": 15.0},
    "zhipu": {"input": 0.1, "output": 0.1},
    "qianwen": {"input": 0.002, "output": 0.006},
    "kimi": {"input": 0.012, "output": 0.012},
    "doubao": {"input": 0.008, "output": 0.008},
    "google": {"input": 0.075, "output": 0.3},
}

CLOUD_PROVIDERS = set(PRICE_MAP.keys())


class CloudMetrics(BaseModel):
    total_cost_today: float
    total_input_tokens: int
    total_output_tokens: int
    average_cost_per_request: float
    requests_today: int
    # estimated=True 表示今日成本含字符估算行（非上游真实 usage），
    # 前端展示须标注「估算」，不与真实账混记。
    estimated: bool = False
    estimated_requests_today: int = 0


class LocalMetrics(BaseModel):
    avg_tokens_per_second: float
    total_requests_today: int
    total_output_tokens: int
    estimated_savings_today: float
    health_status: str
    vram_total_gb: float
    vram_free_gb: float  # 实际含义：effective_free_vram（已扣除系统预留）
    vram_used_gb: float = 0.0
    model_size_gb: float = 0.0
    model_sys_ram_gb: float = 0.0
    inference_mode: str = "idle"  # "gpu" | "cpu" | "idle"
    gpu_name: str = ""


class DashboardResponse(BaseModel):
    connection_status: str  # "connected" | "disconnected"
    panel_mode: Optional[str] = None  # "cloud" | "local" | null
    active_model: Optional[str] = None
    provider: Optional[str] = None
    total_requests_today: int = 0
    error_message: Optional[str] = None
    cloud_metrics: Optional[CloudMetrics] = None
    local_metrics: Optional[LocalMetrics] = None
    is_default_model: bool = True


async def _get_active_model_smart() -> tuple[Optional[str], Optional[str], bool]:
    """
    三级降级获取当前活跃模型：
    1. 用户显式设置的默认模型
    2. Ollama 当前正在运行的模型（/api/ps）
    3. Ollama 已注册的第一个模型（/api/tags）
    返回 (model_id, provider, is_default)
    """
    # 策略1：读取用户显式设置的默认模型
    provider, model_id, _, _ = get_default_model_from_config()
    if model_id:
        return model_id, provider, True

    # 策略2：如果没设置，但 Ollama 正在运行，检测当前加载的模型
    try:
        mgr = get_manager()
        import httpx
        async with httpx.AsyncClient(timeout=2.0) as client:
            resp = await client.get(f"{mgr.base_url}/api/ps")
            if resp.status_code == 200:
                models = resp.json().get("models", [])
                if models:
                    running_model = models[0].get("name", "").split(":")[0]
                    if running_model:
                        return running_model, "ollama", False
    except Exception as exc:
        logger.debug("[billing] Suppressed: %s", exc)

    # 策略3：如果 Ollama 空转，去注册列表里拿第一个本地模型
    try:
        mgr = get_manager()
        import httpx
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{mgr.base_url}/api/tags")
            if resp.status_code == 200:
                models = resp.json().get("models", [])
                if models:
                    first_model = models[0].get("name", "").split(":")[0]
                    if first_model:
                        return first_model, "ollama", False
    except Exception as exc:
        logger.debug("[billing] Suppressed: %s", exc)

    return None, None, False


async def _check_model_availability(provider: str, model_id: str) -> tuple[bool, str]:
    """检测模型是否可用，返回 (is_available, error_message)"""
    if provider in CLOUD_PROVIDERS:
        # 云端模型：检查 API Key 是否配置
        from app.core.llm_helper import get_model_credentials
        api_key, base_url, _ = get_model_credentials(provider, model_id)
        if not api_key:
            return False, f"未配置 {provider} 的 API Key"
        # 轻量探测：HEAD 请求检查 API 端点可达性
        try:
            import httpx
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.head(base_url, headers={"Authorization": f"Bearer {api_key}"})
                # 即使 401/403 也说明端点可达（Key 有效与否由推理时判断）
                if resp.status_code < 500:
                    return True, ""
                return False, f"API 端点不可达 (HTTP {resp.status_code})"
        except httpx.ConnectError:
            return False, f"无法连接到 {provider} API 服务"
        except Exception as e:
            return False, f"连接检测异常: {str(e)[:100]}"
    else:
        # 本地模型：检查 Ollama 引擎和模型注册
        try:
            import httpx
            from app.core.llm_helper import get_runtime_base_url
            ollama_base = get_runtime_base_url("ollama").rstrip("/")
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{ollama_base}/api/tags")
                if resp.status_code == 200:
                    models = [m["name"].split(":")[0] for m in resp.json().get("models", [])]
                    import re
                    model_norm = re.sub(r'[^a-z0-9]', '', model_id.lower().split(":")[0])
                    for m in models:
                        if re.sub(r'[^a-z0-9]', '', m.lower()) == model_norm:
                            return True, ""
                    return False, f"模型 {model_id} 未在 Ollama 中注册"
                return False, "Ollama 引擎未响应"
        except httpx.ConnectError:
            return False, "Ollama 服务未启动，请先启动本地引擎"
        except Exception as e:
            return False, f"本地引擎检测异常: {str(e)[:100]}"


def _calculate_cloud_cost(provider: str, input_tokens: int, output_tokens: int) -> float:
    """根据 provider 和 token 数计算实际花费（元）"""
    prices = PRICE_MAP.get(provider, {"input": 0.14, "output": 0.28})
    return (input_tokens / 1_000_000 * prices["input"]) + (output_tokens / 1_000_000 * prices["output"])


async def record_cloud_usage(
    model_id: str, provider: str,
    input_tokens: int, output_tokens: int,
    duration_ms: int = 0, success: bool = True,
    estimated: bool = False,
):
    """异步记录云端 API 用量。estimated=True = token 数为字符估算而非真实 usage。"""
    try:
        db = await get_standalone_db()
        cost = _calculate_cloud_cost(provider, input_tokens, output_tokens)
        try:
            await db.execute(
                """INSERT INTO cloud_usage_logs
                   (timestamp, model_id, provider, input_tokens, output_tokens, total_tokens, cost_cny, request_duration_ms, success, estimated)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (datetime.now().isoformat(), model_id, provider,
                 input_tokens, output_tokens, input_tokens + output_tokens,
                 cost, duration_ms, 1 if success else 0, 1 if estimated else 0),
            )
        except Exception:
            # 旧库 estimated 列迁移未跑时降级旧插入，不丢账（标注缺失好过整行丢失）
            await db.execute(
                """INSERT INTO cloud_usage_logs
                   (timestamp, model_id, provider, input_tokens, output_tokens, total_tokens, cost_cny, request_duration_ms, success)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (datetime.now().isoformat(), model_id, provider,
                 input_tokens, output_tokens, input_tokens + output_tokens,
                 cost, duration_ms, 1 if success else 0),
            )
        await db.commit()
        await db.close()
    except Exception as e:
        logger.warning(f"[Billing] 记录云端用量失败: {e}")


async def record_local_inference(
    model_name: str,
    input_tokens: int, output_tokens: int,
    duration_ms: int, ttft_ms: int = 0,
    tokens_per_second: float = 0.0, vram_used_gb: float = 0.0,
):
    """异步记录本地模型推理"""
    try:
        db = await get_standalone_db()
        await db.execute(
            """INSERT INTO local_inference_logs
               (timestamp, model_name, input_tokens, output_tokens, total_duration_ms, ttft_ms, tokens_per_second, vram_used_gb)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (datetime.now().isoformat(), model_name,
             input_tokens, output_tokens, duration_ms,
             ttft_ms, tokens_per_second, vram_used_gb),
        )
        await db.commit()
        await db.close()
    except Exception as e:
        logger.warning(f"[Billing] 记录本地推理失败: {e}")


@router.get("/billing/dashboard", response_model=DashboardResponse)
async def get_dashboard():
    """
    统一结算大盘：根据当前默认模型自动返回云端计费或本地性能数据
    含连接状态检测 + 模型名称展示
    三级降级：默认模型 → Ollama 运行中模型 → Ollama 注册列表第一个模型
    """
    model_id, provider, is_default = await _get_active_model_smart()

    # 三级降级都没找到模型
    if not model_id:
        return DashboardResponse(
            connection_status="disconnected",
            active_model=None,
            provider=None,
            is_default_model=False,
            error_message="未配置默认模型，请前往模型配置页面设置",
        )

    provider = provider.lower()

    # 检测模型可用性
    is_available, error_msg = await _check_model_availability(provider, model_id)
    if not is_available:
        return DashboardResponse(
            connection_status="disconnected",
            active_model=model_id,
            provider=provider,
            is_default_model=is_default,
            error_message=error_msg,
        )

    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()

    if provider in CLOUD_PROVIDERS:
        db = await get_standalone_db()
        try:
            try:
                cursor = await db.execute(
                    """SELECT COUNT(*), COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0),
                              COALESCE(SUM(cost_cny),0), COALESCE(SUM(request_duration_ms),0),
                              COALESCE(SUM(estimated),0)
                       FROM cloud_usage_logs WHERE timestamp >= ? AND provider = ?""",
                    (today_start, provider),
                )
                row = await cursor.fetchone()
                count, total_in, total_out, total_cost, total_dur, estimated_count = row
            except Exception:
                # 旧库无 estimated 列：按未知处理（estimated=False 不冒充已核实）
                cursor = await db.execute(
                    """SELECT COUNT(*), COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0),
                              COALESCE(SUM(cost_cny),0), COALESCE(SUM(request_duration_ms),0)
                       FROM cloud_usage_logs WHERE timestamp >= ? AND provider = ?""",
                    (today_start, provider),
                )
                row = await cursor.fetchone()
                count, total_in, total_out, total_cost, total_dur = row
                estimated_count = 0
            avg_cost = total_cost / count if count > 0 else 0

            return DashboardResponse(
                connection_status="connected",
                panel_mode="cloud",
                active_model=model_id,
                provider=provider,
                is_default_model=is_default,
                total_requests_today=count,
                cloud_metrics=CloudMetrics(
                    total_cost_today=round(total_cost, 4),
                    total_input_tokens=total_in,
                    total_output_tokens=total_out,
                    average_cost_per_request=round(avg_cost, 6),
                    estimated=bool(estimated_count),
                    estimated_requests_today=int(estimated_count or 0),
                ),
            )
        finally:
            await db.close()
    else:
        db = await get_standalone_db()
        try:
            cursor = await db.execute(
                """SELECT COUNT(*), COALESCE(SUM(output_tokens),0),
                          COALESCE(AVG(tokens_per_second),0)
                   FROM local_inference_logs WHERE timestamp >= ? AND model_name = ?""",
                (today_start, model_id),
            )
            row = await cursor.fetchone()
            count, total_out, avg_tps = row

            # 获取统一 VRAM 状态（含 inference_mode、模型占用等）
            vram_status = get_vram_status_bar()

            total_in_cursor = await db.execute(
                "SELECT COALESCE(SUM(input_tokens),0) FROM local_inference_logs WHERE timestamp >= ? AND model_name = ?",
                (today_start, model_id),
            )
            total_in_row = await total_in_cursor.fetchone()
            total_in = total_in_row[0] if total_in_row else 0

            prices = PRICE_MAP.get("deepseek", {"input": 0.14, "output": 0.28})
            savings = (total_in / 1_000_000 * prices["input"]) + (total_out / 1_000_000 * prices["output"])

            if avg_tps > 30:
                health = "excellent"
            elif avg_tps > 10:
                health = "normal"
            elif avg_tps > 0:
                health = "slow" if vram_status.get("inference_mode") == "cpu" else "critical"
            else:
                health = "critical"

            return DashboardResponse(
                connection_status="connected",
                panel_mode="local",
                active_model=model_id,
                provider="ollama",
                is_default_model=is_default,
                total_requests_today=count,
                local_metrics=LocalMetrics(
                    avg_tokens_per_second=round(avg_tps, 1),
                    total_requests_today=count,
                    total_output_tokens=total_out,
                    estimated_savings_today=round(savings, 4),
                    health_status=health,
                    vram_total_gb=vram_status["total_vram_gb"],
                    vram_free_gb=vram_status["effective_free_vram_gb"],
                    vram_used_gb=vram_status["used_vram_gb"],
                    model_size_gb=vram_status.get("model_size_gb", 0),
                    model_sys_ram_gb=vram_status.get("model_sys_ram_gb", 0),
                    inference_mode=vram_status.get("inference_mode", "idle"),
                    gpu_name=vram_status.get("gpu_name", ""),
                ),
            )
        finally:
            await db.close()


@router.get("/token/summary")
async def get_token_summary():
    """
    V10.8 新增：双轨 Token 计费与成本节约雷达数据
    """
    from app.services.billing_estimator import BillingEstimator
    return await BillingEstimator.get_cost_and_performance_stats()
