# Publica a Central Fiscal em https://<dominio> pelo Apache (servico LaragonApache).
# Funciona com dominio proprio ou gratuito (ex.: ctprice-nfse.duckdns.org).
# Antes de publicar confere: DNS do dominio apontando para esta VM e MFA ativo em todos os usuarios.
# Uso (PowerShell como administrador):
#   powershell -ExecutionPolicy Bypass -File publicar-https.ps1 -Dominio ctprice-nfse.duckdns.org -IpPublico <IP do servidor novo>
param([Parameter(Mandatory = $true)][string]$Dominio, [Parameter(Mandatory = $true)][string]$IpPublico,
      [string]$Bin = 'C:\laragon\bin\apache\httpd-2.4.54-win64-VS16\bin\httpd.exe', [string]$Sites = 'C:\laragon\etc\apache2\sites-enabled',
      [string]$ServicoApache = 'LaragonApache')
$ErrorActionPreference = 'Stop'
$Dominio = $Dominio.Trim().ToLower()
if ($Dominio -notmatch '^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$') { Write-Host "dominio invalido: $Dominio"; exit 1 }
$IpVm = $IpPublico
$Raiz = 'C:\CTPrice\Ferramentas\central-fiscal-ctprice'
function Msg($t) { Write-Host "`n==> $t" -ForegroundColor Cyan }
function Falha($t) { Write-Host "`nERRO: $t" -ForegroundColor Red; exit 1 }
function Valor($k) { (((Get-Content "$Raiz\.env" | Where-Object { $_ -match "^$k=" }) -split '=', 2)[1]).Split('#')[0].Trim() }
function Site($modelo, $destino) {
  $c = [IO.File]::ReadAllText($modelo) -replace '__DOMINIO__', $Dominio
  [IO.File]::WriteAllText($destino, $c, (New-Object Text.UTF8Encoding($false)))
}
function Testar-Apache { $t = cmd /c "`"$Bin`" -t 2>&1"; return ($t -match 'Syntax OK') }

Msg "1. DNS"
$ip = $null
try { $ip = (Resolve-DnsName $Dominio -Type A -Server 8.8.8.8 -DnsOnly | Where-Object Type -eq 'A').IPAddress } catch {}
if ($ip -notcontains $IpVm) { Falha "$Dominio ainda nao aponta para $IpVm (hoje: $($ip -join ','))." }
Write-Host "ok: $Dominio -> $IpVm"

Msg "2. MFA de todos os usuarios"
$env:PGPASSWORD = Valor 'POSTGRES_PASSWORD'
$semMfa = & 'C:\Program Files\PostgreSQL\16\bin\psql.exe' -U ctprice -h 127.0.0.1 -d ctprice -tA -c "select email from users where ativo and mfa_secret_enc is null"
Remove-Item Env:PGPASSWORD
if ($semMfa) { Falha "usuarios ativos sem MFA: $($semMfa -join ', '). Ative o MFA na tela antes de publicar." }
Write-Host "ok: todos com MFA"

Msg "3. Site da porta 80 (validacao do certificado)"
Get-ChildItem $Sites -Filter 'ctprice-nfse-*.conf' | Remove-Item -Force
Site $PSScriptRoot\ctprice-nfse-80.conf.modelo "$Sites\ctprice-nfse-80.conf"
if (-not (Testar-Apache)) { Remove-Item "$Sites\ctprice-nfse-80.conf"; Falha "configuracao do Apache invalida (porta 80)" }
Restart-Service $ServicoApache; Start-Sleep 3

Msg "4. Certificado HTTPS (Let's Encrypt via win-acme; renovacao automatica)"
$crt = "C:\CTPrice\certs\$Dominio-chain.pem"
if (-not (Test-Path $crt)) {
  & C:\CTPrice\win-acme\wacs.exe --baseuri https://acme-v02.api.letsencrypt.org/ --source manual --host $Dominio --validation filesystem --webroot C:\CTPrice\acme `
      --store pemfiles --pemfilespath C:\CTPrice\certs `
      --installation script --script "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" `
      --scriptparameters "-NoProfile -Command Restart-Service $ServicoApache" --accepttos --closeonfinish
  if (-not (Test-Path $crt)) { Falha "certificado nao foi emitido (veja a saida do win-acme acima)" }
}
Write-Host "ok: $crt"

Msg "5. Site HTTPS no Apache"
Site $PSScriptRoot\ctprice-nfse-443.conf.modelo "$Sites\ctprice-nfse-443.conf"
if (-not (Testar-Apache)) { Remove-Item "$Sites\ctprice-nfse-443.conf"; Falha "configuracao do Apache invalida (HTTPS)" }

Msg "6. Central: cookie seguro, origem do dominio e IP real do visitante"
foreach ($f in "$Raiz\.env", "$Raiz\backend\.env") {
  $c = [IO.File]::ReadAllText($f)
  $c = $c -replace '(?m)^COOKIE_SECURE=.*$', 'COOKIE_SECURE=true'
  $c = $c -replace '(?m)^ALLOWED_ORIGINS=.*$', "ALLOWED_ORIGINS=https://$Dominio,http://127.0.0.1:8000,http://localhost:8000"
  [IO.File]::WriteAllText($f, $c, (New-Object Text.UTF8Encoding($false)))
}
& C:\CTPrice\bin\nssm.exe set CTPriceNFSeAPI AppParameters "-m uvicorn app.main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1" | Out-Null
Restart-Service CTPriceNFSeAPI
Restart-Service $ServicoApache
Start-Sleep 6

Msg "7. Teste"
$r = Invoke-WebRequest "https://$Dominio/api/health" -UseBasicParsing -TimeoutSec 20
Write-Host "https://$Dominio/api/health -> $($r.StatusCode) $($r.Content)"
Write-Host "`nPRONTO: https://$Dominio" -ForegroundColor Green
