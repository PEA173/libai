"""供应商目录（后端唯一真源 · T-121）。

背景
----
设置 → 模型管理里的「供应商」下拉，与后端装配请求时用的默认地址，过去分散在两处：
前端 ui-frontend/src/data/providerPresets.ts（32 家）与
app/core/llm_helper.py 的 PROVIDER_BASE_URLS（30 家），两边只重叠 21 家。
本文件把「供应商是谁、地址是什么、密钥变量叫什么」收拢成一份目录，
llm_helper.PROVIDER_BASE_URLS 与 llm_helper._ENV_KEY_MAP 都由这里派生
（见 derived_provider_base_urls / derived_env_key_map），以后只改这一处。

分层（关键：手改字段必须活得过自动同步）
--------------------------------------
每家分两层，谁负责什么写死在结构里，不靠注释约定：

  upstream   可同步字段的基线（将来由上游模型目录 T-123 自动刷新）
             api  单个基础地址     env  密钥环境变量名
             npm  上游 SDK 包名   doc  官方文档页
             空串 = 本仓库不提供基线，等同步结果填。

  overlay    我们人工维护的覆盖层（随仓库走、可评审、同步永不覆盖）
             zh_name / category / base_urls / requires_key / notes

合并规则（T-123 同步时按这条实现）：
  · overlay.base_urls 非空 ⇒ 一律用它（人工校正或国内外双站，上游只有一个地址给不了）；
  · overlay.base_urls 为空 ⇒ 用 upstream.api 兜底；
  · 上游新增的供应商只补进来并标「待补中文名 / 待定地区」，不猜；
  · 上游删掉的只做标记，不删条目——删了会让正在用它的模型配置失效。

字段（对外暴露的扁平视图，供前端下拉与旧代码使用）
--------------------------------------------------
id            稳定标识，与模型配置里的 provider 字段一致
name          显示名（中文优先，来自 overlay.zh_name）
category      国内 / 国外 / 本地 / 聚合 / 自建（五种，见 ALLOWED_CATEGORIES）
base_urls     {"cn" | "intl" | "local": "https://..."} —— 只写真实存在的地址，
              单一地址的供应商就只写一个键，绝不为了"对称"编第二个
requires_key  是否需要 API Key（本地/自建可为 False）
key_env       环境变量名（= upstream.env，只此一份，_ENV_KEY_MAP 由它派生）
docs_url      官方文档页（= upstream.doc），供人工复核地址
aliases       历史 id 别名（模型配置里可能出现的旧写法），派生表里展开成同样的值

地址纪律（硬要求）
------------------
* 只写官方文档/官方 SDK 源码里真有的地址；核实不到就只留一个地址。
* 本文件是叶子模块：不 import 任何 app 内模块，任何层都能安全 import。
* 不上游整包抄数据（models.dev 那份 5.9MB 只该进运行时缓存，不进仓库）。

地区偏好解析规则（resolve_base_url）
-----------------------------------
preference = cn      有 cn 用 cn；没有就用 intl
preference = intl    有 intl 用 intl；没有就用 cn
preference = auto    先按本机区域推断（detect_local_region）：
                       1) 显式设置了 PROVIDER_REGION_DETECTED=cn|intl 就用它；
                       2) 否则 locale（LANG/LC_ALL/LANGUAGE 以 zh 开头）→ cn；
                       3) 否则系统时区本地时间相对 UTC 的偏移落在 +08:00 → cn；
                       4) 兜底 intl。
                     推断出的区域有地址就用它，没有就退回另一个区（永不失效）。
单地址供应商      → 任何偏好都返回同一个地址（不许编第二个）。
local 键          → 本地/自建类永远用它，不参与地区选择。
用户手填 baseUrl  → effective_base_url() 直接返回用户值，地区偏好不覆盖。

派生表用的固定地址
------------------
derived_provider_base_urls() 取「国内站优先」（cn → intl → local → api），
与改造前的表逐项一致，且不随运行机器的区域漂移；地区偏好只作用于
resolve_base_url / effective_base_url 这两条请求期路径。
"""

from __future__ import annotations

