// Trace Store - Frontend state for real-time trace events
// Stores trace events from SSE and provides UI state management
import { create } from 'zustand';
import { v4 as uuidv4 } from 'uuid';

/**
 * Trace Event structure matching backend TraceEvent
 */
export interface TraceEvent {
  trace_id: string;
  request_id: string;
  generation_id: string;
  event_id: string;
  seq: number;
  timestamp: number;
  event_type: string;
  stage: string;
  status: string;
  summary: string;
  metadata: Record<string, any>;
  started_at?: number;
  completed_at?: number;
  duration_ms?: number;
  attempt: number;
  parent_step_id?: string;
  parallel_group_id?: string;
  step_id?: string;
}

/**
 * Trace Request - groups events by request/generation
 */
export interface TraceRequest {
  id: string;
  request_id: string;
  generation_id: string;
  trace_id: string;
  events: TraceEvent[];
  createdAt: number;
  updatedAt: number;
  isActive: boolean;
}

/**
 * Trace UI State
 */
export interface TraceStoreState {
  // Current active trace request
  activeTrace: TraceRequest | null;
  
  // All trace requests (for history)
  traceHistory: TraceRequest[];
  
  // UI state
  isTracePanelOpen: boolean;
  isTraceVisible: boolean;
  traceFilter: string;
  
  // Actions
  setActiveTrace: (trace: TraceRequest | null) => void;
  addTraceRequest: (request_id: string, generation_id: string) => TraceRequest;
  removeTraceRequest: (request_id: string) => void;
  addTraceEvent: (request_id: string, event: TraceEvent) => void;
  updateTraceEvent: (request_id: string, event_id: string, updates: Partial<TraceEvent>) => void;
  toggleTracePanel: () => void;
  setTraceFilter: (filter: string) => void;
  clearTraceHistory: () => void;
  
  // Computed
  getActiveEvents: () => TraceEvent[];
  getFilteredEvents: () => TraceEvent[];
  getEventCount: () => number;
  getDurationMs: () => number;
}

const initialState = {
  activeTrace: null,
  traceHistory: [],
  isTracePanelOpen: false,
  isTraceVisible: true,
  traceFilter: '',
};

export const useTraceStore = create<TraceStoreState>()(
  (set, get) => ({
    ...initialState,
    
    setActiveTrace: (trace) => set({ activeTrace: trace }),
    
    addTraceRequest: (request_id: string, generation_id: string) => {
      const now = Date.now();
      const trace: TraceRequest = {
        id: uuidv4(),
        request_id,
        generation_id,
        trace_id: generation_id, // Will be updated when we get the actual trace_id
        events: [],
        createdAt: now,
        updatedAt: now,
        isActive: true,
      };
      
      set((state) => ({
        activeTrace: trace,
        traceHistory: [trace, ...state.traceHistory].slice(0, 20), // Keep last 20
      }));
      
      return trace;
    },
    
    removeTraceRequest: (request_id: string) => {
      set((state) => ({
        activeTrace: state.activeTrace?.request_id === request_id ? null : state.activeTrace,
        traceHistory: state.traceHistory.map(t => 
          t.request_id === request_id ? { ...t, isActive: false } : t
        ),
      }));
    },
    
    addTraceEvent: (request_id: string, event: TraceEvent) => {
      set((state) => {
        const updateEvents = (events: TraceEvent[]): TraceEvent[] => {
          const targetStepId = event.step_id || event.event_id;
          const matchIdx = events.findIndex(e => {
            const eStepId = e.step_id || e.event_id;
            if (targetStepId && eStepId === targetStepId) {
              return true;
            }
            if (e.event_id === event.event_id) {
              return true;
            }
            if (!event.step_id && !e.step_id && (event.status === 'COMPLETED' || event.status === 'FAILED') && e.event_type === event.event_type && e.status === 'RUNNING') {
              return true;
            }
            return false;
          });
          if (matchIdx >= 0) {
            return events.map((e, idx) => idx === matchIdx ? {
              ...e,
              ...event,
              started_at: e.started_at ?? event.started_at,
              duration_ms: event.duration_ms ?? (event.completed_at && e.started_at ? (event.completed_at - e.started_at) * 1000 : e.duration_ms),
            } : e);
          }
          return [...events, event];
        };

        const requests = state.traceHistory.map(t => {
          if (t.request_id === request_id) {
            return {
              ...t,
              events: updateEvents(t.events),
              updatedAt: Date.now(),
              isActive: event.status !== 'CANCELLED' && event.status !== 'COMPLETED',
            };
          }
          return t;
        });

        // Also update active trace if it matches
        const activeTrace = state.activeTrace?.request_id === request_id
          ? { ...state.activeTrace, events: updateEvents(state.activeTrace.events), updatedAt: Date.now() }
          : state.activeTrace;

        return {
          traceHistory: requests,
          activeTrace,
        };
      });
    },
    
    updateTraceEvent: (request_id: string, event_id: string, updates: Partial<TraceEvent>) => {
      set((state) => {
        const updateInRequest = (t: TraceRequest): TraceRequest => {
          const events = t.events.map(e => 
            e.event_id === event_id ? { ...e, ...updates } : e
          );
          return { ...t, events, updatedAt: Date.now() };
        };
        
        const newHistory = state.traceHistory.map(t => 
          t.request_id === request_id ? updateInRequest(t) : t
        );
        
        const newActive = state.activeTrace?.request_id === request_id
          ? updateInRequest(state.activeTrace)
          : state.activeTrace;
        
        return { traceHistory: newHistory, activeTrace: newActive };
      });
    },
    
    toggleTracePanel: () => set((state) => ({ isTracePanelOpen: !state.isTracePanelOpen })),
    
    setTraceFilter: (filter: string) => set({ traceFilter: filter }),
    
    clearTraceHistory: () => set({ traceHistory: [], activeTrace: null }),
    
    getActiveEvents: () => {
      const { activeTrace } = get();
      return activeTrace?.events || [];
    },
    
    getFilteredEvents: () => {
      const { activeTrace, traceFilter } = get();
      if (!traceFilter) return activeTrace?.events || [];
      
      return (activeTrace?.events || []).filter(e => 
        e.event_type.toLowerCase().includes(traceFilter.toLowerCase()) ||
        e.summary.toLowerCase().includes(traceFilter.toLowerCase())
      );
    },
    
    getEventCount: () => {
      return get().activeTrace?.events.length || 0;
    },
    
    getDurationMs: () => {
      const { activeTrace } = get();
      if (!activeTrace || activeTrace.events.length === 0) return 0;
      
      const first = activeTrace.events[0];
      const last = activeTrace.events[activeTrace.events.length - 1];
      
      if (first.started_at && last.completed_at) {
        return (last.completed_at - first.started_at) * 1000;
      }
      
      return Date.now() - activeTrace.createdAt;
    },
  })
);
