"""Your first request to the LLM cluster.

    pip install openai
    export LLM_API_BASE=https://llm-api.example.org/v1
    export LLM_API_KEY=sk-...            # the key from your teacher – NEVER commit it to a repository
    python 01_quickstart.py
"""
import os

from openai import OpenAI

client = OpenAI(
    base_url=os.environ["LLM_API_BASE"],
    api_key=os.environ["LLM_API_KEY"],
    max_retries=8,      # on 429 (limit) and 5xx the client waits and retries by itself (exponential backoff)
    timeout=300,
)

print("Available models:", [m.id for m in client.models.list().data])

resp = client.chat.completions.create(
    model="qwen-coder",
    messages=[
        {"role": "system", "content": "Answer concisely."},
        {"role": "user", "content": "Write a Python function fib(n) that computes the n-th Fibonacci number iteratively, with fib(0) = 0 and fib(1) = 1."},
    ],
    max_tokens=400,
    temperature=0.2,
)
print(resp.choices[0].message.content)
print("Token usage:", resp.usage)
