"""Shared fixtures for the evaluation tests."""

import os

import pytest


@pytest.fixture(scope="session")
def spacy_model() -> None:
    """The second gate returns nothing without its model, which would change every score."""
    import spacy.util

    if spacy.util.is_package("en_core_web_sm"):
        return
    message = "en_core_web_sm is missing: python -m spacy download en_core_web_sm"
    if os.environ.get("CI"):
        pytest.fail(message)  # a skipped floor would look like a passed one
    pytest.skip(message)
