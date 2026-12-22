import pytest
from fastapi.testclient import TestClient

from llmops.portal import create_app
from llmops.requests_db import RequestsDB
from llmops.settings import Settings


@pytest.fixture
def client(service, tmp_path):
    settings = Settings("http://x", "m", "unused", str(tmp_path / "none.toml"), str(tmp_path / "r.db"), None)
    service.create_course("DNN", "2026Z", "DNN", ["t@university.example"])
    service.create_course("NLP", "2026Z", "NLP", ["other@university.example"])
    app = create_app(settings, service, RequestsDB(tmp_path / "r.db"))
    return TestClient(app)


def auth(key):
    return {"Authorization": f"Bearer {key}"}


def test_requires_teacher_key(client, service):
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers=auth("sk-bad")).status_code == 403
    [student] = service.issue_keys("DNN-2026Z", "student", ["s1"], "admin")
    assert client.get("/me", headers=auth(student.key)).status_code == 403


def test_teacher_flow(client, service, admin):
    t = service.issue_teacher_keys("t@university.example", "2026Z").portal.key
    me = client.get("/me", headers=auth(t)).json()
    assert [c["id"] for c in me["courses"]] == ["DNN-2026Z"]

    r = client.post("/courses/DNN-2026Z/keys", headers=auth(t), json={"role": "group", "labels": ["L1-z1", "L1-z2"]})
    assert r.status_code == 200, r.text
    assert len(r.json()) == 2 and all(k["key"].startswith("sk-") for k in r.json())
    # a teacher cannot raise limits – the field is ignored / not in the schema
    for role in ("teacher", "teacher_portal", "ui", "root"):
        r = client.post("/courses/DNN-2026Z/keys", headers=auth(t), json={"role": role, "labels": ["x"]})
        assert r.status_code == 400, (role, r.text)
    r = client.post("/courses/NLP-2026Z/keys", headers=auth(t), json={"labels": ["x"]})
    assert r.status_code == 403

    rows = client.get("/courses/DNN-2026Z/keys", headers=auth(t)).json()
    assert {k["alias"] for k in rows} == {"DNN-2026Z/group/L1-z1", "DNN-2026Z/group/L1-z2"}
    r = client.post("/courses/DNN-2026Z/keys/revoke", headers=auth(t), json={"aliases": ["DNN-2026Z/group/L1-z1"]})
    assert r.json() == {"revoked": ["DNN-2026Z/group/L1-z1"]}


def test_model_requests(client, service):
    t = service.issue_teacher_keys("t@university.example", "2026Z").portal.key
    body = {"course": "DNN-2026Z", "model": "meta-llama/Llama-3.3-70B-Instruct", "date_from": "2026-11-02",
            "date_to": "2026-11-30", "justification": "Model comparison in lab 5, 30 people"}
    r = client.post("/model-requests", headers=auth(t), json=body)
    assert r.status_code == 201
    assert client.get("/model-requests", headers=auth(t)).json()[0]["status"] == "new"
    bad = {**body, "date_to": "2026-10-01"}
    assert client.post("/model-requests", headers=auth(t), json=bad).status_code == 400
    assert client.post("/model-requests", headers=auth(t), json={**body, "course": "NLP-2026Z"}).status_code == 403


def test_models_endpoint_without_backends_file(client):
    assert client.get("/models").json() == []


def test_me_lists_courses_and_issuable_roles(client, service):
    t = service.issue_teacher_keys("t@university.example", "2026Z").portal.key
    me = client.get("/me", headers=auth(t)).json()
    assert me == {"email": "t@university.example", "issuable_roles": ["student", "group"],
                  "courses": [{"id": "DNN-2026Z", "name": "DNN", "semester": "2026Z"}]}


def test_script_key_cannot_log_into_portal(client, service):
    keys = service.issue_teacher_keys("t@university.example", "2026Z")
    r = client.get("/me", headers=auth(keys.api.key))
    assert r.status_code == 403 and "scripts key" in r.json()["detail"]


def test_gateway_outage_maps_to_502(client, service, admin):
    from llmops.litellm_api import LiteLLMError
    t = service.issue_teacher_keys("t@university.example", "2026Z").portal.key

    def down(*_a, **_kw):
        raise LiteLLMError(503, "gateway unavailable")

    admin.own_key_info = down
    r = client.get("/me", headers=auth(t))
    assert r.status_code == 502 and "LiteLLM" in r.json()["detail"]
    del admin.own_key_info                                  # login works, the key operation fails
    admin.iter_keys = down
    r = client.get("/courses/DNN-2026Z/keys", headers=auth(t))
    assert r.status_code == 502


def test_policy_errors_map_to_400(client, service):
    t = service.issue_teacher_keys("t@university.example", "2026Z").portal.key
    r = client.post("/courses/DNN-2026Z/keys", headers=auth(t), json={"labels": ["a", "a"]})
    assert r.status_code == 400 and "unique" in r.json()["detail"]
    r = client.post("/courses/DNN-2026Z/keys/revoke", headers=auth(t), json={"aliases": ["NLP-2026Z/student/x"]})
    assert r.status_code == 400


def test_unknown_course_is_400_not_500(client, service):
    t = service.issue_teacher_keys("t@university.example", "2026Z").portal.key
    assert client.get("/courses/NOPE-2026Z/keys", headers=auth(t)).status_code == 400


def test_models_endpoint_is_cached(service, tmp_path, monkeypatch):
    import llmops.portal as portal
    (tmp_path / "b.toml").write_text('[[backend]]\nname = "x"\nurl = "http://x:8000"\n')
    calls = []
    monkeypatch.setattr(portal, "probe_all", lambda b, k: calls.append(1) or [{"name": "x", "up": True}])
    settings = Settings("http://x", "m", "unused", str(tmp_path / "b.toml"), str(tmp_path / "r.db"), None)
    app = TestClient(create_app(settings, service, RequestsDB(tmp_path / "r.db")))
    assert app.get("/models").json() == [{"name": "x", "up": True}]
    app.get("/models")
    assert len(calls) == 1                                   # the second refresh is served from the cache
