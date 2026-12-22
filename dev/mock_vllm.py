"""A vLLM server mock (OpenAI API) for testing the gateway without a GPU.

The chat response contains JSON with what reached the backend: the host name (which backend),
the `priority`, `n`, `max_tokens`, `best_of` fields (what LiteLLM forwarded) and the model. The text "sleep=<s>"
in the last message delays the response – for concurrency tests.
"""
import asyncio
import json
import os
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse, StreamingResponse

API_KEY = os.environ.get("VLLM_API_KEY", "")
app = FastAPI()
state = {"running": 0, "requests": []}


def check_auth(req: Request):
    if API_KEY and req.headers.get("authorization") != f"Bearer {API_KEY}":
        raise HTTPException(401, "bad api key")


@app.get("/health")
def health():
    return {}


@app.get("/v1/models")
def models(req: Request):
    check_auth(req)
    host = req.headers.get("host", "mock").split(":")[0]
    return {"object": "list", "data": [{"id": host, "root": f"mock/{host}", "max_model_len": 4096}]}


@app.get("/metrics", response_class=PlainTextResponse)
def metrics():
    return (f'vllm:num_requests_running{{model_name="x"}} {state["running"]}\n'
            'vllm:num_requests_waiting{model_name="x"} 0\n'
            'vllm:kv_cache_usage_perc{model_name="x"} 0.25\n')


@app.post("/v1/chat/completions")
async def chat(req: Request):
    check_auth(req)
    body = await req.json()
    host = req.headers.get("host", "").split(":")[0]
    state["requests"].append({"host": host, "body": body})
    del state["requests"][:-200]
    last = str(body["messages"][-1].get("content", ""))
    delay = float(last.split("sleep=", 1)[1].split()[0]) if "sleep=" in last else 0.0
    state["running"] += 1
    try:
        await asyncio.sleep(delay)
    finally:
        state["running"] -= 1
    content = json.dumps({"host": host, "priority": body.get("priority"), "model": body.get("model"),
                          "n": body.get("n"), "max_tokens": body.get("max_tokens"), "best_of": body.get("best_of")})
    usage = {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}
    if body.get("stream"):
        async def gen():
            base = {"id": "mock", "object": "chat.completion.chunk", "created": int(time.time()), "model": body["model"]}
            yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": content}}]}) + "\n\n"
            yield "data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage}) + "\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")
    return {"id": "mock", "object": "chat.completion", "created": int(time.time()), "model": body["model"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": usage}


@app.post("/v1/embeddings")
async def embeddings(req: Request):
    check_auth(req)
    body = await req.json()
    inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
    return {"object": "list", "model": body["model"],
            "data": [{"object": "embedding", "index": i, "embedding": [0.1] * 8} for i in range(len(inputs))],
            "usage": {"prompt_tokens": 5 * len(inputs), "total_tokens": 5 * len(inputs)}}


@app.post("/rerank")
@app.post("/v1/rerank")
@app.post("/v2/rerank")
async def rerank(req: Request):
    check_auth(req)
    body = await req.json()
    docs = body.get("documents", [])
    results = [{"index": i, "relevance_score": 1.0 / (i + 1), "document": {"text": d if isinstance(d, str) else d.get("text")}}
               for i, d in enumerate(docs)]
    return {"id": "mock", "model": body.get("model"), "results": results[: body.get("top_n") or len(results)],
            "usage": {"total_tokens": 10}}


@app.get("/_requests")
def seen():
    return state["requests"]
