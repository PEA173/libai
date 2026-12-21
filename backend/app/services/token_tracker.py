"""
Token 计量服务 - 高精度记录 LLM Token 用量
使用原生 SQL 操作 SQLite（兼容 aiosqlite 连接）
支持北京时间 (UTC+8) 日期分区、模型名称唯一约束、幂等 Upsert
"""
from datetime import datetime, timezone, timedelta, date
from typing import List, Dict, Optional, Tuple
import logging

TZ_BEIJING = timezone(timedelta(hours=8))

logger = logging.getLogger(__name__)

_GENERIC_PROVIDERS = frozenset({
    "", "custom", "custom-openai", "openai-compatible", "openai_compatible", "new", "unknown",
})


def parse_usage_tokens(usage) -> Dict[str, int]:
    """各家 usage 形状 → {prompt_tokens, completion_tokens, cached_tokens, total_tokens}。

    全仓唯一口径（DSH step_end / OpenAI 兼容流式与非流式 / Anthropic / Gemini 共用）：
    此前各路径手写解析字段名，snake_case、input_tokens、usageMetadata 等形状
    解析不到就记 0 或整段不记，底栏显示假 0（2026-12-20）。
    - pi-ai 的 inputTokens 是未命中输入；total 大于 input+output 且带 cache 时
      总输入补 cacheRead/Write（与原 normalize_step_usage 一致）。
    - OpenAI 的 prompt_tokens 已含 cached（prompt_tokens_details.cached_tokens），
      不重复补。
    - 只有 total、没有 in/out 拆分时 prompt=total 保总量真实（拆分未知不编造）。
    """
    zero = {"prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "total_tokens": 0}
    if not isinstance(usage, dict):
        return dict(zero)
    # Gemini 原生 usageMetadata / 个别网关把 usage 再套一层
    for nest_key in ("usageMetadata", "usage_metadata", "usage"):
        nested = usage.get(nest_key)
        if isinstance(nested, dict) and nested:
            merged = {**nested, **{k: v for k, v in usage.items() if k != nest_key}}
            return parse_usage_tokens(merged)

    def _int(*keys: str) -> int:
        for key in keys:
            try:
                value = int(float(usage.get(key) or 0))
            except (TypeError, ValueError):
                value = 0
            if value:
                return value
        return 0

    def _detail_int(*detail_keys: str) -> int:
        for detail_key in ("prompt_tokens_details", "input_tokens_details"):
            details = usage.get(detail_key)
            if isinstance(details, dict):
                for sub_key in detail_keys:
                    try:
                        value = int(float(details.get(sub_key) or 0))
                    except (TypeError, ValueError):
                        value = 0
                    if value:
                        return value
        return 0

    raw_in = _int(
        "inputTokens", "prompt_tokens", "input_tokens", "promptTokens",
        "promptTokenCount", "inputTokenCount", "prompt_token_count",
        "input_token_count", "input",
    )
    raw_out = _int(
        "outputTokens", "completion_tokens", "output_tokens", "completionTokens",
        "candidatesTokenCount", "outputTokenCount", "completion_token_count",
        "output_token_count", "output",
    )
    cache_r = _int(
        "cacheReadTokens", "cacheRead", "cached_tokens", "cache_read_tokens",
        "cacheReadInputTokens", "cache_read_input_tokens",
        "prompt_cache_hit_tokens", "cachedContentTokenCount",
    ) or _detail_int("cached_tokens", "cache_read_tokens", "cache_read_input_tokens")
    cache_w = _int(
        "cacheWriteTokens", "cacheWrite", "cache_write_tokens",
        "cacheCreationInputTokens", "cache_creation_input_tokens",
    )
    raw_total = _int("totalTokens", "total_tokens", "totalTokenCount", "total_token_count")
    # Anthropic / pi-ai 口径：input 不含 cache；OpenAI prompt_tokens 已含 cached。
    # 靠 total 对账区分：total > in+out 且带 cache ⇒ in 未含 cache，补；否则不补。
    if raw_total > (raw_in + raw_out) and (cache_r > 0 or cache_w > 0):
        total_in = raw_in + cache_r + cache_w
    elif cache_w > 0 and not raw_total:
        # 无 total 对账时 cache_creation 只出现在 Anthropic 口径，必补；
        # cache_read 在 OpenAI 口径已含在 prompt 里，不补（防双记）。
        total_in = raw_in + cache_r + cache_w
    else:
        total_in = max(raw_in, cache_r)
    if total_in <= 0 and raw_out <= 0 and raw_total > 0:
        total_in = raw_total
    total = raw_total or (total_in + raw_out)
    return {
        "prompt_tokens": total_in,
        "completion_tokens": raw_out,
        "cached_tokens": cache_r,
        "total_tokens": total,
    }


class TokenTrackerService:
    """Token 计量服务"""

    _provider_col_checked: bool = False

    @classmethod
    async def _ensure_provider_column(cls, db) -> None:
        """兼容历史数据库：按需补齐 llm_token_logs.provider_name 列。"""
        if cls._provider_col_checked:
            return
        try:
            cursor = await db.execute("PRAGMA table_info(llm_token_logs)")
            cols = {r[1] for r in await cursor.fetchall()}
            if "provider_name" not in cols:
                await db.execute("ALTER TABLE llm_token_logs ADD COLUMN provider_name TEXT DEFAULT ''")
                await db.commit()
            cls._provider_col_checked = True
        except Exception as exc:
            logger.debug("[TokenTracker] 检查 provider_name 列跳过: %s", exc)

    @staticmethod
    def _catalog_display_name(provider_key: str) -> str:
        key = (provider_key or "").strip()
        if not key:
            return ""
        try:
            from app.core.provider_catalog import get_provider
            entry = get_provider(key)
            if entry and entry.name:
                return str(entry.name).strip()
        except Exception as exc:
            logger.debug("[TokenTracker] 查询供应商目录跳过: %s", exc)
        return ""

    @classmethod
    def _build_provider_lookup(cls) -> Tuple[Dict[str, str], Dict[str, str]]:
        """从当前模型配置账本构建 (providers_by_id, model_to_provider_name) 映射。"""
        providers_by_id: Dict[str, str] = {}
        model_to_provider: Dict[str, str] = {}
        try:
            from app.core.llm_helper import load_model_config
            cfg = load_model_config() or {}
        except Exception as exc:
            logger.debug("[TokenTracker] 读取模型配置跳过: %s", exc)
            return providers_by_id, model_to_provider

        for p in cfg.get("providers") or []:
            if not isinstance(p, dict):
                continue
            pid = str(p.get("id") or "").strip()
            pname = str(p.get("name") or "").strip() or cls._catalog_display_name(pid) or pid
            if pid:
                providers_by_id[pid] = pname
                providers_by_id[pid.lower()] = pname

        for m in cfg.get("models") or []:
            if not isinstance(m, dict):
                continue
            pid = str(m.get("providerId") or "").strip()
            raw_prov = str(m.get("provider") or "").strip()
            display = (
                providers_by_id.get(pid)
                or providers_by_id.get(pid.lower())
                or providers_by_id.get(raw_prov)
                or providers_by_id.get(raw_prov.lower())
                or str(m.get("providerName") or "").strip()
                or cls._catalog_display_name(pid or raw_prov)
                or (raw_prov if raw_prov.lower() not in _GENERIC_PROVIDERS else "")
            )
            if not display:
                continue
            for cand in (m.get("modelId"), m.get("id"), m.get("name")):
                k = str(cand or "").strip()
                if not k:
                    continue
                model_to_provider.setdefault(k, display)
                model_to_provider.setdefault(k.lower(), display)
                if "/" in k:
                    tail = k.split("/", 1)[-1].strip()
                    if tail:
                        model_to_provider.setdefault(tail, display)
                        model_to_provider.setdefault(tail.lower(), display)

        return providers_by_id, model_to_provider

    @classmethod
    def resolve_provider_name(
        cls,
        model_name: str,
        raw_provider: str = "",
        lookup: Optional[Tuple[Dict[str, str], Dict[str, str]]] = None,
    ) -> str:
        """将模型名与原始供应商标识解析为用户可读的供应商显示名。"""
        providers_by_id, model_to_provider = lookup if lookup is not None else cls._build_provider_lookup()
        prov = str(raw_provider or "").strip()
        mname = str(model_name or "").strip()

        # 1. 若已带有效供应商标识，优先映射到账本/目录展示名
        if prov and prov.lower() not in _GENERIC_PROVIDERS:
            mapped = (
                providers_by_id.get(prov)
                or providers_by_id.get(prov.lower())
                or cls._catalog_display_name(prov)
            )
            if mapped:
                return mapped
            return prov

        # 2. 按用户当前配置的模型账本反查（解决历史记录及 custom 供应商显示真实名称如 Agnes AI / 77625）
        if mname:
            found = model_to_provider.get(mname) or model_to_provider.get(mname.lower())
            if found:
                return found
            if "/" in mname:
                tail = mname.split("/", 1)[-1].strip()
                found = model_to_provider.get(tail) or model_to_provider.get(tail.lower())
                if found:
                    return found

        # 3. 兜底：按常见模型前缀推断（仅在模型已从配置删除时生效）
        low = mname.lower()
        if low.startswith("nvidia/"):
            return "NVIDIA NIM"
        if "deepseek" in low:
            return "DeepSeek"
        if low.startswith("glm-") or low.startswith("z-ai/"):
            return "智谱 AI"
        if low.startswith(("gpt-", "o1-", "o3-", "o4-")) or low in ("o1", "o3", "o4"):
            return "OpenAI"
        if low.startswith("claude-"):
            return "Anthropic"
        if low.startswith("gemini-"):
            return "Google Gemini"
        if low.startswith("qwen") and ":" not in low:
            return "通义千问"
        if low.startswith(("kimi-", "moonshot-")):
            return "Moonshot"
        if low.startswith("doubao"):
            return "豆包"
        if low.startswith(("minimax", "abab")):
            return "MiniMax"
        if ":" in low and not low.startswith("http"):
            return "Ollama"
        if prov.lower() in ("custom", "custom-openai", "openai-compatible", "openai_compatible"):
            return "自定义"
        return ""

    @staticmethod
    def get_utc_date() -> str:
        """获取当前 UTC+0 日期字符串"""
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    @staticmethod
    def get_beijing_date() -> str:
        """获取当前北京时间 (UTC+8) 日期字符串"""
        return datetime.now(TZ_BEIJING).strftime("%Y-%m-%d")

    @staticmethod
    def get_beijing_now_str() -> str:
        """获取当前北京时间 (UTC+8) 完整时间字符串"""
        return datetime.now(TZ_BEIJING).strftime("%Y-%m-%d %H:%M:%S")

    @classmethod
    async def record_usage(
        cls,
        db,
        model_name: str,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
        provider_name: str = "",
    ):
        """
        高精度记录一次 LLM 的 Token 用量（原生 SQL，兼容 aiosqlite）
        使用北京时间分区，与面板显示一致
        """
        await cls._ensure_provider_column(db)
        utc_date = cls.get_beijing_date()
        input_cached = cached_tokens
        input_uncached = max(0, prompt_tokens - cached_tokens)
        output_tokens = completion_tokens
        resolved_provider = cls.resolve_provider_name(model_name, provider_name)

        # 幂等 Upsert：SELECT → UPDATE or INSERT
        cursor = await db.execute(
            "SELECT id FROM llm_token_logs WHERE date_utc=? AND model_name=?",
            (utc_date, model_name)
        )
        row = await cursor.fetchone()

        if row:
            await db.execute(
                """UPDATE llm_token_logs
                   SET request_count = request_count + 1,
                       input_cached = input_cached + ?,
                       input_uncached = input_uncached + ?,
                       output_tokens = output_tokens + ?,
                       provider_name = CASE WHEN ? != '' THEN ? ELSE COALESCE(provider_name, '') END,
                       updated_at = ?
                   WHERE date_utc = ? AND model_name = ?""",
                (input_cached, input_uncached, output_tokens,
                 resolved_provider, resolved_provider,
                 datetime.now(timezone.utc).isoformat(), utc_date, model_name)
            )
        else:
            await db.execute(
                """INSERT INTO llm_token_logs
                   (date_utc, model_name, provider_name, request_count, input_cached, input_uncached, output_tokens, updated_at)
                   VALUES (?, ?, ?, 1, ?, ?, ?, ?)""",
                (utc_date, model_name, resolved_provider, input_cached, input_uncached, output_tokens,
                 datetime.now(timezone.utc).isoformat())
            )

        await db.commit()
        logger.info(f"[TokenTracker] 记录用量: {model_name} ({resolved_provider or '-'}) - {input_cached}+{input_uncached} in, {output_tokens} out")

    @classmethod
    async def get_today_usage(cls, db) -> Dict:
        """获取当日北京时间 (UTC+8) 所有模型的用量汇总"""
        await cls._ensure_provider_column(db)
        beijing_date = cls.get_beijing_date()

        cursor = await db.execute(
            "SELECT date_utc, model_name, request_count, input_cached, input_uncached, output_tokens, "
            "COALESCE(provider_name, ''), COALESCE(updated_at, '') FROM llm_token_logs WHERE date_utc=?",
            (beijing_date,)
        )
        rows = await cursor.fetchall()
        lookup = cls._build_provider_lookup()

        data = [{
            "date_utc": r[0],
            "model_name": r[1],
            "provider_name": cls.resolve_provider_name(r[1], r[6], lookup=lookup),
            "request_count": r[2],
            "total_tokens": r[3] + r[4] + r[5],
            "cached_tokens": r[3],
            "input_cached": r[3],
            "input_uncached": r[4],
            "output_tokens": r[5],
            # 最近一次真实调用时间（UTC ISO）：大盘据此把「新调用的模型」排在上方
            "last_used_at": r[7] or "",
            "cache_hit_ratio": f"{(r[3] / max(1, r[3] + r[4]) * 100):.1f}%"
        } for r in rows]

        return {
            "date": beijing_date,
            "timestamp": cls.get_beijing_now_str(),
            "data": data,
            # 明示「今日有没有记账行」：无行 ≠ 用量 0（可能尚未调用、也可能
            # 记账没落），前端据此显示「—」而不是假 0（2026-12-20）。
            "has_data": len(data) > 0,
            "request_count": sum(int(d.get("request_count") or 0) for d in data),
            "total_tokens": sum(int(d.get("total_tokens") or 0) for d in data),
        }

    @classmethod
    async def get_usage_by_date(cls, db, target_date: str) -> List[Dict]:
        """获取指定日期所有模型的用量汇总"""
        await cls._ensure_provider_column(db)
        cursor = await db.execute(
            "SELECT date_utc, model_name, request_count, input_cached, input_uncached, output_tokens, "
            "COALESCE(provider_name, ''), COALESCE(updated_at, '') FROM llm_token_logs WHERE date_utc=?",
            (target_date,)
        )
        rows = await cursor.fetchall()
        lookup = cls._build_provider_lookup()

        return [{
            "date_utc": r[0],
            "model_name": r[1],
            "provider_name": cls.resolve_provider_name(r[1], r[6], lookup=lookup),
            "request_count": r[2],
            "total_tokens": r[3] + r[4] + r[5],
            "cached_tokens": r[3],
            "input_cached": r[3],
            "input_uncached": r[4],
            "output_tokens": r[5],
            "last_used_at": r[7] or "",
            "cache_hit_ratio": f"{(r[3] / max(1, r[3] + r[4]) * 100):.1f}%"
        } for r in rows]

    @classmethod
    async def get_history_model_details(cls, db, days: int = 7, model_name: str = None) -> List[Dict]:
        """
        获取近 N 天（北京时间）按日期+模型展开的明细，用于「未选中单日」时展示全部模型的表格。
        仅返回有记录的行（cursor 无数据即跳过），按日期升序、模型名升序。
        若指定 model_name 则仅返回该模型。
        """
        await cls._ensure_provider_column(db)
        beijing_now = datetime.now(TZ_BEIJING)
        start_date = (beijing_now - timedelta(days=days - 1)).strftime("%Y-%m-%d")
        if model_name:
            cursor = await db.execute(
                """SELECT date_utc, model_name, request_count, input_cached, input_uncached, output_tokens,
                          COALESCE(provider_name, ''), COALESCE(updated_at, '')
                   FROM llm_token_logs
                   WHERE date_utc >= ? AND model_name = ?
                   ORDER BY date_utc ASC, model_name ASC""",
                (start_date, model_name)
            )
        else:
            cursor = await db.execute(
                """SELECT date_utc, model_name, request_count, input_cached, input_uncached, output_tokens,
                          COALESCE(provider_name, ''), COALESCE(updated_at, '')
                   FROM llm_token_logs
                   WHERE date_utc >= ?
                   ORDER BY date_utc ASC, model_name ASC""",
                (start_date,)
            )
        rows = await cursor.fetchall()
        lookup = cls._build_provider_lookup()
        return [{
            "date_utc": r[0],
            "model_name": r[1],
            "provider_name": cls.resolve_provider_name(r[1], r[6], lookup=lookup),
            "request_count": r[2],
            "total_tokens": (r[3] or 0) + (r[4] or 0) + (r[5] or 0),
            "cached_tokens": r[3] or 0,
            "input_cached": r[3] or 0,
            "input_uncached": r[4] or 0,
            "output_tokens": r[5] or 0,
            "last_used_at": r[7] or "",
            "cache_hit_ratio": f"{((r[3] or 0) / max(1, (r[3] or 0) + (r[4] or 0)) * 100):.1f}%"
        } for r in rows]

    @classmethod
    async def get_history_usage(cls, db, days: int = 7, model_name: str = None) -> List[Dict]:
        """
        获取近 N 天（北京时间）每日 Token 用量汇总，用于趋势柱状图。
        返回按日期升序排列的列表，每项包含当日所有模型的聚合数据。
        若指定 model_name，则仅统计该模型。
        """
        beijing_now = datetime.now(TZ_BEIJING)
        start_date = (beijing_now - timedelta(days=days - 1)).strftime("%Y-%m-%d")

        if model_name:
            cursor = await db.execute(
                """SELECT date_utc,
                          SUM(request_count) as request_count,
                          SUM(input_cached) as input_cached,
                          SUM(input_uncached) as input_uncached,
                          SUM(output_tokens) as output_tokens
                   FROM llm_token_logs
                   WHERE date_utc >= ? AND model_name = ?
                   GROUP BY date_utc
                   ORDER BY date_utc ASC""",
                (start_date, model_name)
            )
        else:
            cursor = await db.execute(
                """SELECT date_utc,
                          SUM(request_count) as request_count,
                          SUM(input_cached) as input_cached,
                          SUM(input_uncached) as input_uncached,
                          SUM(output_tokens) as output_tokens
                   FROM llm_token_logs
                   WHERE date_utc >= ?
                   GROUP BY date_utc
                   ORDER BY date_utc ASC""",
                (start_date,)
            )
        rows = await cursor.fetchall()

        # 构建完整日期序列（含无数据日期填 0）
        result = []
        for i in range(days):
            d = (beijing_now - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
            result.append({
                "date": d,
                "request_count": 0,
                "input_cached": 0,
                "input_uncached": 0,
                "output_tokens": 0,
                "total_tokens": 0,
            })

        # 填充实际数据
        date_map = {r[0]: r for r in rows}
        for item in result:
            row = date_map.get(item["date"])
            if row:
                item["request_count"] = row[1] or 0
                item["input_cached"] = row[2] or 0
                item["input_uncached"] = row[3] or 0
                item["output_tokens"] = row[4] or 0
                item["total_tokens"] = (row[2] or 0) + (row[3] or 0) + (row[4] or 0)

        return result
