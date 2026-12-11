/**
 * 本地流式语音输入（sherpa-onnx，跑在本地后端）。
 *
 * 为什么自己录自己传：Electron 里 Web Speech API 不可用（Chromium 不带 Google 语音
 * 密钥），云端 ASR 又违背「内置、免费、离线」。所以音频在本机采集成 16kHz 单声道
 * float32，经 WebSocket 推给本机后端做流式识别，识别结果边说边回。
 *
 * 三条实现纪律：
 *  1. **采样率对齐 16k**：AudioContext 优先按 16000 建；设备不支持时（少数声卡会退回
 *     48k）用线性插值重采样，绝不让后端拿到错采样率的波形 —— 那会识别成噪音。
 *  2. **不攒整段**：每约 100ms 推一帧，保证「说到一半就出字」，不是说完才识别。
 *  3. **能力不可用就整块不露出**：`available=false` 时调用方不该渲染入口，不放假按钮。
 */
import { useCallback, useEffect, useRef, useState } from 'react';

import { client } from '@/api/client';

/** 后端采样率，与 backend/app/services/asr_engine.py 的 SAMPLE_RATE 一致 */
export const ASR_SAMPLE_RATE = 16000;
/** 每帧样本数：100ms。太小会让 WS 帧数暴涨，太大会让「边说边出」变顿 */
const FRAME_SAMPLES = 1600;

export type ASRPhase = 'idle' | 'starting' | 'recording' | 'stopping';

export interface UseStreamingASROptions {
  /** 每次增量文本变化（用于面板上实时展示） */
  onPartial?: (text: string) => void;
  /** 停止后拿到的最终文本（调用方据此写入输入框） */
  onFinal?: (text: string) => void;
  /** 发生可展示的错误（人话，不含端点名/错误码） */
  onError?: (message: string) => void;
}

export interface UseStreamingASRReturn {
  /** 后端是否具备语音能力（依赖 + 模型齐）。未探测完成时为 false */
  available: boolean;
  phase: ASRPhase;
  /** 实时文本（partial 与 final 共用，便于面板一直显示） */
  text: string;
  error: string | null;
  start: () => Promise<void>;
  stop: () => void;
  toggle: () => void;
  isRecording: boolean;
}

function asrWsUrl(): string {
  const proto = typeof window !== 'undefined' && window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const host = typeof window !== 'undefined' ? window.location.host : '127.0.0.1:8000';
  // 与 axios 的 baseURL('/api') 同源前缀；Vite 已为 /api 开了 ws:true
  return `${proto}//${host}/api/asr/stream`;
}

/** 线性插值重采样到 16k。只用于设备强行给非 16k 的兜底路径。 */
function resampleTo16k(input: Float32Array, fromRate: number): Float32Array {
  if (fromRate === ASR_SAMPLE_RATE || input.length === 0) return input;
  const ratio = fromRate / ASR_SAMPLE_RATE;
  const outLength = Math.floor(input.length / ratio);
  const out = new Float32Array(outLength);
  for (let i = 0; i < outLength; i += 1) {
    const pos = i * ratio;
    const left = Math.floor(pos);
    const right = Math.min(left + 1, input.length - 1);
    const frac = pos - left;
    out[i] = input[left] * (1 - frac) + input[right] * frac;
  }
  return out;
}

