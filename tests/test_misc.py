from conftest import ROOT

from llmops.backends import load_backends, parse_metrics
from llmops.cli import read_roster


def test_parse_metrics_sums_labels_and_handles_renames():
    text = """# HELP x
vllm:num_requests_running{model_name="a",engine="0"} 3.0
vllm:num_requests_running{model_name="a",engine="1"} 2.0
vllm:num_requests_waiting{model_name="a"} 7.0
vllm:gpu_cache_usage_perc{model_name="a"} 0.5
"""
    assert parse_metrics(text) == {"running": 5.0, "waiting": 7.0, "kv_cache": 0.5}


def test_backends_cover_litellm_config():
    import re
    cfg = (ROOT / "config/litellm/config.yaml").read_text()
    hosts = set(re.findall(r"api_base: http://([a-z0-9-]+):8000", cfg))
    names = {b.name for b in load_backends(ROOT / "config/backends.toml")}
    assert hosts == names


def test_read_roster_variants(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("first_name,last_name,student_id\nJan,K,301230\n", encoding="utf-8")
    assert read_roster(str(p)) == ["301230"]
    p.write_text("imie;nazwisko;nr_albumu\nJan;K;301234\nAla;M;301235\n", encoding="utf-8")
    assert read_roster(str(p)) == ["301234", "301235"]
    p.write_text("301234\n301235\n\n", encoding="utf-8")
    assert read_roster(str(p)) == ["301234", "301235"]
    p.write_text("﻿email,group\na@university.example,L1\n", encoding="utf-8")
    assert read_roster(str(p)) == ["a@university.example"]


def test_read_roster_header_with_space(tmp_path):
    # a Polish USOS export: "Nr albumu" (student ID) with a space and a capital letter
    p = tmp_path / "usos.csv"
    p.write_text("Imię;Nazwisko;Nr albumu\nAnna;Nowak;301234\n", encoding="utf-8")
    assert read_roster(str(p)) == ["301234"]
