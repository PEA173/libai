/**
 * providerPresets.ts —— 前端只剩「模型展示元数据」（T-195）。
 *
 * 供应商是谁、地址是什么（国内站/国际站）、要不要 API Key：**一律来自后端**
 *   GET /api/ai/providers ← backend/app/core/provider_catalog.py（唯一真源）
 *   上游自动同步 ← backend/app/services/provider_sync.py（models.dev，永不自动删除）
 *
 * 本文件曾经自带 32 家供应商表（name / defaultBaseUrl / category / apiKeyHelpUrl…）。
 * 后果有两个：后端改了目录前端不跟着变；同一家供应商的地址在前后端各写一份。
 * T-195 已删除那张表——前端**不再持有任何供应商清单**，下拉只映射后端返回的集合。
 *
 * 剩下的只有模型级展示元数据：
 *   1. 给「没声明 contextWindow 的存量模型」兜底显示上下文窗口（精确 id 优先，'/' 末段兜底）；
 *   2. 新建模型条目时预填推理档位提示。
 * ⚠️ 推理档位（reasoningEfforts）在这里**只是预填提示**（T-018 / T-018c）：
 * 一旦落库就以后端模型声明为唯一真源；严禁用本文件代替运行时档位，也别按模型名猜能力。
 */

export interface PresetModelItem {
  id: string;
  name: string;
  capabilities: Array<'chat' | 'image' | 'video' | 'embedding'>;
  inputTypes?: string[];
  contextWindow: number;
  /** 仅作「新建模型条目」的预填提示；运行时档位以后端模型声明为准（T-018） */
  reasoningEfforts?: Array<'low' | 'medium' | 'high' | 'max'>;
  /** 同上：预填提示，不是运行时权威值 */
  defaultReasoningEffort?: string;
  isFree?: boolean;
  tag?: string;
  enabledByDefault?: boolean;
}

/**
 * provider id → 精选模型的展示元数据。
 *
 * ⚠️ 这不是供应商清单：这里没有地址、没有中文名、没有分类、没有密钥要求——
 * 那些一律来自后端 GET /api/ai/providers（见 api/providers.ts）。
 * 任何"在这儿补一家供应商"的改动都会被一致性闸门拦下。
 */
