# Administrator guide

This guide is for whoever runs the server: first installation, semesters and courses, model slots, chat login, monitoring, the acceptance test and backups. For the overall architecture, see the [README](../README.md#architecture-c4).

On the laptop, every `scripts/llmctl …` command below has the form `scripts/laptop.sh llmctl …`.

## Contents

- [Requirements](#requirements)
- [First start](#first-start)
- [A semester from start to end](#a-semester-from-start-to-end)
- [Handling model requests (slots)](#handling-model-requests-slots)
- [Open WebUI login (institutional SSO)](#open-webui-login-institutional-sso)
- [Monitoring and diagnostics](#monitoring-and-diagnostics)
- [Acceptance test on the server](#acceptance-test-on-the-server)
- [A teacher key leaks or a teacher leaves](#a-teacher-key-leaks-or-a-teacher-leaves)
- [Gateway guard](#gateway-guard)
- [Backups](#backups)

## Requirements

**Software:**

- Linux with an NVIDIA driver that supports Blackwell (branch 570+) and CUDA 12.8+.
- The **NVIDIA Container Toolkit**.
- Docker 24+ with Compose v2.

**Storage and network:**

- About 400 GB of disk space for model weights (`HF_CACHE_DIR`), preferably on NVMe.
- Two DNS names on the institution's network: `API_HOST` for the API and the portal, and `CHAT_HOST` for Open WebUI.
- A Hugging Face account with a token (`HF_TOKEN`), if the slots are to hold gated models such as Llama or Gemma.

**Check:** this command should list 8 cards.

```bash
docker run --rm --gpus all nvidia/cuda:12.8.0-base-ubuntu24.04 nvidia-smi
```

## First start

1. **Create `.env`.** Run `cp .env.example .env`, then fill in `API_HOST`, `CHAT_HOST`, `CADDY_TLS`, `HF_TOKEN` and `OPENWEBUI_ADMIN_EMAIL` (the chat administrator).
   - `CADDY_TLS=internal` is enough on an internal network, but browsers will warn about the certificate.
   - A certificate from your institution is better. Put the files in `data/certs/` and set `CADDY_TLS=/certs/fullchain.pem /certs/privkey.pem`.
2. **Pin the image versions** in `.env`:
   - `VLLM_IMAGE`: a version with Blackwell support (sm_120) and with the flags `--scheduling-policy priority` and `--tool-call-parser qwen3_coder`. The default is v0.11.0. If a newer stable version exists, check it with the [acceptance test](#acceptance-test-on-the-server).
   - `LITELLM_IMAGE`: the integration tests passed on LiteLLM **1.110.4**, which is the image `ghcr.io/berriai/litellm-database@sha256:d8cd8c5b8bde7e3959b22f5adbd5492d5a12be143173ebb1c7a4f30d07028005`.
   - `OPENWEBUI_IMAGE`: pinned to v0.14.0, the version the configuration was checked on. Check a newer one on the laptop stack first.
3. **Download the weights.** `scripts/download-models.sh` downloads the weights of all models. After that you can set `HF_HUB_OFFLINE=1`.
4. **Start everything.** `scripts/first-start.sh` does the rest:
   - sets `.env` to mode 600;
   - generates the secrets, including the chat administrator password `OPENWEBUI_ADMIN_PASSWORD`;
   - starts the gateway and creates the Open WebUI key;
   - starts the whole stack.
5. **Check the backends.** `scripts/llmctl status` should show `up = yes` for every backend. The first start of the 72B model takes a few minutes, because it includes FP8 quantization and CUDA graph compilation.
6. **Change the chat admin password.** The chat administrator account is created from the data in `.env` on the first start of Open WebUI, before the chat is reachable from the network. Log in and change the password.
7. **Share the chat models.** Models in Open WebUI are private by default, so an ordinary user sees an empty list. The script `scripts/openwebui-models.py` fixes that:
   - gives the `chat/*` models readable names and descriptions;
   - shares them with all logged-in users;
   - hides the embedding model and the reranker.

   Run it inside the chat container. This needs no TLS, and the password stays out of the shell history:

   ```bash
   read -rsp "Chat admin password: " OPENWEBUI_ADMIN_PASSWORD; export OPENWEBUI_ADMIN_PASSWORD
   docker compose exec -T -e OPENWEBUI_ADMIN_PASSWORD open-webui \
     python3 - --url http://localhost:8080 --email <admin e-mail> < scripts/openwebui-models.py
   ```

   Run it again after adding a model. To change sharing by hand, use the panel: Admin → Models ([groups and permissions](https://docs.openwebui.com/features/authentication-access/rbac/groups)).

## A semester from start to end

```bash
# 1. the semester in config/policy.toml (section [semesters.<CODE>]), then: docker compose restart portal
# 2. the course and its teachers
scripts/llmctl course create DNN --semester 2026Z --name "Deep Neural Networks" \
    --teacher jan.kowalski@university.example --teacher anna.nowak@university.example
scripts/llmctl teacher key jan.kowalski@university.example --semester 2026Z   # two keys: API and portal; hand them over securely
# 3. student keys: the teacher issues them in the portal, or the admin does it from a class list:
scripts/llmctl keys issue DNN-2026Z --roster - --out - < class_L1.csv > keys_L1.csv
scripts/llmctl keys issue DNN-2026Z --role group --labels L1-team1 L1-team2
# 4. during the semester
scripts/llmctl keys list DNN-2026Z                 # credit usage this week
scripts/llmctl requests list --status new          # model requests from teachers
# 5. after the semester keys expire on their own (end + grace_days); you can also revoke them earlier:
scripts/llmctl keys revoke DNN-2026Z --all
```

**Semester codes.** They follow the Polish convention: `Z` for winter and `L` for summer, so `2026Z` is winter 2026/27.

**The class list.** It is a CSV with one of these columns, in order of preference: `label`, `student_id`, `nr_albumu`, `album`, `index`, `indeks`, `login` or `email`.

- If none of these columns is present, the first column is used.
- The separator can be a comma, a semicolon or a tab. Exports from USOS, the student information system used by many Polish universities, work as they are.

**Keys are shown once.** You see them only when they are issued and cannot read them back later.

## Handling model requests (slots)

```bash
scripts/llmctl requests list --status new
scripts/llmctl requests set 7 approved --note "slot-a from 3 Nov"

# a one-card model in slot B:
scripts/slot.sh set b google/gemma-3-27b-it -- --max-model-len=16384
# a 70B model on two cards (slot A on GPU 6+7; slot B is switched off):
scripts/slot.sh set a meta-llama/Llama-3.3-70B-Instruct --gpus 6,7 --tp 2 -- --max-model-len=32768 --quantization=fp8
scripts/slot.sh show
scripts/llmctl requests set 7 deployed --note "available as slot-a"
```

**Notes on requests and slots:**

- **Repeat `--note` with every status change.** `requests set` without `--note` clears the previous note.
- **Student code does not change.** Students keep using `model="slot-a"`. The public page `https://<API_HOST>/portal/` shows what is in each slot.
- **Parser flags.** Choose `--tool-call-parser` and `--reasoning-parser` for the specific model, following the vLLM documentation.
- **Gated models** (Llama, Gemma) need the licence accepted on Hugging Face and `HF_TOKEN` set in `.env`.

A full walkthrough with `microsoft/phi-4` is in the [README, scenario 4](../README.md#4-teacher-requests-a-new-model-admin-deploys-it).

**A slot as an extra `qwen-coder` replica.** During many parallel labs with one model, you can turn a slot into another `qwen-coder` replica:

1. Add one more `qwen-coder` entry with `api_base: http://vllm-slot-a:8000/v1` to `config/litellm/config.yaml`.
2. Restart `litellm`.

## Open WebUI login (institutional SSO)

By default the Open WebUI administrator creates the accounts (`ENABLE_SIGNUP=false`), and new users start with the status `pending`. These settings in `.env` turn on login through your institution's OIDC, for example Keycloak or ADFS:

```
OPENWEBUI_OAUTH_SIGNUP=true
OAUTH_PROVIDER_NAME=University account
OPENID_PROVIDER_URL=https://sso.example.org/realms/university/.well-known/openid-configuration
OAUTH_CLIENT_ID=llm-chat
OAUTH_CLIENT_SECRET=...
OAUTH_ALLOWED_DOMAINS=university.example
OPENWEBUI_DEFAULT_ROLE=user
```

Register `https://<CHAT_HOST>/oauth/oidc/callback` as the redirect URL in the identity provider ([Open WebUI SSO documentation](https://docs.openwebui.com/features/authentication-access/auth/sso)).

**Note: settings are stored on the first start.** Open WebUI saves these settings in its database the first time it starts. To turn on SSO in an instance that is already running, change them in the chat admin panel, or start it once with `OPENWEBUI_PERSISTENT_CONFIG=false` ([description](https://docs.openwebui.com/reference/env-configuration)).

**Limitation: one service key for the whole chat.** All Open WebUI traffic goes through one service key, with a limit of 96 parallel requests and the "chat" priority.

- **What the e-mail header gives you.** Open WebUI sends the user's e-mail to LiteLLM in a header. That is enough to account usage per person, and the gateway guard uses it for the per-person limit of `CHAT_USER_RPM` requests per minute.
- **What it does not give you.** There is no per-person token budget in the chat.
- **If the chat gets abused,** lower `CHAT_USER_RPM`, or limit the model list for the "students" group in the Open WebUI panel (for example, without `chat/qwen-large`).

## Monitoring and diagnostics

- **`scripts/llmctl status`.** For each backend it shows the loaded model, the requests being served and waiting, and KV-cache usage. If `waiting > 0` lasts a long time while the KV cache is full, the model has too little capacity for the traffic: add a replica.
- **Prometheus metrics.** Every vLLM process exposes `/metrics` on the internal network, for example `http://vllm-coder:8000/metrics`. You can connect them to your Prometheus/Grafana.
- **LiteLLM admin UI** (keys, usage, logs without prompt content). Open a tunnel with `ssh -L 4000:127.0.0.1:4000 server`, then go to `http://localhost:4000/ui`. Log in as `admin` with `LITELLM_MASTER_KEY` as the password.
- **Logs:** `docker compose logs -f litellm vllm-coder`.

## Acceptance test on the server

**What has been tested so far.** The repository was tested with a vLLM mock and on a laptop with small models. It has not been run on the target cards, so do this part on the target hardware before the first classes.

1. **Backends.** `scripts/llmctl status` shows `up = yes` for all 9 backends.
2. **Model features,** with a test key:
   ```bash
   scripts/llmctl course create SMOKE --semester 2026Z
   scripts/llmctl keys issue SMOKE-2026Z --labels t1 --out -
   export LLM_API_BASE=https://<API_HOST>/v1
   read -rs LLM_API_KEY && export LLM_API_KEY        # paste the t1 key
   python examples/01_quickstart.py && python examples/03_rag.py && python examples/04_agent_tools.py
   ```
   `04_agent_tools.py` confirms that the `qwen3_coder` tool parser works.
3. **A load test that simulates a lab:** 15 people, each with 6 parallel loops.
   ```bash
   scripts/llmctl course create LOADTEST --semester 2026Z
   scripts/llmctl keys issue LOADTEST-2026Z --count 15 --out - > /tmp/lt.csv
   python tools/loadtest.py --base https://<API_HOST>/v1 --keys /tmp/lt.csv \
       --chat-key "$(grep ^OPENWEBUI_LITELLM_KEY .env | cut -d= -f2)" --seconds 180
   scripts/llmctl keys revoke LOADTEST-2026Z --all
   ```
   Acceptance criteria:
   - Some script requests get 429. This is expected.
   - The chat probe has a clearly lower p95 than the scripts.
4. **If a backend does not start because of an unknown flag** (for example `--scheduling-policy` or `qwen3_coder`), the vLLM version is too old. Raise `VLLM_IMAGE`. Do not remove the priority flag: without it, batch traffic gets the same priority as the chat.

## A teacher key leaks or a teacher leaves

A teacher has two keys:

- an API key, `teacher/<email>/<semester>`, for scripts. It has no portal access.
- a portal key, `teacher-portal/<email>/<semester>`. It has no model access.

`revoke` revokes both:

```bash
scripts/llmctl teacher revoke jan.kowalski@university.example --semester 2026Z
scripts/llmctl teacher key jan.kowalski@university.example --semester 2026Z       # a new pair of keys
scripts/llmctl course remove-teacher DNN-2026Z jan.kowalski@university.example   # or: take the course away
```

Student keys that this teacher issued keep working.

## Gateway guard

The guard checks every request before it goes to vLLM. It has two parts:

- **The rules** are in [config/litellm/guard_rules.py](../config/litellm/guard_rules.py). It is plain Python with tests in `tests/test_guard_rules.py`; a new rule is a new function in `RULES`.
- **The plugin**, [guard.py](../config/litellm/guard.py), is only the LiteLLM hook with a Redis counter.

The current rules:

- the gateway sets the priority, and any `priority` field sent by the client is removed;
- `n > 1` is rejected, because vLLM 0.11 with the priority queue fails on such a request;
- `max_tokens` above `GUARD_MAX_TOKENS` (default 16384) is capped;
- the chat has a limit of `CHAT_USER_RPM` requests per minute per person (default 30), because the whole chat uses one service key.

To change the values, edit `.env`, then run `docker compose up -d litellm`.

## Backups

**What to back up:**

- the volume `postgres-data`: keys, teams, usage;
- the volume `openwebui-data`: chat accounts and conversations;
- the volume `portal-data`: model requests;
- the `.env` file.

Model weights can be downloaded again.

**Never change or lose `LITELLM_SALT_KEY` from `.env`.** It encrypts data in the LiteLLM database, so a database backup without it is useless.

```bash
docker compose exec -T postgres pg_dump -U litellm litellm | gzip > backup-litellm-$(date +%F).sql.gz
for v in openwebui-data portal-data; do
  docker run --rm -v llm-didactic_$v:/v:ro -v "$PWD":/out alpine tar czf /out/backup-$v-$(date +%F).tgz -C /v .
done
```

**Restoring the database.** Restore onto an empty database, with `litellm` stopped:

```bash
gunzip -c backup-litellm-<date>.sql.gz | docker compose exec -T postgres psql -U litellm litellm
```
