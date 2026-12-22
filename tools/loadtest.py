"""A "lab session" load test: N students with their own keys query a model in a loop,
while a probe measures the latency of chat (Open WebUI) requests.

Acceptance goal: under full script load the chat still answers quickly (priority),
and student loops get 429 instead of clogging the queue.

    llmctl keys issue LOADTEST-2026Z --count 15 --out - > /tmp/keys.csv
    python tools/loadtest.py --base https://llm-api.../v1 --keys /tmp/keys.csv \
        --chat-key $OPENWEBUI_LITELLM_KEY --model qwen-coder --seconds 120
"""
import argparse
import asyncio
import csv
import statistics
import time

import httpx

PROMPT = "Write a Python function that sorts a list of dicts by the 'age' key and explain it briefly."


async def call(client, base, key, model, max_tokens):
    t0 = time.perf_counter()
    try:
        r = await client.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"},
                              json={"model": model, "messages": [{"role": "user", "content": PROMPT}],
                                    "max_tokens": max_tokens})
        return r.status_code, time.perf_counter() - t0, (r.json().get("usage") or {}).get("completion_tokens", 0) if r.status_code == 200 else 0
    except httpx.HTTPError:
        return 0, time.perf_counter() - t0, 0


async def student(client, args, key, deadline, stats, loops):
    async def worker():
        while time.perf_counter() < deadline:
            code, dt_, toks = await call(client, args.base, key, args.model, args.max_tokens)
            stats.append((code, dt_, toks))
            if code == 429:
                await asyncio.sleep(1)   # a "naive" student: short sleep and carry on
    await asyncio.gather(*(worker() for _ in range(loops)))


async def chat_probe(client, args, deadline, lat):
    while time.perf_counter() < deadline:
        code, dt_, _ = await call(client, args.base, args.chat_key, f"chat/{args.model}", 64)
        if code == 200:
            lat.append(dt_)
        await asyncio.sleep(args.probe_interval)


def pct(xs, p):
    return sorted(xs)[min(len(xs) - 1, int(p / 100 * len(xs)))] if xs else float("nan")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="e.g. https://llm-api.example.org/v1")
    ap.add_argument("--keys", required=True, help="CSV with a key column (from llmctl --out -)")
    ap.add_argument("--chat-key", help="Open WebUI key – measures chat latency under load")
    ap.add_argument("--model", default="qwen-coder")
    ap.add_argument("--loops-per-student", type=int, default=6, help="how many parallel loops each student runs")
    ap.add_argument("--max-tokens", type=int, default=256)
    ap.add_argument("--seconds", type=int, default=120)
    ap.add_argument("--probe-interval", type=float, default=3)
    args = ap.parse_args()

    with open(args.keys, newline="") as fh:
        keys = [row["key"] for row in csv.DictReader(fh)]
    deadline = time.perf_counter() + args.seconds
    stats, probe = [], []
    async with httpx.AsyncClient(timeout=600, limits=httpx.Limits(max_connections=1000)) as client:
        tasks = [student(client, args, k, deadline, stats, args.loops_per_student) for k in keys]
        if args.chat_key:
            tasks.append(chat_probe(client, args, deadline, probe))
        t0 = time.perf_counter()
        await asyncio.gather(*tasks)
        wall = time.perf_counter() - t0

    ok = [s for s in stats if s[0] == 200]
    codes = {}
    for c, *_ in stats:
        codes[c] = codes.get(c, 0) + 1
    print(f"students: {len(keys)} × {args.loops_per_student} loops, time {wall:.0f} s")
    print(f"response codes: {dict(sorted(codes.items()))}")
    if ok:
        lat = [s[1] for s in ok]
        print(f"scripts      – latency p50 {pct(lat, 50):.1f} s, p95 {pct(lat, 95):.1f} s;"
              f" throughput {sum(s[2] for s in ok) / wall:.0f} tok/s")
    if probe:
        print(f"chat (probe) – p50 {statistics.median(probe):.1f} s, p95 {pct(probe, 95):.1f} s, n={len(probe)}")


if __name__ == "__main__":
    asyncio.run(main())
