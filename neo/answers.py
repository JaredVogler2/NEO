"""Join read-only evidence. A dependency alone does not establish a delay."""

import re
from datetime import datetime
from typing import Literal
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .clients import Source, Unavailable

TRUTH = "/v1/truths/work.open_jobs"
FINISH = "/api/v1/metrics/schedule.finish?by=aircraft&size=500"
OPEN = "/api/v1/metrics/work.open?by=all"
PART = re.compile(r"\bET-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", re.I)
QUESTIONS = [
    "Which aircraft are affected by part ET-1043?",
    "How do FOCUS and BLACKBOX count open jobs?",
    "What are the planned aircraft finish dates?",
]


class Data(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)


class Snapshot(Data):
    plan_id: str = Field(min_length=1)
    revision: int = Field(ge=1)
    as_of: str
    shift_id: str = Field(min_length=1)
    draft: bool
    stale: bool = False

    @field_validator("as_of")
    @classmethod
    def timestamp(cls, value: str) -> str:
        if datetime.fromisoformat(value).tzinfo is None:
            raise ValueError("The snapshot must have a timezone")
        return value


class Aircraft(Data):
    id: str = Field(pattern=r"^aircraft:.+")
    label: str
    jobs: int = Field(ge=0)


class Truth(Data):
    id: Literal["work.open_jobs"]
    definition: str = Field(min_length=1)
    status: str
    stale: bool = False
    version: str = Field(min_length=1)


class Impact(Snapshot):
    source: Literal["FOCUS"]
    part: str
    jobs: int = Field(ge=0)
    aircraft: list[Aircraft]
    truth: Truth
    stale: bool


class TraceData(Data):
    id: str
    way: Literal["holds_up"]
    jobs: int = Field(ge=0)
    aircraft: list[Aircraft]


class Trace(Data):
    data: TraceData
    meta: Snapshot


class Definition(Data):
    metric: str
    version: str
    meaning: str


class MetricMeta(Snapshot):
    metric: Definition
    truncated: bool
    unknown: int = Field(default=0, ge=0)


class Row(Data):
    id: str
    label: str
    value: str | int | None


class Metric(Data):
    data: list[Row]
    meta: MetricMeta


class Citation(Data):
    source: str
    path: str
    id: str
    version: str


class Plane(Aircraft):
    jobs: int | None = None
    finish: str | None = None


class Answer(Snapshot):
    answer: str
    citations: list[Citation]
    trace_id: str
    aircraft: list[Plane] = []
    jobs: int | None = None
    part: str | None = None


def agree(ok: bool, reason: str):
    if not ok:
        raise Unavailable(reason + " Refresh the evidence and ask again.", "stale", 409)


def stamp(row: Snapshot) -> dict:
    agree(not row.stale, "The source marked this plan stale.")
    return row.model_dump(include=set(Snapshot.model_fields))


def check_truth(truth: Truth):
    agree(not truth.stale, "BLACKBOX marked the definition stale.")
    agree(
        truth.status in ("published", "published_demo"), "BLACKBOX has not published this definition."
    )


def explain(truth: Truth) -> str:
    note = " Demo definition only, without human approval." if truth.status == "published_demo" else ""
    return (
        f"BLACKBOX work.open_jobs v{truth.version} uses a separate definition. {truth.definition}{note}"
    )


def metric_citation(metric: Metric, path: str) -> Citation:
    definition = metric.meta.metric
    return Citation(source="FOCUS", path=path, id=definition.metric, version=definition.version)


def truth_citation(truth: Truth) -> Citation:
    return Citation(source="BLACKBOX", path=TRUTH, id=truth.id, version=truth.version)


def finish_index(metric: Metric) -> dict[str, str | None]:
    agree(metric.meta.metric.metric == "schedule.finish", "The finish metric changed.")
    dates = {}
    for row in metric.data:
        if not row.id.startswith("aircraft:") or row.id in dates:
            raise Unavailable("FOCUS returned ambiguous aircraft identifiers.")
        if row.value is not None:
            try:
                dt = datetime.fromisoformat(row.value)
                if dt.tzinfo is None:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise Unavailable("FOCUS returned an invalid finish time.") from exc
        dates[row.id] = row.value
    return dates


def consistency(planes: list[Aircraft], count: int) -> dict[str, int]:
    indexed = {p.id: p.jobs for p in planes}
    agree(
        len(indexed) == len(planes) and sum(indexed.values()) == count,
        "The reported aircraft do not reconcile with the job count.",
    )
    return indexed


def line(plane: Plane) -> str:
    return f"{plane.label} ({plane.id})"


def clock(value: str | None) -> str:
    return value.replace("T", " ") if value else "finish unknown"


