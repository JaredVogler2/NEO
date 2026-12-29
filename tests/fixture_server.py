"""Standalone synthetic MCP service. Called over stdio only."""

from mcp.server import MCPServer

app = MCPServer("synthetic")


@app.tool(structured_output=True)
def trace_constraints(id: str, way: str) -> dict[str, object]:
    return {
        "data": {
            "id": id,
            "way": way,
            "jobs": 1,
            "aircraft": [{"id": "aircraft:T", "label": "Test", "jobs": 1}],
        },
        "meta": {
            "plan_id": "fixture",
            "revision": 2,
            "draft": False,
            "as_of": "2026-03-03T20:29:32Z",
            "shift_id": "S",
        },
    }


if __name__ == "__main__":
    app.run("stdio")
