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

# ============================================================
# 随包资源门禁（打包漏带批3，D-01/D-04/D-05）
# 纪律：必带项缺失 = raise 中止打包，绝不「存在才带、缺失静默跳过」
# 把打包机没备齐转嫁为用户功能整块消失；可选大件（asr/fq_signer/公钥）
# 缺失 = 打印醒目警告，打包人必须看得见这包少了什么。
# ============================================================
datas = []


def _require_file(src, dst, why):
    if not os.path.isfile(src) or os.path.getsize(src) == 0:
        raise SystemExit(
            f'[打包门禁] 必带文件缺失或为空: {src}（{why}）。补齐后再打包，'
            '不许打出功能静默消失的包。')
    datas.append((src, dst))


def _require_dir(src, dst, why):
    if not os.path.isdir(src):
        raise SystemExit(
            f'[打包门禁] 必带目录缺失: {src}（{why}）。补齐后再打包，'
            '不许打出功能静默消失的包。')
    datas.append((src, dst))


def _warn_missing(what, consequence):
    print('=' * 72)
    print(f'[打包警告] {what} 缺失，本包不带它。后果：{consequence}')
    print('=' * 72)


# reportlab 数据文件（PDF 中文 CID 字体等）：收集不到 = 必带缺失，直接中止
try:
    _reportlab_datas = collect_data_files('reportlab')
except Exception as _exc:
    raise SystemExit(f'[打包门禁] reportlab 数据文件收集失败: {_exc}。'
                     '打包 venv 里 reportlab 没装好，补齐后再打包。')
if not _reportlab_datas:
    raise SystemExit('[打包门禁] reportlab 数据文件为空，PDF 导出会缺中文 CID 字体，'
                     '补齐打包 venv 后再打包。')
datas += _reportlab_datas

# 番茄 PUA 字体解密种子字典（缺失 = 榜单/正文乱码字增多）
_require_file('data/glyph_coordinate_hash_map.json', 'bundled_data', 'PUA 解密种子字典')
_require_file('../pua_mapping_dynamic.json', 'bundled_data', 'PUA 动态映射种子')

# DSH lzh-plugin 模板（含全部 profile-* 的 cordis.patch.yml）：
# 缺失 = 工具面整块归零、模型退化成纯聊天，必带。
for _f in ('tool-face.json', 'cordis.patch.yml', 'package.json'):
    _require_file(f'../dsh/lzh-plugin/{_f}', 'dsh/lzh-plugin', 'DSH lzh-plugin 模板')
for _prof_dir in ('profile', 'profile-brain', 'profile-brain-full', 'profile-brain-rw', 'profile-kernel', 'lib'):
    _require_dir(os.path.join('..', 'dsh', 'lzh-plugin', _prof_dir),
                 f'dsh/lzh-plugin/{_prof_dir}', 'DSH lzh-plugin profile/lib')

# 技能整目录：缺失 = 技能全灭，必带（extraResources 另有一份 resources/skills）
_require_dir('../skills', 'skills', '创作技能库')

# 产品合同（D-01）：此前整目录没进包且打包态路径指错，identity/人格底色/
# 网文认知合同在正式版全为空注入。落点 _internal/contracts +
# _internal/config/contracts，与 contracts.py/workbench_contract.py 的
# _MEIPASS 优先候选链一致；五文件（+人设方法）逐个验存在且非空。
_require_dir('../contracts', 'contracts', '产品合同 identity/人格/网文认知')
for _rel in ('identity.md', 'persona/identity-core.md', 'persona/mao-method.md',
             'author-work.md', 'memory-index.md', 'domain/wangwen-cognition.md'):
    _p = os.path.join('..', 'contracts', *_rel.split('/'))
    if not os.path.isfile(_p) or os.path.getsize(_p) == 0:
        raise SystemExit(f'[打包门禁] 产品合同文件缺失或为空: {_p}。补齐后再打包。')
_require_dir('config/contracts', 'config/contracts', '工作台底座默认合同')
if not os.path.isfile('config/contracts/assistant_contract.default.md'):
    raise SystemExit('[打包门禁] 工作台底座默认合同缺失: '
                     'config/contracts/assistant_contract.default.md')

