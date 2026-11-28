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
| DANFSe oficial (PDF do ADN `GET /danfse/{chave}`) | 🟡 | Baixado após a autorização e enviado por e-mail ao tomador. Falta teste real. |
| DANFSe gerado localmente (NT 008) | ⬜ | Não feito. Só é necessário se o ADN não devolver o PDF. A NFS-e vale pelo XML autorizado; o DANFSe é só a representação. |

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

1. **Pacote oficial de produção (20260209).** A cópia de referência usada nos testes veio de um projeto público
   (`OwnerPro-Software/nfsen-php-sdk`, commit 1a1d4ad) e nela a série "900" é aceita (`0{0,4}\d{1,5}`). Se o
   pacote oficial instalado na sua máquina recusar "900", envie o arquivo `tiposSimples_v1.01.xsd` desse pacote
   (é público, não contém segredo) para eu alinhar a cópia de referência.
2. **Primeira emissão na produção restrita**: com o certificado A1 enviado pela tela, a emissão "via API confirmada"
   e `NFSE_HOMOLOGACAO_HABILITADA=true` no servidor, emitir uma nota de teste e me avisar. Esse é o teste que
   transforma os itens 🟡 em ✅.
3. **Data da troca de leiaute em produção.** Publicações de terceiros citam 01/12/2026 e 07/12/2026 para a NT 009
   em produção. Quando a SEFIN trocar, basta `NFSE_LEIAUTE_PRODUCAO=nt009` e o pacote novo em `xsd/nfse-producao/`.
4. **Liberação de produção**: só com sua aprovação explícita, depois da homologação.
