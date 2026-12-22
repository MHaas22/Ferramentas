<?php
/*
 * Configuração do Radar Simples.
 *
 * Na hospedagem, este arquivo deve se chamar config.php e ficar na mesma pasta
 * que consulta.php. Ele nunca é mostrado a quem acessa a página.
 */
return array(

    // Chave de API da conta do CNPJá na plataforma nova (cnpja.com → Ajustes → Chaves de API).
    // Cole a chave entre as aspas, sem espaços e sem a palavra "Bearer".
    // No plano Free, traz Puro/Híbrido sem custo até a cota do mês.
    'chave_cnpja' => 'COLE_SUA_CHAVE_NOVA_AQUI',

    // Opcional: chave da plataforma anterior (legacy.cnpja.com). Só é usada quando a
    // cota gratuita do mês acaba, para seguir consultando de graça pelo cache.
    'chave_cnpja_legado' => '6e92a1cd-0b36-4e2c-833d-b9321c9fa986-a3b5d6a4-addf-4192-8c9d-8cd10ec57027',

    // Senha para abrir a tela configurar.php e incluir ou trocar a chave pelo navegador.
    'senha_configuracao' => 'DEFINA_UMA_SENHA',

    // Idade máxima aceita para a informação do Simples, como '30d' (30 dias) ou '7d'.
    // Vazio = padrão do CNPJá (45 dias). Valores menores deixam o dado mais atual,
    // mas gastam mais consultas em tempo real do seu plano.
    'idade_maxima_regime' => '',

    // Por quantas horas o resultado de um CNPJ fica guardado na hospedagem,
    // para não gastar outra consulta do plano com o mesmo CNPJ. 0 = não guardar.
    'cache_horas' => 24,

    // Máximo de consultas por minuto vindas de um mesmo computador. 0 = sem limite.
    'limite_por_minuto' => 30,

    // Qual versão da API do CNPJá usar: 'auto' (recomendado), 'v2' (atual) ou 'legado'
    // (contas da versão anterior, legacy.cnpja.com). Em 'auto', a página descobre sozinha.
    'api' => 'v2',

    // false (recomendado) = modo gratuito: usa só dados que o CNPJá já tem guardados
    // e os dados abertos da Receita, sem gastar créditos. true = quando o CNPJá não
    // tiver o dado guardado, busca na hora na Receita e gasta créditos da conta.
    // (Vale para chaves da versão anterior do CNPJá, legacy.cnpja.com.)
    'usar_creditos' => false,
);
