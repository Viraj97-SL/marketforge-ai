"""
Recruitee boards.  GET https://{name}.recruitee.com/api/offers/

The reply also holds `mailbox_email`, an address of the company. It is never read.
"""

from __future__ import annotations

from typing import Any

from marketforge.connectors.ats.common import (
    MAX_SALARY,
    MIN_SALARY,
    YEARLY,
    Pay,
    build,
    iso_date,
)
from marketforge.connectors.ats.companies import Board
from marketforge.connectors.uk_location import Place, uk_location
from marketforge.models.job import RawJob
from marketforge.nlp.taxonomy import is_ai_ml_title
from marketforge.utils.visible_text import visible_text


def _amount(value: Any) -> float | None:
    try:
        return float(value) if value else None
    except (TypeError, ValueError):
        return None


def _pay(offer: dict[str, Any]) -> Pay:
    """
    Pay, only when it is clearly yearly and has a currency.

    Every live offer seen so far had empty pay fields, so the format is not
    confirmed. Anything unexpected is ignored rather than guessed at.
    """
    pay = offer.get("salary") or {}
    if str(pay.get("period")).lower() not in YEARLY or not pay.get("currency"):
        return Pay()
    low, high = _amount(pay.get("min")), _amount(pay.get("max"))
    given = [amount for amount in (low, high) if amount is not None]
    if given != sorted(given) or not all(MIN_SALARY <= a <= MAX_SALARY for a in given):
        return Pay()
    return Pay(low, high, str(pay["currency"]).upper())


def _place(office: dict[str, Any], remote: bool) -> Place:
    text = office.get("city") or office.get("location") or ("Remote" if remote else "")
    return Place(text, office.get("country_code") or office.get("country"))


def _work_model(offer: dict[str, Any]) -> str:
    # Hybrid first: an offer can be flagged as both hybrid and remote.
    for flag, mode in (("hybrid", "hybrid"), ("remote", "remote"), ("on_site", "onsite")):
        if offer.get(flag) is True:
            return mode
    return "unknown"


def parse(offer: dict[str, Any], board: Board) -> RawJob | None:
    title = offer["title"].strip()
    if offer.get("status", "published") != "published":
        return None
    offices = [offer, *(offer.get("locations") or [])]
    location = uk_location(_place(o, offer.get("remote") is True) for o in offices)
    if location is None or not is_ai_ml_title(title):
        return None
    text = f"{offer.get('description') or ''}\n{offer.get('requirements') or ''}"
    return build(
        board,
        job_id=f"rc_{offer['id']}",
        title=title,
        location=location,
        description=visible_text(text),
        url=offer["careers_url"],
        work_model=_work_model(offer),
        posted=iso_date(offer.get("published_at")),
        pay=_pay(offer),
        raw_pay=offer.get("salary"),
    )
