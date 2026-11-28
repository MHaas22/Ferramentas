# Matriz de status — Central de Documentos Fiscais CT Price

Atualizada em 24/11/2026. A mesma matriz fica no sistema (**Administração › Matriz de capacidades**, tabela `capabilities`), onde homologação e produção são registradas pelo superadministrador com evidências e auditoria.

> Um formulário ou simulador **não** equivale a módulo fiscal homologado. "Testes locais = Sim" significa testes automatizados no ambiente simulado, sem rede.

## Matriz por modelo

| Modelo | Versão | UF | Adaptador implementado | Testes locais | Homologação comprovada | Produção habilitada | Fonte | Pendência |
|---|---|---|---|---|---|---|---|---|
| NFS-e Nacional (DPS) | 1.01 — leiaute NT 009 (XSD produção restrita 24/11/2026) | Nacional | Sim — `nfse_nacional` (DPS, assinatura exc-C14N + RSA-SHA256, SEFIN mTLS, consulta, cancelamento, DANFSe oficial do ADN) | Sim (simulador + XSD de referência) | **Não** | **Não** | gov.br/nfse | Nunca transmitido ao governo: falta o 1º teste na produção restrita com o certificado do emissor. Perfil de assinatura e URL base vêm de integrações que já emitem lá (não de manual oficial). Produção oficial muda para o leiaute NT 009 em 01/12/2026 (a confirmar). DANFSe local (NT 008) e parâmetros municipais não implementados |
| NF-e | 4.00 | MS | Sim — `nfe_ms` (build, assinatura RSA-SHA1, SOAP 1.2 mTLS, síncrono/assíncrono, consulta, cancelamento, CC-e, inutilização, distribuição DF-e, devolução, DANFE HTML) | Sim (simulador) | **Não** | **Não** | Portal NF-e (MOC 7.0/NT), SEFAZ-MS | XSD do PL vigente não carregado; URLs MS a confirmar; IBS/CBS (RTC) não serializado; SVC e manifestação do destinatário não implementadas; DANFE não conferido com o Anexo II do MOC; grupos ICMS limitados |
| NFC-e | 4.00 | MS | Sim — `nfce_ms` (build, assinatura, QR Code v2, contingência offline, consulta, cancelamento, inutilização, DANFCE HTML) | Sim (simulador) | **Não** | **Não** | Portal NF-e, SEFAZ-MS | Versão de QR exigida por MS a confirmar (v3 bloqueada); URLs MS a confirmar; regras de contingência da UF a confirmar |
| CT-e (57) | — | MS | Não | Não | Não | Não | MODELOS.md | Fase 3 |
| CT-e OS (67) | — | MS | Não | Não | Não | Não | MODELOS.md | Fase 3 |
| MDF-e (58) | — | MS | Não | Não | Não | Não | MODELOS.md | Fase 3 (cadastros de transportador/veículo já existem) |
| BP-e (63), GTV-e (64), NFCom (62), NF3-e (66) | — | MS | Não | Não | Não | Não | MODELOS.md | Conforme disponibilidade oficial |
| NFAg (75), NFGas (76), NF-e ABI (77), DC-e (99), NFS-e Via | — | — | Não | Não | Não | Não | MODELOS.md | Validar número do modelo, versão e cronograma em fonte oficial |
| NFA-e / produtor rural | — | MS | Não | Não | Não | Não | MODELOS.md | Não presumir API; verificar canal da UF |
| DeRE, Duimp/DIR | — | — | Não | Não | Não | Não | MODELOS.md | Não são notas fiscais; integração futura |

Todo modelo sem adaptador é **bloqueado** na criação (teste `test_modelo_sem_adaptador_bloqueado`).

## Fases (docs/ACEITE.md)

| Fase | Situação |
|---|---|
| 1 — Docker Compose, login, núcleo multiempresa, catálogo, cadastros, importação, recorrência NFS-e, emissão simulada | ✅ concluída (Docker Compose validado; imagem Docker construída e testada em 28/11/2026) |
| 2 — NFS-e, NF-e, NFC-e em homologação | ⚠️ adaptadores prontos e **bloqueados**; dependem de XSD oficiais, confirmação de URLs, credenciamento e certificado do operador (ver CHECKLIST_HOMOLOGACAO.md) |
| 3 — CT-e, CT-e OS, MDF-e e demais | ⏳ não iniciada (catálogo + bloqueio) |
| 4 — Distribuição XML, relatórios, SMTP, monitoramento, integração contábil, operação | ✅ distribuição DF-e (simulador), relatórios, ZIP, contábil, auditoria, pausa geral, backup/restauração · ⚠️ SMTP real e distribuição real não testados |

## Funcionalidades transversais

| Item | Situação |
|---|---|
| Multiempresa com FK composta, RBAC admin/fiscal/consulta, CSRF, cookies HttpOnly, MFA, auditoria | ✅ |
| Matriz de capacidades, habilitação individual por emissor/modelo/ambiente, pausa geral (pausar: admin; retomar: superadmin) | ✅ |
| Motor tributário versionado (vigência, especificidade, conflito, trilha, Decimal) | ✅ — sem regras pré-carregadas; as da demonstração são fictícias |
| Numeração atômica por emissor/modelo/ambiente/série, pulando faixas inutilizadas | ✅ (teste concorrente com 4 workers) |
| XML assinado + hash imutáveis antes da transmissão; procNFe e eventos armazenados | ✅ |
| Devolução a partir de XML importado com saldo por item e revisão fiscal obrigatória | ✅ |
| CSC e certificado A1 criptografados; nunca retornam à interface | ✅ |
| Produtos (NCM, CEST, GTIN com DV, origem), transportadores, veículos | ✅ |
| Fornecedores | ⚠️ derivados dos XML recebidos (sem cadastro próprio) |
| Integração com NFePHP (gateway PHP) | ⏳ não implementada — adaptador nativo em Python; gateway opcional pendente |
| Estoque e contas a receber (opcionais) | ⏳ não implementados |

