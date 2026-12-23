param(
    [Parameter(Mandatory=$true)][string]$InstallerPath,
    [Parameter(Mandatory=$true)][string]$ExpectedSha256,
    [Parameter(Mandatory=$true)][int]$AppPid,
    [Parameter(Mandatory=$true)][string]$AppExePath,
    [Parameter(Mandatory=$true)][string]$InstallDir,
    [Parameter(Mandatory=$true)][string]$LogPath
)

$ErrorActionPreference = "Stop"

function Write-Log([string]$Msg) {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    Add-Content -Path $LogPath -Value "[$ts] $Msg" -Encoding UTF8
}

$rollbackDir = Join-Path $env:LOCALAPPDATA "AvelinCode_Rollback"

try {
    New-Item -ItemType Directory -Force -Path (Split-Path $LogPath -Parent) | Out-Null
    Write-Log "=== AVELIN CODE External Updater Started ==="
    Write-Log "Installer: $InstallerPath | AppPID: $AppPid | InstallDir: $InstallDir"

    # 1. Wait for main AVELIN CODE process to exit so locked binaries can be replaced safely
    $waited = 0
    while ($waited -lt 60) {
        $proc = Get-Process -Id $AppPid -ErrorAction SilentlyContinue
        if (-not $proc) { break }
        Start-Sleep -Milliseconds 500
        $waited += 0.5
    }
    if (Get-Process -Id $AppPid -ErrorAction SilentlyContinue) {
        Write-Log "App process $AppPid still running after 60s; aborting update."
        exit 2
    }

    # 2. Re-verify SHA-256 before executing installer
    if (-not (Test-Path -LiteralPath $InstallerPath)) {
        Write-Log "Installer not found: $InstallerPath"
        exit 3
    }
    $actualHash = (Get-FileHash -LiteralPath $InstallerPath -Algorithm SHA256).Hash.ToLower()
    if ($actualHash -ne $ExpectedSha256.ToLower()) {
        Write-Log "SHA-256 verification FAILED! Expected=$ExpectedSha256 Actual=$actualHash"
        exit 4
    }
    Write-Log "SHA-256 verified OK: $actualHash"

    # 3. Create program directory rollback snapshot (user data in %APPDATA%\AvelinCode is untouched)
    $hasSnapshot = $false
    if ((Test-Path -LiteralPath $InstallDir) -and (Test-Path -LiteralPath $AppExePath)) {
        if (Test-Path -LiteralPath $rollbackDir) {
            Remove-Item -LiteralPath $rollbackDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        Write-Log "Creating rollback snapshot of $InstallDir -> $rollbackDir"
        Copy-Item -LiteralPath $InstallDir -Destination $rollbackDir -Recurse -Force
        $hasSnapshot = $true
    }

    # 4. Run installer silently (Inno Setup .exe, Windows Installer .msi, or test .cmd/.bat)
    $ext = [System.IO.Path]::GetExtension($InstallerPath).ToLower()
    if ($ext -eq ".msi") {
        $proc = Start-Process -FilePath "msiexec.exe" -ArgumentList @("/i", "`"$InstallerPath`"", "/qn", "/norestart") -Wait -PassThru
        $exitCode = [int]$proc.ExitCode
    } elseif ($ext -eq ".cmd" -or $ext -eq ".bat") {
        & cmd.exe /c "`"$InstallerPath`""
        $exitCode = [int]$LASTEXITCODE
    } else {
        $proc = Start-Process -FilePath $InstallerPath -ArgumentList @(
            "/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES", "/CLOSEAPPLICATIONS", "/SP-"
        ) -Wait -PassThru
        $exitCode = [int]$proc.ExitCode
    }
    Write-Log "Installer exited with code: $exitCode"

    if ($exitCode -ne 0) {
        Write-Log "Installer FAILED (code=$exitCode). Initiating automatic rollback..."
        if ($hasSnapshot -and (Test-Path -LiteralPath $rollbackDir)) {
            if (Test-Path -LiteralPath $InstallDir) {
                Remove-Item -LiteralPath $InstallDir -Recurse -Force -ErrorAction SilentlyContinue
            }
            Copy-Item -LiteralPath $rollbackDir -Destination $InstallDir -Recurse -Force
            Write-Log "Rollback completed successfully."
        }
        if (Test-Path -LiteralPath $AppExePath) {
            try {
                Start-Process -FilePath $AppExePath
            } catch {
                Write-Log "Relaunch after rollback skipped: $($_.Exception.Message)"
            }
        }
        exit $exitCode
    }

    # 5. Cleanup rollback snapshot & restart updated AVELIN CODE
    if (Test-Path -LiteralPath $rollbackDir) {
        Remove-Item -LiteralPath $rollbackDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-Log "Update installed successfully. Relaunching $AppExePath"
    if (Test-Path -LiteralPath $AppExePath) {
        Start-Process -FilePath $AppExePath
    }
    exit 0
} catch {
    Write-Log "Unhandled updater error: $($_.Exception.Message)"
    if (Test-Path -LiteralPath $rollbackDir) {
        try {
            if (Test-Path -LiteralPath $InstallDir) {
                Remove-Item -LiteralPath $InstallDir -Recurse -Force -ErrorAction SilentlyContinue
            }
            Copy-Item -LiteralPath $rollbackDir -Destination $InstallDir -Recurse -Force
            Write-Log "Emergency rollback restored previous binaries."
        } catch {
            Write-Log "Emergency rollback failed: $($_.Exception.Message)"
        }
    }
    exit 1
}
