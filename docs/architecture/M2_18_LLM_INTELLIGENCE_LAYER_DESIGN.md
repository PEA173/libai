# M2.18 LLM Intelligence Layer — 完整设计文档

> **状态**: Phase 7 — Architecture Frozen ✅  
> **冻结决策**: D1-D4, Q1-Q8  
> **生成时间**: 2026-08-06  
> **Self Review**: 2026-08-06 — PASSED (I-1, I-2 fixed)  
> **依赖**: M2.17 (Frozen), M2.16 (Frozen), M2.12 (Frozen)

---

## 1. 架构概述 (Architecture Overview)

### 1.1 设计目标

M2.18 在 M2.17 Pure Enhancement Layer 之上构建 **LLM 智能分析层**，通过引入大语言模型能力，为小说创作提供以下高级分析功能：

- **深度情感分析**: 超越规则匹配，理解复杂情感上下文
- **动机推理**: 基于角色背景和行为模式推断深层动机
- **冲突升级建议**: 生成符合角色性格的冲突发展路径
- **智能摘要**: 生成叙事连贯的故事总结与主题提取

### 1.2 核心设计原则

| 原则 | 说明 |
|------|------|
| **LLM 作为 Analyzer Plugin** | LLM 是分析器的增强插件，不是替代品；确定性分析器作为 Fallback |
| **读写分离边界** | LLM 层只能读取 World State，不能直接修改 |
| **多 Provider 抽象** | 支持 OpenAI、本地 Llama、通义千问等，通过统一 Adapter 接口 |
| **版本化 Prompt** | Prompt 模板语义化版本管理，支持 A/B 测试与回滚 |
| **Per-Novel 隔离** | 每个小说的 LLM 缓存独立，避免跨小说污染 |

### 1.3 分层架构图

```
┌─────────────────────────────────────────────────────────────────┐
│                        Frontend (React)                         │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │  M2.18 Intelligence Panel (WebSocket Progress Display)   │  │
│  └──────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
                              │ HTTP + WebSocket
┌─────────────────────────────────────────────────────────────────┐
│                      FastAPI Application                        │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │              M2.18 API Routes (api/routes.py)             │  │
│  └──────────────────────────────────────────────────────────┘  │
│                              │                                  │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │           LLM Orchestrator (Hybrid Orchestration)          │  │
│  │  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐       │  │
│  │  │  Context    │  │  Prompt     │  │  Result     │       │  │
│  │  │  Builder    │  │  Manager    │  │  Assembler  │       │  │
│  │  └─────────────┘  └─────────────┘  └─────────────┘       │  │
│  │  ┌─────────────────────────────────────────────────┐    │  │
│  │  │         Analyzer Plugins (LLM + Deterministic)     │    │  │
│  │  │  ┌─────────┐ ┌─────────┐ ┌─────────┐ ┌────────┐│    │  │
│  │  │  │ Emotion │ │Motivation│ │ Conflict│ │Summary ││    │  │
│  │  │  └─────────┘ └─────────┘ └─────────┘ └────────┘│    │  │
│  │  └─────────────────────────────────────────────────┘    │  │
│  └──────────────────────────────────────────────────────────┘  │
│                              │                                  │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │          Shared AI Infrastructure (llm/)                   │  │
│  │  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐       │  │
│  │  │  Adapter    │  │  Prompt     │  │  Cache      │       │  │
│  │  │  (Multi-    │  │  Resolver   │  │  (Per-Novel)│       │  │
│  │  │   Provider) │  │             │  │             │       │  │
│  │  └─────────────┘  └─────────────┘  └─────────────┘       │  │
│  │  ┌─────────────────────────────────────────────────┐    │  │
│  │  │         Evaluation Service (Two Phase)            │    │  │
│  │  └─────────────────────────────────────────────────┘    │  │
│  └──────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│                     Celery Task Queue                            │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │   Async LLM Job Pipeline (WebSocket Progress Push)       │  │
│  └──────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
                              │
┌─────────────────────────────────────────────────────────────────┐
│                    SQLite Per-Novel DB                           │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │   M2.17 Tables + M2.18 Cache Tables (llm_cache)          │  │
│  └──────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

---

## 2. 层级边界 (Layer Boundary)

### 2.1 目录结构

```
backend/app/
├── llm/                          # 共享 AI 基础设施 (D3.2)
│   ├── __init__.py
│   ├── adapter/
│   │   ├── __init__.py
│   │   ├── base.py              # LLMAdapter Protocol
│   │   ├── openai.py            # OpenAIAdapter
│   │   ├── local_model.py       # LocalLlamaAdapter
│   │   └── qwen.py              # QwenAdapter
│   ├── prompt/
│   │   ├── __init__.py
│   │   ├── resolver.py           # Prompt 版本解析器
│   │   └── versions/            # YAML 版本化 Prompt
│   │       ├── emotion/
│   │       │   └── v1.yaml
│   │       ├── motivation/
│   │       │   └── v1.yaml
│   │       ├── conflict/
│   │       │   └── v1.yaml
│   │       └── summary/
│   │           └── v1.yaml
│   ├── cache/
│   │   ├── __init__.py
│   │   └── llm_cache.py         # Per-Novel LLM 缓存
│   └── evaluation/
│       ├── __init__.py
│       └── validator.py          # 两阶段验证
│
├── services/
│   └── m2_18/                   # M2.18 领域层
│       ├── __init__.py
│       ├── orchestrator/
│       │   ├── __init__.py
│       │   ├── llm_orchestrator.py      # 主编排器
│       │   ├── context_builder.py      # 构建 IntelligenceContext
│       │   ├── prompt_manager.py        # Prompt 注入与管理
│       │   ├── evaluation_service.py   # 评估协调
│       │   └── result_assembler.py     # 结果组装
│       ├── analyzers/
│       │   ├── __init__.py
│       │   ├── base.py                  # IntelligenceAnalyzer Protocol
│       │   ├── emotion.py              # EmotionLLMAnalyzer + Fallback
│       │   ├── motivation.py          # MotivationLLMAnalyzer + Fallback
│       │   ├── conflict.py            # ConflictLLMAnalyzer + Fallback
│       │   └── summary.py             # SummaryLLMAnalyzer + Fallback
│       ├── models/
│       │   ├── __init__.py
│       │   ├── intelligence_context.py  # 输入契约
│       │   ├── intelligence_result.py  # 输出契约
│       │   └── enums.py               # 枚举定义
│       └── api/
│           ├── __init__.py
│           └── routes.py              # FastAPI 路由
│
└── vaults/{novel_id}/
    └── m2_18_cache.db            # Per-Novel LLM 缓存 DB
