<?php
/*
 * Radar Simples — tela para incluir ou trocar a chave de API do CNPJá.
 *
 * A chave é digitada no navegador, testada no CNPJá e gravada só na hospedagem,
 * no arquivo chave-cnpja.php (que não mostra nada se aberto pela web).
 * O acesso é protegido pela senha de configuração definida em config.php.
 */
header('Content-Type: text/html; charset=utf-8');
header('Cache-Control: no-store');
header('X-Frame-Options: DENY');
header('X-Content-Type-Options: nosniff');

$config = is_file(__DIR__ . '/config.php') ? require __DIR__ . '/config.php' : array();
if (!is_array($config)) $config = array();
$senhaConfig = isset($config['senha_configuracao']) ? (string)$config['senha_configuracao'] : '';
$base = isset($config['url_api']) && $config['url_api'] !== '' ? rtrim($config['url_api'], '/') : 'https://api.cnpja.com';
$arquivoChave = __DIR__ . '/chave-cnpja.php';
$pastaCache = __DIR__ . '/cache';
$arquivoTentativas = $pastaCache . '/configurar-tentativas.php';
$PREFIXO = "<?php exit; ?>\n";

function h($t) { return htmlspecialchars((string)$t, ENT_QUOTES, 'UTF-8'); }
function ler_tentativas($arq, $pref) {
    $t = @file_get_contents($arq);
    if ($t === false || strpos($t, $pref) !== 0) return array('n' => 0, 'ate' => 0);
    $d = json_decode(substr($t, strlen($pref)), true);
    return is_array($d) ? $d + array('n' => 0, 'ate' => 0) : array('n' => 0, 'ate' => 0);
}
function gravar_tentativas($arq, $pref, $d) {
    if (!is_dir(dirname($arq))) @mkdir(dirname($arq), 0755, true);
    @file_put_contents($arq, $pref . json_encode($d), LOCK_EX);
}
// Testa a chave sem custo: um CNPJ propositalmente inválido devolve 400 se a chave
// for aceita e 401 se não for. Requisições recusadas não são cobradas pelo CNPJá.
function testar_chave($base, $chave) {
    $url = $base . '/v2/establishments/00000000000000';
    $cab = array('Authorization: ' . $chave, 'Accept: application/json');
    $status = 0;
    if (function_exists('curl_init')) {
        $ch = curl_init($url);
        curl_setopt_array($ch, array(CURLOPT_RETURNTRANSFER => true, CURLOPT_HTTPHEADER => $cab, CURLOPT_CONNECTTIMEOUT => 10, CURLOPT_TIMEOUT => 30));
        curl_exec($ch);
        $status = (int)curl_getinfo($ch, CURLINFO_HTTP_CODE);
        curl_close($ch);
    } else {
        $ctx = stream_context_create(array('http' => array('method' => 'GET', 'header' => implode("\r\n", $cab), 'timeout' => 30, 'ignore_errors' => true)));
        @file_get_contents($url, false, $ctx);
        if (isset($http_response_header[0]) && preg_match('/\s(\d{3})\s?/', $http_response_header[0], $m)) $status = (int)$m[1];
    }
    return $status;
}

$msg = ''; $tipo = '';
$jaTem = is_file($arquivoChave) && is_string($c = include $arquivoChave) && trim($c) !== '';

