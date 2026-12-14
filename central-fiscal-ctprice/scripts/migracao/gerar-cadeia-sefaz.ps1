# Monta a cadeia confiavel dos web services SEFAZ (SEFAZ_CA_BUNDLE) e grava o caminho nos dois .env.
# Por que: o Python confia so no certifi, que NAO tem as raizes ICP-Brasil. A SEFAZ-MS usa a cadeia
#   nfe.sefaz.ms.gov.br -> "Autoridade Certificadora do SERPRO SSLv1" -> "Autoridade Certificadora Raiz Brasileira v10".
#   Sem o arquivo: CERTIFICATE_VERIFY_FAILED e a NF-e cai em "resultado incerto".
# O arquivo = cacert.pem do certifi do .venv + as raizes "Autoridade Certificadora Raiz Brasileira" validas do
# repositorio de raizes do Windows (Cert:\LocalMachine\Root). Nada e baixado da internet.
# Uso (PowerShell como administrador; o .venv ja precisa existir):
#   powershell -ExecutionPolicy Bypass -File gerar-cadeia-sefaz.ps1
# Depois: Restart-Service CTPriceNFSeAPI, CTPriceNFSeWorker  (instalar-servidor-novo.ps1 ja faz isso).
# Rode de novo se atualizar o certifi (pip install -r requirements.txt) para levar as raizes novas.
param([string]$Destino = 'C:\CTPrice\sefaz-ca\ca-bundle-sefaz.pem')
$ErrorActionPreference = 'Stop'
$Raiz = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$V10 = '6C155ED7271A904A0DC040F0C857FF53BF6DB290'   # SHA-1 da "Autoridade Certificadora Raiz Brasileira v10"
function Falha($t) { Write-Host "`nERRO: $t" -ForegroundColor Red; exit 1 }

# Troca (ou acrescenta) CHAVE=valor no .env, mantendo as outras linhas, a quebra de linha e o arquivo sem BOM.
function GravarEnv($arq, $k, $v, $comentario) {
  if (-not (Test-Path $arq)) { return }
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

$py = "$Raiz\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Falha "nao encontrei $py (crie o .venv antes)" }
$certifi = (& $py -I -c "import certifi; print(certifi.where())").Trim()
if (-not (Test-Path $certifi)) { Falha "certifi nao encontrado no .venv" }

$raizes = @(Get-ChildItem Cert:\LocalMachine\Root | Where-Object {
    $_.Subject -match 'CN=Autoridade Certificadora Raiz Brasileira' -and $_.NotAfter -gt (Get-Date) } | Sort-Object Subject)
if (-not ($raizes | Where-Object Thumbprint -eq $V10)) {
  Falha ("a raiz ICP-Brasil v10 ($V10) nao esta nas raizes confiaveis do Windows. Abra https://nfe.sefaz.ms.gov.br " +
    "no Edge DESTE servidor (o Windows instala a raiz pela atualizacao automatica de raizes) e rode de novo.")
}

$enc = New-Object Text.UTF8Encoding($false)
$sb = New-Object Text.StringBuilder
[void]$sb.Append(([IO.File]::ReadAllText($certifi, $enc) -replace "`r`n", "`n").TrimEnd("`n")).Append("`n")
foreach ($c in $raizes) {
  $b64 = [Convert]::ToBase64String($c.RawData) -replace '(.{64})', "`$1`n"
  [void]$sb.Append("`n# ICP-Brasil: $($c.Subject) | SHA-1 $($c.Thumbprint) | valido ate $($c.NotAfter.ToString('yyyy-MM-dd'))`n")
  [void]$sb.Append("-----BEGIN CERTIFICATE-----`n$($b64.TrimEnd("`n"))`n-----END CERTIFICATE-----`n")
}
New-Item -ItemType Directory -Force (Split-Path -Parent $Destino) | Out-Null
[IO.File]::WriteAllText($Destino, $sb.ToString(), $enc)
Write-Host "Cadeia gravada em $Destino (certifi + $($raizes.Count) raiz(es) ICP-Brasil):"
$raizes | ForEach-Object { Write-Host "  $($_.Subject)  ate $($_.NotAfter.ToString('dd/MM/yyyy'))" }

$teste = & $py -I -c @"
import socket, ssl, sys
ctx = ssl.create_default_context(cafile=sys.argv[1])
try:
    with socket.create_connection(('nfe.sefaz.ms.gov.br', 443), timeout=15) as s, ctx.wrap_socket(s, server_hostname='nfe.sefaz.ms.gov.br') as t:
        print('ok ' + t.version())
except ssl.SSLCertVerificationError as e:
    print('falhou ' + e.verify_message)
except OSError as e:
    print('sem-rede ' + type(e).__name__)
"@ $Destino
if ($teste -like 'ok *') { Write-Host "TLS com nfe.sefaz.ms.gov.br: cadeia validada ($teste)" -ForegroundColor Green }
elseif ($teste -like 'falhou *') { Falha "a SEFAZ-MS nao foi validada com este arquivo ($teste). Nada foi gravado no .env." }
else { Write-Host "ATENCAO: nao consegui testar a conexao com a SEFAZ-MS ($teste). Gravando assim mesmo." -ForegroundColor Yellow }

$coment = "Cadeia confiavel dos web services SEFAZ: certifi + raizes ICP-Brasil (gerar-cadeia-sefaz.ps1, $(Get-Date -Format 'dd/MM/yyyy'))"
$envs = @("$Raiz\.env", "$Raiz\backend\.env" | Where-Object { Test-Path $_ })
foreach ($arq in $envs) { GravarEnv $arq 'SEFAZ_CA_BUNDLE' $Destino $coment }
if ($envs.Count) { Write-Host "SEFAZ_CA_BUNDLE=$Destino gravado em: $($envs -join ', '). Reinicie a api e o worker para valer." }
else { Write-Host "ATENCAO: nenhum .env em $Raiz; grave SEFAZ_CA_BUNDLE=$Destino a mao." -ForegroundColor Yellow }
