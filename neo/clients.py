"""Fixed destinations and bounded requests. Credentials belong to one service only."""

import asyncio
import json
import os
import re
import secrets
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ValidationError

BODY_LIMIT = 1_048_576
TRACE = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})")


class Unavailable(Exception):
    def __init__(self, message: str, code: str = "unavailable", status: int = 503):
        super().__init__(message)
        self.code, self.status = code, status


def trace_header(parent: str | None) -> str:
    found = TRACE.fullmatch(parent or "")
    if found and int(found[1], 16) and int(found[2], 16):
        trace, flags = found[1], found[3]
    else:
        trace, flags = secrets.token_hex(16), "01"
    return f"00-{trace}-{secrets.token_hex(8)}-{flags}"


def service(name: str) -> tuple[str, dict[str, str]]:
    url = os.getenv(name + "_URL", "").strip().rstrip("/")
    token = os.getenv(name + "_TOKEN", "").strip()
    try:
        parsed = urlsplit(url)
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        valid = (
            parsed.hostname
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
            and not re.search(r"[\s\\]", url)
            and (parsed.scheme == "https" or local and parsed.scheme == "http")
            and (parsed.port is None or parsed.port > 0)
            and (re.fullmatch(r"[!-~]+", token) or local and name == "FOCUS" and not token)
        )
    except ValueError:
        valid = False
    if not valid:
        raise Unavailable(f"{name} is not configured for this connection.", "configuration")
    return url, {"Authorization": f"Bearer {token}"} if token else {}


async def body(reply: httpx.Response, name: str):
    raw = bytearray()
    async for block in reply.aiter_bytes():
        if len(raw) + len(block) > BODY_LIMIT:
            raise Unavailable(f"{name} returned too much data.", "size_limit")
        raw.extend(block)
    return json.loads(raw)


class Source:
    def __init__(self, http: httpx.AsyncClient, trace: str):
        self.http = http
        self.trace = trace

    async def read[T: BaseModel](self, name: str, path: str, model: type[T]) -> T:
        url, headers = service(name)
        headers.update({"traceparent": trace_header(self.trace), "Accept": "application/json"})
        try:
            async with self.http.stream(
                "GET", url + path, headers=headers, follow_redirects=False
            ) as reply:
                if reply.status_code == 409:
                    raise Unavailable(f"{name} reports a changed plan. Ask again.", "stale", 409)
                if reply.status_code in (404, 422):
                    raise Unavailable(
                        f"{name} has no matching record. Verify the identifier.", "missing", 404
                    )
                if reply.status_code != 200:
                    raise Unavailable(f"No verified answer is available from {name}.")
                return model.model_validate(await body(reply, name))
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise Unavailable(f"{name} did not respond successfully.") from exc
        except (ValidationError, RecursionError, ValueError) as exc:
            raise Unavailable(f"{name} returned incomplete evidence.", "invalid_response") from exc

    async def gather(self, *reads):
        # Do not leave orphan requests running on timeout or failure.
        tasks = [asyncio.create_task(read) for read in reads]
        try:
            async with asyncio.timeout(12):
                return await asyncio.gather(*tasks)
        except TimeoutError as exc:
            raise Unavailable("Evidence collection timed out. Try again.", "timeout") from exc
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