```

### 2.2 依赖规则

| 源层 | 目标层 | 允许操作 |
|------|--------|----------|
| `llm/adapter/` | 外部 LLM API | 调用 |
| `llm/prompt/` | 无 | 自包含 |
| `llm/cache/` | Per-Novel DB | 读写 |
| `llm/evaluation/` | 无 | 自包含 |
| `services/m2_18/orchestrator/` | `llm/`, `services/m2_17/`, `services/m2_16/` | 调用 |
| `services/m2_18/analyzers/` | `llm/adapter/`, `services/m2_17/` | 调用 |
| `services/m2_18/api/` | `services/m2_18/orchestrator/` | 调用 |
| `services/m2_17/` | `llm/` | 禁止反向依赖 |

### 2.3 M2.17 冻结边界

**M2.17 所有代码保持冻结状态**，M2.18 通过以下方式调用 M2.17：

1. **API Contract**: 通过 M2.17 暴露的 REST API 获取 Enhancement 结果
2. **Service Import**: 直接导入 `services.m2_17` 的确定性分析器作为 Fallback
3. **数据库读取**: 读取 M2.17 写入的 `enhancements` 表

---

## 3. IntelligenceContext 契约 (Input Contract)

### 3.1 数据模型

```python
# backend/app/services/m2_18/models/intelligence_context.py

from dataclasses import dataclass, field
from typing import Optional
from enum import Enum

class AnalysisFocus(Enum):
    CHARACTER = "character"
    SCENE = "scene"
    ARCS = "arcs"
    THEMES = "themes"

class AnalysisDepth(Enum):
    QUICK = "quick"           # 快速分析，低延迟
    STANDARD = "standard"     # 标准分析
    DEEP = "deep"             # 深度分析，高延迟

@dataclass
class WorldSnapshot:
    """M2.13 World State 快照"""
    characters: dict[str, dict]      # character_id -> attributes
    locations: dict[str, dict]
    events: list[dict]
    current_scene: Optional[dict] = None

@dataclass
class NarrativeContext:
    """M2.11 叙事上下文"""
    recent_events: list[dict]
    active_arcs: list[dict]
    tension_level: float  # 0.0 - 1.0

@dataclass
class EnhancementResult:
    """M2.17 增强分析结果"""
    emotion_scores: dict[str, float]
    motivation_chains: list[dict]
    conflict_predictions: list[dict]
    narrative_summary: Optional[dict]

@dataclass
class IntelligenceContext:
    """
    M2.18 LLM 分析器的独立输入契约
    
    包含 LLM 执行分析所需的全部上下文，
    但不直接引用 World State 对象（通过快照隔离）
    """
    # === M2.12-M2.17 上游数据 ===
    world_snapshot: WorldSnapshot
    causal_projection: Optional[dict]           # M2.10 因果投影
    narrative_context: NarrativeContext
    simulation_result: Optional[dict]          # M2.12 模拟结果
    narrative_result: Optional[dict] = field(     # Reserved Extension Point
        default=None,
        metadata={
            "status": "reserved",
            "source": "M2.11_future_integration",
            "note": "M2.11 currently does not expose narrative result through public API. This field MUST remain None until explicit M2.11 integration contract is introduced."
        }
    )
    enhancement_result: EnhancementResult
    
    # === M2.18 分析参数 ===
    target_characters: list[str]                # 目标角色 ID 列表
    analysis_focus: AnalysisFocus
    depth: AnalysisDepth = AnalysisDepth.STANDARD
    
    # === 元数据 ===
    novel_id: str
    timestamp: float
    request_id: str                            # 用于追踪与缓存
```

### 3.2 构建流程

```python
# backend/app/services/m2_18/orchestrator/context_builder.py

class ContextBuilder:
    """从各上游服务组装 IntelligenceContext"""
    
    async def build(
        self,
        novel_id: str,
        target_characters: list[str],
        focus: AnalysisFocus,
        depth: AnalysisDepth
    ) -> IntelligenceContext:
        # 1. 获取 World Snapshot (M2.13)
        world = await self.world_service.get_snapshot(novel_id)
        
        # 2. 获取 Causal Projection (M2.10)
        causal = await self.causal_service.get_projection(novel_id)
        
        # 3. 获取 Narrative Context (M2.11)
        narrative = await self.narrative_service.get_context(novel_id)
        
        # 4. 获取 Simulation Result (M2.12)
        simulation = await self.simulation_service.get_latest(novel_id)
        
        # 5. 获取 Enhancement Result (M2.17)
        enhancement = await self.enhancement_service.get_result(novel_id)
        
        return IntelligenceContext(
            world_snapshot=world,
            causal_projection=causal,
            narrative_context=narrative,
            simulation_result=simulation,
            narrative_result=None,  # M2.11 未直接暴露
            enhancement_result=enhancement,
            target_characters=target_characters,
            analysis_focus=focus,
            depth=depth,
            novel_id=novel_id,
            timestamp=time.time(),
            request_id=str(uuid4())
        )
