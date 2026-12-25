"""SPEC-004 FR-11 to FR-13: one pay rule, judged by the words next to each amount."""

from __future__ import annotations

from typing import Any

import pytest

from marketforge.models.pay import Pay, SourcePay
from marketforge.nlp.pay import read_pay, source_pay, text_pay


def amounts(words: str) -> tuple[float | None, float | None, str] | None:
    pay = text_pay(words)
    return (pay.low, pay.high, pay.currency) if pay else None


@pytest.mark.parametrize(
    "words",
    [
        # AC-12
        "Up to £500 budget for your home office",
        "£500 - £1,000 training allowance",
        "£50k life cover",
        "Competitive salary, up to £25,000 relocation",
        "raised £25 million",
        "£500 per day",
        # Other sums that adverts mention
        "",
        "Competitive salary based on experience",
        "Salary: competitive",
        "Salary up to 80k",  # no currency on the amount
        "Salary: £45 - £55",
        "Salary: £450 per day (outside IR35)",
        "Salary: £20,000 per month",
        "Day rate: £500-£600",
        "Salary £3,500 pcm",
        "Backed by $120m. Competitive salary and equity",
        "A generous salary and a £30,000 training budget",
        "Competitive salary and we recently won £50,000 at a hackathon",
        "Excellent salary, £30,000 to spend on your own research",
        "You will own a budget of £100,000 per year",
        "Our tool saves clients £50,000 per annum",
        "Salary: competitive. OTE £120,000",
        "£90k OTE",
        "£20,000 sign-on bonus",
        "£100,000 of life insurance, private medical, pension",
        "Salary sacrifice pension up to £60,000",
        "We sponsor visas where the salary is above the £41,700 threshold",
        "Referral bonus: £20k",
        "Salary £70,0…",  # cut off by the source
        "Salary £60,000 - £7…",
        "Salary: £75,000 - £60,000",
        "Salary: £60,000 - £7,000,000",
        "Salary: £5 billion of assets",
        "£60k - £80k",  # R2: nothing says that it is pay
    ],
)
def test_no_pay_is_read(words: str) -> None:
    assert text_pay(words) is None


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        # AC-13 and AC-15
        ("Salary £60,000 - £75,000 plus car allowance", (60000, 75000, "GBP")),
        ("£5k sign-on bonus and base salary £95k", (95000, 95000, "GBP")),
        (
            "Salary £60,000 per annum plus £40 per day travel allowance",
            (60000, 60000, "GBP"),
        ),
        ("Salary: £60,000-70,000", (60000, 70000, "GBP")),
        ("Join our $2bn company. Salary £70,000", (70000, 70000, "GBP")),
        ("$150k base, London", (150000, 150000, "USD")),
        # The many ways adverts write it
        ("£70,000 - £90,000 per annum", (70000, 90000, "GBP")),
        ("£45,000.00 to £55,000.00 p.a. + benefits", (45000, 55000, "GBP")),
        ("Salary: £60-75k DOE", (60000, 75000, "GBP")),
        ("Salary £60 - £75K", (60000, 75000, "GBP")),
        ("SALARY: £60k–£75k", (60000, 75000, "GBP")),
        ("Salary\n£60,000 — £70,000\nBenefits", (60000, 70000, "GBP")),
        ("Salary:&nbsp;&pound;60,000 &ndash; &pound;70,000", (60000, 70000, "GBP")),
        ("<li><strong>Salary</strong>: £60,000</li><li>£1,000 bonus</li>", (60000, 60000, "GBP")),
        ("Salary: £60 000 - £70 000", (60000, 70000, "GBP")),
        ("Salary: GBP 60,000 - 70,000", (60000, 70000, "GBP")),
        ("Compensation: 120,000 - 150,000 EUR", (120000, 150000, "EUR")),
        ("Base pay €80.000", None),  # European thousands: not guessed at
        ("Salary: €80,000", (80000, 80000, "EUR")),
        ("Salary: US$150,000", (150000, 150000, "USD")),
        ("Salary: A$150,000", (150000, 150000, "AUD")),
        ("Salary: $150k CAD", (150000, 150000, "CAD")),
        ("Salary: c. £65,000", (65000, 65000, "GBP")),
        ("a base salary of circa £65,000", (65000, 65000, "GBP")),
        ("Salary between £60,000 and £70,000", (60000, 70000, "GBP")),
        ("The salary for this role in London is £62,500", (62500, 62500, "GBP")),
        ("Salary range, depending on experience: £60k - £80k", (60000, 80000, "GBP")),
        ("Salary and benefits: £60,000", (60000, 60000, "GBP")),
        ("£85k base, £120k OTE", (85000, 85000, "GBP")),
        ("£500 budget. £55,000 a year. £50k life cover", (55000, 55000, "GBP")),
        # One end only stays one end
        ("Salary up to £80,000", (None, 80000, "GBP")),
        ("Salary from £50k", (50000, None, "GBP")),
        ("Salary: £100k+", (100000, None, "GBP")),
        # Lists that lost their line breaks
        ("Salary: £60,000 - £75,000 Bonus Pension 25 days holiday", (60000, 75000, "GBP")),
        ("Salary: £60,000 per annum 3 days per week in the office", (60000, 60000, "GBP")),
        # Pounds win when both are stated as pay
        ("Salary: $180,000 in New York. Salary: £95,000 in London", (95000, 95000, "GBP")),
    ],
)
def test_pay_is_read(words: str, expected: tuple[Any, ...] | None) -> None:
    assert amounts(words) == expected


