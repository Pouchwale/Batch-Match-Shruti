# Refresh the SAP Power Query inside an Excel workbook and save it (no window, no prompts).
# Used by the web app every P1_REFRESH_HOURS (default 24). Exit codes: 0 = refreshed and saved,
# 2 = file is open in Excel (read-only, nothing changed), 1 = any other error. One line of output says what happened.
# -PidFile: the hidden Excel's process id is written there, so the app can close it if this script is cut off
# (server restart, timeout) instead of leaving an invisible Excel holding the file.
param([Parameter(Mandatory = $true)][string]$Path, [int]$TimeoutSec = 1800, [string]$PidFile = '')
$ErrorActionPreference = 'Stop'
$xl = $null; $wb = $null
$xlDone = 0                                                # XlCalculationState.xlDone (NOT -4105, that is xlCalculationAutomatic)
try {
    $full = (Resolve-Path -LiteralPath $Path).Path
    $xl = New-Object -ComObject Excel.Application          # a new hidden Excel, separate from any the user has open
    if ($PidFile) {
        Add-Type -Namespace W -Name U -MemberDefinition '[DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(System.IntPtr h, out uint p);'
        $xpid = [uint32]0; [void][W.U]::GetWindowThreadProcessId([IntPtr]$xl.Hwnd, [ref]$xpid)
        Set-Content -LiteralPath $PidFile -Value $xpid -Encoding ascii
    }
    $xl.Visible = $false
    $xl.DisplayAlerts = $false
    $xl.AskToUpdateLinks = $false
    $wb = $xl.Workbooks.Open($full, 0, $false)
    if ($wb.ReadOnly) {
        Write-Output "OPEN: $full is open in Excel on this PC - close it so it can be refreshed."
        $wb.Close($false); $wb = $null
        exit 2
    }
    $before = $null
    try { $before = $wb.Worksheets.Item(1).ListObjects.Item(1).ListRows.Count } catch { }
    foreach ($c in $wb.Connections) {                      # wait for each query instead of refreshing in the background
        try { $c.OLEDBConnection.BackgroundQuery = $false } catch { }
    }
    $start = Get-Date
    $wb.RefreshAll()
    $xl.CalculateUntilAsyncQueriesDone()
    while ($true) {                                        # done = no query still refreshing and calculation finished
        $busy = $false
        foreach ($c in $wb.Connections) { try { if ($c.OLEDBConnection.Refreshing) { $busy = $true } } catch { } }
        if (-not $busy -and $xl.CalculationState -eq $xlDone) { break }
        if (((Get-Date) - $start).TotalSeconds -gt $TimeoutSec) { throw "refresh took longer than $TimeoutSec s" }
        Start-Sleep -Seconds 2
    }
    $wb.Save()
    $rows = $null
    try { $rows = $wb.Worksheets.Item(1).ListObjects.Item(1).ListRows.Count } catch { }
    $secs = [int]((Get-Date) - $start).TotalSeconds
    Write-Output "OK: refreshed in $secs s, $rows rows (was $before)"
    exit 0
}
catch {
    Write-Output ("ERROR: " + $_.Exception.Message)
    exit 1
}
finally {
    if ($wb) { try { $wb.Close($false) } catch { } }
    if ($xl) { try { $xl.Quit() } catch { }; [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($xl) }
    [GC]::Collect(); [GC]::WaitForPendingFinalizers()
    if ($PidFile) { Remove-Item -LiteralPath $PidFile -ErrorAction SilentlyContinue }
}