# app 包内非 py 数据文件（D-05）：collect_submodules 不带数据，必须显式收集。
# 含 models-registry-default.json、reader_v2 抽取 prompts、llm prompt yaml、
# dsh_acl_sandbox.mjs、world_model prompts 等；逐项核关键文件真被收进来，
# collect 漏掉的按原相对路径补 datas，源文件本身缺失则 raise。
try:
    _app_datas = collect_data_files('app')
except Exception as _exc:
    raise SystemExit(f'[打包门禁] app 包内数据文件收集失败: {_exc}')
datas += _app_datas
_collected = {os.path.normpath(src).replace(os.sep, '/') for src, _dst in _app_datas}
for _rel in ('app/data/models-registry-default.json',
             'app/services/dsh_acl_sandbox.mjs'):
    if os.path.normpath(_rel).replace(os.sep, '/') not in _collected:
        _require_file(_rel, os.path.dirname(_rel), 'app 包内数据文件')
    elif not os.path.isfile(_rel):
        raise SystemExit(f'[打包门禁] app 包内数据文件缺失: {_rel}')
for _dir_rel, _pattern in (('app/reader_v2/extraction/prompts', '*'),
                           ('app/llm/prompt/versions', '*/*.yaml')):
    _found = [f for f in glob.glob(os.path.join(_dir_rel, _pattern))
              if os.path.isfile(f)]
    if not _found:
        raise SystemExit(f'[打包门禁] app 包内数据目录为空: {_dir_rel}。补齐后再打包。')
    for _f in _found:
        if os.path.normpath(_f).replace(os.sep, '/') not in _collected:
            datas.append((_f, os.path.dirname(_f)))

# 注：dsh-runtime 已独立瘦身打包为 backend/dist_dsh_bundle/dsh-runtime.tar（由 desktop extraResources
# 随包下发并在安装器中持久化到 $INSTDIR/runtime/dsh，避免 PyInstaller/NSIS 每次读写 6.8 万碎文件）。
for _cache_file in glob.glob('data/font_mapping_cache_*.json'):
    datas.append((_cache_file, 'bundled_data'))
if not glob.glob('data/font_mapping_cache_*.json'):
    _warn_missing('font_mapping_cache_*.json 字体映射缓存',
                  'PUA 解密靠运行时重建，首跑慢/不准。')

# 热更新验签公钥（可选：provisioning 后才存在；缺失时热更新 fail-closed）
if os.path.isfile('config/update_public_key.txt'):
    datas.append(('config/update_public_key.txt', 'backend/config'))
else:
    _warn_missing('热更新验签公钥 config/update_public_key.txt',
                  '这包发出去热更新验签 fail-closed，用户更新不了；'
                  '正式发版前须在打包机生成/放置真公钥。')

# 番茄 App 全文签名服务（可选大件：unidbg + jlink 运行时，约 114MB；不入源码库）
_fq_signer_dir = os.path.join('tools', 'fq_signer')
if os.path.isdir(_fq_signer_dir):
    datas.append((_fq_signer_dir, 'tools/fq_signer'))
else:
    _warn_missing('番茄签名服务 tools/fq_signer（约 114MB）',
                  '番茄 App 全文签名不可用，下载/拆书降级。')

# Node 运行时随包（D-03）：DSH 内核靠 node 起，用户机器未必装 Node。
# 只带 playwright driver 里的 node 本体（约 70MB）到 _internal/playwright/driver，
# 与 dsh_bridge._node_bin() 的 _MEIPASS/playwright/driver/node.exe 兜底口径一致；
# 找不到就醒目警告，release 门禁会在 dist 内再验 node.exe，缺失直接 throw。
_node_bundled = False
try:
    import importlib.util as _ilu

    _pw_spec = _ilu.find_spec('playwright')
    if _pw_spec is not None and _pw_spec.submodule_search_locations:
        _pw_root = list(_pw_spec.submodule_search_locations)[0]
        for _node_name in ('node.exe', 'node'):
            _node_path = os.path.join(_pw_root, 'driver', _node_name)
            if os.path.isfile(_node_path):
                datas.append((_node_path, 'playwright/driver'))
                _node_bundled = True
                break
