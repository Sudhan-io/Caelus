; Custom NSIS Installer Hook for CAELUS
; Automatically adds installation directory to Windows User PATH so 'caelus' command works globally.

!macro customInstall
  DetailPrint "Registering CAELUS CLI to User PATH..."
  EnVar::SetHKCU
  EnVar::AddValue "Path" "$INSTDIR"
  SendMessage ${HWND_BROADCAST} ${WM_WININICHANGE} 0 "STR:Environment" /TIMEOUT=5000
!macroend

!macro customUnInstall
  DetailPrint "Removing CAELUS CLI from User PATH..."
  EnVar::SetHKCU
  EnVar::DeleteValue "Path" "$INSTDIR"
  SendMessage ${HWND_BROADCAST} ${WM_WININICHANGE} 0 "STR:Environment" /TIMEOUT=5000
!macroend