```

---

## 4. IntelligenceResult 契约 (Output Contract)

### 4.1 数据模型

```python
# backend/app/services/m2_18/models/intelligence_result.py

from dataclasses import dataclass, field
from typing import Optional
from enum import Enum

class ValidationStatus(Enum):
    PASSED = "passed"
    WARNING = "warning"
    FAILED = "failed"

@dataclass
class StructuredIntelligence:
    """结构化分析输出"""
    # 情感分析增强
    emotion_deep_analysis: Optional[dict] = None
    # 动机推理增强
    motivation_deep_analysis: Optional[dict] = None
    # 冲突升级建议
    conflict_escalation_paths: Optional[list] = None
    # 智能摘要
    narrative_intelligent_summary: Optional[dict] = None

@dataclass
class EvaluationScores:
    """评估分数"""
    coherence: float = 0.0        # 连贯性 0-1
    hallucination: float = 0.0    # 幻觉检测 0-1 (低=好)
    relevance: float = 0.0        # 相关性 0-1
    consistency: float = 0.0      # 与 World State 一致性 0-1

@dataclass
class IntelligenceResult:
    """
    M2.18 LLM 分析器输出契约
    
    包含 LLM 原始输出、结构化结果、评估分数
    """
    # === 原始输出 ===
    raw_analysis: str
    
    # === 结构化输出 (Pydantic 验证后) ===
    structured_output: StructuredIntelligence
    
    # === 溯源信息 ===
    model_version: str              # 例如 "gpt-4-turbo-2024-04-09"
    prompt_version: str             # 例如 "emotion/v1"
    
    # === 评估结果 ===
    confidence_score: float        # LLM 自评置信度 0-1
    evaluation_scores: EvaluationScores
    validation_status: ValidationStatus
    validation_messages: list[str] = field(default_factory=list)
    
    # === 元数据 ===
    request_id: str
    processing_time_ms: int
    cache_hit: bool = False
```

### 4.2 验证流程

```python
# backend/app/llm/evaluation/validator.py

class TwoPhaseValidator:
    """
    两阶段验证 (Q3)
    
    Phase 1: Pydantic Schema 验证 (同步)
    Phase 2: 连贯性 + 幻觉检测 (异步，可缓存)
    """
    
    def validate_phase1(self, raw: str) -> StructuredIntelligence:
        """Phase 1: JSON 解析 + Pydantic 强校验"""
        try:
            data = json.loads(raw)
            return StructuredIntelligence(**data)
        except (json.JSONDecodeError, ValidationError) as e:
            raise IntelligenceValidationError(f"Phase 1 failed: {e}")
    
    async def validate_phase2(
        self,
        structured: StructuredIntelligence,
        context: IntelligenceContext
    ) -> EvaluationScores:
        """Phase 2: 连贯性 + 幻觉检测"""
        # 1. 连贯性检查
        coherence = await self._check_coherence(structured, context)
        
        # 2. 幻觉检测 (对比 World State)
        hallucination = await self._detect_hallucination(structured, context)
        
        # 3. 相关性评分
        relevance = await self._score_relevance(structured, context)
        
        # 4. 一致性检查
        consistency = await self._check_consistency(structured, context)
        
        return EvaluationScores(
            coherence=coherence,
            hallucination=hallucination,
            relevance=relevance,
            consistency=consistency
        )
```

---

## 5. LLM Adapter 设计 (Multi-Provider)

### 5.1 抽象接口

```python
# backend/app/llm/adapter/base.py

from typing import Protocol, runtime_checkable

@runtime_checkable
class LLMAdapter(Protocol):
    """LLM Provider 抽象接口 (D3.2)"""
    
    @property
    def model_name(self) -> str: ...
    
    @property
    def max_tokens(self) -> int: ...
    
    async def generate(
        self,
        prompt: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        response_format: Optional[dict] = None
    ) -> str:
        """同步生成（适用于短 Prompt）"""
        ...
    
    async def generate_stream(
        self,
        prompt: str,
        temperature: float = 0.7
    ) -> AsyncIterator[str]:
        """流式生成（适用于长文本）"""
        ...
    
    async def embed(self, text: str) -> list[float]:
        """获取嵌入向量（用于缓存相似度）"""
        ...
```

### 5.2 Provider 实现

```python
# backend/app/llm/adapter/openai.py

class OpenAIAdapter:
    """OpenAI API Adapter"""
    
    def __init__(self, api_key: str, model: str = "gpt-4-turbo"):
        self.client = AsyncOpenAI(api_key=api_key)
        self._model = model
    
    @property
    def model_name(self) -> str:
        return self._model
    
    async def generate(
        self,
        prompt: str,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        response_format: Optional[dict] = None
    ) -> str:
        response = await self.client.chat.completions.create(
            model=self._model,
            messages=[{"role": "user", "content": prompt}],
            temperature=temperature,
            max_tokens=max_tokens or 4096,
            response_format=response_format
        )
        return response.choices[0].message.content

