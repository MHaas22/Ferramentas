# Manual do operador — CT Price · Central de Documentos Fiscais Eletrônicos

Módulos ativos: **NFS-e Nacional** (com carteira recorrente), **NF-e** e **NFC-e** de Mato Grosso do Sul. Os demais modelos aparecem na matriz de capacidades como não implementados e estão bloqueados.

## 1. Perfis de acesso

| Perfil | Pode |
|---|---|
| **Administrador** | Tudo do fiscal + emissores, certificados, autorização de produção, usuários, auditoria |
| **Fiscal** | Tomadores, serviços, programações, importação, aprovar/descartar/reprocessar emissões, cancelar NFS-e (fora da produção) |
| **Consulta** | Somente leitura e downloads |

Ative o MFA em **Administração › Minha conta**.

## 2. Primeiro uso (ordem recomendada)

1. **Cadastros › Emissores** — CNPJ, município IBGE, IM, regime (opSimpNac etc.), série da DPS. Comece em **Simulado**.
2. **Cadastros › Serviços** — descrição, código de tributação nacional (6 dígitos), municipal, NBS, alíquota, retenção. Peça ao responsável fiscal para **marcar como revisado**.
3. **Cadastros › Tomadores** — manual ou via **Importar planilha** (`modelos/modelo_clientes.xlsx`).
4. **Recorrências › Programações** — valor, dia, horário (Campo Grande), competência (atual/anterior), modo (aprovação/automática).
5. **Recorrências › Prévia do mês** — confira o que será emitido.

## 3. Como a emissão automática funciona

- O **worker** roda no servidor a cada minuto. Quando chega a data/hora de uma programação **ativa**, ele cria uma emissão na fila (uma só por programação e competência — duplicidade é impossível).
- Modo **automática**: segue direto para transmissão. Modo **com aprovação**: aguarda alguém aprovar em **Emissões › Fila › Para aprovar** (é possível aprovar em lote).
- **Atrasos**: se o servidor ficou parado e a data passou (mais de 6 h, configurável), a emissão entra como *aguardando aprovação* (ou *bloqueada*, conforme a política da programação). Meses anteriores **nunca** são emitidos automaticamente — use **Gerar competência específica** (sempre exige aprovação).
- **Dia 29/30/31** em meses curtos: usa o último dia do mês. Por padrão emite inclusive em fins de semana e feriados; a programação pode **antecipar** (sem sair do mês: sem dia útil antes, vai para o primeiro dia útil) ou **postergar** para dia útil (feriados extras em **Cadastros › Feriados**).
- **Exceção de uma competência**: ícone de calendário na programação — pular o mês, mudar valor, dia ou texto **sem alterar o contrato**.
- **Reajuste**: ícone de cédula — novo valor a partir de uma competência (histórico preservado).

## 4. Situações da fila

| Situação | Significado | O que fazer |
|---|---|---|
| Rascunho | Avulsa ainda não enviada | Enviar para aprovação |
| Aguardando aprovação | Requer conferência | Abrir, conferir e **Aprovar** (ou **Descartar**) |
| Pendente / Transmitindo | Na fila do worker | Aguardar |
| **Resultado incerto** | Timeout/queda depois do envio | O sistema **consulta a situação pelo Id da DPS** antes de qualquer reenvio. Aguarde |
| **Bloqueada** | Cadastro incompleto, certificado vencido, trava de ambiente, hash divergente ou consulta sem certeza | Leia o motivo. Corrija o cadastro e **Reprocessar**. Se já existe DPS assinada e o portal confirma que ela **não** foi registrada, o administrador pode **Reenviar a mesma DPS** (nunca gera outro número) |
| Rejeitada | O Sistema Nacional recusou | Ver código/mensagem. **Não é reenviada automaticamente**. Corrija e crie nova emissão. Exceção: E0014 (número da DPS já usado fora da Central) é corrigido sozinho; se já houver nota do mesmo tomador na competência, espera aprovação |
| Autorizada | NFS-e emitida | XML disponível; e-mail enviado ao tomador |
| Cancelada | Evento de cancelamento registrado, ou descarte local antes de transmitir | — |

**Descartar ≠ cancelar.** Descartar só vale para o que nunca foi transmitido e não tem efeito fiscal. NFS-e autorizada só é cancelada por **evento fiscal** (botão *Cancelar NFS-e*, com motivo), sujeito às regras/prazos do município.

**Nota sem tomador informado.** Em *Nova emissão › Avulsa*, escolha **Tomador não informado**. A NFS-e sai sem os dados do tomador. Vale só para o Emissor Nacional e não pode ter ISS retido.

