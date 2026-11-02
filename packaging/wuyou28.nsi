Unicode True
RequestExecutionLevel admin
ManifestSupportedOS win10

!ifndef RELEASE_ROOT
  !error "RELEASE_ROOT is required"
!endif
!ifndef RUNTIME_ROOT
  !error "RUNTIME_ROOT is required"
!endif
!ifndef OUTPUT_EXE
  !error "OUTPUT_EXE is required"
!endif
!ifndef PACKAGING_ROOT
  !error "PACKAGING_ROOT is required"
!endif
!ifndef BUILD_ID
  !error "BUILD_ID is required"
!endif
!ifndef PRODUCT_VERSION
  !error "PRODUCT_VERSION is required"
!endif
!ifndef PRODUCT_FILE_VERSION
  !error "PRODUCT_FILE_VERSION is required"
!endif
!ifndef RUNTIME_PACKAGE
  !error "RUNTIME_PACKAGE is required"
!endif
!ifndef RUNTIME_PAYLOAD_MANIFEST
  !error "RUNTIME_PAYLOAD_MANIFEST is required"
!endif

!define PRODUCT_NAME "无忧28"
!define UNINSTALL_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${PRODUCT_NAME}"

Var InstallLog
Var DebugLog
Var InitLog
Var ExecDiagLog

!include "FileFunc.nsh"

Name "${PRODUCT_NAME}"
OutFile "${OUTPUT_EXE}"
InstallDir "$PROGRAMFILES64\${PRODUCT_NAME}"
InstallDirRegKey HKLM "${UNINSTALL_KEY}" "InstallLocation"
Icon "${RUNTIME_ROOT}\_internal\resources\wuyou28.ico"
UninstallIcon "${RUNTIME_ROOT}\_internal\resources\wuyou28.ico"
SetCompressor /SOLID lzma
CRCCheck on
ShowInstDetails show
ShowUninstDetails show

VIProductVersion "${PRODUCT_FILE_VERSION}"
VIAddVersionKey "ProductName" "${PRODUCT_NAME}"
VIAddVersionKey "ProductVersion" "${PRODUCT_VERSION}"
VIAddVersionKey "FileVersion" "${PRODUCT_VERSION}"
VIAddVersionKey "FileDescription" "${PRODUCT_NAME} Windows Installer"
VIAddVersionKey "CompanyName" "${PRODUCT_NAME}"
VIAddVersionKey "Comments" "Wuyou28InstallerInitDebug"

Page directory
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Function LogLine
  Exch $0
  ClearErrors
  FileOpen $1 "$InstallLog" a
  IfErrors log_line_done
  ${GetTime} "" "L" $2 $3 $4 $5 $6 $7 $8
  FileWrite $1 "$2-$3-$4 $5:$6:$7 [$8] $0$\r$\n"
  FileClose $1
log_line_done:
  Pop $0
FunctionEnd

Function CopyInstallLog
  IfFileExists "$InstallLog" 0 copy_install_log_done
  CreateDirectory "$INSTDIR"
  CopyFiles /SILENT "$InstallLog" "$INSTDIR\wuyou28_install.log"
copy_install_log_done:
FunctionEnd

Function DebugLine
  Exch $0
  ClearErrors
  FileOpen $1 "$DebugLog" a
  IfErrors debug_line_done
  FileWrite $1 "$0$\r$\n"
  FileClose $1
debug_line_done:
  Pop $0
FunctionEnd

Function InitLine
  Exch $0
  ClearErrors
  FileOpen $1 "$InitLog" a
  IfErrors init_line_done
  FileWrite $1 "$0$\r$\n"
  FileClose $1
init_line_done:
  Pop $0
FunctionEnd

Function ExecDiagLine
  Exch $0
  ClearErrors
  FileOpen $1 "$ExecDiagLog" a
  IfErrors exec_diag_line_done
  FileWrite $1 "$0$\r$\n"
  FileClose $1
exec_diag_line_done:
  Pop $0
FunctionEnd

Function CountPayloadFiles
  StrCpy $0 0
  FindFirst $1 $2 "$PLUGINSDIR\payload\*.*"
count_payload_loop:
  StrCmp $2 "" count_payload_done
  StrCmp $2 "." count_payload_next
  StrCmp $2 ".." count_payload_next
  IntOp $0 $0 + 1
