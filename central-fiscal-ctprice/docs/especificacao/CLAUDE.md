# CT Price — Central de Documentos Fiscais Eletrônicos
## Missão e ordem de execução
Construir plataforma web multiempresa, inicialmente MS, expansível ao Brasil. Implementar arquivos executáveis, não apenas planos. Leia NFSE.md (requisitos completos de serviços e recorrências) e docs/MODELOS.md, docs/ARQUITETURA.md e docs/ACEITE.md. As regras de segurança de NFSE.md valem para todos os módulos. Use português, BRL, fuso America/Campo_Grande, identidade verde #134e3b. Priorize NFS-e, NF-e 55 e NFC-e 65, depois CT-e e MDF-e; demais módulos por disponibilidade oficial. Não declare um módulo pronto sem evidência de teste. Mantenha matriz de status por modelo/UF/ambiente/versão. Nenhuma transmissão real em desenvolvimento.
## Execução
1. Inventariar código existente; prototipo/app.py é referência experimental, não validada. Conferir documentação oficial, versões e notas técnicas, criar matriz de capacidades e endpoints confirmados.
2. Criar monorepo com frontend Vue 3/TS/Tailwind, backend FastAPI, PostgreSQL/Alembic, worker persistente, serviço privado PHP/NFePHP quando suportado, Docker Compose e testes. Não usar dados reais em fixtures.
3. Implementar núcleo comum, UI, importação, emissão simulada, eventos, relatórios e recorrências; executar testes.
4. Implementar adaptadores por modelo e homologar mediante autorização do operador, sem segredos no chat. Verificar credenciamento e compatibilidade antes de habilitar qualquer transmissão. Não presumir que todo DF-e tem API pública ou homologação disponível.
5. Entregar README, manual operacional, backup/restauração, observabilidade e checklist de aceite. Registrar pendências explicitamente. Produção bloqueada por padrão, habilitação individual e auditada somente após aceite fiscal e técnico.
