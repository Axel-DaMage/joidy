<#
.SYNOPSIS
    Joidy Quick Start Script for Windows
.DESCRIPTION
    Sets up environment and starts all Joidy services with Docker.
    Equivalent to 'make start' but for Windows systems.
.EXAMPLE
    .\start.ps1
#>

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# Colors for output
$Green = "`e[0;32m"
$Yellow = "`e[0;33m"
$Blue = "`e[0;34m"
$Red = "`e[0;31m"
$Reset = "`e[0m"

function Write-Step($Message) {
    Write-Host "${Blue}Step ${script:step}:${Reset} $Message" -ForegroundColor Cyan
}

function Write-Success($Message) {
    Write-Host "${Green}$([char]0x2713)${Reset} $Message" -ForegroundColor Green
}

function Write-Ok($Message) {
    Write-Success $Message
}

function Write-Warn($Message) {
    Write-Host "${Yellow}$([char]0x26A0)${Reset} $Message" -ForegroundColor Yellow
}

function Write-Error($Message) {
    Write-Host "${Red}$([char]0x2717)${Reset} $Message" -ForegroundColor Red
}

function Test-Command($Command) {
    $null = Get-Command $Command -ErrorAction SilentlyContinue
    return $?
}

$script:step = 0
$script:projectName = "joidy"

Write-Host ""
Write-Host "${Blue}=== Joidy Quick Start (Windows) ===${Reset}" -ForegroundColor Cyan
Write-Host ""

# Step 0: Check Container Engine (Docker or Podman)
$script:step++
Write-Step "Checking Container Engine..."

$script:containerEngine = "docker"
$script:containerComposeCmd = "docker compose"

if (Test-Command "docker") {
    $dockerVersion = docker --version 2>&1
    Write-Success "Docker: $dockerVersion"

    # Check Docker Compose
    $dockerComposeAvailable = $false
    if (Test-Command "docker-compose") {
        $script:containerComposeCmd = "docker-compose"
        $dockerComposeAvailable = $true
        Write-Success "Docker Compose (standalone): available"
    } elseif ((docker compose version 2>&1) -match "Docker Compose") {
        $script:containerComposeCmd = "docker compose"
        $dockerComposeAvailable = $true
        Write-Success "Docker Compose (plugin): available"
    }

    if (-not $dockerComposeAvailable) {
        Write-Error "Docker Compose is not available"
        Write-Host "Please ensure Docker Desktop includes Docker Compose."
        exit 1
    }

    # Verify Docker daemon is running
    $null = docker info 2>&1
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "Docker is installed, but Docker Desktop / daemon is not running."
        Write-Host "Please start Docker Desktop and ensure the engine is running." -ForegroundColor Yellow
        exit 1
    }
} elseif (Test-Command "podman") {
    $script:containerEngine = "podman"
    $podmanVersion = podman --version 2>&1
    Write-Success "Podman: $podmanVersion"

    # Check Podman Compose
    $podmanComposeAvailable = $false
    if (Test-Command "podman-compose") {
        $script:containerComposeCmd = "podman-compose"
        $podmanComposeAvailable = $true
        Write-Success "Podman Compose (standalone): available"
    } elseif ((podman compose version 2>&1) -match "podman-compose" -or $LASTEXITCODE -eq 0) {
        $script:containerComposeCmd = "podman compose"
        $podmanComposeAvailable = $true
        Write-Success "Podman Compose (via podman compose): available"
    }

    if (-not $podmanComposeAvailable) {
        Write-Warn "Podman is installed, but Podman Compose was not found"
        Write-Host ""
        Write-Host "${Yellow}Please install podman-compose:${Reset}"
        Write-Host "  pip install podman-compose"
        Write-Host ""
        exit 1
    }
} else {
    Write-Error "Neither Docker nor Podman is installed or in PATH"
    Write-Host ""
    Write-Host "${Yellow}Please install Docker Desktop or Podman:${Reset}"
    Write-Host "  Docker:  https://docs.docker.com/desktop/install/windows-install/"
    Write-Host "  Podman:  https://podman.io/docs/installation"
    Write-Host ""
    Write-Host "After installation, restart your terminal and run this script again."
    exit 1
}

# Step 1: Setup directories and .env
$script:step++
Write-Step "Setting up environment..."

