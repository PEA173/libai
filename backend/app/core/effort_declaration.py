"""档位（reasoning effort）声明层 —— T-252 第一步。

把「这个模型能调哪些档位 / 每个档位实际发出什么 wire 值 / 声明的默认档位 /
关闭时怎么表达」从协议实现里搬出来，成为一个可查表、可测试的单一真源。

本步只把两件事接进协议层（llm_helper._normalize_reasoning_effort）：
1. 档位到 wire 值的映射（原来是 value == "max" and provider != "deepseek" 的
   provider 硬编码，T-237 F5）；
2. 非法档位的 logger.warning。

3 个注入点（llm_helper:3223 / :3346 / :3638）与两个开关点（:3238 / :3651）本步一行未动：
「默认 = 不发任何思考参数」要靠 toggle_style 统一 else 分支，第二步再做。

T-355 复核结论（docs/T-355-思考强度界限.md）：本层只决定「档位能不能发、发什么 wire 值」，
**不决定思考量** —— 实测 low/high 的 reasoning_tokens 区间重叠，真正生效的是
chat_template_kwargs.thinking 这个二值开关。所以这里的档位值不得被解释成"预算"，
也不要据此在别处宣称"档位越高想得越久"。

四级来源（T-237 第4节，查不到就写「无」，绝不猜一个合理值）：
    1. model_config.json 的 reasoningEfforts（运行时唯一真源）
    2. 目录下发的 reasoning_efforts（本仓库该数据与 1 同源，见 api/ai.py:1073，
       故这一层今天是空注册表，只留接入点）
    3. 内置家族表（保守：只有确定接受 low/medium/high 的三家）
    4. 无 —— supported 为空，表示「该模型不能调强度」，不是「用默认」
"""

from __future__ import annotations

import logging

LOGGER = logging.getLogger(__name__)

# 内部档位（顺序即强弱顺序）。off 不是档位，是「关闭」。
EFFORT_LEVELS = ("low", "medium", "high", "max")
# 「不发送档位」时关闭思考的表达方式（用户拍板的四值域）。
TOGGLE_OMIT = "omit"
TOGGLE_DISABLED = "disabled"
TOGGLE_CHAT_TEMPLATE_THINKING_FALSE = "chat_template_thinking_false"
TOGGLE_ENABLE_THINKING_FALSE = "enable_thinking_false"
TOGGLE_STYLES = (
    TOGGLE_OMIT,
    TOGGLE_DISABLED,
    TOGGLE_CHAT_TEMPLATE_THINKING_FALSE,
    TOGGLE_ENABLE_THINKING_FALSE,
)

# ── 内置家族表（第三级来源）─────────────────────────────────────────────
# 只登记确定接受 low/medium/high 的家族，与前端
# ui-frontend/src/lib/effortSupport.ts:44-48 的 FAMILY_EFFORTS 同口径：
# 不在表里的家族（含 custom / openai / 未知供应商）一律给空集 —— 宁可「自动」不出现，
# 也不发一个服务商可能拒收的值（T-237 F3：chat_template_kwargs 对所有 19 家无差别下发，
# 但「我们发了」不等于「对方收了」）。
FAMILY_EFFORTS = {
    "deepseek": ("low", "medium", "high"),
    "nvidia": ("low", "medium", "high"),
    "agnes": ("low", "medium", "high"),
}

# ── max 的 wire 映射（原 llm_helper.py:711 的 provider 特判搬到这里）──────────
# 只有官方 DeepSeek 路由被当作「wire 上原样接受 max」。
MAX_NATIVE_PROVIDERS = ("deepseek",)
# 非原生路由的历史降级目标；只有它在声明集内时才合法（见 map_effort_to_wire）。
MAX_WIRE_FALLBACK = "high"

# 第二级（目录）来源：目前为空注册表，等目录数据接入后填充。
_CATALOG_DECLARATIONS: dict = {}


def _provider_key(provider: str) -> str:
    return str(provider or "").strip().lower()


def _sanitize_levels(raw) -> list:
    """合法档位、保序（按 EFFORT_LEVELS）、去重；off / 未知值一律丢弃。"""
    if not isinstance(raw, (list, tuple, set)):
        return []
    seen = set()
    for item in raw:
        value = str(item or "").strip().lower()
        if value in EFFORT_LEVELS:
            seen.add(value)
    return [level for level in EFFORT_LEVELS if level in seen]


def family_efforts(provider: str) -> list:
    """家族表查询（大小写不敏感；支持 agnes-2.5 这类带后缀的写法）。"""
    key = _provider_key(provider)
    if not key:
        return []
    for family, levels in FAMILY_EFFORTS.items():
        if key == family or key.startswith(family + "-") or key.startswith(family + "_"):
            return list(levels)
    return []


def register_catalog_declaration(model_id: str, provider: str, efforts, default: str = "") -> None:
    """登记第二级（目录）来源。provider 传空串表示「任何 provider 都适用」。"""
    _CATALOG_DECLARATIONS[(str(model_id or "").strip(), _provider_key(provider))] = {
        "efforts": _sanitize_levels(efforts),
        "default": str(default or "").strip().lower(),
    }


def clear_catalog_declarations() -> None:
    _CATALOG_DECLARATIONS.clear()


def _catalog_lookup(model_id: str, provider: str):
    key = str(model_id or "").strip()
    if not key:
        return None
    for candidate in ((key, _provider_key(provider)), (key, "")):
        found = _CATALOG_DECLARATIONS.get(candidate)
        if found:
            return found
    return None


