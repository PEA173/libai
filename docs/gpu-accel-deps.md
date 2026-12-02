# 本地推理引擎 GPU 加速：依赖清单与方案（T-188）

> 目的：把「本地推理引擎到底能不能用显卡、用什么在跑、为什么这么选」变成可核实的事实，
> 而不是一句配置口号。本文只写核实过的数字；没有核实的地方直接标注「未核实」。

## 1. 依赖清单（Windows）

### 1.1 CUDA 12 路线（仅 NVIDIA）

| 文件 | 来源 | 体积 |
|---|---|---|
| `ggml-cuda.dll` | ggml-org/llama.cpp release `b11954` → `llama-b11954-bin-win-cuda-12.4-x64.zip`（整包 266.8 MB） | **单文件未逐字节核实**（该下载主机对 266 MB 包的 Range 读超时；整包体积取自 GitHub Release API，是实测值） |
| `cudart64_12.dll` / `cublas64_12.dll` / `cublasLt64_12.dll` | 同 release → `cudart-llama-bin-win-cuda-12.4-x64.zip`（整包 373.3 MB） | 同上（包级 373.3 MB 为实测） |
| Ollama 侧对应文件 | `<ollama.exe 同级>/lib/ollama/ggml-cuda.dll`（新版为 `lib/ollama/cuda_v12/ggml-cuda.dll`）+ 同目录 cudart/cublas | 见上 |

> Ollama 侧文件名不是猜的：本项目自带的 `backend/bin/ollama.exe`（Go 单文件）里内嵌着运行时库名，
> 实测 `strings` 能取到 `ggml-cuda.dll` / `ggml-vulkan.dll` / `ggml-hip.dll` / `ggml-base.dll` / `cuda_v12`，
> 以及 `OLLAMA_LLM_LIBRARY` / `OLLAMA_LIBRARY_PATH` / `CUDA_VISIBLE_DEVICES` / `GGML_VK_VISIBLE_DEVICES` 等开关。

- CUDA 12 的 Windows 驱动下限：**527.41**；CUDA 13：**580.65**（代码里为 `_CUDA_MIN_DRIVER`）。
- CUDA 13 起不再支持 Pascal/Volta：计算能力下限 **SM7.5**（代码里为 `_CUDA_MIN_COMPUTE`）。
  本机 GTX 1060 = **SM6.1**，所以「CUDA 13 运行库 + GTX 1060」必须判不兼容，理由要写进状态。
- CUDA 12 路线总增体积 ≈ **640 MB**（266.8 + 373.3）。

### 1.2 Vulkan 路线（NVIDIA / AMD / Intel 通用，不依赖 CUDA 工具包）

| 文件 | 来源 | 体积 |
|---|---|---|
| `ggml-vulkan.dll` | ggml-org/llama.cpp release `b11954` → `llama-b11954-bin-win-vulkan-x64.zip` | **40.04 MB**（解压后单文件，实测：读该 zip 的中央目录得出） |
| `vulkan-1.dll` | 显卡驱动自带（系统 `System32`） | 不随包；本机实测存在 |

- 该 zip 整包 **35.6 MB**（压缩后），另含 `llama-server-impl.dll` 9.54 MB、`llama-common.dll` 7.95 MB、
  CPU 变体 `ggml-cpu-*.dll` 若干（1.3–1.8 MB/个）。
- 参照：本项目现有 `backend/bin`（llama.cpp Windows **CPU** 包，29 个文件）合计 **69.9 MB**（本机实测）。

### 1.3 不在本次范围

`ggml-hip.dll`（ROCm，252.6 MB 包）、OpenVINO（99.5 MB）、SYCL（148.1 MB）、OpenCL-Adreno（13.3 MB，仅 ARM）。
体积/驱动门槛都比 Vulkan 高，且本项目没有对应验证环境，不写进方案。

## 2. 方案选择：丙（只带 Vulkan），CUDA 作为后续可选增量

| 方案 | 增体积 | 覆盖 | 联网 | 为什么不选 |
|---|---|---|---|---|
| 甲 随包带 CUDA | ≈640 MB | 仅 NVIDIA 且驱动够新 | 不需要 | 包体翻 9 倍；Pascal 及以上老卡用户装了大量用不上的 kernel；CUDA 13 还要再分一份，维护成本翻倍 |
| 乙 首次按显卡下载 | 0（首启后 ≈640 MB） | 仅 NVIDIA | **必须联网**，且要校验/断点/回滚 | 离线用户永远拿不到 GPU；首次体验被 640 MB 阻塞；必须另有 Vulkan 兜底，否则等于没有 GPU 支持 |
| **丙 只带 Vulkan（选它）** | **≈40 MB** | NVIDIA/AMD/Intel，Pascal 可用 | 不需要 | 覆盖最广、体积最小、无需 CUDA 工具包；代价是吞吐通常低于 CUDA，这一点在界面里不吹不黑，只写「用什么在跑」 |

**CPU 回退（三种必须说清楚的场景）**，实现见 `backend/app/core/ollama_manager.py: decide_accel()`：

