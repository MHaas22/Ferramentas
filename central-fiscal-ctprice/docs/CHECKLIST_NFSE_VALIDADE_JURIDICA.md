# Checklist — NFS-e Nacional com validade jurídica (Campo Grande/MS)

Situação em 28/11/2026. Escopo desta fase: **somente NFS-e Nacional**. NF-e, NFC-e, CT-e e MDF-e estão
desligados por configuração (`MODULOS_DFE_HABILITADOS=false`): somem da interface e a API responde 404.
O código continua no repositório para a próxima fase.

Uma NFS-e só tem validade jurídica quando é **autorizada pela SEFIN Nacional em produção** (`tpAmb=1`),
com DPS assinada pelo certificado ICP-Brasil do próprio prestador. Nota de produção restrita (`tpAmb=2`)
ou do simulador não tem valor fiscal.

Legenda: ✅ pronto e testado · 🟡 pronto, falta prova contra a SEFIN real · ⛔ depende do Michael/da empresa · ⬜ não feito

## 1. Pré-requisitos da empresa (dependem do Michael)

| Item | Situação | O que fazer |
|---|---|---|
| Campo Grande aderente ao Emissor Nacional e emissão via API liberada | ⛔ | Confirmar com a Prefeitura/ISS Campo Grande (ou no painel do Emissor Nacional) que o CNPJ pode emitir pela API da SEFIN Nacional. Depois marcar "emissão via API confirmada" no cadastro do emissor. Sem essa marca a Central não transmite. |
| Cadastro do contribuinte no Emissor Nacional (CNPJ, inscrição municipal, regime) | ⛔ | Conferir no portal nfse.gov.br que o CNPJ está ativo no município e que os dados batem com o cadastro de Emissores (IM, opção do Simples, regime de apuração). |
| Certificado A1 ICP-Brasil (e-CNPJ) válido | ⛔ | Enviar o .pfx **pela tela Cadastros › Emissores** (nunca pelo chat). A Central confere o CNPJ do certificado, a validade e guarda a senha criptografada. |
| Percentual do Simples (pTotTribSN) para ME/EPP | ⛔ | Informar no cadastro do emissor o percentual aproximado de tributos do Simples (Lei 12.741). Sem ele a emissão é bloqueada antes de numerar. |
| Código de tributação nacional (cTribNac) e alíquota de ISS de cada serviço | ⛔ | Cadastrar em Cadastros › Serviços. A Central não inventa código nem alíquota. Conferir com a contabilidade/legislação de Campo Grande. |
| Pacotes XSD oficiais no servidor | ⛔ | Baixar do gov.br/nfse e copiar para `xsd/nfse-producao-restrita/` (pacote 20261124) e `xsd/nfse-producao/` (pacote 20260209). Registrar com `python -m app.cli registrar-xsd`. Sem o XSD do ambiente a transmissão fica bloqueada. |

## 2. Geração e assinatura da DPS