def _model_config_entry(model_id: str, provider: str):
    """按 id / modelId / name 三别名匹配 model_config 条目（provider 命中优先）。"""
    key = str(model_id or "").strip()
    if not key:
        return None
    from app.core import llm_helper  # 延迟导入：llm_helper 反向依赖本模块

    try:
        config = llm_helper.load_model_config()
    except Exception as exc:  # 配置不可读 → 按「未声明」处理，绝不回退到全集
        LOGGER.warning("[EffortDeclaration] 读取模型配置失败，按未声明处理: %s", exc)
        return None
    first = None
    for entry in config.get("models", []) or []:
        if not isinstance(entry, dict):
            continue
        aliases = {
            str(entry.get("modelId") or ""),
            str(entry.get("id") or ""),
            str(entry.get("name") or ""),
        }
        if key not in aliases:
            continue
        if provider and str(entry.get("provider") or "").strip().lower() == _provider_key(provider):
            return entry
        if first is None:
            first = entry
    return first


def toggle_style_for(provider: str) -> str:
    """「不发档位」时该怎么表达关闭思考（第二步改 else 分支的唯一依据）。

    现状（T-237 F2/F3）：19 个 OpenAI 兼容 provider 的 else 分支无条件下发
    chat_template_kwargs={"thinking": false}；anthropic / google / ollama 没有这个字段。
    """
    key = _provider_key(provider)
    if key in ("anthropic", "google", "ollama", "local"):
        return TOGGLE_OMIT
    from app.core import llm_helper  # 延迟导入，避免与本模块形成导入环

    if key in llm_helper.OPENAI_COMPATIBLE_PROVIDERS:
        return TOGGLE_CHAT_TEMPLATE_THINKING_FALSE
    # 当前 call_llm 没有分支的 provider（直接 400）：什么都不发。
    return TOGGLE_OMIT


def map_effort_to_wire(value: str, supported, provider: str) -> str:
    """内部档位 → wire 值；空串 = 不发。

    supported 是唯一门禁：不在声明集内的值一律不出线。max 的三条去向：
    1. 原生 max 路由（deepseek）→ 原样 max；
    2. 其它路由且 high 在声明集内 → 沿历史降级到 high（值仍在声明集内，合法）；
    3. 其它路由且 high 不在声明集内 → 原样 max，绝不跨界发声明外的值
       （T-237 F5：agnes-2.5-flash 只声明 max，过去却发出 high）。
    """
    level = str(value or "").strip().lower()
    if not level or level == "off":
        return ""
    allowed = _sanitize_levels(supported)
    if level not in allowed:
        return ""
    if level != "max":
        return level
    if _provider_key(provider) in MAX_NATIVE_PROVIDERS:
        return "max"
    if MAX_WIRE_FALLBACK in allowed:
        return MAX_WIRE_FALLBACK
    return "max"


def _build(model_id: str, provider: str, supported, default: str, source: str, note: str) -> dict:
    levels = _sanitize_levels(supported)
    wire = {}
    for level in levels:
        mapped = map_effort_to_wire(level, levels, provider)
        wire[level] = mapped or None
    default_level = str(default or "").strip().lower()
    return {
        "model_id": str(model_id or ""),
        "provider": _provider_key(provider),
        "supported": levels,
        "wire": wire,
        "default": default_level if default_level in levels else "",
        "toggle_style": toggle_style_for(provider),
        "source": source,
        "note": note,
    }


def resolve_effort_declaration(model_id: str, provider: str = "") -> dict:
    """按 T-237 第4节的四级顺序解析一个模型的档位声明。

    返回 supported / wire / default / toggle_style / source（另附 model_id / provider / note）：
    - supported：可选档位列表；空列表 = 该模型不能调强度（source 为 none），不是「用默认」；
    - wire：内部档位到实际发出的字符串（None = 该档不发）；
    - default：声明方建议的默认档位（空串 = 未声明）。本步不参与发送决策 ——
      「默认」的语义仍是不发任何思考参数（用户红线，第二步在注入点落实）；
    - toggle_style：关闭思考的表达方式，值域见 TOGGLE_STYLES；
    - source：model / catalog / family / none，即这条声明从哪来。
    """
    entry = _model_config_entry(model_id, provider)
    if entry is not None:
        from app.core import llm_helper

        declared = llm_helper.get_model_reasoning_efforts(entry)
        if declared:
            return _build(
                model_id,
                provider,
                declared,
                entry.get("defaultReasoningEffort") or "",
                "model",
                "model_config.reasoningEfforts",
            )

    catalog = _catalog_lookup(model_id, provider)
    if catalog and catalog.get("efforts"):
        return _build(
            model_id,
            provider,
            catalog["efforts"],
            catalog.get("default") or "",
            "catalog",
            "目录下发的 reasoning_efforts",
        )

    family = family_efforts(provider)
    if family:
        return _build(model_id, provider, family, "", "family", "内置家族表（确定接受 low/medium/high）")

    return _build(model_id, provider, [], "", "none", "四级都没查到：该模型不能调强度")


def declaration_supports_efforts(declaration) -> bool:
    """调用方判断「这个模型能不能调强度」的唯一入口（False 表示界面只给「默认」）。"""
    if not isinstance(declaration, dict):
        return False
    return bool(declaration.get("supported"))
