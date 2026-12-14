# Migração da Central Fiscal para outro servidor (Windows)

Roteiro para levar a Central Fiscal da CT Price de um servidor Windows para outro **sem emissão em dobro e sem perder dados**.
Feito para ser seguido por uma pessoa ou pelo Claude do servidor novo. Os segredos **não** estão neste repositório.

## Regra de ouro

**Só uma Central transmite por vez.** Quem transmite notas é o serviço `CTPriceNFSeWorker`. Com a configuração
`DFE_ENVIO_SINCRONO`, a API também pode transmitir NF-e quando alguém aprova uma nota na tela.
Por isso:

- O servidor novo nasce com o worker **desativado** e com `WORKER_PAUSADO=true` (o script de instalação faz isso).
- Durante o ensaio, **ninguém aprova, emite, cancela nem envia nada pela tela do servidor novo**. Ele é só uma cópia para conferir.
- O outro sistema (API de Automação, comando `nota.preparar`) usa o endereço público. Ele só chega ao servidor novo
  depois que o DNS for trocado, no passo 6.
- Na troca definitiva o servidor antigo é **congelado antes** do backup final: worker e API parados e desativados.
- O worker do servidor novo só é ligado depois disso, com o banco vindo do pacote final.

## O que vai por onde

| Item | Como chega ao servidor novo |
|---|---|
| Código (backend, frontend, XSD da NFS-e, scripts) | `git clone https://github.com/MHaas22/Ferramentas.git C:\CTPrice\Ferramentas` |
| Banco, XML/DANFE e `.env` (com MASTER_KEY e senhas) | pacote `central-migracao-*.zip`, gerado por `exportar-pacote.ps1` |
| XSD oficiais da NF-e (`xsd\*.xsd`, fora do git) | mesmo pacote, pasta `xsd-oficiais` |
| Configurações que estão no ambiente dos serviços NSSM e não no `.env` (ex.: `RESP_TEC_*`, `SEFAZ_CA_BUNDLE`) | mesmo pacote, `servicos-ambiente.env`; o instalador grava no `.env` |
| Cadeia confiável da SEFAZ (arquivo de `SEFAZ_CA_BUNDLE`) | mesmo pacote, pasta `sefaz-ca`; se faltar, o instalador gera com `gerar-cadeia-sefaz.ps1` |
| `C:\CTPrice\segredos` | cópia manual |
| `nssm.exe` e a pasta `win-acme` | cópia de `C:\CTPrice\bin\nssm.exe` e `C:\CTPrice\win-acme`, ou download oficial |

O pacote e a pasta de segredos vão **só** pela unidade da área de trabalho remota (`\\tsclient\...`) ou por pendrive.
**Nunca** por e-mail, chat, GitHub ou nuvem pública. A MASTER_KEY precisa ser **a mesma**: é ela que abre os
certificados A1 e as senhas guardadas no banco. Não gere outra.

## Pré-requisitos no servidor novo

- Windows Server ou Windows 10+, com PowerShell como administrador.
- Git; Python 3.12 (instalador oficial, com o `py` launcher); Node.js 20 ou mais novo.
- PostgreSQL 16 ouvindo **só em 127.0.0.1**: em `postgresql.conf`, `listen_addresses = 'localhost'`.
  No servidor antigo ele aceitava conexões de qualquer endereço; não repita isso.
- Apache (pode ser o do Laragon) para o HTTPS, com as portas 80 e 443 liberadas no firewall.
- Pastas `C:\CTPrice\bin` (com `nssm.exe`), `C:\CTPrice\logs`, `C:\CTPrice\acme` e `C:\CTPrice\certs`.

## Passo a passo

### 1. Servidor antigo: código no GitHub
Todo o código precisa estar commitado e no `main` do GitHub. `exportar-pacote.ps1` avisa se houver algo sem commit.

### 2. Servidor antigo: pacote de ensaio (não para nada)
```powershell
powershell -ExecutionPolicy Bypass -File C:\CTPrice\Ferramentas\central-fiscal-ctprice\scripts\migracao\exportar-pacote.ps1 -Ensaio
```
Gera `C:\CTPrice\migracao\central-migracao-<data>-ensaio.zip` e o arquivo `.sha256`. Copie os dois para o servidor novo.