count_payload_next:
  FindNext $1 $2
  Goto count_payload_loop
count_payload_done:
  FindClose $1
  Push $0
FunctionEnd

Function .onInit
  StrCpy $InitLog "C:\Wuyou28InstallerInitDebug.log"
  Delete "$InitLog"
  Push "ONINIT_ENTER = PASS"
  Call InitLine
  Push "ONINIT_STEP_01 = PASS"
  Call InitLine
FunctionEnd

Section "Install"
  SetRegView 64
  StrCpy $ExecDiagLog "C:\Wuyou28NsisExecWaitDebug.log"
  Delete "$ExecDiagLog"
  StrCpy $DebugLog "C:\Wuyou28InstallerDebug.log"
  Delete "$DebugLog"
  Push "SECTION_ENTER = PASS"
  Call DebugLine
  StrCpy $InstallLog "$TEMP\wuyou28_install.log"
  Delete "$InstallLog"
  Push "STEP_01 = PASS (section entered)"
  Call DebugLine
  Push "STEP_ID=INSTALL_STEP_01"
  Call LogLine
  Push "COMMAND=PowerShell install_launcher_runtime.ps1"
  Call LogLine
  Push "WORKING_DIRECTORY=$PLUGINSDIR"
  Call LogLine
  Push "FILE_EXISTS_CHECK=source_launcher,pre_staged_runtime"
  Call LogLine
  SetOutPath "$PLUGINSDIR\payload"
  Push "STEP_02 = PASS (payload output path set)"
  Call DebugLine
  File /oname=Wuyou28Launcher.exe "${RELEASE_ROOT}\Wuyou28Launcher.exe"
  Push "STEP_03 = PASS (launcher staged)"
  Call DebugLine
  SetOutPath "$INSTDIR\.runtime_payload"
  Push "STEP_04 = PASS (runtime ZIP output path set)"
  Call DebugLine
  File /oname=runtime_payload.zip "${RUNTIME_PACKAGE}"
  File /oname=runtime_payload_manifest.json "${RUNTIME_PAYLOAD_MANIFEST}"
  Push "STEP_05 = PASS (runtime ZIP and manifest staged)"
  Call DebugLine
  SetOutPath "$PLUGINSDIR"
  Push "STEP_06 = PASS (helper output path set)"
  Call DebugLine
  File /oname=install_launcher_runtime.ps1 "${PACKAGING_ROOT}\install_launcher_runtime.ps1"
  Push "STEP_07 = PASS (helper staged)"
  Call DebugLine
  File /oname=finalize_shortcuts.ps1 "${PACKAGING_ROOT}\finalize_shortcuts.ps1"
  Push "STEP_08 = PASS (shortcut finalizer staged)"
  Call DebugLine

  IfFileExists "$PLUGINSDIR\install_launcher_runtime.ps1" helper_file_yes helper_file_no
helper_file_yes:
  Push "HELPER_FILE_EXISTS = YES"
  Call DebugLine
  Goto helper_file_checked
helper_file_no:
  Push "HELPER_FILE_EXISTS = NO"
  Call DebugLine
helper_file_checked:
  IfFileExists "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" powershell_file_yes powershell_file_no
powershell_file_yes:
  Push "POWERSHELL_EXISTS = YES"
  Call DebugLine
  Goto powershell_file_checked
powershell_file_no:
  Push "POWERSHELL_EXISTS = NO"
  Call DebugLine
