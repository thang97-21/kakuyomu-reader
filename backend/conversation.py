"""Persistent, cache-aware per-series conversation state for the reader.

DeepSeek's Anthropic-compatible endpoint is stateless.  This module restores
the MTLS Phase-2 request shape without replaying prior Japanese episodes as
new translation targets, which is how a model gets distracted into translating
the same chapter twice.  State is supplied by ``Storage`` so Lambda instances
remain disposable.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any


logger = logging.getLogger(__name__)

CHECKPOINT_SYSTEM = """You maintain continuity for a serialized Japanese-to-English
translation. Compress the supplied already-translated episodes into concise XML.
Retain plot state, relationships, unresolved threads, exact names and terms,
voice/POV decisions, callbacks, and established translation decisions. Do not
translate source text. Return only <reader_continuity_checkpoint>...</reader_continuity_checkpoint>."""


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _estimate_tokens(value: Any) -> int:
    return max(1, len(json.dumps(value, ensure_ascii=False, separators=(",", ":"))) // 4)


class ReaderConversation:
    """Build and commit one ordered series conversation.

    The caller writes the accepted translation before committing this state.
    A failed model call therefore cannot poison later turns with an incomplete
    answer.  The history is append-only except for a rare checkpoint fold,
    preserving DeepSeek's stable request prefix between ordinary episodes.
    """

    SCHEMA_VERSION = "1.0"

    def __init__(
        self,
        *,
        series_id: str,
        model: str,
        endpoint: str,
        system: str,
        config: dict[str, Any],
        persisted: dict[str, Any] | None,
    ) -> None:
        self.series_id = series_id
        self.model = model
        self.endpoint = endpoint.rstrip("/")
        self.system = system
        self.config = config
        self.enabled = bool(config.get("enabled", True))
        self.recent = max(1, int(config.get("recent_verbatim_episodes", 2) or 2))
        self.context_window = max(1, int(config.get("context_window", 1_000_000) or 1_000_000))
        self.trigger_ratio = min(0.98, max(0.10, float(config.get("checkpoint_trigger_ratio", 0.85) or 0.85)))
        self.soft_notice_ratio = min(self.trigger_ratio, max(0.05, float(config.get("soft_notice_ratio", 0.60) or 0.60)))
        self.force_ratio = min(1.0, max(self.trigger_ratio, float(config.get("checkpoint_force_ratio", 0.95) or 0.95)))
        self.stuck_guard = max(0, int(config.get("checkpoint_stuck_guard_turns", 2) or 0))
        self.fail_closed = bool(config.get("fail_closed_on_checkpoint_error", True))
        self.include_exact_jp_task = bool(config.get("include_exact_jp_task", True))
        self.version = int((persisted or {}).get("version", 0) or 0)
        saved = (persisted or {}).get("state")
        self.state = self._new_state()
        if self.enabled and isinstance(saved, dict) and self._compatible(saved):
            self.state.update(saved)
        elif self.enabled and saved:
            self.state["cacheResetReason"] = "conversation_identity_changed"

    def _new_state(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.SCHEMA_VERSION,
            "seriesId": self.series_id,
            "model": self.model,
            "endpoint": self.endpoint,
            "systemHash": _hash(self.system),
            "checkpoint": None,
            "checkpointEpisodeIds": [],
            "turns": [],
            "consecutiveCheckpoints": 0,
            "cacheTelemetry": {},
            "cacheResetReason": None,
        }

    def _compatible(self, state: dict[str, Any]) -> bool:
        return (
            state.get("schemaVersion") == self.SCHEMA_VERSION
            and state.get("seriesId") == self.series_id
            and state.get("model") == self.model
            and str(state.get("endpoint", "")).rstrip("/") == self.endpoint
            and state.get("systemHash") == _hash(self.system)
            and isinstance(state.get("turns"), list)
        )

    @property
    def turns(self) -> list[dict[str, Any]]:
        return self.state["turns"]

    @property
    def represented_episode_ids(self) -> list[str]:
        return list(dict.fromkeys([
            *(str(value) for value in self.state.get("checkpointEpisodeIds", []) if value),
            *(str(turn["episodeId"]) for turn in self.turns if turn.get("episodeId")),
        ]))

    def synchronize(self, prior_episodes: list[dict[str, Any]], *, make_prompt: Any) -> None:
        """Seed/reset from canonically earlier accepted outputs when necessary.

        Reader navigation is not guaranteed chronological.  A user may open
        episode 8 before episode 2, so state is rebuilt from stored translations
        whenever its prefix is not exactly the pre-target canonical sequence.
        """
        expected = [str(item["episodeId"]) for item in prior_episodes]
        if not self.enabled or expected == self.represented_episode_ids:
            return
        old = self._new_state()
        old["cacheResetReason"] = "reseeded_from_canonical_episode_order"
        for episode in prior_episodes:
            old["turns"].append({
                "episodeId": str(episode["episodeId"]),
                "title": str(episode.get("title") or ""),
                "userPrompt": make_prompt(episode),
                "assistantResponse": str(episode["translatedText"]),
            })
        self.state = old

    def _system(self) -> str:
        checkpoint = self.state.get("checkpoint")
        if not checkpoint:
            return self.system
        return f"{self.system}\n\n<!-- READER CONTINUITY CHECKPOINT -->\n{checkpoint.strip()}"

    def history_messages(self) -> list[dict[str, str]]:
        messages: list[dict[str, str]] = []
        for turn in self.turns:
            answer = str(turn.get("assistantResponse") or "")
            if not answer:
                continue
            episode_id = str(turn.get("episodeId") or "prior")
            messages.extend((
                {"role": "user", "content": (
                    f'<prior_episode_translated episode_id="{episode_id}">'
                    "This episode is already translated. Its accepted English output follows. "
                    "Do not translate it again; translate only the final <episode_input>."
                    "</prior_episode_translated>"
                )},
                {"role": "assistant", "content": answer},
            ))
        return messages

    def prepare(self, prompt: str, *, max_output_tokens: int) -> dict[str, Any]:
        messages = self.history_messages() + [{"role": "user", "content": prompt}]
        capacity = max(1, self.context_window - max_output_tokens)
        estimated = _estimate_tokens({"system": self._system(), "messages": messages})
        trigger = int(capacity * self.trigger_ratio)
        soft_notice = int(capacity * self.soft_notice_ratio)
        if estimated > soft_notice:
            logger.info("DeepSeek conversation nearing compaction threshold for series %s: %d/%d tokens", self.series_id, estimated, capacity)
        checkpoint_required = self.enabled and len(self.turns) > self.recent and estimated > trigger
        guard_latched = self.stuck_guard > 0 and int(self.state.get("consecutiveCheckpoints", 0) or 0) >= self.stuck_guard
        checkpoint_suppressed = checkpoint_required and guard_latched and estimated <= int(capacity * self.force_ratio)
        if checkpoint_suppressed:
            checkpoint_required = False
            logger.warning("DeepSeek checkpoint guard is preserving the warmed prefix for series %s", self.series_id)
        elif not checkpoint_required and estimated <= trigger:
            # Pressure has genuinely eased; let the guard re-arm only then.
            self.state["consecutiveCheckpoints"] = 0
        return {
            "system": self._system(),
            "messages": messages,
            "estimatedInputTokens": estimated,
            "inputCapacityTokens": capacity,
            "checkpointRequired": checkpoint_required,
            "checkpointSuppressed": checkpoint_suppressed,
            "overflow": estimated > capacity,
        }

    def checkpoint_input(self) -> str:
        evicted = self.turns[:-self.recent]
        previous = str(self.state.get("checkpoint") or "").strip()
        checkpoint_prefix = f"<previous_checkpoint>\n{previous}\n</previous_checkpoint>\n" if previous else ""
        return checkpoint_prefix + "<episodes_to_compact>\n" + "\n".join(
            "<episode id=\"{id}\">\n<source>\n{source}\n</source>\n<accepted_translation>\n{answer}\n</accepted_translation>\n</episode>".format(
                id=turn["episodeId"], source=turn.get("userPrompt", ""), answer=turn.get("assistantResponse", "")
            )
            for turn in evicted
        ) + "\n</episodes_to_compact>"

    def apply_checkpoint(self, content: str) -> None:
        if "<reader_continuity_checkpoint" not in content:
            raise RuntimeError("DeepSeek checkpoint response did not return reader_continuity_checkpoint XML")
        evicted = self.turns[:-self.recent]
        self.state["checkpoint"] = content.strip()
        self.state["checkpointEpisodeIds"] = list(dict.fromkeys(
            [*self.state.get("checkpointEpisodeIds", []), *(str(turn["episodeId"]) for turn in evicted)]
        ))
        self.state["turns"] = self.turns[-self.recent:]
        self.state["consecutiveCheckpoints"] = int(self.state.get("consecutiveCheckpoints", 0) or 0) + 1
        self.state["cacheResetReason"] = "checkpoint"

    def commit(self, *, episode: dict[str, Any], prompt: str, text: str, usage: dict[str, int], caching: dict[str, Any]) -> None:
        if not self.enabled:
            return
        # Replace, don't append, an existing turn for this episode — retranslate
        # (force=True) re-commits an episode already represented in state.
        # synchronize()'s change detection compares episode-ID sets only, so a
        # content-only redo of an already-represented episode never trips a
        # rebuild; blind append would then leave two contradictory turns for
        # one episode permanently baked into every later episode's context.
        episode_id = str(episode["episodeId"])
        self.state["turns"] = [turn for turn in self.state["turns"] if str(turn.get("episodeId")) != episode_id]
        self.state["turns"].append({
            "episodeId": episode_id,
            "title": str(episode.get("title") or ""),
            "userPrompt": prompt if self.include_exact_jp_task else "",
            "assistantResponse": text,
        })
        read = int(usage.get("cache_read_tokens", 0) or 0)
        miss = int(usage.get("cache_miss_tokens", 0) or 0)
        denominator = read + miss
        hit_ratio = read / denominator if denominator else None
        telemetry = {**usage, "cacheHitRatio": hit_ratio, "representedEpisodes": self.represented_episode_ids}
        self.state["cacheTelemetry"] = telemetry
        self.state["cacheResetReason"] = None
        monitor = caching.get("cache_monitor", {}) if caching.get("enabled", True) else {}
        threshold = float(monitor.get("warn_threshold_cache_hit_ratio", 0.70) or 0.70)
        if monitor.get("enabled") and hit_ratio is not None and hit_ratio < threshold:
            logger.warning("DeepSeek cache hit ratio %.2f below configured %.2f for series %s", hit_ratio, threshold, self.series_id)
