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
 *  3. **按钮常驻、缺失明示**（2026-12-19 改口径）：`available=false` 时入口仍在，
 *     点按按 detail 明示缺什么并一键补齐，绝不静默消失。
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

export interface ASRStatusDetail {
  reason: 'ok' | 'dependency_missing' | 'model_missing' | 'unknown';
  missing: string[];
  canRepair: boolean;
  decoderInt8Fallback: boolean;
}

export interface UseStreamingASRReturn {
  /** 后端是否具备语音能力（依赖 + 模型齐）。未探测完成时为 false */
  available: boolean;
  /** 能力探测是否已完成（未完成时按钮显示探测中，不误报缺失） */
  probed: boolean;
  detail: ASRStatusDetail;
  /** 重新探测（补齐下载完成后调用） */
  refresh: () => void;
  phase: ASRPhase;
  /** 实时文本（partial 与 final 共用，便于面板一直显示） */
  text: string;
  /** 麦克风音量电平 0~1（说话反馈：随声音动，静音时回落到 0） */
  level: number;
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
  const [probed, setProbed] = useState(false);
  const [detail, setDetail] = useState<ASRStatusDetail>({
    reason: 'unknown', missing: [], canRepair: false, decoderInt8Fallback: false,
  });
  const [probeTick, setProbeTick] = useState(0);
  const refresh = useCallback(() => setProbeTick((n) => n + 1), []);
  const [phase, setPhase] = useState<ASRPhase>('idle');
  const [text, setText] = useState('');
  const [level, setLevel] = useState(0);
  const levelAtRef = useRef(0);
  const [error, setError] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const ctxRef = useRef<AudioContext | null>(null);
  const mediaRef = useRef<MediaStream | null>(null);
  const procRef = useRef<ScriptProcessorNode | null>(null);
  const sourceRef = useRef<MediaStreamAudioSourceNode | null>(null);
  // 并行启动（2026-12-20 打开慢修复）：WS 连接与开麦同时进行，
  // 两边都就绪才进 recording，不再串行等「开麦→建上下文→连 WS→后端加载」。
  const wsReadyRef = useRef(false);
  const mediaReadyRef = useRef(false);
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
          setDetail({
            reason: ['ok', 'dependency_missing', 'model_missing'].includes(body?.reason)
              ? body.reason : (body?.available ? 'ok' : 'unknown'),
            missing: Array.isArray(body?.missing) ? body.missing.map(String) : [],
            canRepair: body?.can_repair === true,
            decoderInt8Fallback: body?.decoder_int8_fallback === true,
          });
          setProbed(true);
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
          setProbed(true);
        });
    };
    probe(0);

    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, [probeTick]);

  const teardown = useCallback((closeCtx = false) => {
    try {
      procRef.current?.disconnect();
    } catch {
      /* 已断开 */
    }
    procRef.current = null;
    try {
      sourceRef.current?.disconnect();
    } catch {
      /* 已断开 */
    }
    sourceRef.current = null;
    mediaRef.current?.getTracks().forEach((track) => track.stop());
    mediaRef.current = null;
    wsReadyRef.current = false;
    mediaReadyRef.current = false;
    setLevel(0);
    // AudioContext 复用：关闭再打开是高频路径，每次新建+关闭都要重新
    // 初始化音频图。停录只 suspend 保活，卸载时才真正 close。
    const ctx = ctxRef.current;
    if (ctx && ctx.state !== 'closed') {
      if (closeCtx) {
        ctxRef.current = null;
        ctx.close().catch(() => {
          /* 关闭失败不影响后续 */
        });
      } else if (ctx.state === 'running') {
        ctx.suspend().catch(() => {
          /* 挂起失败下次 resume 仍可用 */
        });
      }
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
    setLevel(0);
    finalTextRef.current = '';
    wsReadyRef.current = false;
    mediaReadyRef.current = false;
    setPhase('starting');

    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      setPhase('idle');
      setError('当前环境无法访问麦克风');
      callbacksRef.current.onError?.('当前环境无法访问麦克风');
      return;
    }

    // 两边都就绪才算真正在录：WS ready 与麦克风采集并行，谁先到谁等。
    const maybeRecording = () => {
      if (wsReadyRef.current && mediaReadyRef.current) setPhase('recording');
    };

    // ① 先连 WS（与开麦并行）：后端引擎已由 status 探测预热常驻，
    //    ready 通常在开麦完成前就回来；音频帧在 WS 未开时先攒 pending 不丢。
    const ws = new WebSocket(asrWsUrl());
    ws.binaryType = 'arraybuffer';
    wsRef.current = ws;
    ws.onopen = () => sendPending();
    ws.onmessage = (event) => {
      let payload: { type?: string; text?: string; message?: string } = {};
      try {
        payload = JSON.parse(String(event.data));
      } catch {
        return;
      }
      if (payload.type === 'ready') {
        wsReadyRef.current = true;
        maybeRecording();
        sendPending();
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
      // 后端异常断开（不是我们主动 stop 的 final 路径）。starting 阶段断开
      // 也要收尾，否则按钮永远转圈（旧实现只处理 stopping/recording）。
      setPhase((prev) => {
        if (prev === 'starting') {
          const message = '语音引擎启动失败，请稍后再试';
          setError(message);
          callbacksRef.current.onError?.(message);
          return 'idle';
        }
        return prev === 'stopping' || prev === 'recording' ? 'idle' : prev;
      });
      teardown();
      wsRef.current = null;
    };

    try {
      // ② 并行开麦：与上面的 WS 连接同时进行，不再等 WS/后端。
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
        ws.close();
        setPhase('idle');
        setError('当前环境无法处理音频');
        return;
      }
      // AudioContext 复用（停录只 suspend）：二次打开省掉音频图初始化。
      // 优先直接要 16k；不支持时后面按实际采样率重采样。
      let ctx = ctxRef.current;
      if (!ctx || ctx.state === 'closed') {
        ctx = new AudioCtor({ sampleRate: ASR_SAMPLE_RATE });
        ctxRef.current = ctx;
      }
      if (ctx.state === 'suspended') await ctx.resume();

      const source = ctx.createMediaStreamSource(media);
      sourceRef.current = source;
      const proc = ctx.createScriptProcessor(1024, 1, 1);
      procRef.current = proc;
      const inputRate = ctx.sampleRate || ASR_SAMPLE_RATE;

      proc.onaudioprocess = (event) => {
        const channel = event.inputBuffer.getChannelData(0);
        // 音量电平（说话反馈）：RMS 归一化，80ms 节流更新 UI，
        // 用户立刻能看到「麦克风在收音」，不等识别文字出来。
        const now = performance.now();
        if (now - levelAtRef.current >= 80) {
          levelAtRef.current = now;
          let sum = 0;
          for (let i = 0; i < channel.length; i += 4) sum += channel[i] * channel[i];
          const rms = Math.sqrt(sum / Math.max(1, channel.length / 4));
          setLevel(Math.min(1, rms * 6));
        }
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

      mediaReadyRef.current = true;
      maybeRecording();
      sendPending();
    } catch (err) {
      teardown();
      try { ws.close(); } catch { /* 已关闭 */ }
      wsRef.current = null;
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
    teardown(true);
  }, [teardown]);

  return {
    available,
    probed,
    detail,
    refresh,
    phase,
    text,
    level,
    error,
    start,
    stop,
    toggle,
    isRecording: phase === 'recording' || phase === 'starting' || phase === 'stopping',
  };
}