import os
import re
import time
from urllib.parse import urlsplit, urlunsplit
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

# 目录只允许这五种分类（测试 g 会逐项断言）
ALLOWED_CATEGORIES: Tuple[str, ...] = ("国内", "国外", "本地", "聚合", "自建")

# overlay.base_urls 允许的键：中国大陆站 / 国际站 / 本地自建
ALLOWED_URL_KEYS: Tuple[str, ...] = ("cn", "intl", "local")

# 内部兜底键：overlay 没写地址时，upstream.api 以单地址形式出现
UPSTREAM_URL_KEY: str = "api"

# 地区偏好取值
ALLOWED_PREFERENCES: Tuple[str, ...] = ("auto", "cn", "intl")

DEFAULT_REGION_PREFERENCE: str = "auto"


@dataclass(frozen=True)
class UpstreamFields:
    """可同步字段（上游模型目录写完就地覆盖，不动 overlay）。"""

    api: str = ""
    env: str = ""
    npm: str = ""
    doc: str = ""


@dataclass(frozen=True)
class OverlayFields:
    """人工覆盖层（同步永不覆盖）。"""

    zh_name: str = ""
    category: str = ""
    base_urls: Mapping[str, str] = field(default_factory=dict)
    requires_key: bool = True
    notes: str = ""
    # 自建端点：目录里有"建议地址"，但后端兜底表必须留空——地址只能由用户填，
    # 缺了就报错（不能让请求静默发到别人家的服务上）。
    requires_user_address: bool = False


@dataclass(frozen=True)
class ProviderEntry:
    """目录里的一家供应商（不可变，避免被运行期改写）。"""

    id: str
    upstream: UpstreamFields
    overlay: OverlayFields
    aliases: Sequence[str] = field(default_factory=tuple)

    # ---------------------------------------------------------- 扁平视图
    @property
    def name(self) -> str:
        return self.overlay.zh_name

    @property
    def category(self) -> str:
        return self.overlay.category

    @property
    def requires_key(self) -> bool:
        return self.overlay.requires_key

    @property
    def key_env(self) -> str:
        """密钥变量名：只有 upstream.env 一处真源（overlay 不另抄）。"""
        return (self.upstream.env or "").strip()

    @property
    def docs_url(self) -> str:
        return (self.upstream.doc or "").strip()

    @property
    def base_urls(self) -> Dict[str, str]:
        """扁平地址视图：overlay 有就只用 overlay，否则退上游单地址。"""
        overlay = {k: v for k, v in (self.overlay.base_urls or {}).items() if (v or "").strip()}
        if overlay:
            return dict(overlay)
        api = (self.upstream.api or "").strip()
        return {UPSTREAM_URL_KEY: api} if api else {}

    @property
    def address_source(self) -> str:
        """当前地址来自哪一层：overlay（人工校正/双站）或 upstream（单地址兜底）。"""
        return "overlay" if any((v or "").strip() for v in (self.overlay.base_urls or {}).values()) else "upstream"

    # 便捷访问：单地址供应商取它唯一那条
    @property
    def single_base_url(self) -> str:
        for key in (*ALLOWED_URL_KEYS, UPSTREAM_URL_KEY):
            url = (self.base_urls.get(key) or "").strip()
            if url:
                return url
        return ""

    @property
    def all_ids(self) -> Tuple[str, ...]:
        return (self.id, *tuple(self.aliases))


def _p(
    pid: str,
    zh_name: str,
    category: str,
    requires_key: bool,
    env: str,
    doc: str,
    api: str = "",
    base_urls: Optional[Dict[str, str]] = None,
    aliases: Sequence[str] = (),
    notes: str = "",
    requires_user_address: bool = False,
) -> ProviderEntry:
    return ProviderEntry(
        id=pid,
        upstream=UpstreamFields(api=api, env=env, npm="", doc=doc),
        overlay=OverlayFields(
            zh_name=zh_name,
            category=category,
            base_urls=dict(base_urls or {}),
            requires_key=requires_key,
            notes=notes,
            requires_user_address=requires_user_address,
        ),
        aliases=tuple(aliases),
    )


