# joidy - CLI for managing the Joidy Docker stack (Windows PowerShell)
#
# Installation:
#   Copy scripts/joidy.ps1 to a folder in your PATH (e.g., $HOME\.local\bin)
#   Or add the scripts folder to your PATH:
#     [Environment]::SetEnvironmentVariable("Path", $env:Path + ";$PWD\scripts", "User")
#
# Usage:
#   .\joidy.ps1 up       Start all services (detached; checks for updated images)
#   .\joidy.ps1 down     Stop all services
#   .\joidy.ps1 sleep    Stop heavy services (ai-service, worker)
#   .\joidy.ps1 wake     Restart heavy services from hibernation
#   .\joidy.ps1 restart  Recreate all containers (applies updated images)
#   .\joidy.ps1 update   Pull latest images and recreate all containers
#   .\joidy.ps1 status   Show service status
#   .\joidy.ps1 pull     Pull latest images (without recreating containers)
#   .\joidy.ps1 logs     Tail logs (all services)
#   .\joidy.ps1 logs api Tail logs for a specific service
#   .\joidy.ps1 idle enable [--idle-hibernate-db]
#                        Start the idle watchdog (auto-sleep when unused)
#   .\joidy.ps1 idle disable   Stop the watchdog (services untouched)
#   .\joidy.ps1 idle status    Watcher state, last activity, time until sleep
#   .\joidy.ps1 backup   Write a compressed pg_dump to the backups dir
#   .\joidy.ps1 restore <file> [-Force]   Restore a dump into the database
#   .\joidy.ps1 help     Show this help message

param(
  [Parameter(Position = 0)]
  [string]$Command = "help",

  [Parameter(Position = 1)]
  [string]$Service = "",

  [Parameter(Position = 2, ValueFromRemainingArguments = $true)]
  [string[]]$Rest = @(),

  [switch]$Force
)

function Write-Status($msg) { Write-Host "[$(Get-Date -Format 'HH:mm:ss')] $msg" -ForegroundColor Blue }
function Write-Ok($msg)     { Write-Host "$([char]0x2713) $msg" -ForegroundColor Green }
function Write-Warn($msg)   { Write-Host "$([char]0x26A0) $msg" -ForegroundColor Yellow }
function Write-Err($msg)    { Write-Host "$([char]0x2717) $msg" -ForegroundColor Red }

# Resolve project directory.
# Priority: JOIDY_DIR env var -> ~/.config/joidy/path file -> script location (../)
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

if ($env:JOIDY_DIR -and (Test-Path $env:JOIDY_DIR)) {
  $ProjectDir = $env:JOIDY_DIR
} elseif (Test-Path "$env:USERPROFILE\.config\joidy\path") {
  $ProjectDir = Get-Content "$env:USERPROFILE\.config\joidy\path" -Raw
  $ProjectDir = $ProjectDir.Trim()
} else {
  $ProjectDir = Split-Path -Parent $ScriptDir
}

if (-not (Test-Path "$ProjectDir\docker-compose.yml")) {
  Write-Err "docker-compose.yml not found in $ProjectDir"
  Write-Host "Set JOIDY_DIR env var or create ~/.config/joidy/path with the project path."
  exit 1
}

Set-Location $ProjectDir

# --- .env bootstrap -----------------------------------------------
# Resolve which .env file to use:
# 1. $ProjectDir\.env           (git-clone install - writable)
# 2. $env:USERPROFILE\.config\joidy\.env  (AUR/system install - project dir is read-only)
# 3. Auto-create from .env.example with generated secrets
$ConfigDirJoidy = Join-Path $env:USERPROFILE ".config\joidy"
$EnvFile = ""
$EnvFileArg = @()

if (Test-Path "$ProjectDir\.env") {
  $EnvFile = "$ProjectDir\.env"
} elseif ((Test-Path "$ProjectDir\.env.example") -and -not (Test-Path "$ProjectDir\.env")) {
  # Check if project dir is writable
  $canWrite = $false
  try {
    $testFile = Join-Path $ProjectDir ".joidy_write_test"
    [System.IO.File]::WriteAllText($testFile, "test")
    Remove-Item $testFile -Force
    $canWrite = $true
  } catch {
    $canWrite = $false
  }

  if ($canWrite) {
    Copy-Item "$ProjectDir\.env.example" "$ProjectDir\.env"
    $EnvFile = "$ProjectDir\.env"
    Write-Status "Created .env from .env.example"
  } else {
    # Project dir is read-only - use user config dir
    if (-not (Test-Path $ConfigDirJoidy)) {
      New-Item -ItemType Directory -Path $ConfigDirJoidy -Force | Out-Null
    }
    $EnvFile = Join-Path $ConfigDirJoidy ".env"
    if (-not (Test-Path $EnvFile)) {
      Copy-Item "$ProjectDir\.env.example" $EnvFile
      Write-Status "Created .env in $ConfigDirJoidy (project dir is read-only)"
    }
    $EnvFileArg = @("--env-file", $EnvFile)
  }
}

# Auto-generate required secrets if empty or placeholder
function Generate-Secret($Length) {
  $bytes = New-Object byte[] $Length
  $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
  $rng.GetBytes($bytes)
  return -join ($bytes | ForEach-Object { $_.ToString("x2") })
}

# Raw (unexpanded) JOIDY_VAULT_PATH from .env — consumed by the vault
# bind-mount guard (#2260) to detect placeholder values before compose up.
$script:JoidyVaultRaw = $null

