import datetime as dt
import itertools
from pathlib import Path

import pytest

from llmops.policy import load_policy
from llmops.service import KeyService

ROOT = Path(__file__).resolve().parents[1]


class FakeAdmin:
    """A minimal in-memory equivalent of the LiteLLM admin API."""

    def __init__(self):
        self.keys: dict[str, dict] = {}
        self.teams: dict[str, dict] = {}
        self._n = itertools.count(1)

    def generate_key(self, payload):
        if payload.get("key_alias") in {k["key_alias"] for k in self.keys.values()}:
            raise AssertionError("duplicate alias reached API")
        key = f"sk-test-{next(self._n)}"
        days = int(payload["duration"][:-1]) if payload.get("duration") else None
        expires = (dt.datetime(2026, 10, 1, tzinfo=dt.UTC) + dt.timedelta(days=days)).isoformat() if days else None
        self.keys[key] = {**payload, "token": key, "expires": expires, "spend": 0.0, "blocked": None}
        return {"key": key, "expires": expires}

    def own_key_info(self, key):
        return self.keys.get(key)

    def iter_keys(self, team_id=None, key_alias=None):
        for k in list(self.keys.values()):
            if team_id and k.get("team_id") != team_id:
                continue
            if key_alias and k.get("key_alias") != key_alias:
                continue
            yield k

    def delete_keys_by_alias(self, aliases):
        for key, v in list(self.keys.items()):
            if v["key_alias"] in aliases:
                del self.keys[key]
        return {"deleted_keys": aliases}

    def new_team(self, payload):
        self.teams[payload["team_id"]] = dict(payload)
        return dict(payload)

    def team_info(self, team_id):
        return self.teams.get(team_id)

    def update_team(self, payload):
        self.teams[payload["team_id"]].update(payload)
        return self.teams[payload["team_id"]]

    def list_teams(self):
        return list(self.teams.values())


@pytest.fixture
def policy():
    return load_policy(ROOT / "config" / "policy.toml")


@pytest.fixture
def admin():
    return FakeAdmin()


@pytest.fixture
def service(admin, policy):
    return KeyService(admin, policy, today=lambda: dt.date(2026, 10, 1))
