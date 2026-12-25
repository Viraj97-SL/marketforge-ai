"""The skills that every published figure may count."""

from __future__ import annotations


def found_skills(is_sqlite: bool) -> str:
    """
    A subquery to use in place of the job_skills table. Give it an alias.

    Until December 2026 the worker stored a fixed list of skills by role for adverts
    with a very short text (extraction_method 'role_inference'). Those rows are
    guesses. No advert named the skill, so no figure may count them.
    """
    table = "job_skills" if is_sqlite else "market.job_skills"
    return f"(SELECT * FROM {table} WHERE extraction_method <> 'role_inference')"
