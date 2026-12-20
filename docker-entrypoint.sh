#!/bin/sh
# Démarrage du conteneur API : migrations, données de démo (optionnel), serveur.
set -e

# Sur Render, l'URL publique du service est fournie automatiquement (caisse Wave simulée).
if [ -z "${API_PUBLIC_URL:-}" ] && [ -n "${RENDER_EXTERNAL_URL:-}" ]; then
  export API_PUBLIC_URL="$RENDER_EXTERNAL_URL"
fi

echo "→ Migrations Alembic"
alembic upgrade head

if [ "${SEED_DEMO_DATA:-false}" = "true" ]; then
  echo "→ Données de démonstration"
  python -m scripts.seed
fi

echo "→ Démarrage de l'API sur le port ${PORT:-8000}"
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" \
  --workers "${WEB_CONCURRENCY:-2}" --proxy-headers --forwarded-allow-ips="*" --no-access-log
