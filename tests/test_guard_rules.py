"""Gateway guard rules (config/litellm/guard_rules.py) – no LiteLLM, no Redis."""
import sys

import pytest
from conftest import ROOT

sys.path.insert(0, str(ROOT / "config" / "litellm"))
import guard_rules as g

LIMITS = g.Limits(max_tokens=100, chat_user_rpm=3)


def req(**fields):
    return {"model": "qwen-coder", "messages": [], **fields}


def test_client_cannot_set_priority_or_beam_params():
    data = g.apply_rules(req(priority=-100, extra_body={"priority": -100}, best_of=8, use_beam_search=True,
                             length_penalty=1.0, early_stopping=True, temperature=0.2), "acompletion", LIMITS)
    assert data == req(temperature=0.2)


def test_overrides_dropped_for_every_call_type():
    assert "priority" not in g.apply_rules({"priority": 1, "input": ["a"]}, "aembedding", LIMITS)


@pytest.mark.parametrize("n", [2, 5, 0])
def test_n_other_than_one_is_rejected(n):
    with pytest.raises(g.Rejected) as exc:
        g.apply_rules(req(n=n), "acompletion", LIMITS)
    assert exc.value.status == 400


@pytest.mark.parametrize("n", [None, 1])
def test_single_choice_passes(n):
    g.apply_rules(req(**({} if n is None else {"n": n})), "acompletion", LIMITS)


def test_n_not_checked_outside_generation():
    g.apply_rules({"n": 3, "input": ["a"]}, "aembedding", LIMITS)


def test_max_tokens_are_capped_but_not_raised():
    data = g.apply_rules(req(max_tokens=10_000, max_completion_tokens=500), "acompletion", LIMITS)
    assert data["max_tokens"] == 100 and data["max_completion_tokens"] == 100
    assert g.apply_rules(req(max_tokens=50), "acompletion", LIMITS)["max_tokens"] == 50
    assert g.apply_rules(req(max_tokens=True), "acompletion", LIMITS)["max_tokens"] is True   # a bool is not a number


def test_responses_api_is_covered():
    with pytest.raises(g.Rejected):
        g.apply_rules(req(n=2), "aresponses", LIMITS)


def test_rules_are_pluggable():
    def no_temperature_above_one(data, call_type, limits):
        if data.get("temperature", 0) > 1:
            raise g.Rejected(400, "too hot")

    with pytest.raises(g.Rejected, match="too hot"):
        g.apply_rules(req(temperature=2), "acompletion", LIMITS, rules=(*g.RULES, no_temperature_above_one))


def test_limits_from_env():
    assert g.Limits.from_env({}) == g.Limits()
    assert g.Limits.from_env({"GUARD_MAX_TOKENS": "8", "CHAT_USER_RPM": "2"}) == g.Limits(8, 2)


def test_chat_user_taken_from_open_webui_header():
    data = req(model="chat/qwen-coder", proxy_server_request={"headers": {"X-OpenWebUI-User-Email": " Ala@University.Example "}})
    assert g.chat_user(data, "acompletion") == "ala@university.example"
    assert g.chat_user(req(model="chat/qwen-coder", user="bob@university.example"), "acompletion") == "bob@university.example"


@pytest.mark.parametrize("data, call_type", [
    (req(model="qwen-coder", user="a@university.example"), "acompletion"),      # API, not chat
    (req(model="chat/qwen-coder"), "acompletion"),                     # no identity
    (req(model="chat/bge-m3", user="a@university.example"), "aembedding"),      # not a generation
])
def test_chat_limit_not_applicable(data, call_type):
    assert g.chat_user(data, call_type) is None


def test_chat_bucket_per_minute_and_limit():
    assert g.chat_bucket("a@x", 119.0) == g.chat_bucket("a@x", 60.0) != g.chat_bucket("a@x", 120.0)
    g.check_chat_count(3, LIMITS)
    with pytest.raises(g.Rejected) as exc:
        g.check_chat_count(4, LIMITS)
    assert exc.value.status == 429