# backend/app/llm/adapter/local_model.py

class LocalLlamaAdapter:
    """本地 Llama 模型 Adapter (通过 llama-cpp-python)"""
    
    def __init__(self, model_path: str, n_ctx: int = 4096):
        self.model = Llama(model_path=model_path, n_ctx=n_ctx)
    
    @property
    def model_name(self) -> str:
        return f"local-{Path(self.model_path).stem}"
    
    async def generate(self, prompt: str, **kwargs) -> str:
        # llama-cpp-python 是同步的，需要 run_in_executor
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: self.model(prompt, **kwargs)
        )
        return result["choices"][0]["text"]

# backend/app/llm/adapter/qwen.py

class QwenAdapter:
    """通义千问 Adapter (通过 DashScope SDK)"""
    
    def __init__(self, api_key: str, model: str = "qwen-turbo"):
        dashscope.api_key = api_key
        self._model = model
    
    async def generate(self, prompt: str, **kwargs) -> str:
        response = dashscope.Generation.call(
            model=self._model,
            prompt=prompt,
            **kwargs
        )
        return response.output.text
```

### 5.3 Adapter 工厂

```python
# backend/app/llm/adapter/__init__.py

class AdapterFactory:
    """根据配置创建 LLM Adapter"""
    
    _adapters: dict[str, type[LLMAdapter]] = {
        "openai": OpenAIAdapter,
        "local": LocalLlamaAdapter,
        "qwen": QwenAdapter,
    }
    
    @classmethod
    def create(cls, provider: str, **config) -> LLMAdapter:
        if provider not in cls._adapters:
            raise ValueError(f"Unknown provider: {provider}")
        return cls._adapters[provider](**config)
    
    @classmethod
    def register(cls, name: str, adapter_cls: type[LLMAdapter]):
        """注册自定义 Provider"""
        cls._adapters[name] = adapter_cls
```

---

## 6. Prompt 版本系统 (Versioned Prompt)

### 6.1 YAML Schema

```yaml
# backend/app/llm/prompt/versions/emotion/v1.yaml

name: "emotion_analyzer"
version: "1.0.0"
description: "深度情感分析 Prompt，基于角色上下文推断复杂情感状态"
model_requirements:
  min_context_length: 4096
  supports_json_mode: true

template: |
  你是一位专业的小说情感分析专家。基于以下小说上下文，分析目标角色的情感状态。
  
  ## 角色信息
  {{world_snapshot.characters[target_character]}}
  
  ## 近期事件
  {{narrative_context.recent_events}}
  
  ## M2.17 基础分析结果
  {{enhancement_result.emotion_scores}}
  
  ## 分析要求
  1. 识别表层情感与深层情感的差异
  2. 分析情感触发因素
  3. 预测情感发展趋势
  
  请以 JSON 格式输出：
  {
    "surface_emotions": [{"emotion": "...", "intensity": 0.8, "trigger": "..."}],
    "deep_emotions": [{"emotion": "...", "root_cause": "..."}],
    "trajectory": {"direction": "...", "confidence": 0.9}
  }

variables:
  - name: target_character
    type: string
    required: true
  - name: world_snapshot
    type: object
    required: true
  - name: narrative_context
    type: object
    required: true
  - name: enhancement_result
    type: object
    required: true

output_schema:
  type: object
  properties:
    surface_emotions:
      type: array
      items:
        type: object
        properties:
          emotion: {type: string}
          intensity: {type: number, minimum: 0, maximum: 1}
          trigger: {type: string}
    deep_emotions:
      type: array
      items:
        type: object
        properties:
          emotion: {type: string}
          root_cause: {type: string}
    trajectory:
      type: object
      properties:
        direction: {type: string}
        confidence: {type: number}
```

### 6.2 Prompt 解析器

```python
# backend/app/llm/prompt/resolver.py

class PromptResolver:
    """Prompt 版本解析器 (Q2)"""
    
    def __init__(self, versions_dir: Path):
        self.versions_dir = versions_dir
        self._cache: dict[str, dict] = {}
    
    def resolve(
        self,
        analyzer_type: str,
        version: str = "latest"
    ) -> str:
        """
        解析 Prompt 模板
        
        Args:
            analyzer_type: emotion | motivation | conflict | summary
            version: 语义化版本号或 "latest"
        """
        if version == "latest":
            version = self._find_latest_version(analyzer_type)
        
        cache_key = f"{analyzer_type}/{version}"
        if cache_key not in self._cache:
            prompt_path = self.versions_dir / analyzer_type / f"{version}.yaml"
            with open(prompt_path) as f:
                self._cache[cache_key] = yaml.safe_load(f)
        
        return self._cache[cache_key]["template"]
    
    def render(
        self,
        analyzer_type: str,
        context: dict,
        version: str = "latest"
    ) -> str:
        """渲染 Prompt 模板（注入变量）"""
        template_str = self.resolve(analyzer_type, version)
        template = Template(template_str)
        return template.render(**context)
    
    def _find_latest_version(self, analyzer_type: str) -> str:
        """查找最新版本"""
        type_dir = self.versions_dir / analyzer_type
        versions = [f.stem for f in type_dir.glob("v*.yaml")]
        return sorted(versions, key=Version)[-1]  # 语义化版本排序
