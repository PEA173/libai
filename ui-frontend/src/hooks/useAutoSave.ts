import { useEffect, useRef, useCallback } from 'react';
import { useSettingsStore, useUIStore } from '../stores';
import { put, STORES } from '../utils/idb';

export function useAutoSave(
  saveCallback: () => Promise<void> | void,
  dependencies: any[] = [],
  getPersistData?: () => { id: string; content: string; title: string; novelId: string; updatedAt: string } | null
) {
  const { autoSave, autoSaveInterval } = useSettingsStore();
  const { setSaving, setLastSavedAt } = useUIStore();
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastDepsRef = useRef<any[]>([...dependencies]);
  const lastConfigRef = useRef({ autoSave, autoSaveInterval });

  // Keep the latest callbacks without changing the active timer on each editor render.
  const saveCallbackRef = useRef(saveCallback);
  saveCallbackRef.current = saveCallback;
  const getPersistDataRef = useRef(getPersistData);
  getPersistDataRef.current = getPersistData;
  const setSavingRef = useRef(setSaving);
  setSavingRef.current = setSaving;
  const setLastSavedAtRef = useRef(setLastSavedAt);
  setLastSavedAtRef.current = setLastSavedAt;

  const save = useCallback(async () => {
    setSavingRef.current(true);
    try {
      await saveCallbackRef.current();
      setLastSavedAtRef.current(new Date().toISOString());

      const persistData = getPersistDataRef.current;
      if (persistData) {
        const data = persistData();
        if (data) {
          await put(STORES.CHAPTERS, data);
        }
      }
    } catch (error) {
      console.error('Auto save failed:', error);
    } finally {
      setSavingRef.current(false);
    }
  }, []);

  // Compare dependency values on every render, but only replace the timer when
  // a dependency or autosave setting actually changes. `dependencies` is commonly
  // passed as an inline array; cleaning up on each new array identity cancels saves.
  useEffect(() => {
    const hasChanged =
      dependencies.length !== lastDepsRef.current.length ||
      dependencies.some((dep, i) => dep !== lastDepsRef.current[i]);
    const configChanged =
      autoSave !== lastConfigRef.current.autoSave ||
      autoSaveInterval !== lastConfigRef.current.autoSaveInterval;
    const hasUnsaved = dependencies.includes('unsaved');
    const needsFallbackTimer = autoSave && hasUnsaved && timeoutRef.current === null;

    lastDepsRef.current = [...dependencies];
    lastConfigRef.current = { autoSave, autoSaveInterval };

    if (!hasChanged && !configChanged && !needsFallbackTimer) return;

    if (timeoutRef.current !== null) {
      clearTimeout(timeoutRef.current);
      timeoutRef.current = null;
    }

    if (autoSave) {
      timeoutRef.current = setTimeout(() => {
        timeoutRef.current = null;
        void save();
      }, autoSaveInterval);
    }
  });

  // The pending timer survives ordinary rerenders but never fires after unmount.
  useEffect(() => () => {
    if (timeoutRef.current !== null) {
      clearTimeout(timeoutRef.current);
      timeoutRef.current = null;
    }
  }, []);

  return { save };
}