# ==========================================================================
# 目录本体（顺序即下拉框展示顺序）
# ==========================================================================
PROVIDERS: Dict[str, ProviderEntry] = {}


def _register(*entries: ProviderEntry) -> None:
    for entry in entries:
        PROVIDERS[entry.id] = entry

_register(
    # -------------------------------------------- 国外（第一方模型厂商）
    _p(
        "openai", "OpenAI", "国外", True, "OPENAI_API_KEY",
        "https://platform.openai.com/docs/api-reference/introduction",
        api="https://api.openai.com/v1",
        notes="官方 openai-python SDK 默认 base_url 即此地址",
    ),
    _p(
        "anthropic", "Anthropic (Claude)", "国外", True, "ANTHROPIC_API_KEY",
        "https://docs.anthropic.com/en/api/openai-sdk",
        api="https://api.anthropic.com/v1",
        notes="官方 anthropic-sdk-python 源码里的默认 base_url",
    ),
    _p(
        "google", "Google Gemini", "国外", True, "GOOGLE_API_KEY",
        "https://ai.google.dev/gemini-api/docs/openai",
        api="https://generativelanguage.googleapis.com/v1beta",
        notes="Gemini 原生基址到 /v1beta；OpenAI 兼容层是在其后追加 /openai",
    ),
    _p(
        "mistral", "Mistral AI", "国外", True, "MISTRAL_API_KEY",
        "https://docs.mistral.ai/api/",
        api="https://api.mistral.ai/v1",
        notes="沿用改造前前后端一致值；官方站在本机网络不可达（DNS 被污染），未二次核实",
    ),
    _p(
        "xai", "xAI (Grok)", "国外", True, "XAI_API_KEY",
        "https://docs.x.ai/docs/api-reference",
        api="https://api.x.ai/v1",
        notes="官方 xai-sdk-python 源码：API 主机 api.x.ai（443）",
    ),
    _p(
        "cohere", "Cohere", "国外", True, "COHERE_API_KEY",
        "https://docs.cohere.com/docs/compatibility-api",
        base_urls={"intl": "https://api.cohere.com/compatibility/v1"},
        notes="人工校正：目录给的是 OpenAI 兼容层基址（官方文档原样出现），旧表的 /v1 不是兼容面",
    ),
    _p(
        "perplexity", "Perplexity", "国外", True, "PERPLEXITY_API_KEY",
        "https://docs.perplexity.ai/api-reference/chat-completions-post",
        api="https://api.perplexity.ai",
        notes="沿用改造前前后端一致值；官方站 DNS 被污染，未二次核实",
    ),
    # -------------------------------------------------------- 聚合平台
    _p(
        "openrouter", "OpenRouter", "聚合", True, "OPENROUTER_API_KEY",
        "https://openrouter.ai/docs/api-reference/overview",
        api="https://openrouter.ai/api/v1",
    ),
    _p(
        "together", "Together AI", "聚合", True, "TOGETHER_API_KEY",
        "https://docs.together.ai/docs/openai-api-compatibility",
        api="https://api.together.xyz/v1",
        notes="官方 together-python 常量里的 base_url",
    ),
    _p(
        "fireworks", "Fireworks AI", "聚合", True, "FIREWORKS_API_KEY",
        "https://docs.fireworks.ai/api-reference/introduction",
        api="https://api.fireworks.ai/inference/v1",
    ),
    _p(
        "cerebras", "Cerebras", "聚合", True, "CEREBRAS_API_KEY",
        "https://inference-docs.cerebras.ai/api-reference/chat-completions",
        api="https://api.cerebras.ai/v1",
    ),
    _p(
        "groq", "Groq", "聚合", True, "GROQ_API_KEY",
        "https://console.groq.com/docs/api-reference",
        api="https://api.groq.com/openai/v1",
        notes="官方 groq-python 用 api.groq.com 主机 + openai/v1 路径",
    ),
    _p(
        "deepinfra", "DeepInfra", "聚合", True, "DEEPINFRA_API_KEY",
        "https://deepinfra.com/docs/openai_api",
        api="https://api.deepinfra.com/v1/openai",
    ),
    _p(
        "cloudflare", "Cloudflare Workers AI", "聚合", True, "CLOUDFLARE_API_TOKEN",
        "https://developers.cloudflare.com/workers-ai/configuration/open-ai-compatibility/",
        api="https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1",
        notes="{account_id} 由用户替换成自己的账号 ID",
    ),
    _p(
        "ollama-cloud", "Ollama Cloud", "聚合", True, "OLLAMA_API_KEY",
        "https://docs.ollama.com/cloud",
        api="https://ollama.com/v1",
        notes="Ollama 官方云模型直连（OpenAI 兼容接口 https://ollama.com/v1，使用 OLLAMA_API_KEY 鉴权）",
    ),
    _p(
        "nvidia", "NVIDIA NIM", "聚合", True, "NVIDIA_API_KEY",
        "https://docs.api.nvidia.com/nim/reference/llm-apis",
        api="https://integrate.api.nvidia.com/v1",
    ),
    _p(
        "siliconflow", "硅基流动 SiliconFlow", "聚合", True, "SILICONFLOW_API_KEY",
        "https://docs.siliconflow.cn/cn/api-reference/chat-completions/chat-completions",
        base_urls={
            "cn": "https://api.siliconflow.cn/v1",
            "intl": "https://api.siliconflow.com/v1",
        },
        notes="官方中英文文档站各给一个域名（.cn / .com），确实是双站",
    ),
    # --------------------------------------------- 国内（第一方模型厂商）
    _p(
        "deepseek", "DeepSeek", "国内", True, "DEEPSEEK_API_KEY",
        "https://api-docs.deepseek.com/",
        api="https://api.deepseek.com/v1",
        notes="官方只有一个地址，无独立国际站",
    ),
    _p(
        "zhipu", "智谱 AI (GLM)", "国内", True, "ZHIPU_API_KEY",
        "https://docs.bigmodel.cn/cn/guide/develop/http/introduction",
        base_urls={
            "cn": "https://open.bigmodel.cn/api/paas/v4",
            "intl": "https://api.z.ai/api/paas/v4",
        },
        notes="国内站 open.bigmodel.cn，国际站 z.ai（两份官方文档各自给出）",
    ),
    _p(
        "kimi", "月之暗面 Kimi", "国内", True, "MOONSHOT_API_KEY",
        "https://platform.kimi.com/docs/api/overview",
        base_urls={
            "cn": "https://api.moonshot.cn/v1",
            "intl": "https://api.moonshot.ai/v1",
        },
        aliases=("moonshot",),
        notes="国内 .cn、国际 .ai，两个域名都在官方文档里",
    ),
    _p(
        "qianwen", "阿里通义千问", "国内", True, "DASHSCOPE_API_KEY",
        "https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope",
        base_urls={
            "cn": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "intl": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
        },
        notes="阿里云百炼国内站 dashscope，国际站 dashscope-intl",
    ),
    _p(
        "doubao", "字节豆包 (方舟)", "国内", True, "ARK_API_KEY",
        "https://www.volcengine.com/docs/82379/1298454",
        api="https://ark.cn-beijing.volces.com/api/v3",
        notes="方舟只给一个北京地域地址；BytePlus ModelArk 是另一家平台，不混写",
    ),
    _p(
        "minimax", "MiniMax 名之梦", "国内", True, "MINIMAX_API_KEY",
        "https://platform.minimaxi.com/document/guides/chat-model/V2",
        api="https://api.minimax.chat/v1",
        notes="api.minimax.chat / .io / .minimaxi.com 三个主机都活着，但没能从官方文档一手确认哪个是国际站，故只留一个",
    ),
    _p(
        "stepfun", "阶跃星辰 StepFun", "国内", True, "STEPFUN_API_KEY",
        "https://platform.stepfun.com/docs",
        api="https://api.stepfun.com/v1",
        notes="主机由官方接口 401 回包佐证；文档站是 SPA，未能抓正文",
    ),
    _p(
        "baidu", "百度千帆 (文心)", "国内", True, "WENXIN_API_KEY",
        "https://cloud.baidu.com/doc/qianfan-api/s/3m7of64lb",
        base_urls={"cn": "https://qianfan.baidubce.com/v2"},
        aliases=("wenxin",),
        notes="人工校正：qianfan v2 才是 OpenAI 兼容面（旧表的 aip.baidubce.com RPC 路径不对齐本客户端的 /chat/completions 调用）",
    ),
    _p(
        "tencent", "腾讯混元", "国内", True, "HUNYUAN_API_KEY",
        "https://cloud.tencent.com/document/product/1729/111007",
        api="https://api.hunyuan.cloud.tencent.com/v1",
        aliases=("hunyuan",),
    ),
    _p(
        "iflytek", "讯飞星火", "国内", True, "IFLYTEK_API_KEY",
        "https://www.xfyun.cn/doc/spark/HTTP%E8%B0%83%E7%94%A8%E6%96%87%E6%A1%A3.html",
        api="https://spark-api-open.xf-yun.com/v1",
    ),
    # 01-ai（零一万物）官方 API 已永久停服（2026-11 实测 HTTP 410 model_service_closed），已从新建目录移除
    _p(
        "baichuan", "百川智能", "国内", True, "BAICHUAN_API_KEY",
        "https://platform.baichuan-ai.com/docs/api",
        api="https://api.baichuan-ai.com/v1",
    ),
    _p(
        "mimo", "小米 MiMo", "国内", True, "MIMO_API_KEY",
        "https://platform.xiaomimimo.com/",
        api="https://token-plan-cn.xiaomimimo.com/v1",
    ),
    _p(
        "meituan", "美团 LongCat", "国内", True, "LONGCAT_API_KEY",
        "https://longcat.chat/platform/docs",
        api="https://api.longcat.chat/openai",
        notes="官方文档给的 OpenAI 兼容面是 /openai（不是 /v1）",
    ),
    _p(
        "agnes", "Agnes AI", "国内", True, "AGNES_API_KEY",
        "https://agnes-ai.cn/",
        api="https://api.agnes-ai.cn/v1",
        notes="我们自己在用的供应商；地址由本机模型配置与官方站点共同佐证",
    ),
    # ---------------------------------------------------------- 本地部署
    _p(
        "ollama", "Ollama (本地)", "本地", False, "OLLAMA_API_KEY",
        "https://docs.ollama.com/api",
        base_urls={"local": "http://127.0.0.1:11434"},
        aliases=("local",),
        notes="Ollama 官方文档的默认监听地址；OpenAI 兼容层是 /v1，由 llm_helper 自行归一化",
    ),
    _p(
        # T-426：本机视觉引擎（llama-server，vision_engine.py 托管）在账本里的 provider id。
        # 模型行的路由串迁移成 local-engine 之后，目录必须认得它 —— 否则
        # 「配置里的 provider 都能在目录里解析」这条闸门会红，界面也拿不到展示名。
        "local-engine", "本地引擎", "本地", False, "",
        "https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md",
        base_urls={"local": "http://127.0.0.1:8090/v1"},
        aliases=("local_engine",),
        notes="本机 llama-server（由 backend/app/services/vision_engine.py 托管，T-276 起、T-370 归位）；"
              "回环端点，永远不需要密钥",
    ),
    _p(
        "lmstudio", "LM Studio (本地)", "本地", False, "",
        "https://lmstudio.ai/docs/app/api/endpoints/openai",
        base_urls={"local": "http://localhost:1234/v1"},
    ),
    _p(
        "llama_server", "llama.cpp server (本地)", "本地", False, "",
        "https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md",
        base_urls={"local": "http://127.0.0.1:8080"},
        notes="端口取本仓库 runtime_manager/llm_helper 的既有默认值 8080",
    ),
    # ---------------------------------------------------------- 自建端点
    _p(
        "custom", "自定义 OpenAI 兼容", "自建", False, "",
        "https://platform.openai.com/docs/api-reference",
        base_urls={"local": "https://api.openai.com/v1"},
        aliases=("openai_compatible",),
        notes="自建端点：目录里给的是建议默认值（OpenAI 官方兼容地址），后端兜底表仍留空，必须由用户填",
        requires_user_address=True,
    ),
)

