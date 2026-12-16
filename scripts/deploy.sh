#!/usr/bin/env bash
# Deploy or update the public demo on this machine (decision 92). Run from the repository root:
#   scripts/deploy.sh
# Needs Docker with Compose and a filled-in .env (see README, "Deploying the demo").
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f .env ] || { echo "No .env here. Copy .env.example to .env and fill it in first." >&2; exit 1; }
compose() { docker compose -f docker-compose.yml -f docker-compose.prod.yml "$@"; }

if [ "${1:-}" != "--no-pull" ]; then
  git pull --ff-only
fi

compose build
compose up -d db

# Migrations, roles and grants are safe to rerun
compose run --rm --entrypoint procurement seed migrate

# Seed once. On the server the tenders come from the generator's ground truth, so seeding
# makes no model calls; clause embeddings are added when GEMINI_API_KEY is set.
tenders=$(compose exec -T db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT count(*) FROM tenders"')
if [ "$tenders" = "0" ]; then
  embed=()
  grep -Eq '^GEMINI_API_KEY=.+' .env || embed=(--no-embed)
  compose run --rm seed --seed 42 --source truth "${embed[@]}"
else
  echo "Tenders already loaded ($tenders); not seeding again."
fi

# The recorded runs; loading twice adds nothing
compose run --rm --entrypoint procurement seed demo load

compose up -d --remove-orphans mcp api web caddy
compose ps
echo "Deployed. Check: curl -fsS \"\$PUBLIC_URL/api/health\""
