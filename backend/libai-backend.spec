# -*- mode: python ; coding: utf-8 -*-
import glob
import os
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = []
hiddenimports += collect_submodules('app')
hiddenimports += collect_submodules('uvicorn')
hiddenimports += collect_submodules('starlette')
hiddenimports += collect_submodules('fastapi')
hiddenimports += collect_submodules('pydantic')
hiddenimports += collect_submodules('aiosqlite')
hiddenimports += collect_submodules('httpx')
hiddenimports += ['fontTools', 'fontTools.ttLib', 'fontTools.pens.recordingPen', 'brotli']

# 随包内置番茄 PUA 字体解密种子字典与 DSH 工具面契约
datas = []
for _src, _dst in [
    ('data/glyph_coordinate_hash_map.json', 'bundled_data'),
    ('../pua_mapping_dynamic.json', 'bundled_data'),
    ('../dsh/lzh-plugin/tool-face.json', 'dsh/lzh-plugin'),
]:
    if os.path.isfile(_src):
        datas.append((_src, _dst))
for _cache_file in glob.glob('data/font_mapping_cache_*.json'):
    datas.append((_cache_file, 'bundled_data'))


a = Analysis(
    ['run_packaged.py'],
    pathex=['.'],
    binaries=[],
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
