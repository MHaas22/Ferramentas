# Catálogo de documentos e escopo
Cada documento possui formulário, validação, leiaute, série/numeração (quando aplicável), adaptador, consulta, armazenamento e eventos específicos. Não reutilizar XML de outro modelo. Catálogo não significa autorização disponível.

| Documento | Modelo | Escopo |
|---|---|---|
| NF-e | 55 | Mercadorias; venda, devolução, transferência, remessa, retorno, ativo, bonificação |
| NFC-e | 65 | Varejo, pagamentos, QR Code, CSC quando exigido, contingência conforme UF |
| NFS-e | Nacional | DPS, serviços, parâmetros municipais; ver NFSE.md |
| CT-e | 57 | Transporte de cargas, tomador, documentos referenciados, modal, ICMS |
| CT-e OS | 67 | Outros serviços de transporte conforme legislação |
| MDF-e | 58 | Veículos, condutores, percurso, documentos vinculados, encerramento |
| BP-e | 63 | Passageiros, linhas, bilhetes, eventos específicos |
| GTV-e | 64 | Transporte de valores, acesso restrito conforme atividade |
| NFCom | 62 | Comunicação, assinantes, itens e faturamento |
| NF3-e | 66 | Energia, unidades consumidoras e faturamento |
| NFAg | 75 | Água e saneamento; validar disponibilidade e versão |
| NFGas | 76 | Gás canalizado; validar disponibilidade e versão |
| NF-e ABI | 77 | Alienação de imóveis; validar disponibilidade e versão |
| DC-e | 99 | Declaração de conteúdo, não substitui NF-e quando exigida |
| NFS-e Via | Nacional | Exploração de vias; verificar leiaute e acesso específico |
| NFA-e / produtor rural | variável | Verificar credenciamento, modalidade e canal da UF; não presumir API |
| DeRE | específico | Declaração de regimes específicos, separada da emissão fiscal |
| Duimp / DIR | aduaneiro | Integrações futuras via canais oficiais e permissões; não são notas fiscais |

## Fontes a validar antes de codificar
- https://www.gov.br/nfse/pt-br (documentação nacional)
- https://www.nfe.fazenda.gov.br/portal/principal.aspx (MOC, NT, esquemas, serviços)
- https://www.sefaz.ms.gov.br/ e https://www.dfe.ms.gov.br/ (credenciamento, serviços e regras MS)
- https://sped.rfb.gov.br/ (documentos e obrigações)
- https://www.confaz.fazenda.gov.br/ (Ajustes SINIEF e convênios)
- https://dfe-portal.svrs.rs.gov.br/ (portais dos modelos e notas técnicas)
- https://github.com/nfephp-org/sped-nfe (biblioteca não oficial; conferir versão e suporte)
- https://www.planalto.gov.br/ (legislação federal, LC 214/2025, LC 227/2026 e regulamentação vigente)
Registrar data, fonte, versão, hash XSD, ambiente, UF autorizadora, modalidade de autenticação e eventos suportados. Validar números dos modelos novos e cronogramas contra fonte oficial atual antes de habilitar. Não automatizar portal via scraping ou contornar autenticação.

## Eventos e operações
NF-e: autorização, consulta protocolo, cancelamento, CC-e, inutilização, distribuição DF-e e manifestação quando permitidos; NFC-e: eventos específicos, não assumir CC-e; CT-e: eventos e correções admitidos; MDF-e: encerramento e eventos admitidos; NFS-e: eventos nacionais conforme município e API. Para os demais, implementar somente eventos documentados. Importar XML autorizado de compras, validar origem, gerar espelho de devolução com quantidades, descontos, impostos e referência à chave; impedir excesso sobre saldo devolvível e exigir revisão fiscal. Contingência somente conforme modelo/UF, jamais como forma de evitar duplicidade.