if ($EnvFile -and (Test-Path $EnvFile)) {
  $envContent = Get-Content $EnvFile -Raw
  $changed = $false

  # POSTGRES_PASSWORD
  if ($envContent -match '(?m)^POSTGRES_PASSWORD=(\s*|0+)\s*$') {
    $newPw = Generate-Secret 24
    $envContent = $envContent -replace '(?m)^POSTGRES_PASSWORD=.*', "POSTGRES_PASSWORD=$newPw"
    Write-Ok "Generated POSTGRES_PASSWORD"
    $changed = $true
  }

  # SECRET_KEY
  if ($envContent -match '(?m)^SECRET_KEY=(\s*|change_this_to_a_random_secret_key|0+)\s*$') {
    $newSk = Generate-Secret 32
    $envContent = $envContent -replace '(?m)^SECRET_KEY=.*', "SECRET_KEY=$newSk"
    Write-Ok "Generated SECRET_KEY"
    $changed = $true
  }

  # INTERNAL_SECRET - shared secret for API -> ai-service auth (#1277).
  # .env files predating #1277 may not contain the line at all: append it
  # when missing instead of relying on -replace alone.
  if ($envContent -notmatch '(?m)^INTERNAL_SECRET=\S') {
    $newIs = Generate-Secret 32
    if ($envContent -match '(?m)^#?INTERNAL_SECRET=') {
      $envContent = $envContent -replace '(?m)^#?INTERNAL_SECRET=.*', "INTERNAL_SECRET=$newIs"
    } else {
      $envContent = $envContent.TrimEnd() + "`nINTERNAL_SECRET=$newIs`n"
    }
    Write-Ok "Generated INTERNAL_SECRET"
    $changed = $true
  }

  # GRAFANA_ADMIN_PASSWORD
  if ($envContent -match '(?m)^GRAFANA_ADMIN_PASSWORD=(\s*|0+)\s*$') {
    $newGrafanaPw = Generate-Secret 24
    $envContent = $envContent -replace '(?m)^GRAFANA_ADMIN_PASSWORD=.*', "GRAFANA_ADMIN_PASSWORD=$newGrafanaPw"
    Write-Ok "Generated GRAFANA_ADMIN_PASSWORD"
    $changed = $true
  }

  if ($changed) {
    $envContent | Set-Content $EnvFile -NoNewline
    Write-Warn "Auto-generated required secrets in $EnvFile"
    Write-Warn "Edit $EnvFile to add: GEMINI_API_KEY, JOIDY_VAULT_PATH, etc."
  }

  # Expand ~ in JOIDY_VAULT_PATH - Docker bind mounts require absolute
  # paths and do not expand `~`. The settings UI lets users enter home-relative
  # paths (e.g. ~/Documentos/notas/mi-vault). Export the expanded value for
  # this compose run; .env keeps the raw ~/... form so the UI stays clean.
  # JOIDY_VAULT_PATH is canonical; OBSIDIAN_VAULT_PATH is the deprecated
  # fallback name pre-#2492 .env files still carry — prefer the new one.
  $vaultMatch = [regex]::Match($envContent, '(?m)^JOIDY_VAULT_PATH=(.+)$')
  if (-not $vaultMatch.Success) { $vaultMatch = [regex]::Match($envContent, '(?m)^OBSIDIAN_VAULT_PATH=(.+)$') }
  if ($vaultMatch.Success) {
    $vaultRaw = $vaultMatch.Groups[1].Value.Trim()
    $script:JoidyVaultRaw = $vaultRaw
    $vaultExpanded = $vaultRaw
    if ($vaultRaw -eq '~') {
      $vaultExpanded = $HOME
    } elseif ($vaultRaw -match '^~/(.*)') {
      $vaultExpanded = Join-Path $HOME $Matches[1]
    }
    $vaultExpanded = $vaultExpanded -replace '\\', '/'
    if ($vaultExpanded -ne $vaultRaw) {
      Write-Ok "Expanded JOIDY_VAULT_PATH: $vaultRaw -> $vaultExpanded"
    }
    # Export the deprecated name too so compose overrides that still
    # reference ${OBSIDIAN_VAULT_PATH} keep working (#2492).
    $env:JOIDY_VAULT_PATH = $vaultExpanded
    $env:OBSIDIAN_VAULT_PATH = $vaultExpanded
  }
}

$HIBERNATE_SERVICES = @("ai-service", "worker")

# Idle-watchdog state directory — mirrors the bash CLI: <project>/data/idle,
# falling back to a per-user dir when the project dir is read-only.
$DataDir = Join-Path $ProjectDir "data"
try {
  New-Item -ItemType Directory -Path $DataDir -Force -ErrorAction Stop | Out-Null
} catch {
  $DataDir = Join-Path $env:LOCALAPPDATA "joidy\data"
}
$IdleDir = Join-Path $DataDir "idle"

function Test-Command($Cmd) {
  $null = Get-Command $Cmd -ErrorAction SilentlyContinue
  return $?
}

$script:containerComposeCmd = "docker compose"

# Only commands that drive the compose stack require a container engine —
# `joidy help` and usage errors must work on a bare machine: install.ps1
# lets users install Docker Desktop *after* the CLI is on PATH, and help is
# the first thing they reach for.
$stackCommands = @('up','down','sleep','wake','restart','update','status','pull','logs','idle','backup','restore')
if ($stackCommands -contains $Command) {
  if (Test-Command "docker") {
    if (Test-Command "docker-compose") {
      $script:containerComposeCmd = "docker-compose"
    } else {
      $script:containerComposeCmd = "docker compose"
    }
  } elseif (Test-Command "podman") {
    if (Test-Command "podman-compose") {
      $script:containerComposeCmd = "podman-compose"
    } else {
      $script:containerComposeCmd = "podman compose"
    }
  } else {
    Write-Err "Neither Docker nor Podman is installed or in PATH"
    exit 1
  }
}

function Test-ContainerEngineReady {
  if ($script:containerComposeCmd -like "docker*") {
    $null = docker info 2>&1
    if ($LASTEXITCODE -ne 0) {
      Write-Err "Docker daemon is not responding or Docker Desktop is not running."
      Write-Host "Please start Docker Desktop and verify that the Docker engine is running." -ForegroundColor Yellow
      return $false
    }
  } elseif ($script:containerComposeCmd -like "podman*") {
    $null = podman info 2>&1
    if ($LASTEXITCODE -ne 0) {
      Write-Err "Podman service is not responding or not running."
      return $false
    }
  }
  return $true
}