### 3. Servidor novo: instalar com o pacote de ensaio
```powershell
git clone https://github.com/MHaas22/Ferramentas.git C:\CTPrice\Ferramentas
powershell -ExecutionPolicy Bypass -File C:\CTPrice\Ferramentas\central-fiscal-ctprice\scripts\migracao\instalar-servidor-novo.ps1 -Pacote <caminho do zip>
```
O script pede a senha do superusuário `postgres` **do servidor novo** (a pessoa digita). Ele faz o resto:

1. Confere o SHA256.
2. Coloca o `.env`.
3. Cria o ambiente Python e o frontend.
4. Cria o usuário e o banco `ctprice`.
5. Restaura o banco (tudo ou nada) e os arquivos das notas.
6. Devolve os XSD oficiais da NF-e e a cadeia SEFAZ (ou gera uma nova).
7. Roda as migrações.
8. Instala os serviços: **API ligada, worker desativado e pausado**.
9. Roda `verificar_transmissao.py`, que só lê e testa (ver abaixo).

#### Os três itens que bloqueiam a NF-e
Na migração de 14/12/2026 a NFS-e funcionou de primeira, mas a NF-e parou três vezes por itens que não estavam no
`.env` nem no git. Agora o kit leva os três; se algum faltar, `verificar_transmissao.py` mostra um AVISO:

| Sintoma na Central | Causa | Como resolver |
|---|---|---|
| NF-e bloqueada: "XSD oficial (nfe_v4.00.xsd) ausente em XSD_DIR" | XSD da NF-e não estão em `xsd\` | baixar o PL vigente no Portal NF-e (`xsd\LEIA-ME.txt`); os hashes precisam bater com os registrados no banco |
| NF-e bloqueada: "Responsável técnico (RESP_TEC_…) não configurado" | `RESP_TEC_*` vazios | preencher no `.env` (ver `.env.example`) |
| NF-e em "resultado incerto" com `CERTIFICATE_VERIFY_FAILED` | Python sem a raiz ICP-Brasil da SEFAZ-MS | `gerar-cadeia-sefaz.ps1` |

Uma NF-e bloqueada antes de assinar pode ser descartada, sem efeito fiscal. Em "resultado incerto", a Central consulta
pela chave; se a SEFAZ responder 217 (não consta), um admin usa "Reenviar o mesmo XML" (mesmo número e chave).
Depois de mudar o `.env`, reinicie a API e o worker. Para rodar a conferência à mão:
```powershell
C:\CTPrice\Ferramentas\central-fiscal-ctprice\.venv\Scripts\python.exe C:\CTPrice\Ferramentas\central-fiscal-ctprice\scripts\migracao\verificar_transmissao.py
```

### 4. Servidor novo: conferir (ainda com o DNS no servidor antigo)
- `http://127.0.0.1:8000/api/health` responde `{"ok":true,...}`.
- A conferência do passo 9 do instalador termina com "Tudo certo para transmitir" (sem AVISOS).
- No navegador **do servidor novo**, em `http://127.0.0.1:8000`, entre e confira:
  - emissores e certificados (Cadastros › Emissores);
  - programações;
  - notas emitidas e o download de XML/DANFE.
- Testes automatizados, opcionais (precisam de um banco de teste separado):
  `TEST_DATABASE_URL=... ..\.venv\Scripts\python.exe -m pytest tests -q`, rodado em `backend`.
- **Não aprove nem emita nada aqui.**

### 5. Servidor novo: preparar o HTTPS
O certificado do Let's Encrypt só sai quando o domínio já aponta para o servidor novo. Por isso o HTTPS é publicado no passo 6.
Antes disso, deixe pronto: Apache instalado como serviço, portas 80/443 liberadas e `C:\CTPrice\win-acme\wacs.exe` no lugar.

