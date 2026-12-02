/**
 * IndexedDB 数据库封装
 * 梨最好食小说创作软件 - 本地数据持久化
 */

const DB_NAME = 'lizuihaoshi-db';
const DB_VERSION = 3;
const OLD_DB_NAME = 'lizuhaoshi-db';

// 存储对象名称
export const STORES = {
  NOVELS: 'novels',
  CHAPTERS: 'chapters',
  SETTINGS: 'settings',
  INCUBATION_PROJECTS: 'incubation_projects',
  // V22.19 孵化中心 Phase 9：卡池 / 生成记录 / 质量检查记录 / 反馈学习记录
  CARD_POOL: 'card_pool',
  GENERATION_RECORDS: 'generation_records',
  QUALITY_RECORDS: 'quality_records',
  FEEDBACK_RECORDS: 'feedback_records',
} as const;

// 数据库连接实例
let dbInstance: IDBDatabase | null = null;
let migrationDone = false;

/**
 * 旧库迁移：检测若存在旧版 lizuhaoshi-db 则提取数据写入新库并删除旧库
 *
 * TODO: 此迁移逻辑为 v1.0.0 拼写修正的向后兼容代码，
 * 计划于 v1.1.0 或测试稳定两个版本后移除此迁移检测。
 * 移除时一并删除 OLD_DB_NAME 常量、migrationDone 标志位及 migrateOldDB 函数，
 * 并清理 openDB() 中的 migrateOldDB() 调用。
 */
async function migrateOldDB(): Promise<void> {
  if (migrationDone) return;
  migrationDone = true;

  return new Promise((resolve) => {
    const checkReq = indexedDB.open(OLD_DB_NAME);
    checkReq.onsuccess = async () => {
      const oldDB = checkReq.result;
      const storeNames = Array.from(oldDB.objectStoreNames);
      if (storeNames.length === 0) {
        oldDB.close();
        indexedDB.deleteDatabase(OLD_DB_NAME);
        resolve();
        return;
      }
      const newDB = await openDB();
      const tx = newDB.transaction(storeNames, 'readwrite');
      storeNames.forEach((storeName) => {
        const oldTx = oldDB.transaction(storeName, 'readonly');
        const oldStore = oldTx.objectStore(storeName);
        const getAllReq = oldStore.getAll();
        getAllReq.onsuccess = () => {
          const items = getAllReq.result || [];
          const newStore = tx.objectStore(storeName);
          items.forEach((item) => newStore.put(item));
        };
      });
      tx.oncomplete = () => {
        oldDB.close();
        indexedDB.deleteDatabase(OLD_DB_NAME);
        resolve();
      };
      tx.onerror = () => {
        oldDB.close();
        resolve();
      };
    };
    checkReq.onerror = () => resolve();
  });
}

/**
 * 打开/初始化数据库
 */
