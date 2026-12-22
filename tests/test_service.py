import pytest

from llmops.policy import PolicyError


def make_course(service):
    return service.create_course("DNN", "2026Z", "Deep Neural Networks", ["Teacher@university.example"])


def test_create_course_sets_caps_and_teachers(service, admin, policy):
    team = make_course(service)
    assert team["team_id"] == "DNN-2026Z"
    assert team["rpm_limit"] == policy.course_rpm and team["tpm_limit"] == policy.course_tpm
    assert team["metadata"]["teachers"] == ["teacher@university.example"]
    with pytest.raises(PolicyError):
        make_course(service)


def test_student_keys_get_policy_limits(service, admin, policy):
    make_course(service)
    issued = service.issue_keys("DNN-2026Z", "student", ["301234", "301235"], created_by="x@university.example")
    assert [k.alias for k in issued] == ["DNN-2026Z/student/301234", "DNN-2026Z/student/301235"]
    stored = admin.keys[issued[0].key]
    role = policy.role("student")
    assert stored["rpm_limit"] == role.rpm
    assert stored["tpm_limit"] == role.tpm
    assert stored["max_parallel_requests"] == role.max_parallel
    assert stored["max_budget"] == role.weekly_credits and stored["budget_duration"] == "7d"
    assert stored["models"] == ["api"]
    assert stored["team_id"] == "DNN-2026Z"
    assert stored["duration"] == "165d"
    assert stored["metadata"]["created_by"] == "x@university.example"


def test_duplicate_and_limits(service, policy):
    make_course(service)
    service.issue_keys("DNN-2026Z", "student", ["a"], "t")
    with pytest.raises(PolicyError, match="already exist"):
        service.issue_keys("DNN-2026Z", "student", ["a"], "t")
    with pytest.raises(PolicyError, match="unique"):
        service.issue_keys("DNN-2026Z", "student", ["b", "b"], "t")
    with pytest.raises(PolicyError, match="too many"):
        service.issue_keys("DNN-2026Z", "student", [f"x{i}" for i in range(policy.max_keys_per_request + 1)], "t")
    with pytest.raises(PolicyError):
        service.issue_keys("DNN-2026Z", "teacher", ["t1"], "t")


def test_group_keys_have_higher_limits(service, admin, policy):
    make_course(service)
    [k] = service.issue_keys("DNN-2026Z", "group", ["L1-zespol3"], "t")
    assert admin.keys[k.key]["rpm_limit"] == policy.role("group").rpm


def test_teacher_auth_and_course_membership(service):
    make_course(service)
    service.create_course("NLP", "2026Z", "", ["inny@university.example"])
    k = service.issue_teacher_keys("teacher@university.example", "2026Z").portal
    email = service.authenticate_teacher(k.key)
    assert email == "teacher@university.example"
    assert [c["id"] for c in service.courses_of(email)] == ["DNN-2026Z"]
    service.require_teacher_of(email, "DNN-2026Z")
    with pytest.raises(PermissionError):
        service.require_teacher_of(email, "NLP-2026Z")
    with pytest.raises(PolicyError):
        service.issue_teacher_keys("teacher@university.example", "2026Z")


def test_student_key_is_not_teacher(service):
    make_course(service)
    [k] = service.issue_keys("DNN-2026Z", "student", ["a"], "t")
    with pytest.raises(PermissionError):
        service.authenticate_teacher(k.key)
    with pytest.raises(PermissionError):
        service.authenticate_teacher("sk-nonexistent")


def test_revoke_only_own_course(service, admin):
    make_course(service)
    service.create_course("NLP", "2026Z", "", [])
    service.issue_keys("DNN-2026Z", "student", ["a", "b"], "t")
    service.issue_keys("NLP-2026Z", "student", ["c"], "t")
    with pytest.raises(PolicyError):
        service.revoke("DNN-2026Z", ["NLP-2026Z/student/c"])
    assert service.revoke("DNN-2026Z", ["DNN-2026Z/student/a"]) == ["DNN-2026Z/student/a"]
    assert service.revoke("DNN-2026Z") == ["DNN-2026Z/student/b"]
    assert [k["key_alias"] for k in admin.keys.values()] == ["NLP-2026Z/student/c"]


