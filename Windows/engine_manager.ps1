param(
    [ValidateSet('', 'install', 'uninstall', 'start', 'stop', 'status', 'watch', 'logs', 'menu', 'enable', 'disable')]
    [string]$Action = '',
    [ValidateSet('', 'sensor', 'gps')]
    [string]$Device = '',
    [switch]$NoPause
)

$self     = $PSCommandPath
$root     = Split-Path -Parent $self
$dist     = $root
$exe      = Join-Path $dist 'data_ingestor\data_ingestor.exe'
if (-not (Test-Path $exe)) { $exe = Join-Path $dist 'data_ingestor.exe' }
$logDir   = Join-Path $dist 'logs'
$pauseFlg = Join-Path $logDir 'paused'
$reqDir   = Join-Path $logDir 'request'
$ackDir   = Join-Path $reqDir 'ack'
$statFile = Join-Path $logDir 'status.txt'
$offFlg   = Join-Path $logDir 'disabled.flag'
$runKey   = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$taskName = 'MineIngestion'

$devices = @(
    @{ Name = 'sensor'; Config = 'config_sensor.json' },
    @{ Name = 'gps';    Config = 'config_gps.json' }
)

if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
foreach ($d in @($reqDir, $ackDir)) { if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d -Force | Out-Null } }

