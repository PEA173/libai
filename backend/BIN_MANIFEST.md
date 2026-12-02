# backend/bin 二进制清单（该目录已从 git 跟踪中移出）

`backend/bin/` 于 2026-09-23 加入 `.gitignore` 并 `git rm --cached`——它是 29 个文件 / 70 MB
的 Ollama + llama.cpp 运行时二进制，反复换版本提交进历史是这个仓库 pack 涨到 2.79 GB、
推不动远端的主因。文件**仍在本地磁盘上**，只是不再进版本库；新环境需要自己放回。

`backend/bin/README.md` 只写了 `ollama.exe` 的三种获取方式。**下面这 27 个 llama.cpp 侧的
DLL/EXE 至今没有任何来源记录**——这是本清单存在的主要原因，别让它再次丢失。

| 文件 | 字节 | sha256（前 16） |
|---|---|---|
| ggml-base.dll | 818,568 | 109a08d2454e646f |
| ggml-cpu-alderlake.dll | 1,484,168 | 04d71b40f0e6bb78 |
| ggml-cpu-cannonlake.dll | 1,742,216 | 9f3b4e27d21df48b |
| ggml-cpu-cascadelake.dll | 1,725,320 | fd5080207952524b |
| ggml-cpu-cooperlake.dll | 1,727,880 | d5d43dd312c559de |
| ggml-cpu-haswell.dll | 1,491,336 | 8a79bd77240f4468 |
| ggml-cpu-icelake.dll | 1,732,488 | 5cf1dad21ac2ce51 |
| ggml-cpu-ivybridge.dll | 1,385,864 | ced6bda09552adb0 |
| ggml-cpu-piledriver.dll | 1,388,936 | 27982d79580541f7 |
| ggml-cpu-sandybridge.dll | 1,365,896 | 4aa0b839da599193 |
| ggml-cpu-sapphirerapids.dll | 2,028,936 | 31a00406e89c8919 |
| ggml-cpu-skylakex.dll | 1,735,048 | 0251000da1a04647 |
| ggml-cpu-sse42.dll | 1,180,040 | a4c24fcab0ac3006 |
| ggml-cpu-x64.dll | 1,167,752 | 8c9242295ac07339 |
| ggml-cpu-zen4.dll | 1,735,560 | 60770ae0ce18b67f |
| ggml.dll | 50,568 | a07dc208be7d9310 |
| libc++.dll | 1,767,816 | 5b7ea5c1609e5fad |
| libllama-common.dll | 4,094,856 | 0bcca6d59c3891e6 |
| libllama-quantize-impl.dll | 82,824 | 1c1d83001d09063d |
| libllama-server-impl.dll | 3,281,288 | 4540ab29a4100ca4 |
| libllama.dll | 2,807,688 | 90c246db1bd2b278 |
| libmtmd.dll | 1,204,616 | 000c77f2985ccf08 |
| libomp.dll | 965,000 | 15a60458bba3b1c4 |
| libunwind.dll | 107,912 | 57f0647bb8b5e6d1 |
| libwinpthread-1.dll | 390,024 | 58190f667c21293b |
| llama-quantize.exe | 22,920 | 95c1a8b6b1dc3aa2 |
| llama-server.exe | 22,920 | 36cc62ecc9d8beb5 |
| ollama.exe | 35,748,232 | 810e07aac848a83b |
| README.md | 1,127 | 92fecf7c66612b31 |

## 怎么核对拿回来的文件是不是同一套

```powershell
cd backend\bin
Get-ChildItem -File | ForEach-Object {
  '{0,-32} {1,10}  {2}' -f $_.Name, $_.Length, ((Get-FileHash $_.FullName -Algorithm SHA256).Hash.Substring(0,16).ToLower())
}
```

按上表逐个比对文件名 / 字节数 / sha256 前 16 位。对不上就是不同构建，`llama-server.exe`
与 `libllama-server-impl.dll` 必须同批，否则加载会失败。

## 备份覆盖

移出 git 后这份目录既不在版本库、也不在 `backend/data` 里。`backup_data.py` 已把
`backend/bin/` 纳入备份范围（全文件，不过滤后缀），避免「不再进 git」顺带变成「无人备份」。
