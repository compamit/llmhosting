#Requires -Version 5.1
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet('start', 'stop', 'test')]
    [string]$Action,
    [string]$Python = (Join-Path $env:USERPROFILE 'Documents/ProjectVenvs/projectllmhosting_venv/Scripts/python.exe'),
    [ValidateRange(1, 65535)][int]$ApiPort = 8000,
    [ValidateRange(1, 65535)][int]$UiPort = 5173,
    [switch]$InstallDependencies,
    [switch]$TestNeo4j
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Backend = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'
$Runtime = Join-Path $Root '.local-run'
$StateFile = Join-Path $Runtime 'services.json'
$EnvFile = Join-Path $Root '.env'
$ComposeFile = Join-Path $Root 'docker-compose.yml'
$DemoOrigin = "http://127.0.0.1:$UiPort"
$LocalhostOrigin = "http://localhost:$UiPort"
$RunProcesses = [System.Collections.Generic.List[object]]::new()

function Get-LocalOrigins {
    param([int]$Port)
    return ('["http://127.0.0.1:{0}","http://localhost:{0}"]' -f $Port)
}

function Invoke-Native {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$(Split-Path $Executable -Leaf) exited with code $LASTEXITCODE."
    }
}

function Get-ComposeArgs {
    param([string]$SettingsFile, [string]$ProjectName)
    $options = @('compose', '--project-directory', $Root, '-f', $ComposeFile, '--env-file', $SettingsFile)
    if ($ProjectName) { $options += @('--project-name', $ProjectName) }
    return $options
}

function With-ProcessEnvironment {
    param([hashtable]$Values, [scriptblock]$Run)
    $original = @{}
    try {
        foreach ($name in $Values.Keys) {
            $original[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
            [Environment]::SetEnvironmentVariable($name, [string]$Values[$name], 'Process')
        }
        & $Run
    } finally {
        foreach ($name in $original.Keys) {
            [Environment]::SetEnvironmentVariable($name, $original[$name], 'Process')
        }
    }
}

function Write-EnvFile {
    param([string]$Path, [string[]]$Lines)
    $file = [IO.File]::Open($Path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
    try {
        $newline = [Environment]::NewLine
        $bytes = [Text.UTF8Encoding]::new($false).GetBytes(($Lines -join $newline) + $newline)
        $file.Write($bytes, 0, $bytes.Length)
    } finally { $file.Dispose() }
}

function New-RandomHex {
    param([int]$Length)
    $buffer = New-Object byte[] $Length
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($buffer) } finally { $generator.Dispose() }
    return ([BitConverter]::ToString($buffer) -replace '-', '').ToLowerInvariant()
}

function Get-FreePort {
    param([int]$Port = 0)
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $Port)
    try {
        $listener.Start()
        return $listener.LocalEndpoint.Port
    } catch {
        throw "Local port $Port is unavailable. Choose another port or stop the other service."
    } finally { $listener.Stop() }
}

function Ensure-Tools {
    $null = Get-Command docker.exe, node.exe, npm.cmd -ErrorAction Stop
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        throw "Project virtual environment not found. Use -Python to supply its Scripts/python.exe path."
    }
    & docker.exe info --format '{{.ServerVersion}}' 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Start Docker Desktop and verify that docker info works.' }
    Push-Location $Backend
    try {
        $check = 'import uvicorn, app.main, reportlab, neo4j, yaml, rapidocr, onnxruntime'
        if ($Action -eq 'test') { $check += ', pytest, pytest_asyncio' }
        $install = $InstallDependencies
        if (-not $install) {
            & $Python -B -c $check 2>$null | Out-Null
            $install = $LASTEXITCODE -ne 0
        }
        if ($install) {
            $package = if ($Action -eq 'test') { '.[test]' } else { '.' }
            Invoke-Native $Python @('-m', 'pip', 'install', '-e', $package)
        }
    } finally { Pop-Location }
    Push-Location $Frontend
    try {
        if ($InstallDependencies -or -not (Test-Path 'node_modules/vite/bin/vite.js') -or
            ($Action -eq 'test' -and -not (Test-Path 'node_modules/@playwright/test/package.json'))) {
            Invoke-Native 'npm.cmd' @('ci')
        }
    } finally { Pop-Location }
}