# ==========================================================================
# 查询 / 解析
# ==========================================================================
def _alias_index() -> Dict[str, str]:
    """别名 → 规范 id（含规范 id 自身）。"""
    index: Dict[str, str] = {}
    for pid, entry in PROVIDERS.items():
        index[pid] = pid
        for alias in entry.aliases:
            index[alias] = pid
    return index


def get_provider(provider: str) -> Optional[ProviderEntry]:
    """按 id 或别名取目录条目；目录里没有就返回 None（不编默认值）。"""
    key = (provider or "").strip().lower()
    if not key:
        return None
    canonical = _alias_index().get(key)
    return PROVIDERS.get(canonical) if canonical else None


def iter_entries() -> List[ProviderEntry]:
    return list(PROVIDERS.values())


def detect_local_region() -> str:
    """本机区域推断（只给 auto 用，规则见模块文档）。"""
    explicit = (os.environ.get("PROVIDER_REGION_DETECTED") or "").strip().lower()
    if explicit in ("cn", "intl"):
        return explicit
    for var in ("LC_ALL", "LC_CTYPE", "LANG", "LANGUAGE"):
        if (os.environ.get(var) or "").strip().lower().startswith("zh"):
            return "cn"
    try:
        offset = -time.timezone if not time.daylight else -time.altzone
        if offset == 8 * 3600:
            return "cn"
    except Exception:  # noqa: BLE001 - 拿不到时区就按文档里的兜底走
        return "intl"
    return "intl"