def test_ui_key_idempotent(service, admin):
    k = service.ensure_ui_key()
    stored = admin.keys[k.key]
    assert stored["models"] == ["chat"] and stored["key_alias"] == "system/open-webui"
    assert "duration" not in stored and "max_budget" not in stored and "semester" not in stored["metadata"]
    assert service.ensure_ui_key() is None


def test_issue_keys_is_all_or_nothing(service, admin):
    make_course(service)
    real = admin.generate_key
    calls = {"n": 0}

    def flaky(payload):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("LiteLLM died halfway")
        return real(payload)

    admin.generate_key = flaky
    with pytest.raises(RuntimeError):
        service.issue_keys("DNN-2026Z", "student", ["a", "b", "c", "d"], "teacher@university.example")
    assert list(admin.iter_keys(team_id="DNN-2026Z")) == []      # rolled back – a retry will work
    admin.generate_key = real
    assert len(service.issue_keys("DNN-2026Z", "student", ["a", "b", "c", "d"], "teacher@university.example")) == 4


def test_token_that_is_not_a_key_is_rejected(service):
    make_course(service)
    key = service.issue_teacher_keys("teacher@university.example", "2026Z").portal.key
    assert service.authenticate_teacher(key) == "teacher@university.example"
    with pytest.raises(PermissionError):
        service.authenticate_teacher("a" * 64)                   # e.g. a key hash from the logs


def test_teachers_written_as_text_are_not_substring_matched(service, admin):
    make_course(service)
    admin.teams["DNN-2026Z"]["metadata"]["teachers"] = "at@university.example, b@university.example"   # manual edit in the admin UI
    with pytest.raises(PermissionError):
        service.require_teacher_of("t@university.example", "DNN-2026Z")
    service.require_teacher_of("b@university.example", "DNN-2026Z")


def test_revoke_teacher_keys_and_remove_teacher(service, admin):
    make_course(service)
    keys = service.issue_teacher_keys("teacher@university.example", "2026Z")
    assert service.revoke_teacher_keys("teacher@university.example", "2026Z") == [keys.api.alias, keys.portal.alias]
    assert admin.keys == {}
    with pytest.raises(PermissionError):
        service.authenticate_teacher(keys.portal.key)
    assert service.revoke_teacher_keys("teacher@university.example", "2026Z") == []
    service.issue_teacher_keys("teacher@university.example", "2026Z")   # new keys after revocation
    service.remove_teacher("DNN-2026Z", "teacher@university.example")
    with pytest.raises(PermissionError):
        service.require_teacher_of("teacher@university.example", "DNN-2026Z")


# --- two teacher keys ------------------------------------------------------------------------

def test_teacher_gets_script_key_and_portal_key(service, admin, policy):
    keys = service.issue_teacher_keys(" Teacher@University.Example ", "2026Z")
    api, portal = admin.keys[keys.api.key], admin.keys[keys.portal.key]
    assert api["key_alias"] == "teacher/teacher@university.example/2026Z"
    assert portal["key_alias"] == "teacher-portal/teacher@university.example/2026Z"
    assert api["models"] == ["api"] and api["max_budget"] == policy.role("teacher").weekly_credits
    assert portal["models"] == ["portal-only"] and "max_budget" not in portal
    assert api["metadata"]["email"] == portal["metadata"]["email"] == "teacher@university.example"
    assert keys.api.key != keys.portal.key


def test_script_key_cannot_log_into_portal(service):
    keys = service.issue_teacher_keys("teacher@university.example", "2026Z")
    with pytest.raises(PermissionError, match="scripts key"):
        service.authenticate_teacher(keys.api.key)
    assert service.authenticate_teacher(keys.portal.key) == "teacher@university.example"