function Get-RecordedProcess {
    param($Entry)
    $process = Get-Process -Id ([int]$Entry.id) -ErrorAction SilentlyContinue
    if ($process -and $process.StartTime.ToUniversalTime().Ticks.ToString() -eq [string]$Entry.started) {
        return $process
    }
}

function Stop-RecordedProcesses {
    param([object[]]$Entries)
    for ($i = $Entries.Count - 1; $i -ge 0; $i--) {
        $entry = $Entries[$i]
        if (Get-RecordedProcess $entry) {
            # The Windows venv launcher can have a Python child. Stop the recorded tree.
            & taskkill.exe /PID ([string]$entry.id) /T /F 2>$null | Out-Null
            if ($LASTEXITCODE -ne 0 -and (Get-RecordedProcess $entry)) {
                throw "Could not stop $($entry.name) (PID $($entry.id))."
            }
        }
    }
}

function Start-ServiceProcess {
    param([string]$Name, [string]$Executable, [string]$Arguments, [string]$Directory,
          [string]$Logs, [switch]$Persist)
    $launch = @{
        FilePath = $Executable; ArgumentList = $Arguments; WorkingDirectory = $Directory
        RedirectStandardOutput = (Join-Path $Logs "$Name.out.log")
        RedirectStandardError = (Join-Path $Logs "$Name.err.log")
        WindowStyle = 'Hidden'; PassThru = $true
    }
    $process = Start-Process @launch
    $entry = @{ name = $Name; id = $process.Id; started = $process.StartTime.ToUniversalTime().Ticks.ToString() }
    $RunProcesses.Add($entry)
    if ($Persist) {
        ConvertTo-Json -InputObject ($RunProcesses.ToArray()) | Set-Content -LiteralPath $StateFile -Encoding UTF8
    }
    return $entry
}

function Wait-Http {
    param([string]$Url, $Entry, [string]$Logs)
    $deadline = [DateTime]::UtcNow.AddSeconds(45)
    do {
        if (-not (Get-RecordedProcess $Entry)) {
            throw "$($Entry.name) exited. See the logs in $Logs."
        }
        try {
            $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -eq 200) { return }
        } catch { Start-Sleep -Milliseconds 400 }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "$($Entry.name) did not become ready at $Url. See the logs in $Logs."
}