```

---

## 7. 评估层 (Evaluation Layer)

### 7.1 两阶段验证流程

```
┌─────────────────────────────────────────────────────────────┐
│                    LLM Raw Response                         │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│              Phase 1: Pydantic Schema 验证                   │
│  • JSON 解析                                                │
│  • 类型检查                                                 │
│  • 必填字段验证                                             │
│  • 数值范围检查                                             │
└─────────────────────────────────────────────────────────────┘
                              │
                    ┌─────────┴─────────┐
                    │                   │
                成功                  失败
                    │                   │
                    ▼                   ▼
┌─────────────────────────┐   ┌─────────────────────────┐
│   Phase 2: 语义验证     │   │  返回 ValidationStatus   │
│  • 连贯性检查           │   │  = FAILED               │
│  • 幻觉检测             │   │  + 错误详情             │
│  • 相关性评分           │   └─────────────────────────┘
│  • 一致性检查           │
└─────────────────────────┘
                    │
        ┌───────────┼───────────┐
        │           │           │
    全部通过     部分失败     全部失败
        │           │           │
        ▼           ▼           ▼
   PASSED      WARNING       FAILED
```

### 7.2 幻觉检测策略

```python
# backend/app/llm/evaluation/validator.py (Phase 2 细节)

async def _detect_hallucination(
    self,
    structured: StructuredIntelligence,
    context: IntelligenceContext
) -> float:
    """
    幻觉检测：对比 LLM 输出与 World State
    
    返回 0-1 分数，0 = 无幻觉，1 = 严重幻觉
    """
    hallucination_scores = []
    
    # 1. 角色名称验证
    if hasattr(structured, 'emotion_deep_analysis'):
        for emotion in structured.emotion_deep_analysis.get('deep_emotions', []):
            # 检查引用的角色是否存在于 World State
            mentioned_chars = self._extract_character_refs(emotion)
            for char_id in mentioned_chars:
                if char_id not in context.world_snapshot.characters:
                    hallucination_scores.append(0.8)  # 高幻觉分
    
    # 2. 事件引用验证
    # 3. 属性一致性验证
    
    return sum(hallucination_scores) / max(len(hallucination_scores), 1)
```

---

## 8. 缓存策略 (Per-Novel LLM Cache)

### 8.1 缓存架构

```python
# backend/app/llm/cache/llm_cache.py

class LLMCache:
    """
    Per-Novel LLM 缓存 (Q4)
    
    缓存键 = hash(prompt + context_hash + model + prompt_version)
    TTL = 24h (可配置)
    World State 变更时失效
    """
    
    def __init__(self, db_path: Path):
        self.db = aiosqlite.connect(db_path)
        self._init_table()
    
    def _init_table(self):
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS llm_cache (
                cache_key TEXT PRIMARY KEY,
                prompt_hash TEXT NOT NULL,
                context_hash TEXT NOT NULL,
                model_version TEXT NOT NULL,
                prompt_version TEXT NOT NULL,
                response_raw TEXT NOT NULL,
                response_structured TEXT NOT NULL,
                evaluation_scores TEXT,
                created_at REAL NOT NULL,
                ttl INTEGER NOT NULL DEFAULT 86400,
                world_state_version INTEGER NOT NULL
            )
        """)
    
    async def get(
        self,
        prompt: str,
        context: IntelligenceContext,
        model: str,
        prompt_version: str
    ) -> Optional[IntelligenceResult]:
        """获取缓存"""
        cache_key = self._compute_key(prompt, context, model, prompt_version)
        
        # 检查 World State 版本
        current_wsv = await self._get_world_state_version(context.novel_id)
        
        row = await self.db.fetchone(
            """SELECT * FROM llm_cache 
               WHERE cache_key = ? AND world_state_version = ?
               AND (created_at + ttl) > ?""",
            (cache_key, current_wsv, time.time())
        )
        
        if row:
            return self._deserialize(row)
        return None
    
    async def set(
        self,
        prompt: str,
        context: IntelligenceContext,
        result: IntelligenceResult
    ):
        """写入缓存"""
        cache_key = self._compute_key(
            prompt, context, result.model_version, result.prompt_version
        )
        world_sv = await self._get_world_state_version(context.novel_id)
        
        await self.db.execute(
            """INSERT OR REPLACE INTO llm_cache 
               (cache_key, prompt_hash, context_hash, model_version,
                prompt_version, response_raw, response_structured,
                evaluation_scores, created_at, ttl, world_state_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (cache_key, ..., world_sv)
        )
    
    def _compute_key(
        self,
        prompt: str,
        context: IntelligenceContext,
        model: str,
        prompt_version: str
    ) -> str:
        """计算缓存键
        
        缓存键 = hash(novel_id + target_characters + focus + depth + model + prompt_version)
        确保任何变量变化都会产生新缓存
        """
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()[:16]
        context_hash = hashlib.sha256(
            f"{context.novel_id}:{context.target_characters}:{context.analysis_focus}:{context.depth.value}".encode()
        ).hexdigest()[:16]
        return f"{prompt_hash}:{context_hash}:{model}:{prompt_version}"
```

### 8.2 缓存失效规则

| 触发条件 | 失效范围 |
|----------|----------|
| World State 变更 (角色/地点/事件修改) | 该小说所有缓存 |
| Prompt 版本更新 | 对应 analyzer_type 的所有缓存 |
| TTL 过期 (默认 24h) | 过期条目 |
| 手动清除 (API 触发) | 指定 novel_id 的所有缓存 |

---

## 9. 异步管道 (Async Job Pipeline)

### 9.1 Celery 任务定义

```python
# backend/app/services/m2_18/orchestrator/tasks.py

