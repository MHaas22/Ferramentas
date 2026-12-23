# NFS-e pela prefeitura de Campo Grande/MS

Empresas de Campo Grande **fora do Simples Nacional** não são atendidas pelo Emissor Nacional (rejeição E0039). Desde
01/10/2026 elas emitem no sistema do município, no mesmo padrão da DPS nacional v1.01 com IBS/CBS. Com o canal ligado, a
Central envia a nota dessas empresas direto à prefeitura; as demais seguem pela SEFIN Nacional.

Fontes oficiais: [manuais](https://www.campogrande.ms.gov.br/sefaz/manuais-nota-fiscal/) (Guia de Utilização da API V7,
08/2026; o V1 tem um endereço que não vale mais) e
[cronograma](https://www.campogrande.ms.gov.br/sefaz/reforma-tributaria-do-consumo/).

## Como ligar

1. Completar o cadastro: inscrição municipal no emissor; no serviço, código municipal, NBS, alíquota do ISS e IBS/CBS
   (CST, cClassTrib, cIndOp). A Central bloqueia a nota e diz o que falta.
2. Testar sem valor fiscal: `python -m app.cli teste-prefeitura-cg CNPJ`; com `--enviar`, manda à homologação.
3. No `.env`: `PREFEITURA_CG_PRODUCAO_HABILITADA=true`. Para começar com uma empresa, `PREFEITURA_CG_SOMENTE_CNPJS=CNPJ`.
4. Reiniciar a API e o worker. As demais travas de produção continuam valendo.

## O que muda na nota

| | SEFIN Nacional | Prefeitura |
|---|---|---|
| Série da DPS | a do emissor | `PREFEITURA_CG_SERIE` (20001), só da Central |
| Inscrição municipal e alíquota do ISS | não vão | vão |
| Assinatura | SHA-256, C14N exclusiva | SHA-1, C14N inclusiva |
| Leiaute em homologação | NT 009 | v1.01 |

A nota guarda por onde saiu, e consulta e cancelamento vão sempre para o mesmo lugar.

## Segurança contra duplicidade

- Sem resposta clara, a nota fica como resultado incerto e a Central consulta a prefeitura pela DPS; nunca reenvia sozinha.
- Resposta com a nota de outra DPS é descartada (já aconteceu em outro município com o mesmo sistema).
- Recusa de uma DPS que já gerou nota é tratada como E0014: a Central confere se é a mesma nota.

## Conferido em homologação (23/12/2026)

Emissão, consulta pela DPS, consulta pela chave, DPS inexistente e cancelamento (motivo 9) responderam como esperado, com
a série 20001 e só o certificado A1 da empresa, sem credenciamento. A chave vem com o prefixo `NFS`, que a Central retira,
e o cancelamento responde HTTP 200 (o manual diz 201).

Falta conhecer o corpo real de uma recusa e os outros motivos de cancelamento aceitos.
