# Instala a Central Fiscal NO SERVIDOR NOVO a partir do pacote gerado por exportar-pacote.ps1.
# Pre-requisitos (ver MIGRACAO-SERVIDOR.md): Git, Python 3.12, Node 20+, PostgreSQL 16 e o repositorio clonado em
# C:\CTPrice\Ferramentas (este script fica em central-fiscal-ctprice\scripts\migracao).
# Uso (PowerShell como administrador, interativo: pede a senha do superusuario postgres DESTE servidor):
#   powershell -ExecutionPolicy Bypass -File instalar-servidor-novo.ps1 -Pacote D:\central-migracao-....zip
# Pode rodar de novo com um pacote mais novo (ensaio -> definitivo): o banco e substituido por inteiro.
# Tambem restaura o que fica fora do git: XSD oficiais da NF-e, configuracoes do ambiente dos servicos antigos
# (gravadas no .env) e a cadeia SEFAZ (ou gera uma com gerar-cadeia-sefaz.ps1). No fim roda verificar_transmissao.py.
#
# SEGURANCA CONTRA EMISSAO EM DOBRO: o worker (quem transmite as notas) e instalado PARADO e DESATIVADO, e o servico
# do worker fica com WORKER_PAUSADO=true no ambiente. So ligue o worker depois que o servidor antigo estiver congelado
# (exportar-pacote.ps1 sem -Ensaio) e este banco tiver vindo desse pacote final. Ver MIGRACAO-SERVIDOR.md, passo 6.
param([Parameter(Mandatory = $true)][string]$Pacote, [string]$Nssm = 'C:\CTPrice\bin\nssm.exe')
$ErrorActionPreference = 'Stop'
$Raiz = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$PgBin = 'C:\Program Files\PostgreSQL\16\bin'
function Msg($t) { Write-Host "`n==> $t" -ForegroundColor Cyan }
function Falha($t) { Write-Host "`nERRO: $t" -ForegroundColor Red; exit 1 }
function Valor($arq, $k) { $l = Get-Content $arq | Where-Object { $_ -match "^$k=" } | Select-Object -First 1; if ($l) { ($l -split '=', 2)[1].Split('#')[0].Trim() } }
# Troca (ou acrescenta) CHAVE=valor no .env, mantendo as outras linhas, a quebra de linha e o arquivo sem BOM.
function GravarEnv($arq, $k, $v, $comentario) {
  $enc = New-Object Text.UTF8Encoding($false)
  $txt = [IO.File]::ReadAllText($arq, $enc)
  $nl = if ($txt -match "`r`n") { "`r`n" } else { "`n" }
  $ls = New-Object Collections.Generic.List[string]
  $ls.AddRange([string[]]($txt -split "`r?`n"))
  while ($ls.Count -and $ls[$ls.Count - 1] -eq '') { $ls.RemoveAt($ls.Count - 1) }
  $i = $ls.FindIndex({ param($l) $l -match "^$k=" })
  if ($i -ge 0) { $ls[$i] = "$k=$v" } else { if ($comentario) { $ls.Add("# $comentario") }; $ls.Add("$k=$v") }
  [IO.File]::WriteAllText($arq, ($ls -join $nl) + $nl, $enc)
}

Msg "0. Conferencias"
if (-not (Test-Path $Pacote)) { Falha "pacote nao encontrado: $Pacote" }
if (Test-Path "$Pacote.sha256") {
  if ((Get-FileHash $Pacote -Algorithm SHA256).Hash -ne (Get-Content "$Pacote.sha256").Trim()) { Falha "SHA256 do pacote nao confere (copia corrompida)" }
  Write-Host "ok: SHA256 confere"
}
foreach ($p in "$PgBin\pg_restore.exe", $Nssm) { if (-not (Test-Path $p)) { Falha "nao encontrei $p" } }
foreach ($c in 'git', 'node', 'npm', 'py') { if (-not (Get-Command $c -ErrorAction SilentlyContinue)) { Falha "$c nao esta no PATH" } }
Write-Host "Raiz: $Raiz | versao: $(git -C $Raiz log --oneline -1)"
$svc = Get-Service CTPriceNFSeWorker -ErrorAction SilentlyContinue
if ($svc -and $svc.Status -eq 'Running') { Stop-Service CTPriceNFSeWorker }

