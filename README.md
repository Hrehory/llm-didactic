# Teaching LLM Cluster

A self-hosted LLM platform for university teaching: a browser chat and an OpenAI-compatible API for students and teachers, with per-key limits so that one student's runaway loop cannot block a whole lab session.

It is built from six open-source components and one small module of our own:

- **vLLM** runs the models on the GPUs.
- **LiteLLM** is the API gateway: keys, limits, credits and priorities.
- **Open WebUI** is the browser chat.
- **Caddy** handles TLS.
- **PostgreSQL** and **Redis** hold the keys and the shared limit counters.
- **`llmops`** is our own module: the teacher portal and the `llmctl` admin CLI.

The target server has 8× NVIDIA RTX PRO 6000 (768 GB VRAM). The same stack also runs on a laptop with a single ~8 GB GPU, using small models.

> [!NOTE]
> The repository was tested on a laptop (RTX 3070, 8 GB) and on a GPU-less dev stack that replaces vLLM with a mock. It has not yet been run on the target 8-GPU server: see [Project status](#project-status).

## Contents

1. [Quick start: laptop](#quick-start-laptop)
2. [Quick start: server](#quick-start-server)
3. [What you get after the start](#what-you-get-after-the-start)
4. [Usage scenarios](#usage-scenarios)
   1. [Teacher issues a key to a student](#1-teacher-issues-a-key-to-a-student)
   2. [Student uses the key](#2-student-uses-the-key)
   3. [Teacher checks credit usage](#3-teacher-checks-credit-usage)
   4. [Teacher requests a new model, admin deploys it](#4-teacher-requests-a-new-model-admin-deploys-it)
   5. [Admin sets up a course and its teachers](#5-admin-sets-up-a-course-and-its-teachers)
   6. [Student uses the browser chat with a document](#6-student-uses-the-browser-chat-with-a-document)
   7. [A key leaks or is abused](#7-a-key-leaks-or-is-abused)
   8. [Student hits a limit](#8-student-hits-a-limit)
   9. [End of semester](#9-end-of-semester)
5. [Architecture (C4)](#architecture-c4)
6. [Models and GPU layout](#models-and-gpu-layout)
7. [Roles and limits](#roles-and-limits)
8. [Where to change what](#where-to-change-what)
9. [Repository layout](#repository-layout)
10. [Development and tests](#development-and-tests)
11. [Project status](#project-status)
12. [Documentation](#documentation)
13. [License](#license)

## Quick start: laptop

You need Linux, Docker with Compose v2, the NVIDIA Container Toolkit and one NVIDIA GPU with about 8 GB of memory.

```bash
scripts/laptop.sh up        # first run: downloads ~7 GB of weights, creates demo accounts
scripts/laptop.sh status    # wait until every backend shows up = yes
```

The models load one after another, which takes 2–3 minutes after the download. One small model (`Qwen2.5-3B-Instruct-AWQ`) answers under every chat model name, so `qwen-large` and `bielik` give the same answers as `qwen-coder` here. Embeddings (`bge-m3`) and the reranker are the real models.

To stop the laptop stack and free the GPU:

```bash
scripts/laptop.sh down      # keeps the data, keys, passwords and downloaded weights
scripts/laptop.sh down -v   # deletes all of them; the next "up" creates new keys and passwords
```

## Quick start: server

These are the main steps. Prerequisites and details are in [docs/admin.md](docs/admin.md).

```bash
cp .env.example .env               # set API_HOST, CHAT_HOST, CADDY_TLS, HF_TOKEN, OPENWEBUI_ADMIN_EMAIL
scripts/download-models.sh         # ~300 GB of weights; best done the day before
scripts/first-start.sh             # generates secrets, creates the Open WebUI key, starts everything
scripts/llmctl status              # every backend should show up = yes
```

Then share the chat models with users and create the first course (see [scenario 5](#5-admin-sets-up-a-course-and-its-teachers)). Before the first classes, run the [acceptance test](docs/admin.md#acceptance-test-on-the-server) on the target hardware.

## What you get after the start

**Laptop:**

| What | Address | Login |
|---|---|---|
| Chat (Open WebUI) | http://localhost:3000 | demo accounts (admin and student) from `dev/.laptop-webui-accounts` |
| Teacher portal | http://localhost:18080 | the portal key from `dev/.laptop-teacher-key` |
| LiteLLM admin UI | http://localhost:4000/ui | user `admin`, password = `LITELLM_MASTER_KEY` from `dev/.env.laptop` |
| API for scripts | http://localhost:4000/v1 | a student key: `scripts/laptop.sh key` |

- **Where the credentials come from.** `scripts/laptop.sh up` creates the two chat accounts and the teacher key on the first start and stores them in those `dev/.laptop-*` files (outside git, mode 600). Show them with `cat dev/.laptop-webui-accounts`.
- **They stay the same** across `down` and `up`. Only `down -v` replaces them.
- **Do not reuse them.** They are local test values, never use them on a server.

**Server:**

| What | Address | Login |
|---|---|---|
| Chat (Open WebUI) | `https://<CHAT_HOST>` | accounts created by the chat admin, or institutional SSO ([docs/admin.md](docs/admin.md#open-webui-login-institutional-sso)) |
| Teacher portal | `https://<API_HOST>/portal/` | the teacher's portal key from the admin |
| API for scripts | `https://<API_HOST>/v1` | a key from the teacher (students) or from the admin (teachers) |
| LiteLLM admin UI | `http://localhost:4000/ui` through `ssh -L 4000:127.0.0.1:4000 server` | user `admin`, password = `LITELLM_MASTER_KEY` from `.env` |

**What the LiteLLM admin UI shows.** It lists all keys, teams (courses), usage and request logs. The logs contain no prompt content. It is meant for the administrator only, so Caddy blocks it from outside.

## Usage scenarios

The commands below are for the laptop. On the server, replace `scripts/laptop.sh llmctl` with `scripts/llmctl` and `localhost` with your host names.

On the laptop, a course `LAPTOP-2026Z` and its teacher already exist after `up`.

### 1. Teacher issues a key to a student

1. Open the portal (http://localhost:18080) and log in with the portal key from `dev/.laptop-teacher-key`.
2. In **Issue keys**, pick the course `LAPTOP-2026Z` and the key type **individual (student)**.
3. Enter one label per line, for example a student ID, an e-mail or a team name: `anna.nowak@university.example`, `301234` or `L1-team3`.
4. Click **Issue keys** and then **Download CSV**. The portal shows each key only once.
5. Send each student their own key individually, for example through your LMS, never in a shared channel.

The student now appears under **Course keys** as `LAPTOP-2026Z/student/anna.nowak@university.example` with `0 / 5` credits.

**What the teacher cannot change.** Limits and the expiry date come from the policy ([config/policy.toml](config/policy.toml)). The teacher cannot set them, and can issue keys only for their own courses.

**Admin equivalent:**

```bash
scripts/laptop.sh llmctl keys issue LAPTOP-2026Z --labels anna.nowak@university.example
scripts/laptop.sh llmctl keys issue LAPTOP-2026Z --roster - --out - < class_list.csv > keys.csv   # a whole class from a CSV
```

### 2. Student uses the key

The student keeps the key in an environment variable, never in code. `read -rs` keeps it out of the shell history:

```bash
read -rs LLM_API_KEY && export LLM_API_KEY          # paste the key, press Enter
export LLM_API_BASE=http://localhost:4000/v1         # server: https://<API_HOST>/v1
pip install openai
python examples/01_quickstart.py                     # lists the models and writes a fib() function
curl -s ${LLM_API_BASE%/v1}/key/info -H "Authorization: Bearer $LLM_API_KEY"   # own limits and usage
```

In their own code, students use the standard `openai` client. LangChain, LlamaIndex and any other "OpenAI-compatible" library also work.

```python
from openai import OpenAI
client = OpenAI(base_url=os.environ["LLM_API_BASE"], api_key=os.environ["LLM_API_KEY"], max_retries=8)
r = client.chat.completions.create(model="qwen-coder", messages=[{"role": "user", "content": "Hello!"}])
```

More examples are in [examples/](examples/):

- [01 quick start](examples/01_quickstart.py)
- [02 parallel requests within the limit](examples/02_batch_async.py)
- [03 RAG with embeddings and a reranker](examples/03_rag.py)
- [04 an agent with tool calling](examples/04_agent_tools.py)

### 3. Teacher checks credit usage

1. Let the student run a few longer requests. For example, `examples/01_quickstart.py` five times with `model="qwen-large"`, the most expensive model.
2. In the portal, click **Refresh** under **Course keys**. Usage appears within about 15 seconds.

On the laptop, five requests of about 650 tokens to `qwen-large` show up as `0.01 / 5`.

**How credits work:**

- 1 credit ≈ 1 million tokens of the 32B model. `qwen-large` costs 3× more and `qwen-coder` 0.5× ([config/litellm/config.yaml](config/litellm/config.yaml)).
- The portal rounds to 0.001 credits, so a single short request still shows 0.
- Credits reset every 7 days.
- **Only API keys count here.** Chat usage in the browser goes through the shared Open WebUI key and is accounted per user e-mail in the LiteLLM admin UI, not per student key.

**Admin equivalent:**

```bash
scripts/laptop.sh llmctl keys list LAPTOP-2026Z
```

### 4. Teacher requests a new model, admin deploys it

Example: a teacher needs [`microsoft/phi-4`](https://huggingface.co/microsoft/phi-4) (14.7B parameters, MIT licence, about 29 GB) for two lab sessions.

**Teacher, in the portal.** Under **Request a model**, enter:

| Field | Value |
|---|---|
| Model | `microsoft/phi-4` (a Hugging Face model id) |
| From / To | the dates of the classes |
| Justification | e.g. `Labs 9–10: comparing models on text classification, ~30 people, script traffic` |

Then click **Send request**. The request gets a number and the status `new`.

**Admin, in a terminal.** Review and approve the request:

```bash
scripts/llmctl requests list --status new
scripts/llmctl requests set 2 approved --note "slot-b from 11 Jan"
```

The teacher sees `approved` and the note after refreshing the portal.

Then load the model into a slot. vLLM downloads it from Hugging Face on the first start (about 29 GB) and serves it on GPU 7:

```bash
scripts/slot.sh set b microsoft/phi-4 -- --max-model-len=16384
scripts/llmctl status          # wait until vllm-slot-b shows up = yes and model = microsoft/phi-4
```

Finally, close the request once the model is up:

```bash
scripts/llmctl requests set 2 deployed --note "available as slot-b"
```

Students now call it with `model="slot-b"`, so their code does not change when the slot gets a different model.

**Things to know:**

- **The slot swap is manual on purpose.** Approving a request does not load the model. Loading it restarts the slot, which may be in use, and the model has to fit on the card.
- **Repeat `--note` with every status change.** `requests set` without `--note` clears the previous note.
- **There are no notifications.** The admin checks the request list, and the teacher checks the portal.
- **Gated models need a token.** For models such as Llama or Gemma, accept the licence on Hugging Face and set `HF_TOKEN` in `.env`.
- **A model that needs two cards** goes into slot A on GPU 6+7, which switches slot B off:

  ```bash
  scripts/slot.sh set a meta-llama/Llama-3.3-70B-Instruct --gpus 6,7 --tp 2 -- --max-model-len=32768 --quantization=fp8
  ```

- **Phi-4 does not fit on an 8 GB laptop.** To show a real model swap there, use a model of the same size. The swap changes the model behind *all* chat names, because one process serves them all. The next `scripts/laptop.sh up` restores the default.

  ```bash
  LAPTOP_LLM=Qwen/Qwen2.5-Coder-3B-Instruct-AWQ scripts/laptop.sh compose up -d local-llm
  ```

### 5. Admin sets up a course and its teachers

```bash
# 1. the semester must exist in config/policy.toml ([semesters.2026Z]); after a change: docker compose restart portal
# 2. the course and its teachers
scripts/llmctl course create DNN --semester 2026Z --name "Deep Neural Networks" --teacher jan.kowalski@university.example
scripts/llmctl teacher key jan.kowalski@university.example --semester 2026Z
# 3. a second teacher for an existing course
scripts/llmctl course add-teacher DNN-2026Z anna.nowak@university.example
scripts/llmctl course list
```

**The two teacher keys.** `teacher key` prints two keys:

- an **API key** for the teacher's own scripts and notebooks. It cannot open the portal.
- a **portal key**, which only logs in to the portal and cannot call any model.

A key pasted into a notebook or a repository therefore gives no control over the course's student keys. Hand both keys over through a secure channel: they cannot be read again later.

**Who sees which course.** A teacher sees in the portal only the courses that list their e-mail. The admin sees all courses with `llmctl course list`.

**Sharing the chat models (server only, once).** Open WebUI shows models only to administrators by default. Run this once after the first start, and again after adding a model:

```bash
read -rsp "Chat admin password: " OPENWEBUI_ADMIN_PASSWORD; export OPENWEBUI_ADMIN_PASSWORD
docker compose exec -T -e OPENWEBUI_ADMIN_PASSWORD open-webui \
  python3 - --url http://localhost:8080 --email <admin e-mail> < scripts/openwebui-models.py
```

### 6. Student uses the browser chat with a document

1. Log in at http://localhost:3000 with the student account from `dev/.laptop-webui-accounts`.
2. Pick a model and ask a question.
3. Attach a file (PDF, TXT) and ask about its content. Open WebUI embeds the file with our `bge-m3` model and answers from it.

The chat admin account additionally has an **Admin Panel** (users, models, document settings). It is in the menu under the avatar.

**Chat limits.** Chat traffic gets priority 0 in vLLM and API scripts get priority 10, so the chat stays responsive while scripts fill the queue. Each person can send up to 30 chat requests per minute (`CHAT_USER_RPM`).

### 7. A key leaks or is abused

**A student key.** Revoke it in the portal (select it, then **Revoke selected**) or from the terminal. Then issue a new one with a different label, because a label can be used only once per course.

```bash
scripts/laptop.sh llmctl keys revoke LAPTOP-2026Z --alias LAPTOP-2026Z/student/301234
```

**A teacher key.** `teacher revoke` revokes both keys of the teacher:

```bash
scripts/llmctl teacher revoke jan.kowalski@university.example --semester 2026Z
scripts/llmctl teacher key jan.kowalski@university.example --semester 2026Z     # a new pair
```

Student keys that this teacher issued keep working.

### 8. Student hits a limit

A student key allows 4 parallel requests, 20 requests per minute and 5 credits per week.

| What happens | Response | What to do |
|---|---|---|
| Too many parallel requests or requests per minute | HTTP 429 | the `openai` client with `max_retries=8` waits and retries; limit concurrency with a semaphore ([examples/02_batch_async.py](examples/02_batch_async.py)) |
| Weekly credits used up | HTTP 422 `budget_exceeded` | wait for the 7-day reset, or ask the teacher for a group key |
| `n > 1` in one request | HTTP 400 | send several separate requests |
| `max_tokens` above 16384 | capped | – |

A `while True` loop in student code gets 429 instead of clogging the queue for everyone. This makes a good lesson about working with any commercial API.

### 9. End of semester

Keys expire on their own at the end of the semester plus a grace period: 14 days for students, 30 days for teachers. To revoke all keys of a course earlier:

```bash
scripts/llmctl keys revoke DNN-2026Z --all      # no confirmation prompt, cannot be undone
```

For the next semester, add `[semesters.<CODE>]` to [config/policy.toml](config/policy.toml) and create the courses again. Semester codes follow the Polish convention: `Z` for winter and `L` for summer, so `2026Z` means winter 2026/27.

## Architecture (C4)

All requests to the models go through one gateway, LiteLLM, which checks keys and limits before anything reaches the GPU.

### Level 1: System context

```mermaid
flowchart TB
    student(["<b>Student</b><br/>labs, projects"])
    teacher(["<b>Teacher</b><br/>keys for groups, model requests"])
    admin(["<b>Administrator</b><br/>server, semesters, models"])
    cluster["<b>Teaching LLM Cluster</b><br/>one server · 8× RTX PRO 6000 · Docker Compose"]
    sso["Institutional SSO<br/>(OIDC, optional)"]
    hf["Hugging Face Hub<br/>(model weights)"]
    mon["Monitoring<br/>(Prometheus, optional)"]

    student -- "chat (HTTPS), API with a key" --> cluster
    teacher -- "portal, API" --> cluster
    admin -- "llmctl, slot.sh over SSH" --> cluster
    cluster -- "chat login" --> sso
    cluster -- "downloads weights" --> hf
    mon -. "reads /metrics" .-> cluster

    classDef person fill:#08427b,color:#fff,stroke:#052e56
    classDef system fill:#1168bd,color:#fff,stroke:#0b4884
    classDef external fill:#999,color:#fff,stroke:#6b6b6b
    class student,teacher,admin person
    class cluster system
    class sso,hf,mon external
```

The system does not connect to the student information system or the LMS. Teachers hand out keys themselves, for example as a CSV downloaded from the portal. The server needs Hugging Face only to download weights. After that it can run with `HF_HUB_OFFLINE=1`.

### Level 2: Containers

```mermaid
flowchart LR
    browser(["Browser chat<br/>student, teacher"])
    script(["Script / notebook<br/>API key"])
    tportal(["Teacher<br/>portal key"])
    adm(["Administrator<br/>SSH"])

    subgraph server["GPU server (Docker Compose)"]
        caddy["<b>Caddy</b><br/>TLS, 2 domains,<br/>API path allowlist"]
        webui["<b>Open WebUI</b><br/>chat, accounts,<br/>RAG from files"]
        litellm["<b>LiteLLM</b><br/>gateway: keys, limits,<br/>credits, priority"]
        portal["<b>llmops</b><br/>teacher portal + llmctl<br/>(our code)"]
        pg[("PostgreSQL<br/>keys, teams, usage")]
        redis[("Redis<br/>limit counters")]
        subgraph gpus["vLLM: 9 processes on 8 GPUs"]
            vllm["qwen-coder ×2 · qwen-instruct<br/>qwen-large · bielik · bge-m3<br/>bge-reranker · slot-a · slot-b"]
        end
    end

    browser --> caddy
    script --> caddy
    tportal --> caddy
    caddy --> webui
    caddy -- "/v1/*" --> litellm
    caddy -- "/portal/*" --> portal
    webui -- "service key, chat/* (priority 0)" --> litellm
    portal -- "admin API (master key)" --> litellm
    adm -- "docker compose exec llmctl" --> portal
    litellm --> pg
    litellm --> redis
    litellm -- "OpenAI API (priority 10 for API keys)" --> vllm
    portal -. "/metrics: queues" .-> vllm

    classDef ours fill:#0e7c6b,color:#fff,stroke:#095448
    classDef box fill:#1168bd,color:#fff,stroke:#0b4884
    classDef person fill:#08427b,color:#fff,stroke:#052e56
    class portal ours
    class caddy,webui,litellm,vllm box
    class browser,script,tportal,adm person
```

**What is exposed.** Only Caddy faces the network (ports 80 and 443). LiteLLM also listens on `127.0.0.1:4000` for the admin, through an SSH tunnel. vLLM, PostgreSQL and Redis publish no ports.

**What Caddy lets through.** It passes only an allowlist of model API paths, plus `/key/info` so students can check their own limits. Every other LiteLLM path returns 404 from outside.

### Level 3: Components of `llmops` (our code)

```mermaid
flowchart LR
    subgraph inputs["Entry points"]
        portalpy["<b>portal.py</b><br/>FastAPI, /portal/*<br/>auth with the portal key"]
        clipy["<b>cli.py</b> = llmctl<br/>administrator"]
    end
    service["<b>service.py</b><br/>courses, keys, permissions"]
    policy["<b>policy.py</b><br/>← config/policy.toml"]
    aliases["<b>aliases.py</b><br/>key alias format"]
    api["<b>litellm_api.py</b><br/>KeyStore: admin API client"]
    backends["<b>backends.py</b><br/>← config/backends.toml"]
    reqdb["<b>requests_db.py</b><br/>model requests"]
    litellm[("LiteLLM<br/>/key/*, /team/*")]
    vllm[("vLLM<br/>/v1/models, /metrics")]
    sqlite[("SQLite<br/>volume /data")]

    portalpy --> service
    clipy --> service
    service --> policy
    service --> aliases
    service --> api --> litellm
    portalpy -- "status, /models" --> backends --> vllm
    clipy --> backends
    portalpy -- "requests" --> reqdb --> sqlite
    clipy --> reqdb
```

**No key database of our own.** Keys and courses live in LiteLLM: a course is a LiteLLM team, and a key is a LiteLLM virtual key. SQLite stores only the model requests.

**Where limits come from.** `service.py` always takes them from the policy, never from the request. It depends on the `KeyStore` protocol, not on the HTTP client, so the tests substitute an in-memory fake.

### A request from a student script

```mermaid
sequenceDiagram
    participant S as Student script
    participant C as Caddy
    participant L as LiteLLM + guard
    participant R as Redis
    participant V as vLLM
    participant P as PostgreSQL
    S->>C: POST /v1/chat/completions + key
    C->>L: forwards the stream without buffering
    L->>L: key valid? model in group "api"?<br/>guard: drop client priority, n>1 → 400, cap max_tokens
    L->>R: RPM · TPM · parallel requests · credits
    alt limit exceeded
        L-->>S: 429 + Retry-After (the client retries)
    else within limits
        L->>V: model=qwen-coder, priority=10 → less busy replica
        V->>V: queue: chat (0) before API (10)
        V-->>L: tokens (SSE)
        L->>P: tokens, credits – no prompt content
        L-->>S: response
    end
```

A chat request takes the same path with the Open WebUI service key, the `chat/*` model group and priority 0.

**The three layers of protection:**

1. **Per-key limits**, with the state shared in Redis. They stop a runaway loop before it fills the queue.
2. **vLLM priorities.** They keep the chat responsive when the queue is full.
3. **vLLM continuous batching.** It uses the GPU fully for whatever passes the limits.

On top of that, a combined per-course RPM/TPM ceiling stops one lab group from blocking the others.

A more detailed HTML version of this documentation, with the same diagrams, is published at [https://hrehory.github.io/llm-didactic/](https://hrehory.github.io/llm-didactic/) (source: [docs/index.html](docs/index.html)).

## Models and GPU layout

Students and teachers always use fixed aliases (the `model` field). The model behind an alias changes in `.env` without any change to student code.

| Alias | Server: model | GPU | Context | Laptop |
|---|---|---|---|---|
| `qwen-coder` | Qwen3-Coder-30B-A3B-Instruct (MoE), 2 replicas | 0 and 5 | 65k | Qwen2.5-3B-Instruct-AWQ, 8k context |
| `qwen-instruct` | Qwen3-32B (reasoning mode) | 1 | 32k | the same 3B model |
| `qwen-large` | Qwen2.5-72B-Instruct, FP8, tensor parallel 2 | 2+3 | 32k | the same 3B model |
| `bielik` | Bielik-11B-v2.3-Instruct (Polish) | 4 | 16k | the same 3B model |
| `bge-m3` | bge-m3 embeddings (dim 1024) | 4 | 8k | bge-m3, 2k context |
| `bge-reranker` | bge-reranker-v2-m3 | 4 | 8k | bge-reranker-v2-m3, 2k context |
| `slot-a` | gpt-oss-20b, swappable on request | 6 | 32k | the same 3B model |
| `slot-b` | Qwen2.5-VL-32B-Instruct (images), swappable | 7 | 32k | the same 3B model |

Server and laptop compared, computed from model sizes and the vLLM settings and not measured:

| | Laptop | Server |
|---|---|---|
| GPUs | 1× RTX 3070, 8 GB | 8× RTX PRO 6000, 768 GB |
| Memory reserved by vLLM | ~7 GB | ~686 GB |
| Model weights | ~5 GB | ~366 GB |
| Separate models / vLLM processes | 3 / 3 | 8 / 9 |
| Largest model | 3B parameters | 72B parameters |
| Longest context | 8k tokens | 65k tokens |
| Parallel chat and code requests (`max-num-seqs`) | up to 32 | up to 448, excluding the slots |

**Cards and processes.** The cards are connected over PCIe without NVLink, so a model that fits on one card stays on one card. Only the 72B model uses tensor parallelism. GPU 4 is shared by Bielik, the embedding model and the reranker, which start one after another.

**The GPU column in the portal.** It shows the server layout from [config/backends.toml](config/backends.toml) on the laptop as well. The "Loaded model" column always shows what is really running.

## Roles and limits

Values from [config/policy.toml](config/policy.toml). New values apply to keys issued after the change.

| Role | RPM | TPM | Parallel | Credits / 7 days | Models | Expires | Issued by |
|---|---|---|---|---|---|---|---|
| student | 20 | 60k | 4 | 5 | `api` | end of semester + 14 days | teacher (portal), admin |
| group / project | 40 | 120k | 8 | 20 | `api` | end of semester + 14 days | teacher (portal), admin |
| teacher (API key) | 120 | 400k | 16 | 100 | `api` | end of semester + 30 days | admin |
| teacher (portal key) | – | – | – | – | none | end of semester + 30 days | admin |
| Open WebUI service key | 1000 | 3M | 96 | – | `chat` | never | admin (`llmctl bootstrap`) |
| course (all keys together) | 600 | 1.5M | – | – | – | – | – |

- **Adding a role.** A new role with `issuable_by_teacher = true` appears in the portal at once, with no code change.
- **Privacy.** LiteLLM does not store prompt or response content (`turn_off_message_logging`), only metadata and token counts.

## Where to change what

| I want to… | File | Then |
|---|---|---|
| put another model behind an alias | `.env`: `CODER_MODEL`, `INSTRUCT_MODEL`, `LARGE_MODEL`, … | `docker compose up -d vllm-…` |
| load a requested model into a slot | `scripts/slot.sh set a\|b <model> …` | `scripts/llmctl status` |
| move a model to another GPU | `.env`: `GPU_CODER`, `GPU_LARGE`, …; `config/backends.toml` (labels) | `docker compose up -d` |
| add an alias or a replica | `docker-compose.yml`, `config/litellm/config.yaml` (alias and `chat/` alias), `config/backends.toml` | `docker compose up -d`, restart `litellm` |
| change role limits or semesters | `config/policy.toml` | `docker compose restart portal` |
| change a model's credit weight | `config/litellm/config.yaml`: `input/output_cost_per_token` | `docker compose restart litellm` |
| change the per-person chat limit or the `max_tokens` cap | `.env`: `CHAT_USER_RPM`, `GUARD_MAX_TOKENS` | `docker compose up -d litellm` |
| add a gateway guard rule | `config/litellm/guard_rules.py`: a function in `RULES` + a test | `docker compose restart litellm` |
| set domains and TLS | `.env`: `API_HOST`, `CHAT_HOST`, `CADDY_TLS`; `config/caddy/Caddyfile` | `docker compose up -d caddy` |
| enable SSO for the chat | `.env`: `OPENID_PROVIDER_URL`, `OAUTH_CLIENT_ID`, … | see [docs/admin.md](docs/admin.md#open-webui-login-institutional-sso) |
| upgrade images | `.env`: `VLLM_IMAGE`, `LITELLM_IMAGE`, `OPENWEBUI_IMAGE` | run the acceptance test first |

## Repository layout

| Path | What it is |
|---|---|
| [docker-compose.yml](docker-compose.yml) | the server stack: 9 vLLM processes, LiteLLM, PostgreSQL, Redis, Open WebUI, portal, Caddy |
| [config/litellm/](config/litellm/) | gateway configuration (aliases, priorities, credit weights) and the guard ([guard_rules.py](config/litellm/guard_rules.py) rules, [guard.py](config/litellm/guard.py) LiteLLM plugin) |
| [config/policy.toml](config/policy.toml) | roles, limits, semesters |
| [config/backends.toml](config/backends.toml) | vLLM backends for `llmctl status` and the portal |
| [config/caddy/Caddyfile](config/caddy/Caddyfile) | TLS, domains, API path allowlist |
| [llmops/](llmops/) | our code: teacher portal ([portal.py](llmops/portal.py), [static/index.html](llmops/static/index.html)) and `llmctl` ([cli.py](llmops/cli.py)) |
| [scripts/](scripts/) | `first-start.sh`, `download-models.sh`, `slot.sh`, `laptop.sh`, `llmctl`, `openwebui-models.py` |
| [dev/](dev/) | the laptop stack, the GPU-less dev stack with a vLLM mock, demo account setup |
| [examples/](examples/) | examples for students: quick start, batching within limits, RAG, agent with tools |
| [tools/loadtest.py](tools/loadtest.py) | a lab load test: N students with loops plus a chat latency probe |
| [tests/](tests/) | unit tests and end-to-end gateway tests |
| [docs/](docs/) | guides for administrators, teachers and students, and the HTML documentation |

## Development and tests

```bash
uv venv && uv pip install -e '.[dev]'
.venv/bin/pytest                                   # 99 unit tests: logic, LiteLLM client, portal, llmctl, guard rules, scripts
.venv/bin/ruff check .

# end-to-end: real LiteLLM + PostgreSQL + Redis + portal, with a vLLM mock (no GPU needed)
docker compose --env-file dev/.env.dev -f docker-compose.yml -f dev/compose.dev.yml \
  up -d --build postgres redis litellm portal mock-vllm
.venv/bin/pytest -m integration tests/integration  # 25 tests
```

Each stack has its own Compose project name and volumes, so they never share data:

- the server: `llm-didactic`
- the laptop: `llm-didactic-laptop`
- the dev stack: `llm-didactic-dev`

The laptop and dev stacks use the same local ports, so run only one of them at a time.

## Project status

| Area | Status |
|---|---|
| Keys, limits, model groups, priorities, expiry, credits, portal, Caddy allowlist, gateway guard | tested: 25 end-to-end tests on a real LiteLLM 1.110.4 with a vLLM mock |
| vLLM 0.11 with the production flags, RAG, tool calling, chat priority under load | tested on the laptop (RTX 3070, small models); chat p50 4.0 s vs API 10.0 s under full script load |
| Blackwell GPUs, the target models (`qwen3_coder` parser, FP8 for 72B), memory, real throughput | **to do**: the [acceptance test](docs/admin.md#acceptance-test-on-the-server) on the server |
| Institutional SSO for the chat | **to do**: configure with the IT department |

## Documentation

- [docs/admin.md](docs/admin.md): administrator guide. Installation, semesters, slots, SSO, monitoring, acceptance test, backups.
- [docs/teacher.md](docs/teacher.md): teacher guide. Portal, keys, model requests, preparing a lab.
- [docs/student.md](docs/student.md): student guide. Chat, API, models, limits, rules.
- [HTML documentation](https://hrehory.github.io/llm-didactic/) with the architecture diagrams (source: [docs/index.html](docs/index.html)).
- [examples/](examples/): code examples for students.

## License

[Apache License 2.0](LICENSE).
