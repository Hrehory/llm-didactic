"""llmctl – the cluster administrator's tool.

Runs inside the portal container (which has the master key and the internal network):
    docker compose exec portal llmctl --help

Each command is a separate `cmd_*` function bound to a subparser (set_defaults(handler=...)).
A new command = a new function + a few lines in build_parser; run() does not change.
A handler gets a `Ctx` context from which it lazily takes the key service or the requests DB –
tests substitute fakes.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from .backends import load_backends, probe_all
from .litellm_api import LiteLLMAdmin, LiteLLMError
from .policy import PolicyError, load_policy
from .requests_db import STATUSES, RequestsDB
from .service import IssuedKey, KeyService
from .settings import Settings

# Polish column names (nr_albumu, indeks) are kept so that USOS exports work as-is.
ROSTER_COLUMNS = ("label", "student_id", "nr_albumu", "album", "index", "indeks", "login", "email")
KEY_FIELDS = ["alias", "key", "role", "expires"]


# --- helpers ----------------------------------------------------------------------
def read_roster(path: str) -> list[str]:
    """Labels from a CSV: the first known column (label/student_id/...) or the first column of the file."""
    if path == "-":
        text = sys.stdin.read()
    else:
        with open(path, encoding="utf-8-sig") as fh:
            text = fh.read()
    text = text.lstrip("﻿")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    if not rows:
        return []
    header = [h.strip().lower().replace(" ", "_") for h in rows[0]]   # "Student ID" → student_id
    col = next((header.index(c) for c in ROSTER_COLUMNS if c in header), None)
    body = rows[1:] if col is not None else rows
    col = col or 0
    return [r[col].strip() for r in body if len(r) > col and r[col].strip()]


def table(rows: list[dict], cols: list[str]) -> str:
    if not rows:
        return "(none)"
    cell = lambda r, c: "" if r.get(c) is None else str(r[c])
    widths = {c: max(len(c), *(len(cell(r, c)) for r in rows)) for c in cols}
    out = ["  ".join(c.ljust(widths[c]) for c in cols), "  ".join("-" * widths[c] for c in cols)]
    out += ["  ".join(cell(r, c).ljust(widths[c]) for c in cols) for r in rows]
    return "\n".join(out)


def write_keys(issued: list[IssuedKey], out: str | None) -> None:
    rows = [{"alias": k.alias, "key": k.key, "role": k.role, "expires": k.expires or ""} for k in issued]
    if not out:
        print(table(rows, ["alias", "key", "expires"]))
        return
    with contextlib.nullcontext(sys.stdout) if out == "-" else open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=KEY_FIELDS)
        w.writeheader()
        w.writerows(rows)
    if out != "-":
        Path(out).chmod(0o600)
        print(f"Saved {len(rows)} keys to {out} (mode 600). The keys are not stored in plain text anywhere else.")


def ensure_writable(out: str | None) -> None:
    """File first, keys second – otherwise issued keys would be lost on a write error."""
    if out and out != "-":
        try:
            open(out, "a").close()
        except OSError as exc:
            raise ValueError(f"cannot write {out}: {exc.strerror}; use --out - > file.csv") from None


def roster_labels(args: argparse.Namespace) -> list[str]:
    if args.roster:
        return read_roster(args.roster)
    if args.count:
        width = max(2, len(str(args.count)))
        return [f"{args.prefix}{i:0{width}d}" for i in range(1, args.count + 1)]
    return args.labels


# --- context (command dependencies) ----------------------------------------------
@dataclass
class Ctx:
    settings: Settings
    service_factory: Callable[[Settings], KeyService] = field(
        default=lambda s: KeyService(LiteLLMAdmin(s.litellm_url, s.master_key), load_policy(s.policy_path)))
    db_factory: Callable[[Settings], RequestsDB] = field(default=lambda s: RequestsDB(s.requests_db))

    @cached_property
    def svc(self) -> KeyService:
        return self.service_factory(self.settings)

    @cached_property
    def db(self) -> RequestsDB:
        return self.db_factory(self.settings)


# --- commands ----------------------------------------------------------------------
def cmd_status(args, ctx: Ctx) -> int:
    rows = probe_all(load_backends(ctx.settings.backends_path), ctx.settings.vllm_api_key)
    for r in rows:
        r["aliases"] = ",".join(r["aliases"])
        r["up"] = "yes" if r["up"] else "no"
        if r.get("kv_cache") is not None:
            r["kv_cache"] = f"{100 * r['kv_cache']:.0f}%"
    print(table(rows, ["name", "up", "gpus", "aliases", "model", "running", "waiting", "kv_cache"]))
    return 0


def cmd_bootstrap(args, ctx: Ctx) -> int:
    k = ctx.svc.ensure_ui_key()
    if k is None:
        print("The Open WebUI key already exists – nothing changed.")
    else:
        print("Put in .env:  OPENWEBUI_LITELLM_KEY=" + k.key)
        print("and restart:  docker compose up -d open-webui")
    return 0


def cmd_course_create(args, ctx: Ctx) -> int:
    team = ctx.svc.create_course(args.code, args.semester, args.name, args.teacher)
    print(f"Created course {team.get('team_id')}.")
    if args.teacher:
        print("If the teachers have no keys yet: llmctl teacher key <email> --semester " + args.semester)
    return 0


def cmd_course_add_teacher(args, ctx: Ctx) -> int:
    ctx.svc.add_teacher(args.course, args.email)
    print(f"Added {args.email} to {args.course}.")
    return 0


def cmd_course_remove_teacher(args, ctx: Ctx) -> int:
    ctx.svc.remove_teacher(args.course, args.email)
    print(f"Removed {args.email} from {args.course}. Student keys of the course keep working.")
    return 0


def cmd_course_list(args, ctx: Ctx) -> int:
    rows = [{**c, "teachers": ", ".join(c["teachers"])} for c in ctx.svc.list_courses()]
    print(table(rows, ["id", "semester", "name", "teachers"]))
    return 0


def cmd_teacher_key(args, ctx: Ctx) -> int:
    keys = ctx.svc.issue_teacher_keys(args.email, args.semester)
    if args.format == "env":   # for scripts: eval / source
        print(f"TEACHER_API_KEY={keys.api.key}\nTEACHER_PORTAL_KEY={keys.portal.key}")
        return 0
    print(f"Teacher keys for {args.email}, {args.semester} (expire {keys.api.expires}):")
    print(f"  API (scripts, notebooks):  {keys.api.key}")
    print(f"  portal (login only):       {keys.portal.key}")
    print("Hand them over through a secure channel – they cannot be read again later.")
    return 0


def cmd_teacher_revoke(args, ctx: Ctx) -> int:
    done = ctx.svc.revoke_teacher_keys(args.email, args.semester)
    print(f"Revoked: {', '.join(done)}." if done else "This teacher has no keys for this semester.")
    return 0


def cmd_keys_issue(args, ctx: Ctx) -> int:
    ensure_writable(args.out)
    issued = ctx.svc.issue_keys(args.course, args.role, roster_labels(args), created_by="admin")
    write_keys(issued, args.out)
    return 0


def cmd_keys_list(args, ctx: Ctx) -> int:
    rows = ctx.svc.list_keys(args.course)
    print(json.dumps(rows, indent=2, ensure_ascii=False) if args.json else
          table(rows, ["alias", "role", "credits_used_this_week", "weekly_credits", "expires", "blocked"]))
    return 0


def cmd_keys_revoke(args, ctx: Ctx) -> int:
    revoked = ctx.svc.revoke(args.course, None if args.all else args.alias)
    print(f"Revoked {len(revoked)} keys.")
    return 0


def cmd_requests_list(args, ctx: Ctx) -> int:
    print(table(ctx.db.list(status=args.status),
                ["id", "status", "course", "teacher_email", "model", "date_from", "date_to", "justification"]))
    return 0


def cmd_requests_set(args, ctx: Ctx) -> int:
    ctx.db.set_status(args.id, args.status, args.note)
    print(f"Request #{args.id}: {args.status}")
    return 0


# --- parser -------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="llmctl", description="Administration of the teaching LLM cluster")
    sub = p.add_subparsers(dest="cmd", required=True)

    def group(name: str, help: str):
        return sub.add_parser(name, help=help).add_subparsers(dest="sub", required=True)

    def command(parent, name: str, handler, help: str | None = None):
        cp = parent.add_parser(name, help=help)
        cp.set_defaults(handler=handler)
        return cp

    command(sub, "status", cmd_status, "vLLM backend status: model, queue, KV-cache usage")
    command(sub, "bootstrap", cmd_bootstrap, "creates the Open WebUI service key (once)")

    c = group("course", "courses")
    cc = command(c, "create", cmd_course_create)
    cc.add_argument("code", help="course code, e.g. DNN")
    cc.add_argument("--semester", required=True)
    cc.add_argument("--name", default="")
    cc.add_argument("--teacher", action="append", default=[], help="teacher e-mail (repeatable)")
    for name, handler in (("add-teacher", cmd_course_add_teacher), ("remove-teacher", cmd_course_remove_teacher)):
        cp = command(c, name, handler)
        cp.add_argument("course")
        cp.add_argument("email")
    command(c, "list", cmd_course_list)

    t = group("teacher", "teacher keys (for scripts and for the portal)")
    tk = command(t, "key", cmd_teacher_key, "issues a key pair: API (scripts) and portal (login)")
    tk.add_argument("--format", choices=["text", "env"], default="text")
    tr = command(t, "revoke", cmd_teacher_revoke, "revokes both teacher keys (e.g. after a leak)")
    for tp in (tk, tr):
        tp.add_argument("email")
        tp.add_argument("--semester", required=True)

    k = group("keys", "keys within a course")
    ki = command(k, "issue", cmd_keys_issue)
    ki.add_argument("course")
    ki.add_argument("--role", default="student", help="a role with issuable_by_teacher in the policy")
    src = ki.add_mutually_exclusive_group(required=True)
    src.add_argument("--roster", help="CSV with a label / student_id / email column; '-' = stdin")
    src.add_argument("--labels", nargs="+")
    src.add_argument("--count", type=int, help="anonymous keys: <prefix>01..NN")
    ki.add_argument("--prefix", default="s")
    ki.add_argument("--out", help="CSV file for the issued keys; '-' = CSV to stdout")
    kl = command(k, "list", cmd_keys_list)
    kl.add_argument("course")
    kl.add_argument("--json", action="store_true")
    kr = command(k, "revoke", cmd_keys_revoke)
    kr.add_argument("course")
    g = kr.add_mutually_exclusive_group(required=True)
    g.add_argument("--alias", nargs="+")
    g.add_argument("--all", action="store_true")

    r = group("requests", "model requests from teachers")
    rl = command(r, "list", cmd_requests_list)
    rl.add_argument("--status", choices=STATUSES)
    rs = command(r, "set", cmd_requests_set)
    rs.add_argument("id", type=int)
    rs.add_argument("status", choices=STATUSES)
    rs.add_argument("--note", default="")
    return p


def run(args: argparse.Namespace, ctx: Ctx) -> int:
    return args.handler(args, ctx)


def main(argv: list[str] | None = None, ctx: Ctx | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args, ctx or Ctx(Settings.from_env()))
    except (PolicyError, ValueError, KeyError, PermissionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except LiteLLMError as exc:
        print(f"Gateway error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
