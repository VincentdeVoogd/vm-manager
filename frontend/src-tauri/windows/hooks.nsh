; Extra stappen voor de NSIS-installer van VM Manager (Tauri "installerHooks").
;
; De installer draait als administrator (installMode perMachine). Na de installatie vragen we
; of de optionele IP-sniffer-service erbij moet (IP's zien zonder VMware Tools). Is de service
; er al (update), dan vernieuwen we hem zonder te vragen. Bij verwijderen gaat hij mee weg.
;
; NSIS is een 32-bit programma: via "Sysnative" starten we de 64-bit PowerShell, anders wijst
; $env:ProgramFiles in het script naar "Program Files (x86)".

!macro VMM_POWERSHELL OUT
  ${If} ${FileExists} "$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe"
    StrCpy ${OUT} "$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe"
  ${Else}
    StrCpy ${OUT} "$WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe"
  ${EndIf}
!macroend

!macro NSIS_HOOK_POSTINSTALL
  ; Bestaat de service al? (sc query geeft dan 0 terug)
  !insertmacro VMM_POWERSHELL $R1
  nsExec::Exec '"$WINDIR\System32\sc.exe" query VMManagerIpSniffer'
  Pop $R0
  ${If} $R0 == 0
    DetailPrint "IP-sniffer-service vernieuwen..."
    Goto vmm_install_sniffer
  ${EndIf}

  MessageBox MB_YESNO|MB_ICONQUESTION "Ook de optionele IP-sniffer installeren?$\r$\n$\r$\nDan ziet VM Manager IP-adressen van VM's zonder VMware Tools. Het is een kleine Windows-service die alleen luistert op de VMware-netwerken van VM's die aan staan, en alleen MAC- en IP-adressen bijhoudt.$\r$\n$\r$\nJe kunt dit later weer verwijderen door VM Manager te verwijderen." /SD IDNO IDYES vmm_install_sniffer
  Goto vmm_sniffer_done

  vmm_install_sniffer:
    DetailPrint "IP-sniffer-service installeren..."
    nsExec::ExecToLog '"$R1" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\ipsniffer-setup\install-ipsniffer.ps1" -Source "$INSTDIR\ipsniffer-setup\vmm-ipsniffer"'
    Pop $R0
    ${If} $R0 != 0
      MessageBox MB_OK|MB_ICONEXCLAMATION "De IP-sniffer kon niet geinstalleerd worden (code $R0). VM Manager werkt wel, maar toont IP's zonder VMware Tools dan alleen via DHCP." /SD IDOK
    ${EndIf}

  vmm_sniffer_done:
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  ; Bij een update (nieuwe versie over de oude) de service laten staan.
  ${If} $UpdateMode <> 1
    !insertmacro VMM_POWERSHELL $R1
    nsExec::Exec '"$WINDIR\System32\sc.exe" query VMManagerIpSniffer'
    Pop $R0
    ${If} $R0 == 0
      DetailPrint "IP-sniffer-service verwijderen..."
      nsExec::ExecToLog '"$R1" -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\ipsniffer-setup\uninstall-ipsniffer.ps1"'
      Pop $R0
    ${EndIf}
  ${EndIf}
!macroend
