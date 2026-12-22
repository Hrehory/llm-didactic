"""Mini-RAG: embeddings (bge-m3) → search → reranking (bge-reranker) → answer (qwen-instruct)."""
import os

import httpx
import numpy as np
from openai import OpenAI

BASE = os.environ["LLM_API_BASE"]          # .../v1
KEY = os.environ["LLM_API_KEY"]
client = OpenAI(base_url=BASE, api_key=KEY, max_retries=8)

docs = [
    "Python was first released in 1991.",
    "The NumPy library provides multi-dimensional arrays and vectorised operations.",
    "Transformers use the attention mechanism instead of recurrence.",
    "vLLM uses PagedAttention to manage KV-cache memory efficiently.",
    "Bielik is a family of Polish-language models developed by SpeakLeash.",
]
question = "How does vLLM save GPU memory?"

emb = client.embeddings.create(model="bge-m3", input=docs + [question])
vecs = np.array([d.embedding for d in emb.data])
vecs /= np.linalg.norm(vecs, axis=1, keepdims=True)
scores = vecs[:-1] @ vecs[-1]
candidates = [docs[i] for i in np.argsort(-scores)[:3]]

rr = httpx.post(f"{BASE}/rerank", headers={"Authorization": f"Bearer {KEY}"},
                json={"model": "bge-reranker", "query": question, "documents": candidates, "top_n": 2}, timeout=60)
rr.raise_for_status()
context = "\n".join(f"- {candidates[r['index']]}" for r in rr.json()["results"])

answer = client.chat.completions.create(
    model="qwen-instruct",
    messages=[{"role": "system", "content": "Answer using only the context."},
              {"role": "user", "content": f"Context:\n{context}\n\nQuestion: {question}"}],
    max_tokens=200, temperature=0,
)
print(context, "\n\n", answer.choices[0].message.content)