from celery import Celery

celery_app = Celery('m2_18', broker='redis://localhost:6379/0')

@celery_app.task(bind=True, max_retries=3)
async def analyze_with_llm(
    self,
    novel_id: str,
    analyzer_type: str,
    context_dict: dict,
    prompt_version: str = "latest"
) -> dict:
    """
    LLM 异步分析任务
    
    通过 WebSocket 推送进度：
    - 0%: 任务开始
    - 20%: 缓存未命中，调用 LLM
    - 80%: LLM 返回，验证中
    - 100%: 完成
    """
    try:
        # 1. 构建 Context
        context = IntelligenceContext(**context_dict)
        
        # 2. 检查缓存
        cache = LLMCache(get_cache_db_path(novel_id))
        cached = await cache.get_prompt, context, ...)
        if cached:
            await _ws_push(novel_id, {"progress": 100, "cache_hit": True})
            return cached.to_dict()
        
        # 3. 调用 LLM
        await _ws_push(novel_id, {"progress": 20})
        adapter = AdapterFactory.create(get_provider_for_novel(novel_id))
        prompt = PromptResolver().render(analyzer_type, context.dict())
        raw = await adapter.generate(prompt, response_format={"type": "json_object"})
        
        # 4. 验证
        await _ws_push(novel_id, {"progress": 80})
        validator = TwoPhaseValidator()
        structured = validator.validate_phase1(raw)
        scores = await validator.validate_phase2(structured, context)
        
        # 5. 组装结果
        result = IntelligenceResult(
            raw_analysis=raw,
            structured_output=structured,
            model_version=adapter.model_name,
            prompt_version=prompt_version,
            confidence_score=...,  # 从 raw 提取
            evaluation_scores=scores,
            validation_status=_compute_status(scores),
            request_id=context.request_id,
            processing_time_ms=...
        )
        
        # 6. 写入缓存
        await cache.set(prompt, context, result)
        
        await _ws_push(novel_id, {"progress": 100, "cache_hit": False})
        return result.to_dict()
        
    except Exception as exc:
        await _ws_push(novel_id, {"progress": -1, "error": str(exc)})
        raise self.retry(exc=exc, countdown=60)
```

### 9.2 WebSocket 进度推送

```python
# backend/app/services/m2_18/api/websocket.py

class IntelligenceProgressManager:
    """WebSocket 进度推送管理器"""
    
    _connections: dict[str, WebSocket] = {}
    
    async def connect(self, novel_id: str, websocket: WebSocket):
        await websocket.accept()
        self._connections[novel_id] = websocket
    
    async def push_progress(self, novel_id: str, data: dict):
        if novel_id in self._connections:
            ws = self._connections[novel_id]
            await ws.send_json({
                "type": "m2_18_progress",
                "novel_id": novel_id,
                **data,
                "timestamp": time.time()
            })
```

---

## 10. Analyzer Plugin 契约

### 10.1 基础接口

```python
# backend/app/services/m2_18/analyzers/base.py

from typing import Protocol, runtime_checkable

@runtime_checkable
class IntelligenceAnalyzer(Protocol):
    """
    Analyzer Plugin 接口 (D3.1)
    
    每个分析器必须实现：
    1. 接受 IntelligenceContext
    2. 返回 StructuredIntelligence 子集
    3. 支持 LLM + Deterministic 双模式
    """
    
    analyzer_type: str  # "emotion" | "motivation" | "conflict" | "summary"
    
    async def analyze(
        self,
        context: IntelligenceContext,
        use_llm: bool = True
    ) -> IntelligenceResult:
        """
        执行分析
        
        Args:
            context: 输入上下文
            use_llm: 是否使用 LLM（False 则使用确定性 Fallback）
        """
        ...
    
    async def analyze_deterministic(
        self,
        context: IntelligenceContext
    ) -> IntelligenceResult:
        """确定性分析（Fallback 路径）"""
        ...
```

### 10.2 具体实现示例

```python
# backend/app/services/m2_18/analyzers/emotion.py

class EmotionLLMAnalyzer:
    """情感分析器：LLM + Deterministic Fallback"""
    
    analyzer_type = "emotion"
    
    def __init__(
        self,
        llm_adapter: LLMAdapter,
        prompt_resolver: PromptResolver,
        fallback: EmotionAnalyzerService  # M2.17 确定性分析器
    ):
        self.llm = llm_adapter
        self.prompts = prompt_resolver
        self.fallback = fallback
    
    async def analyze(
        self,
        context: IntelligenceContext,
        use_llm: bool = True
    ) -> IntelligenceResult:
        if not use_llm:
            return await self.analyze_deterministic(context)
        
        try:
            # 1. 渲染 Prompt
            prompt = self.prompts.render(
                "emotion",
                {
                    "target_character": context.target_characters[0],
                    "world_snapshot": context.world_snapshot.dict(),
                    "narrative_context": context.narrative_context.dict(),
                    "enhancement_result": context.enhancement_result.dict()
                }
            )
            
            # 2. 调用 LLM
            raw = await self.llm.generate(
                prompt,
                temperature=0.3,  # 情感分析需要低温度
                response_format={"type": "json_object"}
            )
            
            # 3. 验证
            structured = TwoPhaseValidator().validate_phase1(raw)
            scores = await TwoPhaseValidator().validate_phase2(structured, context)
            
            return IntelligenceResult(
                raw_analysis=raw,
                structured_output=StructuredIntelligence(emotion_deep_analysis=structured),
                model_version=self.llm.model_name,
                prompt_version="emotion/v1",
                confidence_score=structured.get("trajectory", {}).get("confidence", 0.5),
                evaluation_scores=scores,
                validation_status=_compute_status(scores),
                request_id=context.request_id,
                processing_time_ms=...
            )
            
        except Exception as e:
            # LLM 失败 → Fallback 到确定性分析
            logger.warning(f"LLM emotion analysis failed: {e}, using fallback")
            return await self.analyze_deterministic(context)
    
    async def analyze_deterministic(
        self,
        context: IntelligenceContext
    ) -> IntelligenceResult:
        """调用 M2.17 确定性分析器"""
        fallback_result = await self.fallback.analyze(
            novel_id=context.novel_id,
            character_id=context.target_characters[0],
            world_snapshot=context.world_snapshot
        )
        
        return IntelligenceResult(
            raw_analysis="",
            structured_output=StructuredIntelligence(
                emotion_deep_analysis={"fallback": fallback_result}
            ),
            model_version="m2_17_deterministic",
            prompt_version="n/a",
            confidence_score=0.5,
            evaluation_scores=EvaluationScores(coherence=1.0, hallucination=0.0),
            validation_status=ValidationStatus.PASSED,
            validation_messages=["Used deterministic fallback"],
            request_id=context.request_id,
            processing_time_ms=0
        )
