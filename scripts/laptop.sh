#!/usr/bin/env bash
# Test stack on a laptop with a single ~8 GB GPU.
#   scripts/laptop.sh up       – start (the first run downloads ~7 GB of weights; creates demo chat accounts)
#   scripts/laptop.sh status   – backend status
#   scripts/laptop.sh key      – issues a student key for API tests
#   scripts/laptop.sh llmctl … – the admin tool (llmctl) against the laptop stack
#   scripts/laptop.sh logs [service] / compose <docker compose command>
#   scripts/laptop.sh down     – stop (data and weights are kept); down -v – also deletes the database and weights
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077                  # key files (dev/.laptop-*) are owner-only
export COMPOSE_FILE=docker-compose.yml:dev/compose.laptop.yml
export COMPOSE_ENV_FILES=dev/.env.laptop
STATE=dev/.laptop-ui-key   # Open WebUI key generated on the first start
if [[ -s "$STATE" ]]; then export OPENWEBUI_LITELLM_KEY="$(cat "$STATE")"; else export OPENWEBUI_LITELLM_KEY=pending; fi

case "${1:-up}" in
  up)
    docker compose up -d --build postgres redis litellm portal
    for i in $(seq 100); do
      docker compose exec -T portal python -c "import httpx; httpx.get('http://litellm:4000/health/liveliness').raise_for_status()" 2>/dev/null && break
      [[ $i == 100 ]] && { echo "LiteLLM did not come up within 5 min – check: $0 logs litellm" >&2; exit 1; }
      sleep 3
    done
    if [[ ! -s "$STATE" ]]; then
      docker compose exec -T portal llmctl bootstrap | sed -n 's/.*OPENWEBUI_LITELLM_KEY=//p' > "$STATE"
      [[ -s "$STATE" ]] || { rm -f "$STATE"; echo "Could not create the Open WebUI key (already in the database? use: $0 down -v)" >&2; exit 1; }
      export OPENWEBUI_LITELLM_KEY="$(cat "$STATE")"
    fi
    if [[ ! -s dev/.laptop-teacher-key ]]; then   # separate step: after an interrupted start it completes on the next up
      docker compose exec -T portal llmctl course create LAPTOP --semester 2026Z --name "Local test" --teacher teacher@localhost >/dev/null 2>&1 || true   # exists after an interrupted start
      # the file gets the portal key; the laptop has no use for the scripts key
      docker compose exec -T portal llmctl teacher key teacher@localhost --semester 2026Z --format env \
        | sed -n 's/^TEACHER_PORTAL_KEY=//p' > dev/.laptop-teacher-key.tmp
      [[ -s dev/.laptop-teacher-key.tmp ]] || { echo "Could not issue the teacher key" >&2; exit 1; }
      mv dev/.laptop-teacher-key.tmp dev/.laptop-teacher-key
    fi
    docker compose up -d local-llm local-embed local-rerank open-webui
    python3 dev/webui_setup.py          # demo chat accounts + model sharing (dev/.laptop-webui-accounts)
    echo
    echo "Models are loading in the background (first run: downloading weights): $0 logs local-llm"
    echo "  Chat:     http://localhost:3000      (accounts: dev/.laptop-webui-accounts)"
    echo "  API:      http://localhost:4000/v1   (key: $0 key)"
    echo "  Portal:   http://localhost:18080     (portal key: dev/.laptop-teacher-key)"
    echo "  LiteLLM:  http://localhost:4000/ui   (user admin, password = LITELLM_MASTER_KEY from dev/.env.laptop)"
    ;;
  logs) shift; docker compose logs -f "${@:-local-llm}" ;;
  compose) shift; docker compose "$@" ;;
  llmctl) shift; docker compose exec -T portal llmctl "$@" ;;
  status) docker compose exec -T portal llmctl status; nvidia-smi --query-gpu=memory.used,memory.total --format=csv ;;
  key) docker compose exec -T portal llmctl keys issue LAPTOP-2026Z --labels "test-$(date +%s)" --out - | tail -1 | cut -d, -f2 ;;
  down)
    shift; docker compose down "$@"
    [[ " $* " == *" -v "* || " $* " == *" --volumes "* ]] && rm -f "$STATE" dev/.laptop-teacher-key dev/.laptop-webui-accounts || true
    ;;
  *) sed -n '2,8p' "$0"; exit 2 ;;
esac
