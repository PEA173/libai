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
; 3. 被动进度窗自动更新（customInstall + customFinishPage）：
;    自动更新（--updated）跳过向导页，仅展示解压进度条；清理 LOCALAPPDATA 冗余安装包副本；
;    解压 100% 完成后自动重启新版（静默退出更新除外）。
; 4. 兜底清理后端与本地 AI 边车子进程（KillPackagedBackend）：
;    覆盖安装/卸载前强制结束残余 libai-backend.exe 及内置 llama-server / ollama / sd-server，
;    防止 resources/backend/bin/ 文件锁死导致升级覆盖失败。

; 5. 安装界面醒目显示版本号（customHeader + customPageAfterChangeDir + customFinishPage）：
;    窗口标题栏、安装进度页主副标题、完成页标题统一展示 v${VERSION}，方便用户一眼确认正在安装的版本。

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
        StrCpy $0 "$INSTDIR" 1 -1
        ${if} $0 == "\"
          StrCpy $INSTDIR "$INSTDIR" -1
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
  !endif
!macroend

!macro KillPackagedBackend
  ; 使用原生 Get-Process（比 WMI 快 50 倍）按安装目录末尾反斜杠边界精准终止内置进程，绝不误杀外部 Ollama
  nsExec::Exec `"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -ExecutionPolicy Bypass -Command "$$root = '$INSTDIR'.TrimEnd('\').ToLower() + '\'; $$names = @('libai-backend','llama-server','ollama','sd-server'); for ($$i=0; $$i -lt 8; $$i++) { $$procs = Get-Process -Name $$names -ErrorAction SilentlyContinue | Where-Object { $$_.Path -and $$_.Path.ToLower().StartsWith($$root) }; if (-not $$procs) { break }; $$procs | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Milliseconds 300 }"`
  Pop $0
!macroend

; 注意：不在 customInit 阶段杀进程，避免用户点开安装包又取消时误杀正在运行软件的后端；
; 真正开始覆盖文件（customRemoveFiles）或卸载初始化（customUnInit）时再统一清理。

!macro customUnInit
  !insertmacro KillPackagedBackend
!macroend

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

!macro customRemoveFiles
  !insertmacro KillPackagedBackend

  ; 仅清理程序本体，严禁触碰 data/、models/、downloads/、exports/、mcp/、plugins/
  SetOutPath $TEMP
  RMDir /r "$INSTDIR\resources"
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
    ; 不使用增量 blockmap，清理 electron-builder 默认备份到 LOCALAPPDATA 的冗余安装包副本（约 335MB）
    !ifdef APP_INSTALLER_STORE_FILE
      ${if} $installMode == "all"
        SetShellVarContext current
      ${endif}
      Delete "$LOCALAPPDATA\${APP_INSTALLER_STORE_FILE}"
      ${if} $installMode == "all"
        SetShellVarContext all
      ${endif}
    !endif

    ${if} ${isUpdated}
      SetAutoClose true
    ${endif}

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
