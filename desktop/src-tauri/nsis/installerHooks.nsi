; Custom NSIS Installer Hook for CAELUS
; Gracefully stops running background daemon/CLI processes before install/uninstall
; and manages User PATH registration so 'caelus' CLI works globally.

!macro customInstall
  DetailPrint "Stopping any running CAELUS background services..."
  nsExec::ExecToLog 'taskkill /F /IM caelus-daemon.exe /T'
  nsExec::ExecToLog 'taskkill /F /IM caelus.exe /T'
  Sleep 500
  DetailPrint "Registering CAELUS CLI to User PATH..."
  EnVar::SetHKCU
  EnVar::AddValue "Path" "$INSTDIR"
  SendMessage ${HWND_BROADCAST} ${WM_WININICHANGE} 0 "STR:Environment" /TIMEOUT=5000
!macroend

!macro customUnInstall
  DetailPrint "Stopping any running CAELUS background services..."
  nsExec::ExecToLog 'taskkill /F /IM caelus-daemon.exe /T'
  nsExec::ExecToLog 'taskkill /F /IM caelus.exe /T'
  Sleep 500
  DetailPrint "Removing CAELUS CLI from User PATH..."
  EnVar::SetHKCU
  EnVar::DeleteValue "Path" "$INSTDIR"
  SendMessage ${HWND_BROADCAST} ${WM_WININICHANGE} 0 "STR:Environment" /TIMEOUT=5000
!macroend