if ($senhaConfig === '' || strpos($senhaConfig, 'DEFINA') !== false) {
    $msg = 'A senha de configuração não está definida no config.php.'; $tipo = 'erro';
} elseif ($_SERVER['REQUEST_METHOD'] === 'POST') {
    $tent = ler_tentativas($arquivoTentativas, $PREFIXO);
    if ($tent['ate'] > time()) {
        $msg = 'Muitas tentativas com a senha errada. Tente de novo em ' . ceil(($tent['ate'] - time()) / 60) . ' minuto(s).'; $tipo = 'erro';
    } elseif (!hash_equals($senhaConfig, (string)($_POST['senha'] ?? ''))) {
        sleep(1);
        $tent['n']++;
        if ($tent['n'] >= 5) { $tent = array('n' => 0, 'ate' => time() + 15 * 60); }
        gravar_tentativas($arquivoTentativas, $PREFIXO, $tent);
        $msg = 'Senha de configuração incorreta.'; $tipo = 'erro';
    } else {
        gravar_tentativas($arquivoTentativas, $PREFIXO, array('n' => 0, 'ate' => 0));
        $nova = trim((string)($_POST['chave'] ?? ''));
        $nova = preg_replace('/^bearer\s+/i', '', $nova);
        if ($nova === '' || preg_match('/\s/', $nova) || strlen($nova) > 200) {
            $msg = 'Cole a chave completa, sem espaços.'; $tipo = 'erro';
        } else {
            $st = testar_chave($base, $nova);
            if ($st === 401 || $st === 403) {
                $msg = 'O CNPJá recusou esta chave. Confira se copiou a chave inteira da plataforma nova (cnpja.com → Ajustes → Chaves de API).'; $tipo = 'erro';
            } elseif ($st === 0) {
                $msg = 'Não foi possível falar com o CNPJá agora para testar a chave. Tente de novo em instantes.'; $tipo = 'erro';
            } else {
                $conteudo = "<?php\n// Chave da API do CNPJá, gravada pela tela configurar.php em " . date('d/m/Y H:i') . ".\nreturn " . var_export($nova, true) . ";\n";
                if (@file_put_contents($arquivoChave, $conteudo, LOCK_EX) === false) {
                    $msg = 'A hospedagem não permitiu gravar o arquivo chave-cnpja.php nesta pasta. Verifique as permissões da pasta radarsimples.'; $tipo = 'erro';
                } else {
                    @chmod($arquivoChave, 0640);
                    // Limpa o cache de resultados para as próximas consultas já usarem a chave nova.
                    foreach (glob($pastaCache . '/cnpj-*.php') ?: array() as $f) @unlink($f);
                    @unlink($pastaCache . '/api-modo.php');
                    $jaTem = true;
                    $msg = 'Chave salva e testada com sucesso. O Radar Simples já está consultando com ela.'; $tipo = 'ok';
                }
            }
        }
    }
}
?><!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <meta name="robots" content="noindex, nofollow" />
  <title>Configurar chave — Radar Simples</title>
  <style>
    :root { --bg:#04382b; --text:#f3fbf7; --muted:#bfe3d4; --border:rgba(160,240,205,.3); --accent:#10b947; --accent-hi:#2bd965; --ok:#4ade80; --bad:#fca5a5; }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: Inter, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: var(--text); min-height: 100vh;
      background: linear-gradient(160deg, #02583f 0%, #016147 45%, #06523f 100%); background-color: var(--bg);
      display: grid; place-items: center; padding: 24px 16px; line-height: 1.5; }
    .card { width: 100%; max-width: 520px; background: rgba(6,82,62,.55); border: 1px solid var(--border); border-radius: 18px; padding: 28px; }
    img { height: 30px; margin-bottom: 18px; }
    h1 { font-size: 22px; margin-bottom: 6px; }
    p { color: var(--muted); font-size: 14px; }
    label { display: block; font-size: 13px; font-weight: 600; margin: 18px 0 6px; }
    input { width: 100%; padding: 12px 14px; border-radius: 10px; border: 1px solid var(--border); background: rgba(3,52,40,.6); color: var(--text); font-size: 15px; outline: none; }
    input:focus { border-color: #3ee07a; }
    button { margin-top: 20px; width: 100%; padding: 13px; border: none; border-radius: 10px; font-size: 16px; font-weight: 700; color: #fff; cursor: pointer;
      background: linear-gradient(180deg, var(--accent-hi), var(--accent)); }
    .msg { margin-top: 18px; padding: 12px 14px; border-radius: 10px; font-size: 14px; }
    .msg.ok { background: rgba(74,222,128,.15); border: 1px solid var(--ok); }
    .msg.erro { background: rgba(252,165,165,.12); border: 1px solid var(--bad); }
    .status { margin-top: 14px; font-size: 13px; }
    a { color: #3ee07a; }
  </style>
</head>
<body>
  <main class="card">
    <img src="assets/logo-ct-price.png" alt="CT Price" />
    <h1>Configurar chave do CNPJá</h1>
    <p>Cole a chave de API da sua conta do CNPJá. Ela é testada e gravada só nesta hospedagem; ninguém que acessa o Radar consegue vê-la.</p>
    <p class="status"><?= $jaTem ? '✔ Já existe uma chave configurada. Enviar uma nova substitui a atual.' : 'Nenhuma chave configurada ainda.' ?></p>
    <?php if ($msg): ?><div class="msg <?= h($tipo) ?>"><?= h($msg) ?><?php if ($tipo === 'ok'): ?> <a href="./">Abrir o Radar Simples</a><?php endif; ?></div><?php endif; ?>
    <form method="post" autocomplete="off">
      <label for="senha">Senha de configuração</label>
      <input type="password" id="senha" name="senha" required />
      <label for="chave">Chave de API do CNPJá</label>
      <input type="password" id="chave" name="chave" required placeholder="cole a chave aqui" />
      <button type="submit">Testar e salvar chave</button>
    </form>
    <p class="status">A senha de configuração está no arquivo LEIA-ME que veio com o pacote. <a href="./">Voltar ao Radar</a></p>
  </main>
</body>
</html>
