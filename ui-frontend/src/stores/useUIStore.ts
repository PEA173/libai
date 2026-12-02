import { create } from 'zustand';

type DrawerType = 'outline' | 'characters' | 'world' | 'foreshadow' | 'causality' | 'truthFiles' | 'timeline' | 'emotionCurve' | 'memos' | null;

const UI_PERSIST_KEY = 'lizuihaoshi_ui_persist_v1';
function loadPersist(): Partial<UIState> {
  try {
    const raw = localStorage.getItem(UI_PERSIST_KEY);
    if (!raw) return {};
    const p = JSON.parse(raw);
    return {
      isImmersiveMode: !!p.isImmersiveMode,
      activeDrawer: p.activeDrawer ?? null,
    };
  } catch { return {}; }
}
function savePersist(state: UIState) {
  try {
    localStorage.setItem(UI_PERSIST_KEY, JSON.stringify({
      isImmersiveMode: state.isImmersiveMode,
      activeDrawer: state.activeDrawer,
    }));
  } catch { /* ignore */ }
}

interface UIState {
  // Drawers
  activeDrawer: DrawerType;
  drawerData: Record<string, any>;
  
  // Modals
  isCreateNovelModalOpen: boolean;
  isImportModalOpen: boolean;
  isSettingsModalOpen: boolean;
  isCookieModalOpen: boolean;  // Cookie 快捷授权弹窗
  
  // Editor
  isImmersiveMode: boolean;
  isSaving: boolean;
  lastSavedAt: string | null;

  // 灵感暂存箱下载模式
  isCartDownloadingMode: boolean;
  
  // Actions
  openDrawer: (type: DrawerType, data?: Record<string, any>) => void;
  closeDrawer: () => void;
  
  toggleCreateNovelModal: (open: boolean) => void;
  toggleImportModal: (open: boolean) => void;
  toggleSettingsModal: (open: boolean) => void;
  setCookieModalOpen: (open: boolean) => void;
  setCartDownloadingMode: (active: boolean) => void;
  
  setImmersiveMode: (immersive: boolean) => void;
  setSaving: (saving: boolean) => void;
  setLastSavedAt: (time: string | null) => void;
}

const _persistInit = loadPersist();
export const useUIStore = create<UIState>((set) => ({
  activeDrawer: (_persistInit.activeDrawer as DrawerType) ?? null,
  drawerData: {},
  
  isCreateNovelModalOpen: false,
  isImportModalOpen: false,
  isSettingsModalOpen: false,
  isCookieModalOpen: false,
  
  isImmersiveMode: !!_persistInit.isImmersiveMode,
  isSaving: false,
  lastSavedAt: null,

  isCartDownloadingMode: false,
  
  openDrawer: (type, data = {}) => set((s) => { const ns = { activeDrawer: type, drawerData: data }; savePersist({ ...s, ...ns } as UIState); return ns; }),
  closeDrawer: () => set((s) => { savePersist({ ...s, activeDrawer: null, drawerData: {} } as UIState); return { activeDrawer: null, drawerData: {} }; }),
  
  toggleCreateNovelModal: (isCreateNovelModalOpen) => set({ isCreateNovelModalOpen }),
  toggleImportModal: (isImportModalOpen) => set({ isImportModalOpen }),
  toggleSettingsModal: (isSettingsModalOpen) => set({ isSettingsModalOpen }),
  setCookieModalOpen: (isCookieModalOpen) => set({ isCookieModalOpen }),
  setCartDownloadingMode: (isCartDownloadingMode) => set({ isCartDownloadingMode }),
  
  setImmersiveMode: (isImmersiveMode) => set((s) => { savePersist({ ...s, isImmersiveMode } as UIState); return { isImmersiveMode }; }),
  setSaving: (isSaving) => set({ isSaving }),
  setLastSavedAt: (lastSavedAt) => set({ lastSavedAt }),
}));
