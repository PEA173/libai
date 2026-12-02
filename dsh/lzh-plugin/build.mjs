#!/usr/bin/env node
/**
 * 构建脚本：把 src/ 打成两个产物，输出宿主可加载的 lib/client.js。
 *
 * 产物形态由内核决定（packages/client/tsdown.client.ts 顶部注释）：
 * 客户端 entry 必须是 `window.__ModuleLoader__.load({ id, factory: (require) => ... })`
 * 的闭包工厂 —— 外部依赖（react 等）只能通过注入的 require 取，不能打进包里。
 * 内核只把插件的 ./client 产物读成 combo 脚本下发（packages/client/modules/src/index.ts
 * 的 resolveMeta/combo 逻辑），**运行时取不到同目录的其它静态文件**，所以 React 19 岛屿
 * 必须内联进这一个产物里。
 *
 * 两条已知坑（T-095 记的）：
 *  - pnpm 对 `file:` 依赖是复制不是链接 → 改完源码必须重新建 junction 或重装；
 *  - 内核按「启动时的 rev」供给客户端产物 → 改完必须重启内核进程。
 *
 * 用法：node build.mjs [--watch-free]
 */
import fs from "node:fs/promises";
import path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, "..", "..");
const frontendModules = path.join(repo, "ui-frontend", "node_modules");

const requireFrontend = createRequire(path.join(repo, "ui-frontend", "package.json"));
/** esbuild 用仓库前端那份（不额外装依赖）。 */
const { build } = requireFrontend("esbuild");
const reactVersion = requireFrontend("react/package.json").version;
const reactDomVersion = requireFrontend("react-dom/package.json").version;
if (reactVersion.split(".")[0] !== "19" || reactDomVersion !== reactVersion) {
  throw new Error("build.mjs: 岛屿要求 ui-frontend 的 react/react-dom 是同一版 React 19，实际 " + reactVersion + " / " + reactDomVersion);
}

const GENERATED = path.join(here, "src", "generated");
const ISLAND_FILE = path.join(GENERATED, "island19.iife.txt");

/** 第一步：把 React 19 岛屿打成 IIFE 文本（自带运行时，末尾挂到 window）。 */
const islandResult = await build({
  entryPoints: [path.join(here, "src", "island", "island19.jsx")],
  bundle: true,
  write: false,
  format: "iife",
  globalName: "LZH_ISLAND_19",
  jsx: "automatic",
  jsxImportSource: "react",
  define: { "process.env.NODE_ENV": '"production"' },
  nodePaths: [frontendModules],
  target: ["es2020"],
  minify: true,
  legalComments: "none",
  logLevel: "warning",
  footer: { js: "window.LZH_ISLAND_19 = LZH_ISLAND_19;" },
});
const islandCode = islandResult.outputFiles[0].text;
await fs.mkdir(GENERATED, { recursive: true });
await fs.writeFile(ISLAND_FILE, islandCode, "utf8");

/** 第二步：把宿主半边打成 CJS，再套上内核要的闭包工厂外壳。 */
const hostResult = await build({
  entryPoints: [path.join(here, "src", "client.js")],
  bundle: true,
  write: false,
  format: "cjs",
  platform: "browser",
  target: ["es2020"],
  external: ["react", "react-dom", "react-dom/client", "react/jsx-runtime"],
  loader: { ".txt": "text" },
  define: { "process.env.NODE_ENV": '"production"' },
  legalComments: "none",
  logLevel: "warning",
});
const hostBody = hostResult.outputFiles[0].text;

const artifact = [
  "/**",
  " * 生成文件，不要手改：源码在 src/，构建命令 node build.mjs。",
  " * 本文件由 esbuild 生成：宿主半边（CJS）+ 内联的 React " + reactVersion + " 岛屿 + 内核要求的闭包工厂外壳。",
  " */",
  "window.__ModuleLoader__.load({",
  '  id: "@lzh/lzh-plugin",',
  "  factory: (require) => {",
  "    var module = { exports: {} };",
  "    var exports = module.exports;",
  "    (function (module, exports, require) {",
  hostBody,
  "    })(module, exports, require);",
  "    return module.exports;",
  "  },",
  "});",
  "",
].join("\n");

await fs.writeFile(path.join(here, "lib", "client.js"), artifact, "utf8");

const kb = (n) => (n / 1024).toFixed(1) + " KB";
console.log("[build] island  " + kb(Buffer.byteLength(islandCode)) + "  react " + reactVersion + " → " + path.relative(repo, ISLAND_FILE));
console.log("[build] client  " + kb(Buffer.byteLength(artifact)) + " → " + path.relative(repo, path.join(here, "lib", "client.js")));
