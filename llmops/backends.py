"""vLLM backend status: which model is loaded and how many requests are queued."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

import httpx

METRICS = {
    "running": ("vllm:num_requests_running",),
    "waiting": ("vllm:num_requests_waiting",),
    # the metric name changed between vLLM versions
    "kv_cache": ("vllm:kv_cache_usage_perc", "vllm:gpu_cache_usage_perc"),
}


@dataclass(frozen=True)
class Backend:
    name: str
    url: str
    gpus: str
    aliases: tuple[str, ...]


def load_backends(path: str | Path) -> list[Backend]:
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)
    return [Backend(b["name"], b["url"].rstrip("/"), str(b.get("gpus", "")), tuple(b.get("aliases", [])))
            for b in raw.get("backend", [])]


def parse_metrics(text: str) -> dict[str, float]:
    """Sums selected Prometheus metrics (across all labels)."""
    sums: dict[str, float] = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        name = line.split("{", 1)[0].split(" ", 1)[0]
        try:
            value = float(line.rsplit(" ", 1)[1])
        except (IndexError, ValueError):
            continue
        sums[name] = sums.get(name, 0.0) + value
    out = {}
    for key, names in METRICS.items():
        for n in names:
            if n in sums:
                out[key] = sums[n]
                break
    return out


def probe(backend: Backend, api_key: str | None, client: httpx.Client) -> dict:
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    row = {"name": backend.name, "gpus": backend.gpus, "aliases": list(backend.aliases),
           "up": False, "model": None, "max_model_len": None}
    try:
        r = client.get(f"{backend.url}/v1/models", headers=headers)
        r.raise_for_status()
        data = r.json().get("data") or [{}]
        row["model"] = data[0].get("root") or data[0].get("id")
        row["max_model_len"] = data[0].get("max_model_len")
        row["up"] = True
        m = client.get(f"{backend.url}/metrics")
        if m.status_code == 200:
            row.update(parse_metrics(m.text))
    except (httpx.HTTPError, ValueError):
        pass
    return row


def probe_all(backends: list[Backend], api_key: str | None, timeout: float = 3) -> list[dict]:
    with httpx.Client(timeout=timeout) as client:
        return [probe(b, api_key, client) for b in backends]
