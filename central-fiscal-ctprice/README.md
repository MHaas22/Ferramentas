# CT Price — Central de Documentos Fiscais Eletrônicos

Plataforma web multiempresa para emissão e gestão de documentos fiscais eletrônicos, começando por Mato Grosso do Sul e preparada para expansão. Executa de forma autônoma no servidor (worker independente de navegador, do Claude ou do computador do usuário).

> **Situação: Fase 1 concluída e Fase 2 pronta, porém bloqueada.**
> Implementados e testados **no ambiente simulado** (sem rede): **NFS-e Nacional com recorrência**, **NF-e 55** e **NFC-e 65 (MS)**. Nenhuma integração foi executada contra SEFIN/SEFAZ, e nenhuma nota real foi emitida. Homologação e produção estão **desligadas por padrão**. Os demais modelos (CT-e, MDF-e, BP-e…) estão no catálogo e **bloqueados** até terem adaptador validado. Matriz completa: [docs/STATUS_IMPLEMENTACAO.md](docs/STATUS_IMPLEMENTACAO.md).

| Camada | Tecnologia |
|---|---|
| Frontend | Vue 3 + TypeScript + Tailwind 4, padrão visual CT Price (cabeçalho oficial, verde-escuro, `/brand/ctprice.css`) |
| API | Python · FastAPI · SQLAlchemy 2 · Alembic |
| Banco | PostgreSQL 16 (ou Supabase com `sslmode=require`) |
| Worker | Agendador por minuto + filas (NFS-e, DF-e, eventos, inutilizações, distribuição, e-mail) com `FOR UPDATE SKIP LOCKED` e lease |
| Fiscal | Adaptadores `nfse_nacional`, `nfe_ms`, `nfce_ms` (validate/build/sign/submit/reconcile/query/event/render); motor tributário versionado |
| Implantação | Docker Compose (db, migrate, api, worker, HTTPS opcional) · systemd · Serviço do Windows (NSSM) |

## Módulos

- **Painel**: NFS-e e DF-e por situação, faturamento, alertas (worker parado, fila parada, bloqueios, certificados, pausa geral), próximas emissões.
- **Cadastros**: emissores (regime, IE, CRT, certificado A1, habilitações por modelo/ambiente, CSC), clientes/destinatários, serviços (NFS-e), produtos (NCM, CEST, GTIN, origem), **regras fiscais versionadas** com simulação, transportadores e veículos, feriados, importação CSV/XLSX.
- **NFS-e**: fila, avulsa/lote, programações recorrentes, prévia do mês (detalhes no [manual](docs/MANUAL_OPERADOR.md)).
- **NF-e / NFC-e**: rascunho com cálculo e trilha → aprovação → autorização; retorno assíncrono; consulta; cancelamento; CC-e (NF-e); inutilização; contingência offline (NFC-e); QR Code v2; DANFE/DANFCE; XML recebidos, distribuição DF-e e **devolução com controle de saldo**.
- **Relatórios**: NFS-e e DF-e com totais separados (autorizado × cancelado × pendente × rejeitado), Excel, CSV, ZIP de XML e [arquivo contábil](docs/INTEGRACAO_CONTABIL.md).
- **Administração**: matriz de capacidades, pausa geral, usuários e perfis, auditoria, situação do servidor, MFA.

## Instalação

### Docker (servidor — recomendado)
```bash
cp .env.example .env      # preencha POSTGRES_PASSWORD, MASTER_KEY, BOOTSTRAP_ADMIN_*, COOKIE_SECURE
docker compose up -d --build
docker compose exec api python -m app.cli bootstrap   # empresa CT Price + administrador (superadmin)
docker compose exec api python -m app.cli demo        # opcional: dados FICTÍCIOS no ambiente simulado
```
Gere a `MASTER_KEY` com `python -m app.cli gerar-chave` (ou qualquer gerador Fernet). HTTPS automático: defina `DOMINIO` e rode `docker compose --profile https up -d`.

### Linux nativo
`sudo ./scripts/instalar_linux.sh` (cria `/opt/ctprice-nfse`, serviços `ctprice-api` e `ctprice-worker` com reinício automático).