function Write-Log {
    param([string]$Message)
    Add-Content -LiteralPath (Join-Path $logDir 'watch.log') -Value ("[{0}] {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
}

function Get-PidFile { param([string]$Name) Join-Path $logDir "$Name.pid" }

function Get-DeviceFlag { param([string]$Name) Join-Path $logDir "hold-$Name" }

function Test-Held { param([string]$Name) Test-Path (Get-DeviceFlag $Name) }

function Set-Hold {
    param([string]$Name, [bool]$On)
    $flag = Get-DeviceFlag $Name
    if ($On) { Set-Content -LiteralPath $flag -Value 'hold' -Encoding ascii }
    elseif (Test-Path $flag) { Remove-Item -LiteralPath $flag -Force }
}

function Read-Pid {
    param([string]$Name)
    $file = Get-PidFile $Name
    if (Test-Path $file) {
        try { return [int]((Get-Content -LiteralPath $file -Raw).Trim()) } catch { return 0 }
    }
    return 0
}

function Set-Pid {
    param([string]$Name, [int]$ProcessId)
    Set-Content -LiteralPath (Get-PidFile $Name) -Value $ProcessId -Encoding ascii
}

function Clear-Pid {
    param([string]$Name)
    Remove-Item -LiteralPath (Get-PidFile $Name) -Force -ErrorAction SilentlyContinue
}

function Test-Alive {
    param([int]$ProcessId)
    if ($ProcessId -le 0) { return $false }
    foreach ($line in @(tasklist /fi "PID eq $ProcessId" /fo csv /nh 2>$null)) {
        if ("$line" -match '^"[^"]*","(\d+)"') { if ([int]$Matches[1] -eq $ProcessId) { return $true } }
    }
    return $false
}

function Get-DataIngestorPids {
    $ids = @()
    foreach ($line in @(tasklist /fi "IMAGENAME eq data_ingestor.exe" /fo csv /nh 2>$null)) {
        if ("$line" -match '^"[^"]*","(\d+)"') { $ids += [int]$Matches[1] }
    }
    return $ids
}

function Get-EnginePid {
    param($Device)
    $processId = Read-Pid $Device.Name
    if (Test-Alive $processId) { return $processId }
    Clear-Pid $Device.Name
    return 0
}

function Remove-Orphans {
    $known = @()
    foreach ($d in $devices) {
        $p = Read-Pid $d.Name
        if (Test-Alive $p) { $known += $p }
    }
    $extra = @(Get-DataIngestorPids | Where-Object { $known -notcontains $_ })
    if ($extra.Count -eq 0) { return }
    try {
        $found = @(Get-CimInstance Win32_Process -Filter "Name='data_ingestor.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $extra -contains [int]$_.ProcessId })
        foreach ($p in $found) {
            taskkill /F /T /PID $p.ProcessId 2>&1 | Out-Null
            Write-Log "orphan engine killed pid=$($p.ProcessId)"
        }
    } catch {
        foreach ($id in $extra) { taskkill /F /T /PID $id 2>&1 | Out-Null }
    }
}

function Start-Engine {
    param($Device, [switch]$Quiet)
    $name = $Device.Name
    if (Test-Path $offFlg) {
        if (-not $Quiet) { Write-Host "[$name] disabled globally (use enable)" -ForegroundColor DarkGray }
        return
    }
    if (Test-Held $name) {
        Write-Log "$name held by user (not starting)"
        if (-not $Quiet) { Write-Host "[$name] held (stopped by user)" -ForegroundColor DarkGray }
        return
    }
    $existing = Get-EnginePid $Device
    if ($existing -gt 0) {
        Write-Log "$name already running pid=$existing"
        if (-not $Quiet) { Write-Host "[$name] already running (pid=$existing)" -ForegroundColor DarkGray }
        return
    }
    if (-not (Test-Path $exe)) { Write-Host "[$name] exe missing: $exe" -ForegroundColor Red; return }
    if (-not (Test-Path (Join-Path $dist $Device.Config))) { Write-Host "[$name] config missing" -ForegroundColor Red; return }

    $launchLock = $null
    try {
        $launchLock = [System.IO.File]::Open((Join-Path $logDir "$name.launch.lock"), 'OpenOrCreate', 'ReadWrite', 'None')
    } catch {
        return
    }

    try {
        $existing = Get-EnginePid $Device
        if ($existing -gt 0) { return }

        $before = @(Get-DataIngestorPids)
        $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
        $out = Join-Path $logDir "$name-$stamp.log"
        $err = Join-Path $logDir "$name-$stamp.err.log"
        cmd /c ('start "" /b "{0}" {1} 1>>"{2}" 2>>"{3}"' -f $exe, $Device.Config, $out, $err)

        $newPid = 0
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Milliseconds 500
            # OLD: $fresh = @(Get-DataIngestorPids | Where-Object { $before -notcontains $_ })
            # NEW: علاوه بر $before، pidهایی که برای موتور دیگری ثبت شده‌اند هم کنار گذاشته می‌شوند،
            #      وگرنه ممکن است هر دو موتور یک pid بگیرند (مثلاً 8648 برای sensor و gps)
            #      و بعد یکی از آن‌ها به‌اشتباه orphan تشخیص داده و کشته شود.
            $otherPids = @()
            foreach ($o in $devices) {
                if ($o.Name -ne $name) { $otherPids += (Read-Pid $o.Name) }
            }
            $fresh = @(Get-DataIngestorPids | Where-Object { $before -notcontains $_ -and $otherPids -notcontains $_ })
            if ($fresh.Count -gt 0) { $newPid = $fresh[0]; break }
        }

        if ($newPid -gt 0) {
            Set-Pid $name $newPid
            Write-Log "$name started pid=$newPid"
            if (-not $Quiet) { Write-Host "[$name] started (pid=$newPid)" -ForegroundColor Green }
        } else {
            Write-Log "$name FAILED to start err=$err"
            if (-not $Quiet) { Write-Host "[$name] FAILED to start - see $err" -ForegroundColor Red }
        }

        Get-ChildItem -LiteralPath $logDir -Filter "$name-*.log" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime -Descending | Select-Object -Skip 8 | Remove-Item -Force -ErrorAction SilentlyContinue
    } finally {
        if ($launchLock) { $launchLock.Close() }
    }
}

function Stop-Engine {
    param($Device)
    $processId = Get-EnginePid $Device
    if ($processId -le 0) { return }
    taskkill /F /T /PID $processId 2>&1 | Out-Null
    Clear-Pid $Device.Name
    Write-Log "$($Device.Name) stopped pid=$processId"
    Write-Host "[$($Device.Name)] stopped"
}

function Show-Engine {
    param($Device)
    $processId = Get-EnginePid $Device
    if ($processId -gt 0) {
        Write-Host "[$($Device.Name)] RUNNING (pid=$processId)" -ForegroundColor Green
    } elseif (Test-Held $Device.Name) {
        Write-Host "[$($Device.Name)] STOPPED by user" -ForegroundColor Yellow
    } else {
        Write-Host "[$($Device.Name)] not running" -ForegroundColor Yellow
    }
}

function Show-Task {
    $task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($task) {
        $info = Get-ScheduledTaskInfo -TaskName $taskName
        Write-Host "task '$taskName': $($task.State) | lastRun=$($info.LastRunTime) | lastResult=$($info.LastTaskResult)"
    } else {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        $adm = (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        if ($adm) { Write-Host "task '$taskName': not installed" }
        else { Write-Host "task '$taskName': installed (run as Administrator to see details)" }
    }
}

function Write-StatusFile {
    $lines = @()
    foreach ($d in $devices) {
        $p = Get-EnginePid $d
        if ($p -gt 0) { $lines += "$($d.Name)=RUNNING pid=$p" }
        elseif (Test-Held $d.Name) { $lines += "$($d.Name)=STOPPED" }
        else { $lines += "$($d.Name)=DOWN" }
    }
    $lines += "watcher=$([bool](Get-Process -Id $PID -ErrorAction SilentlyContinue))"
    Set-Content -LiteralPath $statFile -Value ($lines -join "`n") -Encoding ascii
}

function Invoke-EngineAction {
    param([string]$Act, [string]$Name)
    if ($Name -eq '') {
        switch ($Act) {
            'start' {
                Remove-Orphans
                foreach ($x in $devices) { Set-Hold $x.Name $false; Start-Engine $x }
            }
            'stop' {
                foreach ($x in $devices) { Set-Hold $x.Name $true; Stop-Engine $x }
                Remove-Orphans
            }
            'restart' {
                # NEW - restart action (OLD: only start/stop existed, no restart at all)
                # kill the running process first, then start it again
                foreach ($x in $devices) { Set-Hold $x.Name $false; Stop-Engine $x }
                Start-Sleep -Milliseconds 700
                Remove-Orphans
                foreach ($x in $devices) { Start-Engine $x }
            }
        }
        return
    }
    $dev = $devices | Where-Object { $_.Name -eq $Name }
    # NEW: 'restart' = kill + start again (OLD: only 'start' and 'stop')
    if ($Act -eq 'restart') {
        Set-Hold $Name $false
        Stop-Engine $dev
        Start-Sleep -Milliseconds 700
        Remove-Orphans
        Start-Engine $dev
    }
    elseif ($Act -eq 'start') { Set-Hold $Name $false; Start-Engine $dev }
    else { Set-Hold $Name $true; Stop-Engine $dev }
}

function Process-Requests {
    $files = @(Get-ChildItem -LiteralPath $reqDir -Filter '*.req' -ErrorAction SilentlyContinue)
    foreach ($f in $files) {
        $raw = ''
        try { $raw = Get-Content -LiteralPath $f.FullName -Raw } catch {}
        Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue
        $clean = (("$raw" -replace '[^A-Za-z0-9 ]', ' ') -replace '\s+', ' ').Trim().ToLower()
        if (-not $clean) { continue }
        $parts = $clean -split ' '
        $a = $parts[0]
        $n = if ($parts.Count -gt 1) { $parts[1] } else { '' }
        if ($n -and -not ($devices | Where-Object { $_.Name -eq $n })) { $n = '' }
        # NEW: 'restart' added to the accepted actions (OLD: only start/stop were accepted)
        if ($a -ne 'start' -and $a -ne 'stop' -and $a -ne 'restart') { continue }
        Invoke-EngineAction $a $n
        Write-Log "request done: $a $n"
        Set-Content -LiteralPath (Join-Path $ackDir $f.Name) -Value ("{0} {1} {2}" -f (Get-Date -Format 'HH:mm:ss'), $a, $n) -Encoding ascii
    }
}

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Request-Admin {
    param([string]$ArgLine)
    Write-Host 'Requesting Administrator rights...'
    Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File "{0}" {1} -NoPause' -f $self, $ArgLine)
    exit 0
}

function Set-AutoRun {
    param([bool]$On)
    $exePath = Join-Path $dist 'log_viewer.exe'
    if ($On) {
        Set-ItemProperty -Path $runKey -Name 'MineLogViewer' -Value ('"{0}"' -f $exePath) -Type String -ErrorAction SilentlyContinue
        Write-Host "[OK] log window will open automatically at Windows start"
    } else {
        Remove-ItemProperty -Path $runKey -Name 'MineLogViewer' -ErrorAction SilentlyContinue
        Write-Host '[OK] log window will not open automatically'
    }
}

function Show-Menu {
    while ($true) {
        Write-Host ''
        Write-Host '================ MINE DATA INGESTION ================' -ForegroundColor Cyan
        Write-Host '  1) status     - engine status + scheduled task'
        Write-Host '  2) start      - start both engines (sensor + gps)'
        Write-Host '  3) stop       - stop both engines'
        Write-Host '  4) logs       - open the live log window'
        Write-Host '  5) install    - install boot autostart (run as Administrator)'
        Write-Host '  6) uninstall  - remove boot autostart'
        Write-Host '  0) exit       - quit'
        $choice = Read-Host 'Your choice'
        if ($null -eq $choice) { return }
        $choice = "$choice".Trim()
        if ($choice -eq '0' -or $choice -eq '') { Write-Host 'bye'; return }
        $map = @{ '1' = 'status'; '2' = 'start'; '3' = 'stop'; '4' = 'logs'; '5' = 'install'; '6' = 'uninstall' }
        $act = $map[$choice]
        if (-not $act) { Write-Host 'Invalid option' -ForegroundColor Red; continue }
        Write-Host ''
        & powershell -NoProfile -ExecutionPolicy Bypass -File $self $act
        [void](Read-Host 'Press Enter to go back to the menu')
    }
}

if ($Action -eq '' -or $Action -eq 'menu') { Show-Menu; exit }

switch ($Action) {

    'start' {
        Invoke-EngineAction 'start' $Device
        if ($Device -eq '') {
            Write-Host ''
            Write-Host "Logs: $logDir"
            Write-Host 'The watcher (if running) keeps both engines alive automatically.'
        }
    }

    'stop' {
        Invoke-EngineAction 'stop' $Device
        if ($Device -eq '') { Write-Host '[stopped] watcher will not restart them' }
    }

    'disable' {
        if (-not (Test-Admin)) { Request-Admin 'disable' }
        Set-Content -LiteralPath $offFlg -Value 'disabled' -Encoding ascii
        foreach ($d in $devices) { Set-Hold $d.Name $true; Stop-Engine $d }
        Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
        foreach ($pass in 1..2) {
            Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
                Where-Object { $_.CommandLine -like '*engine_manager.ps1*watch*' } |
                ForEach-Object { taskkill /F /T /PID $_.ProcessId 2>&1 | Out-Null }
            Start-Sleep -Seconds 2
        }
        Remove-Item -LiteralPath (Join-Path $logDir 'watcher.lock') -Force -ErrorAction SilentlyContinue
        Set-AutoRun $false
        Write-Host "[OK] EVERYTHING DISABLED - engines stopped and scheduled task removed." -ForegroundColor Yellow
        Write-Host 'Click ENABLE ALL in log_viewer.exe (or run install) to turn everything back on.'
    }

    'enable' {
        if (-not (Test-Admin)) { Request-Admin 'enable' }
        Remove-Item -LiteralPath $offFlg -Force -ErrorAction SilentlyContinue
        Set-AutoRun $true
        $existingTask = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        if (-not $existingTask) {
            $taskAction = New-ScheduledTaskAction -Execute 'powershell.exe' `
                -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" watch' -f $self) `
                -WorkingDirectory $dist
            $trigger = New-ScheduledTaskTrigger -AtStartup
            try { $trigger.Delay = 'PT30S' } catch {}
            $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
            $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
                -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
                -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
            Register-ScheduledTask -TaskName $taskName -Action $taskAction -Trigger $trigger `
                -Principal $principal -Settings $settings -Force | Out-Null
        } else {
            Enable-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue | Out-Null
        }
        if (Test-Path $pauseFlg) { Remove-Item -LiteralPath $pauseFlg -Force }
        Start-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        foreach ($d in $devices) { Set-Hold $d.Name $false }
        Invoke-EngineAction 'start' ''
        Write-Host "[OK] ENABLED - engines running, scheduled task restored." -ForegroundColor Green
    }

    'status' {
        Write-Host '=== Ingestion engines ==='
        foreach ($d in $devices) { Show-Engine $d }
        $total = @(Get-DataIngestorPids).Count
        Write-Host "engine processes found by tasklist: $total"
        Write-Host ''
        Write-Host '=== Scheduled task ==='
        Show-Task
        if (Test-Path $offFlg) {
            Write-Host ''
            Write-Host '*** DISABLED: engines and auto start are off. Open log_viewer.exe to enable. ***' -ForegroundColor Yellow
        }
    }

    'logs' {
        $viewer = Join-Path $dist 'log_viewer.exe'
        if (-not (Test-Path $viewer)) { Write-Host "[ERROR] not found: $viewer" -ForegroundColor Red; return }
        $cfg = Join-Path $dist 'config_sensor.json'
        Start-Process -FilePath $viewer -ArgumentList "`"$cfg`""
        Write-Host '[OK] Log window opened (UDP 9999 sensor + 9998 gps)' -ForegroundColor Green
    }

    'watch' {
        $lockPath = Join-Path $logDir 'watcher.lock'
        try {
            $lockFile = [System.IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
        } catch {
            Write-Host '[ERROR] Another watcher is already running.' -ForegroundColor Red
            exit 1
        }
        if (Test-Path $pauseFlg) { Remove-Item -LiteralPath $pauseFlg -Force }
        Write-Log "watcher started dir=$dist exe=$exe"

        # OLD: فقط هر ۵ ثانیه یک‌بار درخواست‌های دکمه‌ها را می‌خواند (Start-Sleep -Seconds 5)
        #      یعنی هر کلیک تا ۵ ثانیه معطل می‌ماند.
        # NEW: رویدادمحور - هر فایل .req که ساخته شود بلافاصله بیدار می‌شویم و همان لحظه
        #      عمل می‌کنیم. عدد ۲ فقط نقش «شبکه‌ی ایمنی» دارد: اگر رویداد از دست برود،
        #      حداکثر ۲ ثانیه بعد بررسی می‌شود.
        if (-not (Test-Path $reqDir)) { New-Item -ItemType Directory -Force -Path $reqDir | Out-Null }
        $reqWatcher = $null
        try {
            $reqWatcher = New-Object System.IO.FileSystemWatcher
            $reqWatcher.Path = $reqDir
            $reqWatcher.Filter = '*.req'
            $reqWatcher.NotifyFilter = [System.IO.NotifyFilters]::FileName
            $reqWatcher.EnableRaisingEvents = $true
            Register-ObjectEvent -InputObject $reqWatcher -EventName Created | Out-Null
            Write-Log 'request watcher active (event driven)'        } catch {
            Write-Log "request watcher unavailable, fallback polling only: $($_.Exception.Message)"
        }

        Start-Sleep -Seconds 2
        while ($true) {
            if (Test-Path $offFlg) {
                Write-Log 'watcher exiting: system disabled'
                try {
                    $reqWatcher.EnableRaisingEvents = $false
                    Get-EventSubscriber -ErrorAction SilentlyContinue | Unregister-Event -ErrorAction SilentlyContinue
                    $reqWatcher.Dispose()
                } catch {}
                exit 0
            }
            # بیدار شدن فوری با رویداد ساخت فایل .req، و در صورت از دست رفتن رویداد ۲ ثانیه
            Wait-Event -Timeout 2 | Remove-Event
            Process-Requests
            Remove-Orphans
            foreach ($d in $devices) { Start-Engine $d -Quiet }
            Write-StatusFile
        }
    }

    'install' {
        if (-not (Test-Admin)) {
            Request-Admin 'install'
        }

        $taskAction = New-ScheduledTaskAction -Execute 'powershell.exe' `
            -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" watch' -f $self) `
            -WorkingDirectory $dist
        $trigger = New-ScheduledTaskTrigger -AtStartup
        try { $trigger.Delay = 'PT30S' } catch {}
        $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

        Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 2
        Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -like '*engine_manager.ps1*watch*' -or $_.CommandLine -like '*ingest.ps1*watch*' } |
            ForEach-Object {
                taskkill /F /T /PID $_.ProcessId 2>&1 | Out-Null
                Write-Host "old watcher stopped (pid=$($_.ProcessId))"
            }
        Get-CimInstance Win32_Process -Filter "Name='backend4.exe'" -ErrorAction SilentlyContinue |
            ForEach-Object {
                taskkill /F /T /PID $_.ProcessId 2>&1 | Out-Null
                Write-Host "legacy backend4 stopped (pid=$($_.ProcessId))"
            }
        foreach ($x in $devices) { Stop-Engine $x }
        Remove-Item -LiteralPath (Join-Path $logDir 'watcher.lock') -Force -ErrorAction SilentlyContinue

        Register-ScheduledTask -TaskName $taskName -Action $taskAction -Trigger $trigger `
            -Principal $principal -Settings $settings -Force | Out-Null

        if (Test-Path $pauseFlg) { Remove-Item -LiteralPath $pauseFlg -Force }
        Start-ScheduledTask -TaskName $taskName
        Write-Host "[OK] Task '$taskName' installed: starts at boot as SYSTEM, keeps both engines alive." -ForegroundColor Green
        Write-Host "Status: powershell -NoProfile -ExecutionPolicy Bypass -File `"$self`" status"
        if (-not $NoPause) { [void](Read-Host 'Press Enter to close this window') }
    }
    'uninstall' {
        Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
        foreach ($d in $devices) { Stop-Engine $d }
        Write-Host "[OK] Task '$taskName' removed." -ForegroundColor Green
    }
}