function Initialize-Schema {
    param([string[]]$Compose)
    $query = "SELECT CASE WHEN to_regclass('public.auth_sessions') IS NULL THEN 'missing' WHEN to_regclass('public.job_events') IS NOT NULL THEN 'current' ELSE 'initial' END;"
    $database = @(& docker.exe @Compose 'exec' '-T' 'postgres' 'printenv' 'POSTGRES_USER' 'POSTGRES_DB')
    if ($LASTEXITCODE -ne 0 -or $database.Count -ne 2) { throw 'Could not read the local database name and role.' }
    $psql = @('exec', '-T', 'postgres', 'psql', '-X', '-Atq', '-v', 'ON_ERROR_STOP=1',
        '-U', $database[0], '-d', $database[1])
    $status = $query | & docker.exe @Compose @psql
    if ($LASTEXITCODE -ne 0) { throw 'Could not check the PostgreSQL schema.' }
    if ($status -eq 'initial') {
        Get-Content -Raw -LiteralPath (Join-Path $Backend 'migrations/002_evidence_jobs.sql') |
            & docker.exe @Compose @psql
        if ($LASTEXITCODE -ne 0) { throw 'The additive evidence migration failed.' }
    } elseif ($status -ne 'current') {
        throw 'PostgreSQL is missing the initial schema. Inspect docker compose logs postgres.'
    }
    $graphStatus = "SELECT to_regclass('public.kg_snapshots') IS NOT NULL AND EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'evidence_artifacts' AND column_name = 'tabular_profile');" | & docker.exe @Compose @psql
    if ($LASTEXITCODE -ne 0) { throw 'Could not check the graph schema.' }
    if ($graphStatus -ne 't') {
        Get-Content -Raw -LiteralPath (Join-Path $Backend 'migrations/003_okf_and_graph.sql') |
            & docker.exe @Compose @psql
        if ($LASTEXITCODE -ne 0) { throw 'The OKF and graph migration failed.' }
    }
    $knowledgeStatus = "SELECT to_regclass('public.okf_snapshots') IS NOT NULL;" | & docker.exe @Compose @psql
    if ($LASTEXITCODE -ne 0) { throw 'Could not check the knowledge pipeline schema.' }
    if ($knowledgeStatus -ne 't') {
        Get-Content -Raw -LiteralPath (Join-Path $Backend 'migrations/004_knowledge_pipeline.sql') |
            & docker.exe @Compose @psql
        if ($LASTEXITCODE -ne 0) { throw 'The knowledge pipeline migration failed.' }
    }
    $catalogStatus = "SELECT to_regclass('public.model_catalog') IS NOT NULL;" | & docker.exe @Compose @psql
    if ($LASTEXITCODE -ne 0) { throw 'Could not check the model catalog schema.' }
    if ($catalogStatus -ne 't') {
        Get-Content -Raw -LiteralPath (Join-Path $Backend 'migrations/005_model_catalog.sql') |
            & docker.exe @Compose @psql
        if ($LASTEXITCODE -ne 0) { throw 'The model catalog migration failed.' }
    }
    $deletionStatus = "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'workspaces' AND column_name = 'deletion_pending');" | & docker.exe @Compose @psql
    if ($LASTEXITCODE -ne 0) { throw 'Could not check the workspace deletion schema.' }
    if ($deletionStatus -ne 't') {
        Get-Content -Raw -LiteralPath (Join-Path $Backend 'migrations/006_workspace_deletion.sql') |
            & docker.exe @Compose @psql
        if ($LASTEXITCODE -ne 0) { throw 'The workspace deletion migration failed.' }
    }
    $sizingStatus = "SELECT to_regclass('public.accelerator_catalog') IS NOT NULL;" | & docker.exe @Compose @psql
    if ($LASTEXITCODE -ne 0) { throw 'Could not check the sizing catalog schema.' }
    if ($sizingStatus -ne 't') {
        Get-Content -Raw -LiteralPath (Join-Path $Backend 'migrations/007_sizing_catalog.sql') |
            & docker.exe @Compose @psql
        if ($LASTEXITCODE -ne 0) { throw 'The sizing catalog migration failed.' }
    }
    $rightsizingStatus = "SELECT to_regclass('public.accelerator_sku_catalog') IS NOT NULL;" | & docker.exe @Compose @psql
    if ($LASTEXITCODE -ne 0) { throw 'Could not check the right-sizing catalog schema.' }
    if ($rightsizingStatus -ne 't') {
        Get-Content -Raw -LiteralPath (Join-Path $Backend 'migrations/008_rightsizing_catalog.sql') |
            & docker.exe @Compose @psql
        if ($LASTEXITCODE -ne 0) { throw 'The right-sizing catalog migration failed.' }
    }
}

function Start-Backend {
    param([int]$Port, [string]$Logs, [switch]$Persist)
    $api = Start-ServiceProcess 'api' $Python "-m uvicorn app.main:create_app --factory --host 127.0.0.1 --port $Port" $Backend $Logs -Persist:$Persist
    Wait-Http "http://127.0.0.1:$Port/readyz" $api $Logs
    $worker = Start-ServiceProcess 'worker' $Python '-m app.evidence.worker' $Backend $Logs -Persist:$Persist
    if (-not (Get-RecordedProcess $worker)) { throw "The evidence worker exited. See the logs in $Logs." }
}

