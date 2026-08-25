"""Render translator Markdown into a small, safe HTML vocabulary for the reader."""
from __future__ import annotations

from bs4 import BeautifulSoup

try:
    import markdown as markdown_lib
except ImportError as exc:  # pragma: no cover - deployment dependency guard
    raise RuntimeError("Markdown rendering requires the Markdown package") from exc


_ALLOWED_TAGS = {
    "a", "blockquote", "br", "code", "del", "em", "h1", "h2", "h3", "h4", "h5", "h6",
    "hr", "li", "ol", "p", "pre", "strong", "table", "tbody", "td", "th", "thead", "tr", "ul",
}
_ALLOWED_ATTRIBUTES = {
    "a": {"href", "title"},
    "code": {"class"},
}


def _safe_href(value: str) -> bool:
    value = value.strip()
    return not value.startswith("//") and value.startswith(("https://", "http://", "mailto:", "/", "#"))


def render_markdown(source: str) -> str:
    """Convert Markdown and discard raw HTML/unsafe links before it reaches ``innerHTML``."""
    rendered = markdown_lib.markdown(source, extensions=["extra", "sane_lists"], output_format="html")
    soup = BeautifulSoup(rendered, "html.parser")
    for element in list(soup.find_all(True)):
        if element.name in {"script", "style", "iframe", "object", "embed", "form", "input"}:
            element.decompose()
            continue
        if element.name not in _ALLOWED_TAGS:
            element.unwrap()
            continue
        allowed = _ALLOWED_ATTRIBUTES.get(element.name, set())
        for attribute in list(element.attrs):
            if attribute not in allowed or attribute.startswith("on"):
                del element.attrs[attribute]
        if element.name == "a" and (not element.get("href") or not _safe_href(element["href"])):
            del element.attrs["href"]
        if element.name == "a":
            element.attrs["rel"] = "nofollow noopener noreferrer"
            element.attrs["target"] = "_blank"
    return "".join(str(node) for node in soup.contents)