function Invoke-ComposeCommand {
  param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ArgsList
  )
  if ($script:containerComposeCmd -eq "docker compose") {
    docker compose @ArgsList
  } elseif ($script:containerComposeCmd -eq "docker-compose") {
    docker-compose @ArgsList
  } elseif ($script:containerComposeCmd -eq "podman compose") {
    podman compose @ArgsList
  } elseif ($script:containerComposeCmd -eq "podman-compose") {
    podman-compose @ArgsList
  }
}

function Get-LanIp {
  # Try to get the first non-loopback IPv4 address
  $ip = "localhost"
  try {
    $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
      Where-Object { $_.IPAddress -ne '127.0.0.1' -and $_.PrefixOrigin -ne 'WellKnown' -and $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -notlike '172.*' } |
      Select-Object -First 1
    if ($ips) { $ip = $ips.IPAddress }
  } catch {
    # Fallback for older PowerShell / non-Windows
    $hostEntry = [System.Net.Dns]::GetHostEntry([System.Net.Dns]::GetHostName())
    foreach ($addr in $hostEntry.AddressList) {
      if ($addr.AddressFamily -eq 'InterNetwork' -and $addr.ToString() -ne '127.0.0.1' -and $addr.ToString() -notlike '169.254.*') {
        $ip = $addr.ToString()
        break
      }
    }
  }
  return $ip
}

function Write-AccessUrl {
  $port = if ($env:FRONTEND_PORT) { $env:FRONTEND_PORT } else { "3000" }
  $ip = Get-LanIp
  Write-Host ""
  Write-Host "+----------------------------------------------+" -ForegroundColor Green
  Write-Host "|  Joidy is running at:                        |" -ForegroundColor Green
  Write-Host "|  http://${ip}:${port}                         |" -ForegroundColor Green
  Write-Host "+----------------------------------------------+" -ForegroundColor Green
}

# Read a setting: env var -> .env file -> default.
function Get-EnvValue($Name, $Default) {
  $envVal = [Environment]::GetEnvironmentVariable($Name)
  if ($envVal) { return $envVal }
  if ($EnvFile -and (Test-Path $EnvFile)) {
    $escaped = [regex]::Escape($Name)
    foreach ($line in (Get-Content $EnvFile -ErrorAction SilentlyContinue)) {
      if ($line -match "^\s*$escaped\s*=\s*(.*)$") {
        return $Matches[1].Trim()
      }
    }
  }
  return $Default
}

# Compose profiles: `ai` is opt-in (AI_SERVICE_ENABLED=true); `backup` is
# opt-out — enabled by default, BACKUP_ENABLED=false disables it.
function Get-ProfileArgs {
  $profileArgs = @()
  if ((Get-EnvValue "AI_SERVICE_ENABLED" "") -eq "true") {
    $profileArgs += @("--profile", "ai")
  }
  if ((Get-EnvValue "BACKUP_ENABLED" "true") -ne "false") {
    $profileArgs += @("--profile", "backup")
  }
  return ,$profileArgs
}

function Get-ImageRepo($Ref) {
  $r = ($Ref -split '@', 2)[0]
  $last = ($r -split '/')[-1]
  if ($last -match ':') {
    $r = $r.Substring(0, $r.LastIndexOf(':'))
  }
  return $r
}

function Get-NormalizedImageRepo($Repo) {
  $r = $Repo
  foreach ($prefix in @('docker.io/', 'index.docker.io/', 'registry-1.docker.io/', 'library/')) {
    if ($r.StartsWith($prefix)) { $r = $r.Substring($prefix.Length) }
  }
  return $r
}

function Get-LocalImageDigest($Image) {
  $repo = Get-NormalizedImageRepo (Get-ImageRepo $Image)
  $lines = & docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' $Image 2>$null
  if ($LASTEXITCODE -ne 0) { return "" }
  foreach ($line in @($lines)) {
    $entry = "$line".Trim()
    if (-not $entry -or $entry -notmatch '@') { continue }
    $parts = $entry -split '@', 2
    if ((Get-NormalizedImageRepo $parts[0]) -eq $repo) {
      return $parts[1]
    }
  }
  return ""
}

function Get-RemoteImageDigest($Image) {
  $out = & docker buildx imagetools inspect --format '{{.Manifest.Digest}}' $Image 2>$null
  if ($LASTEXITCODE -ne 0) { return "" }
  $first = @($out | ForEach-Object { "$_".Trim() } | Where-Object { $_ } | Select-Object -First 1)
  if ($first.Count -eq 0) { return "" }
  $digest = $first[0]
  if ($digest -match '^sha256:[0-9a-f]+$') { return $digest }
  return ""
}

# Automatic image update check (#1967): mirrors scripts/joidy.sh.
# Compares local RepoDigests with the registry manifest digest; prompts in an
# interactive console and falls back to local images with a warning when
# non-interactive or offline. JOIDY_SKIP_UPDATE_CHECK=1 disables it.
function Update-JoidyImages {
  if ($env:JOIDY_SKIP_UPDATE_CHECK -eq "1") { return }
  if ($script:containerComposeCmd -notlike "docker*") { return }
  if (-not (Test-Command "docker")) { return }
  $profile = Get-ProfileArgs
  $raw = @()
  if ($profile.Count -gt 0) {
    $raw = @(Invoke-ComposeCommand @EnvFileArg @profile config --images 2>$null)
  } else {
    $raw = @(Invoke-ComposeCommand @EnvFileArg config --images 2>$null)
  }
  $images = @($raw | ForEach-Object { "$_".Trim() } | Where-Object { $_ -and $_ -notmatch '@sha256:' } | Select-Object -Unique)
  if ($images.Count -eq 0) { return }

  $candidates = @()
  foreach ($img in $images) {
    $local = Get-LocalImageDigest $img
    if ($local) { $candidates += [pscustomobject]@{ Image = $img; Local = $local } }
  }
  if ($candidates.Count -eq 0) { return }

  $null = & docker buildx version 2>$null
  if ($LASTEXITCODE -ne 0) {
    Write-Warn "Image update check skipped: docker buildx is not available - using local images."
    return
  }

  $outdated = @()
  foreach ($c in $candidates) {
    $remote = Get-RemoteImageDigest $c.Image
    if (-not $remote) {
      Write-Warn "Could not check $($c.Image) for updates (offline or registry unavailable) - using local image."
      continue
    }
    if ($remote -ne $c.Local) {
      $outdated += [pscustomobject]@{ Image = $c.Image; Local = $c.Local; Remote = $remote }
      Write-Warn "Updated image available: $($c.Image)"
      Write-Host "    local:  $($c.Local)"
      Write-Host "    remote: $($remote)"
    }
  }
  if ($outdated.Count -eq 0) { return }

  $shouldPull = $true
  if (-not [Console]::IsInputRedirected) {
    $reply = Read-Host "Pull updated images now? [Y/n]"
    if ($reply -match '^(n|no)$') { $shouldPull = $false }
  } else {
    # Non-interactive stdin: keep local images, never start a surprise pull.
    Write-Host "Non-interactive stdin - using local images."
    $shouldPull = $false
  }
  if (-not $shouldPull) {
    Write-Warn "Skipped image pull - continuing with local images. Run 'joidy update' to apply."
    return
  }
  foreach ($o in $outdated) {
    Write-Status "Pulling updated image: $($o.Image)"
    & docker pull $o.Image
    if ($LASTEXITCODE -eq 0) {
      Write-Ok "Updated $($o.Image)"
    } else {
      Write-Warn "Could not pull $($o.Image) - keeping the local image."
    }
  }
}