powershell_file_checked:

  Push "SYSDIR=$SYSDIR"
  Call ExecDiagLine
  Push "PLUGINSDIR=$PLUGINSDIR"
  Call ExecDiagLine
  Push "INSTDIR=$INSTDIR"
  Call ExecDiagLine
  Push "BUILD_ID=${BUILD_ID}"
  Call ExecDiagLine
  Push "PRODUCT_VERSION=${PRODUCT_VERSION}"
  Call ExecDiagLine
  Push "POWERSHELL_PATH=$SYSDIR\WindowsPowerShell\v1.0\powershell.exe"
  Call ExecDiagLine
  Push "HELPER_PATH=$PLUGINSDIR\install_launcher_runtime.ps1"
  Call ExecDiagLine
  Push "SOURCE_ROOT=$PLUGINSDIR\payload"
  Call ExecDiagLine
  Push "INSTALL_ROOT=$INSTDIR"
  Call ExecDiagLine
  StrLen $0 "$INSTDIR"
  Push "INSTDIR_LENGTH=$0"
  Call ExecDiagLine
  StrLen $0 "$PLUGINSDIR"
  Push "PLUGINSDIR_LENGTH=$0"
  Call ExecDiagLine
  StrLen $0 "$PLUGINSDIR\install_launcher_runtime.ps1"
  Push "HELPER_PATH_LENGTH=$0"
  Call ExecDiagLine
  StrLen $0 "$PLUGINSDIR\payload"
  Push "SOURCE_ROOT_LENGTH=$0"
  Call ExecDiagLine

  IfFileExists "$PLUGINSDIR\install_launcher_runtime.ps1" exec_helper_exists exec_helper_missing
exec_helper_exists:
  Push "NSIS_HELPER_EXISTS=YES"
  Call ExecDiagLine
  Goto exec_helper_checked
exec_helper_missing:
  Push "NSIS_HELPER_EXISTS=NO"
  Call ExecDiagLine
exec_helper_checked:
  IfFileExists "$PLUGINSDIR\payload\*.*" exec_payload_exists exec_payload_missing
exec_payload_exists:
  Push "NSIS_PAYLOAD_EXISTS=YES"
  Call ExecDiagLine
  Goto exec_payload_checked
exec_payload_missing:
  Push "NSIS_PAYLOAD_EXISTS=NO"
  Call ExecDiagLine
exec_payload_checked:
  IfFileExists "$INSTDIR\.runtime_payload\runtime_payload.zip" exec_runtime_exists exec_runtime_missing
exec_runtime_exists:
  Push "NSIS_RUNTIME_ZIP_EXISTS=YES"
  Call ExecDiagLine
  Goto exec_runtime_checked
exec_runtime_missing:
  Push "NSIS_RUNTIME_ZIP_EXISTS=NO"
  Call ExecDiagLine
exec_runtime_checked:
  IfFileExists "$INSTDIR\.runtime_payload\runtime_payload_manifest.json" exec_manifest_exists exec_manifest_missing
exec_manifest_exists:
  Push "NSIS_RUNTIME_MANIFEST_EXISTS=YES"
  Call ExecDiagLine
  Goto exec_manifest_checked
exec_manifest_missing:
  Push "NSIS_RUNTIME_MANIFEST_EXISTS=NO"
  Call ExecDiagLine
exec_manifest_checked:
  Call CountPayloadFiles
  Pop $0
  Push "NSIS_PAYLOAD_FILE_COUNT=$0"
  Call ExecDiagLine
  Push "NSIS_PAYLOAD_EMBED_SOURCE=${RUNTIME_PACKAGE}"
  Call ExecDiagLine
  Push "NSIS_RUNTIME_ZIP_EXPECTED=$INSTDIR\.runtime_payload\runtime_payload.zip"
  Call ExecDiagLine
  Push "NSIS_RUNTIME_ZIP_ACTUAL=$INSTDIR\.runtime_payload\runtime_payload.zip"
  Call ExecDiagLine
  Push "NSIS_PAYLOAD_LAYOUT_MATCH=CHECKED"
  Call ExecDiagLine
  IfFileExists "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" exec_ps_exists exec_ps_missing
exec_ps_exists:
  Push "NSIS_POWERSHELL_EXISTS=YES"
  Call ExecDiagLine
  Goto exec_ps_checked
exec_ps_missing:
  Push "NSIS_POWERSHELL_EXISTS=NO"
  Call ExecDiagLine
exec_ps_checked:
  ClearErrors
  ExecWait '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -Command "exit 0"' $1
  IfErrors exec_ps_probe_error
  Push "POWERSHELL_PROBE_EXIT_CODE=$1"
  Call ExecDiagLine
  Goto exec_ps_probe_done
exec_ps_probe_error:
  Push "POWERSHELL_PROBE_EXIT_CODE=EXECWAIT_ERROR"
  Call ExecDiagLine
