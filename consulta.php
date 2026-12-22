<?php
/*
 * Intermediário do Radar Simples (Simples Nacional: Puro ou Híbrido).
 *
 * A página (index.html / simples.html) chama este arquivo com ?cnpj=XXXXXXXXXXXXXX.
 * Ele consulta a API do CNPJá usando a chave guardada em config.php, que nunca
 * chega ao navegador, e devolve só os dados que a página precisa.
 *
 * Não é preciso editar este arquivo: a chave e os ajustes ficam em config.php.
 */

header('Content-Type: application/json; charset=utf-8');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');

function responder($status, $corpo) {
    http_response_code($status);
    echo json_encode($corpo, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}
function erro($status, $codigo, $mensagem) {
    responder($status, array('ok' => false, 'codigo' => $codigo, 'erro' => $mensagem));
}

if ($_SERVER['REQUEST_METHOD'] !== 'GET') {
    erro(405, 'METODO', 'Método não permitido.');
}

// ---------- Configuração ----------
$arquivoConfig = __DIR__ . '/config.php';
if (!is_file($arquivoConfig)) {
    erro(503, 'SEM_CONFIG', 'O arquivo config.php não foi encontrado na hospedagem.');
}
$config = require $arquivoConfig;
if (!is_array($config)) $config = array();
$chave = isset($config['chave_cnpja']) ? trim((string)$config['chave_cnpja']) : '';
// A chave salva pela tela configurar.php tem prioridade sobre a do config.php.
$arquivoChave = __DIR__ . '/chave-cnpja.php';
if (is_file($arquivoChave)) {
    $chaveSalva = include $arquivoChave;
    if (is_string($chaveSalva) && trim($chaveSalva) !== '') $chave = trim($chaveSalva);
}
if ($chave === '' || strpos($chave, 'COLE_SUA_CHAVE') !== false) {
    erro(503, 'SEM_CHAVE', 'A chave do CNPJá ainda não foi configurada. Abra configurar.php para incluir a chave.');
}
$idadeMaxima    = isset($config['idade_maxima_regime']) ? trim((string)$config['idade_maxima_regime']) : '';
$usarCreditos   = !empty($config['usar_creditos']);
// Chave opcional da plataforma anterior do CNPJá (legacy.cnpja.com), usada só quando a
// cota gratuita do mês na nova plataforma acaba: aí a consulta segue grátis pelo cache.
$chaveLegado    = isset($config['chave_cnpja_legado']) ? trim((string)$config['chave_cnpja_legado']) : '';
if (strpos($chaveLegado, 'COLE_') !== false) $chaveLegado = '';
$cacheHoras     = isset($config['cache_horas']) ? max(0, (int)$config['cache_horas']) : 24;
$limiteMinuto   = isset($config['limite_por_minuto']) ? max(0, (int)$config['limite_por_minuto']) : 30;
$pastaCache     = __DIR__ . '/cache';

// ---------- Proteção contra uso por outros sites ----------
// Navegadores atuais informam de onde veio a chamada; chamadas de outros sites são recusadas.
if (!empty($_SERVER['HTTP_SEC_FETCH_SITE']) && !in_array($_SERVER['HTTP_SEC_FETCH_SITE'], array('same-origin', 'none'), true)) {
    erro(403, 'ORIGEM', 'Consulta permitida apenas a partir desta página.');
}

// ---------- CNPJ ----------
$cnpj = isset($_GET['cnpj']) ? strtoupper(preg_replace('/[^0-9A-Za-z]/', '', (string)$_GET['cnpj'])) : '';
if (!preg_match('/^[0-9A-Z]{12}[0-9]{2}$/', $cnpj)) {
    erro(400, 'CNPJ_INVALIDO', 'CNPJ inválido.');
}

// ---------- Pasta de trabalho (cache e limite por IP) ----------
function preparar_pasta($pasta) {
    if (!is_dir($pasta) && !@mkdir($pasta, 0755, true)) return false;
    $ht = $pasta . '/.htaccess';
    if (!is_file($ht)) @file_put_contents($ht, "Require all denied\nDeny from all\n");
    $idx = $pasta . '/index.html';
    if (!is_file($idx)) @file_put_contents($idx, '');
    return is_writable($pasta);
}
$temPasta = preparar_pasta($pastaCache);

// Os arquivos começam com "<?php exit;" para que, mesmo se acessados pela web, não mostrem nada.
$PREFIXO = "<?php exit; ?>\n";
function ler_arquivo($caminho, $prefixo) {
    $txt = @file_get_contents($caminho);
    if ($txt === false || strpos($txt, $prefixo) !== 0) return null;
    return json_decode(substr($txt, strlen($prefixo)), true);
}
function gravar_arquivo($caminho, $prefixo, $dados) {
    @file_put_contents($caminho, $prefixo . json_encode($dados, JSON_UNESCAPED_UNICODE), LOCK_EX);
}

// Cache do resultado: evita gastar consultas do plano com o mesmo CNPJ.
$arquivoCache = $pastaCache . '/cnpj-' . $cnpj . '.php';
if ($temPasta && $cacheHoras > 0 && is_file($arquivoCache) && (time() - filemtime($arquivoCache)) < $cacheHoras * 3600) {
    $guardado = ler_arquivo($arquivoCache, $PREFIXO);
    if (is_array($guardado)) responder(200, array('ok' => true, 'cache' => true, 'dados' => $guardado));
}

// Limite de consultas por IP, para ninguém esgotar a cota da conta.
if ($temPasta && $limiteMinuto > 0) {
    $ip = isset($_SERVER['REMOTE_ADDR']) ? $_SERVER['REMOTE_ADDR'] : 'desconhecido';
    $arquivoIp = $pastaCache . '/ip-' . substr(hash('sha256', $ip), 0, 16) . '.php';
    $minuto = (int)floor(time() / 60);
    $cont = ler_arquivo($arquivoIp, $PREFIXO);
    if (!is_array($cont) || !isset($cont['m']) || $cont['m'] !== $minuto) $cont = array('m' => $minuto, 'n' => 0);
    if ($cont['n'] >= $limiteMinuto) {
        header('Retry-After: ' . (60 - time() % 60));
        erro(429, 'LIMITE_LOCAL', 'Muitas consultas seguidas. Aguarde alguns segundos.');
    }
    $cont['n']++;
    gravar_arquivo($arquivoIp, $PREFIXO, $cont);
}

// ---------- Consulta ao CNPJá ----------
// Funciona com os dois tipos de chave do CNPJá:
//   v2     - API atual   (api.cnpja.com/v2/establishments/...)
//   legado - API anterior (api.cnpja.com/office/...?simples=true&simplesHistory=true)
// Com 'api' => 'auto' (padrão), tenta a v2 e, se a chave for recusada, usa a anterior.
$base = isset($config['url_api']) && $config['url_api'] !== '' ? rtrim($config['url_api'], '/') : 'https://api.cnpja.com';
$modoApi = isset($config['api']) ? strtolower(trim((string)$config['api'])) : 'auto';
if (!in_array($modoApi, array('auto', 'v2', 'legado'), true)) $modoApi = 'auto';
$cabecalhos = array('Authorization: ' . $chave, 'Accept: application/json', 'Accept-Language: pt-BR');

function chamar_api($url, $cabecalhos) {
    $status = 0; $corpo = false;
    if (function_exists('curl_init')) {
        $ch = curl_init($url);
        curl_setopt_array($ch, array(
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_HTTPHEADER     => $cabecalhos,
            CURLOPT_CONNECTTIMEOUT => 10,
            CURLOPT_TIMEOUT        => 70,
        ));
        $corpo = curl_exec($ch);
        $status = (int)curl_getinfo($ch, CURLINFO_HTTP_CODE);
        curl_close($ch);
    } else {
        $ctx = stream_context_create(array('http' => array(
            'method' => 'GET', 'header' => implode("\r\n", $cabecalhos), 'timeout' => 70, 'ignore_errors' => true,
        )));
        $corpo = @file_get_contents($url, false, $ctx);
        if (isset($http_response_header[0]) && preg_match('/\s(\d{3})\s?/', $http_response_header[0], $m)) $status = (int)$m[1];
    }
    if ($corpo === false || $status === 0) erro(502, 'CONEXAO', 'Não foi possível conectar ao serviço de consulta. Tente novamente.');
    return array($status, json_decode($corpo, true));
}

function tratar_erros($status, $json, $legado) {
    $msg = is_array($json) && isset($json['message']) ? strtolower((string)$json['message']) : '';
    if ($status === 404) erro(404, 'NAO_ENCONTRADO', 'CNPJ não encontrado na Receita Federal.');
    if ($status === 401) erro(502, 'CHAVE_INVALIDA', 'A chave do CNPJá em config.php é inválida ou foi revogada.');
    if ($status === 402 || ($status === 429 && strpos($msg, 'credit') !== false)) {
        erro(502, 'COTA_ESGOTADA', 'Os créditos ou a cota mensal da conta CNPJá acabaram.');
    }
    if ($status === 429) { header('Retry-After: 20'); erro(429, 'LIMITE', 'Limite de consultas por minuto atingido. Aguarde alguns segundos.'); }
    if ($status === 503) erro(502, 'FONTE_INDISPONIVEL', 'O Simples Nacional está temporariamente indisponível. Tente novamente em instantes.');
    if (($status !== 200 && $status !== 206) || !is_array($json)) {
        erro(502, 'ERRO_FONTE', 'O serviço de consulta respondeu com erro (HTTP ' . $status . '). Tente novamente.');
    }
}

// Converte a resposta da API v2 para o formato usado pela página.
function normalizar_v2($cnpj, $json, $status) {
    $empresa = isset($json['company']) && is_array($json['company']) ? $json['company'] : array();
    $regime = isset($empresa['taxRegime']) && is_array($empresa['taxRegime']) ? $empresa['taxRegime'] : null;
    $timeline = array();
    if ($regime && isset($regime['timeline']) && is_array($regime['timeline'])) {
        foreach ($regime['timeline'] as $t) {
            $timeline[] = array(
                'tipo'    => isset($t['type']['code']) ? $t['type']['code'] : '',
                'inicio'  => isset($t['startDate']) ? $t['startDate'] : null,
                'fim'     => isset($t['endDate']) ? $t['endDate'] : null,
                'detalhe' => isset($t['details']) ? $t['details'] : null,
            );
        }
    }
    return array(
        'cnpj'       => $cnpj,
        'nome'       => isset($empresa['legalName']) ? $empresa['legalName'] : '',
        'fantasia'   => isset($json['tradeName']) ? $json['tradeName'] : '',
        'situacao'   => isset($json['status']['label']) ? $json['status']['label'] : '',
        'cidade'     => isset($json['address']['city']) ? $json['address']['city'] : '',
        'uf'         => isset($json['address']['state']) ? $json['address']['state'] : '',
        'atualizado' => $regime && isset($regime['updatedAt']) ? $regime['updatedAt'] : (isset($json['updatedAt']) ? $json['updatedAt'] : ''),
        'regime'     => $regime ? array(
            'codigo'       => isset($regime['type']['code']) ? $regime['type']['code'] : '',
            'nome'         => isset($regime['type']['label']) ? $regime['type']['label'] : '',
            'simplesDesde' => isset($regime['simplesNacionalStartDate']) ? $regime['simplesNacionalStartDate'] : null,
            'simeiDesde'   => isset($regime['simeiStartDate']) ? $regime['simeiStartDate'] : null,
            'ibsDesde'     => isset($regime['regularIbsStartDate']) ? $regime['regularIbsStartDate'] : null,
            'cbsDesde'     => isset($regime['regularCbsStartDate']) ? $regime['regularCbsStartDate'] : null,
            'timeline'     => $timeline,
        ) : null,
        'parcial'    => $status === 206,
        'api'        => 'v2',
    );
}

// Converte a resposta da API anterior (office + simples + simplesHistory) para o mesmo formato.
function normalizar_legado($cnpj, $json) {
    $empresa = isset($json['company']) && is_array($json['company']) ? $json['company'] : array();
    $simples = isset($empresa['simples']) && is_array($empresa['simples']) ? $empresa['simples'] : null;
    $simei   = isset($empresa['simei']) && is_array($empresa['simei']) ? $empresa['simei'] : array();
    $regime = null;
    if ($simples && isset($simples['optant'])) {
        $timeline = array();
        if (isset($simples['events']) && is_array($simples['events'])) {
            foreach ($simples['events'] as $ev) {
                $trib = strtoupper(isset($ev['regime']) ? (string)$ev['regime'] : '');
                $texto = isset($ev['text']) ? (string)$ev['text'] : '';
                if (($trib !== 'IBS' && $trib !== 'CBS') || stripos($texto, 'regime regular') === false) continue;
                $cancelado = preg_match('/cancel|ren[uú]nc|desist|exclus/iu', $texto);
                $timeline[] = array(
                    'tipo'    => 'REGULAR_' . $trib . '_OPTION' . ($cancelado ? '_CANCELLATION' : ''),
                    'inicio'  => isset($ev['from']) ? $ev['from'] : null,
                    'fim'     => isset($ev['until']) ? $ev['until'] : null,
                    'detalhe' => $texto,
                );
            }
        }
        $mei = !empty($simei['optant']);
        $regime = array(
            'codigo'       => $simples['optant'] ? ($mei ? 'SIMPLES_NACIONAL_SIMEI' : 'SIMPLES_NACIONAL') : 'NAO_OPTANTE',
            'nome'         => '',
            'simplesDesde' => isset($simples['since']) ? $simples['since'] : null,
            'simeiDesde'   => isset($simei['since']) ? $simei['since'] : null,
            'ibsDesde'     => null,
            'cbsDesde'     => null,
            'timeline'     => $timeline,
        );
    }
    return array(
        'cnpj'       => $cnpj,
        'nome'       => isset($empresa['name']) ? $empresa['name'] : '',
        'fantasia'   => isset($json['alias']) ? $json['alias'] : '',
        'situacao'   => isset($json['status']['text']) ? $json['status']['text'] : '',
        'cidade'     => isset($json['address']['city']) ? $json['address']['city'] : '',
        'uf'         => isset($json['address']['state']) ? $json['address']['state'] : '',
        'atualizado' => isset($json['updated']) ? $json['updated'] : '',
        'regime'     => $regime,
        'parcial'    => !empty($json['stale']),
        'api'        => 'legado',
    );
}

// Lembra qual API aceitou a chave, para não tentar a outra a cada consulta.
$arquivoModo = $pastaCache . '/api-modo.php';
if ($modoApi === 'auto' && $temPasta) {
    $lembrado = ler_arquivo($arquivoModo, $PREFIXO);
    if (is_array($lembrado) && isset($lembrado['modo'], $lembrado['chave']) && $lembrado['chave'] === substr(hash('sha256', $chave), 0, 16)) {
        $modoApi = $lembrado['modo'];
    }
}
$dias = preg_match('/^(\d+)\s*d?$/i', $idadeMaxima, $m) ? (int)$m[1] : 0;

$dados = null;
if ($modoApi === 'auto' || $modoApi === 'v2') {
    $url = $base . '/v2/establishments/' . $cnpj . '?expand=company.taxRegime&company.taxRegime.view=DETAILED';
    if ($idadeMaxima !== '') $url .= '&company.taxRegime.maxAge=' . rawurlencode($dias > 0 ? $dias . 'd' : $idadeMaxima);
    list($status, $json) = chamar_api($url, $cabecalhos);
    if ($modoApi === 'auto' && ($status === 401 || $status === 403)) {
        $modoApi = 'legado'; // chave da API anterior: tenta o outro formato
    } elseif ($status === 402) {
        // Cota gratuita do mês esgotada na nova plataforma: segue pelo modo gratuito
        // (cache da plataforma anterior e dados abertos da Receita), sem cobrança.
        $cotaEsgotada = true;
    } else {
        tratar_erros($status, $json, false);
        $dados = normalizar_v2($cnpj, $json, $status);
        if ($temPasta) gravar_arquivo($arquivoModo, $PREFIXO, array('modo' => 'v2', 'chave' => substr(hash('sha256', $chave), 0, 16)));
    }
}
if ($dados === null) {
    // API anterior. Modo gratuito (padrão): usa só o cache do CNPJá (strategy=CACHE),
    // que não gasta créditos. Se o CNPJ não estiver no cache, recorre aos dados
    // abertos da Receita pela BrasilAPI (também grátis), que dizem se é optante,
    // mas não trazem a opção pelo regime regular de IBS/CBS.
    $estrategia = $usarCreditos ? ($dias > 0 ? '&maxAge=' . $dias : '') : '&strategy=CACHE';

    $cotaEsgotada = !empty($cotaEsgotada);
    if ($cotaEsgotada) $estrategia = '&strategy=CACHE'; // nunca gasta créditos no plano de reserva
    $chaveSimples = $cotaEsgotada ? $chaveLegado : $chave;
    if ($chaveSimples !== '') {
        $cabSimples = array('Authorization: ' . $chaveSimples, 'Accept: application/json', 'Accept-Language: pt-BR');
        list($stSimples, $jsSimples) = chamar_api($base . '/simples?taxId=' . $cnpj . '&history=true' . $estrategia, $cabSimples);
        if ($cotaEsgotada && in_array($stSimples, array(401, 402, 403, 429), true)) { $stSimples = 404; $jsSimples = null; }
    } else {
        $stSimples = 404; $jsSimples = null; // sem chave de reserva: só dados abertos
    }
    if ($stSimples !== 404) tratar_erros($stSimples, $jsSimples, true);
    if ($temPasta && !$cotaEsgotada) gravar_arquivo($arquivoModo, $PREFIXO, array('modo' => 'legado', 'chave' => substr(hash('sha256', $chave), 0, 16)));

    // Cadastro (nome, situação, cidade): dados abertos da Receita pela BrasilAPI, grátis e
    // sem contar no limite por minuto do CNPJá. Se a BrasilAPI falhar, usa o cache do CNPJá.
    $urlAberto = isset($config['url_dados_abertos']) && $config['url_dados_abertos'] !== '' ? rtrim($config['url_dados_abertos'], '/') : 'https://brasilapi.com.br/api/cnpj/v1';
    list($stAberto, $jsAberto) = chamar_api($urlAberto . '/' . $cnpj, array('Accept: application/json'));
    $aberto = ($stAberto === 200 && is_array($jsAberto)) ? $jsAberto : null;
    $office = null;
    if (!$aberto && $stAberto !== 404) {
        if ($chaveSimples !== '') list($stOffice, $jsOffice) = chamar_api($base . '/office/' . $cnpj . '?strategy=CACHE', $cabSimples);
        else { $stOffice = 0; $jsOffice = null; }
        if ($stOffice === 200 && is_array($jsOffice)) $office = $jsOffice;
    }
    if ($stSimples === 404 && !$office && !$aberto) {
        erro(404, 'NAO_ENCONTRADO', 'CNPJ não encontrado na Receita Federal.');
    }

    if (!$aberto && $office) {
        $base_dados = normalizar_legado($cnpj, $office);
    } else {
        $base_dados = array(
            'cnpj'       => $cnpj,
            'nome'       => isset($aberto['razao_social']) ? $aberto['razao_social'] : '',
            'fantasia'   => isset($aberto['nome_fantasia']) ? $aberto['nome_fantasia'] : '',
            'situacao'   => isset($aberto['descricao_situacao_cadastral']) ? ucfirst(strtolower($aberto['descricao_situacao_cadastral'])) : '',
            'cidade'     => isset($aberto['municipio']) ? $aberto['municipio'] : '',
            'uf'         => isset($aberto['uf']) ? $aberto['uf'] : '',
            'atualizado' => '',
            'regime'     => null,
            'parcial'    => false,
            'api'        => 'legado',
        );
    }

    if ($stSimples === 200 && is_array($jsSimples)) {
        // Mesmo formato da consulta por office com simples=true
        $comSimples = normalizar_legado($cnpj, array('company' => array(
            'simples' => isset($jsSimples['simples']) ? $jsSimples['simples'] : null,
            'simei'   => isset($jsSimples['simei']) ? $jsSimples['simei'] : null,
        )));
        $base_dados['regime'] = $comSimples['regime'];
        if (!empty($jsSimples['updated'])) $base_dados['atualizado'] = $jsSimples['updated'];
        $base_dados['fonte'] = 'cnpja';
    } elseif ($aberto && array_key_exists('opcao_pelo_simples', $aberto)) {
        $optante = $aberto['opcao_pelo_simples'] === true;
        $mei = !empty($aberto['opcao_pelo_mei']);
        $base_dados['regime'] = array(
            'codigo'       => $optante ? ($mei ? 'SIMPLES_NACIONAL_SIMEI' : 'SIMPLES_NACIONAL') : 'NAO_OPTANTE',
            'nome'         => '',
            'simplesDesde' => isset($aberto['data_opcao_pelo_simples']) ? $aberto['data_opcao_pelo_simples'] : null,
            'simeiDesde'   => isset($aberto['data_opcao_pelo_mei']) ? $aberto['data_opcao_pelo_mei'] : null,
            'ibsDesde'     => null,
            'cbsDesde'     => null,
            'timeline'     => array(),
            'semIbsCbs'    => true, // dados abertos não informam a opção pelo regime regular
        );
        $base_dados['fonte'] = 'dados-abertos';
    }
    if ($cotaEsgotada) $base_dados['aviso'] = 'A cota gratuita do mês no CNPJá acabou; resultado obtido pelo modo gratuito de reserva.';
    $dados = $base_dados;
}

if ($temPasta && $cacheHoras > 0 && empty($dados['parcial']) && $dados['regime']) gravar_arquivo($arquivoCache, $PREFIXO, $dados);
responder(200, array('ok' => true, 'cache' => false, 'dados' => $dados));
