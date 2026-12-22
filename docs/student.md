# Teaching LLM: student guide

This guide is for students who use the browser chat or call the models from their own code.

## Two ways in

1. **The browser chat** at `https://<CHAT_HOST>`. Use it for questions, prompt experiments and uploading documents.
2. **An OpenAI-compatible API** for scripts, agents, evaluation and RAG. Your teacher gives you a key `sk-…`.

```bash
pip install openai
export LLM_API_BASE=https://<API_HOST>/v1
read -rs LLM_API_KEY && export LLM_API_KEY     # paste your key and press Enter
```

```python
import os
from openai import OpenAI
client = OpenAI(base_url=os.environ["LLM_API_BASE"], api_key=os.environ["LLM_API_KEY"], max_retries=8)
r = client.chat.completions.create(model="qwen-coder", messages=[{"role": "user", "content": "Hello!"}])
print(r.choices[0].message.content)
```

LangChain, LlamaIndex and other libraries that support an "OpenAI-compatible API" also work: give them the `base_url` and your key. More examples are in [examples/](../examples/).

## Models

| `model=` | What for |
|---|---|
| `qwen-coder` | code, agents, most tasks; the fastest |
| `qwen-instruct` | general tasks and reasoning |
| `qwen-large` | hard tasks; uses 3× more credits |
| `bielik` | texts in Polish |
| `bge-m3` | embeddings (`client.embeddings.create`) |
| `bge-reranker` | reranking: `POST $LLM_API_BASE/rerank` |
| `slot-a`, `slot-b` | models requested for specific classes (listed at `https://<API_HOST>/portal/`) |

## Your key's limits and what follows from them

**The limits:**

- up to **4 parallel** requests and **20 per minute**;
- **5 credits per week**, where 1 credit ≈ 1 million tokens of the 32B model;
- the key expires 14 days after the end of the semester.

To check your own limits and usage:

```bash
curl -s ${LLM_API_BASE%/v1}/key/info -H "Authorization: Bearer $LLM_API_KEY"
```

**What the server returns:**

| Situation | Response | What to do |
|---|---|---|
| Too many requests per minute or in parallel | **HTTP 429** | the `openai` client with `max_retries=8` waits and retries on its own |
| Weekly credits used up | **HTTP 422** (`budget_exceeded`) | wait: credits return 7 days after your first request of the period |
| A request with `n > 1` | **HTTP 400** | send several answer variants as separate requests |

**In the browser chat** the limit is 30 requests per minute per person.

**Writing code that respects the limits:**

- When you send many requests, limit concurrency to 4 with a semaphore (see [examples/02_batch_async.py](../examples/02_batch_async.py)).
- Give agents a hard step limit (see [examples/04_agent_tools.py](../examples/04_agent_tools.py)).

## Rules

- **Your key is personal.** Never put it in a repository or in a notebook you hand in. Keep it in an environment variable, or in a `.env` file that is listed in `.gitignore`.
- **Do not send personal or confidential data.**
- **Do not flood the server.** A loop without a stop condition, or parallel requests "at full speed", eats into the limits of your whole lab group. A key used this way may be revoked.
- **What is stored.** The content of API requests is not stored, only the number of tokens.