def test_existing_portal_key_blocks_reissue_even_without_api_key(service, admin):
    keys = service.issue_teacher_keys("teacher@university.example", "2026Z")
    admin.delete_keys_by_alias([keys.api.alias])            # e.g. deleted by hand in the admin UI
    with pytest.raises(PolicyError, match="already has keys"):
        service.issue_teacher_keys("teacher@university.example", "2026Z")


def test_teacher_keys_are_all_or_nothing(service, admin):
    real = admin.generate_key

    def fail_on_portal(payload):
        if payload["metadata"]["role"] == "teacher_portal":
            raise RuntimeError("awaria")
        return real(payload)

    admin.generate_key = fail_on_portal
    with pytest.raises(RuntimeError):
        service.issue_teacher_keys("teacher@university.example", "2026Z")
    assert admin.keys == {}


@pytest.mark.parametrize("change, message", [
    ({"blocked": True}, "active teacher"),
    ({"expires": "2020-01-01T00:00:00Z"}, "expired"),
    ({"metadata": {"role": "teacher_portal"}}, "active teacher"),    # no e-mail
])
def test_portal_key_rejected_when_blocked_expired_or_incomplete(service, admin, change, message):
    keys = service.issue_teacher_keys("teacher@university.example", "2026Z")
    admin.keys[keys.portal.key].update(change)
    with pytest.raises(PermissionError, match=message):
        service.authenticate_teacher(keys.portal.key)


def test_gateway_outage_is_not_reported_as_bad_key(service, admin):
    from llmops.litellm_api import LiteLLMError

    def down(key):
        raise LiteLLMError(503, "gateway unavailable")

    admin.own_key_info = down
    with pytest.raises(LiteLLMError):
        service.authenticate_teacher("sk-cokolwiek")


def test_issuable_roles_come_from_policy(admin, policy):
    import dataclasses
    import datetime as dt

    from llmops.service import KeyService
    roles = {**policy.roles, "auditor": dataclasses.replace(policy.role("student"), name="auditor",
                                                            issuable_by_teacher=True)}
    svc = KeyService(admin, dataclasses.replace(policy, roles=roles), today=lambda: dt.date(2026, 10, 1))
    make_course(svc)
    [k] = svc.issue_keys("DNN-2026Z", "auditor", ["w1"], "t")       # a new role without code changes
    assert k.alias == "DNN-2026Z/auditor/w1" and admin.keys[k.key]["metadata"]["role"] == "auditor"
    for role in ("teacher", "teacher_portal", "ui"):
        with pytest.raises(PolicyError):
            svc.issue_keys("DNN-2026Z", role, ["x"], "t")


def test_list_courses_and_teacher_changes(service):
    make_course(service)
    service.add_teacher("DNN-2026Z", " Druga@University.Example ")
    [c] = service.list_courses()
    assert c == {"id": "DNN-2026Z", "semester": "2026Z", "name": "Deep Neural Networks",
                 "teachers": ["druga@university.example", "teacher@university.example"]}
    with pytest.raises(PolicyError, match="is not a teacher"):
        service.remove_teacher("DNN-2026Z", "obcy@university.example")
    with pytest.raises(PolicyError, match="no such course"):
        service.add_teacher("XXX-2026Z", "a@university.example")


def test_issue_keys_respects_course_key_limit(service, admin, policy):
    import dataclasses
    make_course(service)
    service.policy = dataclasses.replace(policy, max_keys_per_course=3)
    service.issue_keys("DNN-2026Z", "student", ["a", "b"], "t")
    with pytest.raises(PolicyError, match="course key limit"):
        service.issue_keys("DNN-2026Z", "student", ["c", "d"], "t")


def test_issue_keys_after_semester_end_fails(admin, policy):
    import datetime as dt

    from llmops.service import KeyService
    svc = KeyService(admin, policy, today=lambda: dt.date(2027, 6, 1))
    make_course(svc)
    with pytest.raises(PolicyError, match="has already ended"):
        svc.issue_keys("DNN-2026Z", "student", ["a"], "t")
    assert admin.keys == {}
