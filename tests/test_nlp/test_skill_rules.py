"""Which words count as skills, and what a job title says (SPEC-007)."""

from __future__ import annotations

import pytest

from marketforge.agents.user_insights.wording import risky_words
from marketforge.nlp.taxonomy import (
    SKILL_TAXONOMY,
    SkillTaxonomy,
    classify_role,
    split_compound_term,
)


def _skills(text: str) -> set[str]:
    return {skill for skill, _ in SkillTaxonomy().extract(text)}


@pytest.mark.parametrize(
    "text",
    [
        "Questions? Contact Ray on the number above.",
        "Send your CV to Julia today.",
        "Our cookies let you rest assured. The rest is easy.",
        "Share on LinkedIn | Follow us on GitHub",
        "You will excel at this, spark ideas and feast on Fridays.",
        "Our Albert Dock office. A swift process.",
        "You bring stakeholder alignment.",
        "You must react quickly to changing priorities.",
        "This is the tip of the iceberg.",
        "Excel in your career with us.",
        "Kind regards, Julia",
    ],
)
def test_ordinary_words_are_not_skills(text: str) -> None:
    assert _skills(text) == set()


@pytest.mark.parametrize("terms", ["AWS/GCP", "ML/AI", "R/SAS"])
def test_a_slash_between_two_skills_splits_them(terms: str) -> None:
    assert split_compound_term(terms) == terms.split("/")


def test_an_ordinary_word_beside_a_skill_stays_ordinary() -> None:
    assert _skills("You will use Python, spark ideas and excel.") == {"Python"}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Python, Spark and Ray", {"Python", "Apache Spark", "Ray"}),
        ("Experience with Julia", {"Julia"}),
        ("We build REST APIs", {"REST API"}),
        ("Tools: Excel, Tableau, Power BI", {"Excel", "Tableau", "Power BI"}),
        ("C++20 on Linux", {"C++", "Linux"}),
        ("Spark, Airflow, Flask", {"Apache Spark", "Apache Airflow", "Flask"}),
        ("LLMs such as Claude or Gemini", {"Anthropic Claude", "Gemini"}),
        ("Data orchestration with Airflow or Prefect.", {"Apache Airflow", "Prefect"}),
        ("Helm charts", {"Helm"}),
        ("Strong Excel skills.", {"Excel"}),
        ("Rust developer wanted", {"Rust"}),
        ("ASP.NET Core and React", {".NET", "React"}),
        ("Azure OpenAI and AWS Lambda", {"Azure OpenAI", "AWS Lambda"}),
    ],
)
def test_skills_are_found(text: str, expected: set[str]) -> None:
    assert _skills(text) == expected


def test_each_skill_is_listed_once() -> None:
    names = [entry["canonical"].lower() for entry in SKILL_TAXONOMY]
    assert len(names) == len(set(names))


def test_a_term_from_the_llm_is_not_trusted_for_the_next_advert() -> None:
    taxonomy = SkillTaxonomy()
    assert taxonomy.register_dynamic("Zebracorn") == "Zebracorn"
    assert taxonomy.register_dynamic("zebra-corn") == "zebra-corn"
    assert taxonomy.register_dynamic("ZEBRACORN") == "Zebracorn"
    assert taxonomy.resolve("Zebracorn") is None


@pytest.mark.parametrize("name", ["TCP/IP", "A/B testing"])
def test_one_name_with_a_slash_stays_whole(name: str) -> None:
    assert split_compound_term(name) == [name]


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Graduate Machine Learning Engineer", ("ml_engineer", "junior")),
        ("Data Science Intern", ("data_scientist", "junior")),
        ("Internal Data Scientist", ("data_scientist", "unknown")),
        ("Mid-Level Data Engineer", ("data_engineer", "mid")),
        ("Snr NLP Engineer", ("nlp_engineer", "senior")),
        ("Chief AI Engineer", ("ai_engineer", "principal")),
        ("Lead Generation Manager", ("other", "unknown")),
        ("Product Owner, Machine Learning", ("ai_product_manager", "unknown")),
        ("CV Engineer (Autonomous Vehicles)", ("computer_vision_engineer", "unknown")),
        ("HGV CV Engineer", ("other", "unknown")),
        ("ETL Developer", ("data_engineer", "unknown")),
        ("LLM Architect", ("ai_engineer", "unknown")),
    ],
)
def test_role_and_seniority_from_the_title(title: str, expected: tuple[str, str]) -> None:
    assert classify_role(title) == expected


def test_only_whole_words_are_risky() -> None:
    assert risky_words("Leverage your language skills. Manage household data.") == []
    assert risky_words("Young candidates of any Age") == ["age", "young"]
