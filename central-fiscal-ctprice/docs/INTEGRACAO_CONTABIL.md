# Integração contábil — arquivo `contabil.csv`

Endpoint: `GET /api/relatorios/contabil.csv?de=AAAA-MM-DD&ate=AAAA-MM-DD[&issuer_id=…]` (perfil fiscal ou administrador).
Tela: **Relatórios › NF-e / NFC-e e contábil › Arquivo contábil**. Cada exportação é registrada na auditoria.

Formato: CSV UTF-8 com BOM, separador `;`, decimais com vírgula, uma linha por documento.
Inclui somente documentos **autorizados** ou **cancelados** (a coluna `situacao` distingue). NFS-e é filtrada pela competência; NF-e/NFC-e pela data de emissão.

| Coluna | Conteúdo |
|---|---|
| tipo | `NFSE` ou `DFE` |
| modelo | `NFSE`, `55` ou `65` |
| emitente_cnpj | CNPJ do emissor (texto, com zeros) |
| serie / numero | série e número (NFS-e: número da NFS-e) |
| chave | chave de acesso (50 posições NFS-e / 44 DF-e) |
| data_emissao | AAAA-MM-DD (fuso America/Campo_Grande) |
| competencia | AAAA-MM |
| participante_documento / participante_nome | tomador (NFS-e) ou destinatário (DF-e) |
| cfops | CFOP distintos dos itens, separados por vírgula (DF-e) |
| valor_total | valor do serviço (NFS-e) ou vNF (DF-e) |
| v_bc_icms, v_icms, v_st, v_ipi, v_pis, v_cofins | totais do documento (DF-e) |
| situacao | `autorizado` ou `cancelado` |
| protocolo | protocolo de autorização quando houver |

Os XML completos (DPS/NFS-e, NF-e, procNFe, eventos) podem ser obtidos em lote pelos botões **ZIP** dos relatórios.
Escrituração definitiva e apuração continuam sendo responsabilidade do sistema contábil/fiscal de destino.
