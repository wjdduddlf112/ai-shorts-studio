Unicode true
!include "MUI2.nsh"
!include "x64.nsh"

!ifndef APPVERSION
  !define APPVERSION "0.7.1"
!endif
!ifndef OUTPUT_DIR
  !define OUTPUT_DIR "."
!endif

Name "AI Shorts Studio"
OutFile "${OUTPUT_DIR}\AI-Shorts-Studio-${APPVERSION}-win-x64.exe"
InstallDir "$LOCALAPPDATA\Programs\AI Shorts Studio"
InstallDirRegKey HKCU "Software\AI Shorts Studio" "InstallPath"
RequestExecutionLevel user
SetCompressor /SOLID lzma
VIProductVersion "${APPVERSION}.0"
VIAddVersionKey "ProductName" "AI Shorts Studio"
VIAddVersionKey "FileDescription" "AI Shorts Studio Windows Installer"
VIAddVersionKey "ProductVersion" "${APPVERSION}"
VIAddVersionKey "FileVersion" "${APPVERSION}"
VIAddVersionKey "LegalCopyright" "AI Shorts Studio contributors"

!define MUI_ABORTWARNING
!insertmacro MUI_PAGE_WELCOME
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE ValidateTarget
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_FUNCTION LaunchStudio
!define MUI_FINISHPAGE_RUN_TEXT "Start AI Shorts Studio and prepare local dependencies"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Korean"
!insertmacro MUI_LANGUAGE "English"

Function .onInit
    SetShellVarContext current
    ${IfNot} ${RunningX64}
        MessageBox MB_ICONSTOP "AI Shorts Studio requires Windows 10 or 11 x64." /SD IDOK
        SetErrorLevel 2
        Abort
    ${EndIf}
FunctionEnd

Function ValidateTarget
    IfFileExists "$INSTDIR\.studio-installed" done
    FindFirst $0 $1 "$INSTDIR\*"
    IfErrors done
    loop:
        StrCmp $1 "" close
        StrCmp $1 "." next
        StrCmp $1 ".." next
        FindClose $0
        MessageBox MB_ICONSTOP "Choose an empty directory or an existing AI Shorts Studio installation." /SD IDOK
        SetErrorLevel 2
        Abort
    next:
        FindNext $0 $1
        IfErrors close
        Goto loop
    close:
        FindClose $0
    done:
FunctionEnd

Function LaunchStudio
    ExecShell "open" "$INSTDIR\AI Shorts Studio.cmd"
FunctionEnd

Section "AI Shorts Studio"
    Call ValidateTarget
    SetOutPath "$INSTDIR"
    FileOpen $0 "$INSTDIR\.studio-installed" w
    FileWrite $0 "${APPVERSION}"
    FileClose $0
    File "..\AI Shorts Studio.cmd"
    File "..\LICENSE"
    File "..\requirements.txt"
    File "..\requirements-desktop.txt"

    SetOutPath "$INSTDIR\app"
    File "..\app\*.py"

    SetOutPath "$INSTDIR\scripts"
    File "..\scripts\desktop.ps1"
    File "..\scripts\run.ps1"
    File "..\scripts\setup.ps1"
    File "..\scripts\start-windows.ps1"
    File "..\scripts\watch.ps1"
    File "..\scripts\windows-common.ps1"

    SetOutPath "$INSTDIR\config"
    SetOverwrite off
    File "..\config\default.yaml"
    File "..\config\brand.yaml"
    SetOverwrite on

    SetOutPath "$INSTDIR"
    CreateDirectory "$INSTDIR\input"
    CreateDirectory "$INSTDIR\output"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    WriteRegStr HKCU "Software\AI Shorts Studio" "InstallPath" "$INSTDIR"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AIShortsStudio" "DisplayName" "AI Shorts Studio"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AIShortsStudio" "DisplayVersion" "${APPVERSION}"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AIShortsStudio" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AIShortsStudio" "InstallLocation" "$INSTDIR"

    CreateDirectory "$SMPROGRAMS\AI Shorts Studio"
    CreateShortCut "$SMPROGRAMS\AI Shorts Studio\AI Shorts Studio.lnk" "$INSTDIR\AI Shorts Studio.cmd"
    CreateShortCut "$SMPROGRAMS\AI Shorts Studio\AI Shorts Studio Diagnose.lnk" "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" '-NoExit -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\scripts\start-windows.ps1" -Action Diagnose'
    CreateShortCut "$SMPROGRAMS\AI Shorts Studio\AI Shorts Studio Repair.lnk" "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" '-NoExit -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\scripts\start-windows.ps1" -Action Repair'
    CreateShortCut "$SMPROGRAMS\AI Shorts Studio\Uninstall.lnk" "$INSTDIR\Uninstall.exe"
SectionEnd

Section "Uninstall"
    SetShellVarContext current
    IfFileExists "$INSTDIR\.studio-installed" +2
    Abort
    Delete "$SMPROGRAMS\AI Shorts Studio\AI Shorts Studio.lnk"
    Delete "$SMPROGRAMS\AI Shorts Studio\AI Shorts Studio Diagnose.lnk"
    Delete "$SMPROGRAMS\AI Shorts Studio\AI Shorts Studio Repair.lnk"
    Delete "$SMPROGRAMS\AI Shorts Studio\Uninstall.lnk"
    RMDir "$SMPROGRAMS\AI Shorts Studio"
    Delete "$INSTDIR\AI Shorts Studio.cmd"
    Delete "$INSTDIR\LICENSE"
    Delete "$INSTDIR\requirements.txt"
    Delete "$INSTDIR\requirements-desktop.txt"
    RMDir /r "$INSTDIR\app"
    RMDir /r "$INSTDIR\scripts"
    RMDir /r "$INSTDIR\.venv"
    Delete "$INSTDIR\.desktop-ready"
    Delete "$INSTDIR\Uninstall.exe"
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\AIShortsStudio"
    DeleteRegKey HKCU "Software\AI Shorts Studio"
SectionEnd
