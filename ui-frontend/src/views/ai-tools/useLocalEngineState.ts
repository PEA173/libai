/**
 * T-426：本地引擎「是否在跑」的读数（供模型行显示状态用）。
 *
 * 本地端点的状态只有一件事要回答：引擎起没起（运行中 / 启动中 / 未启动）。
 * 两套引擎各自独立读取：视觉引擎（llama-server 8090）先到位就先生效，
 * 不被 Ollama 那一次查询拖住。拉不到就留空 → 行上显示「未检测」，绝不猜「连接失败」。
 */
import { useEffect, useState } from 'react';
import client from '@/api/client';

export interface LocalEngineState {
  /** 本机推理引擎（llama-server 8090）：ready / warming / stopped / failed / model_missing */
  vision: string;
  /** Ollama（127.0.0.1:11434）：ready / stopped */
  ollama: string;
  /** 视觉引擎读数失败（接口不可达）：空串表示「还不知道」，不当成没运行 */
  failed: boolean;
}

const EMPTY: LocalEngineState = { vision: '', ollama: '', failed: false };

export function useLocalEngineState(enabled: boolean, refreshKey = 0): LocalEngineState {
  const [state, setState] = useState<LocalEngineState>(EMPTY);

  useEffect(() => {
    if (!enabled) return undefined;
    let alive = true;
    (async () => {
      try {
        const res: any = await client.get('/ai/engines/vision/status');
        const data = res?.data ?? res;
        const vision = String(data?.state || '');
        if (alive) setState((prev) => ({ ...prev, vision, failed: false }));
      } catch (err) {
        console.warn('[useLocalEngineState] 本地引擎状态读取失败，按未知显示', err);
        if (alive) setState((prev) => ({ ...prev, vision: '', failed: true }));
      }
    })();
    return () => {
      alive = false;
    };
  }, [enabled, refreshKey]);

  useEffect(() => {
    if (!enabled) return undefined;
    let alive = true;
    (async () => {
      try {
        const resp = await fetch('/api/ollama/status');
        const data = await resp.json();
        if (!alive) return;
        const ollama = data?.success ? (data.data?.is_running ? 'ready' : 'stopped') : '';
        setState((prev) => ({ ...prev, ollama }));
      } catch (err) {
        console.warn('[useLocalEngineState] Ollama 状态读取失败，按未知显示', err);
      }
    })();
    return () => {
      alive = false;
    };
  }, [enabled, refreshKey]);

  return state;
}
