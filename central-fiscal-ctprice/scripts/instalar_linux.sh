#!/usr/bin/env bash
# Instalação nativa em Linux (Ubuntu/Debian) em /opt/ctprice-nfse. Rode como root.
# Pré-requisitos: python3.11+, python3-venv, nodejs 20+, PostgreSQL 14+ acessível.
set -euo pipefail
DEST=/opt/ctprice-nfse
id ctprice >/dev/null 2>&1 || useradd -r -m -d "$DEST" -s /usr/sbin/nologin ctprice
mkdir -p "$DEST"
cp -r backend frontend deploy xsd modelos docs .env.example "$DEST"/
cd "$DEST"
[ -f .env ] || { cp .env.example .env; chmod 600 .env; echo ">> Edite $DEST/.env (DATABASE_URL, MASTER_KEY, etc.) e rode o script novamente."; exit 1; }
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r backend/requirements.txt
(cd frontend && npm ci --no-audit --no-fund && npm run build)
mkdir -p storage && chown -R ctprice:ctprice storage && chmod 700 storage
set -a; . ./.env; set +a
(cd backend && STORAGE_DIR="$DEST/storage" ../.venv/bin/alembic upgrade head && ../.venv/bin/python -m app.cli bootstrap)
echo "STORAGE_DIR=$DEST/storage" >> .env
echo "XSD_DIR=$DEST/xsd" >> .env
cp deploy/systemd/*.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now ctprice-api ctprice-worker
echo ">> Pronto. Configure um proxy HTTPS (Caddy/Nginx) para 127.0.0.1:8000."
