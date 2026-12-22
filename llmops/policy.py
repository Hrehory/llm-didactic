"""Loading and interpreting the access policy (config/policy.toml)."""

from __future__ import annotations

import datetime as dt
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

REQUIRED_ROLES = ("student", "group", "teacher", "teacher_portal", "ui")
_CODE_RE = re.compile(r"^[A-Za-z0-9_]{2,32}$")
_LABEL_RE = re.compile(r"[^A-Za-z0-9_.@-]+")


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class Role:
    name: str
    rpm: int
    tpm: int
    max_parallel: int
    models: tuple[str, ...]
    weekly_credits: float | None = None
    grace_days: int = 0
    issuable_by_teacher: bool = False


@dataclass(frozen=True)
class Semester:
    code: str
    start: dt.date
    end: dt.date


@dataclass(frozen=True)
class Policy:
    roles: dict[str, Role]
    semesters: dict[str, Semester]
    course_rpm: int
    course_tpm: int
    max_keys_per_request: int
    max_keys_per_course: int

    def role(self, name: str) -> Role:
        try:
            return self.roles[name]
        except KeyError:
            raise PolicyError(f"unknown role: {name!r} (available: {', '.join(self.roles)})") from None

    def semester(self, code: str) -> Semester:
        try:
            return self.semesters[code]
        except KeyError:
            raise PolicyError(f"unknown semester: {code!r} (available: {', '.join(self.semesters)})") from None

    @property
    def teacher_issuable_roles(self) -> tuple[str, ...]:
        """Roles whose keys teachers issue in the portal (issuable_by_teacher flag in the policy)."""
        return tuple(name for name, r in self.roles.items() if r.issuable_by_teacher)

    def expiry(self, role: str, semester: str) -> dt.date:
        """The day after which a key of this role stops working."""
        return self.semester(semester).end + dt.timedelta(days=self.role(role).grace_days)

    def duration(self, role: str, semester: str, today: dt.date) -> str:
        """Key lifetime in LiteLLM format (e.g. '123d'), counted to the end of the semester + grace."""
        days = (self.expiry(role, semester) - today).days + 1
        if days <= 0:
            raise PolicyError(f"semester {semester} has already ended – cannot issue a {role} key")
        return f"{days}d"


def load_policy(path: str | Path) -> Policy:
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)

    roles = {}
    for name, r in raw.get("roles", {}).items():
        roles[name] = Role(
            name=name,
            rpm=int(r["rpm"]),
            tpm=int(r["tpm"]),
            max_parallel=int(r["max_parallel"]),
            models=tuple(r.get("models", ["api"])),
            weekly_credits=float(r["weekly_credits"]) if "weekly_credits" in r else None,
            grace_days=int(r.get("grace_days", 0)),
            issuable_by_teacher=bool(r.get("issuable_by_teacher", False)),
        )
    for required in REQUIRED_ROLES:
        if required not in roles:
            raise PolicyError(f"policy is missing role [roles.{required}]")

    semesters = {}
    for code, s in raw.get("semesters", {}).items():
        start, end = s["start"], s["end"]
        if not isinstance(start, dt.date) or not isinstance(end, dt.date) or end <= start:
            raise PolicyError(f"semester {code}: invalid start/end dates")
        semesters[code] = Semester(code, start, end)

    course = raw.get("course", {})
    portal = raw.get("portal", {})
    return Policy(
        roles=roles,
        semesters=semesters,
        course_rpm=int(course.get("rpm", 600)),
        course_tpm=int(course.get("tpm", 1_500_000)),
        max_keys_per_request=int(portal.get("max_keys_per_request", 60)),
        max_keys_per_course=int(portal.get("max_keys_per_course", 250)),
    )


def validate_code(value: str, what: str = "code") -> str:
    if not _CODE_RE.match(value):
        raise PolicyError(f"{what} {value!r}: letters, digits and _ only (2–32 characters)")
    return value


def team_id(course_code: str, semester: str) -> str:
    return f"{validate_code(course_code, 'course code')}-{validate_code(semester, 'semester')}"


def clean_label(label: str) -> str:
    cleaned = _LABEL_RE.sub("_", label.strip()).strip("_")
    if not cleaned:
        raise PolicyError(f"empty or invalid key label: {label!r}")
    return cleaned[:64]
