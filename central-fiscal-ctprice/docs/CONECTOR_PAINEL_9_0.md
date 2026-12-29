# Conector da Central para o painel #9_0 (emissão no clique)

O painel #9_0 roda dentro do Claude e não consegue chamar a Central por HTTP comum. Ele pode, porém, chamar os
**conectores** do Claude de quem está usando. A Central agora é um conector (MCP com login OAuth). Com ele, o botão
**Executar API agora** manda o pedido para a Central na hora. A Central emite o que não tem nada a conferir, deixa
o resto aguardando aprovação (com o motivo) e devolve a situação de cada nota, que o painel grava.

Ninguém precisa processar a fila: não há rotina, intervalo nem Claude no meio.

## 1. Cadastrar o conector (administrador da organização no Claude)

Configurações da organização › Conectores › **Adicionar conector personalizado**:

| Campo | Valor |
|---|---|
| Nome | `Central Fiscal CT Price` (o painel chama o conector por este nome) |
| URL do servidor | `https://ctprice-nfe.duckdns.org/mcp` |

Não há client ID nem segredo: a Central cadastra o cliente sozinha (OAuth com cadastro dinâmico e PKCE).

## 2. Conectar (cada analista, uma vez)

Em Configurações › Conectores, clique em **Conectar** na "Central Fiscal CT Price". Abre a tela de login da
própria Central: e-mail, senha e o código MFA, se tiver. Precisa ter perfil **fiscal** ou **admin**, com acesso a
Emissões. Cada nota fica registrada na Central em nome de quem clicou. O acesso se renova sozinho por 30 dias de uso.

## 3. Ferramentas

| Ferramenta | O que faz |
|---|---|
| `emitir_notas_painel` | Recebe `{pedido}` e emite. Repetir o mesmo pedido não emite a nota outra vez. Num pedido novo, a nota descartada é criada de novo; a já emitida ou cancelada na prefeitura fica aguardando aprovação manual. Espera até ~25 s pelo número da NFS-e. |
| `situacao_pedido_painel` | Só consulta `{pedido}`: atualiza número ou motivo, sem criar nada. |
| `desistir_notas_painel` | Recebe `{pedido, notas: [ids]}` e desiste das notas indicadas que ainda não foram enviadas à Prefeitura (ficam `descartada`). Se a nota já saiu, nada muda e o `motivo` explica. |
| `ver_nota_painel` | Só consulta: recebe `{chave}` da NFS-e e devolve `{nota: {numero, chave, situacao, paginas}}`, com as páginas do DANFSe em PNG (base64). O arquivo continua guardado na Central. |

As três primeiras devolvem `{pedido}` atualizado, no mesmo formato da fila `config/automacoesExec`:

- `status`:
  - `executado`: tudo emitido;
  - `executando`: ainda emitindo;
  - `erro`: há nota aguardando aprovação ou pendente.
- `resultado`: o resumo.
- `passos`: passos novos acrescentados ao fim.
- `resultados`: para cada `nota.id`, `{st, numero, chave, motivo, em}`. O `st` vale `emitida`, `emitindo`,
  `aprovacao`, `pendente` ou `descartada`.

## 4. Mudança no painel (Marcelo)

**Declarar a capacidade** (`declare_capabilities` do artefato):

```json
{"mcp": {"servers": [{"server": "Central Fiscal CT Price",
                       "tools": ["emitir_notas_painel", "situacao_pedido_painel", "desistir_notas_painel",
                                 "ver_nota_painel"]}]}}
```

O que muda no botão:

1. O botão **Executar API agora** continua gravando o pedido na fila, como hoje (status `na-fila`).
2. Em seguida, chama a Central e grava a resposta no mesmo item da lista.

Esboço (confira os nomes exatos com `describe_capabilities` / `mcp`):

```js
async function enviarParaCentral(pedido) {
  const mcp = await claude.use("mcp");
  if (!mcp) return marcar(pedido.id, {status: "erro",
    resultado: "Conecte a Central Fiscal CT Price em Configurações › Conectores e execute de novo."});
  try {
    const r = await mcp.callTool("Central Fiscal CT Price", "emitir_notas_painel", {pedido});
    const novo = r.payload.pedido;            // {status, resultado, passos, resultados, ...}
    await marcar(pedido.id, {status: novo.status, resultado: novo.resultado,
                             passos: novo.passos, resultados: novo.resultados});
  } catch (e) {
    await marcar(pedido.id, {status: "erro", resultado: "Central não respondeu: " + (e.code || e.message)});
  }
}
// marcar(id, campos): relê config/automacoesExec, troca só o item da lista com esse id e grava com ifVersion.
```

**Atualizar situação:** para pedidos em `executando`, chame `situacao_pedido_painel` com o mesmo pedido ao abrir
a execução (ou num botão "Atualizar"). Grave a resposta do mesmo jeito.

**Desistir:** nas notas com `st` igual a `aprovacao`, `pendente` ou `emitindo`, mostre um botão **Desistir**. Depois da
confirmação, chame a Central e grave a resposta do mesmo jeito:

```js
async function desistirNaCentral(pedido, notaId) {
  const mcp = await claude.use("mcp");
  const r = await mcp.callTool("Central Fiscal CT Price", "desistir_notas_painel", {pedido, notas: [notaId]});
  const novo = r.payload.pedido;
  await marcar(pedido.id, {status: novo.status, resultado: novo.resultado,
                           passos: novo.passos, resultados: novo.resultados});
}
```

**Ver a nota:** no olhinho da nota emitida, chame `ver_nota_painel` com a chave gravada em `emissoes[mês].chave` e mostre
cada página como `<img src="data:image/png;base64,...">`. Não grave as imagens no banco do painel.

**Abrir sem o conector:** quem é convidado de outra organização não tem o conector no painel. Para todos, a janela do
olhinho mostra também o link `https://ctprice-nfe.duckdns.org/nota/<chave>`, que mostra a nota na tela (NFS-e e NF-e) com o botão **Baixar PDF**, sem login. Quem tem o
link vê aquela nota; não há lista nem busca. Só nota de produção, com limite por IP, fora dos buscadores e registrada na
auditoria (`documento.visto_pelo_link` e `documento.baixado_pelo_link`).

Só interromper o pedido na fila do painel não desiste da nota na Central.

## Segurança

- O login é o da Central (senha e MFA). O Claude nunca vê a senha, e a Central guarda só o hash dos tokens.
- O retorno do OAuth só é aceito para endereços do `claude.ai` / `claude.com` (`CONECTOR_REDIRECT_HOSTS`).
- Usuário inativo ou sem perfil fiscal/admin em Emissões perde o acesso na hora.
- As travas de produção, as regras de aprovação e a deduplicação são as mesmas da fila
  (`services/execucao_painel.py`).
- Toda chamada fica na auditoria da Central (`conector.autorizado`, `conector.pedido`, `job.painel`, `painel.desistencia`,
  `documento.visto_no_painel`).

## Servidor

No `.env` de produção: `PUBLIC_URL=https://ctprice-nfe.duckdns.org`. O Apache (Laragon) já repassa a porta 443 para
a 8000, inclusive `/mcp`, `/oauth/*` e `/.well-known/*`.