## Testes executados

Lista completa com resultado em [EVIDENCIAS_TESTES.txt](EVIDENCIAS_TESTES.txt): **backend 106 aprovados, 2 ignorados (externos opt-in)**; frontend 2 aprovados; build com checagem de tipos OK; fluxo ponta a ponta no navegador.

| Exigência do ACEITE.md | Teste(s) |
|---|---|
| Isolamento multiempresa | `test_isolamento_entre_empresas`, `test_isolamento_no_banco_fk_composta`, `test_isolamento_dfe` |
| RBAC | `test_rbac_consulta_nao_altera`, `test_rbac_e_fluxo_dfe_pela_api`, `test_pausa_geral_permissoes` |
| Numeração concorrente | `test_workers_paralelos_numeracao_sem_duplicidade`, `test_numeracao_concorrente` |
| Importação, CPF/CNPJ textual, decimais | `test_importacao_*`, `test_cpf_com_zeros_*`, `test_cnpj_numerico_e_alfanumerico`, `test_valores_decimais_*`, `test_calculo_decimal_e_trilha` |
| Dia 31/fevereiro, bissexto, competência anterior em janeiro | `test_calendario.py` |
| Alteração/pausa | `test_pausa_nao_gera_job`, `test_excecao_mensal_*`, `test_pausa_geral` |
| Reinício do worker | `test_reinicio_durante_transmissao_*`, `test_reinicio_worker_dfe`, `test_ciclo_worker_*` |
| Timeout após autorização | `test_timeout_apos_autorizacao_*`, `test_consulta_apos_timeout_nao_duplica` |
| Rejeição | `test_rejeicao_nao_e_reenviada`, `test_rejeicao_nao_reenvia`, `test_denegacao` |
| Certificado expirado | `test_certificado_vencido_bloqueia`, `test_homologacao_dfe_bloqueada_por_padrao_e_certificado_expirado` |
| Ambiente errado | `test_ambiente_incorreto_bloqueia`, `test_ambiente_errado_bloqueia` |
| Duplicidade de e-mail | `test_email_duplicado_nao_reenvia`, `test_email_interrompido_*` |
| Duplicidade de nota | `test_duplicidade_de_numero_impedida_no_banco`, `test_duplicidade_204_consulta_e_autoriza` |
| Regras fiscais por vigência | `test_regras_fiscais_por_vigencia`, `test_regra_inexistente_ou_conflito_bloqueia`, `test_regra_especifica_por_produto_prevalece`, `test_regras_api_vigencia_sobreposta_e_simulacao` |
| XML inválido | `test_xml_invalido_contra_xsd_bloqueia`, `test_xml_importado_invalido`, `test_assinatura_detecta_adulteracao` |
| Retorno assíncrono | `test_retorno_assincrono` |
| Consulta | `test_consulta_apos_timeout_nao_duplica`, `test_incerto_sem_certeza_bloqueia_para_revisao` |
| Cancelamento | `test_cancelamento_por_evento`, `test_cancelamento_e_cce` |
| CC-e quando admitida | `test_cancelamento_e_cce`, `test_cce_nao_admitida_na_nfce` |
| Inutilização | `test_inutilizacao` |
| Contingência permitida | `test_contingencia_nfce_permitida`, `test_contingencia_bloqueada_para_nfe_e_para_documento_ja_preparado` |
| Devolução parcial com saldo | `test_devolucao_parcial_com_saldo` |
| QR Code conforme versão | `test_qrcode_conforme_versao`, `test_nfce_autorizada_com_qrcode` |
| Bloqueio de produção / modelos sem adaptador | `test_bloqueio_de_producao`, `test_producao_exige_homologacao_comprovada_no_banco`, `test_api_recusa_producao`, `test_habilitacao_csc_*`, `test_modelo_sem_adaptador_bloqueado` |
| Distribuição DF-e | `test_distribuicao_dfe` |

## Limitações conhecidas

- Nenhuma integração foi executada contra SEFIN, SEFAZ-MS ou Ambiente Nacional (sem acesso de rede e sem certificado). O código de transporte real (`SefinHttp`, `SefazSoap`) **nunca foi executado**.
- Os portais gov.br/nfe.fazenda/dfe.ms não estavam acessíveis no desenvolvimento: leiautes, URLs e códigos estão marcados "a confirmar" em [REFERENCIAS_OFICIAIS.md](REFERENCIAS_OFICIAIS.md).
- Arredondamento ROUND_HALF_UP por item e bases de PIS/COFINS conforme a regra cadastrada — conferir com o responsável fiscal.
- Rate limit de login é por processo.

## Escopo atual (28/11/2026)

Somente NFS-e Nacional. NF-e, NFC-e, CT-e e MDF-e ficam desligados por `MODULOS_DFE_HABILITADOS=false` (código mantido). O que falta para emitir com validade jurídica está em [CHECKLIST_NFSE_VALIDADE_JURIDICA.md](CHECKLIST_NFSE_VALIDADE_JURIDICA.md).
