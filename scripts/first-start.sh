#!/usr/bin/env bash
# First start: secrets in .env → gateway + database → Open WebUI key → everything.
set -euo pipefail
cd "$(dirname "$0")/.."

source scripts/lib.sh

[[ -f .env ]] || { cp .env.example .env; echo "Created .env from .env.example"; }
chmod 600 .env   # master key, salt, passwords – owner only (also when .env was copied by hand)

gen() { python3 -c "import secrets; print('$1' + secrets.token_urlsafe(32))"; }

for k in LITELLM_MASTER_KEY:sk-admin- LITELLM_SALT_KEY:sk-salt- POSTGRES_PASSWORD: VLLM_API_KEY:sk-vllm- WEBUI_SECRET_KEY:; do
  name="${k%%:*}"; prefix="${k#*:}"
  if [[ -z "$(env_get "$name")" ]]; then env_set "$name" "$(gen "$prefix")"; echo "Generated $name"; fi
done

# The chat administrator is created on Open WebUI's first start – before the chat is reachable from the network.
if [[ -z "$(env_get OPENWEBUI_ADMIN_EMAIL)" ]]; then
  echo "Set OPENWEBUI_ADMIN_EMAIL (the chat administrator's e-mail) in .env and run the script again." >&2
  exit 1
fi
if [[ -z "$(env_get OPENWEBUI_ADMIN_PASSWORD)" ]]; then
  env_set OPENWEBUI_ADMIN_PASSWORD "$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
  echo "Generated the chat admin password (OPENWEBUI_ADMIN_PASSWORD in .env) – change it after the first login."
fi

mkdir -p data/hf-cache data/certs

# Open WebUI requires a key – use a temporary value during bootstrap
if [[ -z "$(env_get OPENWEBUI_LITELLM_KEY)" ]]; then
  export OPENWEBUI_LITELLM_KEY=pending-bootstrap
fi

echo "==> Starting the gateway, database and portal"
# --wait: waits for the LiteLLM and portal healthchecks; aborts the script if one does not come up
docker compose up -d --build --wait postgres redis litellm portal

if [[ -z "$(env_get OPENWEBUI_LITELLM_KEY)" ]]; then
  key=$(docker compose exec -T portal llmctl bootstrap | sed -n 's/.*OPENWEBUI_LITELLM_KEY=//p')
  if [[ -n "$key" ]]; then
    env_set OPENWEBUI_LITELLM_KEY "$key"
    echo "Saved the Open WebUI key in .env"
  else
    echo "WARNING: the Open WebUI key already exists in LiteLLM but is missing from .env." >&2
    echo "Revoke the system/open-webui alias in the LiteLLM admin UI and run the script again." >&2
    exit 1
  fi
  unset OPENWEBUI_LITELLM_KEY
fi

echo "==> Starting everything (the first weight download can take a while – see: docker compose logs -f vllm-large)"
docker compose up -d
docker compose ps
