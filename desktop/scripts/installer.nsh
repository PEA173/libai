; installer.nsh — 梨白 · 笔最好使 NSIS 安装/更新/卸载定制脚本
;
; 核心保障：
; 1. 数据自包含防丢失（customRemoveFiles）：
;    覆盖安装/自动更新时仅清理程序本体文件与 resources/locales，严格保留安装目录内的
;    data/、models/、downloads/、exports/、mcp/、plugins/，并避免跨盘 Rename 导致更新失败。
;    用户主动卸载时弹窗询问是否删除本地创作数据与模型（默认「否」保留）。
; 2. 仅当前用户安装（customInstallMode）：
;    首次安装跳过「所有用户/仅当前用户」选择页，避免误装入 Program Files 导致无写权限。
;    已存在全体安装的旧版本在 --updated 自动更新时仍兼容复用原模式。
; 3. 极速静默自动更新（customRemoveFiles + customInstall + customFinishPage）：
;    自动更新（--updated）优先同盘原子 Rename 旧 resources（<5ms）并在安装后后台隐藏清理，
;    彻底消除同步删除 7 万+ 文件的长时间卡顿；静默模式下无第二个进度弹窗，完成后自动重启新版。
; 4. 兜底清理后端与本地 AI 边车子进程（KillPackagedBackend）：
;    覆盖安装/卸载前强制结束残余 libai-backend.exe 及内置 llama-server / ollama / sd-server，
;    防止 resources/backend/bin/ 文件锁死导致升级覆盖失败。

; 5. 安装界面醒目显示版本号（customHeader + customPageAfterChangeDir + customFinishPage）：
;    窗口标题栏、安装进度页主副标题、完成页标题统一展示 v${VERSION}，方便用户一眼确认正在安装的版本。
; 6. 可选引擎勾选页（customPageAfterChangeDir + customInstall）：
;    Ollama 本地模型引擎（约 35 MB）与 LibreOffice 文档预览引擎（约 145 MB）不再随包内置，
;    首次安装（非静默、非自动更新）在此页勾选并明示体积；勾选结果写入
;    data\engines\installer-selection.json，首次启动后由后端后台下载，失败不阻断主程序、
;    可在「设置 → 本地推理引擎 → 可选引擎」重试；未勾选也可事后在同一入口一键安装。
;    默认：Ollama 勾选（本地模型是核心能力且体积小），LibreOffice 不勾选（体积大、按需再装）。

!macro customHeader
  !ifndef BUILD_UNINSTALLER
    Caption "${PRODUCT_NAME} v${VERSION} 安装"
    BrandingText "${PRODUCT_NAME} v${VERSION}"
  !endif
!macroend

