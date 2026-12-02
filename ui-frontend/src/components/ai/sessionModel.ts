/**
 * P1-4：会话级模型解析。
 *
 * 会话记录里存的是设置页的模型 id + provider；同一个 modelId 可能来自不同供应商
 * （例如 google/gemini-3.8-flash 与 custom/gemini-3.8-flash），所以先按
 * (id, provider) 精确匹配，找不到再退回同 id（最后才由调用方回落到全局模型）。
 */
export interface SessionModelRef {
  model?: string;
  modelProvider?: string;
}

export interface ModelLike {
  id: string;
  provider?: string;
}

export function pickSessionModel<T extends ModelLike>(
  session: SessionModelRef | null | undefined,
  models: T[] | null | undefined,
): T | null {
  const id = String(session?.model || '').trim();
  if (!id || !Array.isArray(models)) return null;
  const provider = String(session?.modelProvider || '').trim();
  if (provider) {
    const exact = models.find((m) => m.id === id && String(m.provider || '') === provider);
    if (exact) return exact;
  }
  return models.find((m) => m.id === id) ?? null;
}