function Start-LiveStack {
    if (Test-Path -LiteralPath $StateFile) {
        [object[]]$entries = (Get-Content -Raw -LiteralPath $StateFile | ConvertFrom-Json)
        foreach ($entry in $entries) {
            if (Get-RecordedProcess $entry) { throw 'Local services are already recorded. Run local.ps1 stop before restarting.' }
        }
        Remove-Item -LiteralPath $StateFile
    }
    if ($ApiPort -eq $UiPort) { throw 'The API and UI ports must differ.' }
    $null = Get-FreePort $ApiPort
    $null = Get-FreePort $UiPort
    Ensure-Tools
    if (-not (Test-Path -LiteralPath $EnvFile)) {
        $defaultProject = (Split-Path $Root -Leaf).ToLowerInvariant() -replace '[^a-z0-9_-]', ''
        $projectName = if ($env:COMPOSE_PROJECT_NAME) { $env:COMPOSE_PROJECT_NAME } else { $defaultProject }
        $volume = & docker.exe volume ls --filter "label=com.docker.compose.project=$projectName" --filter 'label=com.docker.compose.volume=postgres_data' --format '{{.Name}}'
        if ($LASTEXITCODE -ne 0) { throw 'Could not check for an existing PostgreSQL volume.' }
        if ($volume) { throw 'Restore the original .env for the existing database before starting.' }
        $password = New-RandomHex 24
        Write-EnvFile $EnvFile @(
            'POSTGRES_DB=llm_architect', 'POSTGRES_USER=llm_architect', 'POSTGRES_PORT=5432',
            "POSTGRES_PASSWORD=$password",
            ('DATABASE_URL=postgresql+asyncpg://llm_architect:{0}@127.0.0.1:5432/llm_architect' -f $password),
            "JWT_SECRET=$(New-RandomHex 32)", 'COOKIE_SECURE=false',
            'GRAPH_BACKEND=neo4j', "NEO4J_PASSWORD=$(New-RandomHex 24)",
            "ALLOWED_ORIGINS=$(Get-LocalOrigins $UiPort)", 'STORAGE_BACKEND=local', 'STORAGE_ROOT=./data/evidence'
        )
        Write-Host 'Created the local server .env with random credentials.'
    }
    $null = New-Item -Path $Runtime -ItemType Directory -Force
    $compose = Get-ComposeArgs $EnvFile
    Push-Location $Backend
    try {
        $graphBackend = & $Python -B -c 'from app.core.config import Settings; print(Settings().graph_backend)'
        if ($LASTEXITCODE -ne 0) { throw 'Could not load graph configuration from .env.' }
    } finally { Pop-Location }
    try {
        Invoke-Native 'docker.exe' ($compose + @('up', '-d', '--wait', '--wait-timeout', '90', 'postgres'))
        if ($graphBackend -eq 'neo4j') {
            Invoke-Native 'docker.exe' ($compose + @('up', '-d', '--wait', '--wait-timeout', '180', 'neo4j'))
        }
        Initialize-Schema $compose
        With-ProcessEnvironment @{
            COOKIE_SECURE = 'false'; ALLOWED_ORIGINS = (Get-LocalOrigins $UiPort)
            ARCHITECT_UI_PORT = $UiPort; ARCHITECT_API_PROXY = "http://127.0.0.1:$ApiPort"
            PYTHONDONTWRITEBYTECODE = '1'
        } {
            Start-Backend $ApiPort $Runtime -Persist
            $node = (Get-Command node.exe).Source
            $ui = Start-ServiceProcess 'ui' $node 'node_modules/vite/bin/vite.js --host 127.0.0.1' $Frontend $Runtime -Persist
            Wait-Http $DemoOrigin $ui $Runtime
        }
    } catch {
        Stop-RecordedProcesses ($RunProcesses.ToArray())
        if (Test-Path -LiteralPath $StateFile) { Remove-Item -LiteralPath $StateFile }
        throw
    }
    Write-Host "App     $DemoOrigin"
    Write-Host "        $LocalhostOrigin"
    Write-Host "API     http://127.0.0.1:$ApiPort/docs"
    Write-Host "Logs    $Runtime"
}

function Stop-LiveStack {
    if (Test-Path -LiteralPath $StateFile) {
        [object[]]$entries = (Get-Content -Raw -LiteralPath $StateFile | ConvertFrom-Json)
        Stop-RecordedProcesses $entries
        Remove-Item -LiteralPath $StateFile
    }
    if (Test-Path -LiteralPath $EnvFile) {
        Invoke-Native 'docker.exe' ((Get-ComposeArgs $EnvFile) + @('--profile', 'graph', 'stop', 'postgres', 'neo4j'))
    }
    Write-Host 'Local services stopped. Database and uploaded evidence are retained.'
}

