"""
MarketForge AI — keep only the text a reader of a web page would see.

Adverts are read by models and shown on the site, so text that the page hides,
comments and characters without a visible form are left out before storage.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Iterator

from bs4 import BeautifulSoup
from bs4.element import NavigableString, Tag

_HIDDEN_TAGS = frozenset({"script", "style", "template", "noscript", "head", "title"})
_HIDDEN_STYLE = re.compile(
    r"(?<![\w-])(?:display:none|visibility:(?:hidden|collapse)"
    r"|opacity:(?:0+(?:\.0*)?|\.0+)%?(?![\d.])"
    r"|font-size:(?:0+(?:\.0*)?|\.0+)(?:[a-z]+|%)?(?![\w.%]))"
)
# Letters and marks that draw nothing, although Unicode does not call them format characters.
_BLANK = frozenset("\u034f\u115f\u1160\u17b4\u17b5\u2800\u3164\uffa0")
_KEPT_CONTROLS = frozenset("\n\r\t")


def _is_invisible(char: str) -> bool:
    if char in _KEPT_CONTROLS:
        return False
    if unicodedata.category(char) in ("Cf", "Cc", "Cs", "Co", "Cn"):
        return True
    # Variation selectors change the look of the character before them.
    return char in _BLANK or "\ufe00" <= char <= "\ufe0f" or "\U000e0100" <= char <= "\U000e01ef"


def remove_invisible(text: str) -> str:
    """Drop zero-width, direction, tag and other characters that cannot be seen."""
    if text.isascii() and text.isprintable():
        return text
    return "".join(char for char in text if not _is_invisible(char))


def _is_hidden(tag: Tag) -> bool:
    if tag.name in _HIDDEN_TAGS or tag.has_attr("hidden"):
        return True
    style = re.sub(r"\s+", "", str(tag.get("style") or "")).lower()
    return bool(_HIDDEN_STYLE.search(style))


def visible_strings(root: Tag) -> Iterator[str]:
    """Each piece of visible text inside an element, in page order."""
    waiting = list(reversed(root.contents))
    while waiting:
        node = waiting.pop()
        if isinstance(node, Tag):
            if not _is_hidden(node):
                waiting.extend(reversed(node.contents))
        elif type(node) is NavigableString:  # its subclasses are comments, scripts and the like
            yield remove_invisible(str(node))


def element_text(root: Tag) -> str:
    """The visible text inside an element, with a space between its parts."""
    return " ".join(visible_strings(root))


def visible_text(markup: str) -> str:
    """HTML to text. Some feeds escape their HTML once more, hence unescape first."""
    text = element_text(BeautifulSoup(html.unescape(markup or ""), "html.parser"))
    return re.sub(r"[ \t\xa0]+", " ", text).strip()
