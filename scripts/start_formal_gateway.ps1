param(
  [string]$ListenHost = "127.0.0.1",
  [int]$Port = 8001,
  [string]$PgHost = "127.0.0.1",
  [int]$PgPort = 5432,
  [string]$PgDatabase = "ragkb",
  [string]$PgUser = "ragkb",
  [string]$PgPassword = "ragkb",
  [string]$PgTable = "rag_documents_bge_m3",
  [string]$DatasetVersion = "fbbp_private_v2026_04",
  [string]$RuntimeProfile = "local_formal"
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$mcpRoot = (Resolve-Path (Join-Path $repoRoot "..\fbbp-mcp-rag-server")).Path
$ragRoot = (Resolve-Path (Join-Path $repoRoot "..\llm-rag-knowledge-base")).Path

$env:PYTHONPATH = "$mcpRoot\src;$ragRoot\src;$repoRoot\cluster"
$env:PGHOST = $PgHost
$env:PGPORT = "$PgPort"
$env:PGDATABASE = $PgDatabase
$env:PGUSER = $PgUser
$env:PGPASSWORD = $PgPassword
$env:PGTABLE = $PgTable
$env:FBBP_FORMAL_DATASET_VERSION = $DatasetVersion
$env:FBTP_FORMAL_DATASET_VERSION = $DatasetVersion
$env:FBBP_FORMAL_RUNTIME_PROFILE = $RuntimeProfile
$env:FBTP_FORMAL_RUNTIME_PROFILE = $RuntimeProfile
$env:FBBP_FORMAL_QUERY_GATEWAY_TIMEOUT_SECONDS = "600"

$pythonExe = Join-Path $mcpRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $pythonExe)) {
  $pythonExe = "python"
}

Write-Host "Starting FBBP Formal Query Gateway"
Write-Host "  Gateway: http://$ListenHost`:$Port/api/fbbp/formal-search"
Write-Host "  PG     : $PgHost`:$PgPort / $PgDatabase / $PgTable"
Write-Host "  Dataset: $DatasetVersion / $RuntimeProfile"

& $pythonExe -m uvicorn fbbp_formal_gateway:app --app-dir (Join-Path $repoRoot "cluster") --host $ListenHost --port $Port
