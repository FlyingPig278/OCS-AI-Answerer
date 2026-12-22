; -*- coding: utf-8 -*-
Unicode True
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetDateSave off
AllowSkipFiles off
CRCCheck force

!include "MUI2.nsh"
!include "FileFunc.nsh"
!include "WinVer.nsh"
!include "x64.nsh"

!define APP_NAME "OCS AI 答题器"
!define APP_MUTEX "Local\OCSAIAnswerer.Desktop"
!define APP_EXE "OCS-AI-Answerer.exe"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\OCS AI Answerer"
!define RUN_KEY "Software\Microsoft\Windows\CurrentVersion\Run"
!define RUN_NAME "OCS AI Answerer"

VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "${APP_NAME}"
VIAddVersionKey /LANG=2052 "ProductVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=2052 "FileDescription" "${APP_NAME} 安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${APP_VERSION}.0"
VIAddVersionKey /LANG=2052 "LegalCopyright" "OCS AI Answerer contributors"

Name "${APP_NAME}"
OutFile "${OUTPUT}"
InstallDir "$LOCALAPPDATA\Programs\OCS AI Answerer"
InstallDirRegKey HKCU "${UNINSTALL_KEY}" "InstallLocation"

!define MUI_ICON "${APP_ICON}"
!define MUI_UNICON "${APP_ICON}"
!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!define MUI_FINISHPAGE_RUN_TEXT "打开 ${APP_NAME}"
!insertmacro MUI_PAGE_FINISH

!define MUI_UNCONFIRMPAGE_TEXT_TOP "卸载将移除程序、快捷方式和本安装的登录启动项，保留设置和本地答题缓存。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "SimpChinese"

; Probe this installation only, not unrelated Python processes or other users' apps.
!macro CheckImage file
  ${If} ${FileExists} "$INSTDIR\${file}"
    System::Call 'kernel32::CreateFileW(w "$INSTDIR\${file}", i 0x40000000, i 7, p 0, i 3, i 0, p 0)p.r0'
    ${If} $0 P= -1
      Goto busy
    ${EndIf}
    System::Call 'kernel32::CloseHandle(p r0)'
  ${EndIf}
!macroend

!macro CheckAppClosed prefix
Function ${prefix}CheckAppClosed
  retry:
    System::Call 'kernel32::OpenMutexW(i 0x00100000, i 0, w "${APP_MUTEX}")p.r0'
    ${If} $0 P<> 0
      System::Call 'kernel32::CloseHandle(p r0)'
      Goto busy
    ${EndIf}
    !insertmacro CheckImage "${APP_EXE}"
    !insertmacro CheckImage "python.exe"
    !insertmacro CheckImage "pythonw.exe"
    !insertmacro CheckImage "runtime\python.exe"
    !insertmacro CheckImage "runtime\pythonw.exe"
    Return
  busy:
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "程序文件正在使用或无法写入。请先关闭 ${APP_NAME}，再点“重试”。" /SD IDCANCEL IDRETRY retry
    SetErrorLevel 2
    Abort
FunctionEnd
!macroend
!insertmacro CheckAppClosed ""
!insertmacro CheckAppClosed "un."

Function .onInit
  ${IfNot} ${AtLeastWin10}
  ${OrIfNot} ${IsNativeAMD64}
    MessageBox MB_OK|MB_ICONSTOP "此安装程序需要 Windows 10 或 Windows 11（x64）。" /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}

  SetShellVarContext current
  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $0 != ""
  ${AndIf} $0 != $INSTDIR
    MessageBox MB_OK|MB_ICONSTOP "已在其他位置安装 ${APP_NAME}。请使用原位置升级，或先卸载旧版本。" /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}
FunctionEnd

Section
  Call CheckAppClosed

  ; Use the old uninstaller to remove obsolete runtime files before an upgrade.
  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $0 == $INSTDIR
  ${AndIf} ${FileExists} "$INSTDIR\Uninstall.exe"
    SetOutPath "$TEMP"
    ClearErrors
    ExecWait '"$INSTDIR\Uninstall.exe" /S /UPGRADE _?=$INSTDIR' $0
    ${If} ${Errors}
    ${OrIf} $0 != 0
      MessageBox MB_OK|MB_ICONSTOP "未能移除旧版本。请关闭 ${APP_NAME}，然后重试安装。" /SD IDOK
      SetErrorLevel 2
      Abort
    ${EndIf}
  ${EndIf}

  !include "${INSTALL_PAYLOAD}"
  SetOutPath "$INSTDIR"
  ClearErrors
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  CreateShortcut "$SMPROGRAMS\${APP_NAME}.lnk" "$INSTDIR\${APP_EXE}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayName" "${APP_NAME}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "DisplayIcon" '"$INSTDIR\${APP_EXE}",0'
  WriteRegStr HKCU "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTALL_KEY}" "NoRepair" 1
  ${If} ${Errors}
    MessageBox MB_OK|MB_ICONSTOP "未能创建快捷方式或注册卸载程序。请重试安装。" /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Call un.CheckAppClosed

  SetOutPath "$TEMP"
  ClearErrors
  !include "${REMOVE_PAYLOAD}"
  ${If} ${Errors}
    MessageBox MB_OK|MB_ICONSTOP "部分程序文件无法删除。请关闭 ${APP_NAME}，然后重试卸载。" /SD IDOK
    SetErrorLevel 2
    Abort
  ${EndIf}

  ; Leave the user's opt-in untouched during an in-place upgrade. A portable
  ; copy can own the same value name, so compare the entire command line.
  ${GetParameters} $0
  ${GetOptions} $0 "/UPGRADE" $1
  ${If} ${Errors}
    SetRegView 64
    ReadRegStr $1 HKCU "${RUN_KEY}" "${RUN_NAME}"
    ${If} $1 S== '"$INSTDIR\${APP_EXE}" --tray'
      DeleteRegValue HKCU "${RUN_KEY}" "${RUN_NAME}"
      ${If} ${Errors}
        MessageBox MB_OK|MB_ICONSTOP "无法移除登录启动项，请重试卸载。" /SD IDOK
        SetErrorLevel 2
        Abort
      ${EndIf}
    ${EndIf}
    SetRegView 32
  ${EndIf}

  ReadRegStr $0 HKCU "${UNINSTALL_KEY}" "InstallLocation"
  ${If} $0 == $INSTDIR
    Delete "$SMPROGRAMS\${APP_NAME}.lnk"
    DeleteRegKey HKCU "${UNINSTALL_KEY}"
  ${EndIf}
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR\runtime\prompts"
  RMDir "$INSTDIR\runtime"
  RMDir "$INSTDIR"
SectionEnd