```

---

## 11. API 契约

### 11.1 RESTful 端点

```python
# backend/app/services/m2_18/api/routes.py

from fastapi import APIRouter, WebSocket, HTTPException

router = APIRouter(prefix="/api/v1/m2-18", tags=["M2.18 Intelligence"])

@router.post("/novels/{novel_id}/analyze")
async def trigger_analysis(
    novel_id: str,
    request: AnalysisRequest
) -> AnalysisResponse:
    """
    触发 LLM 分析（异步）
    
    返回任务 ID，通过 WebSocket 获取进度
    """
    # 验证 novel_id
    # 构建 IntelligenceContext
    # 提交 Celery 任务
    task = analyze_with_llm.delay(
        novel_id=novel_id,
        analyzer_type=request.analyzer_type,
        context_dict=context.dict(),
        prompt_version=request.prompt_version
    )
    return AnalysisResponse(task_id=task.id, status="queued")

@router.get("/novels/{novel_id}/results/{task_id}")
async def get_result(novel_id: str, task_id: str):
    """获取分析结果"""
    result = AsyncResult(task_id)
    if result.ready():
        return result.get()
    return {"status": result.status}

@router.websocket("/novels/{novel_id}/ws")
async def websocket_endpoint(websocket: WebSocket, novel_id: str):
    """WebSocket 实时进度"""
    await manager.connect(novel_id, websocket)
    try:
        while True:
            await websocket.receive_text()  # 保持连接
    except:
        manager.disconnect(novel_id)

@router.get("/novels/{novel_id}/cache/stats")
async def cache_stats(novel_id: str):
    """缓存统计"""
    cache = LLMCache(get_cache_db_path(novel_id))
    return await cache.get_stats()

@router.delete("/novels/{novel_id}/cache")
async def clear_cache(novel_id: str):
    """清除缓存"""
    cache = LLMCache(get_cache_db_path(novel_id))
    await cache.clear()
    return {"status": "cleared"}
```

### 11.2 请求/响应模型

```python
# backend/app/services/m2_18/api/models.py

class AnalysisRequest(BaseModel):
    analyzer_type: str  # emotion | motivation | conflict | summary
    target_characters: list[str]
    focus: AnalysisFocus = AnalysisFocus.CHARACTER
    depth: AnalysisDepth = AnalysisDepth.STANDARD
    prompt_version: str = "latest"
    use_llm: bool = True

class AnalysisResponse(BaseModel):
    task_id: str
    status: str  # queued | processing | completed | failed
    estimated_time_ms: Optional[int] = None
```

---

## 12. 安全与数据边界 (Security & Data Boundary)

### 12.1 读写分离 (D4)

| 操作 | 允许 | 说明 |
|------|------|------|
| 读取 World State | ✅ | 通过 M2.13 API 只读访问 |
| 读取 M2.17 结果 | ✅ | 通过 M2.17 API 或 Service 导入 |
| 写入 World State | ❌ | 禁止直接修改 |
| 写入 M2.17 表 | ❌ | 禁止修改 M2.17 数据 |
| 写入 M2.18 Cache | ✅ | 仅写入自己的缓存表 |
| 调用外部 LLM API | ✅ | 通过 Adapter |

### 12.2 API Key 管理

```python
# backend/app/llm/adapter/config.py

class LLMConfig:
    """LLM API Key 配置（从环境变量或加密存储读取）"""
    
    @staticmethod
    def get_api_key(provider: str, novel_id: Optional[str] = None) -> str:
        """
        获取 API Key
        
        优先级：
        1. 小说级配置（novel_id 特定）
        2. 全局环境变量
        3. 抛出配置错误
        """
        # 1. 检查小说级配置
        if novel_id:
            novel_key = f"LLM_{provider.upper()}_KEY_{novel_id}"
            if key := os.getenv(novel_key):
                return key
        
        # 2. 检查全局配置
        global_key = f"LLM_{provider.upper()}_KEY"
        if key := os.getenv(global_key):
            return key
        
        raise ConfigurationError(f"Missing API key for {provider}")
```

### 12.3 输入净化

```python
# backend/app/llm/prompt/sanitizer.py

