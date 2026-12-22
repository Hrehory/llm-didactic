"""Business logic: courses (LiteLLM teams), keys and their limits according to the policy.

Permission model:
  * course = LiteLLM team with id "<CODE>-<SEMESTER>", e.g. "DNN-2026Z";
    the team metadata holds the semester and the list of teacher e-mails,
  * a teacher has two keys: one for scripts (role teacher, higher limits) and one for the portal
    (role teacher_portal, no model access). Only the latter logs in to the portal, so a key
    leaked from a script gives no control over the course's keys,
  * in the portal a teacher issues keys of roles flagged issuable_by_teacher, only for their own courses,
  * key limits and lifetimes come ONLY from the policy – teachers cannot set them.
"""

from __future__ import annotations

import contextlib
import datetime as dt
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Protocol

from . import aliases
from .litellm_api import LiteLLMError
from .policy import Policy, PolicyError, clean_label
from .policy import team_id as make_team_id


class KeyStore(Protocol):
    """Store of keys and teams. In production: LiteLLMAdmin; in tests: an in-memory fake."""

    def generate_key(self, payload: dict) -> dict: ...
    def own_key_info(self, key: str) -> dict | None: ...
    def iter_keys(self, team_id: str | None = None, key_alias: str | None = None) -> Iterator[dict]: ...
    def delete_keys_by_alias(self, aliases: list[str]) -> Any: ...
    def new_team(self, payload: dict) -> dict: ...
    def team_info(self, team_id: str) -> dict | None: ...
    def update_team(self, payload: dict) -> Any: ...
    def list_teams(self) -> list[dict]: ...


@dataclass(frozen=True)
class IssuedKey:
    alias: str
    key: str
    role: str
    expires: str | None


@dataclass(frozen=True)
class TeacherKeys:
    api: IssuedKey      # scripts, notebooks
    portal: IssuedKey   # portal login only


def _teachers(meta: dict | None) -> set[str]:
    """Teachers from the team metadata; text typed by hand in the LiteLLM admin UI must not
    turn the check into a substring match (t@x would match at@x)."""
    raw = (meta or {}).get("teachers") or []
    if isinstance(raw, str):
        raw = raw.replace(";", ",").split(",")
    return {str(t).strip().lower() for t in raw if str(t).strip()}


def _expired(info: dict) -> bool:
    expires = info.get("expires")
    if not expires:
        return False
    exp = dt.datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=dt.UTC)
    return exp < dt.datetime.now(dt.UTC)


