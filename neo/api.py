"""Run with python -m uvicorn neo.api:app."""

import asyncio
import os
import secrets
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from . import __version__
from .answers import QUESTIONS, Answer, answer
from .clients import Source, Unavailable, trace_header

WEB = Path(__file__).with_name("web")
POLICY = (
    "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
    "form-action 'none'; connect-src 'self'"
)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=2, max_length=500)


def problem(reason: Unavailable):
    return JSONResponse(
        {
            "error": {"code": reason.code, "message": str(reason)},
            "answer": str(reason),
            "citations": [],
            "stale": reason.code == "stale",
        },
        status_code=reason.status,
    )


def create_app(transport=None) -> FastAPI:
    server = FastAPI(
        title="NEO", version=__version__, docs_url=None, redoc_url=None, openapi_url="/v1/openapi.json"
    )
    capacity = asyncio.Semaphore(12)
    # Announce Bearer auth in OpenAPI. The middleware also covers the schema itself.
    bearer = Depends(HTTPBearer(auto_error=False))

    @server.middleware("http")
    async def guard(request: Request, call_next):
        trace = request.state.trace = trace_header(request.headers.get("traceparent"))
        path = request.scope["path"].removeprefix(request.scope.get("root_path", "").rstrip("/"))
        result = None
        if path not in ("/", "/ui.js", "/ui.css", "/healthz"):
            expected = os.getenv("NEO_TOKEN", "").strip()
            scheme, _, token = request.headers.get("authorization", "").partition(" ")
            if not expected:
                result = problem(Unavailable("NEO authorization is not configured.", "configuration"))
            elif (
                scheme.lower() != "bearer"
                or len(request.headers.getlist("authorization")) != 1
                or not secrets.compare_digest(token.encode(), expected.encode())
            ):
                result = problem(Unavailable("Enter a valid NEO access token.", "unauthorized", 401))
                result.headers["WWW-Authenticate"] = "Bearer"
        if result is None:
            result = await call_next(request)
        result.headers.update(
            {
                "traceparent": trace,
                "Cache-Control": "no-store",
                "Content-Security-Policy": POLICY,
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            }
        )
        return result

    @server.exception_handler(Unavailable)
    async def unavailable(request, exc):
        return problem(exc)

    @server.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return problem(Unavailable("Send one question with 2 to 500 characters.", "invalid", 422))

    @server.get("/", include_in_schema=False)
    def home():
        return FileResponse(WEB / "index.html")

    @server.get("/ui.css", include_in_schema=False)
    def style():
        return FileResponse(WEB / "ui.css")

    @server.get("/ui.js", include_in_schema=False)
    def javascript():
        return FileResponse(WEB / "ui.js", media_type="text/javascript")

    @server.get("/healthz")
    def health():
        return {"ok": True}

    @server.get("/v1/about", dependencies=[bearer])
    def about():
        return {
            "name": "NEO",
            "version": __version__,
            "synthetic": True,
            "read_only": True,
            "examples": QUESTIONS,
            "sources": ["NEXUS", "FOCUS", "BLACKBOX"],
            "interfaces": {"ask": "/v1/ask", "openapi": "/v1/openapi.json", "acp": "stdio"},
        }

    @server.post("/v1/ask", dependencies=[bearer])
    async def ask(request: Request, body: Question) -> Answer:
        if capacity.locked():
            raise Unavailable("All question slots are in use. Try again.", "busy", 429)
        async with (
            capacity,
            httpx.AsyncClient(
                transport=transport, timeout=httpx.Timeout(10, connect=3), trust_env=False
            ) as http,
        ):
            return await answer(Source(http, request.state.trace), body.question)

    return server


app = create_app()