**Pedidos recebidos (link).** Quem precisa de nota abre `/pedir-nota`, informa o CNPJ da empresa e preenche o pedido. Nada é emitido pelo link.

- **Empresas**: todas as ativas já podem pedir. Em *NFS-e · NF-e › Pedidos recebidos › Link para pedir nota*, o administrador copia o link e bloqueia ou libera cada empresa.
- **Quem pede não é identificado**: o CNPJ é público. Na dúvida, fale com a empresa antes de autorizar. A página não mostra clientes cadastrados nem pedidos de outras pessoas; quem pediu acompanha só pelo aparelho que usou.
- **Empresa não liberada** (sem cadastro ou bloqueada): a pessoa solicita a liberação e já preenche a nota. O pedido fica em *Empresas a liberar*. O administrador cadastra a empresa, se preciso, e clica em **Liberar empresa**: os pedidos dela passam para *Aguardando*, onde seguem a conferência normal. **Recusar** encerra o pedido com o motivo.
- **Base do HUB**: só empresa que está na base do HUB do escritório pode pedir a liberação ou ser cadastrada como emissora (tela, planilha ou link). A base é a lista de empresas do painel, copiada com `python -m app.cli hub-empresas ARQ`. Empresa nova no HUB só vale aqui depois dessa cópia.
- **Conferir**: escolha ou corrija serviço, valor, competência e descrição. **Autorizar emissão** cria a nota e já a aprova. Se faltar algo no cadastro, nada é criado e o pedido continua aberto.
- **Na tela Painel**: o bloco *Pedidos recebidos pelo link* mostra quantos esperam por vocês. Clique em **Ver a lista** para abrir a janela com os pedidos de cada situação.
- **Não muda o painel de emissão mensal**: a nota do link não grava nada nele e não substitui a nota mensal dele. Se as duas tiverem o mesmo cliente, mês e valor, a do painel espera aprovação, com o aviso de possível nota em dobro.
- **Devolver**: escreva o motivo. Ele aparece na página do link, no aparelho de quem pediu; a Central não envia mensagem.
- Nota ou pedido igual (mesmo cliente, mês e valor) aparece como aviso e exige confirmação. Notas emitidas fora da Central não entram nessa conferência.

## 5. Documentos e e-mail

- Downloads: XML da DPS assinada, XML da NFS-e e **DANFSe (PDF)**, gerado pela Central a partir do XML da NFS-e (NT 008/2026).
- **Ver nota**: abre a nota dentro da Central, na lista da fila, no detalhe e em Relatórios. O PDF fica guardado no servidor junto do XML assim que a nota é autorizada; na cancelada, é refeito com a marca CANCELADA.
- **Link da nota** (`/nota/<chave de acesso>`): mostra a nota (NFS-e ou NF-e) na tela, com o botão **Baixar PDF**, sem login. Quem recebe o link vê os dados daquela nota; encaminhe só a quem pode vê-los.
- E-mail: enviado uma única vez após a autorização, com o XML (e o DANFSe oficial, se houver). Em simulação/homologação o assunto traz **[SIMULAÇÃO]/[HOMOLOGAÇÃO]**. Falhas aparecem no detalhe da emissão; *Reenviar e-mail* não reenvia o que já foi entregue.
- **Relatórios**: filtros por emissor, competência, cliente, situação e ambiente; totais separados (autorizado × cancelado × pendente × rejeitado); exportação Excel/CSV; ZIP dos XML.

## 6. Certificado digital A1

Administrador: **Emissores › ícone de certificado**. O arquivo e a senha são criptografados no servidor; o sistema confere validade e se o CNPJ do certificado pertence ao emissor (mesma raiz). O painel avisa 30 dias antes do vencimento; com certificado vencido as emissões ficam **bloqueadas** sem consumir numeração.

## 7. Homologação e produção (NFS-e)

Siga o [checklist de homologação](CHECKLIST_HOMOLOGACAO.md). NFS-e: `APP_ENV=producao`, `NFSE_PRODUCAO_HABILITADA=true`, autorização do emissor e de cada programação. NF-e/NFC-e: `APP_ENV=producao`, `DFE_PRODUCAO_HABILITADA=true`, homologação comprovada e produção habilitada na matriz, e autorização do emissor por modelo.

## 8. NF-e e NFC-e (Mato Grosso do Sul)

**Antes de emitir:** emissor com IE, CRT, município (código e nome) e endereço; produtos (NCM, unidade, origem); destinatários com indicador de IE; **regras fiscais aprovadas** (Cadastros › Regras fiscais). Sem regra aprovada e vigente, ou com duas regras igualmente específicas, o documento fica bloqueado — o sistema nunca presume alíquota.