function Test-LocalStack {
    Ensure-Tools
    $project = 'llmarchitect-test-' + (New-RandomHex 5)
    $logs = Join-Path $Runtime $project
    $null = New-Item -ItemType Directory -Path $logs -Force
    $tempEnv = Join-Path ([IO.Path]::GetTempPath()) "$project.env"
    $dbPort = Get-FreePort
    do { $testApi = Get-FreePort } while ($testApi -eq $dbPort)
    do { $testUi = Get-FreePort } while ($testUi -in @($dbPort, $testApi))
    $password = New-RandomHex 24
    $address = 'postgresql+asyncpg://llm_architect:{0}@127.0.0.1:{1}/llm_architect' -f $password, $dbPort
    Write-EnvFile $tempEnv @('POSTGRES_DB=llm_architect', 'POSTGRES_USER=llm_architect',
        "POSTGRES_PASSWORD=$password", "POSTGRES_PORT=$dbPort")
    $compose = Get-ComposeArgs $tempEnv $project
    $testSettings = @{
        DATABASE_URL = $address; TEST_DATABASE_URL = $address; JWT_SECRET = (New-RandomHex 32)
        ALLOWED_ORIGINS = (Get-LocalOrigins $testUi); COOKIE_SECURE = 'false'
        STORAGE_BACKEND = 'local'; STORAGE_ROOT = (Join-Path $logs 'evidence'); GRAPH_BACKEND = 'postgres'
        POSTGRES_PORT = $dbPort; POSTGRES_DB = 'llm_architect'; POSTGRES_USER = 'llm_architect'
        POSTGRES_PASSWORD = $password
        ARCHITECT_API_PROXY = "http://127.0.0.1:$testApi"; ARCHITECT_UI_PORT = $testUi
        ARCHITECT_TEST_PREVIEW = '1'; PLAYWRIGHT_OUTPUT_DIR = (Join-Path $logs 'browser')
        ARCHITECT_OCR_FIXTURES = (Join-Path $logs 'ocr-fixtures')
        VISION_ENABLED = 'false'; KNOWLEDGE_LLM_ENABLED = 'false'
        PYTHONDONTWRITEBYTECODE = '1'
    }
    if ($TestNeo4j) {
        $neoBolt = Get-FreePort
        $neoHttp = Get-FreePort
        $testSettings.NEO4J_BOLT_PORT = $neoBolt
        $testSettings.NEO4J_HTTP_PORT = $neoHttp
        $testSettings.NEO4J_PASSWORD = New-RandomHex 24
        $testSettings.TEST_NEO4J_URI = "bolt://127.0.0.1:$neoBolt"
        $compose += @('--profile', 'graph')
    }
    $edge = Join-Path ([Environment]::GetEnvironmentVariable('ProgramFiles(x86)')) 'Microsoft/Edge/Application/msedge.exe'
    if (-not $env:PLAYWRIGHT_CHANNEL -and (Test-Path -LiteralPath $edge)) { $testSettings.PLAYWRIGHT_CHANNEL = 'msedge' }
    try {
        With-ProcessEnvironment $testSettings {
            Invoke-Native 'docker.exe' ($compose + @('up', '-d', '--wait', '--wait-timeout', '90', 'postgres'))
            if ($TestNeo4j) {
                Invoke-Native 'docker.exe' ($compose + @('up', '-d', '--wait', '--wait-timeout', '180', 'neo4j'))
            }
            Initialize-Schema $compose
            Invoke-Native $Python @('-B', '-m', 'pytest', 'backend/tests', '-q')
            Invoke-Native $Python @('-B', (Join-Path $Backend 'tests/visual_fixtures.py'), $testSettings.ARCHITECT_OCR_FIXTURES)
            Push-Location $Frontend
            try { Invoke-Native 'npm.cmd' @('run', 'build') } finally { Pop-Location }
            if ($TestNeo4j) {
                With-ProcessEnvironment @{
                    GRAPH_BACKEND = 'neo4j'; NEO4J_URI = $testSettings.TEST_NEO4J_URI
                    NEO4J_USER = 'neo4j'; NEO4J_DATABASE = 'neo4j'
                } { Start-Backend $testApi $logs }
            } else {
                Start-Backend $testApi $logs
            }
            Push-Location $Frontend
            # A single evidence worker services the disposable browser stack.
            try { Invoke-Native 'npm.cmd' @('run', 'test:e2e', '--', '--workers=1') } finally { Pop-Location }
        }
    } finally {
        try {
            Stop-RecordedProcesses ($RunProcesses.ToArray())
        } finally {
            try {
                With-ProcessEnvironment $testSettings { Invoke-Native 'docker.exe' ($compose + @('down', '--volumes')) }
            } finally {
                Remove-Item -LiteralPath $tempEnv
                Write-Host "Test logs and browser artifacts: $logs"
            }
        }
    }
}

Push-Location $Root
try {
    switch ($Action) {
        'start' { Start-LiveStack }
        'stop' { Stop-LiveStack }
        'test' { Test-LocalStack }
    }
} finally { Pop-Location }