def normalize_preference(preference: Optional[str] = None) -> str:
    """规范化地区偏好；空值读进程默认（PROVIDER_REGION_PREFERENCE，缺省 auto）。"""
    value = (preference or "").strip().lower()
    if not value:
        value = (os.environ.get("PROVIDER_REGION_PREFERENCE") or DEFAULT_REGION_PREFERENCE).strip().lower()
    return value if value in ALLOWED_PREFERENCES else DEFAULT_REGION_PREFERENCE


def resolve_base_url(provider: str, preference: Optional[str] = None) -> str:
    """按地区偏好给出该供应商的默认地址（规则见模块文档）。"""
    entry = get_provider(provider)
    if entry is None:
        return ""
    urls = entry.base_urls
    local = (urls.get("local") or "").strip()
    if local:
        return local
    cn = (urls.get("cn") or "").strip()
    intl = (urls.get("intl") or "").strip()
    if cn and intl:
        pref = normalize_preference(preference)
        if pref == "cn":
            return cn
        if pref == "intl":
            return intl
        return cn if detect_local_region() == "cn" else intl
    return cn or intl or (urls.get(UPSTREAM_URL_KEY) or "").strip()


def effective_base_url(
    model: Mapping[str, object],
    preference: Optional[str] = None,
    provider: Optional[str] = None,
) -> str:
    """请求期真正该用的地址：用户手填 baseUrl 优先，其次目录 + 地区偏好。

    与 llm_helper 既有装配顺序一致（m.get("baseUrl", PROVIDER_BASE_URLS.get(...))），
    只是把「目录默认值」换成可按地区解析的版本。
    """
    explicit = model.get("baseUrl") if isinstance(model, Mapping) else None
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    pid = provider or ((model.get("provider") if isinstance(model, Mapping) else "") or "")
    return resolve_base_url(str(pid), preference)


