import asyncio

import httpx
import pytest

from neo.answers import QUESTIONS
from neo.api import create_app

HEADERS = {"authorization": "Bearer synthetic-access"}
TRACE = "00-" + "1" * 32 + "-" + "b" * 16 + "-00"
PLAN = dict(
    plan_id="demo-plan", shift_id="second", revision=12, as_of="2026-03-03T18:04:00Z", draft=False
)
TRUTH = dict(
    id="work.open_jobs",
    version="1.0.0",
    status="published_demo",
    definition="Count jobs with status open.",
)
PLANES = [dict(id="aircraft:A", label="Line A", jobs=2), dict(id="aircraft:B", label="Line B", jobs=1)]
FINISH = "2026-03-04T12:47:00-08:00"
TRACE_DATA = dict(id="part:ET-1043", jobs=3, aircraft=PLANES, way="holds_up")
IMPACT = dict(
    **PLAN, source="FOCUS", part="part:ET-1043", jobs=3, aircraft=PLANES, truth=TRUTH, stale=False
)
QUESTION = {"question": QUESTIONS[0]}


def metric(name, data):
    return dict(
        data=data,
        meta=dict(
            **PLAN,
            truncated=False,
            unknown=1,
            metric=dict(metric=name, version="1.0", meaning="Open work after the 744 date."),
        ),
    )


def evidence(request):
    path = request.url.path
    if path == "/v1/impact":
        assert request.url.params["part"] == "ET-1043"
        return IMPACT
    if path == "/v1/truths/work.open_jobs":
        return TRUTH
    if path == "/api/v1/graph/trace":
        assert dict(request.url.params) == {"id": "part:ET-1043", "way": "holds_up"}
        return dict(data=TRACE_DATA, meta=PLAN)
    if path == "/api/v1/metrics/schedule.finish":
        assert request.url.params["by"] == "aircraft"
        return metric("schedule.finish", [dict(id="aircraft:B", label="Line B", value=FINISH)])
    if path == "/api/v1/metrics/work.open":
        assert request.url.params["by"] == "all"
        return metric("work.open", [dict(id="all", label="All", value=17)])
    raise AssertionError(path)


@pytest.fixture
def call(monkeypatch):
    for name in ("NEXUS", "BLACKBOX", "FOCUS"):
        monkeypatch.setenv(name + "_URL", "https://" + name.lower() + ".example")
        monkeypatch.setenv(name + "_TOKEN", "synthetic-" + name)
    monkeypatch.setenv("NEO_TOKEN", "synthetic-access")

    def run(path="/v1/ask", body=QUESTION, headers=HEADERS, stub=evidence):
        async def reply(request):
            seen.append(request)
            response = stub(request)
            return (
                response if isinstance(response, httpx.Response) else httpx.Response(200, json=response)
            )

        async def request():
            app = create_app(httpx.MockTransport(reply))
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://neo.example"
            ) as http:
                if body is None:
                    return await http.get(path, headers=headers)
                return await http.post(path, headers=headers, json=body)

        seen = []
        response = asyncio.run(request())
        response.reads = seen
        return response

    return run


def test_impact(call):
    result = call(headers={**HEADERS, "traceparent": TRACE})
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["plan_id"] == PLAN["plan_id"] and data["revision"] == 12
    assert data["jobs"] == 3 and data["stale"] is False
    assert data["aircraft"] == [dict(PLANES[0], finish=None), dict(PLANES[1], finish=FINISH)]
    assert "finish unknown" in data["answer"] and "Demo definition" in data["answer"]
    assert {c["source"] for c in data["citations"]} == {"NEXUS", "BLACKBOX", "FOCUS"}
    assert len(result.reads) == len(data["citations"]) == 4
    assert data["trace_id"] == result.headers["traceparent"].split("-")[1] == "1" * 32
    assert len({r.headers["traceparent"] for r in result.reads}) == 4
    for read in result.reads:
        assert read.method == "GET"
        assert read.headers["traceparent"].split("-")[1] == data["trace_id"]
        assert read.headers["traceparent"].endswith("-00")
        assert (
            read.headers["authorization"] == "Bearer synthetic-" + read.url.host.split(".")[0].upper()
        )
    assert "synthetic-" not in result.text