async def impact(source: Source, part: str) -> Answer:
    nexus_path = "/v1/impact?" + urlencode({"part": part})
    focus_path = "/api/v1/graph/trace?" + urlencode({"id": "part:" + part, "way": "holds_up"})
    nexus, trace, metric, truth = await source.gather(
        source.read("NEXUS", nexus_path, Impact),
        source.read("FOCUS", focus_path, Trace),
        source.read("FOCUS", FINISH, Metric),
        source.read("BLACKBOX", TRUTH, Truth),
    )
    baseline = stamp(trace.meta)
    agree(
        stamp(nexus) == baseline == stamp(metric.meta), "NEXUS and FOCUS have different plan snapshots."
    )
    agree(nexus.part == trace.data.id == "part:" + part, "The sources reference different parts.")
    check_truth(truth)
    agree(nexus.truth == truth, "NEXUS has a different BLACKBOX definition.")
    agree(
        consistency(nexus.aircraft, nexus.jobs) == consistency(trace.data.aircraft, trace.data.jobs),
        "NEXUS and FOCUS disagree about affected work.",
    )
    dates = finish_index(metric)
    planes = [Plane(**a.model_dump(), finish=dates.get(a.id)) for a in trace.data.aircraft]
    text = f"{part} affects {len(planes)} aircraft and {nexus.jobs} dependent job{'s' if nexus.jobs != 1 else ''}."
    if planes:
        text += " " + " ".join(f"{line(p)} — {clock(p.finish)}." for p in planes[:5])
        text += " The dependency alone does not establish a delay."
        if any(p.id not in dates for p in planes) and metric.meta.truncated:
            text += " Some finish rows fall outside the returned page."
    text += f" The count covers traced jobs only. {explain(truth)}"
    return Answer(
        **baseline,
        part=part,
        answer=text,
        aircraft=planes,
        jobs=nexus.jobs,
        trace_id=source.trace.split("-")[1],
        citations=[
            Citation(source="NEXUS", path=nexus_path, id=nexus.part, version=str(nexus.revision)),
            Citation(
                source="FOCUS", path=focus_path, id=trace.data.id, version=str(trace.meta.revision)
            ),
            metric_citation(metric, FINISH),
            truth_citation(truth),
        ],
    )


async def open_jobs(source: Source) -> Answer:
    metric, truth = await source.gather(
        source.read("FOCUS", OPEN, Metric), source.read("BLACKBOX", TRUTH, Truth)
    )
    check_truth(truth)
    agree(metric.meta.metric.metric == "work.open", "FOCUS returned a different metric.")
    if len(metric.data) > 1 or any(r.id != "all" for r in metric.data):
        raise Unavailable("FOCUS did not return a single total.")
    count = metric.data[0].value if metric.data else None
    if count is not None and (not isinstance(count, int) or count < 0):
        raise Unavailable("FOCUS returned an invalid open-job count.")
    value = str(count) if count is not None else "unknown"
    text = (
        f"FOCUS work.open is {value}. {metric.meta.metric.meaning} "
        f"{explain(truth)} "
        "Only the FOCUS definition applies the 744 date cutoff. Keep the two counts separate."
    )
    return Answer(
        **stamp(metric.meta),
        answer=text,
        jobs=count,
        trace_id=source.trace.split("-")[1],
        citations=[metric_citation(metric, OPEN), truth_citation(truth)],
    )


async def schedule(source: Source) -> Answer:
    (metric,) = await source.gather(source.read("FOCUS", FINISH, Metric))
    dates = finish_index(metric)
    aircraft = [Plane(id=row.id, label=row.label, finish=dates[row.id]) for row in metric.data]
    text = " ".join(f"{line(p)} — {clock(p.finish)}." for p in aircraft[:5])
    if not text:
        text = "FOCUS has no published finish times for this plan."
    if metric.meta.unknown:
        text += f" FOCUS has no finish date for {metric.meta.unknown} aircraft."
    if metric.meta.truncated:
        text += " The source returned a partial list."
    return Answer(
        **stamp(metric.meta),
        answer=text,
        aircraft=aircraft,
        trace_id=source.trace.split("-")[1],
        citations=[metric_citation(metric, FINISH)],
    )


async def answer(source: Source, question: str) -> Answer:
    parts = set(PART.findall(question.upper()))
    if not re.search(
        r"\b(?:apply|approve|execute|delete|cancel|write|update|change|reschedule)\b", question, re.I
    ):
        if len(parts) == 1 and len(next(iter(parts))) <= 64:
            return await impact(source, next(iter(parts)))
        if not parts and re.search(r"\b(?:open[ _-]+jobs?|work\.open(?:_jobs)?)\b", question, re.I):
            return await open_jobs(source)
        if not parts and re.search(r"\b(?:finish|completion|schedule)\b", question, re.I):
            return await schedule(source)
    raise Unavailable(
        "I can check one ET part, compare open-job definitions or list planned finishes. "
        "I cannot change a plan.",
        "unsupported",
        422,
    )
