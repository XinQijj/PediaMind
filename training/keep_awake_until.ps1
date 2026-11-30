# Keep Windows from idle-sleeping while a long GPU job runs, until a marker file appears (or MaxHours pass).
# Uses SetThreadExecutionState, the per-process request video players use; no power setting is changed, and the
# request ends when this window closes. A closed lid or a manual Sleep still sleeps.
# Usage: powershell -ExecutionPolicy Bypass -File training\keep_awake_until.ps1 <marker file> [MaxHours]
param([string]$Marker, [double]$MaxHours = 8)
Add-Type -Namespace PM -Name Power -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("kernel32.dll")]
public static extern uint SetThreadExecutionState(uint esFlags);
'@
$ES_CONTINUOUS = [uint32]"0x80000000"; $ES_SYSTEM_REQUIRED = [uint32]"0x00000001"
$end = (Get-Date).AddHours($MaxHours)
Write-Host "Keeping the computer awake until $Marker exists (at most $MaxHours h)."
while (-not (Test-Path $Marker) -and (Get-Date) -lt $end) {
    [PM.Power]::SetThreadExecutionState($ES_CONTINUOUS -bor $ES_SYSTEM_REQUIRED) | Out-Null
    Start-Sleep -Seconds 60
}
[PM.Power]::SetThreadExecutionState($ES_CONTINUOUS) | Out-Null
Write-Host "Done: normal sleep settings apply again."