| Item | Situação | Evidência / observação |
|---|---|---|
| Leiaute por ambiente | ✅ | Produção restrita usa o leiaute NT 009 (`finNFSe` e `indDest` em `infDPS`). Produção usa o pacote 20260209 (`finNFSe`, `cIndOp` e `indDest` dentro de `IBSCBS`). Os dois pacotes se declaram `1.01` mas um recusa a DPS do outro; testes `test_dps_leiaute_*` provam isso nos dois sentidos. |
| Correção do erro "serv not expected, expected indDest" | ✅ | `indDest` emitido logo após `toma` no leiaute NT 009. |
| Série da DPS "900" | ✅ | Valida nas cópias de referência dos dois pacotes. Série de 90000 a 99999 é recusada no cadastro (padrão do pacote 20261124). Ver pendência 7.1 sobre o pacote oficial de produção. |
| Assinatura XMLDSig | 🟡 | C14N exclusiva + RSA-SHA256, só o certificado final, sem prefixo `ds:`. Perfil tirado de provas de terceiros (não há manual oficial); falta a primeira autorização real na produção restrita. |
| Validação XSD antes e depois de assinar | ✅ | Obrigatória fora do simulador; DPS inválida não é transmitida. |
| Numeração da DPS (série + nDPS) | ✅ | Sequência por emissor, ambiente e série com trava no banco (sem duplicidade nem salto em concorrência). O número só é reservado depois que o cadastro passa na validação. |
| Id da DPS (45 posições) | ✅ | `DPS` + município (7) + tipo de inscrição (1) + CNPJ (14) + série (5) + número (15). |
| ME/EPP do Simples: `pTotTribSN` e `regApTribSN` | ✅ | Evita a rejeição E0712. |
| Ordem do grupo `cServ` | ✅ | Produção (20260209): cTribNac, cTribMun, xDescServ, cNBS. Produção restrita (NT 009): cTribNac, cTribMun, cNBS, xDescServ. Corrige "cNBS not expected, expected xDescServ"; teste nos dois leiautes. |
| Código municipal (cTribMun) com 3 dígitos | ✅ | Recusado no cadastro, na importação e na emissão quando não tem exatamente 3 dígitos. **Nunca é completado com zero**: "17" pode ser "017" ou outro código, quem decide é o contador. |
| Amarração cTribNac → NBS → cTribMun | ✅ | O cTribNac é a base. A NBS tem de estar no Anexo VIII para aquele cTribNac. O cTribMun tem de estar na lista oficial do município para aquele cTribNac, quando ela já foi consultada. Barrado no cadastro (422) e na emissão (antes de numerar a DPS). |
| Dados da obra (grupo `obra`) | ✅ | Obrigatórios em 13 códigos (E0370: 07.02, 07.04 a 07.08, 07.17, 07.19 e 14.14.03/04) e proibidos nos demais, salvo 99.01.01 (E0372). O CNO/CEI ou o CIB fica no perfil de serviço; uma obra por perfil. Obra identificada só por endereço não é suportada. |
| Regras por regime do emissor (MEI × Simples ME/EPP) | ✅ | MEI (opSimpNac 2): a DPS sai sem cTribMun (rejeição E0313, vista na produção em 28/11/2026) e sem regApTribSN. O cadastro de serviço de MEI recusa código municipal, e a NBS continua amarrada ao cTribNac. ME/EPP (opSimpNac 3): cTribMun amarrado à lista do município, regApTribSN e pTotTribSN obrigatórios. Um serviço de MEI gravado antes com código municipal emite sem ele. |
| Lista oficial de códigos municipais | 🟡 | Botão "Consultar códigos municipais no ADN" no cadastro de serviço. Usa a API oficial de Parâmetros Municipais com o certificado do emissor. Premissa: a API não lista códigos, só responde 200 (com a alíquota) ou 404 para cada código; por isso consultamos 000 e depois 001, 002… e paramos após 10 respostas 404 seguidas. A API não devolve o nome do desdobro. Falta a primeira consulta real em Campo Grande. |

## 3. Transmissão e retorno

| Item | Situação | Evidência / observação |
|---|---|---|
| Envio `POST /SefinNacional/nfse` (DPS gzip + base64) | 🟡 | Conferido contra o swagger publicado da SEFIN Nacional. Falta teste real. |
| Retorno incerto (timeout) sem emitir em duplicidade | ✅ | Consulta `GET /dps/{id}` antes de reenviar; testes de worker. |
| Guarda do XML da NFS-e autorizada | ✅ | XML da DPS e da NFS-e gravados uma única vez, com SHA-256 registrado. Não há rota de exclusão. |
| Ambientes travados | ✅ | Produção exige `APP_ENV=producao`, `NFSE_PRODUCAO_HABILITADA=true`, aprovação de administrador e confirmação no emissor. Hoje está **desligada**. |

## 4. DANFSe

| Item | Situação | Evidência / observação |
|---|---|---|
| DANFSe do ADN (`GET /danfse/{chave}`) | — | API suspensa em 03/08/2026 pela NT 008 v1.02; não é mais usada. |
| DANFSe gerado localmente (NT 008 v1.02) | 🟡 | `app/fiscal/danfse.py`: A4, página única, logomarca oficial, QR Code da Consulta Pública, blocos e frases da NT, marca d'água CANCELADA. Fonte Helvetica no lugar de Arial (mesmas métricas). Testes em `tests/test_danfse.py`. Falta conferir com uma nota real de produção. |
| E-mail ao tomador | 🟡 | Só pelo botão "Enviar por e-mail" (Michael, 28/11/2026), com XML, DANFSe e link da Consulta Pública. Depende do SMTP no `.env`. |

## 5. Eventos

| Item | Situação | Evidência / observação |
|---|---|---|
| Cancelamento (e101101) | 🟡 | Pedido de evento assinado e validado contra o XSD; envio em `POST /nfse/{chave}/eventos`. Falta teste real e conferir o prazo de cancelamento definido por Campo Grande. |
| Cancelamento por substituição (e105102) e DPS substituta (`subst`) | ⬜ | Não feito. Hoje, para corrigir uma nota, é preciso cancelar e emitir outra. |
| Consulta de eventos | ⬜ | Não feito (`GET /nfse/{chave}/eventos/...`). |

## 6. Tributos