export async function openDB(): Promise<IDBDatabase> {
  if (dbInstance) return dbInstance;

  await migrateOldDB();

  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION);

    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      dbInstance = request.result;
      // 连接可能被浏览器回收（WebView 挂起/存储压力）或版本变更关闭，
      // 及时感知并把缓存实例置空，避免后续操作拿着死连接报
      // 「The database connection is closing」
      dbInstance.onclose = () => {
        dbInstance = null;
      };
      dbInstance.onversionchange = () => {
        try {
          dbInstance?.close();
        } catch {
          // 忽略关闭异常
        }
        dbInstance = null;
      };
      resolve(request.result);
    };

    request.onupgradeneeded = (event) => {
      const db = (event.target as IDBOpenDBRequest).result;

      // 创建小说存储对象
      if (!db.objectStoreNames.contains(STORES.NOVELS)) {
        const novelStore = db.createObjectStore(STORES.NOVELS, { keyPath: 'id' });
        novelStore.createIndex('title', 'title', { unique: false });
        novelStore.createIndex('status', 'status', { unique: false });
        novelStore.createIndex('updatedAt', 'updatedAt', { unique: false });
      }

      // 创建章节存储对象
      if (!db.objectStoreNames.contains(STORES.CHAPTERS)) {
        const chapterStore = db.createObjectStore(STORES.CHAPTERS, { keyPath: 'id' });
        chapterStore.createIndex('novelId', 'novelId', { unique: false });
        chapterStore.createIndex('order', 'order', { unique: false });
      }

      // 创建设置存储对象
      if (!db.objectStoreNames.contains(STORES.SETTINGS)) {
        db.createObjectStore(STORES.SETTINGS, { keyPath: 'key' });
      }

      // 创建孵化项目存储对象（书架 → 新建孵化项目 → 选择创作来源）
      if (!db.objectStoreNames.contains(STORES.INCUBATION_PROJECTS)) {
        db.createObjectStore(STORES.INCUBATION_PROJECTS, { keyPath: 'project_id' });
      }

      // V22.19 孵化中心 Phase 9：卡池 / 生成记录 / 质量检查记录 / 反馈学习记录
      if (!db.objectStoreNames.contains(STORES.CARD_POOL)) {
        db.createObjectStore(STORES.CARD_POOL, { keyPath: 'id' });
      }
      if (!db.objectStoreNames.contains(STORES.GENERATION_RECORDS)) {
        db.createObjectStore(STORES.GENERATION_RECORDS, { keyPath: 'id' });
      }
      if (!db.objectStoreNames.contains(STORES.QUALITY_RECORDS)) {
        db.createObjectStore(STORES.QUALITY_RECORDS, { keyPath: 'id' });
      }
      if (!db.objectStoreNames.contains(STORES.FEEDBACK_RECORDS)) {
        db.createObjectStore(STORES.FEEDBACK_RECORDS, { keyPath: 'id' });
      }
    };
  });
}

/**
 * 关闭数据库连接
 */
export function closeDB(): void {
  if (dbInstance) {
    dbInstance.close();
    dbInstance = null;
  }
}

/**
 * 连接失效判定：连接被关闭后继续开事务会抛
 * InvalidStateError / 「The database connection is closing」
 */
function isStaleConnectionError(err: unknown): boolean {
  const e = err as { name?: string; message?: string };
  const msg = String(e?.message || '');
  return e?.name === 'InvalidStateError' || msg.includes('database connection is closing');
}

/**
 * 通用执行器：连接失效时重置缓存实例并重开重试一次（自愈）。
 * 典型场景：拆书等长耗时操作期间连接被浏览器回收，写回结果时连接已死。
 */
async function withDB<T>(op: (db: IDBDatabase) => Promise<T>): Promise<T> {
  let db = await openDB();
  try {
    return await op(db);
  } catch (err) {
    if (!isStaleConnectionError(err)) throw err;
    dbInstance = null;
    db = await openDB();
    return op(db);
  }
}

/**
 * 添加数据
 */
export async function add<T>(storeName: string, data: T): Promise<T> {
  return withDB(async (db) => {
    return new Promise<T>((resolve, reject) => {
      const transaction = db.transaction(storeName, 'readwrite');
      const store = transaction.objectStore(storeName);
      const request = store.add(data);

      request.onsuccess = () => resolve(data);
      request.onerror = () => reject(request.error);
    });
  });
}

/**
 * 更新数据
 */
export async function put<T>(storeName: string, data: T): Promise<T> {
  return withDB(async (db) => {
    return new Promise<T>((resolve, reject) => {
      const transaction = db.transaction(storeName, 'readwrite');
      const store = transaction.objectStore(storeName);
      const request = store.put(data);

      request.onsuccess = () => resolve(data);
      request.onerror = () => reject(request.error);
    });
  });
}

/**
 * 删除数据
 */
export async function remove(storeName: string, id: string): Promise<void> {
  return withDB(async (db) => {
    return new Promise<void>((resolve, reject) => {
      const transaction = db.transaction(storeName, 'readwrite');
      const store = transaction.objectStore(storeName);
      const request = store.delete(id);

      request.onsuccess = () => resolve();
      request.onerror = () => reject(request.error);
    });
  });
}

/**
 * 根据 ID 获取数据
 */
