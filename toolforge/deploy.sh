#!/bin/bash
# Deploy/sync script for Toolforge.
#
# Usage (from a Toolforge webservice shell or via `toolforge webservice python3.13 shell`):
#   ./toolforge/deploy.sh
#
# This copies the repository into the expected Toolforge layout:
#   $HOME/www/python/src        -> application code (app.py entry point)
#   $HOME/www/python/static     -> served by uWSGI (configured in uwsgi.ini)
#   $HOME/www/python/requirements.txt
#
# Then restart the webservice so uWSGI picks up the new code:
#   toolforge webservice python3.13 restart
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WWW_PYTHON="${HOME}/www/python"
SRC_DEST="${WWW_PYTHON}/src"

echo "Deploying from ${SRC_DIR} to ${SRC_DEST}"

mkdir -p "${WWW_PYTHON}"

# Sync application source (excludes local/ignored files).
rsync -a --delete \
  --exclude '.git' \
  --exclude 'venv' \
  --exclude '__pycache__' \
  --exclude 'data' \
  --exclude 'uploads' \
  --exclude '.env' \
  "${SRC_DIR}/" "${SRC_DEST}/"

echo "Synced. Installed layout:"
ls -1 "${SRC_DEST}"

echo
echo "Next steps:"
echo "  1) Bootstrap the venv (only once, or when requirements change):"
echo "     toolforge webservice python3.13 shell"
echo "         cd \$HOME/www/python"
echo "         python3 -m venv venv"
echo "         source venv/bin/activate"
echo "         pip install --upgrade pip wheel"
echo "         pip install -r src/requirements.txt"
echo "         exit"
echo "  2) Restart the webservice:"
echo "     toolforge webservice python3.13 restart"
