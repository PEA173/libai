# -*- mode: python ; coding: utf-8 -*-
import glob
import os
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

hiddenimports = []
hiddenimports += collect_submodules('app')
hiddenimports += collect_submodules('uvicorn')
hiddenimports += collect_submodules('starlette')
hiddenimports += collect_submodules('fastapi')
hiddenimports += collect_submodules('pydantic')
hiddenimports += collect_submodules('aiosqlite')
hiddenimports += collect_submodules('httpx')
hiddenimports += ['fontTools', 'fontTools.ttLib', 'fontTools.pens.recordingPen', 'brotli']
# 本地流式语音识别：extension 在 sherpa_onnx/lib 子包里，静态分析扫不到子模块
hiddenimports += ['sherpa_onnx']

# Office / PDF 导出运行时依赖（正文 docx、设定集 docx/xlsx/pdf）。
# 这些模块只在导出分支内延迟 import，PyInstaller 静态分析扫不到，必须显式收集；
# reportlab 还需 CID 字体/模板等数据文件。
hiddenimports += collect_submodules('docx')
hiddenimports += collect_submodules('openpyxl')
hiddenimports += collect_submodules('reportlab')

# 随包内置番茄 PUA 字体解密种子字典与完整 DSH lzh-plugin 模板（含全部 profile-* 的 cordis.patch.yml）
datas = []
try:
    datas += collect_data_files('reportlab')
except Exception:
    pass
for _src, _dst in [
    ('data/glyph_coordinate_hash_map.json', 'bundled_data'),
    ('../pua_mapping_dynamic.json', 'bundled_data'),
    ('../dsh/lzh-plugin/tool-face.json', 'dsh/lzh-plugin'),
    ('../dsh/lzh-plugin/cordis.patch.yml', 'dsh/lzh-plugin'),
    ('../dsh/lzh-plugin/package.json', 'dsh/lzh-plugin'),
]:
    if os.path.isfile(_src):
        datas.append((_src, _dst))
for _prof_dir in ('profile', 'profile-brain', 'profile-brain-full', 'profile-brain-rw', 'profile-kernel', 'lib'):
    _full_dir = os.path.join('..', 'dsh', 'lzh-plugin', _prof_dir)
    if os.path.isdir(_full_dir):
        datas.append((_full_dir, f'dsh/lzh-plugin/{_prof_dir}'))
if os.path.isdir('../skills'):
    datas.append(('../skills', 'skills'))
# 注：dsh-runtime 已独立瘦身打包为 backend/dist_dsh_bundle/dsh-runtime.tar（由 desktop extraResources
# 随包下发并在安装器中持久化到 $INSTDIR/runtime/dsh，避免 PyInstaller/NSIS 每次读写 6.8 万碎文件）。
for _cache_file in glob.glob('data/font_mapping_cache_*.json'):
    datas.append((_cache_file, 'bundled_data'))
# 热更新验签公钥（provisioning 后才存在；缺失时热更新 fail-closed，不阻塞打包）
if os.path.isfile('config/update_public_key.txt'):
    datas.append(('config/update_public_key.txt', 'backend/config'))

# 番茄 App 全文签名服务（unidbg + jlink 运行时，约 114MB；不入源码库，打包时随包下发）
_fq_signer_dir = os.path.join('tools', 'fq_signer')
if os.path.isdir(_fq_signer_dir):
    datas.append((_fq_signer_dir, 'tools/fq_signer'))

# ---- 本地流式语音识别（sherpa-onnx）----
# 模型随包下发到 `_internal/asr/<模型名>/`，与 app/services/asr_engine.py 的
# `sys._MEIPASS/asr/<模型名>` 查找口径一致。只带 int8 三件 + tokens（约 198MB）；
# 测试音频与 fp32 版权重一律不进包。
_ASR_MODEL_NAME = 'sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20'
_asr_src = os.path.join('data', 'asr', _ASR_MODEL_NAME)
if os.path.isdir(_asr_src):
    for _asr_file in (
        'encoder-epoch-99-avg-1.int8.onnx',
        'decoder-epoch-99-avg-1.onnx',
        'joiner-epoch-99-avg-1.int8.onnx',
        'tokens.txt',
    ):
        _asr_path = os.path.join(_asr_src, _asr_file)
        if os.path.isfile(_asr_path):
            datas.append((_asr_path, 'asr/' + _ASR_MODEL_NAME))

# sherpa_onnx 的 extension module 在 `sherpa_onnx/lib/` 子包里（`import sherpa_onnx.lib._sherpa_onnx`），
# 目录结构必须原样保留；它依赖的 onnxruntime.dll 等同时在 `_internal` 根放一份，
# 确保 Windows 的 DLL 搜索在冻结环境里也能命中。
_extra_binaries = []
_sherpa_lib_dir = os.path.join('venv_win', 'Lib', 'site-packages', 'sherpa_onnx', 'lib')
if os.path.isdir(_sherpa_lib_dir):
    for _name in sorted(os.listdir(_sherpa_lib_dir)):
        _p = os.path.join(_sherpa_lib_dir, _name)
        if not os.path.isfile(_p):
            continue
        if _name.endswith('.pyd'):
            _extra_binaries.append((_p, os.path.join('sherpa_onnx', 'lib')))
        elif _name.endswith('.dll'):
            _extra_binaries.append((_p, os.path.join('sherpa_onnx', 'lib')))
            _extra_binaries.append((_p, '.'))


a = Analysis(
    ['run_packaged.py'],
    pathex=['.'],
    binaries=_extra_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'pytest', 'tkinter', 'matplotlib',
        # 以下巨型依赖在 backend/app 中零引用（合计约 160MB+），排除以大幅缩小安装包并提速安装/更新
        'cv2', 'onnxruntime', 'pandas', 'pyarrow',
        'IPython', 'jupyter', 'notebook', 'sphinx', 'docutils',
        'torch', 'tensorflow', 'keras', 'sympy', 'numba',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='libai-backend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='libai-backend',
)
