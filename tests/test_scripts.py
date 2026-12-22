"""Regression tests for the admin scripts: a copy of scripts/ in a temporary directory + a fake docker.

The fake records every call in docker.log, so we check what a script would do on the server,
and the .env in the temporary directory shows what it would write.
"""
import os
import shutil
import stat
import subprocess

import pytest
from conftest import ROOT

FAKE_DOCKER = """#!/usr/bin/env bash
echo "$*" >> "$FAKE_LOG"
if [[ "$*" == *"llmctl bootstrap"* ]]; then echo "Put in .env:  OPENWEBUI_LITELLM_KEY=sk-ui-fake"; fi
exit 0
"""


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "scripts").mkdir()
    for name in ("lib.sh", "slot.sh", "download-models.sh", "first-start.sh"):
        shutil.copy(ROOT / "scripts" / name, tmp_path / "scripts" / name)
    shutil.copy(ROOT / ".env.example", tmp_path / ".env.example")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    return tmp_path


def sh(repo, script, *args, env_text=None):
    if env_text is not None:
        (repo / ".env").write_text(env_text)
    env = {**os.environ, "PATH": f"{repo / 'bin'}:{os.environ['PATH']}", "FAKE_LOG": str(repo / "docker.log")}
    res = subprocess.run(["bash", str(repo / "scripts" / script), *args], cwd=repo, env=env,
                         capture_output=True, text=True, timeout=60)
    return res


def env_of(repo):
    return dict(line.split("=", 1) for line in (repo / ".env").read_text().splitlines() if "=" in line and not line.startswith("#"))


def docker_calls(repo):
    log = repo / "docker.log"
    return log.read_text().splitlines() if log.exists() else []


# --- lib.sh ---------------------------------------------------------------------------------

def lib(repo, code):
    return subprocess.run(["bash", "-c", f"set -euo pipefail; source scripts/lib.sh; {code}"], cwd=repo,
                          capture_output=True, text=True, check=True).stdout


def test_env_get_and_set(repo):
    (repo / ".env").write_text("A=1\nWEBUI_NAME=Campus chat\nEMPTY=\nB=x=y")   # no trailing \n
    assert lib(repo, "env_get A") == "1\n"
    assert lib(repo, "env_get WEBUI_NAME") == "Campus chat\n"
    assert lib(repo, "env_get EMPTY dflt") == "dflt\n" and lib(repo, "env_get MISSING dflt") == "dflt\n"
    assert lib(repo, "env_get B") == "x=y\n"
    lib(repo, "env_set A 2; env_set NEW 'a b&c\\\\1'")
    assert env_of(repo) == {"A": "2", "WEBUI_NAME": "Campus chat", "EMPTY": "", "B": "x=y", "NEW": "a b&c\\\\1"}


# --- slot.sh --------------------------------------------------------------------------------

def test_slot_set_writes_full_config(repo):
    res = sh(repo, "slot.sh", "set", "a", "org/m", "--", "--max-model-len=8192", env_text="SLOT_A_ARGS=--old\nSLOT_A_TP=2\n")
    assert res.returncode == 0, res.stderr
    e = env_of(repo)
    assert (e["SLOT_A_MODEL"], e["SLOT_A_GPUS"], e["SLOT_A_TP"], e["SLOT_A_ARGS"]) == ("org/m", "6", "1", "--max-model-len=8192")
    assert "compose up -d vllm-slot-a" in docker_calls(repo)


def test_slot_a_on_two_gpus_stops_b_first(repo):
    res = sh(repo, "slot.sh", "set", "a", "org/big", "--tp", "2", env_text="SLOT_B_SCALE=1\n")
    assert res.returncode == 0, res.stderr
    assert env_of(repo)["SLOT_A_GPUS"] == "6,7" and env_of(repo)["SLOT_B_SCALE"] == "0"
    assert docker_calls(repo) == ["compose up -d vllm-slot-b", "compose up -d vllm-slot-a"]