!macro customPageAfterChangeDir
  !ifndef BUILD_UNINSTALLER
    Function EnsureInstallSubfolder
      ; 自动更新时严格沿用原安装路径；首次安装若选中磁盘根目录（如 D:\ / E:\）或已有非梨白父目录，自动新建「梨白」子文件夹
      ${ifNot} ${isUpdated}
        IfFileExists "$INSTDIR\${APP_EXECUTABLE_FILENAME}" _libai_dir_ok 0
        IfFileExists "$INSTDIR\data\*.*" _libai_dir_ok 0
        _libai_strip_slash:
        StrCpy $0 "$INSTDIR" 1 -1
        ${if} $0 == "\"
          StrCpy $INSTDIR "$INSTDIR" -1
          Goto _libai_strip_slash
        ${endif}
        StrLen $1 "$INSTDIR"
        ${if} $1 <= 2
          StrCpy $INSTDIR "$INSTDIR\梨白"
        ${else}
          IfFileExists "$INSTDIR\*.*" 0 _libai_dir_ok
          StrCpy $2 "$INSTDIR" 3 -3
          ${if} $2 != "\梨白"
            StrCpy $INSTDIR "$INSTDIR\梨白"
          ${endif}
        ${endif}
        CreateDirectory "$INSTDIR"
        _libai_dir_ok:
      ${endif}
    FunctionEnd

    !pragma warning disable 6010
    !ifdef MUI_PAGE_CUSTOMFUNCTION_PRE
      !undef MUI_PAGE_CUSTOMFUNCTION_PRE
    !endif
    !define MUI_PAGE_CUSTOMFUNCTION_PRE EnsureInstallSubfolder
    !define MUI_INSTFILESPAGE_HEADER_TEXT "正在安装 v${VERSION}"
    !define MUI_INSTFILESPAGE_HEADER_SUBTEXT "${PRODUCT_NAME} v${VERSION} 正在安装，请等候。"

    ; ---- 可选引擎勾选页（目录选择之后、正式安装之前）----
    Var LibaiEngineOllama
    Var LibaiEngineLibreOffice
    Var LibaiEnginePageShown
    Var LibaiEngineOllamaCheck
    Var LibaiEngineLibreOfficeCheck

    Function LibaiEnginePageCreate
      ; 自动更新 / 静默安装不打扰：不显示勾选页，也不改动已有勾选记录
      ${if} ${isUpdated}
        Abort
      ${endif}
      ${If} ${Silent}
        Abort
      ${EndIf}
      StrCpy $LibaiEnginePageShown "1"
      !insertmacro MUI_HEADER_TEXT "可选引擎" "两个引擎不再随安装包内置，按需勾选下载；不勾选也能正常使用梨白，事后可在设置里一键安装。"
      nsDialogs::Create 1018
      Pop $0
      ${if} $0 == error
        Abort
      ${endif}

      ${NSD_CreateLabel} 0 0 100% 28u "勾选后将在首次启动时自动下载（保存在软件数据目录，更新软件不重下）。下载失败不影响主程序，可在「设置 → 本地推理引擎 → 可选引擎」重试。"
      Pop $1

      ${NSD_CreateCheckbox} 0 34u 100% 14u "本地模型引擎 Ollama（约 35 MB，默认勾选）"
      Pop $LibaiEngineOllamaCheck
      ${NSD_Check} $LibaiEngineOllamaCheck
      ${NSD_CreateLabel} 14u 48u 92% 22u "在这台电脑上离线跑本地大模型。不装不影响云端模型；本机已装 Ollama 时会自动复用系统那份。"
      Pop $1

      ${NSD_CreateCheckbox} 0 76u 100% 14u "文档预览引擎 LibreOffice（约 145 MB，默认不勾选）"
      Pop $LibaiEngineLibreOfficeCheck
      ${NSD_CreateLabel} 14u 90u 92% 22u "预览 Word / Excel / PPT 等 Office 文档。体积较大，需要时再装也不迟，设置里一键下载。"
      Pop $1

      nsDialogs::Show
    FunctionEnd

    Function LibaiEnginePageLeave
      ${NSD_GetState} $LibaiEngineOllamaCheck $LibaiEngineOllama
      ${NSD_GetState} $LibaiEngineLibreOfficeCheck $LibaiEngineLibreOffice
    FunctionEnd

    Page custom LibaiEnginePageCreate LibaiEnginePageLeave
  !endif
!macroend

