Unicode True
!include "MUI2.nsh"
!include "x64.nsh"

Name "ENTTY Connector"
OutFile "${INSTALLER}"
InstallDir "$LOCALAPPDATA\Programs\ENTTY Connector"
RequestExecutionLevel user
SetCompressor /SOLID lzma
VIProductVersion "0.1.0.0"
VIAddVersionKey "ProductName" "ENTTY Connector"
VIAddVersionKey "CompanyName" "ENTTY"
VIAddVersionKey "FileDescription" "ENTTY Connector installer"
VIAddVersionKey "FileVersion" "0.1.0"
!define MUI_FINISHPAGE_RUN "$INSTDIR\ENTTY Connector.exe"
!define MUI_FINISHPAGE_RUN_TEXT "Open ENTTY Connector"
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "ENTTY Connector requires 64-bit Windows."
    Abort
  ${EndIf}
FunctionEnd

Section "ENTTY Connector"
  SectionIn RO
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  File /r "${PACKAGE}\*"
  CreateShortCut "$SMPROGRAMS\ENTTY Connector.lnk" "$INSTDIR\ENTTY Connector.exe"
  CreateShortCut "$SMPROGRAMS\ENTTY Connector for Sentients.lnk" "$INSTDIR\ENTTY Connector.exe" "--sentient"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ENTTYConnector" "DisplayName" "ENTTY Connector"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ENTTYConnector" "DisplayVersion" "0.1.0"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ENTTYConnector" "UninstallString" '"$INSTDIR\Uninstall.exe"'
SectionEnd

Section /o "Open Connector when I sign in to Windows"
  CreateShortCut "$SMSTARTUP\ENTTY Connector.lnk" "$INSTDIR\ENTTY Connector.exe"
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$SMSTARTUP\ENTTY Connector.lnk"
  Delete "$SMPROGRAMS\ENTTY Connector.lnk"
  Delete "$SMPROGRAMS\ENTTY Connector for Sentients.lnk"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\ENTTYConnector"
  Delete "$INSTDIR\ENTTY Connector.exe"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir /r "$INSTDIR\entty-runtime"
  RMDir "$INSTDIR"
SectionEnd
