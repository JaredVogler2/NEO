import asyncio
import json
import sys
from pathlib import Path

import acp
import httpx
from acp.schema import TextContentBlock
from mcp.client.stdio import StdioServerParameters

from neo.acp import ask
from neo.mcp import local_focus, trace


def test_acp_stdio(monkeypatch):
    monkeypatch.delenv("NEO_URL", raising=False)
    received = []

    class Editor:
        def on_connect(self, conn):
            pass

        async def session_update(self, session_id, update, **kwargs):
            received.append((session_id, update.content.text))

    async def check():
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "neo.acp",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(20):
                conn = acp.connect_to_agent(Editor(), proc.stdin, proc.stdout)
                init = await conn.initialize(protocol_version=1)
                assert init.agent_info.name == "neo" and init.protocol_version == 1
                session = await conn.new_session(cwd="/", mcp_servers=[])
                result = await conn.prompt(
                    session_id=session.session_id, prompt=[TextContentBlock(text="ET-1043")]
                )
                assert result.stop_reason == "refusal"
                assert received[0][0] == session.session_id and "configured" in received[0][1]
        finally:
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), timeout=8)

    asyncio.run(check())


def test_acp_cites_response(monkeypatch):
    monkeypatch.setenv("NEO_URL", "https://neo.example")
    monkeypatch.setenv("NEO_TOKEN", "sample-access")

    def reply(req):
        assert req.method == "POST" and req.url.path == "/v1/ask"
        assert req.headers["authorization"] == "Bearer sample-access"
        assert json.loads(req.content) == {"question": "ET-1043"}
        return httpx.Response(
            200,
            json={
                "answer": "Demo answer.",
                "plan_id": "P",
                "revision": 7,
                "shift_id": "S",
                "draft": True,
                "as_of": "2026-03-03T20:29:32Z",
                "trace_id": "trace",
                "citations": [
                    {"source": "FOCUS", "id": "part:ET-1043", "version": "7", "path": "/example"}
                ],
            },
        )

    output = asyncio.run(ask("ET-1043", httpx.MockTransport(reply)))
    assert "Draft Plan P" in output and "FOCUS" in output and "Demo answer" in output


def test_stdio_client(monkeypatch):
    monkeypatch.setenv("FOCUS_MCP_ROOT", str(Path(__file__).parent))
    monkeypatch.setenv("FOCUS_MCP_DB", __file__)
    monkeypatch.setenv("NEO_TOKEN", "private")
    params = local_focus()
    assert "NEO_TOKEN" not in params.env and "viewer" in params.args
    fake = StdioServerParameters(
        command=sys.executable, args=[str(Path(__file__).with_name("fixture_server.py"))]
    )
    result = asyncio.run(trace("et-1043", fake))
    assert result.data.id == "part:ET-1043" and result.data.jobs == 1
