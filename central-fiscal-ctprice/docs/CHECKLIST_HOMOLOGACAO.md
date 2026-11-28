# Checklist de homologação e liberação para produção

Cada modelo tem aceite **individual**. Parte 1: NFS-e Nacional. Parte 2: NF-e/NFC-e MS.

## Parte 1 — NFS-e Nacional (Produção Restrita)

> Nenhuma nota real deve ser emitida antes da etapa D aprovada e assinada pelo responsável.

## A. Pré-requisitos documentais
- [ ] Baixar o pacote vigente de XSD (DPS, NFS-e, eventos, tipos) e notas técnicas em gov.br/nfse; registrar versão e data em `docs/REFERENCIAS_OFICIAIS.md`.
- [ ] Conferir no Swagger da produção restrita: URLs, `POST /nfse`, consulta por Id da DPS, obtenção da NFS-e, eventos, DANFSe (ADN) — ajustar `.env`/código se divergir.
- [ ] Conferir algoritmos de assinatura/canonicalização e o formato do Id da DPS.
- [ ] Conferir os 17 itens da tabela de pendências de `REFERENCIAS_OFICIAIS.md` e mapear retenções e IBS/CBS conforme o leiaute.
- [ ] Confirmar com o município de cada emissor: adesão ao Emissor Nacional, emissão via API, parâmetros municipais (alíquotas, códigos, retenções, regimes especiais) para a competência.

## B. Configuração do servidor de homologação
- [ ] Servidor dedicado com HTTPS, `APP_ENV=homologacao`, `COOKIE_SECURE=true`, backups agendados.
- [ ] Copiar XSD para `XSD_DIR` (nome principal em `XSD_ARQUIVO_DPS`) — o painel **Administração › Sistema** deve mostrar "XSD carregado".
- [ ] `NFSE_HOMOLOGACAO_HABILITADA=true`; `NFSE_PRODUCAO_HABILITADA=false`.
- [ ] Emissor de teste: ambiente **Homologação**, marcar "emissão via API confirmada", série de DPS **exclusiva de testes**.
- [ ] Certificado A1 do emissor enviado pela tela (o operador faz o upload localmente; nunca por chat/e-mail).

## C. Roteiro de testes (registrar evidências: Id DPS, chave, prints, XML)
- [ ] Teste externo opt-in: `NFSE_TESTE_EXTERNO=1 pytest tests/test_externo_homologacao.py -s` com uma DPS de teste.
- [ ] Emissão avulsa → aprovação → autorização; XML da NFS-e baixado e conferido.
- [ ] DANFSe oficial baixado do ADN (ou registrar indisponibilidade).
- [ ] Programação automática com horário próximo → emitida pelo worker sem intervenção.
- [ ] Programação com aprovação → aprovada em lote.
- [ ] Rejeição proposital (ex.: código inválido) → situação *Rejeitada*, sem reenvio.
- [ ] Simular queda (parar o worker durante transmissão) → *Resultado incerto* → consulta → autorizada **sem nova numeração**.
- [ ] Cancelamento por evento → *Cancelada*; XML do evento armazenado.
- [ ] Certificado vencido/errado → bloqueio.
- [ ] E-mail com SMTP real (assunto [HOMOLOGAÇÃO]) entregue uma única vez.
- [ ] Importação da carteira real (sem emitir) e conferência da prévia mensal.
- [ ] Relatórios e ZIP conferidos com o portal.
- [ ] Restauração de backup testada.

## D. Aceite e liberação para produção
- [ ] Aceite **fiscal** (códigos, alíquotas, retenções, IBS/CBS, textos) — nome, data, assinatura: ____________
- [ ] Aceite **técnico** (testes C, segurança, monitoramento, backups) — nome, data, assinatura: ____________
- [ ] Série de produção definida por emissor e numeração inicial conferida.
- [ ] `APP_ENV=producao`, `NFSE_PRODUCAO_HABILITADA=true` (alteração registrada).
- [ ] Administrador autoriza **cada emissor** (digitando o CNPJ) e **cada programação**.
- [ ] Primeira emissão de produção acompanhada manualmente (modo *com aprovação*).
- [ ] Plano de rollback conhecido pela equipe (manual, seção 8).


## Parte 2 — NF-e (55) e NFC-e (65) — SEFAZ-MS

### E. Pré-requisitos
- [ ] Baixar o pacote de liberação (PL) vigente do Portal NF-e, copiar para `xsd/` e rodar `python -m app.cli registrar-xsd 55 "<PL>" "<fonte e data>"` (e para 65).
- [ ] Conferir em `backend/app/fiscal/webservices.json` as URLs de homologação/produção da SEFAZ-MS (NF-e e NFC-e), do Ambiente Nacional (distribuição) e as URLs de QR Code/consulta da NFC-e.
- [ ] Conferir os 14 itens da seção NF-e de `REFERENCIAS_OFICIAIS.md` (ordem de tags, algoritmos, cStat, eventos, QR Code, contingência).
- [ ] Credenciamento do emissor na SEFAZ-MS como emissor de NF-e e/ou NFC-e; obter CSC e ID do CSC (NFC-e) no portal.
- [ ] Responsável fiscal cadastra e **aprova** as regras tributárias reais (as da demonstração são fictícias).

### F. Configuração
- [ ] `DFE_HOMOLOGACAO_HABILITADA=true`; `DFE_PRODUCAO_HABILITADA=false`.
- [ ] Emissor em **Homologação**, com IE, CRT, município (código e nome) e endereço completos.
- [ ] Cadastros › Emissores › Habilitações: modelo/ambiente homologação, série de teste, credenciamento confirmado, CSC (NFC-e), contingência se a UF permitir.
- [ ] Certificado A1 enviado pela tela.

### G. Roteiro (registrar chave, protocolo, cStat, data)
- [ ] NF-e de venda interna e interestadual autorizadas; procNFe conferido; DANFE impresso.
- [ ] NFC-e autorizada; QR Code lido por celular e consulta no portal MS.
- [ ] Rejeição proposital → *Rejeitada*, sem reenvio.
- [ ] `DFE_ENVIO_SINCRONO=false` → retorno assíncrono pelo recibo.
- [ ] Queda simulada após envio → *Resultado incerto* → consulta pela chave → autorizada, **sem novo número**.
- [ ] Cancelamento NF-e e NFC-e; CC-e NF-e (1ª e 2ª sequência).
- [ ] Inutilização de faixa; numeração seguinte pula a faixa.
- [ ] NFC-e em contingência offline (se autorizada pela UF) e posterior autorização.
- [ ] Importação de XML de compra real de homologação e devolução parcial com saldo.
- [ ] Distribuição DF-e (Ambiente Nacional) trazendo documentos destinados.
- [ ] Teste externo opt-in: `NFE_TESTE_EXTERNO=1 … pytest tests/test_externo_homologacao.py -s`.
- [ ] Registrar evidências em **Administração › Matriz de capacidades › Homologação** (superadministrador).

### H. Produção (por modelo e por emissor)
- [ ] Aceite fiscal e técnico assinados (nome, data): ____________
- [ ] `APP_ENV=producao`, `DFE_PRODUCAO_HABILITADA=true`.
- [ ] Superadministrador habilita a produção do modelo na matriz (digita `55/MS` ou `65/MS`).
- [ ] Administrador autoriza cada emissor (Habilitações › Produção, digitando o CNPJ) com a série de produção.
- [ ] Primeiras notas de produção acompanhadas; botão de **pausa geral** conhecido pela equipe.