# Create data directories
$dirs = @("data\db", "data\uploads", "data\vault")
foreach ($dir in $dirs) {
    if (-not (Test-Path $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}
Write-Success "Created data directories"

# Check/create .env
if (-not (Test-Path ".env")) {
    if (Test-Path ".env.example") {
        Copy-Item ".env.example" ".env"
        Write-Success "Created .env from .env.example"
    } else {
        Write-Error ".env.example not found"
        exit 1
    }
} else {
    Write-Success ".env already exists"
}

# Step 2: Check and update configuration
$script:step++
Write-Step "Checking configuration..."

# Load .env
$envVars = @{}
Get-Content ".env" | ForEach-Object {
    if ($_ -match '^([^=]+)=(.*)$') {
        $envVars[$matches[1]] = $matches[2]
    }
}

# Check GEMINI_API_KEY
$geminiKey = $envVars["GEMINI_API_KEY"]
if ([string]::IsNullOrEmpty($geminiKey) -or $geminiKey -eq "your_gemini_api_key_here") {
    Write-Warn "GEMINI_API_KEY not set in .env"
    Write-Host "  Get your free API key at: https://aistudio.google.com/"
    Write-Host "  Then edit .env and add your key."
    Write-Host ""

    $continue = Read-Host "Continue without AI features? (y/N)"
    if ($continue -ne "y" -and $continue -ne "Y") {
        Write-Host "Aborted. Edit .env with your GEMINI_API_KEY and try again." -ForegroundColor Yellow
        exit 1
    }
} else {
    Write-Success "GEMINI_API_KEY configured"
}

# Check JOIDY_VAULT_PATH (OBSIDIAN_VAULT_PATH is the deprecated pre-#2492 name)
$vaultPath = $envVars["JOIDY_VAULT_PATH"]
if ([string]::IsNullOrEmpty($vaultPath)) { $vaultPath = $envVars["OBSIDIAN_VAULT_PATH"] }
if ([string]::IsNullOrEmpty($vaultPath) -or $vaultPath -eq "/path/to/your/obsidian/vault" -or $vaultPath -eq "~/Documentos/notas/mi-vault") {
    Write-Warn "JOIDY_VAULT_PATH not set"
    Write-Host "  Enter the path to your vault (e.g., ~/Documents/notes/my-vault or C:\Users\You\Documents\MyVault):"
    $newVaultPath = Read-Host "  Vault path (press Enter to skip)"
    if (-not [string]::IsNullOrEmpty($newVaultPath)) {
        $newVaultPath = $newVaultPath -replace '\\', '/'
        $envLines = [System.Collections.Generic.List[string]]((Get-Content ".env"))
        if ($envLines -match '^JOIDY_VAULT_PATH=') {
            $envLines = $envLines -replace '^JOIDY_VAULT_PATH=.*', "JOIDY_VAULT_PATH=$newVaultPath"
        } elseif ($envLines -match '^OBSIDIAN_VAULT_PATH=') {
            $envLines = $envLines -replace '^OBSIDIAN_VAULT_PATH=.*', "JOIDY_VAULT_PATH=$newVaultPath"
        } else {
            $envLines += "JOIDY_VAULT_PATH=$newVaultPath"
        }
        $envLines | Set-Content ".env"
        Write-Success "Updated JOIDY_VAULT_PATH in .env"
        $vaultPath = $newVaultPath
    }
} else {
    Write-Success "JOIDY_VAULT_PATH: $vaultPath"
    # Expand ~ for the existence check
    $checkPath = $vaultPath
    if ($checkPath -eq '~') { $checkPath = $HOME }
    elseif ($checkPath -match '^~/(.*)') { $checkPath = Join-Path $HOME $Matches[1] }
    if (Test-Path $checkPath) {
        Write-Success "Vault directory exists"
    } else {
        Write-Warn "Vault directory does not exist yet"
    }
}

# Check/Generate SECRET_KEY
$secretKey = $envVars["SECRET_KEY"]
if ([string]::IsNullOrEmpty($secretKey) -or $secretKey -eq "change_this_to_a_random_secret_key" -or $secretKey -match '^0+$') {
    # Generate a random secret
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $newSecret = -join ($bytes | ForEach-Object { $_.ToString("x2") })
    (Get-Content ".env") -replace 'SECRET_KEY=.*', "SECRET_KEY=$newSecret" | Set-Content ".env"
    Write-Success "Generated new SECRET_KEY"
}

# Check/Generate INTERNAL_SECRET — shared secret for API -> ai-service auth
# (#1277). Older .env files may lack the line entirely, so append it when the
# -replace finds nothing to substitute.
$internalSecret = $envVars["INTERNAL_SECRET"]
if ([string]::IsNullOrEmpty($internalSecret) -or $internalSecret -match '^0+$') {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $newInternalSecret = -join ($bytes | ForEach-Object { $_.ToString("x2") })
    if ((Get-Content ".env" -Raw) -match '(?m)^#?INTERNAL_SECRET=') {
        (Get-Content ".env") -replace '^#?INTERNAL_SECRET=.*', "INTERNAL_SECRET=$newInternalSecret" | Set-Content ".env"
    } else {
        Add-Content ".env" "`nINTERNAL_SECRET=$newInternalSecret"
    }
    Write-Success "Generated new INTERNAL_SECRET"
}

# Check/Generate POSTGRES_PASSWORD
$postgresPassword = $envVars["POSTGRES_PASSWORD"]
if ([string]::IsNullOrEmpty($postgresPassword) -or $postgresPassword -match '^0+$') {
    # Generate a random password
    $bytes = New-Object byte[] 24
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $newPassword = -join ($bytes | ForEach-Object { $_.ToString("x2") })
    (Get-Content ".env") -replace 'POSTGRES_PASSWORD=.*', "POSTGRES_PASSWORD=$newPassword" | Set-Content ".env"
    Write-Success "Generated new POSTGRES_PASSWORD"
}

# Check/Generate GRAFANA_ADMIN_PASSWORD
$grafanaPassword = $envVars["GRAFANA_ADMIN_PASSWORD"]
if ([string]::IsNullOrEmpty($grafanaPassword) -or $grafanaPassword -match '^0+$') {
    $bytes = New-Object byte[] 24
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $newGrafanaPassword = -join ($bytes | ForEach-Object { $_.ToString("x2") })
    (Get-Content ".env") -replace 'GRAFANA_ADMIN_PASSWORD=.*', "GRAFANA_ADMIN_PASSWORD=$newGrafanaPassword" | Set-Content ".env"
    Write-Success "Generated new GRAFANA_ADMIN_PASSWORD"
}

# Check/Generate INTERNAL_API_TOKEN — dedicated service credential for
# worker → API auth, never AUTH_PASSWORD (#1275)
$internalApiToken = $envVars["INTERNAL_API_TOKEN"]
if ([string]::IsNullOrEmpty($internalApiToken)) {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $newToken = -join ($bytes | ForEach-Object { $_.ToString("x2") })
    if ((Get-Content ".env") -match '^INTERNAL_API_TOKEN=') {
        (Get-Content ".env") -replace 'INTERNAL_API_TOKEN=.*', "INTERNAL_API_TOKEN=$newToken" | Set-Content ".env"
    } else {
        Add-Content ".env" "`nINTERNAL_API_TOKEN=$newToken"
    }
    Write-Success "Generated new INTERNAL_API_TOKEN"
}

# Step 3: Start services
$script:step++
Write-Step "Starting services..."

# Expand ~ in JOIDY_VAULT_PATH - Docker bind mounts do not expand `~`.
# Export the expanded value so compose receives an absolute host path.
# OBSIDIAN_VAULT_PATH is the deprecated pre-#2492 fallback name; both env
# names are exported so compose overrides referencing either keep working.
if ($env:JOIDY_VAULT_PATH -or $env:OBSIDIAN_VAULT_PATH) {
    $vaultRaw = $env:JOIDY_VAULT_PATH
    if (-not $vaultRaw) { $vaultRaw = $env:OBSIDIAN_VAULT_PATH }
    if ($vaultRaw -eq '~') {
        $vaultExpanded = $HOME
    } elseif ($vaultRaw -match '^~/(.*)') {
        $vaultExpanded = Join-Path $HOME $Matches[1]
    } else {
        $vaultExpanded = $vaultRaw
    }
    $env:JOIDY_VAULT_PATH = $vaultExpanded -replace '\\', '/'
    $env:OBSIDIAN_VAULT_PATH = $env:JOIDY_VAULT_PATH
    if ($env:JOIDY_VAULT_PATH -ne $vaultRaw) {
        Write-Ok "Expanded JOIDY_VAULT_PATH: $vaultRaw -> $env:JOIDY_VAULT_PATH"
    }
} else {
    # Read from .env if not already in the environment
    $envContent = Get-Content ".env" -Raw
    $vaultMatch = [regex]::Match($envContent, '(?m)^JOIDY_VAULT_PATH=(.+)$')
    if (-not $vaultMatch.Success) { $vaultMatch = [regex]::Match($envContent, '(?m)^OBSIDIAN_VAULT_PATH=(.+)$') }
    if ($vaultMatch.Success) {
        $vaultRaw = $vaultMatch.Groups[1].Value.Trim()
        if ($vaultRaw -eq '~') {
            $env:JOIDY_VAULT_PATH = $HOME
        } elseif ($vaultRaw -match '^~/(.*)') {
            $env:JOIDY_VAULT_PATH = Join-Path $HOME $Matches[1]
        } else {
            $env:JOIDY_VAULT_PATH = $vaultRaw
        }
        $env:JOIDY_VAULT_PATH = $env:JOIDY_VAULT_PATH -replace '\\', '/'
        $env:OBSIDIAN_VAULT_PATH = $env:JOIDY_VAULT_PATH
        if ($env:JOIDY_VAULT_PATH -ne $vaultRaw) {
            Write-Ok "Expanded JOIDY_VAULT_PATH: $vaultRaw -> $env:JOIDY_VAULT_PATH"
        }
    }
}

# Vault bind-mount guard (#2260): Docker auto-creates missing host paths as
# directories on the host — a typo'd JOIDY_VAULT_PATH would fabricate e.g.
# ~\Documentos\... instead of using the real vault. The .env.example placeholder
# and the legacy "/path/to/your/obsidian/vault" fall back to the internal
# vault; any other missing path aborts.
if ($env:JOIDY_VAULT_PATH) {
    $vaultCheck = $env:JOIDY_VAULT_PATH -replace '\\', '/'
    $vaultRawNorm = $vaultRaw -replace '\\', '/'
    $isVaultPlaceholder = ($vaultRawNorm -eq '~/Documentos/notas/mi-vault' -or $vaultRawNorm -eq '/path/to/your/obsidian/vault')
    $vaultItem = Get-Item $vaultCheck -ErrorAction SilentlyContinue
    $vaultIsDir = ($null -ne $vaultItem) -and $vaultItem.PSIsContainer
    # A placeholder pointing at an existing-but-empty dir is almost certainly a
    # tree Docker already fabricated — fall back instead of mounting it.
    $vaultIsEmpty = $false
    if ($vaultIsDir -and $isVaultPlaceholder) {
        $vaultIsEmpty = -not (Get-ChildItem -Force -LiteralPath $vaultCheck -ErrorAction SilentlyContinue | Select-Object -First 1)
    }
    if (-not $vaultIsDir -or $vaultIsEmpty) {
        if ($isVaultPlaceholder) {
            if ($vaultIsEmpty) {
                Write-Warn "JOIDY_VAULT_PATH is a placeholder pointing at an empty directory ($vaultCheck), likely auto-created by Docker — using the internal vault (data\vault)."
            } else {
                Write-Warn "JOIDY_VAULT_PATH is still a placeholder — using the internal vault (data\vault)."
            }
            Write-Host "  Set your real vault path in .env to enable vault sync."
            $env:JOIDY_VAULT_PATH = (Join-Path (Get-Location).Path "data\vault") -replace '\\', '/'
            $env:OBSIDIAN_VAULT_PATH = $env:JOIDY_VAULT_PATH
        } else {
            Write-Error "JOIDY_VAULT_PATH does not exist: $vaultCheck"
            Write-Host "  Docker would auto-create it as an empty directory on the host."
            Write-Host "  Create the directory first, fix the path in .env, or remove"
            Write-Host "  JOIDY_VAULT_PATH to use Joidy's internal vault (data\vault)."
            exit 1
        }
    }
}

# Check if compose files exist
if (-not (Test-Path "docker-compose.yml")) {
    Write-Error "docker-compose.yml not found"
    exit 1
}

$devCompose = "docker-compose.dev.yml"
$devComposeActive = Test-Path $devCompose

if ($script:containerComposeCmd -eq "docker compose") {
    if ($devComposeActive) {
        docker compose -p $script:projectName -f docker-compose.yml -f $devCompose up --build -d
    } else {
        Write-Warn "$devCompose not found, using default compose file"
        docker compose -p $script:projectName up --build -d
    }
} elseif ($script:containerComposeCmd -eq "docker-compose") {
    if ($devComposeActive) {
        docker-compose -p $script:projectName -f docker-compose.yml -f $devCompose up --build -d
    } else {
        Write-Warn "$devCompose not found, using default compose file"
        docker-compose -p $script:projectName up --build -d
    }
} elseif ($script:containerComposeCmd -eq "podman compose") {
    if ($devComposeActive) {
        podman compose -p $script:projectName -f docker-compose.yml -f $devCompose up --build -d
    } else {
        Write-Warn "$devCompose not found, using default compose file"
        podman compose -p $script:projectName up --build -d
    }
} elseif ($script:containerComposeCmd -eq "podman-compose") {
    if ($devComposeActive) {
        podman-compose -p $script:projectName -f docker-compose.yml -f $devCompose up --build -d
    } else {
        Write-Warn "$devCompose not found, using default compose file"
        podman-compose -p $script:projectName up --build -d
    }
}

if ($LASTEXITCODE -ne 0) {
    Write-Error "Failed to start services"
    exit 1
}

# Final output
Write-Host ""
Write-Host "${Green}===========================================${Reset}" -ForegroundColor Green
Write-Host "${Green}  Joidy is running!${Reset}" -ForegroundColor Green
Write-Host "${Green}===========================================${Reset}" -ForegroundColor Green
Write-Host ""
Write-Host "  ${Green}Web App:${Reset}   http://localhost:3000"
Write-Host "  ${Green}API Docs:${Reset}  http://localhost:8000/docs"
Write-Host ""
Write-Host "To view logs:  $($script:containerComposeCmd) logs -f"
Write-Host "To stop:       $($script:containerComposeCmd) down"
Write-Host ""