// ui-frontend/src/stores/useDebateStore.ts
// V1 权威内阁辩论 Session Store — 单一事实源，解决 AIChatPanel / SwarmRoundtablePanel 双 history 分裂
import { create } from 'zustand';

export interface DebateMessage {
  id: number;
  agent_name: string;
  color: string;
  content: string;
  round_number: number;
  created_at: string;
  is_oracle?: number | boolean;
}

export interface DebateSnapshot {
  provider: string;
  model_id: string;
  model_name: string;
}

interface DebateState {
  debateId: number | null;
  topic: string;
  status: string; // debating | completed | unknown
  activeRound: number;
  history: DebateMessage[];
  mutedAgents: string[];
  streamingAgent: string | null;
  streamingContent: string;
  snapshot: DebateSnapshot | null;
  loading: boolean;
  error: string | null;
  // actions
  setDebate: (id: number, topic?: string) => void;
  setHistory: (msgs: DebateMessage[], status?: string, activeRound?: number, muted?: string[], snapshot?: DebateSnapshot | null) => void;
  setMuted: (list: string[]) => void;
  setStatus: (s: string) => void;
  setLoading: (v: boolean) => void;
  setError: (e: string | null) => void;
  startStream: (agent: string) => void;
  appendChunk: (chunk: string) => void;
  completeStream: (msg: DebateMessage) => void;
  clear: () => void;
}

export const useDebateStore = create<DebateState>((set, get) => ({
  debateId: null,
  topic: '',
  status: 'unknown',
  activeRound: 0,
  history: [],
  mutedAgents: [],
  streamingAgent: null,
  streamingContent: '',
  snapshot: null,
  loading: false,
  error: null,

  setDebate: (id, topic) => set({ debateId: id, ...(topic !== undefined ? { topic } : {}) }),
  setHistory: (msgs, status, activeRound, muted, snapshot) => set({
    history: msgs,
    ...(status !== undefined ? { status } : {}),
    ...(activeRound !== undefined ? { activeRound } : {}),
    ...(muted !== undefined ? { mutedAgents: muted } : {}),
    ...(snapshot !== undefined ? { snapshot } : {}),
  }),
  setMuted: (list) => set({ mutedAgents: list }),
  setStatus: (s) => set({ status: s }),
  setLoading: (v) => set({ loading: v }),
  setError: (e) => set({ error: e }),
  startStream: (agent) => set({ streamingAgent: agent, streamingContent: '' }),
  appendChunk: (chunk) => set({ streamingContent: get().streamingContent + chunk }),
  completeStream: (msg) => set({
    history: [...get().history, msg],
    streamingAgent: null,
    streamingContent: '',
  }),
  clear: () => set({
    debateId: null, topic: '', status: 'unknown', activeRound: 0,
    history: [], mutedAgents: [], streamingAgent: null, streamingContent: '', snapshot: null, loading: false, error: null,
  }),
}));
