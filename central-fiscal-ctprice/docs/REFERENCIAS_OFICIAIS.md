# Referências oficiais — registro e pendências de verificação

## Conferência de 28/11/2026

### Atualização (tarde) — prioridade NFS-e

| Item | Fonte | Resultado |
|---|---|---|
| Leiaute da DPS em homologação | Portal gov.br › Documentação Técnica (Homologação/testes): `esquemas-xsd-producao-restrita-20261124.zip` (NT 009 v1.01) | **Corrigido**: `indDest` agora é filho obrigatório de `infDPS` (após `toma`), não do grupo IBSCBS. A DPS valida contra o XSD de 24/11 |
| Série da DPS | `TSSerieDPS` do XSD de 24/11 | Séries 90000–99999 passam a ser recusadas: bloqueado no cadastro |
| ME/EPP do Simples Nacional | Teste empírico citado abaixo (E0712) | `indTotTrib` é rejeitado para opSimpNac=3: a DPS passa a levar `pTotTribSN` (novo campo do emissor, informado pelo contador) e `regApTribSN` passa a ser exigido |
| Data do novo leiaute em produção | t3wv/nfse PR #76 e comunicado CGNFS-e de 29/10/2026 | Produção passa a exigir o leiaute NT 009 em **01/12/2026** (releases 1 a 3) — confirmar no portal |
| DANFSe e parâmetros municipais | Swagger SEFIN | Parâmetros municipais no ADN (`/parametrizacao`). A API `/danfse/{chave}` foi suspensa em 03/08/2026 (NT 008 v1.02): o DANFSe é gerado pela Central |


Desta vez parte das fontes oficiais pôde ser lida (por serviço de leitura de páginas; o servidor de desenvolvimento
continua sem acesso direto aos portais). Resultado:

| Item | Fonte consultada | Resultado |
|---|---|---|
| Pacote XSD NFS-e vigente | gov.br/nfse › Documentação Atual (atualizada em 25/11/2026) | Produção: `esquemas-xsd-v1.01-20260209.zip` (DPS **v1.01**). Produção restrita tem pacote mais novo (RTC v1.02, 20/10/2026) |
| Leiaute da DPS | XSD DPS v1.01 (cópia de referência em `xsd/referencia/nfse`) | **Corrigido**: `finNFSe` obrigatório; `cNBS` antes de `xDescServ`; `pAliq` depois de `tpRetISSQN`; `versao="1.01"`. Retenções federais (`tribFed`) e grupo `IBSCBS` agora serializados quando cadastrados |
| Pedido de evento NFS-e | XSD pedRegEvento v1.01 | **Corrigido**: Id = "PRE" + chave (50) + tipo do evento (6), sem `nPedRegEvento`; `versao="1.01"` |
| Rotas da API SEFIN | Manual de Contribuintes – API Emissor Público v1.0 (17/03/2025) | **Confirmadas**: `POST /nfse`, `GET /nfse/{chave}`, `GET/HEAD /dps/{id}`, `POST/GET /nfse/{chave}/eventos`. Há também `GET /parametros_municipais/...` (ainda não usado) |
| URL base SEFIN produção restrita | Swagger oficial da SEFIN (cópia em OwnerPro-Software/nfsen-php-sdk): `basePath /SefinNacional/`; integrações que emitem na produção restrita usam `https://sefin.producaorestrita.nfse.gov.br/SefinNacional` | **Ajustado** em 28/11: padrão `.../SefinNacional` (o `/API/SefinNacional` do portal é o caminho da página de documentação). Confirmar no 1º envio |
| Perfil de assinatura NFS-e | Teste empírico na produção restrita (github.com/cassao29/nfse-br, `PRODREST_EMPIRICAL_PROBE.md`, 14/10/2026, validador SefinNacional_1.6.0) | **Corrigido**: C14N **exclusiva** é obrigatória (a inclusiva, que usávamos, é rejeitada com E0714); RSA-SHA256/SHA-256; transforms enveloped + exc-c14n; KeyInfo só com o certificado final; Signature sem prefixo, após infDPS/infPedReg. Não há manual oficial que descreva isso |
| DANFSe | NT 008 SE/CGNFS-e v1.02 (14/07/2026), https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/rtc/nt-008-se-cgnfse-danfse-20260714-v1-02.pdf (texto em `docs/referencias/nt_008_v1.02_danfse.md`) | Implementado em `app/fiscal/danfse.py`. Logomarca oficial em `app/fiscal/dados/logo-nfse-horizontal.png` (SHA-256 ab57fa34…ac1063, "Logo - NFS-e - Horizontal.png" do gov.br) |
| Pacote NF-e/NFC-e vigente | Portal NF-e (via nfelib) | PL_010f (31/08/2026). NF-e e NFC-e geradas **validam** contra ele (`tests/test_xsd_referencia.py`) |
| QR Code NFC-e offline | XSD PL_010f | **Corrigido**: DigestValue em hexadecimal = caracteres base64 convertidos (56 dígitos), não o resumo binário (40) |
| QR Code v3 | XSD PL_010f | O XSD já aceita v3 (online sem CSC; offline com assinatura). Continua **bloqueado** até MS exigir/confirmar |
| URLs NF-e 55 MS (homologação e produção) e Ambiente Nacional | Portal NF-e › Relação de Serviços Web (www e hom) | **Confirmadas** — iguais às de `webservices.json` |
| URLs NFC-e 65 MS e QR Code | sefaz.ms.gov.br › NFC-e › Lista de Webservices | `NFeAutorizacao4` (hom/prod) e `urlQRCode` **confirmados**; demais serviços seguem o mesmo caminho (conferir na mesma página) |
| Contingência NF-e MS | Portal NF-e | MS usa **SVC-RS** (não implementada) |

