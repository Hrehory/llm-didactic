"""llmctl: every command against a fake key store (no LiteLLM)."""
import csv
import stat

import pytest

from llmops import cli
from llmops.requests_db import RequestsDB
from llmops.settings import Settings


@pytest.fixture
def ctx(service, tmp_path):
    settings = Settings("http://x", "m", "unused", str(tmp_path / "none.toml"), str(tmp_path / "r.db"), None)
    return cli.Ctx(settings, service_factory=lambda s: service, db_factory=lambda s: RequestsDB(s.requests_db))


def run(ctx, *argv):
    return cli.main(list(argv), ctx=ctx)


def test_every_command_has_a_handler():
    parser = cli.build_parser()
    seen = []

    def walk(p, path):
        for action in p._actions:
            if hasattr(action, "choices") and isinstance(action.choices, dict):
                for name, sp in action.choices.items():
                    walk(sp, (*path, name))
        if not any(hasattr(a, "choices") and isinstance(a.choices, dict) for a in p._actions):
            seen.append(path)
            assert callable(p.get_default("handler")), path

    walk(parser, ())
    assert ("teacher", "key") in seen and ("requests", "set") in seen and len(seen) == 13


def test_bootstrap_is_idempotent(ctx, capsys):
    assert run(ctx, "bootstrap") == 0
    assert "OPENWEBUI_LITELLM_KEY=sk-" in capsys.readouterr().out
    assert run(ctx, "bootstrap") == 0
    assert "already exists" in capsys.readouterr().out


def test_course_lifecycle(ctx, capsys):
    assert run(ctx, "course", "create", "DNN", "--semester", "2026Z", "--name", "DNN", "--teacher", "a@university.example") == 0
    assert run(ctx, "course", "add-teacher", "DNN-2026Z", "b@university.example") == 0
    assert run(ctx, "course", "remove-teacher", "DNN-2026Z", "a@university.example") == 0
    capsys.readouterr()
    assert run(ctx, "course", "list") == 0
    out = capsys.readouterr().out
    assert "DNN-2026Z" in out and "b@university.example" in out and "a@university.example" not in out


def test_teacher_key_text_and_env(ctx, capsys, admin):
    assert run(ctx, "teacher", "key", "t@university.example", "--semester", "2026Z") == 0
    out = capsys.readouterr().out
    assert "API (scripts" in out and "portal (login only)" in out
    assert run(ctx, "teacher", "revoke", "t@university.example", "--semester", "2026Z") == 0
    assert "Revoked" in capsys.readouterr().out
    assert run(ctx, "teacher", "key", "t@university.example", "--semester", "2026Z", "--format", "env") == 0
    env = dict(line.split("=", 1) for line in capsys.readouterr().out.split())
    assert admin.keys[env["TEACHER_PORTAL_KEY"]]["metadata"]["role"] == "teacher_portal"
    assert admin.keys[env["TEACHER_API_KEY"]]["metadata"]["role"] == "teacher"


def test_errors_are_reported_without_traceback(ctx, capsys):
    assert run(ctx, "teacher", "key", "t@university.example", "--semester", "1999Z") == 1
    assert "Error: unknown semester" in capsys.readouterr().err


def test_keys_issue_to_csv_file(ctx, capsys, tmp_path):
    run(ctx, "course", "create", "DNN", "--semester", "2026Z")
    out = tmp_path / "keys.csv"
    assert run(ctx, "keys", "issue", "DNN-2026Z", "--count", "3", "--prefix", "lab", "--out", str(out)) == 0
    rows = list(csv.DictReader(out.open()))
    assert [r["alias"] for r in rows] == [f"DNN-2026Z/student/lab0{i}" for i in (1, 2, 3)]
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_keys_issue_checks_output_before_issuing(ctx, capsys, admin, tmp_path):
    run(ctx, "course", "create", "DNN", "--semester", "2026Z")
    assert run(ctx, "keys", "issue", "DNN-2026Z", "--labels", "a", "--out", str(tmp_path / "missing" / "x.csv")) == 1
    assert admin.keys == {}                                   # no keys were lost "in mid-air"


def test_keys_issue_from_roster_list_and_revoke(ctx, capsys, tmp_path):
    run(ctx, "course", "create", "DNN", "--semester", "2026Z")
    roster = tmp_path / "usos.csv"
    roster.write_text("Imię;Nazwisko;Nr albumu\nAnna;Nowak;301234\nJan;K;301235\n", encoding="utf-8")
    assert run(ctx, "keys", "issue", "DNN-2026Z", "--role", "group", "--roster", str(roster), "--out", "-") == 0
    assert "DNN-2026Z/group/301234" in capsys.readouterr().out
    assert run(ctx, "keys", "issue", "DNN-2026Z", "--role", "teacher", "--labels", "x") == 1
    assert run(ctx, "keys", "list", "DNN-2026Z", "--json") == 0
    assert '"credits_used_this_week": 0.0' in capsys.readouterr().out
    assert run(ctx, "keys", "revoke", "DNN-2026Z", "--alias", "DNN-2026Z/group/301234") == 0
    assert run(ctx, "keys", "revoke", "DNN-2026Z", "--all") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "Revoked 1 keys."


def test_requests_list_and_set(ctx, capsys):
    import datetime as dt
    rid = ctx.db.add("t@university.example", "DNN-2026Z", "org/model", dt.date(2026, 11, 1), dt.date(2026, 11, 2), "justification")
    assert run(ctx, "requests", "set", str(rid), "approved", "--note", "ok") == 0
    capsys.readouterr()
    assert run(ctx, "requests", "list", "--status", "approved") == 0
    assert "org/model" in capsys.readouterr().out
    assert run(ctx, "requests", "set", "999", "done") == 1


def test_table_renders_none_as_empty():
    assert cli.table([{"a": None, "b": 1}], ["a", "b"]).splitlines()[-1].rstrip() == "   1"
    assert cli.table([], ["a"]) == "(none)"