$Tmp = Join-Path $env:TEMP ("migracao-" + (Get-Date -Format 'yyyyMMddHHmmss'))
New-Item -ItemType Directory $Tmp | Out-Null
try {
  Expand-Archive $Pacote $Tmp
  foreach ($f in 'env', 'ctprice.dump') { if (-not (Test-Path "$Tmp\$f")) { Falha "pacote sem $f" } }
  Get-Content "$Tmp\versao-git.txt" -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  pacote: $_" }

  Msg "1. Arquivo .env (o MESMO do servidor antigo: a MASTER_KEY abre os certificados)"
  if (Test-Path "$Raiz\.env") {
    if ((Valor "$Raiz\.env" 'MASTER_KEY') -ne (Valor "$Tmp\env" 'MASTER_KEY')) { Falha "ja existe um .env com OUTRA MASTER_KEY. Nada foi alterado." }
  }
  Copy-Item "$Tmp\env" "$Raiz\.env" -Force
  # Configuracoes que no servidor antigo estavam no ambiente dos servicos NSSM (valiam mais que o .env): vao para o .env
  if (Test-Path "$Tmp\servicos-ambiente.env") {
    foreach ($l in Get-Content "$Tmp\servicos-ambiente.env" -Encoding utf8) {
      if ($l -match '^([A-Za-z_][A-Za-z0-9_]*)=(.*)$') {
        GravarEnv "$Raiz\.env" $Matches[1] $Matches[2] 'Vinha do ambiente do servico NSSM no servidor antigo (instalar-servidor-novo.ps1)'
        Write-Host "  do ambiente dos servicos: $($Matches[1])"
      }
    }
  }
  Copy-Item "$Raiz\.env" "$Raiz\backend\.env" -Force
  Write-Host "ok"

  Msg "2. Python e frontend"
  if (-not (Test-Path "$Raiz\.venv\Scripts\python.exe")) { py -3.12 -m venv "$Raiz\.venv" }
  & "$Raiz\.venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
  & "$Raiz\.venv\Scripts\python.exe" -m pip install --quiet -r "$Raiz\backend\requirements.txt"
  if ($LASTEXITCODE -ne 0) { Falha "pip falhou" }
  Push-Location "$Raiz\frontend"; npm ci --no-audit --no-fund; npm run build; $rc = $LASTEXITCODE; Pop-Location
  if ($rc -ne 0) { Falha "build do frontend falhou" }

  Msg "3. Usuario e banco 'ctprice' no PostgreSQL"
  $pwApp = Valor "$Raiz\.env" 'POSTGRES_PASSWORD'
  $sup = Read-Host "Senha do superusuario 'postgres' deste servidor" -AsSecureString
  $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sup))
  $temRole = & "$PgBin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -tA -c "select 1 from pg_roles where rolname='ctprice'"
  if ($LASTEXITCODE -ne 0) { Falha "nao consegui entrar no PostgreSQL como postgres" }
  $pwSql = $pwApp.Replace("'", "''")
  if (-not $temRole) { & "$PgBin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -q -c "create role ctprice login password '$pwSql'" | Out-Null }
  else { & "$PgBin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -q -c "alter role ctprice password '$pwSql'" | Out-Null }
  $temDb = & "$PgBin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -tA -c "select 1 from pg_database where datname='ctprice'"
  if (-not $temDb) { & "$PgBin\psql.exe" -U postgres -h 127.0.0.1 -d postgres -q -c "create database ctprice owner ctprice encoding 'UTF8' template template0" | Out-Null }
  Remove-Item Env:PGPASSWORD

  Msg "4. Restaurando o banco (tudo ou nada)"
  Stop-Service CTPriceNFSeAPI -ErrorAction SilentlyContinue
  $env:PGPASSWORD = $pwApp
  & "$PgBin\pg_restore.exe" -U ctprice -h 127.0.0.1 -d ctprice --clean --if-exists --no-owner --no-privileges --single-transaction --exit-on-error "$Tmp\ctprice.dump"
  if ($LASTEXITCODE -ne 0) { Falha "pg_restore falhou ($LASTEXITCODE). A transacao foi desfeita." }
  & "$PgBin\psql.exe" -U ctprice -h 127.0.0.1 -d ctprice -tA -c "select 'emissores='||(select count(*) from issuers)||' certificados_ativos='||(select count(*) from certificates where ativo)||' programacoes_ativas='||(select count(*) from recurrence_rules where status='ativa')||' notas='||(select count(*) from fiscal_documents)"
  Remove-Item Env:PGPASSWORD

  Msg "5. Arquivos das notas (XML/DANFE)"
  New-Item -ItemType Directory -Force "$Raiz\storage" | Out-Null
  if (Test-Path "$Tmp\storage.tgz") {
    & "$env:windir\System32\tar.exe" -xzf "$Tmp\storage.tgz" -C "$Raiz\storage"
    if ($LASTEXITCODE -ne 0) { Falha "extracao das notas falhou" }
  }
  Write-Host ("Arquivos: " + (Get-ChildItem "$Raiz\storage" -Recurse -File).Count)

  Msg "6. XSD oficiais da NF-e e cadeia SEFAZ (ficam fora do git)"
  if (Test-Path "$Tmp\xsd-oficiais") {
    Copy-Item "$Tmp\xsd-oficiais\*.xsd" "$Raiz\xsd\" -Force
    Write-Host ("XSD oficiais: " + @(Get-ChildItem "$Tmp\xsd-oficiais" -Filter *.xsd).Count + " arquivo(s) em $Raiz\xsd")
  } else { Write-Host "ATENCAO: pacote sem XSD oficiais da NF-e. Baixe o PL vigente no Portal NF-e (xsd\LEIA-ME.txt)." -ForegroundColor Yellow }
  $pem = @(Get-ChildItem "$Tmp\sefaz-ca" -File -ErrorAction SilentlyContinue | Select-Object -First 1)
  if ($pem) {
    $destPem = Valor "$Raiz\.env" 'SEFAZ_CA_BUNDLE'
    if (-not $destPem) { $destPem = 'C:\CTPrice\sefaz-ca\ca-bundle-sefaz.pem' }
    New-Item -ItemType Directory -Force (Split-Path -Parent $destPem) | Out-Null
    Copy-Item $pem[0].FullName $destPem -Force
    foreach ($a in "$Raiz\.env", "$Raiz\backend\.env") { GravarEnv $a 'SEFAZ_CA_BUNDLE' $destPem 'Cadeia confiavel dos web services SEFAZ (veio do servidor antigo)' }
    Write-Host "Cadeia SEFAZ do servidor antigo: $destPem"
  } else {
    Write-Host "Pacote sem cadeia SEFAZ: gerando com o certifi + raizes ICP-Brasil do Windows"
    & powershell -NoProfile -ExecutionPolicy Bypass -File "$PSScriptRoot\gerar-cadeia-sefaz.ps1"
    if ($LASTEXITCODE -ne 0) { Write-Host "ATENCAO: cadeia SEFAZ nao gerada. NF-e vai falhar com CERTIFICATE_VERIFY_FAILED ate resolver." -ForegroundColor Yellow }
  }

  Msg "7. Migracoes"
  Push-Location "$Raiz\backend"
  $env:STORAGE_DIR = "$Raiz\storage"; $env:XSD_DIR = "$Raiz\xsd"; $env:PYTHONUTF8 = '1'
  & ..\.venv\Scripts\python.exe -m alembic upgrade head
  $rc = $LASTEXITCODE; Pop-Location
  if ($rc -ne 0) { Falha "migracoes falharam" }

  Msg "8. Servicos (api ligada; worker DESATIVADO)"
  $py = "$Raiz\.venv\Scripts\python.exe"
  foreach ($s in @(
      @{ n = 'CTPriceNFSeAPI'; a = '-m uvicorn app.main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1' },
      @{ n = 'CTPriceNFSeWorker'; a = '-m app.worker' })) {
    if (-not (Get-Service $s.n -ErrorAction SilentlyContinue)) { & $Nssm install $s.n $py | Out-Null }
    & $Nssm set $s.n Application $py | Out-Null
    & $Nssm set $s.n AppParameters $s.a | Out-Null
    & $Nssm set $s.n AppDirectory "$Raiz\backend" | Out-Null
    $extra = @("STORAGE_DIR=$Raiz\storage", "XSD_DIR=$Raiz\xsd", "FRONTEND_DIST=$Raiz\frontend\dist", "PYTHONUTF8=1", "PYTHONUNBUFFERED=1")
    if ($s.n -eq 'CTPriceNFSeWorker') { $extra += 'WORKER_PAUSADO=true' }  # o worker le esta variavel do ambiente do servico
    & $Nssm set $s.n AppEnvironmentExtra @extra | Out-Null
    & $Nssm set $s.n AppExit Default Restart | Out-Null
    & $Nssm set $s.n AppStdout "C:\CTPrice\logs\$($s.n).log" | Out-Null
    & $Nssm set $s.n AppStderr "C:\CTPrice\logs\$($s.n).log" | Out-Null
  }
  New-Item -ItemType Directory -Force C:\CTPrice\logs | Out-Null
  Set-Service CTPriceNFSeWorker -StartupType Disabled
  Set-Service CTPriceNFSeAPI -StartupType Automatic
  Restart-Service CTPriceNFSeAPI -ErrorAction SilentlyContinue; if ((Get-Service CTPriceNFSeAPI).Status -ne 'Running') { Start-Service CTPriceNFSeAPI }
  Start-Sleep 8
  (Invoke-RestMethod http://127.0.0.1:8000/api/health) | ConvertTo-Json -Compress

  Msg "9. Conferencia de transmissao (XSD, responsavel tecnico, cadeia SEFAZ; so le e testa)"
  & $py "$PSScriptRoot\verificar_transmissao.py"
  if ($LASTEXITCODE -ne 0) { Write-Host "Resolva os AVISOS acima antes de ligar o worker (MIGRACAO-SERVIDOR.md)." -ForegroundColor Yellow }

  Write-Host "`nPRONTO. API no ar em http://127.0.0.1:8000 . Worker DESATIVADO e com WORKER_PAUSADO=true." -ForegroundColor Green
  Write-Host "Proximo: publicar o HTTPS e, na troca definitiva, ligar o worker (MIGRACAO-SERVIDOR.md, passos 5 e 6)."
} finally {
  Remove-Item -Recurse -Force $Tmp -ErrorAction SilentlyContinue
  Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