Os hashes das cópias de referência estão em `xsd/referencia/SHA256SUMS`; elas **não** substituem o pacote oficial baixado
pelo operador para `XSD_DIR` (sem ele a transmissão continua bloqueada).


### Atualização (noite) — códigos municipais

- **API de Parâmetros Municipais do ADN** (oficial, exige mTLS com o certificado do contribuinte):
  `GET {ADN}/parametrizacao/{cMun}/{NN.NN.NN.CCC}/{AAAA-MM-DD}/aliquota`. Responde 200 com
  `{"aliquotas": {"NN.NN.NN.CCC": [{"Aliq": 5.00, ...}]}}` quando o município administra o código (Aliq em
  percentual) e 404 quando não administra. `CCC = 000` significa sem desdobro municipal.
  Forma da chamada e da resposta conferidas em implementação de terceiros (github.com/edusouza/nfse-emissor-go,
  PR #32, docs/convenio-municipal.md); **falta confirmar com a primeira consulta real** em Campo Grande.
- Rejeições relacionadas: E0314 (cTribMun não existe para o município) e E0312 (código nacional não administrado
  sem desdobro).
- Lista de terceiros (buscadorncm.com.br/iss/ms/campo-grande) diz que Campo Grande tem 2050 códigos; não foi usada
  como fonte porque não é oficial e recusou o acesso automatizado.

---

## Situação da verificação (24/11/2026)

O ambiente em que este código foi desenvolvido **não tinha acesso aos sites gov.br/nfse.gov.br** (bloqueio de rede — HTTP 403 no proxy). Portanto **não foi possível baixar nem conferir** a documentação técnica, os XSD, o Swagger nem as notas técnicas vigentes nesta data.

Tudo o que depende do leiaute oficial foi implementado a partir do conhecimento disponível até jun/2026 e está **marcado como "a confirmar"**. Para impedir que um eventual desvio chegue ao governo:

1. Fora do ambiente simulado, a transmissão é **bloqueada** se os XSD oficiais não estiverem em `XSD_DIR`.
2. A DPS é validada contra o XSD **antes** (ignorando apenas a ausência de `Signature`) e **depois** da assinatura; qualquer erro bloqueia o job sem consumir o número.
3. Os endereços da API ficam no `.env` (não no código).

## Fontes a consultar (do CLAUDE.md)

| Fonte | URL | Versão / data conferida | Responsável |
|---|---|---|---|
| Documentação técnica atual | https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica/documentacao-atual | _preencher_ | |
| Emissor Nacional (portal) | https://www.nfse.gov.br/EmissorNacional/ | _preencher_ | |
| Swagger SEFIN Nacional — produção | https://sefin.nfse.gov.br/SefinNacional/docs/index | _preencher_ | |
| Swagger SEFIN Nacional — produção restrita | https://sefin.producaorestrita.nfse.gov.br/API/SefinNacional/docs/index | _preencher_ | |
| XSD DPS / NFS-e / eventos / tipos | (pacote de esquemas na documentação atual) | _versão + data do pacote_ | |
| Notas técnicas IBS/CBS (RTC) | (documentação atual) | _preencher_ | |
| Parâmetros municipais do município do emissor | API de parâmetros municipais / portal | _preencher por município_ | |

## Itens implementados que precisam ser confirmados

| # | Item | Como está implementado | Onde |
|---|---|---|---|
| 1 | Namespace | `http://www.sped.fazenda.gov.br/nfse` | `services/dps.py` |
| 2 | Versão do leiaute DPS | `versao="1.00"`; nome do XSD configurável (`XSD_ARQUIVO_DPS`) | `dps.py`, `.env` |
| 3 | Id da DPS | `"DPS" + cMun(7) + tpInsc(1) + inscrição(14) + série(5) + nDPS(15)` = 45 caracteres | `dps.id_dps` |
| 4 | Sequência de tags do `infDPS` | tpAmb, dhEmi, verAplic, serie, nDPS, dCompet, tpEmit, cLocEmi, prest(CNPJ, IM, fone, email, regTrib), toma, serv(locPrest, cServ), valores(vServPrest, trib(tribMun, totTrib)) | `dps.montar_dps` |
| 5 | Prestador emitente | não informa `xNome`/`end` quando `tpEmit=1` | `dps.montar_dps` |
| 6 | `dCompet` | data da emissão (competência atual) ou último dia do mês (competência anterior) | `scheduling.data_competencia_dps` |
| 7 | Total de tributos | `indTotTrib=0` (para Simples Nacional pode ser exigido `pTotTribSN`) | `dps.montar_dps` |
| 8 | Grupo IBS/CBS | armazenado no perfil de serviço, **não serializado** até mapear contra o XSD vigente | `dps.py`, `ServiceProfile.ibs_cbs` |
| 9 | Retenções federais e deduções | armazenadas (JSON), **não serializadas** — mapear `tribFed`/`vDedRed` conforme XSD | idem |
| 10 | Assinatura | XMLDSig enveloped, RSA-SHA256, digest SHA-256, C14N 1.0, referência ao Id do `infDPS` | `services/certs.py` |
| 11 | Transporte | mTLS com o A1; `POST {base}/nfse` com `{"dpsXmlGZipB64": ...}` | `services/sefin.py` |
| 12 | Consulta por DPS | `GET {base}/dps/{Id}` → `chaveAcesso` (404 = não encontrada) | `sefin.py` |
| 13 | Obter NFS-e | `GET {base}/nfse/{chave}` → `nfseXmlGZipB64` | `sefin.py` |
| 14 | Evento | `POST {base}/nfse/{chave}/eventos` com `{"pedidoRegistroEventoXmlGZipB64": ...}`; `pedRegEvento`/`infPedReg` Id `PRE+chave+tpEvento+nPedReg`; cancelamento `e101101` com `cMotivo`/`xMotivo` | `emission.montar_pedido_cancelamento` |
| 15 | DANFSe | Gerado do XML da NFS-e conforme NT 008/2026 (API nacional suspensa em 03/08/2026) | `fiscal/danfse.gerar`, `emission.obter_danfse` |
| 16 | Códigos de rejeição por duplicidade | lista vazia por padrão (`SEFIN_CODIGOS_DUPLICIDADE`) | `.env` |
| 17 | Códigos opSimpNac / regApTribSN / regEspTrib / tribISSQN / tpRetISSQN | conforme leiaute 1.00 conhecido; rótulos na interface | `Emissores.vue`, `Servicos.vue` |

Ao concluir a conferência, preencha a coluna "Versão / data" acima, ajuste o que divergir e registre aqui a data e o responsável.

---

# NF-e (55) e NFC-e (65) — Mato Grosso do Sul

Mesma situação: **não foi possível acessar** o Portal NF-e, o portal DF-e/MS nem a SEFAZ-MS no desenvolvimento. O acesso automatizado a um espelho não oficial dos esquemas também não foi utilizado. Os XSD do pacote de liberação vigente devem ser baixados pelo operador no portal oficial e registrados com `python -m app.cli registrar-xsd` (grava SHA-256, versão, fonte e data na tabela `schema_versions`). Sem o XSD, a transmissão fora do simulado é bloqueada.

| Fonte (docs/MODELOS.md) | Versão / data conferida | Responsável |
|---|---|---|
| https://www.nfe.fazenda.gov.br/portal (MOC, NT, PL, serviços) | _preencher_ | |
| https://www.sefaz.ms.gov.br/ e https://www.dfe.ms.gov.br/ (credenciamento, URLs, QR Code, contingência) | _preencher_ | |
| https://www.confaz.fazenda.gov.br/ (Ajustes SINIEF) | _preencher_ | |
| https://www.planalto.gov.br/ (LC 214/2025 e regulamentação IBS/CBS) | _preencher_ | |

| # | Item implementado | Como está | Onde |
|---|---|---|---|
| 1 | Namespace / versão | `http://www.portalfiscal.inf.br/nfe`, `infNFe versao="4.00"` | `fiscal/nfe_xml.py` |
| 2 | Chave de acesso | cUF+AAMM+CNPJ+mod+série(3)+nNF(9)+tpEmis+cNF(8)+cDV mód. 11; conferida com o exemplo do MOC | `fiscal/chave.py` |
| 3 | Ordem das tags ide/emit/dest/det/total/transp/pag/infAdic | conforme MOC 7.0 conhecido; `NFref` ao final de `ide` | `nfe_xml.montar` |
| 4 | Homologação | xNome do destinatário e xProd do 1º item da NFC-e com o texto "…AMBIENTE DE HOMOLOGACAO - SEM VALOR FISCAL" | `nfe_xml.py` |
| 5 | Assinatura | enveloped, RSA-SHA1, digest SHA-1, C14N 1.0, `Signature` irmã de `infNFe`/`infEvento`/`infInut` | `fiscal/dsig.py` |
| 6 | Grupos de imposto | ICMS00/10/20/40/60, ICMSSN101/102/500, IPITrib/IPINT, PIS/COFINS Aliq/NT/Outr, impostoDevol | `nfe_xml.py` |
| 7 | IBS/CBS (RTC) | não serializado — classificação guardada na regra | `motor.py` |
| 8 | Transporte | SOAP 1.2, `nfeDadosMsg`, `enviNFe` com `indSinc`, `consReciNFe`, `consSitNFe`, `envEvento` 1.00, `inutNFe`, `distDFeInt` 1.01 | `fiscal/sefaz.py` |
| 9 | URLs MS e AN | `fiscal/webservices.json` (inclui urlQRCode/urlChave NFC-e) | a confirmar |
| 10 | cStat tratados | 100/150 autorizado, 103/105 assíncrono, 104 lote, 110/301/302/303 denegado, 135/136 evento, 102 inutilização, 204/539 duplicidade → consulta, 217 não consta, 137/138 distribuição | `sefaz.py`, `dfe.py` |
| 11 | Eventos | 110111 cancelamento (nProt, xJust 15–255), 110110 CC-e (xCorrecao 15–1000, xCondUso, até 20) — CC-e bloqueada na NFC-e | `nfe_xml.evento` |
| 12 | QR Code NFC-e | versão 2 online/offline com hash SHA-1 + CSC; demais versões bloqueadas | `fiscal/qrcode_nfce.py` |
| 13 | Contingência | apenas NFC-e offline (tpEmis 9, dhCont, xJust), autorizada por emissor; SVC-AN/SVC-RS não implementadas | `dfe.solicitar_contingencia` |
| 14 | DANFE/DANFCE | HTML simplificado gerado do XML; não conferido com o Anexo II do MOC | `fiscal/render.py` |
