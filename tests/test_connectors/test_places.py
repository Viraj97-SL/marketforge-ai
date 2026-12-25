"""Places as Reed and other UK boards really write them (SPEC-004)."""

from __future__ import annotations

import pytest

from marketforge.connectors.places import _POSTCODE_AREAS, city_of, is_outside_uk

ABROAD = [
    "Germany", "Spain", "USA", "Dublin", "Cork", "Ireland", "Republic of Ireland", "France",
    "Switzerland", "District of Columbia", "Helsinki", "Barcelona", "Bucharest", "Sofia",
    "Stockholm", "Kharkiv", "South Africa", "Saint-Tropez", "Warsaw", "Pisa", "Netherlands",
    "Berlin, Germany", "New York, NY", "Cambridge, Massachusetts", "London, Ontario, Canada",
    "Remote - Spain", "  germany ",
    "New York, Lincoln",  # how Adzuna places jobs in New York City
]  # fmt: skip
IN_UK = [
    "London", "UK", "United Kingdom", "Remote", "hybrid", "", None, "EC1N2NS", "Saltley",
    "Northern Ireland", "Belfast, Northern Ireland", "Boston", "Perth", "Washington",
    "Wellington", "West Midlands (Region)", "London or Berlin", "Dublin / Belfast",
    "Remote (UK or Ireland)", "Newport", "Lincoln", "Holland Park, London", "Paris Street, Exeter",
    "Wall", "Birchwood Park, Birchwood", "Indian Queens", "Corkickle", "Canada Water, London",
]  # fmt: skip


@pytest.mark.parametrize("text", ABROAD)
def test_places_abroad_are_recognised(text: str) -> None:
    assert is_outside_uk(text)
    assert city_of(text) is None


@pytest.mark.parametrize("text", IN_UK)
def test_uk_and_unknown_places_are_kept(text: str | None) -> None:
    assert not is_outside_uk(text)


@pytest.mark.parametrize(
    ("text", "city"),
    [
        ("London", "London"),
        ("london, uk", "London"),
        ("City of London", "London"),
        ("South West London", "London"),
        ("EC1N2NS", "London"),
        ("N10AA", "London"),
        ("SW1E 5LB", "London"),
        ("ig117lu", "London"),
        ("South Croydon", "London"),
        ("City of Westminster", "London"),
        ("Hybrid - London", "London"),
        ("London; Berlin", "London"),
        ("G21AL", "Glasgow"),
        ("S359XT", "Sheffield"),
        ("M43BG", "Manchester"),
        ("BT132BJ", "Belfast"),
        ("M1", "Manchester"),
        ("Saltley", "Birmingham"),
        ("Greater Manchester", "Manchester"),
        ("Newcastle Upon Tyne", "Newcastle"),
        ("City of Bristol", "Bristol"),
        ("Milton Keynes", "Milton Keynes"),
        ("Welwyn Garden City", "Welwyn Garden City"),
        ("St. Helens", "St. Helens"),
        ("Barrow-in-Furness", "Barrow-in-Furness"),
        ("Woking, Surrey", "Woking"),
        ("Woking, UK", "Woking"),
    ],
)
def test_places_count_towards_their_city(text: str, city: str) -> None:
    assert city_of(text) == city


@pytest.mark.parametrize(
    "text",
    [
        "UK", "United Kingdom", "Remote", "Remote, UK", "Hybrid", "West Midlands (Region)",
        "Cambridgeshire", "Surrey", "County Durham", "South West England", "South Yorkshire",
        "Merseyside", "North Humberside", "Yorkshire and Humberside", "East Anglia", "Essex",
        "Northern Ireland", "ZZ11AA", "", None,
    ],
)  # fmt: skip
def test_regions_and_remote_are_not_cities(text: str | None) -> None:
    assert city_of(text) is None


def test_every_mainland_postcode_area_has_a_town() -> None:
    assert len(_POSTCODE_AREAS) >= 115