export const MODEL_PRESETS: Record<string, PresetModelItem[]> = {
  'deepseek': [
    { id: 'deepseek-chat', name: 'DeepSeek V3 (极速对话)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 65536, tag: '推荐', enabledByDefault: true },
    { id: 'deepseek-reasoner', name: 'DeepSeek R1 (深度思考)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 65536, reasoningEfforts: ['low', 'medium', 'high', 'max'], defaultReasoningEffort: 'high', tag: '推理', enabledByDefault: true },
  ],
  'anthropic': [
    { id: 'claude-3-7-sonnet-20250219', name: 'Claude 3.7 Sonnet (混合思考)', capabilities: ['chat'], inputTypes: ['文本', '图像'], contextWindow: 200000, reasoningEfforts: ['low', 'medium', 'high', 'max'], defaultReasoningEffort: 'high', tag: '推理', enabledByDefault: true },
    { id: 'claude-3-5-sonnet-20241022', name: 'Claude 3.5 Sonnet (最强文笔)', capabilities: ['chat'], inputTypes: ['文本', '图像'], contextWindow: 200000, tag: '推荐', enabledByDefault: true },
    { id: 'claude-3-5-haiku-20241022', name: 'Claude 3.5 Haiku (轻量极速)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 200000, tag: '极速', enabledByDefault: false },
  ],
  'openai': [
    { id: 'gpt-4o', name: 'GPT-4o (全能多模态)', capabilities: ['chat'], inputTypes: ['文本', '图像'], contextWindow: 128000, tag: '推荐', enabledByDefault: true },
    { id: 'gpt-4o-mini', name: 'GPT-4o Mini (轻巧高性价比)', capabilities: ['chat'], inputTypes: ['文本', '图像'], contextWindow: 128000, tag: '极速', enabledByDefault: true },
    { id: 'o3-mini', name: 'o3-mini (前沿数学逻辑推理)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 200000, reasoningEfforts: ['low', 'medium', 'high'], defaultReasoningEffort: 'medium', tag: '推理', enabledByDefault: true },
    { id: 'o1', name: 'o1 (满血深度思考)', capabilities: ['chat'], inputTypes: ['文本', '图像'], contextWindow: 200000, reasoningEfforts: ['low', 'medium', 'high'], defaultReasoningEffort: 'high', tag: '推理', enabledByDefault: false },
  ],
  'google': [
    { id: 'gemini-2.5-flash', name: 'Gemini 2.5 Flash (极速长文)', capabilities: ['chat'], inputTypes: ['文本', '图像', '音频', '视频'], contextWindow: 1048576, reasoningEfforts: ['low', 'medium', 'high'], defaultReasoningEffort: 'medium', tag: '1M上下文', enabledByDefault: true },
    { id: 'gemini-2.5-pro', name: 'Gemini 2.5 Pro (深度大纲分析)', capabilities: ['chat'], inputTypes: ['文本', '图像', '音频', '视频'], contextWindow: 2097152, reasoningEfforts: ['low', 'medium', 'high'], defaultReasoningEffort: 'high', tag: '2M上下文', enabledByDefault: true },
  ],
  'openrouter': [
    { id: 'deepseek/deepseek-r1', name: 'OpenRouter / DeepSeek R1', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 128000, tag: '推理', enabledByDefault: true },
    { id: 'anthropic/claude-3.5-sonnet', name: 'OpenRouter / Claude 3.5 Sonnet', capabilities: ['chat'], inputTypes: ['文本', '图像'], contextWindow: 200000, tag: '推荐', enabledByDefault: true },
    { id: 'google/gemini-2.5-flash', name: 'OpenRouter / Gemini 2.5 Flash', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 1000000, tag: '1M', enabledByDefault: false },
  ],
  'groq': [
    { id: 'llama-3.3-70b-versatile', name: 'Llama 3.3 70B Versatile', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '极速', enabledByDefault: true },
    { id: 'deepseek-r1-distill-llama-70b', name: 'DeepSeek R1 Distill Llama 70B', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, reasoningEfforts: ['medium', 'high'], defaultReasoningEffort: 'high', tag: '推理', enabledByDefault: true },
  ],
  'xai': [
    { id: 'grok-2-latest', name: 'Grok 2 Latest', capabilities: ['chat'], inputTypes: ['文本', '图像'], contextWindow: 131072, tag: '推荐', enabledByDefault: true },
    { id: 'grok-beta', name: 'Grok Beta (快速推演)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '极速', enabledByDefault: false },
  ],
  'mistral': [
    { id: 'mistral-large-latest', name: 'Mistral Large Latest (旗舰)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 128000, tag: '旗舰', enabledByDefault: true },
    { id: 'codestral-latest', name: 'Codestral (代码与严谨逻辑)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 256000, tag: '长文本', enabledByDefault: false },
  ],
  'together': [
    { id: 'meta-llama/Llama-3.3-70B-Instruct-Turbo', name: 'Together / Llama 3.3 70B Turbo', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '推荐', enabledByDefault: true },
    { id: 'deepseek-ai/DeepSeek-R1', name: 'Together / DeepSeek R1', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, reasoningEfforts: ['medium', 'high'], defaultReasoningEffort: 'high', tag: '推理', enabledByDefault: true },
  ],
  'fireworks': [
    { id: 'accounts/fireworks/models/llama-v3p3-70b-instruct', name: 'Fireworks / Llama 3.3 70B', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '极速', enabledByDefault: true },
    { id: 'accounts/fireworks/models/deepseek-r1', name: 'Fireworks / DeepSeek R1', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, reasoningEfforts: ['medium', 'high'], defaultReasoningEffort: 'high', tag: '推理', enabledByDefault: true },
  ],
  'cerebras': [
    { id: 'llama3.3-70b', name: 'Cerebras Llama 3.3 70B (极速狂飙)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '极速', enabledByDefault: true },
    { id: 'llama3.1-8b', name: 'Cerebras Llama 3.1 8B (秒出全篇)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '秒出', enabledByDefault: false },
  ],
  'perplexity': [
    { id: 'sonar-pro', name: 'Sonar Pro (高级联网深度推演)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 200000, tag: '联网推荐', enabledByDefault: true },
    { id: 'sonar', name: 'Sonar (轻量联网问答)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 128000, tag: '快速', enabledByDefault: false },
  ],
  'deepinfra': [
    { id: 'meta-llama/Llama-3.3-70B-Instruct', name: 'DeepInfra / Llama 3.3 70B', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '推荐', enabledByDefault: true },
    { id: 'deepseek-ai/DeepSeek-R1', name: 'DeepInfra / DeepSeek R1', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, reasoningEfforts: ['medium', 'high'], defaultReasoningEffort: 'high', tag: '推理', enabledByDefault: true },
  ],
  'cloudflare': [
    { id: '@cf/deepseek-ai/deepseek-r1-distill-qwen-32b', name: 'Cloudflare / DeepSeek R1 Distill 32B', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 65536, reasoningEfforts: ['medium'], defaultReasoningEffort: 'medium', tag: '推理', enabledByDefault: true },
  ],
  'cohere': [
    { id: 'command-r-plus', name: 'Command R+ (长篇架构推荐)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 128000, tag: '推荐', enabledByDefault: true },
    { id: 'command-r', name: 'Command R (快速设定检索)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 128000, tag: '极速', enabledByDefault: false },
  ],
  'siliconflow': [
    { id: 'deepseek-ai/DeepSeek-V3', name: 'DeepSeek V3 (硅基高速版)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 65536, tag: '推荐', enabledByDefault: true },
    { id: 'deepseek-ai/DeepSeek-R1', name: 'DeepSeek R1 (硅基满血思考)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 65536, reasoningEfforts: ['low', 'medium', 'high', 'max'], defaultReasoningEffort: 'high', tag: '推理', enabledByDefault: true },
    { id: 'Qwen/Qwen2.5-72B-Instruct', name: 'Qwen 2.5 72B (硅基加速)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 65536, tag: '长文', enabledByDefault: true },
    { id: 'black-forest-labs/FLUX.1-schnell', name: 'FLUX.1 Schnell (极速小说封面)', capabilities: ['image'], inputTypes: ['文本'], contextWindow: 4096, tag: '生图', enabledByDefault: false },
  ],
  'zhipu': [
    { id: 'glm-4-flash', name: 'GLM-4 Flash (极速免费)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 128000, isFree: true, tag: '免费', enabledByDefault: true },
    { id: 'glm-4-plus', name: 'GLM-4 Plus (高维中文创作)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 128000, tag: '推荐', enabledByDefault: true },
    { id: 'glm-zero-preview', name: 'GLM-Zero-Preview (深度思考)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 128000, reasoningEfforts: ['low', 'medium', 'high'], defaultReasoningEffort: 'medium', tag: '推理', enabledByDefault: false },
    { id: 'cogview-3-plus', name: 'CogView-3 Plus (小说插画生图)', capabilities: ['image'], inputTypes: ['文本'], contextWindow: 4096, tag: '生图', enabledByDefault: false },
  ],
  'kimi': [
    { id: 'moonshot-v1-8k', name: 'Moonshot V1 8K', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 8192, tag: '快速', enabledByDefault: true },
    { id: 'moonshot-v1-32k', name: 'Moonshot V1 32K', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '推荐', enabledByDefault: true },
    { id: 'moonshot-v1-128k', name: 'Moonshot V1 128K (全书通读)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 128000, tag: '长文本', enabledByDefault: false },
  ],
  'qianwen': [
    { id: 'qwen-turbo', name: 'Qwen Turbo (高性价比)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '极速', enabledByDefault: true },
    { id: 'qwen-plus', name: 'Qwen Plus (日常小说正文)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '推荐', enabledByDefault: true },
    { id: 'qwen-max', name: 'Qwen Max (旗舰级大纲分析)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '旗舰', enabledByDefault: true },
    { id: 'qwq-32b-preview', name: 'QwQ 32B (千问深度思考)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, reasoningEfforts: ['low', 'medium', 'high'], defaultReasoningEffort: 'high', tag: '推理', enabledByDefault: true },
    { id: 'wanx-v1', name: '通义万相 Wanx (小说插画生图)', capabilities: ['image'], inputTypes: ['文本'], contextWindow: 4096, tag: '生图', enabledByDefault: false },
  ],
  'doubao': [
    { id: 'doubao-pro-32k', name: 'Doubao Pro 32K (旗舰模型)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '推荐', enabledByDefault: true },
    { id: 'doubao-lite-32k', name: 'Doubao Lite 32K (极速灵感)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '极速', enabledByDefault: true },
  ],
  'minimax': [
    { id: 'abab6.5s-chat', name: 'MiniMax abab 6.5s (网文对话与旁白)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 245760, tag: '推荐', enabledByDefault: true },
  ],
  'stepfun': [
    { id: 'step-2-16k', name: 'Step-2 16K (旗舰长篇架构)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 16384, tag: '推荐', enabledByDefault: true },
    { id: 'step-1-8k', name: 'Step-1 8K (快速正文润色)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 8192, tag: '极速', enabledByDefault: false },
  ],
  'wenxin': [
    { id: 'ernie-4.0-8k-latest', name: 'ERNIE 4.0 8K Latest (旗舰)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 8192, tag: '旗舰', enabledByDefault: true },
    { id: 'ernie-speed-128k', name: 'ERNIE Speed 128K (超长文本通读)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 128000, tag: '长文', enabledByDefault: true },
  ],
  'hunyuan': [
    { id: 'hunyuan-pro', name: 'Hunyuan Pro (旗舰长篇构思)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '推荐', enabledByDefault: true },
    { id: 'hunyuan-turbo', name: 'Hunyuan Turbo (秒级文笔润色)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '极速', enabledByDefault: false },
  ],
  'yi': [
    { id: 'yi-large', name: 'Yi Large (旗舰创作)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '推荐', enabledByDefault: true },
    { id: 'yi-medium', name: 'Yi Medium (极速对话)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 16384, tag: '极速', enabledByDefault: false },
  ],
  'baichuan': [
    { id: 'Baichuan4-Turbo', name: 'Baichuan 4 Turbo', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '推荐', enabledByDefault: true },
    { id: 'Baichuan4-Air', name: 'Baichuan 4 Air (轻量极速)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '极速', enabledByDefault: false },
  ],
  'mimo': [
    { id: 'mimo-v2.5-pro', name: 'MiMo V2.5 Pro (网文创作推荐)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 65536, tag: '推荐', enabledByDefault: true },
  ],
  'agnes': [
    { id: 'agnes-3.0-flash', name: 'Agnes 3.0 Flash', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 512000, reasoningEfforts: ['low', 'medium', 'high', 'max'], defaultReasoningEffort: 'medium', tag: '推理', enabledByDefault: true },
    { id: 'agnes-2.5-flash', name: 'Agnes 2.5 Flash', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 512000, reasoningEfforts: ['max'], defaultReasoningEffort: 'max', tag: '推理', enabledByDefault: true },
    { id: 'agnes-2.0-flash', name: 'Agnes 2.0 Flash', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 512000, tag: '推荐', enabledByDefault: false },
    { id: 'agnes-image-2.5-flash', name: 'Agnes 图像生成', capabilities: ['image'], inputTypes: ['文本'], contextWindow: 8192, tag: '生图', enabledByDefault: true },
  ],
  'nvidia': [
    { id: 'nvidia/nemotron-3.5-lightning-30b-a3b', name: 'Nemotron 3.5 Lightning (极速)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '极速', enabledByDefault: true },
    { id: 'deepseek-ai/deepseek-v4-flash-0731', name: 'DeepSeek V4 Flash (Nvidia加速)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, reasoningEfforts: ['low', 'medium', 'high'], defaultReasoningEffort: 'medium', tag: '推理', enabledByDefault: true },
    { id: 'nvidia/nemotron-3-super-120b-a12b', name: 'Nemotron 3 Super 120B (旗舰)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 131072, tag: '旗舰', enabledByDefault: false },
  ],
  'ollama': [
    { id: 'qwen2.5:7b', name: 'Qwen 2.5 7B (本地主力)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '本地', enabledByDefault: true },
    { id: 'deepseek-r1:8b', name: 'DeepSeek R1 8B (本地思考)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, reasoningEfforts: ['low', 'medium', 'high'], defaultReasoningEffort: 'medium', tag: '本地推理', enabledByDefault: true },
    { id: 'qwen2.5:14b', name: 'Qwen 2.5 14B (高质量)', capabilities: ['chat'], inputTypes: ['文本'], contextWindow: 32768, tag: '本地', enabledByDefault: false },
  ],
};

/**
 * 模型是否**声明过**推理档位——只看后端下发的模型声明（T-018），仅用于列表徽标。
 *
 * 旧实现会按模型名字猜（reasoner/r1/o1…），猜中就给档位，等于在运行时臆造能力；
 * 现在声明为空 = 这个名字不再参与判断。
 * 注意（T-018c）：false 只表示「未声明」，**不表示运行时不能选档位**。
 */

export function isModelSupportReasoning(model: {
  reasoningEfforts?: string[];
  capabilities?: string[];
  model?: string;
  id?: string;
}): boolean {
  return Array.isArray(model.reasoningEfforts) && model.reasoningEfforts.length > 0;
}

function presetModels(provider: string): PresetModelItem[] {
  if (!provider) return [];
  return MODEL_PRESETS[provider] || [];
}

/** 新建模型条目时可预填的模型行（id/name）：只来自本文件的模型元数据，不含供应商信息 */
export function seedModelRows(provider: string): Array<{ id: string; name: string }> {
  return presetModels(provider).map(m => ({ id: m.id, name: m.name }));
}

/**
 * 预置目录里的档位「提示」（仅用于新建模型条目时预填配置，不代表运行时能力）。
 * 查不到返回空数组，调用方不得据此显示可选档位。
 */
export function getPresetReasoningEffortsHint(
  provider: string,
  modelId: string,
): Array<'low' | 'medium' | 'high' | 'max'> {
  const models = presetModels(provider);
  if (!models.length || !modelId) return [];
  const exact = models.find(m => m.id === modelId);
  if (exact?.reasoningEfforts) return exact.reasoningEfforts;
  const tail = modelId.split('/').pop() || modelId;
  const fuzzy = models.find(m => (m.id.split('/').pop() || m.id) === tail);
  return fuzzy?.reasoningEfforts ?? [];
}

/**
 * 从预置目录查某模型声明的上下文窗口（tokens）。
 * 用于给「旧弹窗/一键拉取入列、没带 contextWindow」的存量模型兜底展示与预算估算——
 * 精确 id 命中优先；否则按 '/' 末段匹配（兼容 nvidia 这类带命名空间前缀的 id 变体）。
 * 查不到返回 undefined，由调用方如实显示「未知」，绝不拿 maxTokens 冒充上下文。
 */
/**
 * 内置目录的扁平清单（provider + 模型 id + 声明窗口），**只读派生视图**。
 *
 * 后端还有一份同值副本（backend/app/services/model_context_catalog.py，预算条与压缩器
 * 读的是它）。两边的逐条相等由 tests/test_context_catalog_t219.py 遍历本文件来锁，
 * 所以这张清单只是「导出供测试」的入口：真源仍是上面的 MODEL_PRESETS。
 */
export const BUILTIN_CONTEXT_WINDOWS: ReadonlyArray<{
  provider: string;
  id: string;
  contextWindow: number;
}> = Object.entries(MODEL_PRESETS).flatMap(([provider, items]) =>
  items.map(m => ({ provider, id: m.id, contextWindow: m.contextWindow })),
);

export function lookupPresetContextWindow(provider: string, modelId: string): number | undefined {
  if (!modelId) return undefined;
  const models = presetModels(provider);
  if (!models.length) return undefined;
  const exact = models.find(m => m.id === modelId);
  if (exact) return exact.contextWindow;
  const tail = modelId.split('/').pop() || modelId;
  const fuzzy = models.find(m => (m.id.split('/').pop() || m.id) === tail);
  return fuzzy?.contextWindow;
}
