import datetime as dt

import pytest

from llmops.policy import PolicyError, clean_label, team_id


def test_roles_loaded(policy):
    st, te = policy.role("student"), policy.role("teacher")
    assert st.rpm < te.rpm and st.tpm < te.tpm and st.max_parallel < te.max_parallel
    assert policy.role("ui").models == ("chat",)
    assert st.models == ("api",)


def test_duration_runs_to_semester_end_plus_grace(policy):
    # 2026Z ends on 2027-02-28, a student has 14 days of grace → the key works until 2027-03-14 inclusive
    assert policy.expiry("student", "2026Z") == dt.date(2027, 3, 14)
    assert policy.duration("student", "2026Z", dt.date(2027, 3, 14)) == "1d"
    assert policy.duration("student", "2026Z", dt.date(2026, 10, 1)) == "165d"


def test_duration_after_semester_fails(policy):
    with pytest.raises(PolicyError):
        policy.duration("student", "2026Z", dt.date(2027, 3, 15))


def test_unknown_semester_and_role(policy):
    with pytest.raises(PolicyError):
        policy.semester("1999Z")
    with pytest.raises(PolicyError):
        policy.role("root")


def test_team_id_and_labels():
    assert team_id("DNN", "2026Z") == "DNN-2026Z"
    with pytest.raises(PolicyError):
        team_id("DNN; DROP", "2026Z")
    assert clean_label(" Jan Kowalski ") == "Jan_Kowalski"
    assert clean_label("301234") == "301234"
    with pytest.raises(PolicyError):
        clean_label(" / ")


def test_issuable_roles_and_portal_only_role(policy):
    assert policy.teacher_issuable_roles == ("student", "group")
    portal = policy.role("teacher_portal")
    assert portal.models == ("portal-only",) and not portal.issuable_by_teacher


def test_portal_only_group_is_not_a_model_group():
    # the portal key must not reach any model: the portal-only group does not exist in the gateway
    import re

    from conftest import ROOT
    cfg = (ROOT / "config/litellm/config.yaml").read_text()
    assert "portal-only" not in cfg
    assert re.search(r"access_groups:\s*\[\s*api", cfg)


@pytest.mark.parametrize("missing", ["teacher_portal", "ui", "student"])
def test_policy_requires_core_roles(tmp_path, missing):
    from conftest import ROOT

    from llmops.policy import load_policy
    text = (ROOT / "config/policy.toml").read_text()
    start = text.index(f"[roles.{missing}]")
    end = text.find("\n[", start + 1)
    (tmp_path / "p.toml").write_text(text[:start] + text[end:])
    with pytest.raises(PolicyError, match=missing):
        load_policy(tmp_path / "p.toml")


def test_semester_with_bad_dates_is_rejected(tmp_path):
    from conftest import ROOT

    from llmops.policy import load_policy
    text = (ROOT / "config/policy.toml").read_text().replace("end = 2027-02-28", "end = 2026-09-01")
    (tmp_path / "p.toml").write_text(text)
    with pytest.raises(PolicyError, match="2026Z"):
        load_policy(tmp_path / "p.toml")
