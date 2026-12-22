# Teacher guide

This guide is for teachers who hand out API keys to their students and request models for their classes. For the administrator side, see [admin.md](admin.md). For what students should know, see [student.md](student.md).

## Your two keys

The administrator gives each teacher **two keys** (`sk-…`). Both are valid until the end of the semester plus 30 days.

- **An API key** for your own scripts and notebooks. Its limits are higher than a student's. It does not open the portal.
- **A portal key**, which only logs in to the portal. It has no access to any model.

A key pasted into Colab or a repository therefore gives nobody control over your students' keys.

## The portal: `https://<API_HOST>/portal/`

### Available models

The page shows which model is behind each alias and how many requests are waiting in its queue. Before a class, check that the model you need has a green status.

### Issue keys

1. Choose the course and the key type:

   | Key type | Requests per minute | In parallel | Credits per week |
   |---|---|---|---|
   | *individual (student)* | 20 | 4 | 5 |
   | *group / project* | 40 | 8 | 20 |

2. In the labels field, enter one label per line, for example student IDs or team names such as `L1-team3`.
   - You can issue up to 60 keys in one go.
   - A label can be used only once per course.
3. **Download the CSV at once.** Keys are shown only once.
4. **Send each student their own key individually**, for example through your LMS, never in a shared chat.

### Course keys

This list shows each key's credit usage in the current week. A key that has leaked or is eating its limits can be revoked: select it and click **Revoke selected**. Then issue a new key with a different label.

**Keep the portal key out of your scripts.** It does not work with the models anyway, and if it leaks, someone can issue and revoke keys for your course. If any of your keys leaks, tell the administrator at once: they will revoke both and give you new ones.

### Request a model

Give three things:

- the Hugging Face model id, for example `microsoft/phi-4`;
- the dates you need it;
- a short justification: the class, the number of people and the kind of traffic.

**How the request moves:**

1. The request starts as `new`.
2. The administrator sets it to `approved` or `rejected`, often with a note.
3. Once the model is loaded into slot `slot-a` or `slot-b`, the request becomes `deployed`. Students then use `model="slot-a"` (or `slot-b`).

Refresh the portal to see the status and the administrator's note. There are no e-mail notifications. Send the request at least a week before the class.

### The same through the API

Everything the portal does is also available through its API, for example:

```bash
read -rs TEACHER_PORTAL_KEY && export TEACHER_PORTAL_KEY     # paste the portal key
curl -s https://<API_HOST>/portal/courses/DNN-2026Z/keys \
  -H "Authorization: Bearer $TEACHER_PORTAL_KEY" -H 'Content-Type: application/json' \
  -d '{"role":"student","labels":["301234","301235"]}'
```

The full API reference is at `https://<API_HOST>/portal/docs`.

## Preparing a lab

- **Which model?**
  - **`qwen-coder`** is the default choice. It is the fastest and has two replicas.
  - **`qwen-large`** (72B) costs 3× the credits and has one instance. Use it for evaluation and hard tasks, not for 15 people running loops.
  - **`bielik`** is for tasks in Polish.
  - **`bge-m3`** (embeddings) and **`bge-reranker`** are for RAG.
- **The limits are teaching material.** Code without concurrency control gets HTTP 429. Show students [examples/02_batch_async.py](../examples/02_batch_async.py), which uses a semaphore and retries. Every commercial API works the same way.
- **The peak at the start of a class is normal.** If everyone starts the same notebook at once, some requests wait in the queue for a few seconds. The browser chat has priority over scripts.
- **Credits reset every 7 days.** If a project needs more, for example an evaluation on a large dataset, issue a group key or ask the administrator for a key with a higher budget.

## Data and privacy

**The API gateway.** It does not store prompt content, only the token count and a timestamp for each key.

**The chat.** Open WebUI stores the conversation history in the user's account, and the user can delete it.

Remind students not to paste personal or confidential data.