def test_slot_a_back_to_one_gpu_restores_b(repo):
    sh(repo, "slot.sh", "set", "a", "org/big", "--tp", "2", env_text="")
    (repo / "docker.log").unlink()
    assert sh(repo, "slot.sh", "set", "a", "org/small").returncode == 0
    assert env_of(repo)["SLOT_B_SCALE"] == "1"
    assert docker_calls(repo) == ["compose up -d vllm-slot-a", "compose up -d vllm-slot-b"]


@pytest.mark.parametrize("args, env_text, message", [
    (("set", "b", "org/m"), "SLOT_A_GPUS=6,7\n", "Slot B has only GPU 7"),
    (("set", "b", "org/m", "--tp", "2", "--gpus", "6,7"), "", "Slot B has only GPU 7"),
    (("set", "a", "org/m", "--gpus", "6,7"), "", "must equal --tp"),
    (("set", "a", "org/m", "--tp", "3"), "", "1 or 2"),
    (("off", "a"), "", "Only slot b can be switched off"),
])
def test_slot_refuses_invalid_layouts(repo, args, env_text, message):
    res = sh(repo, "slot.sh", *args, env_text=env_text)
    assert res.returncode == 2 and message in res.stderr
    assert docker_calls(repo) == []


def test_slot_off_b(repo):
    assert sh(repo, "slot.sh", "off", "b", env_text="SLOT_B_SCALE=1\n").returncode == 0
    assert env_of(repo)["SLOT_B_SCALE"] == "0"


# --- download-models.sh ---------------------------------------------------------------------

def test_download_models_uses_env_and_defaults(repo):
    res = sh(repo, "download-models.sh", env_text="WEBUI_NAME=Chat with spaces\nCODER_MODEL=org/coder\nHF_CACHE_DIR=./cache\n")
    assert res.returncode == 0, res.stderr
    calls = docker_calls(repo)
    assert len(calls) == 8 and (repo / "cache").is_dir()
    assert "download org/coder" in calls[0] and "download BAAI/bge-m3" in calls[4]
    assert all("vllm/vllm-openai:v0.11.0" in c for c in calls)


def test_download_models_needs_env(repo):
    res = sh(repo, "download-models.sh")
    assert res.returncode == 1 and "No .env" in res.stderr


# --- first-start.sh -------------------------------------------------------------------------

def test_first_start_requires_admin_email(repo):
    res = sh(repo, "first-start.sh")
    assert res.returncode == 1 and "OPENWEBUI_ADMIN_EMAIL" in res.stderr
    assert stat.S_IMODE((repo / ".env").stat().st_mode) == 0o600
    e = env_of(repo)
    assert e["LITELLM_MASTER_KEY"].startswith("sk-admin-") and e["LITELLM_SALT_KEY"].startswith("sk-salt-")
    assert docker_calls(repo) == []


def test_first_start_full_run_is_idempotent(repo):
    sh(repo, "first-start.sh")
    text = (repo / ".env").read_text().replace("OPENWEBUI_ADMIN_EMAIL=", "OPENWEBUI_ADMIN_EMAIL=admin@university.example")
    res = sh(repo, "first-start.sh", env_text=text)
    assert res.returncode == 0, res.stderr
    e = env_of(repo)
    assert e["OPENWEBUI_LITELLM_KEY"] == "sk-ui-fake" and len(e["OPENWEBUI_ADMIN_PASSWORD"]) >= 20
    assert "compose exec -T portal llmctl bootstrap" in docker_calls(repo)
    secrets_before = {k: e[k] for k in ("LITELLM_MASTER_KEY", "LITELLM_SALT_KEY", "OPENWEBUI_ADMIN_PASSWORD")}
    (repo / "docker.log").unlink()
    assert sh(repo, "first-start.sh").returncode == 0
    assert {k: env_of(repo)[k] for k in secrets_before} == secrets_before      # the salt does NOT change
    assert not any("bootstrap" in c for c in docker_calls(repo))