### Windows
PowerShell como administrador com Python 3.11+, Node 20+, PostgreSQL e NSSM: `.\scripts\instalar_windows.ps1` (serviços `CTPriceNFSeAPI` e `CTPriceNFSeWorker`).

> Para emitir com o computador do usuário desligado, instale em um **servidor** ligado 24 h.

### Desenvolvimento
```bash
cd backend && pip install -r requirements-dev.txt && cp ../.env.example .env   # DATABASE_URL, MASTER_KEY, COOKIE_SECURE=false
alembic upgrade head && python -m app.cli bootstrap && python -m app.cli demo
uvicorn app.main:app --reload          # API :8000 (docs em /api/docs fora de produção)
python -m app.worker                   # worker
cd ../frontend && npm install && npm run dev   # interface :5173
```

## Testes
```bash
cd backend && TEST_DATABASE_URL=postgresql+psycopg://postgres@localhost:5432/ctprice_central_test pytest -q
cd frontend && npm test && npm run build
```
Resultado na entrega: **backend 106 aprovados, 2 externos opt-in ignorados; frontend 2 aprovados; build com checagem de tipos OK** — evidência em [docs/EVIDENCIAS_TESTES.txt](docs/EVIDENCIAS_TESTES.txt). Testes externos: `NFSE_TESTE_EXTERNO=1` / `NFE_TESTE_EXTERNO=1` com certificado local do operador (ver `backend/tests/test_externo_homologacao.py`). Fixtures 100% fictícias; CI não precisa de segredos.

## Travas de produção

| Camada | NFS-e | NF-e / NFC-e |
|---|---|---|
| Servidor | `APP_ENV=producao` + `NFSE_PRODUCAO_HABILITADA=true` | `APP_ENV=producao` + `DFE_PRODUCAO_HABILITADA=true` |
| Modelo | — | Matriz: homologação comprovada (com evidências) + produção habilitada — superadmin; o banco impede produção sem homologação |
| Emissor | Autorização do emissor (digita CNPJ) | Habilitação de produção por modelo (digita CNPJ) + credenciamento |
| Documento | Autorização de cada programação | Aprovação por administrador em produção |
| Sempre | XSD oficial presente, certificado válido do emissor, ambiente do documento = ambiente do emissor, **pausa geral** desligada |

**Rollback / pausa:** botão de pausa geral (Administração › Sistema) ou `WORKER_PAUSADO=true` — interrompe transmissões sem cancelar nem alterar documentos autorizados.

## Estrutura
```
backend/app/
  models.py, models_fiscal.py   dados (FK compostas por empresa)
  services/                     núcleo NFS-e (recorrência, DPS, SEFIN, e-mail, importação)
  fiscal/catalogo.py            catálogo de modelos e matriz de capacidades
  fiscal/adapters/              contrato de adaptadores + nfse_nacional, nfe_ms, nfce_ms
  fiscal/motor.py               motor tributário versionado
  fiscal/nfe_xml.py dsig.py     XML 4.00 e XMLDSig
  fiscal/sefaz.py               simulador SEFAZ + cliente SOAP mTLS (não testado contra a SEFAZ)
  fiscal/dfe.py                 fila, numeração, eventos, inutilização, contingência, distribuição
  fiscal/devolucao.py render.py importação de XML, devolução com saldo, DANFE/DANFCE
  api/  worker.py  cli.py
frontend/src/                   Vue 3 (Painel, Cadastros, NFS-e, NF-e/NFC-e, Relatórios, Administração)
docs/                           matriz de status, referências oficiais, manual, checklist, contábil, evidências
deploy/ scripts/ xsd/ modelos/  implantação, backup/restauração, XSD oficiais (não versionados), planilha modelo
```

## Documentos
[Status e matriz](docs/STATUS_IMPLEMENTACAO.md) · [Referências oficiais e pendências](docs/REFERENCIAS_OFICIAIS.md) · [Manual do operador](docs/MANUAL_OPERADOR.md) · [Checklist de homologação e aceite](docs/CHECKLIST_HOMOLOGACAO.md) · [Integração contábil](docs/INTEGRACAO_CONTABIL.md) · [Evidências de testes](docs/EVIDENCIAS_TESTES.txt) · [Especificação original](docs/especificacao/CLAUDE.md)
