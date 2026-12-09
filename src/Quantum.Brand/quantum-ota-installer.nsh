!macro customInit
  ; Older desktop releases launch app-managed updates with /S.
  ${if} ${isUpdated}
    SetSilent normal
  ${endIf}
!macroend

!macro customInstall
  ; Refresh shortcuts after the old uninstaller has preserved them during the upgrade.
  ${if} ${isUpdated}
  ${andIf} $keepShortcuts == "true"
    StrCpy $keepShortcuts "false"
    !insertmacro addStartMenuLink $keepShortcuts
    !insertmacro addDesktopLink $keepShortcuts
    ${if} ${FileExists} "$newStartMenuLink"
      StrCpy $launchLink "$newStartMenuLink"
    ${endIf}
  ${endIf}
!macroend
