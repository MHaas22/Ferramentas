# NFS-e pela prefeitura de Guarulhos/SP

Guarulhos tem emissor próprio (GissOnline). Com o canal ligado, a Central envia a nota das empresas da cidade pelo web
service da prefeitura; as das outras cidades seguem como antes.

Fontes: "Manual Técnico – Serviços Prestados" V1.8, esquemas XSD v2.04 e tabela de erros, na página da NFS-e do município.

## Como ligar

1. No emissor: inscrição municipal. No serviço: NBS, alíquota do ISS, IBS/CBS (CST, cClassTrib, cIndOp), PIS/COFINS em
   retenções federais e o **código do serviço na prefeitura** (atividade do cadastro municipal: CNAE + 2 dígitos; é outro
   código, diferente do municipal de 3 dígitos). A Central bloqueia a nota e diz o que falta.
2. Conferir sem emitir: `python -m app.cli conferir-guarulhos CNPJ`. Monta um RPS, valida no XSD e faz uma consulta.
3. No `.env` do backend: `GUARULHOS_PRODUCAO_HABILITADA=true`; para uma empresa só, `GUARULHOS_SOMENTE_CNPJS=CNPJ`.
4. Reiniciar a API e o worker. As demais travas de produção continuam valendo.

## Como funciona

- O RPS sai na série `GUARULHOS_SERIE` (20001), só da Central. O número da NFS-e é dado pela prefeitura.
- Certificado A1 da empresa na conexão e na assinatura (SHA-1, C14N inclusiva). Não há senha nem credenciamento.
- A resposta traz número e código de verificação. A chave de 50 dígitos vem do Sistema Nacional, onde a prefeitura registra a
  nota com DPS de série 10000 e número igual ao da NFS-e. A Central busca a chave e o XML oficial (na hora e depois a cada
  10 minutos ou mais) e só aceita se número, prestador, tomador e valor forem os da nota. Até lá a nota aparece autorizada,
  com número e sem PDF.
- Cancelamento só pelos motivos 1 (erro na emissão) e 2 (serviço não prestado), depois que a chave chegar.

## Segurança contra duplicidade

- Sem resposta clara, a nota fica como resultado incerto e a Central consulta a prefeitura pelo RPS; nunca reenvia sozinha.
- RPS repetido (E10) também vira consulta. Se a nota encontrada tiver outro valor ou tomador, fica bloqueada para conferência.

## Conferido (23/12/2026)

Em produção, só leitura: consultas por período, por faixa e por RPS, e a busca da chave no Sistema Nacional. Em homologação, o
RPS passou por cabeçalho, esquema e assinatura e parou em E361 (empresa não cadastrada naquele ambiente).

**Falta ver na prática:** a resposta de uma emissão e a de um cancelamento. A primeira nota de cada empresa deve ser
acompanhada. Não são enviados pela Central: retenção de tributos federais, serviço prestado fora de Guarulhos, ISS não
tributável, deduções e regime especial.
