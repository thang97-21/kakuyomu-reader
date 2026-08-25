"""Deterministic (non-LLM) publisher/imprint label translation.

`publication.label` isn't free text the way a book's catchphrase or blurb
is — Kakuyomu returns it as a clean value off a small, finite, real-world
set: KADOKAWA's own imprint roster (角川スニーカー文庫, 電撃文庫, MF文庫J, and so
on). Same shape title_format.py already exploits for chapter/episode
numbering — a fixed, machine-readable convention on the Kakuyomu side means
a plain lookup, not a model call, is both cheaper and more consistent than
asking DeepSeek to re-derive the same romanization every time.

kadokawa_labels.json is the researched table this reads from: pulled from
KADOKAWA's own official label directory (kadokawa.co.jp/label-list/), each
entry cross-checked against Wikipedia / community-standard romanization and
tagged with a confidence level (verified / attested / best-effort) for how
independently that English name is actually confirmed. Only 角川スニーカー文庫
is checked against a real live Kakuyomu scrape; the rest are KADOKAWA's own
Japanese string paired with its best-attested English name. This module
does not use the confidence tag at lookup time — an uncertain-but-present
entry still returns its English name — the tag is there so a future editor
of the JSON knows which entries are still owed a second confirmation, not
so this code can hedge.

No network calls, no model — pure string handling, mirroring
title_format.py's own contract: an unmatched label returns None (not the
raw string), the same "no badge beats a misleading one" posture the rest of
this app already uses. Guessing a translation for a label outside the
verified table would be worse than just leaving it in Japanese.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_LABELS_PATH = Path(__file__).resolve().parent / "kadokawa_labels.json"
_RAW: dict[str, Any] = json.loads(_LABELS_PATH.read_text(encoding="utf-8"))
# Everything except the leading underscore-prefixed metadata keys
# (_source, _confidence, _live_confirmed, _scope) is a label entry.
_LABELS: dict[str, str] = {key: value["en"] for key, value in _RAW.items() if not key.startswith("_")}


def format_label(raw: str | None) -> str | None:
    """角川スニーカー文庫 -> "Kadokawa Sneaker Bunko" via KADOKAWA's own label
    roster (kadokawa_labels.json). Falls back to None, not the raw string,
    on no match — an unknown label sitting silently unrendered is honest; a
    guessed translation for something outside the researched table isn't."""
    if not raw:
        return None
    exact = _LABELS.get(raw)
    if exact:
        return exact
    # Minor formatting drift (stray leading/trailing whitespace) is the only
    # thing worth retrying — these are exact machine-generated strings off
    # a finite set, not free text, so there's no fuzzy-matching case to
    # handle beyond that.
    return _LABELS.get(raw.strip())