# 目录里官方端点本身就挂在根路径（/chat/completions 直接拼根）的 provider：
# 给它们补 /v1 反而拼错。其余云端 OpenAI 兼容端点根路径少 /v1 是旧配置
# 残留（如 nvidia 存成 https://integrate.api.nvidia.com），自动补齐。
_ROOT_ENDPOINT_PROVIDERS = frozenset({"perplexity"})
_VERSION_SEGMENT = re.compile(r"^v\d+(?:beta|alpha)?$", re.IGNORECASE)


def normalize_openai_base_url(base_url: str, provider: str = "") -> str:
    """OpenAI 兼容 baseUrl 归一化（直连 llm_helper 与 DSH 路由共用一份口径）。

    - 带全路径 ``.../chat/completions`` ⇒ 剥掉尾段只留 base（调用方再拼一次
      不会双拼）；剥完只剩根路径时**不**补 /v1（全路径已表明端点挂在根上）。
    - 根路径（无 path）少 /v1 ⇒ 补 /v1（perplexity 这类官方根端点除外）。
    - path 以 ``/api`` 结尾（openrouter 存成 .../api）⇒ 补 /v1。
    - 已带版本段（/v1、/v4、/v1beta、/api/v3、/compatible-mode/v1 等）或
      其它挂载路径（/openai、/v1/openai）⇒ 原样保留，只去尾斜杠。
    非 http(s) / 空串原样返回（去空白），不猜。
    """
    raw = str(base_url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return raw
    parts = urlsplit(raw)
    path = parts.path.rstrip("/")
    had_full_path = False
    while path.lower().endswith("/chat/completions"):
        path = path[: -len("/chat/completions")].rstrip("/")
        had_full_path = True
    pid = str(provider or "").strip().lower()
    entry = get_provider(pid) if pid else None
    canonical = entry.id if entry is not None else pid
    if not path:
        if not had_full_path and canonical not in _ROOT_ENDPOINT_PROVIDERS:
            path = "/v1"
    elif path.lower().endswith("/api"):
        path = path + "/v1"
    # 版本段 / 其它挂载路径：不增不减
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


def table_default_url(entry: ProviderEntry) -> str:
    """后端兜底表里的那个地址：国内站优先，不随运行机器区域漂移。

    自建端点（overlay.requires_user_address）返回空串——兜底表里它历史上就是空的，
    dsh_profile 等调用方靠这个空值判定「必须由用户填地址」。
    """
    if entry.overlay.requires_user_address:
        return ""
    urls = entry.base_urls
    for key in (*ALLOWED_URL_KEYS, UPSTREAM_URL_KEY):
        url = (urls.get(key) or "").strip()
        if url:
            return url
    return ""


def derived_provider_base_urls() -> Dict[str, str]:
    """provider（含别名）→ 默认地址：llm_helper.PROVIDER_BASE_URLS 的真源。"""
    table: Dict[str, str] = {}
    for entry in PROVIDERS.values():
        url = table_default_url(entry)
        for key in entry.all_ids:
            table[key] = url
    return table


def derived_env_key_map() -> Dict[str, str]:
    """provider（含别名）→ 环境变量名：llm_helper._ENV_KEY_MAP 的真源。"""
    table: Dict[str, str] = {}
    for entry in PROVIDERS.values():
        name = (entry.upstream.env or "").strip()
        if not name:
            continue
        for key in entry.all_ids:
            table[key] = name
    return table


def entry_payload(entry: ProviderEntry, preference: Optional[str] = None) -> Dict[str, object]:
    """单条目的对外视图：扁平字段（前端用）+ upstream/overlay 分层（同步用）。"""
    return {
        # ---- 扁平视图：前端下拉直接用，不必理解分层
        "id": entry.id,
        "name": entry.name,
        "category": entry.category,
        "base_urls": dict(entry.base_urls),
        "base_url": resolve_base_url(entry.id, preference),
        "requires_key": entry.requires_key,
        "key_env": entry.key_env,
        "docs_url": entry.docs_url,
        "aliases": list(entry.aliases),
        "address_source": entry.address_source,
        # ---- 分层视图：T-123 同步时只动 upstream，overlay 永不被覆盖
        "upstream": {
            "api": entry.upstream.api,
            "env": entry.upstream.env,
            "npm": entry.upstream.npm,
            "doc": entry.upstream.doc,
        },
        "overlay": {
            "zh_name": entry.overlay.zh_name,
            "category": entry.overlay.category,
            "base_urls": dict(entry.overlay.base_urls),
            "requires_key": entry.overlay.requires_key,
            "requires_user_address": entry.overlay.requires_user_address,
            "notes": entry.overlay.notes,
        },
    }


def catalog_payload(preference: Optional[str] = None) -> List[Dict[str, object]]:
    """对外端点用的整份目录（含按偏好解析出的 base_url）。"""
    pref = normalize_preference(preference)
    return [entry_payload(entry, pref) for entry in PROVIDERS.values()]
