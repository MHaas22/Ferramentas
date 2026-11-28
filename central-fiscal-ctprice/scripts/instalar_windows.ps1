# Instalação nativa no Windows Server / Windows 10+ (PowerShell como Administrador).
# Pré-requisitos: Python 3.11+ (py), Node.js 20+, PostgreSQL 14+ e NSSM (https://nssm.cc) no PATH.
$ErrorActionPreference = "Stop"
$Raiz = Split-Path -Parent $PSScriptRoot
Set-Location $Raiz
if (-not (Test-Path ".env")) {
  Copy-Item ".env.example" ".env"
  Write-Host ">> Edite o arquivo .env (DATABASE_URL, MASTER_KEY, COOKIE_SECURE etc.) e execute novamente." -ForegroundColor Yellow
  exit 1
}
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
Push-Location frontend; npm ci --no-audit --no-fund; npm run build; Pop-Location
New-Item -ItemType Directory -Force -Path storage | Out-Null
# Variáveis do .env para este processo
Get-Content .env | Where-Object { $_ -match '^[A-Z_]+=.*' } | ForEach-Object {
  $k, $v = $_ -split '=', 2; [Environment]::SetEnvironmentVariable($k, $v.Split('#')[0].Trim())
}
$env:STORAGE_DIR = "$Raiz\storage"; $env:XSD_DIR = "$Raiz\xsd"; $env:FRONTEND_DIST = "$Raiz\frontend\dist"
Push-Location backend
..\.venv\Scripts\alembic.exe upgrade head
..\.venv\Scripts\python.exe -m app.cli bootstrap
Pop-Location
# Serviços do Windows (reinício automático) via NSSM
$py = "$Raiz\.venv\Scripts\python.exe"
foreach ($s in @(
  @{ n = "CTPriceNFSeAPI";    a = "-m uvicorn app.main:app --host 127.0.0.1 --port 8000" },
  @{ n = "CTPriceNFSeWorker"; a = "-m app.worker" })) {
  nssm install $s.n $py $s.a
  nssm set $s.n AppDirectory "$Raiz\backend"
  nssm set $s.n AppEnvironmentExtra "STORAGE_DIR=$Raiz\storage" "XSD_DIR=$Raiz\xsd" "FRONTEND_DIST=$Raiz\frontend\dist"
  nssm set $s.n AppExit Default Restart
  nssm set $s.n Start SERVICE_AUTO_START
  nssm start $s.n
}
Write-Host ">> Serviços instalados. A API ouve em http://127.0.0.1:8000 (use um proxy HTTPS para acesso externo)." -ForegroundColor Green
Write-Host ">> Observação: o arquivo .env é lido pela aplicação a partir da pasta backend; copie-o para backend\.env." -ForegroundColor Yellow
Copy-Item ".env" "backend\.env" -Force
