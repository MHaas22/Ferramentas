# Gera o pacote de migracao da Central Fiscal NO SERVIDOR ANTIGO.
# Uso (PowerShell como administrador):
#   Ensaio (nao para nada; serve para testar o servidor novo):
#     powershell -ExecutionPolicy Bypass -File exportar-pacote.ps1 -Ensaio
#   Troca definitiva (CONGELA este servidor: para worker e api e deixa os dois DESATIVADOS):
#     powershell -ExecutionPolicy Bypass -File exportar-pacote.ps1
# Saida: C:\CTPrice\migracao\central-migracao-AAAA-MM-DD_HHMM[-ensaio].zip + .sha256
# O pacote contem o .env (MASTER_KEY e senhas): leve-o por unidade da area de trabalho remota ou pendrive.
# NUNCA por e-mail, chat ou GitHub. Apague as copias depois da troca.
param([switch]$Ensaio)
$ErrorActionPreference = 'Stop'
$Raiz = 'C:\CTPrice\Ferramentas\central-fiscal-ctprice'
$PgBin = 'C:\Program Files\PostgreSQL\16\bin'
$Dest = 'C:\CTPrice\migracao'
function Msg($t) { Write-Host "`n==> $t" -ForegroundColor Cyan }
function Falha($t) { Write-Host "`nERRO: $t" -ForegroundColor Red; exit 1 }
function Valor($k) { $l = Get-Content "$Raiz\.env" | Where-Object { $_ -match "^$k=" } | Select-Object -First 1; if ($l) { ($l -split '=', 2)[1].Split('#')[0].Trim() } }
function Psql($sql) { & "$PgBin\psql.exe" -U ctprice -h 127.0.0.1 -d ctprice -tA -c $sql }

$env:PGPASSWORD = Valor 'POSTGRES_PASSWORD'
try {
  Msg "1. Fila de emissao"
  $fila = Psql "select (select count(*) from emission_jobs where status in ('pendente','transmitindo','resultado_incerto')) || ' ' || (select count(*) from dfe_documents where status in ('pendente','transmitindo','resultado_incerto'))"
  Write-Host "NFS-e e DF-e em andamento: $fila"
  if (-not $Ensaio -and $fila.Trim() -ne '0 0') { Falha "ha notas em andamento ($fila). Espere a fila zerar e rode de novo. Nada foi parado." }

  if (-not $Ensaio) {
    Msg "2. Congelando este servidor (worker primeiro, depois api)"
    Stop-Service CTPriceNFSeWorker
    Set-Service CTPriceNFSeWorker -StartupType Disabled
    Stop-Service CTPriceNFSeAPI
    Set-Service CTPriceNFSeAPI -StartupType Disabled
    foreach ($t in 'CT Price Backup') { Disable-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue | Out-Null }
    Write-Host "Worker e api PARADOS e DESATIVADOS. Backup diario pausado."
  } else {
    Msg "2. Ensaio: este servidor continua funcionando normalmente"
  }

  Msg "3. Banco e arquivos"
  New-Item -ItemType Directory -Force $Dest | Out-Null
  $D = Get-Date -Format 'yyyy-MM-dd_HHmm'
  $Nome = "central-migracao-$D" + $(if ($Ensaio) { '-ensaio' } else { '' })
  $Tmp = Join-Path $env:TEMP $Nome
  New-Item -ItemType Directory -Force $Tmp | Out-Null
  & "$PgBin\pg_dump.exe" -U ctprice -h 127.0.0.1 -d ctprice -Fc -f "$Tmp\ctprice.dump"
  if ($LASTEXITCODE -ne 0) { Falha "pg_dump falhou ($LASTEXITCODE)" }
  if (Test-Path "$Raiz\storage") { & "$env:windir\System32\tar.exe" -czf "$Tmp\storage.tgz" -C "$Raiz\storage" . }
  Copy-Item "$Raiz\.env" "$Tmp\env"
  $resumo = Psql "select 'emissores='||(select count(*) from issuers)||' certificados_ativos='||(select count(*) from certificates where ativo)||' programacoes_ativas='||(select count(*) from recurrence_rules where status='ativa')||' notas='||(select count(*) from fiscal_documents)||' alembic='||(select version_num from alembic_version)"
  @("versao_git=" + (git -C $Raiz log --oneline -1), "gerado_em=$D", "ensaio=$([bool]$Ensaio)", $resumo) | Set-Content "$Tmp\versao-git.txt" -Encoding utf8
  if ((git -C $Raiz status --porcelain --untracked-files=no) -ne $null) {
    Write-Host "ATENCAO: ha codigo alterado e nao commitado neste servidor. O servidor novo baixa do GitHub; faca commit/push antes." -ForegroundColor Yellow
  }
  Compress-Archive -Path "$Tmp\*" -DestinationPath "$Dest\$Nome.zip" -Force
  Remove-Item -Recurse -Force $Tmp
  $h = (Get-FileHash "$Dest\$Nome.zip" -Algorithm SHA256).Hash
  Set-Content "$Dest\$Nome.zip.sha256" $h
  Write-Host "Resumo: $resumo"
  Write-Host "`nPRONTO: $Dest\$Nome.zip" -ForegroundColor Green
  Write-Host "SHA256: $h"
  if (-not $Ensaio) { Write-Host "Este servidor esta CONGELADO. Para voltar atras: Set-Service CTPriceNFSeAPI,CTPriceNFSeWorker -StartupType Automatic; Start-Service CTPriceNFSeAPI,CTPriceNFSeWorker" -ForegroundColor Yellow }
} finally {
  Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
}