except Exception as _exc:
    print(f'[打包警告] playwright driver node 定位失败: {_exc}')
if not _node_bundled:
    _warn_missing('playwright driver 的 node 运行时',
                  '没装 Node 的用户机器上 DSH 对话底座可能整块起不来；'
                  'release 门禁将拦截无 node 的包。')

# ---- 本地流式语音识别（sherpa-onnx）----
# 模型随包下发到 `_internal/asr/<模型名>/`，与 app/services/asr_engine.py 的
# `sys._MEIPASS/asr/<模型名>` 查找口径一致。encoder/joiner int8 + decoder
# （fp32 优先，官方不推荐 int8 decoder；只有 int8 时带 int8 兜底）+ tokens。
# 纪律（2026-12-19 教训）：目录存在但四件套不齐 = 显式报错中止打包，
# 绝不静默漏包（曾漏 decoder 导致语音按钮整块消失）；目录全无 = 大声警告，
# 该包语音靠可选引擎一键补齐下载，明示不假装内置。
_ASR_MODEL_NAME = 'sherpa-onnx-streaming-zipformer-bilingual-zh-en-2023-02-20'
_asr_src = os.path.join('data', 'asr', _ASR_MODEL_NAME)
if os.path.isdir(_asr_src):
    _asr_decoder = next(
        (f for f in ('decoder-epoch-99-avg-1.onnx',
                     'decoder-epoch-99-avg-1.int8.onnx')
         if os.path.isfile(os.path.join(_asr_src, f))),
        None,
    )
    _asr_files = [
        'encoder-epoch-99-avg-1.int8.onnx',
        _asr_decoder,
        'joiner-epoch-99-avg-1.int8.onnx',
        'tokens.txt',
    ]
    _asr_missing = [f for f in _asr_files
                    if not f or not os.path.isfile(os.path.join(_asr_src, f))]
    if _asr_missing:
        raise SystemExit(
            '[ASR] 语音模型目录存在但四件套不齐，缺: '
            + ', '.join(str(f) for f in _asr_missing)
            + f'（目录 {_asr_src}）。补齐后再打包，或整目录移走改走可选下载。'
        )
    if _asr_decoder.endswith('.int8.onnx'):
        # 2026-12-20 实测（AISHELL 真人语音 12 条）：int8 decoder CER 27.5%
        # 且大量重复字，fp32 decoder CER 3.9%。int8 兜底只配运行时降级，
        # 绝不许作为随包模型发给用户——打包机必须备齐 fp32 decoder。
        raise SystemExit(
            '[ASR] decoder 只有 int8 版，实测识别字错率 27.5%（fp32 为 3.9%），'
            '拒绝打包。请把 decoder-epoch-99-avg-1.onnx（fp32，约13MB）'
            f'放入 {_asr_src} 后再打包。'
        )
    for _asr_file in _asr_files:
        datas.append((os.path.join(_asr_src, _asr_file), 'asr/' + _ASR_MODEL_NAME))
else:
    print('[ASR] 警告: 未找到语音模型目录 data/asr/' + _ASR_MODEL_NAME
          + '，本包不内置语音模型，用户首次用语音时一键补齐下载。')

# sherpa_onnx 的 extension module 在 `sherpa_onnx/lib/` 子包里（`import sherpa_onnx.lib._sherpa_onnx`），
# 目录结构必须原样保留；它依赖的 onnxruntime.dll 等同时在 `_internal` 根放一份，
# 确保 Windows 的 DLL 搜索在冻结环境里也能命中。
_extra_binaries = []
_sherpa_lib_dir = os.path.join('venv_win', 'Lib', 'site-packages', 'sherpa_onnx', 'lib')
if not os.path.isdir(_sherpa_lib_dir):
    print('[ASR] 警告: 未找到 sherpa_onnx lib 目录 ' + _sherpa_lib_dir
          + '，本包不带语音识别扩展，语音靠可选引擎一键补齐下载。')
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
