"""Shared LLM access. Build clients with make_llm(), read replies with response_text()."""

from marketforge.llm.factory import make_llm, response_text

__all__ = ["make_llm", "response_text"]
