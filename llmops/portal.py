"""Teacher portal: self-service key issuing for groups and model requests.

Authentication: header `Authorization: Bearer <teacher portal key>`.
The portal itself uses the LiteLLM master key, but performs only operations allowed
by the policy (key limits are NOT a request parameter).
"""

from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .backends import load_backends, probe_all
from .litellm_api import LiteLLMAdmin, LiteLLMError
from .policy import load_policy
from .requests_db import RequestsDB
from .service import KeyService
from .settings import Settings

STATIC = Path(__file__).parent / "static"
MODELS_TTL_S = 5

# Domain errors → HTTP codes. A new error type = a new entry, no endpoint changes.
# Order matters: PolicyError is a subclass of ValueError.
ERROR_STATUS: tuple[tuple[type[Exception], int], ...] = (
    (PermissionError, 403),
    (ValueError, 400),
    (LiteLLMError, 502),
)


def _error_message(exc: Exception) -> str:
    if isinstance(exc, LiteLLMError):
        return f"The LiteLLM gateway is not responding correctly – try again shortly ({exc.status})"
    return str(exc)


class IssueRequest(BaseModel):
    role: str = "student"   # allowed roles come from the policy (issuable_by_teacher), not from the schema
    labels: list[str] = Field(..., min_length=1)


class RevokeRequest(BaseModel):
    aliases: list[str] = Field(..., min_length=1)


class ModelRequest(BaseModel):
    course: str
    model: str = Field(..., min_length=3, max_length=200, description="e.g. a Hugging Face model id")
    date_from: dt.date
    date_to: dt.date
    justification: str = Field(..., min_length=10, max_length=4000)


def create_app(settings: Settings | None = None, service: KeyService | None = None,
               requests_db: RequestsDB | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    if service is None:
        service = KeyService(LiteLLMAdmin(settings.litellm_url, settings.master_key), load_policy(settings.policy_path))
    db = requests_db or RequestsDB(settings.requests_db)

    # root_path: behind Caddy the portal lives under /portal – without it /portal/docs would load the gateway's openapi.json
    app = FastAPI(title="Teacher portal – teaching LLM cluster", docs_url="/docs", root_path=settings.root_path)
    models_cache: dict = {"t": float("-inf"), "rows": []}

    for exc_type, status in ERROR_STATUS:
        def handler(_: Request, exc: Exception, status: int = status) -> JSONResponse:
            return JSONResponse({"detail": _error_message(exc)}, status_code=status)
        app.add_exception_handler(exc_type, handler)

    def teacher(authorization: str = Header(default="")) -> str:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, "Send the header Authorization: Bearer <teacher portal key>")
        return service.authenticate_teacher(token.strip())

    def course_of_teacher(course: str, email: str = Depends(teacher)) -> str:
        service.require_teacher_of(email, course)
        return course

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True}

    @app.get("/models")
    def models():
        """Public list: which model is behind which alias and how long the queue is."""
        # public and without login – the result is cached for a few seconds so a flood of refreshes cannot tie up the portal
        if time.monotonic() - models_cache["t"] > MODELS_TTL_S:
            try:
                backends = load_backends(settings.backends_path)
            except FileNotFoundError:
                return []
            models_cache.update(t=time.monotonic(), rows=probe_all(backends, settings.vllm_api_key))
        return models_cache["rows"]

    @app.get("/me")
    def me(email: str = Depends(teacher)):
        return {"email": email,
                "issuable_roles": list(service.policy.teacher_issuable_roles),
                "courses": [{k: c[k] for k in ("id", "name", "semester")} for c in service.courses_of(email)]}

    @app.get("/courses/{course}/keys")
    def list_keys(course: str = Depends(course_of_teacher)):
        return service.list_keys(course)

    @app.post("/courses/{course}/keys")
    def issue(body: IssueRequest, course: str = Depends(course_of_teacher), email: str = Depends(teacher)):
        issued = service.issue_keys(course, body.role, body.labels, email)
        return [{"alias": k.alias, "key": k.key, "role": k.role, "expires": k.expires} for k in issued]

    @app.post("/courses/{course}/keys/revoke")
    def revoke(body: RevokeRequest, course: str = Depends(course_of_teacher)):
        return {"revoked": service.revoke(course, body.aliases)}

    @app.post("/model-requests", status_code=201)
    def request_model(body: ModelRequest, email: str = Depends(teacher)):
        service.require_teacher_of(email, body.course)
        req_id = db.add(email, body.course, body.model, body.date_from, body.date_to, body.justification)
        return {"id": req_id, "status": "new"}

    @app.get("/model-requests")
    def my_requests(email: str = Depends(teacher)):
        return db.list(teacher_email=email)

    return app


def app_factory() -> FastAPI:  # for: uvicorn --factory llmops.portal:app_factory
    return create_app()