def test_the_words_that_state_the_pay_are_kept() -> None:
    pay = text_pay("Great team! Salary £60,000 - £75,000 plus car allowance. Apply now.")
    assert pay is not None
    assert pay.basis == "advert_text"
    assert "Salary £60,000 - £75,000 plus" in (pay.evidence or "")


def test_a_long_or_hostile_text_is_read_quickly() -> None:
    import time

    started = time.perf_counter()
    for text in ("salary " * 1700, "£" * 12_000, "£1" * 6000, "£60,000 - " * 1200, "<" * 12_000):
        text_pay(text)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    ("low", "high", "currency", "expected"),
    [
        (60000, 70000, "GBP", (60000, 70000, "GBP")),
        ("60000", 70000.0, "gbp", (60000, 70000, "GBP")),
        (60000, None, "GBP", (60000, None, "GBP")),
        (0, 70000, "GBP", (None, 70000, "GBP")),
        (150000, 180000, "USD", (150000, 180000, "USD")),
        (None, None, "GBP", None),
        (0, 0, "GBP", None),
        (450, 500, "GBP", None),  # a day rate in a yearly field
        (70000, 60000, "GBP", None),
        (60000, 9_000_000, "GBP", None),
        ("a lot", True, "GBP", None),
        (float("nan"), float("inf"), "GBP", None),
        (60000, 70000, "", None),  # FR-13: never guessed
        (60000, 70000, None, None),
    ],
)
def test_source_field(low: Any, high: Any, currency: Any, expected: Any) -> None:
    pay = source_pay(SourcePay(low, high, currency))
    assert (pay and (pay.low, pay.high, pay.currency)) == expected
    assert pay is None or pay.basis == "source_field"


@pytest.mark.parametrize(
    ("flag", "basis"),
    [
        ("1", "estimated"),
        (1, "estimated"),
        (True, "estimated"),
        ("true", "estimated"),
        ("0", "source_field"),
        (0, "source_field"),
        (False, "source_field"),
        (None, "unverified"),  # the reply had no flag
        ("maybe", "unverified"),
    ],
)
def test_the_predicted_flag_decides_the_basis(flag: Any, basis: str) -> None:
    """AC-14. Adzuna's own page about the flag could not be opened, so every form is read."""
    pay = source_pay(SourcePay(52000, 61000, "GBP", {"salary_is_predicted": flag}))
    assert pay is not None
    assert pay.basis == basis


def test_stated_pay_beats_text_and_text_beats_a_guess() -> None:
    words = "Salary £70,000"
    stated, guessed = (
        SourcePay(60000, 65000, "GBP", {"salary_is_predicted": flag}) for flag in ("0", "1")
    )
    assert read_pay(stated, words) == source_pay(stated)
    assert read_pay(guessed, words) == text_pay(words)
    assert read_pay(guessed, "Great team") == source_pay(guessed)
    assert read_pay(None, words) == text_pay(words)
    assert read_pay(None, "") is None


def test_only_stated_pounds_count() -> None:
    """FR-12. Nothing uses this yet: method 2 will."""
    assert Pay(60000, 70000, "GBP", "source_field").counts
    assert Pay(60000, 70000, "GBP", "advert_text").counts
    assert not Pay(60000, 70000, "GBP", "estimated").counts
    assert not Pay(60000, 70000, "GBP", "unverified").counts
    assert not Pay(60000, 70000, "USD", "source_field").counts