1. **无 NVIDIA 显卡** → `cpu`，理由：「只能用一个 CPU：本机没有可用的 NVIDIA 显卡（nvidia-smi 未列出设备），没有 GPU 可用」。
2. **显卡太旧 / 架构不在运行库支持范围** → 若 CUDA 13 运行库 + SM6.x：理由写明
   「显卡架构 SM6.1 低于 CUDA 13 要求的 SM7.5（Pascal/Volta 已不在该运行库支持范围）」；
   有 `ggml-vulkan.dll` 时走 Vulkan，否则 `cpu`。
3. **驱动不匹配** → 理由写明「驱动 470.14 低于 CUDA 12 运行库要求的 527.41」；同样先看 Vulkan。
4. **GPU 后端起来就死**（库能找到但加载失败）→ 自动用 `OLLAMA_LLM_LIBRARY=cpu` + 清空
   `CUDA_VISIBLE_DEVICES`/`HIP_VISIBLE_DEVICES`/`GGML_VK_VISIBLE_DEVICES` 回退并**只重试一次**，
   状态 reason 写明「GPU 后端初始化失败（…），已自动回退 CPU 并重启一次」。

## 3. 探测 → 决策 → 验证（代码位置）

- `probe_hardware()`：显卡型号 / 驱动 / 总显存 / 可用显存 / 计算能力（一次 nvidia-smi 面，10 秒缓存）+ Vulkan 加载器。
- `probe_engine_libraries(engine)`：按**文件名**查 GPU 后端库在不在（`ggml-cuda.dll` / `ggml-vulkan.dll` / `cudart64_*`），
  ollama 找 `lib/ollama`（含 `cuda_v12`）子目录，llama-server 找 exe 同目录。
- `decide_accel(probe)`：CUDA → Vulkan → CPU 三段式，每段都产出**带真数字**的 reason。
- `accel_state(engine)`：对外状态 `{kind, gpu_layers, reason, verified_by}`。
- `verified_by` 的红线：只有 `record_inference_verified()` 被调用过（唯一调用点 = `POST /api/ollama/benchmark`
  真的跑完一次推理）才可能变成 `runtime`；纯探测路径（含所有分支）只会产出 `probe`。
  引擎没在跑时，`api/ollama.py: _engine_accel` 强制回 `probe`。

## 4. 本机实测（2026-10-28）

```
硬件：NVIDIA GeForce GTX 1060 / 6.0GB 显存（可用 5.6GB）/ 驱动 582.53 / SM6.1 / vulkan-1.dll 存在
引擎库：backend/bin 与 backend/bin/lib/ollama 都没有 ggml-cuda.dll、ggml-vulkan.dll、cudart64_*
决策：kind=cpu，gpu_layers=0，verified_by=probe
理由：只能用 CPU：检测到 NVIDIA GeForce GTX 1060（6.0GB 显存 / 驱动 582.53 / SM6.1），
      但 CUDA 用不了（引擎目录缺 ggml-cuda.dll；缺 CUDA 运行时库（cudart64_*.dll / cublas64_*.dll）），
      Vulkan 也用不了（引擎目录缺 ggml-vulkan.dll）
```

同一模型（qwen2.5:7b Q4_K_M）、同一提示词（「用一句话介绍你自己。」）实测一次真实推理：

| 后端 | 首 token | 22 tokens 用时 | tokens/s（引擎侧） | tokens/s（墙钟） | `/api/ps` 显存占用 |
|---|---|---|---|---|---|
| **CPU** | 0.952 s | 5.774 s | **4.56** | 3.81 | 0 GB（`size_vram=0`，实测） |
| GPU | — | — | — | — | 不可测 |

**本机只能测 CPU。** 原因不是「没有显卡」，而是「没有可用 GPU 运行库」：本次按边界**不下载 GPU 库入库**，
所以 `ggml-cuda.dll`/`ggml-vulkan.dll` 都不在 `backend/bin`，GPU 分支在本机无法跑起来 ——
这一条是事实，不填数字。装上 1.2 节的 `ggml-vulkan.dll` 后，用同一条命令即可测 GPU：

```bash
python backend/scripts/measure_engine_accel.py --base-url http://127.0.0.1:11434 --model qwen2.5:7b
```

## 5. 「看起来有加速其实没有」的清单（只列不改）

1. `olama_manager._apply_engine_perf_env` 注入 `OLLAMA_KV_CACHE_TYPE=q8_0` 的注释说「约两倍的可用上下文」——
   这只是**显存效率**，不是推理加速，且本机 CPU 上完全无关。
2. `OLLAMA_FLASH_ATTENTION=1` 在 SM≥7.0 才有意义；GTX 1060（SM6.1）上是 `unsupported`，
   界面已如实写「这一项在你机器上不生效」，但配置项看起来像"开着"。
3. 界面历史上的「GPU 层卸载：由 Ollama 自行分派」是**读不到层数**，不代表没卸载、也不代表卸载了。
4. `model_recommend_engine` 的显存估算（`estimate_gpu_layers`）是**按显存档位推算**，不是实测吞吐；
   它决定「能不能装下」，不决定「快不快」。
5. 本机 11434 上的 Ollama（v0.30.11）在跑，但它的 GPU 后端同样缺库 —— 它会静默跑 CPU，
   旧状态页只会显示「运行中」，这就是本次要补 `accel` 的原因。
