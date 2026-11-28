# Entregas e aceite
- Fase 1: Docker Compose local, login, núcleo multiempresa, catálogo de modelos, cadastros, importação, recorrência NFS-e e emissão simulada claramente marcada; nenhum acesso externo.
- Fase 2: NFS-e, NF-e, NFC-e: adaptadores reais em homologação, XSD vigente, assinatura, credenciamento, autorização, consulta, eventos e documento auxiliar. Teste com certificado local autorizado pelo operador.
- Fase 3: CT-e, CT-e OS, MDF-e; depois demais modelos por prioridade e viabilidade oficial. Cada adaptador possui relatório de evidências e status independente.
- Fase 4: distribuição XML, relatórios, SMTP, monitoramento, integração contábil, segurança, operação e implantação. Produção somente por autorização explícita e aceite individual; botão de pausa geral, sem cancelar notas já autorizadas.

Testes: isolamento multiempresa, RBAC, numeração concorrente, importação CPF/CNPJ textual, decimais, dia 31/fevereiro, ano bissexto, competência anterior em janeiro, alteração/pausa, reinício worker, timeout após autorização, rejeição, certificado expirado, ambiente errado, duplicidade de e-mail, duplicidade de nota, regras fiscais por vigência, XML inválido, retorno assíncrono, consulta, cancelamento, CC-e quando admitida, inutilização, contingência permitida, devolução parcial com saldo, QR Code conforme versão. Testes externos opt-in. Fixtures fictícias. CI sem segredos. Bloquear emissão dos modelos sem adaptador validado.

Entregar matriz com colunas modelo, versão, UF, adaptador implementado, testes locais, homologação comprovada, produção habilitada, fonte, pendência. Um formulário ou simulador não equivale a módulo fiscal homologado. Documentar comandos de instalação e evidências dos testes efetivamente executados.
