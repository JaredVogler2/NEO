"""Separate local stdio client. Only one FOCUS tool is callable."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from .answers import PART, Trace, consistency, stamp
from .clients import Unavailable


def local_focus() -> StdioServerParameters:
    root = Path(os.getenv("FOCUS_MCP_ROOT", ""))
    demo = Path(os.getenv("FOCUS_MCP_DB", ""))
    if not (root.is_absolute() and root.is_dir() and demo.is_absolute() and demo.is_file()):
        raise Unavailable("Set FOCUS_MCP_ROOT and FOCUS_MCP_DB to absolute local paths.")
    return StdioServerParameters(
        command=os.getenv("FOCUS_MCP_PYTHON", sys.executable),
        args=["-m", "focus_fgi", "mcp", "--user", "viewer"],
        cwd=root,
        env={
            "FGI_ENV": "local",
            "FGI_SOURCE": "demo",
            "FGI_SOURCE_URL": "sqlite://",
            "FGI_DEFAULT_ROLE": "viewer",
            "FGI_AUTH": "local",
            "FGI_AGENTS": "on",
            "FGI_DATABASE_URL": "sqlite:///" + str(demo),
            "PYTHONDONTWRITEBYTECODE": "1",
        },
    )


async def trace(part: str, server: StdioServerParameters) -> Trace:
    if not PART.fullmatch(part) or len(part) > 64:
        raise Unavailable("Supply one ET part identifier.")
    entity = "part:" + part.upper()
    async with asyncio.timeout(30), Client(server, read_timeout_seconds=20) as client:
        result = await client.call_tool("trace_constraints", {"id": entity, "way": "holds_up"})
    if result.is_error or not result.structured_content:
        raise Unavailable("FOCUS did not return a structured trace.")
    found = Trace.model_validate(result.structured_content)
    stamp(found.meta)
    consistency(found.data.aircraft, found.data.jobs)
    if found.data.id != entity:
        raise Unavailable("FOCUS returned a different part.")
    return found


def main():
    parser = argparse.ArgumentParser(description="Trace one ET part in a local synthetic FOCUS demo.")
    parser.add_argument("part")
    args = parser.parse_args()
    try:
        print(asyncio.run(trace(args.part, local_focus())).model_dump_json(indent=2))
    except Unavailable as exc:
        parser.error(str(exc))
    except (TimeoutError, OSError, ValueError, ExceptionGroup):
        parser.error("FOCUS did not return a valid trace in time.")


if __name__ == "__main__":
    main()
