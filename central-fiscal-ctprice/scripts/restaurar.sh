#!/usr/bin/env bash
# Restaura um backup criado por backup.sh em um banco VAZIO (ex.: ambiente de teste de restauração).
# Uso: BACKUP_SENHA_ARQUIVO=... DATABASE_URL_PG=postgresql://... STORAGE_DIR=... ./scripts/restaurar.sh arquivo.enc
set -euo pipefail
ARQ=${1:?arquivo .enc}
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass "file:${BACKUP_SENHA_ARQUIVO:?}" -in "$ARQ" | tar -C "$TMP" -xzf -
pg_restore --no-owner --clean --if-exists -d "${DATABASE_URL_PG:?}" "$TMP/banco.dump"
mkdir -p "${STORAGE_DIR:?}" && cp -rn "$TMP/storage/." "$STORAGE_DIR/"
echo "Restaurado. Verifique: contagem de fiscal_documents e hashes (python -m app.cli verificar-hashes)."
