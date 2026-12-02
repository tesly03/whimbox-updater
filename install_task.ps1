# Register a daily task. This file is ASCII for Windows PowerShell 5.1.
# Run install_task.bat as Administrator, or pass explicit paths here.
param(
    [string]$AppDir = '',
    [string]$DataDir = '',
    [ValidatePattern('\A([01][0-9]|2[0-3]):[0-5][0-9]\z')]
    [string]$Time = '09:00',
    [string]$TaskUser = '',
    [string]$UserLocalAppData = '',
    [switch]$BackgroundS4U,
    [switch]$StopRunning,
    [switch]$NoFrontend,
    [switch]$PauseOnExit
)
$ErrorActionPreference = 'Stop'
$exitCode = 0

try {
    $standaloneExe = Join-Path $PSScriptRoot 'whimbox-updater.exe'
    $hasStandaloneExe = Test-Path -LiteralPath $standaloneExe -PathType Leaf

    if (-not $AppDir) {
        $directory = $PSScriptRoot
        for ($index = 0; $index -lt 12; $index++) {
            if ((Test-Path (Join-Path $directory 'python-embedded\python.exe')) -or
                (Test-Path (Join-Path $directory 'resources\app.asar')) -or
                (Test-Path (Join-Path $directory 'whimbox_app.exe'))) {
                $AppDir = $directory
                break
            }
            $parent = Split-Path $directory -Parent
            if (-not $parent -or $parent -eq $directory) { break }
            $directory = $parent
        }
    }

    if (-not $AppDir -and $hasStandaloneExe) {
        $previousLocalAppData = $env:LOCALAPPDATA
        try {
            if ($UserLocalAppData) { $env:LOCALAPPDATA = $UserLocalAppData }
            $detectedOut = & $standaloneExe --print-app-dir
            if ($LASTEXITCODE -eq 0 -and $detectedOut) {
                $AppDir = ($detectedOut | Select-Object -Last 1).Trim()
            }
        } finally {
            $env:LOCALAPPDATA = $previousLocalAppData
        }
    }

    if (-not $AppDir) {
        throw 'Whimbox directory was not found. Pass -AppDir or use whimbox-updater.exe.'
    }
    $AppDir = [System.IO.Path]::GetFullPath($AppDir)

    $executable = $standaloneExe
    $prefix = @()
    if (-not $hasStandaloneExe) {
        $embedded = Join-Path $AppDir 'python-embedded\python.exe'
        if (-not (Test-Path -LiteralPath $embedded -PathType Leaf)) {
            throw "Embedded Python was not found: $embedded (use whimbox-updater.exe for full bootstrap)"
        }
        $source = Join-Path $PSScriptRoot 'whimbox_updater.py'
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
            throw "Updater source was not found: $source"
        }
        $executable = $embedded
        $prefix = @($source)
    }

    if (-not $DataDir) {
        $previousLocalAppData = $env:LOCALAPPDATA
        try {
            if ($UserLocalAppData) { $env:LOCALAPPDATA = $UserLocalAppData }
            $output = & $executable @prefix --app-dir $AppDir --print-data-dir
            if ($LASTEXITCODE -ne 0) { throw 'Reading the updater data directory failed.' }
            $DataDir = ($output | Select-Object -Last 1).Trim()
        } finally {
            $env:LOCALAPPDATA = $previousLocalAppData
        }
    }
    $DataDir = [System.IO.Path]::GetFullPath($DataDir)
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null

    $arguments = @($prefix) + @('--cli', '--app-dir', $AppDir, '--data-dir', $DataDir, '--quiet', '--no-elevate')
    if ($StopRunning) {
        $arguments += '--stop-running'
    }
    if ($NoFrontend) {
        $arguments += '--no-frontend'
    }
    $argumentLine = ($arguments | ForEach-Object {
        $escaped = $_ -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1'
        '"{0}"' -f $escaped
    }) -join ' '

    $resolvedUser = if ($TaskUser) { $TaskUser } else { "$env:USERDOMAIN\$env:USERNAME" }
    $logonType = if ($BackgroundS4U) { 'S4U' } else { 'Interactive' }
    $taskName = 'WhimboxAutoUpdate'
    $trigger = New-ScheduledTaskTrigger -Daily -At $Time
    $action = New-ScheduledTaskAction -Execute $executable -Argument $argumentLine -WorkingDirectory $PSScriptRoot
    $principal = New-ScheduledTaskPrincipal -UserId $resolvedUser -LogonType $logonType -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Write-Host "OK: '$taskName' registered for daily $Time as $resolvedUser ($logonType, highest privileges)."
    Write-Host "App directory: $AppDir"
    Write-Host "Data and logs: $DataDir"
    Write-Host "Remove: Unregister-ScheduledTask -TaskName '$taskName' -Confirm:`$false"
    Write-Host "Run now: Start-ScheduledTask -TaskName '$taskName'"
} catch {
    $exitCode = 1
    Write-Host "[ERROR] $($_.Exception.Message)"
} finally {
    if ($PauseOnExit) {
        Write-Host ''
        try { Read-Host 'Press Enter to close' | Out-Null } catch {}
    }
}
exit $exitCode