class KeyService:
    def __init__(self, store: KeyStore, policy: Policy, today: Callable[[], dt.date] = dt.date.today):
        self.store = store
        self.policy = policy
        self.today = today

    # --- courses ------------------------------------------------------------
    def create_course(self, code: str, semester: str, name: str, teachers: list[str]) -> dict:
        self.policy.semester(semester)
        tid = make_team_id(code, semester)
        if self.store.team_info(tid):
            raise PolicyError(f"course {tid} already exists (use 'course add-teacher')")
        return self.store.new_team({
            "team_id": tid,
            "team_alias": f"{tid} {name}".strip(),
            "rpm_limit": self.policy.course_rpm,
            "tpm_limit": self.policy.course_tpm,
            "metadata": {"semester": semester, "course_name": name,
                         "teachers": sorted({t.strip().lower() for t in teachers if t.strip()})},
        })

    def course(self, tid: str) -> dict:
        info = self.store.team_info(tid)
        if not info:
            raise PolicyError(f"no such course: {tid}")
        return info

    def list_courses(self) -> list[dict]:
        return [{"id": t.get("team_id"), "semester": (t.get("metadata") or {}).get("semester"),
                 "name": (t.get("metadata") or {}).get("course_name", ""),
                 "teachers": sorted(_teachers(t.get("metadata")))}
                for t in self.store.list_teams()]

    def courses_of(self, email: str) -> list[dict]:
        email = email.strip().lower()
        return [c for c in self.list_courses() if email in c["teachers"]]

    def add_teacher(self, tid: str, email: str) -> None:
        self._set_teachers(tid, lambda current: current | {email.strip().lower()})

    def remove_teacher(self, tid: str, email: str) -> None:
        email = email.strip().lower()
        if email not in _teachers(self.course(tid).get("metadata")):
            raise PolicyError(f"{email} is not a teacher of {tid}")
        self._set_teachers(tid, lambda current: current - {email})

    def require_teacher_of(self, email: str, tid: str) -> dict:
        info = self.course(tid)
        if email not in _teachers(info.get("metadata")):
            raise PermissionError(f"you are not a teacher of course {tid}")
        return info

    def _set_teachers(self, tid: str, change: Callable[[set[str]], set[str]]) -> None:
        meta = dict(self.course(tid).get("metadata") or {})
        meta["teachers"] = sorted(change(_teachers(meta)))
        self.store.update_team({"team_id": tid, "metadata": meta})

    # --- keys within a course -------------------------------------------------
    def issue_keys(self, tid: str, role: str, labels: list[str], created_by: str) -> list[IssuedKey]:
        if role not in self.policy.teacher_issuable_roles:
            raise PolicyError(f"only these keys can be issued within a course: "
                              f"{', '.join(self.policy.teacher_issuable_roles)}")
        if not labels:
            raise PolicyError("no key labels given")
        if len(labels) > self.policy.max_keys_per_request:
            raise PolicyError(f"too many keys at once ({len(labels)} > {self.policy.max_keys_per_request})")
        semester = (self.course(tid).get("metadata") or {}).get("semester")
        if not semester:
            raise PolicyError(f"course {tid} has no semester assigned")

        cleaned = [clean_label(label) for label in labels]
        if len(set(cleaned)) != len(cleaned):
            raise PolicyError("key labels must be unique")
        existing = {k.get("key_alias") for k in self.store.iter_keys(team_id=tid)}
        if len(existing) + len(cleaned) > self.policy.max_keys_per_course:
            raise PolicyError(f"course key limit exceeded ({self.policy.max_keys_per_course})")
        payloads = [self._payload(role, aliases.course_key(tid, role, label), semester,
                                  {"course": tid, "label": label, "created_by": created_by}, team=tid)
                    for label in cleaned]
        dup = sorted({p["key_alias"] for p in payloads} & existing)
        if dup:
            raise PolicyError(f"keys already exist: {', '.join(dup[:5])}{'…' if len(dup) > 5 else ''}")
        return self._create_all(payloads)

    def list_keys(self, tid: str) -> list[dict]:
        return [
            {
                "alias": k.get("key_alias"),
                "role": (k.get("metadata") or {}).get("role"),
                "credits_used_this_week": round(float(k.get("spend") or 0), 3),
                "weekly_credits": k.get("max_budget"),
                "expires": k.get("expires"),
                "blocked": bool(k.get("blocked")),
            }
            for k in self.store.iter_keys(team_id=tid)
        ]

    def revoke(self, tid: str, key_aliases: list[str] | None = None) -> list[str]:
        """Revokes the given keys of a course (or all of them when key_aliases=None)."""
        own = {k.get("key_alias") for k in self.store.iter_keys(team_id=tid)}
        targets = sorted(own) if key_aliases is None else key_aliases
        foreign = [a for a in targets if a not in own]
        if foreign:
            raise PolicyError(f"keys do not belong to course {tid}: {', '.join(foreign[:5])}")
        if targets:
            self.store.delete_keys_by_alias(list(targets))
        return list(targets)

    # --- teacher keys and the chat service key ---------------------------------
    def issue_teacher_keys(self, email: str, semester: str) -> TeacherKeys:
        email = email.strip().lower()
        api_alias, portal_alias = aliases.teacher_api(email, semester), aliases.teacher_portal(email, semester)
        if self._exists(api_alias) or self._exists(portal_alias):
            raise PolicyError(f"teacher {email} already has keys for {semester} – revoke them "
                              f"(llmctl teacher revoke) before issuing new ones")
        api, portal = self._create_all([
            self._payload("teacher", api_alias, semester, {"email": email}),
            self._payload("teacher_portal", portal_alias, semester, {"email": email}),
        ])
        return TeacherKeys(api=api, portal=portal)

    def revoke_teacher_keys(self, email: str, semester: str) -> list[str]:
        """Revokes both teacher keys (e.g. after a leak); issue new ones afterwards with 'teacher key'."""
        email = email.strip().lower()
        found = [a for a in (aliases.teacher_api(email, semester), aliases.teacher_portal(email, semester))
                 if self._exists(a)]
        if found:
            self.store.delete_keys_by_alias(found)
        return found

    def ensure_ui_key(self) -> IssuedKey | None:
        """Open WebUI service key (no expiry). Returns None if it already exists."""
        if self._exists(aliases.UI):
            return None
        [key] = self._create_all([self._payload("ui", aliases.UI, None, {})])
        return key

    def authenticate_teacher(self, key: str) -> str:
        """Returns the teacher's e-mail for an active portal key (role teacher_portal)."""
        if not key.startswith("sk-"):   # LiteLLM treats other values as a key hash – a hash from the logs must not log in
            raise PermissionError("this is not an API key (it should start with sk-)")
        info = self.store.own_key_info(key)   # gateway failure → LiteLLMError (portal: 502), not "bad key"
        meta = (info or {}).get("metadata") or {}
        if meta.get("role") == "teacher":
            raise PermissionError("this is the scripts key – log in to the portal with your portal key")
        if not info or meta.get("role") != "teacher_portal" or not meta.get("email") or info.get("blocked"):
            raise PermissionError("this is not an active teacher portal key")
        if _expired(info):
            raise PermissionError("the teacher key has expired")
        return meta["email"]

    # --- shared ------------------------------------------------------------------
    def _payload(self, role_name: str, alias: str, semester: str | None, metadata: dict,
                 team: str | None = None) -> dict:
        """LiteLLM key parameters – taken only from the role policy. semester=None: a key without expiry."""
        role = self.policy.role(role_name)
        payload = {
            "key_alias": alias,
            "models": list(role.models),
            "rpm_limit": role.rpm,
            "tpm_limit": role.tpm,
            "max_parallel_requests": role.max_parallel,
            "metadata": {"role": role_name, **({"semester": semester} if semester else {}), **metadata},
        }
        if semester:
            payload["duration"] = self.policy.duration(role_name, semester, self.today())
        if role.weekly_credits is not None:
            payload["max_budget"] = role.weekly_credits
            payload["budget_duration"] = "7d"
        if team:
            payload["team_id"] = team
        return payload

    def _create_all(self, payloads: list[dict]) -> list[IssuedKey]:
        """All or nothing: on error, deletes the keys already created – nobody would receive them anyway."""
        issued: list[IssuedKey] = []
        try:
            for p in payloads:
                res = self.store.generate_key(p)
                issued.append(IssuedKey(p["key_alias"], res["key"], p["metadata"]["role"], res.get("expires")))
        except Exception:
            if issued:
                with contextlib.suppress(LiteLLMError):
                    self.store.delete_keys_by_alias([k.alias for k in issued])
            raise
        return issued

    def _exists(self, alias: str) -> bool:
        return next(iter(self.store.iter_keys(key_alias=alias)), None) is not None