# Vault bind-mount guard (#2260): mirrors scripts/vault_path_guard.sh. Docker
# auto-creates missing bind-mount sources on the host as directories, so a
# typo'd or placeholder JOIDY_VAULT_PATH would fabricate e.g.
# ~\Documentos\... instead of using the real vault. Placeholder values (and a
# placeholder pointing at an existing-but-empty dir, i.e. one Docker already
# fabricated) fall back to the internal vault; any other missing path aborts.
function Resolve-VaultPathGuard {
  $raw = $script:JoidyVaultRaw
  if (-not $raw) { $raw = $env:JOIDY_VAULT_PATH }
  if (-not $raw) { $raw = $env:OBSIDIAN_VAULT_PATH }
  if (-not $raw) { return }  # unset → compose default ./data/vault applies

  $isPlaceholder = ($raw -eq '~/Documentos/notas/mi-vault' -or $raw -eq '/path/to/your/obsidian/vault')

  $expanded = $raw -replace '\\', '/'
  if ($raw -eq '~') {
    $expanded = $HOME
  } elseif ($raw -match '^~/(.*)') {
    $expanded = (Join-Path $HOME $Matches[1]) -replace '\\', '/'
  }

  $item = Get-Item $expanded -ErrorAction SilentlyContinue
  $isDir = ($null -ne $item) -and $item.PSIsContainer

  if ($isDir) {
    if ($isPlaceholder) {
      $hasEntries = [bool](Get-ChildItem -Force -LiteralPath $expanded -ErrorAction SilentlyContinue | Select-Object -First 1)
      if (-not $hasEntries) {
        Write-Warn "JOIDY_VAULT_PATH is a placeholder pointing at an empty directory ($expanded), likely auto-created by Docker — using the internal vault (data\vault)."
        $env:JOIDY_VAULT_PATH = (Join-Path $ProjectDir "data\vault") -replace '\\', '/'
        $env:OBSIDIAN_VAULT_PATH = $env:JOIDY_VAULT_PATH
        return
      }
    }
    $env:JOIDY_VAULT_PATH = $expanded
    $env:OBSIDIAN_VAULT_PATH = $expanded
    return
  }

  if ($isPlaceholder) {
    Write-Warn "JOIDY_VAULT_PATH is still a placeholder — using the internal vault (data\vault)."
    Write-Host "  Set your real vault path in .env to enable vault sync."
    $env:JOIDY_VAULT_PATH = (Join-Path $ProjectDir "data\vault") -replace '\\', '/'
    $env:OBSIDIAN_VAULT_PATH = $env:JOIDY_VAULT_PATH
    return
  }

  Write-Err "JOIDY_VAULT_PATH does not exist: $expanded"
  Write-Host "  Docker would auto-create it as an empty directory on the host."
  Write-Host "  Create the directory first, fix the path in .env, or remove"
  Write-Host "  JOIDY_VAULT_PATH to use Joidy's internal vault (data\vault)."
  exit 1
}

function Invoke-Up {
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  Resolve-VaultPathGuard
  Write-Status "Starting Joidy services..."
  Update-JoidyImages
  $profile = Get-ProfileArgs
  if ($profile.Count -gt 0) {
    Invoke-ComposeCommand @EnvFileArg @profile up -d
  } else {
    Invoke-ComposeCommand @EnvFileArg up -d
  }
  Write-Status "Waiting for services to stabilize..."
  Start-Sleep -Seconds 5
  Invoke-Status
  Write-AccessUrl
}

function Invoke-Down {
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  Write-Status "Stopping all Joidy services..."
  Invoke-ComposeCommand @EnvFileArg down
  Write-Ok "All services stopped."
}

function Invoke-Sleep {
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  Write-Status "Hibernating heavy services (ai-service, worker)..."
  foreach ($svc in $HIBERNATE_SERVICES) {
    $running = Invoke-ComposeCommand @EnvFileArg ps $svc 2>$null
    if ($running -match $svc) {
      Invoke-ComposeCommand @EnvFileArg stop $svc
      Write-Ok "Stopped $svc"
    } else {
      Write-Warn "$svc is already stopped"
    }
  }
  Write-Host ""
  Write-Ok "Hibernation complete. API, frontend, and database are still running."
  Write-Host "  Use 'joidy wake' to restart heavy services."
}

