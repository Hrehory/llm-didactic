"""End-to-end gateway tests on the dev stack (LiteLLM + Postgres + Redis + portal + vLLM mock).

    docker compose --env-file dev/.env.dev -f docker-compose.yml -f dev/compose.dev.yml \
        up -d --build postgres redis litellm portal mock-vllm
    .venv/bin/pytest -m integration tests/integration -v
"""
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import secrets
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.integration
ROOT = Path(__file__).resolve().parents[2]
GATEWAY = "http://127.0.0.1:4000"
PORTAL = "http://127.0.0.1:18080"
sys.path.insert(0, str(ROOT / "dev"))
from devkit import env_value

MASTER = env_value(ROOT / "dev/.env.dev", "LITELLM_MASTER_KEY")
COMPOSE = ["docker", "compose", "--env-file", "dev/.env.dev", "-f", "docker-compose.yml", "-f", "dev/compose.dev.yml"]


def llmctl(*args: str) -> str:
    res = subprocess.run([*COMPOSE, "exec", "-T", "portal", "llmctl", *args], cwd=ROOT,
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr + res.stdout
    return res.stdout


def chat(key: str, model: str, text: str = "hej", timeout: float = 30, headers: dict | None = None,
         **extra) -> httpx.Response:
    return httpx.post(f"{GATEWAY}/v1/chat/completions", headers={"Authorization": f"Bearer {key}", **(headers or {})},
                      json={"model": model, "messages": [{"role": "user", "content": text}], **extra}, timeout=timeout)


def master_key(**payload) -> str:
    r = httpx.post(f"{GATEWAY}/key/generate", headers={"Authorization": f"Bearer {MASTER}"},
                   json={"models": ["api"], "key_alias": f"itest/{secrets.token_hex(4)}", "duration": "1h", **payload})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def backend_view(resp: httpx.Response) -> dict:
    assert resp.status_code == 200, resp.text
    return json.loads(resp.json()["choices"][0]["message"]["content"])


@pytest.fixture(scope="module")
def course():
    """A fresh course, a teacher with a key pair and 4 student keys issued through the portal."""
    suffix = secrets.token_hex(3).upper()
    code, teacher = f"IT{suffix}", f"t{suffix.lower()}@university.example"
    llmctl("course", "create", code, "--semester", "2026Z", "--name", "Test", "--teacher", teacher)
    out = llmctl("teacher", "key", teacher, "--semester", "2026Z", "--format", "env")
    env = dict(line.split("=", 1) for line in out.split())
    tid = f"{code}-2026Z"
    r = httpx.post(f"{PORTAL}/courses/{tid}/keys", headers={"Authorization": f"Bearer {env['TEACHER_PORTAL_KEY']}"},
                   json={"role": "student", "labels": ["s1", "s2", "s3", "s4"]}, timeout=30)
    assert r.status_code == 200, r.text
    return {"tid": tid, "email": teacher, "teacher_key": env["TEACHER_API_KEY"],
            "portal_key": env["TEACHER_PORTAL_KEY"],
            "students": {k["alias"].rsplit("/", 1)[1]: k["key"] for k in r.json()}}


@pytest.fixture(scope="module")
def chat_key():
    r = httpx.post(f"{GATEWAY}/key/generate", headers={"Authorization": f"Bearer {MASTER}"},
                   json={"models": ["chat"], "key_alias": f"itest/chat/{secrets.token_hex(3)}", "duration": "1h"})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def test_student_gets_api_model_with_low_priority(course):
    seen = backend_view(chat(course["students"]["s1"], "qwen-coder"))
    assert seen["priority"] == 10
    assert seen["host"] in {"vllm-coder", "vllm-coder-2"}
    assert seen["model"] == "qwen-coder"


def test_replicas_share_load_under_concurrency(course):
    # least-busy: with simultaneous requests the traffic spreads over both qwen-coder replicas
    key = course["teacher_key"]   # max_parallel=16
    with cf.ThreadPoolExecutor(12) as ex:
        hosts = list(ex.map(lambda _: backend_view(chat(key, "qwen-coder", "sleep=2"))["host"], range(12)))
    assert set(hosts) == {"vllm-coder", "vllm-coder-2"}, hosts


def test_student_cannot_use_chat_aliases(course):
    r = chat(course["students"]["s1"], "chat/qwen-coder")
    assert r.status_code in (401, 403), r.text


def test_student_model_list_is_api_group_only(course):
    r = httpx.get(f"{GATEWAY}/v1/models", headers={"Authorization": f"Bearer {course['students']['s1']}"})
    ids = {m["id"] for m in r.json()["data"]}
    assert {"qwen-coder", "qwen-instruct", "qwen-large", "bielik", "bge-m3", "slot-a"} <= ids
    assert not any(i.startswith("chat/") for i in ids)


def test_chat_key_gets_high_priority(chat_key):
    seen = backend_view(chat(chat_key, "chat/qwen-large"))
    assert seen["priority"] == 0 and seen["host"] == "vllm-large"
    assert chat(chat_key, "qwen-large").status_code in (401, 403)


def test_embeddings_and_rerank(course):
    h = {"Authorization": f"Bearer {course['students']['s1']}"}
    r = httpx.post(f"{GATEWAY}/v1/embeddings", headers=h, json={"model": "bge-m3", "input": ["a", "b"]})
    assert r.status_code == 200, r.text
    assert len(r.json()["data"]) == 2
    r = httpx.post(f"{GATEWAY}/v1/rerank", headers=h,
                   json={"model": "bge-reranker", "query": "q", "documents": ["x", "y", "z"], "top_n": 2})
    assert r.status_code == 200, r.text
    assert len(r.json()["results"]) == 2


def test_key_expires_after_semester_plus_grace(course):
    r = httpx.get(f"{GATEWAY}/key/info", headers={"Authorization": f"Bearer {course['students']['s2']}"})
    info = r.json()["info"]
    exp = dt.datetime.fromisoformat(info["expires"].replace("Z", "+00:00")).date()
    assert dt.date(2027, 3, 14) <= exp <= dt.date(2027, 3, 16)
    assert info["rpm_limit"] == 20 and info["max_parallel_requests"] == 4 and info["models"] == ["api"]


def test_parallel_limit_rejects_loop_flood(course):
    key = course["students"]["s3"]
    with cf.ThreadPoolExecutor(10) as ex:
        codes = list(ex.map(lambda _: chat(key, "qwen-coder", "sleep=3").status_code, range(10)))
    assert codes.count(200) >= 1
    assert codes.count(429) >= 1, codes
    assert codes.count(200) <= 4 + 1, codes   # max_parallel=4 (+1 tolerance for a race between workers)


def test_rpm_limit(course):
    key = course["students"]["s4"]
    codes = [chat(key, "qwen-coder").status_code for _ in range(26)]
    assert 429 in codes, codes
    assert codes[:15].count(200) == 15, codes


def test_teacher_scope_and_revoke(course):
    h = {"Authorization": f"Bearer {course['portal_key']}"}
    other = httpx.post(f"{PORTAL}/courses/DNN-2026Z/keys", headers=h, json={"labels": ["x"]})
    assert other.status_code in (400, 403)
    r = httpx.post(f"{PORTAL}/courses/{course['tid']}/keys/revoke", headers=h,
                   json={"aliases": [f"{course['tid']}/student/s2"]})
    assert r.status_code == 200, r.text
    assert chat(course["students"]["s2"], "qwen-coder").status_code in (400, 401, 403)
    rows = httpx.get(f"{PORTAL}/courses/{course['tid']}/keys", headers=h).json()
    assert {r["alias"].rsplit("/", 1)[1] for r in rows} == {"s1", "s3", "s4"}


def test_public_models_page():
    rows = httpx.get(f"{PORTAL}/models").json()
    assert {r["name"] for r in rows if r["up"]} >= {"vllm-coder", "vllm-large", "vllm-slot-a"}


# --- gateway guard (config/litellm/guard.py) ---------------------------------------------------

def test_client_cannot_raise_own_priority(course):
    key = course["students"]["s1"]
    assert backend_view(chat(key, "qwen-coder", priority=-100))["priority"] == 10
    assert backend_view(chat(key, "qwen-coder", extra_body={"priority": -100}))["priority"] == 10


def test_n_above_one_is_rejected(course):
    # vLLM 0.11 with --scheduling-policy priority crashes (EngineCore) on a request with n>1
    key = course["students"]["s1"]
    r = chat(key, "qwen-coder", n=3)
    assert r.status_code == 400, r.text
    assert backend_view(chat(key, "qwen-coder", n=1))["n"] in (None, 1)


def test_max_tokens_capped_and_beam_params_dropped(course):
    seen = backend_view(chat(course["students"]["s1"], "qwen-coder", max_tokens=1_000_000, best_of=8))
    assert seen["max_tokens"] <= 16384 and seen["best_of"] is None


def test_chat_user_rate_limit_is_per_person(chat_key):
    a = {"X-OpenWebUI-User-Email": f"a{secrets.token_hex(3)}@university.example"}
    b = {"X-OpenWebUI-User-Email": f"b{secrets.token_hex(3)}@university.example"}
    with cf.ThreadPoolExecutor(8) as ex:
        codes = list(ex.map(lambda _: chat(chat_key, "chat/qwen-coder", headers=a).status_code, range(40)))
    assert 429 in codes, codes                       # CHAT_USER_RPM=30 per person
    assert chat(chat_key, "chat/qwen-coder", headers=b).status_code == 200   # others can still chat


# --- limits that no test checked before ----------------------------------------------------

def test_weekly_budget_is_enforced():
    key = master_key(max_budget=0.00002)        # about 1–2 mock requests (30 tokens × 5e-7)
    codes = []
    for _ in range(20):
        codes.append(chat(key, "qwen-coder").status_code)
        if codes[-1] != 200:
            break
        time.sleep(1)
    assert codes[0] == 200 and codes[-1] == 422, codes      # LiteLLM: budget_exceeded


def test_course_rpm_cap_applies_to_all_keys_together():
    team = f"itest-{secrets.token_hex(3)}"
    r = httpx.post(f"{GATEWAY}/team/new", headers={"Authorization": f"Bearer {MASTER}"},
                   json={"team_id": team, "team_alias": team, "models": ["api"], "rpm_limit": 4})
    assert r.status_code == 200, r.text
    keys = [master_key(team_id=team) for _ in range(3)]
    codes = [chat(keys[i % 3], "qwen-coder").status_code for i in range(12)]
    assert 429 in codes, codes


def test_blocked_key_is_rejected():
    key = master_key()
    assert chat(key, "qwen-coder").status_code == 200
    r = httpx.post(f"{GATEWAY}/key/block", headers={"Authorization": f"Bearer {MASTER}"}, json={"key": key})
    assert r.status_code == 200, r.text
    assert chat(key, "qwen-coder").status_code in (401, 403)


def test_portal_rejects_token_that_is_not_a_key(course):
    # a key hash (e.g. from the logs) must not work as a teacher key
    token_hash = hashlib.sha256(course["portal_key"].encode()).hexdigest()   # this is how LiteLLM stores the key
    r = httpx.get(f"{PORTAL}/me", headers={"Authorization": f"Bearer {token_hash}"})
    assert r.status_code in (401, 403), r.text
    assert httpx.get(f"{PORTAL}/me", headers={"Authorization": f"Bearer {course['portal_key']}"}).status_code == 200


# --- two teacher keys --------------------------------------------------------------------------

def test_script_key_does_not_open_portal(course):
    # a leaked scripts key (Colab, a repository) gives no control over the course's keys
    r = httpx.get(f"{PORTAL}/me", headers={"Authorization": f"Bearer {course['teacher_key']}"})
    assert r.status_code == 403 and "scripts key" in r.json()["detail"]
    assert backend_view(chat(course["teacher_key"], "qwen-coder"))["priority"] == 10


@pytest.mark.parametrize("model", ["qwen-coder", "chat/qwen-coder", "slot-a"])
def test_portal_key_cannot_call_models(course, model):
    r = chat(course["portal_key"], model)
    assert r.status_code in (401, 403), r.text
    r = httpx.post(f"{GATEWAY}/v1/embeddings", headers={"Authorization": f"Bearer {course['portal_key']}"},
                   json={"model": "bge-m3", "input": ["a"]})
    assert r.status_code in (401, 403), r.text


def test_portal_only_placeholder_is_not_a_model(course):
    # LiteLLM shows the group name like a model, but the gateway has no such model: the request never reaches vLLM
    # (429 from tpm=1 or 400 "unknown model" – never 200)
    r = httpx.get(f"{GATEWAY}/v1/models", headers={"Authorization": f"Bearer {course['portal_key']}"})
    assert {m["id"] for m in r.json()["data"]} <= {"portal-only"}, r.text
    assert chat(course["portal_key"], "portal-only").status_code in (400, 401, 403, 429)


def test_teacher_revoke_kills_both_keys():
    suffix = secrets.token_hex(3)
    email = f"rev{suffix}@university.example"
    env = dict(line.split("=", 1) for line in llmctl("teacher", "key", email, "--semester", "2026Z",
                                                     "--format", "env").split())
    assert httpx.get(f"{PORTAL}/me", headers={"Authorization": f"Bearer {env['TEACHER_PORTAL_KEY']}"}).status_code == 200
    llmctl("teacher", "revoke", email, "--semester", "2026Z")
    assert httpx.get(f"{PORTAL}/me", headers={"Authorization": f"Bearer {env['TEACHER_PORTAL_KEY']}"}).status_code == 403
    assert chat(env["TEACHER_API_KEY"], "qwen-coder").status_code in (400, 401, 403)