| Item | Situação | Evidência / observação |
|---|---|---|
| ISSQN (tribISSQN, retenção, alíquota) | ✅ | Valores do perfil de serviço; nada é inferido. |
| Retenções federais (PIS/COFINS, CP, IRRF, CSLL) | ✅ | Grupo `tribFed` validado no XSD. A Central não calcula as alíquotas: vêm do cadastro. |
| IBS/CBS (Reforma Tributária) | 🟡 | Grupo `IBSCBS` gerado nos dois leiautes. No leiaute de produção, `cIndOp` é obrigatório e a Central bloqueia sem ele. Não envia grupos que a NT 009 descreve e o XSD de 24/11 ainda não traz (regime do Simples para IBS/CBS, notas de ajuste). Conferir com a contabilidade quando o grupo passa a ser obrigatório para cada caso. |
| Parâmetros municipais (`GET /ParametrosMunicipais`) | ⬜ | Não feito. Serviria para conferir alíquota e regras do município antes de emitir. |

## 7. Pendências que só o Michael resolve

1. ~~Pacote oficial de produção (20260209)~~ — resolvido em 28/11/2026. O pacote oficial escreve `TSSerieDPS` como
   `^0{0,4}\d{1,5}$`; em XSD as âncoras são literais e nenhuma série validava. A Central remove só o par `^…$` ao
   carregar o XSD, registra o ajuste em log e não altera o arquivo (teste
   `test_padrao_ancorado_do_pacote_de_producao_e_normalizado_na_carga`).
2. **Primeira emissão na produção restrita**: com o certificado A1 enviado pela tela, a emissão "via API confirmada"
   e `NFSE_HOMOLOGACAO_HABILITADA=true` no servidor, emitir uma nota de teste e me avisar. Esse é o teste que
   transforma os itens 🟡 em ✅.
3. **Data da troca de leiaute em produção.** Publicações de terceiros citam 01/12/2026 e 07/12/2026 para a NT 009
   em produção. Quando a SEFIN trocar, basta `NFSE_LEIAUTE_PRODUCAO=nt009` e o pacote novo em `xsd/nfse-producao/`.
4. **Liberação de produção**: só com sua aprovação explícita, depois da homologação.

## 8. Pré-validação pelas regras do Anexo I (v1.01, 09/02/2026)

O código fica em `backend/app/fiscal/regras_dps.py`, e os trechos copiados da planilha estão em `docs/referencias/anexo_i_v1.01_regras_dps_trechos.md`. A nota é barrada antes de numerar, e a mensagem diz o que corrigir e onde.

| Regime | Regras verificadas localmente |
|---|---|
| MEI | E0313 (sem cTribMun), E0162 (sem regApTribSN), E0174 (regime especial "Nenhum"), E0583 (sem ISS retido), E0600 (sem alíquota: a DPS não envia), E0676 (sem tributos federais), E0710 (sem pTotTribSN) |
| Simples ME/EPP | E0166 (regApTribSN obrigatório), E0175 (regime especial "Nenhum" com apuração pelo SN), E0712 (pTotTribSN em vez de indTotTrib), E0625/E0631/E0635 (alíquota não permitida: a DPS não envia), E0621/E0628/E0640 (alíquota obrigatória) |
| Não optante | E0713 (exige o total de tributos por esfera, que a Central ainda não envia: emissão bloqueada), E0617/E0619 (alíquota) |
| Qualquer regime | E0080 (CNPJ do emissor), E0148 (e-mail), E0588 (regime especial sem retenção), E0580/E0602 (imunidade, exportação e não incidência sem retenção nem alíquota), E0532 (99.01.01 com não incidência), E0120 (IM só quando marcada no emissor) |
| Tomador | E0188 (CNPJ), CPF com dígito verificador inválido (o código da rejeição não aparece nos trechos extraídos), E0235 (endereço para CNPJ), E0204/E0237 (retenção exige documento e endereço), E0233 (nome do tomador do exterior) |

**Correções automáticas ao reprocessar:** retirar a retenção do ISS e as retenções federais do serviço de MEI, além das correções que já existiam (NBS e código municipal com resposta única, código 000, código municipal de MEI e IM com E0120).

**Ficam com a SEFIN**, porque dependem de cadastros dela:
- E0041: município do MEI no CNPJ;
- E0116, E0228 e E0231: IM no CNC;
- E0160: opção pelo Simples no cadastro do Simples Nacional;
- E0207: CPF no cadastro da Receita;
- E0312 e E0314: parametrização municipal (o botão do ADN ajuda);
- E0536, E0537 e E0541: benefício municipal (a Central não envia).

**Premissa:** o convênio do município está "Ativo" (`NFSE_CONVENIO_MUNICIPAL_ATIVO=true`). Isso decide as regras de alíquota.
