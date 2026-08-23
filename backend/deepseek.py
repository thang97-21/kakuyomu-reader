from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class DeepSeekResult:
    text: str
    usage: dict[str, int]
    thinking_content: str | None = None


class DeepSeekTranslator:
    """Anthropic Messages client using the repository's proven DeepSeek endpoint.
    Model/endpoint/timeout come from config.yaml (+ its live override), not
    env vars — the API key is the one thing that stays a secret-only env var."""

    def __init__(self, model: str, endpoint: str, http_timeout_seconds: int) -> None:
        import anthropic
        key = os.environ.get("DEEPSEEK_API_KEY")
        if not key:
            raise RuntimeError("DEEPSEEK_API_KEY is not configured")
        self.model = model
        self.client = anthropic.Anthropic(api_key=key, base_url=endpoint, timeout=http_timeout_seconds, max_retries=0)

    @staticmethod
    def _usage(response: Any) -> dict[str, int]:
        usage = getattr(response, "usage", None)
        raw_input = int(getattr(usage, "input_tokens", 0) or 0)
        read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
        write = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        if read or write:
            return {"input_tokens": raw_input + read + write, "output_tokens": int(getattr(usage, "output_tokens", 0) or 0), "cache_read_tokens": read, "cache_write_tokens": write, "cache_miss_tokens": raw_input}
        openai_read = int(getattr(usage, "prompt_cache_hit_tokens", 0) or 0)
        return {"input_tokens": raw_input, "output_tokens": int(getattr(usage, "output_tokens", 0) or 0), "cache_read_tokens": openai_read, "cache_write_tokens": 0, "cache_miss_tokens": max(0, raw_input - openai_read)}

    def complete(
        self,
        system: str,
        messages: list[dict[str, str]],
        *,
        max_output_tokens: int,
        top_p: float,
        thinking: dict[str, Any] | None = None,
    ) -> DeepSeekResult:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_output_tokens,
            "system": system,
            "messages": messages,
        }
        if thinking and thinking.get("enabled"):
            # DeepSeek's Anthropic-format endpoint rejects an explicit top_p
            # alongside thinking — omit it entirely in that case, same
            # constraint the main pipeline's config.yaml documents.
            kwargs["thinking"] = {"type": "enabled", "budget_tokens": thinking.get("budget_tokens", 32000)}
        else:
            # Omitting `thinking` entirely does NOT disable it — DeepSeek's v4
            # models reason by default and will burn the whole max_tokens
            # budget on an invisible thinking block, leaving no room for the
            # actual translation (confirmed live: stop_reason="max_tokens",
            # a single thinking-type content block, zero text). Disable it
            # explicitly.
            kwargs["thinking"] = {"type": "disabled"}
            kwargs["top_p"] = top_p
        response = self.client.messages.create(**kwargs)
        text = "".join(block.text for block in response.content if getattr(block, "type", "") == "text")
        thinking_parts: list[str] = []
        for block in response.content:
            block_type = getattr(block, "type", "")
            if block_type == "thinking":
                value = str(getattr(block, "thinking", "") or "").strip()
                if value:
                    thinking_parts.append(value)
            elif block_type == "redacted_thinking":
                # Preserve the provider's redaction receipt without inventing
                # hidden content. MTLS treats this as a visible log marker too.
                thinking_parts.append("[REDACTED_THINKING_BLOCK]")
        if not text.strip():
            raise RuntimeError("DeepSeek returned no text content")
        return DeepSeekResult(text=text.strip(), usage=self._usage(response), thinking_content="\n\n".join(thinking_parts) or None)

    def translate(self, system: str, prompt: str, **kwargs: Any) -> str:
        """Compatibility shim for callers that genuinely need one turn."""
        return self.complete(system, [{"role": "user", "content": prompt}], **kwargs).text
