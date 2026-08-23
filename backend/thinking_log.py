"""Small, dependency-free MTLS-compatible thinking-log writer.

Reasoning is never mixed into translated Markdown.  When explicitly requested,
the caller may archive provider-returned reasoning in a UTF-8 Markdown file;
the toggle changes retention only, never the model request or translation text.
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path


def write_thinking_log(
    *,
    output_dir: Path,
    episode_id: str,
    model: str,
    api_thinking: str | None,
) -> Path | None:
    """Write ``THINKING/<episode>_THINKING.md`` only when reasoning exists.

    This mirrors the useful MTLS artifact contract: heading, identity metadata,
    UTC timestamp, then a clearly labelled reasoning-content section.  It never
    fabricates a file for an empty or unavailable provider reasoning channel.
    """
    reasoning = (api_thinking or "").strip()
    if not reasoning:
        return None
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{episode_id}_THINKING.md"
    header = (
        f"# Thinking Process — {episode_id}\n\n"
        f"- **Episode:** {episode_id}\n"
        f"- **Model:** {model}\n"
        "- **Target language:** en\n"
        f"- **Timestamp:** {datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}\n\n"
        f"## {model}'s Translation Reasoning\n\n"
        "## API reasoning (reasoning_content)\n\n"
    )
    path.write_text(header + reasoning + "\n", encoding="utf-8")
    return path
