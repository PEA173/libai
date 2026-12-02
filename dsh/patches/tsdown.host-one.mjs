/**
 * 单包 host 构建配置（dsh_patch.py 以 --config 传入，用上游自己的 tsdown 选项）。
 * 与仓库根 tsdown.config.ts 的 host 选项逐项一致，只是把 workspace 收窄到一个包：
 *   entry lib/types/{index,startup}.js → outDir lib、esm、node/es2024、dts 关、clean 关。
 * 实测：对未改动的包重跑本配置，产出 lib/index.js 与本机既有产物 sha256 完全一致。
 */
export default {
  workspace: [process.env.LZH_BUILD_PKG],
  entry: ['lib/types/{index,startup}.js'],
  outDir: 'lib',
  format: ['esm'],
  platform: 'node',
  target: 'es2024',
  fixedExtension: false,
  dts: false,
  clean: false,
}