export function useStreamingASR(options: UseStreamingASROptions = {}): UseStreamingASRReturn {
  const { onPartial, onFinal, onError } = options;

  const [available, setAvailable] = useState(false);
  const [phase, setPhase] = useState<ASRPhase>('idle');
  const [text, setText] = useState('');
  const [error, setError] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const mediaRef = useRef<MediaStream | null>(null);
  const procRef = useRef<ScriptProcessorNode | null>(null);
  const pendingRef = useRef<Float32Array>(new Float32Array(0));
  const finalTextRef = useRef('');
  const callbacksRef = useRef({ onPartial, onFinal, onError });
  callbacksRef.current = { onPartial, onFinal, onError };

  // 能力探测。失败按「不可用」处理（不报错给用户，因为用户没主动点）。
  //
  // 取载荷必须兼容两种形态：client.ts 的 responseInterceptor 末尾 `return data`，
  // 所以正常返回的**已经是 body 本身**（`{available, sample_rate, model}`），
  // 此时 `res.data` 是 undefined。曾照 axios 原样写 `res?.data?.available`，
  // 结果 Boolean(undefined) 恒为 false → VoiceInputButton 第一行就 return null，
  // 按钮整块消失、界面看起来「更新没生效」（2026-12-11 实测）。
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const probe = (attempt: number) => {
      client
        .get('/asr/status')
        .then((res) => {
          if (!alive) return;
          const body = (res as any)?.data?.data ?? (res as any)?.data ?? res;
          setAvailable(Boolean(body?.available));
        })
        .catch(() => {
          if (!alive) return;
          // 面板可能在启动窗口内挂载（路由尚未挂满 → 404/503），隔一次再问，
          // 否则一次早到的失败会把「能力缺失」永久钉死，用户再也见不到按钮。
          if (attempt < 1) {
            timer = setTimeout(() => probe(attempt + 1), 1500);
            return;
          }
          setAvailable(false);
        });
    };
    probe(0);

    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, []);

  const teardown = useCallback(() => {
    try {
      procRef.current?.disconnect();
    } catch {
      /* 已断开 */
    }
    procRef.current = null;
    mediaRef.current?.getTracks().forEach((track) => track.stop());
    mediaRef.current = null;
    const ctx = ctxRef.current;
    ctxRef.current = null;
    if (ctx && ctx.state !== 'closed') {
      ctx.close().catch(() => {
        /* 关闭失败不影响后续 */
      });
    }
    pendingRef.current = new Float32Array(0);
  }, []);

  const sendPending = useCallback(() => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const buf = pendingRef.current;
    if (buf.length === 0) return;
    // 复制一份再发：底层 buffer 会被下一次采集复用
    const payload = buf.slice(0, buf.length);
    pendingRef.current = new Float32Array(0);
    try {
      ws.send(payload.buffer);
    } catch {
      // 连接刚好断开：交给 onclose 收尾，不在这里抛给 UI
    }
  }, []);

  const stop = useCallback(() => {
    const ws = wsRef.current;
    setPhase((prev) => (prev === 'recording' || prev === 'starting' ? 'stopping' : prev));
    // 先把残余音频推完，再让后端收尾
    sendPending();
    if (ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.send(JSON.stringify({ type: 'stop' }));
      } catch {
        /* 断线时直接走 teardown */
      }
    } else {
      teardown();
      wsRef.current = null;
      setPhase('idle');
    }
  }, [sendPending, teardown]);

  const start = useCallback(async () => {
    if (phase === 'recording' || phase === 'starting') return;
    setError(null);
    setText('');
    finalTextRef.current = '';
    setPhase('starting');

    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      setPhase('idle');
      setError('当前环境无法访问麦克风');
      callbacksRef.current.onError?.('当前环境无法访问麦克风');
      return;
    }

    try {
      const media = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      mediaRef.current = media;

      const AudioCtor = window.AudioContext || (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!AudioCtor) {
        teardown();
        setPhase('idle');
        setError('当前环境无法处理音频');
        return;
      }
      // 优先直接要 16k；不支持时后面按实际采样率重采样
      const ctx = new AudioCtor({ sampleRate: ASR_SAMPLE_RATE });
      ctxRef.current = ctx;
      if (ctx.state === 'suspended') await ctx.resume();

      const source = ctx.createMediaStreamSource(media);
      const proc = ctx.createScriptProcessor(1024, 1, 1);
      procRef.current = proc;
      const inputRate = ctx.sampleRate || ASR_SAMPLE_RATE;

      proc.onaudioprocess = (event) => {
        const channel = event.inputBuffer.getChannelData(0);
        const scaled = resampleTo16k(channel, inputRate);
        const merged = new Float32Array(pendingRef.current.length + scaled.length);
        merged.set(pendingRef.current, 0);
        merged.set(scaled, pendingRef.current.length);
        pendingRef.current = merged;
        if (merged.length >= FRAME_SAMPLES) sendPending();
      };

      // 必须接到 destination 才会持续回调（即使不输出声音，音量为 0）
      const mute = ctx.createGain();
      mute.gain.value = 0;
      source.connect(proc);
      proc.connect(mute);
      mute.connect(ctx.destination);

      const ws = new WebSocket(asrWsUrl());
      ws.binaryType = 'arraybuffer';
      wsRef.current = ws;

      ws.onmessage = (event) => {
        let payload: { type?: string; text?: string; message?: string } = {};
        try {
          payload = JSON.parse(String(event.data));
        } catch {
          return;
        }
        if (payload.type === 'ready') {
          setPhase('recording');
          return;
        }
        if (payload.type === 'partial' && typeof payload.text === 'string') {
          setText(payload.text);
          finalTextRef.current = payload.text;
          callbacksRef.current.onPartial?.(payload.text);
          return;
        }
        if (payload.type === 'final') {
          const finalText = (payload.text || finalTextRef.current || '').trim();
          setText(finalText);
          setPhase('idle');
          teardown();
          wsRef.current = null;
          if (finalText) callbacksRef.current.onFinal?.(finalText);
          return;
        }
        if (payload.type === 'error') {
          const message = payload.message || '语音识别暂不可用';
          setError(message);
          setPhase('idle');
          teardown();
          wsRef.current = null;
          callbacksRef.current.onError?.(message);
        }
      };

      ws.onerror = () => {
        // 具体原因由 onclose 统一收尾，这里不重复提示
      };

      ws.onclose = () => {
        // 后端异常断开（不是我们主动 stop 的 final 路径）
        setPhase((prev) => (prev === 'stopping' || prev === 'recording' ? 'idle' : prev));
        teardown();
        wsRef.current = null;
      };
    } catch (err) {
      teardown();
      setPhase('idle');
      const name = (err as { name?: string })?.name;
      const message = name === 'NotAllowedError' || name === 'SecurityError'
        ? '没有麦克风权限，请在系统设置里允许后重试'
        : '无法启动麦克风，请检查设备后重试';
      setError(message);
      callbacksRef.current.onError?.(message);
    }
  }, [phase, sendPending, teardown]);

  const toggle = useCallback(() => {
    if (phase === 'recording' || phase === 'starting') stop();
    else void start();
  }, [phase, start, stop]);

  // 卸载时保证资源释放（切页面/关面板不留麦克风占用）
  useEffect(() => () => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.close();
      } catch {
        /* 已关闭 */
      }
    }
    teardown();
  }, [teardown]);

  return {
    available,
    phase,
    text,
    error,
    start,
    stop,
    toggle,
    isRecording: phase === 'recording' || phase === 'starting' || phase === 'stopping',
  };
}