!macro KillPackagedBackend
  ; 兜底终止仍被本安装目录锁定的内置进程（若主进程已提前终止则 1 轮快速跳过），绝不误杀外部 Ollama/Node
  DetailPrint "正在检查后台服务进程..."
  nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "$$root = '$INSTDIR'.TrimEnd('\').ToLower() + '\'; $$names = @('libai-backend','llama-server','ollama','sd-server','node'); for ($$i=0; $$i -lt 4; $$i++) { $$procs = Get-Process -Name $$names -ErrorAction SilentlyContinue | Where-Object { $$_.Path -and $$_.Path.ToLower().StartsWith($$root) }; if (-not $$procs) { break }; $$procs | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 200 }"`
  Pop $0
!macroend

; 注意：不在 customInit / customUnInit 重复杀进程，统一在 customRemoveFiles 阶段执行一次，
; 避免用户取消安装时误杀正在运行软件的后端，也避免自动更新时重复启动 PowerShell 拖慢速度。

!macro customInstallMode
  !ifndef BUILD_UNINSTALLER
    ${if} ${isUpdated}
      ${if} $hasPerMachineInstallation == "1"
      ${andIf} $hasPerUserInstallation == "0"
        StrCpy $isForceMachineInstall "1"
      ${else}
        StrCpy $isForceCurrentInstall "1"
      ${endif}
    ${else}
      ; 首次安装或手动重装一律强制当前用户模式，避免装入受 UAC 写保护的 Program Files
      StrCpy $isForceCurrentInstall "1"
    ${endif}
  !endif
!macroend

!macro customInit
  !ifndef BUILD_UNINSTALLER
    ; 自动更新（--updated）：在新安装器调用旧版 Uninstall.exe 之前，先同盘原子切换旧 resources（<5ms），
    ; 让旧版卸载程序的 RMDir /r "$INSTDIR\resources" 立即空跑跳过，首版升级即可享受极速更新！
    ${if} ${isUpdated}
      IfFileExists "$INSTDIR\resources\*.*" 0 _libai_init_done
        !insertmacro KillPackagedBackend
        ; 先移除可能残留的空 _old_resources（防空目录毒化导致 Rename 失败）
        RMDir "$INSTDIR\_old_resources"
        IfFileExists "$INSTDIR\_old_resources\*.*" 0 _libai_init_old_clear
          RMDir /r "$INSTDIR\_old_resources"
        _libai_init_old_clear:
        ClearErrors
        Rename "$INSTDIR\resources" "$INSTDIR\_old_resources"
      _libai_init_done:
    ${endif}
  !endif
!macroend

!macro customRemoveFiles
  ; 仅清理程序本体，严禁触碰 data/、models/、downloads/、exports/、mcp/、plugins/
  SetOutPath $TEMP
  IfFileExists "$INSTDIR\resources\*.*" 0 _libai_res_done
    !insertmacro KillPackagedBackend
    ${if} ${isUpdated}
      DetailPrint "正在切换旧版运行文件..."
      RMDir "$INSTDIR\_old_resources"
      IfFileExists "$INSTDIR\_old_resources\*.*" 0 _libai_old_clean_done
        RMDir /r "$INSTDIR\_old_resources"
      _libai_old_clean_done:
      ClearErrors
      Rename "$INSTDIR\resources" "$INSTDIR\_old_resources"
      IfErrors 0 _libai_res_done
        DetailPrint "正在清理旧版运行文件..."
        RMDir /r "$INSTDIR\resources"
    ${else}
      DetailPrint "正在清理旧版运行文件..."
      RMDir /r "$INSTDIR\resources"
      RMDir /r "$INSTDIR\_old_resources"
    ${endif}
  _libai_res_done:
  ${ifNot} ${isUpdated}
    RMDir /r "$INSTDIR\_old_resources"
    RMDir /r "$INSTDIR\runtime"
  ${endif}
  RMDir /r "$INSTDIR\locales"
  RMDir /r "$INSTDIR\swiftshader"

  Delete "$INSTDIR\${APP_EXECUTABLE_FILENAME}"
  Delete "$INSTDIR\*.dll"
  Delete "$INSTDIR\*.pak"
  Delete "$INSTDIR\*.bin"
  Delete "$INSTDIR\*.dat"
  Delete "$INSTDIR\*.json"
  Delete "$INSTDIR\*.html"
  Delete "$INSTDIR\*.txt"
  Delete "$INSTDIR\*.ico"
  Delete "$INSTDIR\${UNINSTALL_FILENAME}"

  ; 仅当用户主动卸载（非更新、非静默）时询问是否一并清除用户创作数据与本地模型
  ${ifNot} ${isUpdated}
    ${IfNot} ${Silent}
      MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 \
        "是否同时删除本地创作数据、配置与已下载模型？$\r$\n$\r$\n选择「否」（推荐）将保留您的小说作品与模型文件。" \
        IDYES removeUserData IDNO keepUserData
      removeUserData:
        RMDir /r "$INSTDIR\data"
        RMDir /r "$INSTDIR\models"
        RMDir /r "$INSTDIR\downloads"
        RMDir /r "$INSTDIR\exports"
        RMDir /r "$INSTDIR\mcp"
        RMDir /r "$INSTDIR\plugins"
        RMDir /r "$INSTDIR"
      keepUserData:
    ${endif}
  ${endif}

  ; 若安装目录已为空则顺手移除空壳（不带 /r，非空时安全跳过）
  RMDir "$INSTDIR"
!macroend

!macro customInstall
  !ifndef BUILD_UNINSTALLER
    ; 可选引擎勾选结果落盘，首次启动由后端消费并后台下载（失败不阻断，设置里可重试）。
    ; 仅当本次安装真的显示过勾选页时才写，自动更新/静默安装绝不覆盖已有记录。
    ${if} $LibaiEnginePageShown == "1"
      CreateDirectory "$INSTDIR\data\engines"
      StrCpy $R5 ""
      ${if} $LibaiEngineOllama == "1" ; BST_CHECKED
        StrCpy $R5 '"ollama"'
      ${endif}
      ${if} $LibaiEngineLibreOffice == "1" ; BST_CHECKED
        ${if} $R5 != ""
          StrCpy $R5 "$R5,"
        ${endif}
        StrCpy $R5 '$R5"libreoffice"'
      ${endif}
      ClearErrors
      FileOpen $R6 "$INSTDIR\data\engines\installer-selection.json" w
      ${ifNot} ${Errors}
        FileWrite $R6 '{"selected":[$R5],"source":"installer","version":"${VERSION}","consumed":false}'
        FileClose $R6
        DetailPrint "可选引擎勾选已记录，首次启动时自动下载（失败可在设置里重试）"
      ${endif}
    ${endif}

    ; 已开启 differentialPackage 增量 blockmap 更新：保留 $LOCALAPPDATA\${APP_INSTALLER_STORE_FILE} 作为下次差分更新的本地基准包

    ${if} ${isUpdated}
      SetAutoClose true
      ; 延迟 3 秒后后台无窗清理旧版 resources，避开新版首次启动磁盘 I/O 高峰
      RMDir "$INSTDIR\_old_resources"
      IfFileExists "$INSTDIR\_old_resources\*.*" 0 _libai_no_bg_clean
        ExecShell "open" "$SYSDIR\cmd.exe" '/c ping -n 4 127.0.0.1 >nul & rd /s /q "$INSTDIR\_old_resources"' SW_HIDE
      _libai_no_bg_clean:
    ${endif}

    ; DSH 持久化运行时按 SHA-256 按需部署（常规更新哈希未变时 0 解压、0 删除，压进 10-15 秒）
    IfFileExists "$INSTDIR\resources\dsh-bundle\dsh-runtime.sha256" 0 _libai_dsh_done
    IfFileExists "$INSTDIR\resources\dsh-bundle\dsh-runtime.tar" 0 _libai_dsh_done
      StrCpy $R0 ""
      StrCpy $R1 ""
      FileOpen $R3 "$INSTDIR\resources\dsh-bundle\dsh-runtime.sha256" r
      IfErrors _libai_dsh_skip_read_new
        FileRead $R3 $R0
        FileClose $R3
      _libai_dsh_skip_read_new:

      IfFileExists "$INSTDIR\runtime\dsh\node_modules\@deepseek-ai\dsh\lib\bin.js" 0 _libai_dsh_need_unpack
      IfFileExists "$INSTDIR\runtime\dsh\.sha256" 0 _libai_dsh_need_unpack
        FileOpen $R3 "$INSTDIR\runtime\dsh\.sha256" r
        IfErrors _libai_dsh_need_unpack
          FileRead $R3 $R1
          FileClose $R3
        ${if} $R0 != ""
        ${andIf} $R0 == $R1
          ; 哈希一致且入口完好：跳过解压并删除临时 tar 释放空间
          Delete "$INSTDIR\resources\dsh-bundle\dsh-runtime.tar"
          Goto _libai_dsh_done
        ${endif}

      _libai_dsh_need_unpack:
      DetailPrint "正在部署内置运行时..."
      CreateDirectory "$INSTDIR\runtime"
      RMDir "$INSTDIR\runtime\_old_dsh"
      IfFileExists "$INSTDIR\runtime\_old_dsh\*.*" 0 _libai_old_dsh_clear
        RMDir /r "$INSTDIR\runtime\_old_dsh"
      _libai_old_dsh_clear:
      IfFileExists "$INSTDIR\runtime\dsh\*.*" 0 _libai_dsh_moved
        ClearErrors
        Rename "$INSTDIR\runtime\dsh" "$INSTDIR\runtime\_old_dsh"
        IfErrors 0 _libai_dsh_moved
          RMDir /r "$INSTDIR\runtime\dsh"
      _libai_dsh_moved:
      CreateDirectory "$INSTDIR\runtime\dsh"
      nsExec::Exec `"$SYSDIR\tar.exe" -xf "$INSTDIR\resources\dsh-bundle\dsh-runtime.tar" -C "$INSTDIR\runtime\dsh"`
      Pop $R2
      ${if} $R2 == "0"
        IfFileExists "$INSTDIR\runtime\dsh\node_modules\@deepseek-ai\dsh\lib\bin.js" 0 _libai_dsh_rollback
          CopyFiles /SILENT "$INSTDIR\resources\dsh-bundle\dsh-runtime.sha256" "$INSTDIR\runtime\dsh\.sha256"
          Delete "$INSTDIR\resources\dsh-bundle\dsh-runtime.tar"
          RMDir "$INSTDIR\runtime\_old_dsh"
          IfFileExists "$INSTDIR\runtime\_old_dsh\*.*" 0 _libai_dsh_done
            ExecShell "open" "$SYSDIR\cmd.exe" '/c ping -n 4 127.0.0.1 >nul & rd /s /q "$INSTDIR\runtime\_old_dsh"' SW_HIDE
          Goto _libai_dsh_done
      ${endif}
      _libai_dsh_rollback:
      ; 解压失败或入口缺失时清理残缺目录并回滚到 _old_dsh（保留 tar 供后端兜底重试）
      RMDir /r "$INSTDIR\runtime\dsh"
      IfFileExists "$INSTDIR\runtime\_old_dsh\*.*" 0 _libai_dsh_done
        Rename "$INSTDIR\runtime\_old_dsh" "$INSTDIR\runtime\dsh"
    _libai_dsh_done:

    ; 清理跨作用域（公共桌面 ↔ 当前用户桌面）残留的重复快捷方式，避免更新后桌面出现两个图标
    ${if} $installMode == "all"
      SetShellVarContext current
      Delete "$DESKTOP\${SHORTCUT_NAME}.lnk"
      SetShellVarContext all
    ${else}
      SetShellVarContext all
      IfFileExists "$DESKTOP\${SHORTCUT_NAME}.lnk" 0 _libai_no_public_lnk
        Delete "$DESKTOP\${SHORTCUT_NAME}.lnk"
        ; 若因权限不足未能删除公共桌面快捷方式，则移除当前用户桌面的重复副本，确保桌面仅保留一个图标
        IfFileExists "$DESKTOP\${SHORTCUT_NAME}.lnk" 0 _libai_no_public_lnk
          SetShellVarContext current
          Delete "$DESKTOP\${SHORTCUT_NAME}.lnk"
      _libai_no_public_lnk:
      SetShellVarContext current
    ${endif}
  !endif
!macroend

!macro customFinishPage
  !ifndef BUILD_UNINSTALLER
    Function StartApp
      ${if} ${isUpdated}
        StrCpy $1 "--updated"
      ${else}
        StrCpy $1 ""
      ${endif}
      ${StdUtils.ExecShellAsUser} $0 "$launchLink" "open" "$1"
    FunctionEnd

    Function FinishPagePre
      ${if} ${isUpdated}
        Call StartApp
        Quit
      ${endif}
    FunctionEnd

    !define MUI_PAGE_CUSTOMFUNCTION_PRE FinishPagePre
    !define MUI_FINISHPAGE_TITLE "${PRODUCT_NAME} v${VERSION} 安装完成"
    !define MUI_FINISHPAGE_RUN
    !define MUI_FINISHPAGE_RUN_FUNCTION "StartApp"
    !insertmacro MUI_PAGE_FINISH
  !endif
!macroend