class PromptSanitizer:
    """Prompt 输入注入防护"""
    
    @staticmethod
    def sanitize_context(context: dict) -> dict:
        """
        清理上下文数据，防止 Prompt 注入
        
        1. 移除控制字符
        2. 截断超长字段
        3. 转义特殊字符
        """
        cleaned = {}
        for key, value in context.items():
            if isinstance(value, str):
                # 移除控制字符
                value = re.sub(r'[\x00-\x1f\x7f]', '', value)
                # 截断
                value = value[:10000]
                # 转义
                value = value.replace('{', '{{').replace('}', '}}')
            cleaned[key] = value
        return cleaned
```

---

## 13. 未来扩展点 (Future Extension Points)

### 13.1 预留扩展

| 扩展点 | 说明 | 当前处理 |
|--------|------|----------|
| **多模态输入** | 支持图片、音频上下文 | 预留 `multimodal_context` 字段 |
| **Agent Loop** | LLM 自主调用工具 | 预留 `tool_use` 配置项 |
| **Fine-tuning** | 领域模型微调 | Adapter 接口已支持 `model_path` |
| **RAG 集成** | 外部知识库检索 | 预留 `retrieval_context` 字段 |
| **协作分析** | 多角色联合分析 | `target_characters` 已支持列表 |
| **A/B 测试** | Prompt 版本对比 | Prompt 版本系统已支持 |
| **批量分析** | 章节批量处理 | Celery 任务已支持批量提交 |

### 13.2 预留接口

```python
# 未来扩展：RAG 集成
@dataclass
class RetrievalContext:
    """外部知识库检索结果（预留）"""
    sources: list[dict] = field(default_factory=list)
    embeddings: Optional[list[float]] = None

# 未来扩展：Agent Loop
@dataclass
class ToolUseConfig:
    """LLM 工具调用配置（预留）"""
    allowed_tools: list[str] = field(default_factory=list)
    max_iterations: int = 5
```

---

## 14. 实施计划 (Implementation Plan)

### 14.1 任务拆分

| 任务 | 描述 | 依赖 | 预估工时 |
|------|------|------|----------|
| T1 | LLM Adapter 基础架构 | 无 | 4h |
| T2 | Prompt 版本系统 | T1 | 3h |
| T3 | Per-Novel Cache | T1 | 3h |
| T4 | 两阶段验证 | T1 | 4h |
| T5 | IntelligenceContext/Result 模型 | 无 | 2h |
| T6 | Analyzer Plugin 基础接口 | T5 | 2h |
| T7 | Emotion Analyzer (LLM + Fallback) | T1-T6 | 3h |
| T8 | Motivation Analyzer | T1-T6 | 3h |
| T9 | Conflict Analyzer | T1-T6 | 3h |
| T10 | Summary Analyzer | T1-T6 | 3h |
| T11 | Celery 异步管道 | T1-T10 | 4h |
| T12 | WebSocket 进度推送 | T11 | 2h |
| T13 | API Routes | T11, T12 | 2h |
| T14 | 前端集成 | T13 | 6h |
| T15 | 集成测试 + 文档 | T14 | 4h |

### 14.2 执行策略

采用 **Subagent-Driven Development** 模式（与 M2.17 相同）：

1. 每个 Task 独立实现 + 独立 Review
2. 每个 Task 包含：实现 + 测试 + 文档
3. Review 通过后才能进入下一个 Task
4. 所有 Task 完成后进行全量 Code Review

---

## 附录 A：冻结决策清单

| 决策 | 内容 | 冻结时间 |
|------|------|----------|
| D1 | Theme = LLM Intelligence Layer | Phase 1 |
| D2 | M2.17 通过 API Contract 集成 | Phase 1 |
| D3.1 | LLM as Analyzer Plugin + Fallback | Phase 1 |
| D3.2 | Multi-provider Adapter | Phase 1 |
| D3.3 | Read-only Context Boundary | Phase 1 |
| D4 | No direct LLM mutation of world state | Phase 1 |
| Q1 | Hybrid LLM Architecture (llm/ + services/m2_18/) | Phase 2 |
| Q2 | Versioned Prompt System (YAML + semantic version) | Phase 2 |
| Q3 | Two Phase Evaluation (Pydantic + Coherence/Hallucination) | Phase 2 |
| Q4 | Per-Novel LLM Cache (hash key + TTL + WSV invalidation) | Phase 2 |
| Q5 | IntelligenceContext (independent input contract) | Phase 3 |
| Q6 | IntelligenceResult (validated output contract) | Phase 3 |
| Q7 | Celery Async Job Pipeline + WebSocket progress | Phase 3 |
| Q8 | Hybrid Orchestration (LLMOrchestrator + Analyzer Plugins) | Phase 4 |

---

## 附录 B：依赖版本

| 依赖 | 版本 | 用途 |
|------|------|------|
| Python | 3.11+ | 后端运行时 |
| FastAPI | 0.110+ | Web 框架 |
| aiosqlite | 0.19+ | 异步 SQLite |
| Pydantic | 2.5+ | 数据验证 |
| Celery | 5.3+ | 异步任务队列 |
| Redis | 7.0+ | Celery Broker |
| openai | 1.10+ | OpenAI SDK |
| PyYAML | 6.0+ | Prompt 模板解析 |
| llama-cpp-python | 0.2+ | 本地 Llama 模型 |
| dashscope | 1.14+ | 通义千问 SDK |

---

> **文档状态**: Architecture Frozen — 可进入 Implementation Planning  
> **下一步**: Phase 7 — Transition to Implementation
