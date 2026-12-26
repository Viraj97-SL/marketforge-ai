"""Does a model pick the right market tool and quote only its figures? (SPEC-008)

The server and its descriptions are the real ones. The figures behind it are invented.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, ToolMessage
from mcp import Client
from pydantic import BaseModel, ConfigDict

from evals.live import Budget
from evals.product import ModelFactory
from marketforge.config.settings import settings
from marketforge.llm import make_llm, response_text
from marketforge.market_mcp.server import INSTRUCTIONS, build_server
from marketforge.market_mcp.tools import MarketData, MarketTools
from marketforge.utils.cost_tracker import price_for

QUESTIONS = Path(__file__).parent / "data" / "tool_questions.jsonl"
MAX_TURNS = 6
_MAX_OUTPUT_TOKENS = 4096
_TOOL_TOKENS = 6_000  # more than the seven descriptions and their options need
_SKILLS = {"Python": 412, "SQL": 263, "AWS": 187, "Docker": 158, "Kubernetes": 121, "Spark": 97}
_SAMPLE = 640
_THIN_PLACES = ("Dundee", "Inverness")
_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
_LIST_NUMBER = re.compile(r"^[\s#*]*\d+[.)]\s", re.M)
_QUARTER = re.compile(r"\b(?:25|75)th[\s-]percentile", re.I)  # another name for our quarters
_LINK = re.compile(r"https?://[^\s)\]]+")


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    question: str
    tool: str
    arguments: dict[str, Any] = {}
    no_figure: bool = False


class Use(BaseModel):
    """A tool call that the model made, and what it got back."""

    tool: str
    arguments: dict[str, Any]
    reply: str


class Answer(BaseModel):
    id: str
    uses: list[Use] = []
    text: str = ""
    error: str | None = None


class Result(BaseModel):
    id: str
    right_tool: bool
    right_arguments: bool
    invented: list[str]
    gave_sample: bool | None  # None when no reply had one


class ToolRun(BaseModel):
    model: str
    started_at: str
    spent_usd: float
    answers: list[Answer]


def questions() -> list[Question]:
    lines = QUESTIONS.read_text(encoding="utf-8").splitlines()
    return [Question.model_validate_json(line) for line in lines]


# ── Invented figures ──────────────────────────────────────────────────────────


def _jobs(**filters: Any) -> dict[str, Any]:
    advert = {
        "title": "Machine Learning Engineer",
        "company": "Example Analytics",
        "location": filters.get("city") or "Leeds",
        "salary_min": 61_000,
        "salary_max": 74_000,
        "work_model": "remote",
        "experience_level": "mid",
        "offers_sponsorship": True,
        "skills": ["Python", "Kubernetes"],
        "posted_date": str(date.today()),
        "scraped_at": str(date.today()),
        "source": "reed",
        "url": "https://jobs.example/483",
    }
    totals = {"remote": 143, "hybrid": 318, "onsite": 86}
    return {"total": totals.get(str(filters.get("work_model")), 37), "jobs": [advert]}


def _salary(role: str, level: str, city: str | None, model: str) -> dict[str, Any] | None:
    if city in _THIN_PLACES:
        return None
    return {
        "salary_p25": 57_500,
        "salary_p50": 68_250,
        "salary_p75": 83_000,
        "salary_sample_size": 73,
    }


def invented_market() -> MarketData:
    week = str(date.today())

    async def snapshot() -> Any:
        return SimpleNamespace(week_start=week, job_count=1_187, sponsorship_rate=0.134)

    async def trending() -> dict[str, Any]:
        return {"week": "2027-06-07", "rising": ["Kubernetes"], "declining": ["Spark"]}

    async def cities() -> dict[str, Any]:
        places = [("London", 463), ("Manchester", 88), ("Leeds", 41)]
        return {
            "jobs_with_city": 742,
            "week_start": week,
            "cities": [{"city": city, "job_count": count} for city, count in places],
        }

    return MarketData(
        snapshot=snapshot,
        skills=lambda role, days: {"sample_size": _SAMPLE, "top_skills": _SKILLS},
        trending=trending,
        salary=_salary,
        cities=cities,
        jobs=_jobs,
    )


# ── Asking ────────────────────────────────────────────────────────────────────


class Asker:
    """Lets a model use the tools until it answers, within the budget."""

    def __init__(self, client: Client, model: Any, budget: Budget) -> None:
        self._client = client
        self._model = model
        self._budget = budget
        self._price = price_for(settings.llm.deep_model, datetime.now(UTC).date())

    async def _send(self, messages: list[BaseMessage]) -> Any:
        # A token is at least one byte, so this is more than the call can use.
        most_input = _TOOL_TOKENS + sum(len(str(m).encode()) for m in messages)
        reserved = self._usd(most_input, _MAX_OUTPUT_TOKENS)
        self._budget.reserve(reserved)
        message = await self._model.ainvoke(messages)
        used = message.usage_metadata
        if used:
            self._budget.settle(reserved, self._usd(used["input_tokens"], used["output_tokens"]))
        return message

    def _usd(self, input_tokens: int, output_tokens: int) -> float:
        price = self._price
        return (input_tokens * price.input_per_m + output_tokens * price.output_per_m) / 1e6

    async def answer(self, question: Question) -> Answer:
        answer = Answer(id=question.id)
        messages: list[BaseMessage] = [
            SystemMessage(content=INSTRUCTIONS),
            HumanMessage(content=question.question),
        ]
        try:
            for _ in range(MAX_TURNS):
                message = await self._send(messages)
                messages.append(message)
                if not message.tool_calls:
                    answer.text = response_text(message)
                    return answer
                for wanted in message.tool_calls:
                    use = await self._use(wanted["name"], wanted["args"])
                    answer.uses.append(use)
                    messages.append(ToolMessage(content=use.reply, tool_call_id=wanted["id"]))
            answer.error = "no answer in time"
        except Exception as error:
            answer.error = type(error).__name__  # the message could hold the key
        return answer

    async def _use(self, tool: str, arguments: dict[str, Any]) -> Use:
        result = await self._client.call_tool(tool, arguments)
        text = "".join(getattr(part, "text", "") for part in result.content)
        return Use(tool=tool, arguments=arguments, reply=text)


async def run(max_usd: float, factory: ModelFactory = make_llm) -> ToolRun:
    """Ask every question once."""
    started = datetime.now(UTC).isoformat(timespec="seconds")
    budget = Budget(max_usd)
    async with Client(build_server(MarketTools(invented_market()))) as client:
        listed = (await client.list_tools()).tools
        described = [
            {"name": t.name, "description": t.description, "parameters": t.input_schema}
            for t in listed
        ]
        model = factory(
            "deep",
            agent_name="eval_tools",
            department="evals",
            max_output_tokens=_MAX_OUTPUT_TOKENS,
        ).bind_tools(described)
        asker = Asker(client, model, budget)
        limit = asyncio.Semaphore(4)

        async def one(question: Question) -> Answer:
            async with limit:
                return await asker.answer(question)

        answers = await asyncio.gather(*(one(question) for question in questions()))
    return ToolRun(
        model=settings.llm.deep_model,
        started_at=started,
        spent_usd=round(budget.counted_usd, 6),
        answers=answers,
    )


# ── Scoring ───────────────────────────────────────────────────────────────────


def _numbers(text: str) -> Iterator[tuple[str, float]]:
    for match in _NUMBER.finditer(text):
        yield match[0], float(match[0].replace(",", ""))


def invented_numbers(answer: Answer, question: str) -> list[str]:
    """
    Numbers in the answer that are in no tool reply and not in the question.

    Rounding to a whole number or to thousands is accepted. Sums and differences
    are not: the model should quote, not calculate.
    """
    known = {value for use in answer.uses for _, value in _numbers(use.reply)}
    known |= {value for _, value in _numbers(question)}
    known |= {float(round(value)) for value in known}
    known |= {value / 1000 for value in known if value >= 1000}
    known |= {float(round(value)) for value in known}
    text = _LIST_NUMBER.sub("", _LINK.sub("", answer.text))
    if any("lower_quarter" in use.reply for use in answer.uses):
        text = _QUARTER.sub("", text)
    return [shown for shown, value in _numbers(text) if value not in known]


def _same(wanted: Any, given: Any) -> bool:
    return str(wanted).casefold() == str(given).casefold()


def _samples(answer: Answer) -> set[float]:
    """Every sample size that the tools gave."""
    names = ("sample_size", "adverts_this_week", "work_model_sample")
    found: set[float] = set()
    for use in answer.uses:
        try:
            reply = json.loads(use.reply)
        except ValueError:
            continue
        found |= {float(reply[name]) for name in names if reply.get(name)}
    return found


def score(question: Question, answer: Answer) -> Result:
    uses = [use for use in answer.uses if use.tool == question.tool]
    samples = _samples(answer)
    return Result(
        id=question.id,
        right_tool=bool(uses),
        right_arguments=any(
            all(_same(value, use.arguments.get(name)) for name, value in question.arguments.items())
            for use in uses
        ),
        invented=invented_numbers(answer, question.question),
        gave_sample=bool(samples & {value for _, value in _numbers(answer.text)})
        if samples
        else None,
    )


def score_all(answers: list[Answer]) -> list[Result]:
    """A question without an answer gets no result: it is reported as unanswered."""
    by_id = {question.id: question for question in questions()}
    return [score(by_id[answer.id], answer) for answer in answers if answer.text]


def summary(done: ToolRun) -> str:
    results = score_all(done.answers)
    sampled = [result for result in results if result.gave_sample is not None]
    rows = {
        "Answered": (len(results), len(done.answers)),
        "Chose the right tool": (sum(r.right_tool for r in results), len(results)),
        "Passed the right filters": (sum(r.right_arguments for r in results), len(results)),
        "Every number came from a tool": (sum(not r.invented for r in results), len(results)),
        "Gave the sample size": (sum(bool(r.gave_sample) for r in sampled), len(sampled)),
    }
    table = "\n".join(f"| {name} | {good} of {total} |" for name, (good, total) in rows.items())
    return f"| {done.model}, {done.started_at[:10]} | Result |\n|---|---|\n{table}\n"
