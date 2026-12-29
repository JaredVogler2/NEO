"""Local Agent Client Protocol adapter. Run with python -m neo.acp."""

import asyncio
import secrets

import acp
import httpx
from acp.schema import (
    AgentMessageChunk,
    Implementation,
    InitializeResponse,
    NewSessionResponse,
    PromptResponse,
    TextContentBlock,
)

from . import __version__
from .answers import Answer
from .clients import Unavailable, body, service, trace_header


async def ask(question: str, transport=None) -> str:
    url, headers = service("NEO")
    headers["traceparent"] = trace_header(None)
    try:
        async with (
            asyncio.timeout(18),
            httpx.AsyncClient(transport=transport, timeout=16, trust_env=False) as client,
        ):
            async with client.stream(
                "POST",
                url + "/v1/ask",
                json={"question": question},
                headers=headers,
                follow_redirects=False,
            ) as reply:
                if reply.status_code == 409:
                    raise Unavailable("The sources disagree. Refresh the evidence and ask again.")
                if reply.status_code == 422:
                    raise Unavailable("Ask about one ET part, open jobs or planned finishes.")
                if reply.status_code != 200:
                    raise Unavailable(
                        "NEO could not verify this question. Check access and source availability."
                    )
                result = Answer.model_validate(await body(reply, "NEO"))
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, ValueError, RecursionError) as exc:
        raise Unavailable("No valid NEO response was received.") from exc

    if result.stale or not result.citations:
        raise Unavailable("NEO has no current evidence.")
    references = "\n".join(
        f"{cite.source} · {cite.id} · v{cite.version} · {cite.path}" for cite in result.citations
    )
    heading = (
        "Draft " if result.draft else ""
    ) + f"Plan {result.plan_id} · Revision {result.revision} · {result.as_of}"
    return f"{result.answer}\n\n{heading}\n{references}"


class Agent(acp.Agent):
    def __init__(self):
        self.sessions = set()
        self.running = {}

    def on_connect(self, conn):
        self.conn = conn

    async def initialize(self, protocol_version, **kwargs):
        return InitializeResponse(
            protocol_version=acp.PROTOCOL_VERSION,
            agent_info=Implementation(name="neo", version=__version__),
        )

    async def new_session(self, cwd, **kwargs):
        if len(self.sessions) >= 128:
            raise acp.RequestError.invalid_request()
        key = secrets.token_hex(16)
        self.sessions.add(key)
        return NewSessionResponse(session_id=key)

    async def prompt(self, session_id, prompt, **kwargs):
        if (
            session_id not in self.sessions
            or session_id in self.running
            or not all(isinstance(part, TextContentBlock) for part in prompt)
        ):
            raise acp.RequestError.invalid_params()
        question = " ".join(part.text for part in prompt).strip()
        if not 2 <= len(question) <= 500:
            raise acp.RequestError.invalid_params()
        task = self.running[session_id] = asyncio.create_task(ask(question))
        try:
            text = await task
            reason = "end_turn"
        except Unavailable as exc:
            text, reason = str(exc), "refusal"
        except asyncio.CancelledError:
            return PromptResponse(stop_reason="cancelled")
        finally:
            self.running.pop(session_id, None)

        await self.conn.session_update(
            session_id=session_id, update=AgentMessageChunk(content=TextContentBlock(text=text))
        )
        return PromptResponse(stop_reason=reason)

    async def cancel(self, session_id, **kwargs):
        if task := self.running.get(session_id):
            task.cancel()


if __name__ == "__main__":
    asyncio.run(acp.run_agent(Agent()))
