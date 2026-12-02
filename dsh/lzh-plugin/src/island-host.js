/**
 * React 19 岛屿的宿主挂载层（React 18 侧）。
 *
 * 为什么是「岛屿」：座位组件的 `require("react")` 恒为宿主那份 React 18
 * （内核 packages/client/web/src/platform.ts 的模块表），我们自己的 React 19 组件
 * 不能直接当座位成员。做法是在 React 18 渲染出的容器上再开一个独立 root。
 *
 * 岛脚本由 build.mjs 打包成 IIFE 文本内联在本文件所在的 bundle 里（内核只把
 * 插件的 ./client 产物拼成 combo 脚本下发，运行时**取不到**同目录的其它静态文件，
 * 所以岛必须内联，不能像探针那样再起一个静态服务）。
 */
import * as react from "react";
import islandCode from "./generated/island19.iife.txt";

let islandPromise = null;

function evaluate(code) {
  // 首选：直接求值（IIFE 末尾由构建脚本补 window.LZH_ISLAND_19 = ...）。
  try {
    // eslint-disable-next-line no-new-func
    new Function(code)();
    return window.LZH_ISLAND_19 !== undefined;
  } catch (err) {
    record("island-eval-failed: " + describe(err));
    return false;
  }
}

function describe(err) {
  return String((err && err.message) || err);
}

function record(note) {
  const slice = window.__LZH_UI_SLICE__ || (window.__LZH_UI_SLICE__ = {});
  slice.islandNote = note;
  console.warn("[lzh-plugin] " + note);
}

/** 取到岛模块（首次调用时求值并缓存）。 */
function loadIsland() {
  if (window.LZH_ISLAND_19 !== undefined) return Promise.resolve(window.LZH_ISLAND_19);
  if (islandPromise !== null) return islandPromise;
  islandPromise = new Promise((resolve) => {
    if (evaluate(islandCode) && window.LZH_ISLAND_19 !== undefined) {
      resolve(window.LZH_ISLAND_19);
      return;
    }
    // 兜底：页面 CSP 若禁止内联求值，改用 Blob 模块动态导入。
    try {
      const blob = new Blob([islandCode], { type: "text/javascript" });
      const url = URL.createObjectURL(blob);
      import(/* webpackIgnore: true */ url)
        .then(() => {
          URL.revokeObjectURL(url);
          resolve(window.LZH_ISLAND_19);
        })
        .catch((err) => {
          URL.revokeObjectURL(url);
          record("island-blob-failed: " + describe(err));
          resolve(undefined);
        });
    } catch (err) {
      record("island-unavailable: " + describe(err));
      resolve(undefined);
    }
  });
  return islandPromise;
}

/**
 * 岛屿容器：一个普通的 React 18 div，挂载后在其上开 React 19 的独立 root。
 * @returns 容器元素。
 */
export function IslandHost() {
  const ref = react.useRef(null);
  react.useEffect(() => {
    let dispose;
    let cancelled = false;
    loadIsland().then((island) => {
      if (cancelled || !island || ref.current === null) return;
      dispose = island.mount(ref.current);
    });
    return () => {
      cancelled = true;
      if (typeof dispose === "function") dispose();
    };
  }, []);
  return react.createElement("div", { className: "lzh-island-host", "data-lzh-island-host": "1", ref });
}
