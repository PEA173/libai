/**
 * 响应解包口径（唯一真源）—— api 层的返回只认这两把钳子
 *
 * 背景：client.ts 的 responseInterceptor 末尾 `return response.data`，
 * 所以经 client / aiClient 拿到的返回值**已经是**后端信封 `{ code, message, data }`，
 * 业务负载在 `res.data`，不在 `res.data.data`。
 *
 * 2026 年 T-265 实测事故（本文件存在的理由）：
 *   api/cover.ts 的 analyzeCoverStyle 写成
 *     const d = res?.data ?? res;   // d = 信封里的负载，这一层是对的
 *     ... d.data ...                // 又取一层 → 恒为 undefined
 *   于是每次分析都拿到空 style，界面显示「没读到可用字段」，而后端明明返回了完整数据。
 * 根因不是某个字段名写错，而是「该解几层」这件事散落在每个调用点各自猜：
 * 猜错的写法不抛错、不报错，只是永远拿不到字段（静默 bug）。
 *
 * 两个函数的用法边界：
 * - unwrapPayload(res)：**默认用它**。res 是拦截器交付的信封 → 返回 res.data；
 *   res 本身没有 data 键（裸对象 / 裸数组 / 标量 / 直接返回的业务对象）→ 原样返回。
 *   `{ code: 0, data: null }` 这种「负载就是 null」如实返回 null，
 *   不会退化成整个信封（否则调用方会拿着 {code,message,data} 当业务对象用）。
 * - unwrapData(res)：只有在你手里的东西**可能没过拦截器**（原始 AxiosResponse，
 *   同时带 status / headers / config）时才用它：先取 .data，再按上面的口径解包。
 *
 * 不要在调用点再写 `res.data?.data ?? res.data`：那是在赌「负载里刚好没有 data 键」，
 * 赌赢了只是侥幸，赌输了就是又一个「界面永远拿不到字段」的隐性 bug。
 * （client.ts 里历史遗留的同名 unwrapData 也是这种靠 ?? 兜底的赌法，新代码一律走本文件。）
 *
 * T-273 定案：client.ts 的两处 `??` 保留不动——api/client.ts:156 的 unwrapData 和
 * api/client.ts:491（响应拦截器内部）是「剥壳这件事本身」发生的边界，改成走本文件等于
 * 让解包层依赖被解包层，风险大于收益。调用点一律用本文件，别再往那两处加新分支。
 */

/** 原始 AxiosResponse 的识别特征：拦截器解包后不会同时留下这三个键 */
function looksLikeRawAxiosResponse(res: unknown): boolean {
  if (res === null || typeof res !== 'object') return false;
  const r = res as Record<string, unknown>;
  return 'status' in r && 'headers' in r && 'config' in r;
}

/**
 * 按「拦截器已解包」的前提取业务负载。
 *
 * - `unwrapPayload({ code: 0, message: 'ok', data: { a: 1 } })` → `{ a: 1 }`
 * - `unwrapPayload({ code: 0, data: null })` → `null`（不是 undefined，也不是整个信封）
 * - `unwrapPayload({ a: 1 })` / 裸数组 / 标量 → 原样返回
 */
export function unwrapPayload<T = any>(res: unknown): T {
  if (res === null || res === undefined || typeof res !== 'object') {
    return res as T;
  }
  const box = res as Record<string, unknown>;
  // 用自有属性判断：数组/字面量对象本来就没有 data 键，原样返回即可
  return (Object.prototype.hasOwnProperty.call(box, 'data') ? box.data : box) as T;
}

/**
 * 兼容「还没过拦截器」的原始 AxiosResponse：先取 .data（HTTP body = 信封），
 * 再按 unwrapPayload 的口径取负载。已经解包过的信封传进来也是安全的（等价于 unwrapPayload）。
 *
 * 注意：unwrapPayload 不能拿来处理原始 AxiosResponse —— 它只会返回信封那一层
 * （AxiosResponse 的 data 键），不会误把 status 当 data，但也拿不到业务负载。
 */
export function unwrapData<T = any>(res: unknown): T {
  const raw = looksLikeRawAxiosResponse(res) ? (res as Record<string, unknown>).data : res;
  return unwrapPayload<T>(raw);
}
