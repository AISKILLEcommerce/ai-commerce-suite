[CmdletBinding()]
param(
    [switch]$Configure,
    [switch]$Status,
    [switch]$NoLaunch,
    [string]$WorkingDirectory = 'C:\Users\USER\Documents\Codex'
)

$ErrorActionPreference = 'Stop'
$stateRoot = 'C:\Users\USER\Documents\Codex\Codex-TUI-API'
$apiHome = Join-Path $stateRoot '.codex'
$settingsPath = Join-Path $stateRoot 'settings.json'
$keyPath = Join-Path $stateRoot 'api-key.dpapi'
$cliCandidates = @(
    'C:\Users\USER\AppData\Local\Programs\OpenAI\Codex\bin\codex.exe',
    'C:\Users\USER\AppData\Local\OpenAI\Codex\bin\05cc0fd428644ef6\codex.exe'
)

function ConvertTo-TomlString([string]$Value) {
    # JSON basic strings are also valid TOML strings for these values.
    return ConvertTo-Json -InputObject $Value -Compress
}

function Write-ApiConfig($Settings) {
    $modelLiteral = ConvertTo-TomlString $Settings.Model
    $urlLiteral = ConvertTo-TomlString $Settings.BaseUrl
    $config = @"
# Independent native TUI configuration. Never copy the App auth.json here.
model_provider = "tui_api"
model = $modelLiteral
forced_login_method = "api"
cli_auth_credentials_store = "file"
approval_policy = "on-request"
sandbox_mode = "workspace-write"

[model_providers.tui_api]
name = "TUI Third-party API"
base_url = $urlLiteral
env_key = "CODEX_TUI_API_KEY"
wire_api = "responses"
requires_openai_auth = false

[windows]
sandbox = "unelevated"
"@
    [IO.File]::WriteAllText((Join-Path $apiHome 'config.toml'), $config, (New-Object Text.UTF8Encoding($false)))
}

function Set-ApiSettings {
    Write-Host 'Independent Codex TUI / third-party API setup' -ForegroundColor Cyan
    Write-Host 'The service must support the OpenAI Responses API (/responses).'
    Write-Host 'Use the exact Base URL from your provider, usually ending in /v1.'
    $url = (Read-Host 'API Base URL (no API key)').Trim().TrimEnd('/')
    $uri = $null
    if (-not [Uri]::TryCreate($url, [UriKind]::Absolute, [ref]$uri) -or
        $uri.Scheme -notin @('http', 'https') -or $uri.UserInfo -or $uri.Query -or $uri.Fragment) {
        throw 'Enter an absolute HTTP(S) Base URL without credentials, query, or fragment.'
    }
    $modelName = (Read-Host 'Exact API model name').Trim()
    if (-not $modelName -or $modelName -match '[\x00-\x1f]') { throw 'A valid model name is required.' }
    $secureKey = Read-Host 'API Key (hidden; stored encrypted for this Windows user)' -AsSecureString
    try {
        if ($secureKey.Length -eq 0) { throw 'API Key cannot be empty.' }
        $encryptedKey = ConvertFrom-SecureString -SecureString $secureKey
        $settings = [pscustomobject]@{ BaseUrl = $url; Model = $modelName }
        [IO.File]::WriteAllText($keyPath, $encryptedKey)
        [IO.File]::WriteAllText($settingsPath, ($settings | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
        Write-ApiConfig $settings
    } finally {
        if ($secureKey) { $secureKey.Dispose() }
    }
    Write-Host 'Saved. The App login and global environment were not changed.' -ForegroundColor Green
}

$exitStatus = 0
$savedEnv = @{}
try {
    if ($Status) {
        $ready = $false
        if (Test-Path -LiteralPath $settingsPath) {
            $settings = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
            $hasKey = (Test-Path -LiteralPath $keyPath) -or ($settings.KeyFile -and (Test-Path -LiteralPath $settings.KeyFile))
            $ready = $hasKey -and (Test-Path -LiteralPath (Join-Path $apiHome 'config.toml'))
        }
        Write-Host "API state: $stateRoot"
        Write-Host "API CODEX_HOME: $apiHome"
        Write-Host 'App CODEX_HOME: C:\Users\USER\.codex (unchanged)'
        Write-Host "API setup complete: $ready"
        if ($ready) {
            $settings = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
            Write-Host "Base URL: $($settings.BaseUrl)"
            Write-Host "Model: $($settings.Model)"
        }
        return
    }
    New-Item -ItemType Directory -Path $apiHome -Force | Out-Null
    $settings = $null
    if (Test-Path -LiteralPath $settingsPath) { $settings = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json }
    $hasKey = (Test-Path -LiteralPath $keyPath) -or ($settings -and $settings.KeyFile -and (Test-Path -LiteralPath $settings.KeyFile))
    if ($Configure -or -not $settings -or -not $hasKey) {
        Set-ApiSettings
    }
    $settings = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
    Write-ApiConfig $settings
    if ($Configure -or $NoLaunch) { return }
    if (-not (Test-Path -LiteralPath $WorkingDirectory -PathType Container)) { throw 'Working directory does not exist.' }
    $cli = $cliCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (-not $cli) { throw 'Codex CLI executable was not found.' }

    # Scope all overrides to this launcher process, then restore on exit.
    # Strip inherited App IPC/session variables and generic API credentials.
    $names = @('CODEX_HOME', 'CODEX_TUI_API_KEY', 'OPENAI_API_KEY', 'OPENAI_BASE_URL')
    $names += @(Get-ChildItem Env: | Where-Object { $_.Name -match '^(CODEX_|_CODEX_|BROWSER_USE_|SKY_)' } | ForEach-Object { $_.Name })
    foreach ($name in ($names | Select-Object -Unique)) {
        $savedEnv[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    $env:CODEX_HOME = $apiHome
    if ($settings.KeyFile) {
        # The user supplied this existing credential file. Do not copy its key.
        $sourceText = Get-Content -LiteralPath $settings.KeyFile -Raw
        $match = [regex]::Match($sourceText, '(?m)^\s*(sk-[A-Za-z0-9_\-]+)\s*$')
        if (-not $match.Success) { throw 'The specified key file no longer contains an unambiguous API key.' }
        $env:CODEX_TUI_API_KEY = $match.Groups[1].Value
        $sourceText = $null
        $match = $null
    } else {
        $secret = ConvertTo-SecureString (Get-Content -LiteralPath $keyPath -Raw)
        $pointer = [IntPtr]::Zero
        try {
            $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
            $env:CODEX_TUI_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
        } finally {
            if ($pointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
            $secret.Dispose()
        }
    }
    $Host.UI.RawUI.WindowTitle = 'Codex TUI - Independent API'
    Write-Host "Provider: $($settings.BaseUrl) | Model: $($settings.Model)" -ForegroundColor Cyan
    Write-Host "Independent home: $apiHome"
    # The native TUI runs in its own process, avoiding the App's shared daemon.
    & $cli --no-daemon -C $WorkingDirectory -c 'model_provider="tui_api"' -c 'forced_login_method="api"' -c 'cli_auth_credentials_store="file"'
    $exitStatus = $LASTEXITCODE
} catch {
    Write-Host "TUI API launcher: $($_.Exception.Message)" -ForegroundColor Red
    $exitStatus = 1
} finally {
    foreach ($name in $savedEnv.Keys) {
        [Environment]::SetEnvironmentVariable($name, $savedEnv[$name], 'Process')
    }
}
exit $exitStatus
