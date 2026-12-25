"""
MarketForge AI — the only place that builds a Gemini client.

Keeping construction here means a model change, a dropped parameter or cost
tracking cannot be missed at one of a dozen call sites.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from marketforge.config.settings import settings
from marketforge.utils.cost_tracker import CostTracker, CostTrackerCallback

if TYPE_CHECKING:
    from langchain_core.language_models.chat_models import BaseChatModel

Tier = Literal["fast", "deep"]


def make_llm(
    tier: Tier,
    *,
    agent_name: str,
    department: str,
    tracker: CostTracker | None = None,
    max_retries: int | None = None,
    **limits: Any,
) -> BaseChatModel:
    """
    Build a Gemini chat model with cost tracking attached.

    Gemini 3.x deprecates temperature, top_p and top_k, so none are set. When no
    tracker is given, usage goes to the one activated by use_cost_tracker().
    Extra limits such as max_output_tokens are passed to the client.
    """
    # Imported here because it is slow to load and most API requests never need it.
    from langchain_google_genai import ChatGoogleGenerativeAI

    model = settings.llm.model_for(tier)
    return ChatGoogleGenerativeAI(
        model=model,
        google_api_key=settings.llm.gemini_api_key,
        max_retries=settings.llm.max_retries if max_retries is None else max_retries,
        timeout=settings.llm.request_timeout_s,
        callbacks=[CostTrackerCallback(tracker, agent_name, department, model)],
        **limits,
    )


def response_text(message: Any) -> str:
    """
    Return the visible text of a model reply.

    Gemini 3.x replies are a list of content blocks where 2.5 returned a string.
    Thinking blocks are left out.
    """
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content.strip()
    parts = [
        block if isinstance(block, str) else block.get("text", "")
        for block in content
        if isinstance(block, str) or block.get("type") == "text"
    ]
    return "".join(parts).strip()
