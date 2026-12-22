"""The LiteLLM admin API client on a substituted HTTP transport (no network)."""
import httpx
import pytest
from conftest import FakeAdmin

from llmops.litellm_api import LiteLLMAdmin, LiteLLMError
from llmops.service import KeyStore


def admin_with(handler) -> LiteLLMAdmin:
    return LiteLLMAdmin("http://litellm", "sk-master",
                        client=httpx.Client(base_url="http://litellm", transport=httpx.MockTransport(handler)))


def test_real_client_and_fake_implement_the_same_port():
    port = {n for n in vars(KeyStore) if not n.startswith("_")}
    assert port <= set(dir(LiteLLMAdmin)) and port <= set(dir(FakeAdmin))


def test_iter_keys_walks_all_pages_with_filters():
    seen = []

    def handler(req: httpx.Request):
        seen.append(dict(req.url.params))
        page = int(req.url.params["page"])
        return httpx.Response(200, json={"keys": [{"key_alias": f"k{page}"}, "hash-only"], "total_pages": 3})

    keys = list(admin_with(handler).iter_keys(team_id="DNN-2026Z"))
    assert [k["key_alias"] for k in keys] == ["k1", "k2", "k3"]
    assert all(p["team_id"] == "DNN-2026Z" and p["return_full_object"] == "true" for p in seen)


def test_master_key_used_for_admin_calls_and_own_key_for_key_info():
    auth = []

    def handler(req):
        auth.append(req.headers["authorization"])
        return httpx.Response(200, json={"info": {"key_alias": "x"}} if req.url.path == "/key/info" else {})

    api = admin_with(handler)
    api.update_team({"team_id": "t"})
    assert api.own_key_info("sk-teacher") == {"key_alias": "x"}
    assert auth == ["Bearer sk-master", "Bearer sk-teacher"]


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_bad_key_is_none(status):
    assert admin_with(lambda req: httpx.Response(status, text="no")).own_key_info("sk-x") is None


def test_gateway_failure_is_an_error_not_a_bad_key():
    with pytest.raises(LiteLLMError) as exc:
        admin_with(lambda req: httpx.Response(500, text="awaria")).own_key_info("sk-x")
    assert exc.value.status == 500

    def refuse(req):
        raise httpx.ConnectError("connection refused")

    with pytest.raises(LiteLLMError) as exc:
        admin_with(refuse).own_key_info("sk-x")
    assert exc.value.status == 503


def test_team_info_missing_is_none_and_list_teams_formats():
    api = admin_with(lambda req: httpx.Response(404, text="missing"))
    assert api.team_info("X") is None
    assert admin_with(lambda req: httpx.Response(200, json=[{"team_id": "a"}])).list_teams() == [{"team_id": "a"}]
    assert admin_with(lambda req: httpx.Response(200, json={"teams": [{"team_id": "b"}]})).list_teams() == [{"team_id": "b"}]
