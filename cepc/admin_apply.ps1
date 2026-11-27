# Ce PC, part that needs the admin rights (run elevated by ce_pc.py or by hand).
#   1. Shows Documents, Images, Videos in Ce PC: removes HideIfEnabled / HiddenByDefault
#      from their This PC namespace keys (the old values are saved for -Restore).
#   2. Registers ExplorerBlurMica (pure black Explorer background, config.ini next to the DLL).
#   3. Restarts Explorer.
# -Restore puts the saved values back and unregisters ExplorerBlurMica.
param([switch]$Restore)

$ErrorActionPreference = 'Continue'
$data = Join-Path $env:LOCALAPPDATA 'WidgetsBureau\icones'
$backup = Join-Path $data 'thispc_folders_backup.json'
$log = Join-Path $data 'admin_apply.log'
$dll = Join-Path $env:LOCALAPPDATA 'ExplorerBlurMica\Release\ExplorerBlurMica.dll'
$guids = '{d3162b92-9365-467a-956b-92703aca08af}', '{24ad3ad4-a569-4530-98e1-ab02f9417aa8}', '{f86fa3ab-70d2-4fc7-9c99-fcbf05467f3a}'
$roots = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\MyComputer\NameSpace',
         'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Explorer\MyComputer\NameSpace'
New-Item -ItemType Directory -Force $data | Out-Null
"--- $(Get-Date) restore=$Restore" | Out-File $log -Append

if (-not $Restore) {
    $saved = @()
    foreach ($r in $roots) { foreach ($g in $guids) {
        $k = "$r\$g"
        if (-not (Test-Path $k)) { New-Item $k -Force | Out-Null }
        $p = Get-ItemProperty $k -ErrorAction SilentlyContinue
        foreach ($v in 'HideIfEnabled', 'HiddenByDefault') {
            if ($null -ne $p.$v) {
                $saved += [pscustomobject]@{ key = $k; name = $v; value = [int64]$p.$v }
                Remove-ItemProperty $k -Name $v
                "removed $k $v" | Out-File $log -Append
            }
        }
    } }
    if ($saved.Count) { $saved | ConvertTo-Json | Out-File $backup -Encoding utf8 }
    regsvr32 /s $dll
    "regsvr32 exit $LASTEXITCODE" | Out-File $log -Append
} else {
    if (Test-Path $backup) {
        foreach ($s in (Get-Content $backup -Raw | ConvertFrom-Json)) {
            New-ItemProperty $s.key -Name $s.name -Value $s.value -PropertyType DWord -Force | Out-Null
            "restored $($s.key) $($s.name)" | Out-File $log -Append
        }
        Remove-Item $backup
    }
    regsvr32 /s /u $dll
    "regsvr32 /u exit $LASTEXITCODE" | Out-File $log -Append
}

# Windows restarts the shell by itself; it is never started from here (it would run as admin).
Stop-Process -Name explorer -Force
"done" | Out-File $log -Append
