#!/usr/bin/env bash
# Backup criptografado: banco (pg_dump) + armazenamento de XML/PDF.
# Uso: BACKUP_SENHA_ARQUIVO=/root/.ctprice-backup-pass ./scripts/backup.sh /caminho/destino
# Restauração testada: ver docs/MANUAL_OPERADOR.md, seção "Backup e restauração".
set -euo pipefail
DEST=${1:-./backups}; mkdir -p "$DEST"
DATA=$(date +%Y%m%d-%H%M%S)
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
if docker compose ps db >/dev/null 2>&1; then
  docker compose exec -T db pg_dump -U ctprice -Fc ctprice > "$TMP/banco.dump"
  docker compose cp api:/data/storage "$TMP/storage" >/dev/null
else
  pg_dump -Fc "${DATABASE_URL_PG:?defina DATABASE_URL_PG (formato libpq)}" > "$TMP/banco.dump"
  cp -r "${STORAGE_DIR:?defina STORAGE_DIR}" "$TMP/storage"
fi
tar -C "$TMP" -czf - banco.dump storage | \
  openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass "file:${BACKUP_SENHA_ARQUIVO:?arquivo com a senha do backup}" \
  -out "$DEST/ctprice-nfse-$DATA.tar.gz.enc"
echo "Backup criado: $DEST/ctprice-nfse-$DATA.tar.gz.enc"