export async function get<T>(storeName: string, id: string): Promise<T | undefined> {
  return withDB(async (db) => {
    return new Promise<T | undefined>((resolve, reject) => {
      const transaction = db.transaction(storeName, 'readonly');
      const store = transaction.objectStore(storeName);
      const request = store.get(id);

      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  });
}

/**
 * 获取所有数据
 */
export async function getAll<T>(storeName: string): Promise<T[]> {
  return withDB(async (db) => {
    return new Promise<T[]>((resolve, reject) => {
      const transaction = db.transaction(storeName, 'readonly');
      const store = transaction.objectStore(storeName);
      const request = store.getAll();

      request.onsuccess = () => resolve(request.result || []);
      request.onerror = () => reject(request.error);
    });
  });
}

/**
 * 根据索引查询数据
 */
export async function getByIndex<T>(
  storeName: string,
  indexName: string,
  value: IDBValidKey
): Promise<T[]> {
  return withDB(async (db) => {
    return new Promise<T[]>((resolve, reject) => {
      const transaction = db.transaction(storeName, 'readonly');
      const store = transaction.objectStore(storeName);
      const index = store.index(indexName);
      const request = index.getAll(value);

      request.onsuccess = () => resolve(request.result || []);
      request.onerror = () => reject(request.error);
    });
  });
}

/**
 * 清空存储对象
 */
export async function clear(storeName: string): Promise<void> {
  return withDB(async (db) => {
    return new Promise<void>((resolve, reject) => {
      const transaction = db.transaction(storeName, 'readwrite');
      const store = transaction.objectStore(storeName);
      const request = store.clear();

      request.onsuccess = () => resolve();
      request.onerror = () => reject(request.error);
    });
  });
}

/**
 * 批量添加/更新数据
 */
export async function putBatch<T>(storeName: string, data: T[]): Promise<T[]> {
  return withDB(async (db) => {
    return new Promise<T[]>((resolve, reject) => {
      const transaction = db.transaction(storeName, 'readwrite');
      const store = transaction.objectStore(storeName);

      const promises = data.map((item) => {
        return new Promise<void>((res, rej) => {
          const request = store.put(item);
          request.onsuccess = () => res();
          request.onerror = () => rej(request.error);
        });
      });

      transaction.oncomplete = () => resolve(data);
      transaction.onerror = () => reject(transaction.error);

      Promise.all(promises).catch(reject);
    });
  });
}

/**
 * 检查数据库是否可用
 */
export function isIndexedDBAvailable(): boolean {
  return typeof indexedDB !== 'undefined';
}

/**
 * 删除整个数据库
 */
export async function deleteDB(): Promise<void> {
  closeDB();
  return new Promise((resolve, reject) => {
    const request = indexedDB.deleteDatabase(DB_NAME);
    request.onsuccess = () => resolve();
    request.onerror = () => reject(request.error);
    request.onblocked = () => reject(new Error('Database deletion blocked'));
  });
}

export async function getModifiedChapters(): Promise<Array<{id: string; novelId: string; savedAt: string; content: string; title: string}>> {
  return withDB(async (db) => {
    return new Promise((resolve, reject) => {
      const transaction = db.transaction(STORES.CHAPTERS, 'readonly');
      const store = transaction.objectStore(STORES.CHAPTERS);
      const request = store.getAll();
      request.onsuccess = () => {
        const chapters = request.result.filter((ch: any) => ch._offlineModified);
        resolve(chapters);
      };
      request.onerror = () => reject(request.error);
    });
  });
}

export async function markOfflineModified(chapterId: string, modified: boolean): Promise<void> {
  return withDB(async (db) => {
    return new Promise<void>((resolve, reject) => {
      const transaction = db.transaction(STORES.CHAPTERS, 'readwrite');
      const store = transaction.objectStore(STORES.CHAPTERS);
      const request = store.get(chapterId);
      request.onsuccess = () => {
        const chapter = request.result;
        if (chapter) {
          chapter._offlineModified = modified;
          store.put(chapter);
        }
        resolve();
      };
      request.onerror = () => reject(request.error);
    });
  });
}
