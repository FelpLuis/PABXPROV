; Instalador Windows do UPDOWN Webphone (gerado com makensis)
Unicode true
!define APP "UPDOWN Webphone"
!define EXE "UPDOWN Webphone.exe"
!ifndef VERSION
  !define VERSION "1.0.0"
!endif
Name "${APP}"
OutFile "dist\UPDOWN-Webphone-Setup-${VERSION}.exe"
InstallDir "$LOCALAPPDATA\Programs\UPDOWN Webphone"
RequestExecutionLevel user
SetCompressor /SOLID lzma
Icon "build\icon.ico"
UninstallIcon "build\icon.ico"
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "CompanyName" "UPDOWN INTERNET"
VIAddVersionKey "FileDescription" "Instalador do ${APP}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"

Page directory
Page instfiles
UninstPage uninstConfirm
UninstPage instfiles

Section "Instalar"
  ; fecha o app se estiver aberto (atualização)
  nsExec::Exec 'taskkill /F /IM "${EXE}"'
  Sleep 2000 ; espera o Windows liberar os arquivos, senão a cópia falha e fica a versão antiga
  SetOutPath "$INSTDIR"
  File /r "dist\UPDOWN Webphone-win32-x64\*.*"
  WriteUninstaller "$INSTDIR\Desinstalar.exe"
  CreateShortCut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\${EXE}"
  CreateShortCut "$DESKTOP\${APP}.lnk" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UPDOWNWebphone" "DisplayName" "${APP}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UPDOWNWebphone" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UPDOWNWebphone" "Publisher" "UPDOWN INTERNET"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UPDOWNWebphone" "DisplayIcon" "$INSTDIR\${EXE}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UPDOWNWebphone" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UPDOWNWebphone" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UPDOWNWebphone" "NoRepair" 1
  Exec '"$INSTDIR\${EXE}"'
SectionEnd

Section "Uninstall"
  nsExec::Exec 'taskkill /F /IM "${EXE}"'
  Delete "$SMPROGRAMS\${APP}.lnk"
  Delete "$DESKTOP\${APP}.lnk"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\UPDOWNWebphone"
SectionEnd