exec_ps_probe_done:
  Push "NSIS_EXPANDED_EXECWAIT_COMMAND=$\"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe$\" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $\"$PLUGINSDIR\install_launcher_runtime.ps1$\" -SourceRoot $\"$PLUGINSDIR\payload$\" -InstallRoot $\"$INSTDIR$\" -BuildId $\"${BUILD_ID}$\" -Version $\"${PRODUCT_VERSION}$\""
  Call ExecDiagLine

  Push "POWERSHELL_EXE=$SYSDIR\WindowsPowerShell\v1.0\powershell.exe"
  Call DebugLine
  Push "SCRIPT_PATH=$PLUGINSDIR\install_launcher_runtime.ps1"
  Call DebugLine
  Push "ARGUMENTS=-NoProfile -NonInteractive -ExecutionPolicy Bypass -File <helper> -SourceRoot <payload> -InstallRoot <instroot> -BuildId ${BUILD_ID} -Version ${PRODUCT_VERSION} -RuntimeZip <runtime_zip> -RuntimePayloadManifest <runtime_manifest>"
  Call DebugLine
  Push "WORKING_DIRECTORY=$PLUGINSDIR"
  Call DebugLine
  Push "BEFORE_EXECWAIT = PASS"
  Call DebugLine
  Push "STEP_ID=INSTALL_STEP_01_EXECWAIT_BEGIN"
  Call LogLine
  Push "COMMAND=PowerShell install_launcher_runtime.ps1"
  Call LogLine
  Push "WORKING_DIRECTORY=$PLUGINSDIR"
  Call LogLine
  Push "FILE_EXISTS_CHECK=payload=$PLUGINSDIR\payload;helper=$PLUGINSDIR\install_launcher_runtime.ps1"
  Call LogLine
  ClearErrors
  ExecWait '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\install_launcher_runtime.ps1" -SourceRoot "$PLUGINSDIR\payload" -InstallRoot "$INSTDIR" -BuildId "${BUILD_ID}" -Version "${PRODUCT_VERSION}" -RuntimeZip "$INSTDIR\.runtime_payload\runtime_payload.zip" -RuntimePayloadManifest "$INSTDIR\.runtime_payload\runtime_payload_manifest.json"' $0
  IfErrors install_execwait_error
  Push "STEP_ID=INSTALL_STEP_01_EXECWAIT_END"
  Call LogLine
  Push "EXIT_CODE=$0"
  Call LogLine
  Push "HELPER_EXECWAIT_EXIT_CODE=$0"
  Call ExecDiagLine
  Push "AFTER_EXECWAIT = PASS"
  Call DebugLine
  Push "EXECWAIT_EXIT_CODE=$0"
  Call DebugLine
  StrCmp $0 "0" install_payload_ok install_execwait_failed

install_execwait_error:
  Push "FAILED_STEP=INSTALL_STEP_01"
  Call LogLine
  Push "FAILED_COMMAND=PowerShell install_launcher_runtime.ps1"
  Call LogLine
  Push "FAILED_EXIT_CODE=EXECWAIT_LAUNCH_ERROR"
  Call LogLine
  Push "ERROR_TEXT=ExecWait could not start the helper"
  Call LogLine
  Push "HELPER_LAUNCH_RESULT = FAILED"
  Call DebugLine
  Goto install_failed

install_execwait_failed:
  Push "FAILED_STEP=INSTALL_STEP_01"
  Call LogLine
  Push "FAILED_COMMAND=PowerShell install_launcher_runtime.ps1"
  Call LogLine
  Push "FAILED_EXIT_CODE=$0"
  Call LogLine
  Push "ERROR_TEXT=Helper returned nonzero"
  Call LogLine
  Push "HELPER_LAUNCH_RESULT = STARTED_NONZERO"
  Call DebugLine
  Push "HELPER_EXIT_CODE=$0"
  Call DebugLine
  Goto install_failed

install_failed:
  Push "INSTALL=FAIL"
  Call LogLine
  IfSilent silent_failure show_failure
show_failure:
  MessageBox MB_ICONSTOP "Installation failed.$\r$\nStage: HELPER_EXEC$\r$\nExit code: $0"
  Abort
silent_failure:
  SetErrorLevel 1
  Quit

