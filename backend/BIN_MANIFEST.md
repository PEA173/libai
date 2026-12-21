# backend/bin 二进制清单（该目录已从 git 跟踪中移出）

`backend/bin/` 已加入 `.gitignore`，文件在本地磁盘上、不进版本库；新环境需要自己放回。
llama.cpp 侧文件来源：ggml-org/llama.cpp 官方 release b13581 的
`llama-b13581-bin-win-cpu-x64.zip`（2026-12-22 为 v1.0.72 打包补齐，只取
ggml*.dll + llama-server/quantize/cli 及其 impl/common/mtmd/libomp）。
`ollama.exe` 按可选引擎口径不随包（extraResources 排除），`sd-server/` 为本地生图引擎子目录。
打包门禁 scripts/release/release.ps1 按下表逐文件校验字节数与 sha256 前 16。

| 文件 | 字节 | sha256（前 16） |
|---|---|---|
| ggml-base.dll | 892,416 | 9cb27eb0e2c54dfb |
| ggml-cpu-alderlake.dll | 1,545,728 | e6a2d38d852ac50b |
| ggml-cpu-cannonlake.dll | 1,783,296 | 4f1807ff108bb486 |
| ggml-cpu-cascadelake.dll | 1,751,040 | e07914263ab39811 |
| ggml-cpu-cooperlake.dll | 1,760,256 | ed5db0c2f1170639 |
| ggml-cpu-haswell.dll | 1,554,432 | 6e80df39f8934fff |
| ggml-cpu-icelake.dll | 1,761,792 | e0f881b6eb53165d |
| ggml-cpu-ivybridge.dll | 1,420,800 | ce1e8ef432a332e6 |
| ggml-cpu-piledriver.dll | 1,415,680 | c3c36aa2b047d258 |
| ggml-cpu-sandybridge.dll | 1,392,128 | d593c4ebc0eabe55 |
| ggml-cpu-sapphirerapids.dll | 2,040,320 | 410cba16408db54b |
| ggml-cpu-skylakex.dll | 1,775,104 | bd6febd11153f95c |
| ggml-cpu-sse42.dll | 1,014,272 | f681dbb80f0b0756 |
| ggml-cpu-x64.dll | 1,002,496 | ca41e33960c5ecbb |
| ggml-cpu-zen4.dll | 1,771,008 | 23312b7e29ae8e3d |
| ggml-rpc.dll | 253,952 | be0049315caa62a7 |
| ggml.dll | 78,848 | e649e39991c3c3b5 |
| libomp.dll | 856,064 | 1e4222f195d84e73 |
| llama-cli-impl.dll | 3,441,664 | 24404bebf5fca5c3 |
| llama-cli.exe | 9,728 | f4dd1825d2b72b70 |
| llama-common.dll | 8,915,456 | 5f11e34d12ecd428 |
| llama-quantize-impl.dll | 175,104 | 30fa11734585c171 |
| llama-quantize.exe | 10,240 | 6b9a71b2dabecc97 |
| llama-server-impl.dll | 10,655,232 | 60ed66eb72ff2d08 |
| llama-server.exe | 10,240 | a6be94f5286fddb4 |
| llama.dll | 4,719,104 | c29b2972fa6de226 |
| mtmd.dll | 3,515,904 | 230168cf7f085f00 |
| ollama.exe | 35,748,232 | 810e07aac848a83b |
| README.md | 1,500 | a52f585900894cfa |
