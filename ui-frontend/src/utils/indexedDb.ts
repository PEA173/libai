/**
 * IndexedDB 存储工具
 * 支持 IndexedDB，失败时自动降级到 localStorage
 */

const DB_NAME = 'lizuihaoshi_db';
const DB_VERSION = 1;

export const STORES = {
  CHAT_HISTORY: 'chat_history',
  STYLE_PROFILES: 'style_profiles',
  DE_AI_RESULTS: 'de_ai_results',
  NOVEL_ANALYSIS: 'novel_analysis',
} as const;

let dbInstance: IDBDatabase | null = null;
let useIndexedDB: boolean | null = null; // null = 未检测, true/false = 已检测

/**
 * 检测 IndexedDB 是否可用
 */
function isIndexedDBAvailable(): boolean {
  try {
    return typeof indexedDB !== 'undefined' && indexedDB !== null;
  } catch {
    return false;
  }
}

/**
 * 获取或初始化 IndexedDB 连接
 */
async function getDB(): Promise<IDBDatabase | null> {
  if (useIndexedDB === false) return null;
  if (dbInstance) return dbInstance;

  if (!isIndexedDBAvailable()) {
    useIndexedDB = false;
    return null;
  }

  try {
    dbInstance = await new Promise<IDBDatabase>((resolve, reject) => {
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = (event) => {
        const db = (event.target as IDBOpenDBRequest).result;
        Object.values(STORES).forEach((storeName) => {
          if (!db.objectStoreNames.contains(storeName)) {
            db.createObjectStore(storeName);
          }
        });
      };
      request.onsuccess = (event) => {
        useIndexedDB = true;
        resolve((event.target as IDBOpenDBRequest).result);
      };
      request.onerror = () => {
        useIndexedDB = false;
        reject(new Error('IndexedDB 打开失败'));
      };
    });
    return dbInstance;
  } catch {
    useIndexedDB = false;
    return null;
  }
}

// ==================== 降级：localStorage 工具 ====================

function lsGet(key: string): string | null {
  try { return localStorage.getItem(key); } catch { return null; }
}
function lsSet(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch (e) { console.warn("[indexedDb] lsSet failed:", e); }
}
function lsRemove(key: string) {
  try { localStorage.removeItem(key); } catch (e) { console.warn("[indexedDb] lsRemove failed:", e); }
}

// ==================== 统一 API：自动降级 ====================

export async function dbGet<T>(storeName: string, key: string): Promise<T | null> {
  const db = await getDB();
  if (db) {
    try {
      return await new Promise<T | null>((resolve) => {
        const tx = db.transaction(storeName, 'readonly');
        const store = tx.objectStore(storeName);
        const req = store.get(key);
        req.onsuccess = () => resolve(req.result ?? null);
        req.onerror = () => resolve(null);
      });
    } catch { return null; }
  }
  // 降级到 localStorage
  const raw = lsGet(key);
  if (!raw) return null;
  try { return JSON.parse(raw) as T; } catch { return null; }
}

export async function dbSet<T>(storeName: string, key: string, value: T): Promise<void> {
  const db = await getDB();
  if (db) {
    try {
      await new Promise<void>((resolve) => {
        const tx = db.transaction(storeName, 'readwrite');
        tx.objectStore(storeName).put(value, key);
        tx.oncomplete = () => resolve();
        tx.onerror = () => resolve();
      });
      return;
    } catch (e) {
      console.warn("[indexedDb] idbSet failed, falling back:", e);
    }
  }
  // 降级到 localStorage
  try { lsSet(key, JSON.stringify(value)); } catch (e) { console.warn("[indexedDb] lsSet fallback failed:", e); }
}

export async function dbDelete(storeName: string, key: string): Promise<void> {
  const db = await getDB();
  if (db) {
    try {
      await new Promise<void>((resolve) => {
        const tx = db.transaction(storeName, 'readwrite');
        tx.objectStore(storeName).delete(key);
        tx.oncomplete = () => resolve();
        tx.onerror = () => resolve();
      });
      return;
    } catch (e) {
      console.warn("[indexedDb] idbSet failed, falling back:", e);
    }
  }
  lsRemove(key);
}

export async function dbGetAll<T>(storeName: string): Promise<Array<{ key: string; value: T }>> {
  const db = await getDB();
  if (db) {
    try {
      return await new Promise<Array<{ key: string; value: T }>>((resolve) => {
        const tx = db.transaction(storeName, 'readonly');
        const req = tx.objectStore(storeName).openCursor();
        const results: Array<{ key: string; value: T }> = [];
        req.onsuccess = (event) => {
          const cursor = (event.target as IDBRequest).result as IDBCursorWithValue | null;
          if (cursor) {
            results.push({ key: String(cursor.key), value: cursor.value });
            cursor.continue();
          } else {
            resolve(results);
          }
        };
        req.onerror = () => resolve([]);
      });
    } catch { return []; }
  }
  // 降级：从 localStorage 读取
  const prefix = storeName + '_';
  const results: Array<{ key: string; value: T }> = [];
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i);
    if (key && key.startsWith(prefix)) {
      const raw = lsGet(key);
      if (raw) {
        try { results.push({ key, value: JSON.parse(raw) as T }); } catch (e) { console.warn("[indexedDb] parse failed:", e); }
      }
    }
  }
  return results;
}