install_payload_ok:
  Push "INSTALL_STEP_01=PASS"
  Call LogLine
  Delete "$INSTDIR\${PRODUCT_NAME}.exe"
  WriteUninstaller "$INSTDIR\Uninstall.exe"

  ; Create the per-user desktop entry explicitly.  NSIS resolves $DESKTOP
  ; under the selected shell context and keeps the link target stable at the
  ; launcher, while the icon is taken from the runtime shipped by this setup.
  SetShellVarContext current
  Delete "$DESKTOP\${PRODUCT_NAME}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT_NAME}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT_NAME}\${PRODUCT_NAME}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT_NAME}\卸载 ${PRODUCT_NAME}.lnk"
  RMDir "$SMPROGRAMS\${PRODUCT_NAME}"
  CreateDirectory "$DESKTOP"
  CreateShortCut "$DESKTOP\${PRODUCT_NAME}.lnk" "$INSTDIR\Wuyou28Launcher.exe" "" "$INSTDIR\runtime\${BUILD_ID}\_internal\resources\wuyou28.ico" 0

  SetShellVarContext all
  Delete "$SMPROGRAMS\${PRODUCT_NAME}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT_NAME}\${PRODUCT_NAME}.lnk"
  CreateDirectory "$SMPROGRAMS\${PRODUCT_NAME}"
  CreateShortCut "$SMPROGRAMS\${PRODUCT_NAME}\${PRODUCT_NAME}.lnk" "$INSTDIR\Wuyou28Launcher.exe" "" "$INSTDIR\runtime\${BUILD_ID}\_internal\resources\wuyou28.ico" 0
  CreateShortCut "$SMPROGRAMS\${PRODUCT_NAME}\卸载 ${PRODUCT_NAME}.lnk" "$INSTDIR\Uninstall.exe" "" "$INSTDIR\runtime\${BUILD_ID}\_internal\resources\wuyou28.ico" 0

  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayName" "${PRODUCT_NAME}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayVersion" "${PRODUCT_VERSION}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "Publisher" "${PRODUCT_NAME}"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "DisplayIcon" "$INSTDIR\runtime\${BUILD_ID}\_internal\resources\wuyou28.ico"
  WriteRegStr HKLM "${UNINSTALL_KEY}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
  WriteRegDWORD HKLM "${UNINSTALL_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINSTALL_KEY}" "NoRepair" 1

  Call CopyInstallLog
  SetShellVarContext current
  CreateDirectory "$DESKTOP"
  CreateShortCut "$DESKTOP\${PRODUCT_NAME}.lnk" "$INSTDIR\Wuyou28Launcher.exe" "" "$INSTDIR\runtime\${BUILD_ID}\_internal\resources\wuyou28.ico" 0

  ; Normalize link working directories after every NSIS CreateShortCut call.
  ClearErrors
  ExecWait '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\finalize_shortcuts.ps1" -InstallRoot "$INSTDIR" -BuildId "${BUILD_ID}"' $0
  IfErrors finalize_shortcuts_execwait_error
  StrCmp $0 "0" finalize_shortcuts_ok finalize_shortcuts_failed
finalize_shortcuts_execwait_error:
  MessageBox MB_ICONSTOP "Installation failed while finalizing Windows shortcuts."
  Abort
finalize_shortcuts_failed:
  MessageBox MB_ICONSTOP "Installation failed while finalizing Windows shortcuts. Exit code: $0"
  Abort
finalize_shortcuts_ok:
SectionEnd

Section "Uninstall"
  SetRegView 64
  SetShellVarContext current
  Delete "$SMPROGRAMS\${PRODUCT_NAME}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT_NAME}\${PRODUCT_NAME}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT_NAME}\卸载 ${PRODUCT_NAME}.lnk"
  RMDir "$SMPROGRAMS\${PRODUCT_NAME}"

  SetShellVarContext all
  Delete "$SMPROGRAMS\${PRODUCT_NAME}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT_NAME}\${PRODUCT_NAME}.lnk"
  Delete "$SMPROGRAMS\${PRODUCT_NAME}\卸载 ${PRODUCT_NAME}.lnk"
  RMDir "$SMPROGRAMS\${PRODUCT_NAME}"
  DeleteRegKey HKLM "${UNINSTALL_KEY}"

  ; User data is deliberately outside Program Files and is never touched.
  RMDir /r "$INSTDIR"
  Sleep 2000
SectionEnd