### 6. Dia da troca (fora dos dias 19 e 20 de emissão)
1. Avise o outro sistema para **não enviar comandos** durante a troca (cerca de 30 minutos).
2. **Servidor antigo**: congelar e gerar o pacote final.
   ```powershell
   powershell -ExecutionPolicy Bypass -File C:\CTPrice\Ferramentas\central-fiscal-ctprice\scripts\migracao\exportar-pacote.ps1
   ```
   O script recusa se houver nota em andamento. Se der certo, worker e API ficam **parados e desativados** e o backup diário fica pausado.
3. **Servidor antigo**: pause a tarefa agendada "Revisão diária do painel de Notas Fiscais" no app do Claude
   (Scheduled › tarefa › desligar). Pare também o atualizador do DuckDNS, se houver um aqui.
4. **Servidor novo**: rode de novo `instalar-servidor-novo.ps1 -Pacote <zip final>`. Ele substitui o banco do ensaio pelo banco final.
5. **DNS**: no painel do DuckDNS, aponte `ctprice-nfse.duckdns.org` para o IP público do servidor novo.
   Esse passo é feito pela pessoa. O token do DuckDNS não deve ser colado em chat.
6. **Servidor novo**: publicar o HTTPS (pede MFA ativo para todos os usuários).
   ```powershell
   powershell -ExecutionPolicy Bypass -File C:\CTPrice\Ferramentas\central-fiscal-ctprice\scripts\migracao\publicar-https.ps1 -Dominio ctprice-nfse.duckdns.org -IpPublico <IP do servidor novo>
   ```
7. **Servidor novo**: ligar o worker, só agora. Antes, rode `verificar_transmissao.py` e resolva qualquer AVISO.
   ```powershell
   & C:\CTPrice\bin\nssm.exe set CTPriceNFSeWorker AppEnvironmentExtra STORAGE_DIR=C:\CTPrice\Ferramentas\central-fiscal-ctprice\storage XSD_DIR=C:\CTPrice\Ferramentas\central-fiscal-ctprice\xsd FRONTEND_DIST=C:\CTPrice\Ferramentas\central-fiscal-ctprice\frontend\dist PYTHONUTF8=1 PYTHONUNBUFFERED=1
   Set-Service CTPriceNFSeWorker -StartupType Automatic
   Start-Service CTPriceNFSeWorker
   ```
   Confira: o Painel da Central não mostra o alerta de worker parado; `https://ctprice-nfse.duckdns.org/api/health` responde.
8. **Servidor novo**: recrie as tarefas que existiam no antigo:
   - backup diário: copie `C:\CTPrice\bin\backup.ps1` e agende às 02:00;
   - a tarefa do Claude "Revisão diária do painel de Notas Fiscais", às 06:30, com o mesmo texto.
     O texto está no app do servidor antigo, em Scheduled.
   Depois, uma vez, clique em "Run now" na tarefa, para liberar as permissões.
9. Avise o outro sistema que pode voltar a enviar. Ele não precisa mudar nada: endereço e chave de automação são os mesmos.

### 7. Voltar atrás (se algo falhar antes do worker novo emitir)
- No servidor novo, pare e desative worker e API.
- No servidor antigo:
  ```powershell
  Set-Service CTPriceNFSeAPI,CTPriceNFSeWorker -StartupType Automatic; Start-Service CTPriceNFSeAPI,CTPriceNFSeWorker
  ```
- Volte o DNS para o IP antigo.

Depois que o servidor novo emitiu qualquer nota, **não volte** para o banco antigo: ele não conhece essas notas.
Nesse caso, a volta é um novo pacote, gerado no servidor novo.

### 8. Limpeza (depois de alguns dias funcionando)
- Apague os pacotes `central-migracao-*.zip` das duas máquinas e de onde passaram (pendrive, `\\tsclient`).
- Mantenha o servidor antigo desligado ou com os serviços desativados até ter certeza. Só então o desmonte.

## Fora da Central (decidir à parte)
Este servidor também roda:
- o Agente Revisor Fiscal (porta 8765, VPN 10.8.0.1);
- o sistema `ctprice_auditor` no Laragon;
- o backup próprio do `ctprice_auditor`.

Este roteiro não move esses sistemas.