function Invoke-Wake {
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  Write-Status "Waking heavy services from hibernation..."
  $profile = Get-ProfileArgs
  foreach ($svc in $HIBERNATE_SERVICES) {
    $all = Invoke-ComposeCommand @EnvFileArg @profile ps -a $svc 2>$null
    if ($all -match $svc) {
      $running = Invoke-ComposeCommand @EnvFileArg @profile ps $svc 2>$null
      if ($running -match $svc) {
        Write-Warn "$svc is already running"
      } else {
        Invoke-ComposeCommand @EnvFileArg @profile start $svc
        Write-Ok "Started $svc"
      }
    } else {
      Write-Warn "$svc container not found"
    }
  }
  Write-Host ""
  # If the idle watchdog slept the stack, restore the other recorded
  # services too (frontend, postgres, ...).
  $preSleep = Join-Path $IdleDir "pre_sleep_services"
  if (Test-Path $preSleep) {
    Restore-IdleState
    Write-Ok "Restored services recorded before idle sleep."
  }
  if (Test-Path $IdleDir) {
    [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() | Set-Content (Join-Path $IdleDir "last_activity") -ErrorAction SilentlyContinue
  }
  Write-Ok "Wake complete."
}

# --- Idle watchdog (auto-sleep) -------------------------------------
# Mirrors `joidy idle` in scripts/joidy.sh: a background watcher polls
# established TCP connections on the published ports, active PostgreSQL
# sessions, and vault file changes. After JOIDY_IDLE_TIMEOUT minutes (.env,
# default 15) with no activity it snapshots the running services, sleeps the
# stack via the existing sleep path plus the frontend, and keeps postgres
# running unless enabled with --idle-hibernate-db.

function Get-IdleEnv($Name, $Default) {
  if (Get-Item "env:$Name" -ErrorAction SilentlyContinue) {
    $v = (Get-Item "env:$Name").Value
    if ($v) { return $v }
  }
  if ($EnvFile -and (Test-Path $EnvFile)) {
    foreach ($line in (Get-Content $EnvFile -ErrorAction SilentlyContinue)) {
      if ($line -match "^$Name=(.*)$") {
        $v = $Matches[1].Trim()
        if ($v) { return $v }
      }
    }
  }
  return $Default
}

function Write-IdleLog($msg) {
  $log = Join-Path $IdleDir "watcher.log"
  "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $msg" | Add-Content $log -ErrorAction SilentlyContinue
}

function Get-IdleRunningServices {
  $profile = Get-ProfileArgs
  $out = Invoke-ComposeCommand @EnvFileArg @profile ps --services --filter status=running 2>$null
  return @($out | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
}

function Test-IdleWatcherAlive {
  $pidFile = Join-Path $IdleDir "watcher.pid"
  if (-not (Test-Path $pidFile)) { return $false }
  $watcherPid = (Get-Content $pidFile -Raw -ErrorAction SilentlyContinue)
  if (-not $watcherPid) { return $false }
  return [bool](Get-Process -Id ([int]$watcherPid.Trim()) -ErrorAction SilentlyContinue)
}

# Signal 1: an established TCP connection on a published service port.
# Only api/frontend publish to the host; ai-service and worker are
# internal-only since #1277.
function Test-IdleTcp {
  $ports = @(
    [int](Get-IdleEnv 'FRONTEND_PORT' '3000'),
    [int](Get-IdleEnv 'API_PORT' '8000')
  )
  foreach ($p in $ports) {
    if (Get-NetTCPConnection -LocalPort $p -State Established -ErrorAction SilentlyContinue) { return $true }
  }
  return $false
}

# Signal 2: an active client session on postgres.
function Test-IdleDb {
  if (-not ((Get-IdleRunningServices) -contains 'postgres')) { return $false }
  $u = Get-IdleEnv 'POSTGRES_USER' 'joidy'
  $d = Get-IdleEnv 'POSTGRES_DB' 'joidy'
  $n = Invoke-ComposeCommand @EnvFileArg exec -T postgres psql -U $u -d $d -tAc `
    "SELECT count(*) FROM pg_stat_activity WHERE state='active' AND pid<>pg_backend_pid()" 2>$null
  $n = ("$n").Trim()
  return ($n -match '^\d+$' -and [int]$n -gt 0)
}

# Signal 3: a vault file changed since the previous poll (marker file mtime).
function Test-IdleVault {
  $vault = $env:JOIDY_VAULT_PATH
  if (-not $vault) { $vault = $env:OBSIDIAN_VAULT_PATH }
  if (-not $vault) { $vault = Join-Path $DataDir 'vault' }
  if (-not (Test-Path $vault)) { return $false }
  $marker = Join-Path $IdleDir 'vault.marker'
  $m = Get-Item $marker -ErrorAction SilentlyContinue
  if (-not $m) { New-Item -ItemType File -Path $marker -Force | Out-Null; return $false }
  $hit = Get-ChildItem -Path $vault -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.LastWriteTimeUtc -gt $m.LastWriteTimeUtc } | Select-Object -First 1
  (Get-Item $marker).LastWriteTimeUtc = [DateTime]::UtcNow
  return [bool]$hit
}

function Test-IdleActivity {
  if (Test-IdleTcp)   { return $true }
  if (Test-IdleDb)    { return $true }
  if (Test-IdleVault) { return $true }
  return $false
}

function Invoke-IdleSleep($HibernateDb) {
  $running = Get-IdleRunningServices
  if ($running.Count -eq 0) {
    Write-IdleLog "idle timeout reached but no services running"
    [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() | Set-Content (Join-Path $IdleDir "last_activity")
    return
  }
  $running | Set-Content (Join-Path $IdleDir "pre_sleep_services")
  Write-IdleLog "idle timeout — sleeping (was running: $($running -join ' '), hibernate_db=$HibernateDb)"
  Invoke-Sleep
  $profile = Get-ProfileArgs
  if ($running -contains 'frontend') {
    Invoke-ComposeCommand @EnvFileArg @profile stop frontend 2>$null | Out-Null
    Write-IdleLog "stopped frontend"
  }
  if ($HibernateDb -and ($running -contains 'postgres')) {
    Invoke-ComposeCommand @EnvFileArg @profile stop postgres 2>$null | Out-Null
    Write-IdleLog "stopped postgres (--idle-hibernate-db)"
  }
  [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() | Set-Content (Join-Path $IdleDir "slept")
}

function Restore-IdleState {
  $file = Join-Path $IdleDir "pre_sleep_services"
  if (-not (Test-Path $file)) { return }
  $profile = Get-ProfileArgs
  $running = Get-IdleRunningServices
  $recorded = Get-Content $file | ForEach-Object { $_.Trim() } | Where-Object { $_ }
  foreach ($svc in @('postgres','api','frontend','worker','ai-service') + ($recorded | Where-Object { $_ -notin @('postgres','api','frontend','worker','ai-service') })) {
    if (($recorded -contains $svc) -and (-not ($running -contains $svc))) {
      Invoke-ComposeCommand @EnvFileArg @profile start $svc 2>$null | Out-Null
      Write-IdleLog "restored $svc"
    }
  }
  Remove-Item $file -Force -ErrorAction SilentlyContinue
  Remove-Item (Join-Path $IdleDir "slept") -Force -ErrorAction SilentlyContinue
  [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() | Set-Content (Join-Path $IdleDir "last_activity")
}

# Foreground watcher loop; spawned hidden by `idle enable`.
function Invoke-IdleRun {
  New-Item -ItemType Directory -Path $IdleDir -Force | Out-Null
  $PID | Set-Content (Join-Path $IdleDir "watcher.pid")
  $timeoutMin = [int](Get-IdleEnv 'JOIDY_IDLE_TIMEOUT' '15')
  $pollS = [int](Get-IdleEnv 'JOIDY_IDLE_POLL_SECONDS' '60')
  $hibernate = $false
  $conf = Join-Path $IdleDir "watcher.conf"
  if ((Test-Path $conf) -and (Select-String -Path $conf -Pattern 'IDLE_HIBERNATE_DB=1' -Quiet)) { $hibernate = $true }
  $lastFile = Join-Path $IdleDir "last_activity"
  $sleptFile = Join-Path $IdleDir "slept"
  if (-not (Test-Path $lastFile)) { [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() | Set-Content $lastFile }
  Write-IdleLog "watcher started (pid $PID, timeout=${timeoutMin}m, poll=${pollS}s, hibernate_db=$hibernate)"
  while ($true) {
    try {
      if (Test-IdleActivity) {
        [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() | Set-Content $lastFile
        if (Test-Path $sleptFile) {
          Write-IdleLog "activity detected while asleep — restoring services"
          Restore-IdleState
        }
      } elseif (-not (Test-Path $sleptFile)) {
        $elapsed = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - [int64](Get-Content $lastFile -Raw).Trim()
        if ($elapsed -ge ($timeoutMin * 60)) { Invoke-IdleSleep $hibernate }
      }
    } catch {
      Write-IdleLog "poll error: $_"
    }
    Start-Sleep -Seconds $pollS
  }
}

function Invoke-IdleEnable {
  $hibernate = $Rest -contains '--idle-hibernate-db'
  New-Item -ItemType Directory -Path $IdleDir -Force | Out-Null
  if (Test-IdleWatcherAlive) {
    Write-Warn "Idle watcher already running (pid $((Get-Content (Join-Path $IdleDir 'watcher.pid') -Raw).Trim()))"
    return
  }
  "IDLE_HIBERNATE_DB=$(if ($hibernate) {1} else {0})" | Set-Content (Join-Path $IdleDir "watcher.conf")
  if (-not (Test-Path (Join-Path $IdleDir 'last_activity'))) {
    [DateTimeOffset]::UtcNow.ToUnixTimeSeconds() | Set-Content (Join-Path $IdleDir 'last_activity')
  }
  $exe = (Get-Process -Id $PID).Path
  $proc = Start-Process -FilePath $exe -WindowStyle Hidden -PassThru `
    -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',"`"$PSCommandPath`"",'idle','run')
  $proc.Id | Set-Content (Join-Path $IdleDir "watcher.pid")
  Write-Ok "Idle watcher started (pid $($proc.Id))"
  Write-Host "  Sleeps the stack after $(Get-IdleEnv 'JOIDY_IDLE_TIMEOUT' '15') min without activity"
  Write-Host "  (joidy sleep + frontend$(if ($hibernate) {', postgres'})). State: $IdleDir"
}

function Invoke-IdleDisable {
  $pidFile = Join-Path $IdleDir "watcher.pid"
  if (-not (Test-IdleWatcherAlive)) {
    Write-Warn "Idle watcher is not running"
    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
    return
  }
  $watcherPid = [int]((Get-Content $pidFile -Raw).Trim())
  Stop-Process -Id $watcherPid -Force -ErrorAction SilentlyContinue
  Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
  Write-Ok "Idle watcher stopped (the stack was left untouched)."
}

function Invoke-IdleStatus {
  $timeoutMin = Get-IdleEnv 'JOIDY_IDLE_TIMEOUT' '15'
  $pollS = Get-IdleEnv 'JOIDY_IDLE_POLL_SECONDS' '60'
  Write-Host ""
  if (Test-IdleWatcherAlive) {
    $watcherPid = (Get-Content (Join-Path $IdleDir 'watcher.pid') -Raw).Trim()
    Write-Ok "Idle watcher: RUNNING (pid $watcherPid, poll ${pollS}s)"
  } else {
    Write-Warn "Idle watcher: stopped - enable with 'joidy idle enable'"
  }
  Write-Host "  Timeout:       $timeoutMin min (JOIDY_IDLE_TIMEOUT)"
  $conf = Join-Path $IdleDir "watcher.conf"
  if ((Test-Path $conf) -and (Select-String -Path $conf -Pattern 'IDLE_HIBERNATE_DB=1' -Quiet)) {
    Write-Host "  Hibernate DB:  yes (--idle-hibernate-db)"
  }
  $lastFile = Join-Path $IdleDir "last_activity"
  if (Test-Path $lastFile) {
    $last = [int64](Get-Content $lastFile -Raw).Trim()
    $lastDt = [DateTimeOffset]::FromUnixTimeSeconds($last).LocalDateTime
    Write-Host "  Last activity: $($lastDt.ToString('yyyy-MM-dd HH:mm:ss'))"
    $sleptFile = Join-Path $IdleDir "slept"
    if (Test-Path $sleptFile) {
      $sleptDt = [DateTimeOffset]::FromUnixTimeSeconds([int64](Get-Content $sleptFile -Raw).Trim()).LocalDateTime
      Write-Host "  Stack state:   ASLEEP since $($sleptDt.ToString('yyyy-MM-dd HH:mm:ss'))"
      Write-Host "                 ('joidy wake' restores the recorded services)"
    } else {
      $remaining = [Math]::Max(0, ($timeoutMin * 60) - ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds() - $last))
      Write-Host "  Sleep in:      ${remaining}s if no new activity"
    }
  } else {
    Write-Host "  Last activity: (not recorded yet)"
  }
  Write-Host ""
}

function Invoke-Idle {
  switch ($Service) {
    'enable'  { Invoke-IdleEnable }
    'disable' { Invoke-IdleDisable }
    'status'  { Invoke-IdleStatus }
    'run'     { Invoke-IdleRun }
    default   {
      Write-Err "Unknown idle subcommand: $Service"
      Write-Host "  Usage: joidy idle enable [--idle-hibernate-db] | disable | status"
      exit 1
    }
  }
}

function Invoke-Restart {
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  Resolve-VaultPathGuard
  Write-Status "Restarting all Joidy services (recreating containers)..."
  Update-JoidyImages
  $profile = Get-ProfileArgs
  if ($profile.Count -gt 0) {
    Invoke-ComposeCommand @EnvFileArg @profile up -d --force-recreate
  } else {
    Invoke-ComposeCommand @EnvFileArg up -d --force-recreate
  }
  Write-Ok "All services restarted."
  Write-AccessUrl
}

function Invoke-Update {
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  Resolve-VaultPathGuard
  Write-Status "Updating Joidy..."
  Invoke-Pull
  $pullOk = $script:PullOk
  $profile = Get-ProfileArgs
  if ($profile.Count -gt 0) {
    Invoke-ComposeCommand @EnvFileArg @profile up -d --force-recreate
  } else {
    Invoke-ComposeCommand @EnvFileArg up -d --force-recreate
  }
  Write-Status "Waiting for services to stabilize..."
  Start-Sleep -Seconds 5
  Invoke-Status
  if ($pullOk) {
    Write-Ok "Update complete - containers recreated with the latest images."
  } else {
    Write-Warn "Update complete - containers recreated with local/cached images (registry unreachable)."
  }
  Write-AccessUrl
}

function Invoke-Status {
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  Write-Status "Joidy service status:"
  Write-Host ""
  Invoke-ComposeCommand @EnvFileArg ps
}

function Invoke-Pull {
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  Write-Status "Pulling latest Joidy images..."
  $profile = Get-ProfileArgs
  if ($profile.Count -gt 0) {
    Invoke-ComposeCommand @EnvFileArg @profile pull
  } else {
    Invoke-ComposeCommand @EnvFileArg pull
  }
  if ($LASTEXITCODE -eq 0) {
    Write-Ok "Pull complete."
    $script:PullOk = $true
  } else {
    Write-Warn "Could not pull latest images, using local/cached images."
    $script:PullOk = $false
  }
}

function Invoke-Logs {
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  if ($Service) {
    Invoke-ComposeCommand @EnvFileArg logs -f $Service
  } else {
    Invoke-ComposeCommand @EnvFileArg logs -f
  }
}

# Host directory for dumps: JOIDY_BACKUP_DIR -> <project>\data\backups
# (same default docker-compose.yml uses for the backup service bind mount).
function Get-BackupDir {
  $dir = Get-EnvValue "JOIDY_BACKUP_DIR" ""
  if (-not $dir) { $dir = Join-Path $ProjectDir "data\backups" }
  return $dir
}

function Test-PostgresReady {
  $pgUser = Get-EnvValue "POSTGRES_USER" "joidy"
  $pgDb   = Get-EnvValue "POSTGRES_DB" "joidy"
  Invoke-ComposeCommand @EnvFileArg exec -T postgres pg_isready -U $pgUser -d $pgDb 2>$null | Out-Null
  if ($LASTEXITCODE -ne 0) {
    Write-Err "The 'postgres' service is not running - start it first (joidy up)."
    exit 1
  }
}

function Invoke-Backup {
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  Test-PostgresReady
  $pgUser = Get-EnvValue "POSTGRES_USER" "joidy"
  $pgDb   = Get-EnvValue "POSTGRES_DB" "joidy"
  $dir    = Get-BackupDir
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  $name = "joidy-$(Get-Date -Format 'yyyyMMdd-HHmmss').dump"
  Write-Status "Dumping '$pgDb' -> $(Join-Path $dir $name)"
  # pg_dump writes inside the container, then `compose cp` pulls the file out -
  # piping binary data through PowerShell stdout is not reliable.
  Invoke-ComposeCommand @EnvFileArg exec -T postgres pg_dump -Fc -U $pgUser -d $pgDb -f "/tmp/$name"
  if ($LASTEXITCODE -ne 0) { Write-Err "pg_dump failed"; exit 1 }
  Invoke-ComposeCommand @EnvFileArg cp "postgres:/tmp/$name" (Join-Path $dir $name)
  if ($LASTEXITCODE -ne 0) { Write-Err "could not copy the dump out of the container"; exit 1 }
  Invoke-ComposeCommand @EnvFileArg exec -T postgres rm -f "/tmp/$name"
  Write-Ok "Backup written: $(Join-Path $dir $name)"
}

function Invoke-Restore {
  param([string]$File, [switch]$Force)
  if (-not $File) {
    Write-Err "Usage: joidy restore <file.dump> [-Force]"
    exit 1
  }
  if (-not (Test-Path $File)) {
    Write-Err "Backup file not found: $File"
    Write-Host "  Dumps live in: $(Get-BackupDir)" -ForegroundColor Yellow
    exit 1
  }
  $bytes = [System.IO.File]::ReadAllBytes((Resolve-Path $File).Path)
  if ($bytes.Length -lt 5 -or [System.Text.Encoding]::ASCII.GetString($bytes[0..4]) -ne "PGDMP") {
    Write-Err "'$File' is not a pg_dump custom-format archive (missing PGDMP header)"
    exit 1
  }
  if (-not (Test-ContainerEngineReady)) { exit 1 }
  Test-PostgresReady
  $pgUser = Get-EnvValue "POSTGRES_USER" "joidy"
  $pgDb   = Get-EnvValue "POSTGRES_DB" "joidy"
  $n = ((Invoke-ComposeCommand @EnvFileArg exec -T postgres psql -U $pgUser -d $pgDb -tAc `
        "SELECT count(*) FROM information_schema.tables WHERE table_schema='public'" 2>$null) -join "").Trim()
  if ($n -match '^\d+$' -and [int]$n -gt 0 -and -not $Force) {
    Write-Err "Database '$pgDb' is live ($n tables) - refusing to overwrite without -Force."
    Write-Host "  The restore runs pg_restore --clean, which drops existing objects first."
    Write-Host "  To proceed:  joidy restore `"$File`" -Force"
    exit 1
  }
  Write-Status "Restoring $File -> '$pgDb'"
  $tmp = "/tmp/joidy-restore.dump"
  Invoke-ComposeCommand @EnvFileArg cp (Resolve-Path $File).Path "postgres:$tmp"
  if ($LASTEXITCODE -ne 0) { Write-Err "could not copy the dump into the container"; exit 1 }
  Invoke-ComposeCommand @EnvFileArg exec -T postgres pg_restore -U $pgUser -d $pgDb --clean --if-exists --no-owner --no-privileges $tmp
  $rc = $LASTEXITCODE
  Invoke-ComposeCommand @EnvFileArg exec -T postgres rm -f $tmp
  if ($rc -ne 0) { Write-Err "pg_restore failed"; exit 1 }
  Write-Ok "Restore complete."
  Write-Warn "Restart the services so they pick up the restored state: joidy restart"
}

function Show-Help {
  Write-Host "joidy - Manage the Joidy Docker stack"
  Write-Host ""
  Write-Host "Usage:"
  Write-Host "  joidy up         Start all services (detached; checks for updated images)"
  Write-Host "  joidy update     Pull latest images and recreate all containers"
  Write-Host "  joidy down       Stop all services"
  Write-Host "  joidy sleep      Stop heavy services (ai-service, worker) - hibernation"
  Write-Host "  joidy wake       Restart heavy services from hibernation"
  Write-Host "  joidy restart    Recreate all containers (applies updated images)"
  Write-Host "  joidy status     Show service status"
  Write-Host "  joidy pull       Pull latest images (without recreating containers)"
  Write-Host "  joidy logs       Tail logs (all services)"
  Write-Host "  joidy logs api   Tail logs for a specific service"
  Write-Host "  joidy idle enable [--idle-hibernate-db]"
  Write-Host "                   Start the background idle watchdog (auto-sleep)"
  Write-Host "  joidy idle disable"
  Write-Host "                   Stop the watchdog (running services untouched)"
  Write-Host "  joidy idle status"
  Write-Host "                   Watcher state, last activity, time until sleep"
  Write-Host "  joidy backup     Write a compressed pg_dump to the backups dir"
  Write-Host "  joidy restore <file> [-Force]  Restore a dump into the database"
  Write-Host "                   (refuses to overwrite a live DB without -Force)"
  Write-Host "  joidy help       Show this help message"
  Write-Host ""
  Write-Host "Image updates: 'joidy up' and 'joidy restart' compare each image's local"
  Write-Host "digest with the registry digest. Newer images prompt before pulling in"
  Write-Host "an interactive terminal; non-interactive or offline runs warn and use"
  Write-Host "local images. 'joidy restart' recreates containers so pulled images apply."
  Write-Host "'joidy update' pulls and recreates every container in one step. Set"
  Write-Host "JOIDY_SKIP_UPDATE_CHECK=1 to skip the automatic digest check."
  Write-Host ""
  Write-Host "Idle watchdog: 'joidy idle enable' starts a background watcher that polls"
  Write-Host "established HTTP connections on the published ports, active PostgreSQL"
  Write-Host "sessions, and vault file changes. After JOIDY_IDLE_TIMEOUT minutes (.env,"
  Write-Host "default 15) with no activity it sleeps the stack via 'joidy sleep' plus"
  Write-Host "the frontend; postgres keeps running unless --idle-hibernate-db is given."
  Write-Host "'joidy wake' - or any new activity - restores the recorded services."
  Write-Host ""
  Write-Host "Scheduled backups: 'joidy up' starts the backup sidecar automatically -"
  Write-Host "pg_dump -Fc on BACKUP_SCHEDULE (cron, default `"0 3 * * *`"), dumps in"
  Write-Host "data\backups (or JOIDY_BACKUP_DIR). Set BACKUP_ENABLED=false to opt out."
  Write-Host ""
  Write-Host "On first run, .env is auto-created from .env.example with generated"
  Write-Host "POSTGRES_PASSWORD, SECRET_KEY, INTERNAL_SECRET, and GRAFANA_ADMIN_PASSWORD."
  Write-Host "For system installs (read-only project dir), .env is stored in"
  Write-Host "~/.config/joidy/.env. Edit it to add GEMINI_API_KEY, JOIDY_VAULT_PATH, etc."
  Write-Host ""
  Write-Host "The project directory is auto-detected from the script location."
}

switch ($Command) {
  "up"            { Invoke-Up }
  "update"        { Invoke-Update }
  "down"          { Invoke-Down }
  "sleep"         { Invoke-Sleep }
  "wake"          { Invoke-Wake }
  "restart"       { Invoke-Restart }
  "status"        { Invoke-Status }
  "pull"          { Invoke-Pull; if (-not $script:PullOk) { exit 1 } }
  "logs"          { Invoke-Logs }
  "idle"          { Invoke-Idle }
  "backup"        { Invoke-Backup }
  "restore"       { Invoke-Restore -File $Service -Force:$Force }
  "help"          { Show-Help }
  "--help"        { Show-Help }
  "-h"            { Show-Help }
  default         { Write-Err "Unknown command: $Command"; Write-Host ""; Show-Help; exit 1 }
}