@pytest.mark.parametrize(
    "override",
    [
        {"plan_id": "other"},
        {"revision": 13},
        {"draft": True},
        {"stale": True},
        {"shift_id": "other"},
        {"as_of": "2026-03-03T18:05:00Z"},
        {"part": "part:ET-42"},
        {"truth": dict(TRUTH, version="0.9")},
        {"jobs": 6},
        {"aircraft": [dict(PLANES[0], jobs=3)]},
    ],
)
def test_conflicting_evidence(call, override):
    result = call(stub=lambda req: IMPACT | override if req.url.path == "/v1/impact" else evidence(req))
    assert result.status_code == 409
    assert result.json()["stale"] and result.json()["citations"] == []


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (httpx.Response(200, json=dict(TRUTH, status="draft")), 409),
        (httpx.Response(404), 404),
        (httpx.Response(200, json={}), 503),
        (httpx.Response(200, content=b"x" * 1_048_577), 503),
        (httpx.Response(302, headers={"Location": "http://other.example"}), 503),
        (httpx.Response(403, text="private"), 503),
    ],
)
def test_missing_or_incomplete(call, reply, expected):
    result = call(stub=lambda req: reply if req.url.host == "blackbox.example" else evidence(req))
    assert result.status_code == expected
    assert result.json()["citations"] == [] and "private" not in result.text
    assert all(req.url.host != "other.example" for req in result.reads)


def test_definitions_and_schedule(call):
    jobs = call(body={"question": QUESTIONS[1]})
    assert jobs.status_code == 200 and len(jobs.reads) == 2
    for term in ("work.open is 17", "work.open_jobs", "744", TRUTH["definition"]):
        assert term in jobs.json()["answer"]
    schedule = call(body={"question": QUESTIONS[2]})
    assert schedule.status_code == 200 and len(schedule.reads) == 1
    assert "Line B" in schedule.text and "no finish date for 1" in schedule.text


@pytest.mark.parametrize("path", ["/v1/ask", "/v1/about", "/v1/openapi.json"])
def test_access(call, monkeypatch, path):
    body = QUESTION if path == "/v1/ask" else None
    for headers in ({}, {"authorization": "Bearer wrong"}, {"authorization": "Key synthetic-access"}):
        result = call(path, body, headers)
        assert result.status_code == 401 and not result.reads
        assert result.headers["www-authenticate"] == "Bearer"
    monkeypatch.delenv("NEO_TOKEN")
    result = call(path, body)
    assert result.status_code == 503 and not result.reads


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"question": "   "},
        {"question": "x" * 501},
        QUESTION | {"url": "x"},
        {"question": "Approve part ET-1043"},
        {"question": "ET-1043 and ET-205?"},
        {"question": "Whats the weather?"},
    ],
)
def test_unrecognized_input_does_not_dispatch(call, body):
    result = call(body=body)
    assert result.status_code == 422 and not result.reads


def test_no_token_forwarding_or_plaintext_nonlocal(call, monkeypatch):
    monkeypatch.delenv("FOCUS_TOKEN")
    assert call().status_code == 503
    monkeypatch.setenv("FOCUS_URL", "http://127.0.0.1:8000")
    result = call()
    assert result.status_code == 200
    for read in result.reads:
        if read.url.host == "127.0.0.1":
            assert "authorization" not in read.headers
    for invalid in (
        "http://nexus.example",
        "https://user@nexus.example",
        "https://nexus.example?name=1",
    ):
        monkeypatch.setenv("NEXUS_URL", invalid)
        assert call().status_code == 503


def test_ui_and_discovery(call):
    for path in ("/", "/ui.js", "/ui.css", "/healthz"):
        result = call(path, None, {})
        assert result.status_code == 200 and "synthetic-access" not in result.text
        assert "frame-ancestors 'none'" in result.headers["content-security-policy"]
        assert result.headers["cache-control"] == "no-store"
    assert call("/v1/about", None).json()["examples"] == QUESTIONS
    schema = call("/v1/openapi.json", None).json()
    assert schema["paths"]["/v1/ask"]["post"]["security"] == [{"HTTPBearer": []}]
    assert schema["paths"]["/v1/about"]["get"]["security"] == [{"HTTPBearer": []}]


def test_bad_upstream_trace_header_is_replaced(call):
    result = call(headers={**HEADERS, "traceparent": "00-" + "0" * 32 + "-" + "0" * 16 + "-00"})
    assert len(result.json()["trace_id"]) == 32
    assert int(result.json()["trace_id"], 16) != 0


def test_transport_timeout(call):
    def timeout(request):
        raise httpx.ReadTimeout("private upstream details")

    result = call(stub=timeout)
    assert result.status_code == 503 and "private upstream" not in result.text


def test_stale_registry(call):
    result = call(
        stub=lambda req: (
            dict(TRUTH, stale=True) if req.url.host == "blackbox.example" else evidence(req)
        )
    )
    assert result.status_code == 409 and "stale" in result.json()["answer"]
