#!/bin/sh
# El volumen de palabras nuevas llega como root. El proceso sigue como nobody.
set -eu
mkdir -p /app/catalogo/datos
chown nobody:nogroup /app/catalogo/datos
cd /app
export PYTHONPATH=/app
export PYTHONDONTWRITEBYTECODE=1
exec setpriv --reuid=nobody --regid=nogroup --clear-groups python3 -u catalogo/app.py
