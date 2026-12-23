# XSD de referência (somente desenvolvimento e testes)

Cópias dos esquemas oficiais usadas **apenas** pelos testes automatizados
(`backend/tests/test_xsd_referencia.py`) para conferir se o XML gerado pela Central segue o leiaute.

**Não são carregadas pela aplicação.** Para homologação/produção continue copiando o pacote baixado
do portal oficial para `xsd/` (ou `XSD_DIR`) e registrando a versão com `python -m app.cli registrar-xsd`.
Sem isso a transmissão permanece bloqueada.

Origem: o ambiente de desenvolvimento não acessa os portais gov.br/nfe.fazenda/svrs. As cópias foram obtidas do
projeto público `akretion/nfelib` (que registra o pacote oficial de origem de cada pasta em `CHANGELOG_SCHEMAS.md`),
commit indicado abaixo. Conferir os hashes de `SHA256SUMS` com o pacote oficial antes de confiar nelas.

| Pasta | Pacote oficial de origem (segundo nfelib) | Publicação |
|---|---|---|
| `nfse/` | `DPS`, `NFSe`, `tiposComplexos` e `tiposSimples`: `esquemas-xsd-producao-restrita-20261124.zip` (leiaute NT 009), cópia de `OwnerPro-Software/nfsen-php-sdk` (`storage/schemes/nt009`, commit 1d28dfd), que relaxa 4 padrões de identificador (CNPJ alfanumérico/Ids de evento — marcados no XSD). Demais arquivos (eventos): pacote de 20/10/2026 via nfelib | 24/11/2026 |
| `nfse-producao/` | `DPS`, `tiposComplexos`, `tiposSimples` do leiaute de **produção** (`esquemas-xsd-v1.01-20260209.zip`), cópia de `OwnerPro-Software/nfsen-php-sdk` (`storage/schemes`, commit 1a1d4ad, 05/03/2026). Usada para provar que a DPS do leiaute `v101` valida em produção e a do `nt009` não. `TSSerieDPS` foi alinhado ao pacote oficial (`^0{0,4}\d{1,5}$`, conferido no pacote instalado em 28/11/2026); a Central remove as âncoras ao carregar (ver `backend/app/fiscal/xsd_carga.py`) | 09/02/2026 |
| `nfe/` | PL_010i (zip PL_010i_v1.02, sha256 47816c41…f25b), NT 2025.002 v1.60 e NT 2026.011 v1.00 — Portal NF-e, baixado do portal oficial em 08/12/2026 (leiauteNFe, nfe, tiposBasico, DFeTiposBasicos, xmldsig); demais arquivos (envi/ret/cons/inut) seguem do PL_010f | 07/12/2026 |
| `nfe_evento_cancel/`, `nfe_evento_cce/` | Pacotes de evento Cancelamento 1.00 e CC-e 1.00 — Portal NF-e | — |
| `nfe_dist_dfe/` | PL_NFeDistDFe_104 — Portal NF-e | 03/07/2026 |
| `cte/` | PL_CTe_400_NT2026.004 RTC_1.00 — dfe-portal.svrs | 16/10/2026 |
| `mdfe/` | PL_MDFe_300b_NT012025 — dfe-portal.svrs | 25/04/2026 |

| `nfse-guarulhos/` | "Schemas XSD - Serviços Prestados" v2.04 do GissOnline, baixado da página da prefeitura de Guarulhos em 23/12/2026. **Exceção: esta pasta é usada pela aplicação** para conferir o RPS antes do envio (`GUARULHOS_XSD_DIR` troca o lugar) | 01/10/2026 |

Atenção: em 28/11/2026 a página "Documentação Atual" (produção) do gov.br/nfse lista o pacote
`esquemas-xsd-v1.01-20260209.zip`; a pasta `nfse/` acima corresponde ao pacote mais novo da produção restrita.
nfelib commit: d1b0fbe90facd2395503d1d7407cb4dbb742374d (Thu Nov 5 19:07:28 2026 -0300)
