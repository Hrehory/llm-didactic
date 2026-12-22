"""Key names (aliases) in LiteLLM – the only place that knows their format.

An alias is human-readable (LiteLLM admin UI, `llmctl keys list`) and says unambiguously
whom and what a key belongs to. The format changes only here.
"""

from __future__ import annotations

UI = "system/open-webui"


def course_key(course: str, role: str, label: str) -> str:
    return f"{course}/{role}/{label}"


def teacher_api(email: str, semester: str) -> str:
    return f"teacher/{email}/{semester}"


def teacher_portal(email: str, semester: str) -> str:
    return f"teacher-portal/{email}/{semester}"