**Fluxo:** NF-e / NFC-e › Nova → *Criar rascunho e calcular* (mostra CFOP e a trilha de cálculo por item) → *Enviar para aprovação* → *Aprovar* → o worker numera, assina, valida e transmite.

| Situação | O que fazer |
|---|---|
| Aguardando retorno | Lote assíncrono: o worker consulta o recibo sozinho |
| Resultado incerto | O worker consulta pela chave antes de qualquer reenvio. Se continuar sem certeza → *Bloqueada*; confira no portal e só então o administrador usa *Reenviar o mesmo XML* |
| Rejeitada | Não é reenviada. Corrija cadastro/regra e crie novo documento; o número rejeitado pode ser **inutilizado** |
| Denegada | Uso denegado pela SEFAZ: o número fica consumido |
| Contingência offline (NFC-e) | Emitida offline (tpEmis 9) com DANFCE impresso; o worker transmite quando a SEFAZ voltar |

**Eventos:** *Cancelar* (justificativa 15–255) e *Carta de correção* (somente NF-e, até 20). A CC-e não corrige valores, impostos, quantidades, partes nem data.
**Inutilização:** NF-e / NFC-e › Inutilização. A faixa não pode conter número transmitido; a numeração seguinte pula a faixa automaticamente.
**Contingência:** só NFC-e, com autorização na habilitação do emissor e documento ainda não preparado. Nunca use para contornar um envio incerto.
**XML recebidos e devolução:** importe o procNFe da compra (ou aguarde a distribuição DF-e automática) → abra → informe quantidades (limitadas ao saldo) e o CFOP → o espelho de devolução nasce com impostos proporcionais e **exige revisão fiscal** antes da aprovação.
**DANFE/DANFCE:** gerados do XML armazenado (HTML imprimível). O documento fiscal é o XML autorizado.

## 9. Matriz de capacidades e habilitações

- **Administração › Matriz de capacidades**: situação de cada modelo/UF (adaptador, testes, homologação, produção, fonte, pendência). Somente o superadministrador registra homologação (com evidências) e habilita produção do modelo.
- **Cadastros › Emissores › Habilitações**: por emissor/modelo/ambiente — série, credenciamento, CSC (não é exibido depois de salvo), contingência e autorização de produção (digitando o CNPJ).
- **Pausa geral** (Administração › Sistema): qualquer administrador pausa todas as transmissões, eventos e inutilizações; somente o superadministrador retoma. Documentos autorizados não são alterados.

## 10. Rollback

| Situação | Ação | Efeito |
|---|---|---|
| Pausar tudo imediatamente | **Pausa geral** na tela (Administração › Sistema), ou `WORKER_PAUSADO=true` e reiniciar o worker, ou `docker compose stop worker` / `systemctl stop ctprice-worker` / `nssm stop CTPriceNFSeWorker` | Nada novo é transmitido; documentos autorizados ficam intactos; ao religar, os jobs vencidos são recuperados **sem duplicar** |
| Tirar um emissor da produção | Emissores › cadeado › **Desativar produção** | Volta para homologação; jobs de produção pendentes ficam bloqueados (ambiente divergente) |
| Desligar produção no servidor | `NFSE_PRODUCAO_HABILITADA=false` | Toda transmissão de produção é bloqueada |
| Voltar versão do software | Reimplantar a imagem/tag anterior; migrações de banco só "para frente" (faça backup antes) | — |

## 11. Backup e restauração

```bash
echo 'senha-forte-do-backup' > /root/.ctprice-backup-pass && chmod 600 /root/.ctprice-backup-pass
BACKUP_SENHA_ARQUIVO=/root/.ctprice-backup-pass ./scripts/backup.sh /backups      # agende diariamente (cron)
# Teste de restauração (em banco VAZIO de teste):
BACKUP_SENHA_ARQUIVO=... DATABASE_URL_PG=postgresql://.../ctprice_restore STORAGE_DIR=/tmp/restore ./scripts/restaurar.sh /backups/arquivo.enc
DATABASE_URL=postgresql+psycopg://.../ctprice_restore STORAGE_DIR=/tmp/restore python -m app.cli verificar-hashes
```
Guarde também, em local separado e seguro, a **MASTER_KEY** (sem ela os certificados salvos não podem ser lidos).

## 12. Monitoramento

- `GET /api/health` (API e banco) e `python -m app.cli saude` (worker deu sinal nos últimos 5 min) — use em um monitor externo.
- O **Painel** mostra: worker sem sinal, fila parada (>15 min), bloqueadas/incertas/rejeitadas, certificados vencendo e e-mails com falha.
- **Administração › Auditoria**: quem fez o quê e quando.
