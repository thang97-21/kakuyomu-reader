from __future__ import annotations

import json
import logging
import os
import re
import secrets
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from typing import Annotated, Any
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field, field_validator

try:  # Lambda deploys backend/ as the package root.
    from config import deep_merge, effective_config
    from conversation import CHECKPOINT_SYSTEM, ReaderConversation
    from deepseek import DeepSeekTranslator
    from prompts import episode_user_prompt
    from markdown_renderer import render_markdown
    from storage import AWSStorage, ConversationConflict, MemoryStorage, Storage
    from thinking_log import write_thinking_log
    from title_format import format_chapter_title, format_episode_title
    from translation_queue import enqueue_translation
except ModuleNotFoundError:  # Repository-root tests retain normal package imports.
    from backend.config import deep_merge, effective_config
    from backend.conversation import CHECKPOINT_SYSTEM, ReaderConversation
    from backend.deepseek import DeepSeekTranslator
    from backend.prompts import episode_user_prompt
    from backend.markdown_renderer import render_markdown
    from backend.storage import AWSStorage, ConversationConflict, MemoryStorage, Storage
    from backend.thinking_log import write_thinking_log
    from backend.title_format import format_chapter_title, format_episode_title
    from backend.translation_queue import enqueue_translation

try:  # Lambda deploys backend/ as the package root.
    from kakuyomu_scraper import discover_series, fetch, sleep_between_requests
except ModuleNotFoundError:  # Repository-root tests retain normal package imports.
    from backend.kakuyomu_scraper import discover_series, fetch, sleep_between_requests

ROOT = Path(__file__).resolve().parents[1]
EPISODE_PROMPT = (ROOT / "reference" / "translation_instruction.md").read_text(encoding="utf-8")
METADATA_PROMPT = (ROOT / "src" / "Deepseek" / "prompt" / "metadata_prompt_deepseek_en.xml").read_text(encoding="utf-8")
PUBLICATION_PROMPT = (ROOT / "src" / "Deepseek" / "prompt" / "publication_prompt_deepseek_en.xml").read_text(encoding="utf-8")
WORK_URL = re.compile(r"^https://kakuyomu\.jp/works/(?P<id>\d+)/?$")
logger = logging.getLogger(__name__)

app = FastAPI(title="Kakuyomu Reader API", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["https://kakuyomu.jp"], allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"], allow_headers=["Authorization", "Content-Type"])


def build_storage() -> Storage:
    return MemoryStorage() if os.environ.get("READER_STORAGE", "aws").lower() == "memory" else AWSStorage()


app.state.storage = build_storage() if os.environ.get("READER_DYNAMODB_TABLE") or os.environ.get("READER_STORAGE") == "memory" else None


def get_storage() -> Storage:
    if app.state.storage is None:
        raise HTTPException(status_code=503, detail="Storage is not configured")
    return app.state.storage


def require_ingestion(authorization: Annotated[str | None, Header()] = None) -> None:
    expected = os.environ.get("INGEST_BEARER_TOKEN")
    if not expected or not authorization or not authorization.startswith("Bearer ") or not secrets.compare_digest(authorization.removeprefix("Bearer "), expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid ingestion credential")


def interactive_user(request: Request) -> str:
    if os.environ.get("REQUIRE_INTERACTIVE_AUTH", "true").lower() != "true":
        return "local-dev"
    claims = request.scope.get("aws.event", {}).get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    user_id = str(claims.get("sub") or "")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Sign in through Amazon Cognito")
    return user_id


class SeriesCreate(BaseModel):
    url: str
class MetadataInput(BaseModel):
    titleRaw: str = Field(min_length=1, max_length=1000)
    authorRaw: str = Field(default="", max_length=1000)
    synopsisRaw: str = Field(default="", max_length=20000)
class MetadataEdit(BaseModel):
    titleEn: str = Field(min_length=1, max_length=1000)
    authorEn: str = Field(default="", max_length=1000)
    synopsisEn: str = Field(default="", max_length=20000)
class EpisodeInput(BaseModel):
    seriesId: str
    episodeId: str
    order: int = Field(ge=1)
    title: str
    chapterRaw: str | None = None
    publishedAt: str | None = None
    rawText: str = Field(min_length=1, max_length=1_000_000)
class ProgressInput(BaseModel):
    lastReadEpisodeId: str
class TranslationEdit(BaseModel):
    translatedText: str = Field(min_length=1, max_length=1_000_000)
class ThinkingOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    budget_tokens: int | None = Field(default=None, ge=1024, le=128000)
class CallConfigOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_output_tokens: int | None = Field(default=None, ge=256, le=384000)
    top_p: float | None = Field(default=None, ge=0.0, le=1.0)
    thinking: ThinkingOverride | None = None
class AutoTranslateOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    # Upper-bounded at 5, matching the batch size this was actually designed and
    # discussed against: worst case ~30s/episode against a 120s Lambda timeout
    # leaves a batch that can time out mid-run at the high end. That's harmless
    # (each episode's translation is saved before the next one starts, so a
    # timeout just means fewer than batch_size land this invocation — the next
    # scheduled run picks up where it left off) but there's no reason to let the
    # knob invite a worse version of the same event.
    batch_size: int | None = Field(default=None, ge=1, le=5)
class IngestSyncOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    batch_size: int | None = Field(default=None, ge=1, le=20)
    crawl_delay_seconds: float | None = Field(default=None, ge=2.0, le=30.0)
    # Floor matches kakuyomu_scraper.CRAWL_DELAY_SECONDS's own reasoning —
    # the Settings screen can slow this down, never speed it past the
    # courteous default.
class ConfigOverride(BaseModel):
    """PATCH /api/config's allowlist. Deliberately excludes endpoint/api_key_env/
    http_timeout_seconds and either prompt path — those are deploy-time config,
    not knobs; extra='forbid' on every nested model rejects anything else."""
    model_config = ConfigDict(extra="forbid")
    model: str | None = None
    episode_translation: CallConfigOverride | None = None
    metadata_translation: CallConfigOverride | None = None
    auto_translate: AutoTranslateOverride | None = None
    ingest_sync: IngestSyncOverride | None = None

    @field_validator("model")
    @classmethod
    def _known_model(cls, value: str | None) -> str | None:
        if value is not None and value not in {"deepseek-v4-flash", "deepseek-v4-pro"}:
            raise ValueError("model must be deepseek-v4-flash or deepseek-v4-pro")
        return value


def translator(deepseek_config: dict[str, Any]) -> DeepSeekTranslator:
    return DeepSeekTranslator(
        model=deepseek_config["model"],
        endpoint=deepseek_config["endpoint"],
        http_timeout_seconds=deepseek_config["http_timeout_seconds"],
    )


def _thinking_log_directory(config: dict[str, Any]) -> Path | None:
    """Resolve debug-only reasoning storage without letting it enter Storage.

    Lambda's writable filesystem is limited to /tmp and is intentionally
    ephemeral. A developer may override the local destination with
    READER_THINKING_LOG_DIR for a one-off diagnostic run; it does not alter
    model behavior or the persisted reader config.
    """
    logging_config = config.get("thinking_log", {})
    if not logging_config.get("enabled", False):
        return None
    configured = Path(os.environ.get("READER_THINKING_LOG_DIR") or logging_config.get("output_dir", "THINKING"))
    if configured.is_absolute():
        return configured
    return (Path("/tmp") if os.environ.get("AWS_LAMBDA_FUNCTION_NAME") else ROOT) / configured


def _archive_thinking_log(config: dict[str, Any], *, series_id: str, episode_id: str, thinking: str | None) -> None:
    output_dir = _thinking_log_directory(config)
    if output_dir is None:
        return
    # IDs originate in a URL, but still do not hand filesystem path parsing a
    # reason to become creative.
    safe_id = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{series_id}_{episode_id}")
    try:
        write_thinking_log(
            output_dir=output_dir,
            episode_id=safe_id,
            model=config["deepseek"]["model"],
            api_thinking=thinking,
        )
    except OSError:
        # Debug retention must never turn a successful paid translation into a
        # failed reader request merely because a local disk filled up.
        logger.warning("Could not write debug-only DeepSeek thinking log for episode %s", safe_id, exc_info=True)


@app.get("/api/health")
def health(_: str = Depends(interactive_user)) -> dict[str, bool]:
    return {"ok": True}

@app.get("/api/series")
def list_series(user: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    # One get_progress per series here beats the alternative of the library
    # page firing its own N follow-up requests for "continue reading" — same
    # number of Storage reads either way, one HTTP round trip instead of N.
    series = store.list_series()
    for item in series:
        progress = store.get_progress(user, item["id"])
        item["lastReadEpisodeId"] = progress["lastReadEpisodeId"] if progress else None
        # Computed fresh on every read, not stored — same self-healing posture
        # as normalize_series_index's chapter rebuild. synopsisEn was always
        # plain prose with real paragraph breaks; it was just never rendered
        # as anything but one flat escaped <p>, so this fixes every existing
        # series immediately, no re-translation or migration required.
        item["synopsisHtml"] = render_markdown(item.get("synopsisEn") or "")
    return {"series": series}

@app.get("/api/ingest/series/{series_id}")
def ingest_series_status(series_id: str, _: None = Depends(require_ingestion), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    """Bearer-only tracked-state check for the userscript's own use before it
    walks a series' TOC. GET /api/series is Cognito-only via the /api/{proxy+}
    catch-all — the userscript never has a session, only the bearer token, so
    it needs a distinct route here exactly like the POST ingestion routes."""
    series = store.get_series(series_id)
    return {"tracked": series is not None, "knownEpisodeIds": series.get("knownEpisodeIds", []) if series else []}

def _create_series(url: str, store: Storage) -> dict[str, Any]:
    match = WORK_URL.fullmatch(url.strip())
    if not match:
        raise HTTPException(status_code=422, detail="Expected a canonical https://kakuyomu.jp/works/{id} URL")
    return store.add_series({
        "id": match.group("id"), "platform": "kakuyomu", "status": "pending",
        "titleEn": "", "authorEn": "", "synopsisEn": "",
        "createdAt": datetime.now(UTC).isoformat(),
    })

@app.post("/api/series")
def add_series(body: SeriesCreate, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    """Signed-in SPA path. Reaches ReaderFunction via the /api/{proxy+} catch-all,
    which carries the API Gateway-verified Cognito JWT interactive_user() needs."""
    return _create_series(body.url, store)

@app.delete("/api/series/{series_id}")
def delete_series(series_id: str, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, bool]:
    """Untrack a series — its episodes, translations, and conversation state
    go with it (Storage.delete_series). There was no way to do this at all
    before; a stuck or duplicate-tracked series had to be lived with."""
    if not store.get_series(series_id):
        raise HTTPException(status_code=404, detail="Series not found")
    store.delete_series(series_id)
    return {"ok": True}

@app.post("/api/series/{series_id}/sync")
def sync_series_now(series_id: str, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    """The scheduled sweep (sync_handler.py) only runs on its own interval —
    this is the same per-series work, on demand, so "why won't it check now"
    has an answer other than "wait for the next tick"."""
    series = store.get_series(series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    try:  # Lambda deploys backend/ as the package root.
        from sync_handler import sync_one_series
    except ModuleNotFoundError:  # Repository-root tests retain normal package imports.
        from backend.sync_handler import sync_one_series
    config = effective_config(store.get_config())
    return sync_one_series(series, store, batch_size=config["ingest_sync"]["batch_size"])

@app.post("/api/series/{series_id}/translate-remaining")
def translate_remaining(series_id: str, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, int]:
    """Same enqueue_translation as opening one episode, just looped over the
    series' whole untranslated backlog. Safe to fire all at once: the queue
    is a FIFO keyed by seriesId (translation_queue.py), so the worker still
    processes this series in order — which _translate_episode's prior-episode
    context depends on — instead of racing itself."""
    if not store.get_series(series_id):
        raise HTTPException(status_code=404, detail="Series not found")
    queued = 0
    for summary in store.list_episodes(series_id):
        episode_id = summary["episodeId"]
        if store.has_translation(series_id, episode_id):
            continue
        try:
            enqueue_translation(store, series_id, episode_id, force=False)
            queued += 1
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception:
            logger.exception("Bulk translate failed to queue %s/%s", series_id, episode_id)
    return {"queued": queued}

@app.post("/api/ingest/series")
def ingest_series(body: SeriesCreate, _: None = Depends(require_ingestion), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    """Userscript's '+ Track in reader' button. Bearer-only, same as every other
    ingestion route — the old shared /api/series path could never actually give
    this caller *or* the SPA a working auth check simultaneously, since API
    Gateway's per-route Auth is all-or-nothing and this route had it off."""
    return _create_series(body.url, store)

@app.post("/api/series/{series_id}/metadata")
def save_metadata(series_id: str, body: MetadataInput, _: None = Depends(require_ingestion), store: Storage = Depends(get_storage)) -> dict[str, bool]:
    return _save_metadata(series_id, body.titleRaw, body.authorRaw, body.synopsisRaw, store)

def _save_metadata(series_id: str, title_raw: str, author_raw: str, synopsis_raw: str, store: Storage) -> dict[str, bool]:
    """Shared by the interactive ingestion route above and the scheduled sync
    Lambda (backend/sync_handler.py) — same DeepSeek call and validation
    either way, the only difference is who scraped titleRaw/authorRaw/synopsisRaw."""
    if not store.get_series(series_id):
        raise HTTPException(status_code=404, detail="Series not found")
    config = effective_config(store.get_config())
    call_config = config["metadata_translation"]
    prompt = f"<series_metadata>\n<title>{title_raw}</title>\n<author>{author_raw}</author>\n<synopsis>{synopsis_raw}</synopsis>\n</series_metadata>"
    try:
        result = json.loads(translator(config["deepseek"]).translate(
            METADATA_PROMPT, prompt,
            max_output_tokens=call_config["max_output_tokens"],
            top_p=call_config["top_p"],
            thinking=call_config["thinking"],
        ))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=502, detail="Metadata translator returned invalid JSON") from exc
    if not all(isinstance(result.get(key), str) for key in ("titleEn", "authorEn", "synopsisEn")):
        raise HTTPException(status_code=502, detail="Metadata translator returned an invalid shape")
    store.update_series_metadata(series_id, {
        **result,
        "titleRaw": title_raw,
        "authorRaw": author_raw,
        "synopsisRaw": synopsis_raw,
        "updatedAt": datetime.now(UTC).isoformat(),
    })
    return {"ok": True}

@app.post("/api/series/{series_id}/metadata/refresh")
def refresh_metadata(series_id: str, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, bool]:
    """The manual override for the gate in sync_handler.py's
    _refresh_metadata_if_changed: after a series' first sync, this button is
    the only way titleEn/authorEn/synopsisEn ever get retranslated. Re-fetches
    the live landing page rather than trusting whatever's already stored, so
    a genuinely stale scrape gets fixed too, not just a re-run of old data."""
    series = store.get_series(series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    try:
        landing_html = fetch(f"https://kakuyomu.jp/works/{series_id}")
    except Exception as exc:
        raise HTTPException(status_code=502, detail="Could not reach Kakuyomu") from exc
    finally:
        sleep_between_requests()
    discovered = discover_series(series_id, landing_html)
    if discovered is None:
        raise HTTPException(status_code=502, detail="Kakuyomu page discovery failed")
    if not discovered["titleRaw"]:
        raise HTTPException(status_code=502, detail="Kakuyomu returned empty series metadata")
    return _save_metadata(series_id, discovered["titleRaw"], discovered["authorRaw"], discovered["synopsisRaw"], store)

@app.patch("/api/series/{series_id}/metadata")
def edit_metadata(series_id: str, body: MetadataEdit, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, bool]:
    """Manual override, no DeepSeek call — same shape as edit_translation's
    hand-correction of an episode. A third path alongside the automatic
    first-sync translation and the /metadata/refresh re-scrape-and-retranslate
    button: when neither produced the right English text, fix it directly."""
    if not store.get_series(series_id):
        raise HTTPException(status_code=404, detail="Series not found")
    store.update_series_metadata(series_id, {
        "titleEn": body.titleEn,
        "authorEn": body.authorEn,
        "synopsisEn": body.synopsisEn,
        "updatedAt": datetime.now(UTC).isoformat(),
    })
    return {"ok": True}

@app.post("/api/series/{series_id}/publication/translate")
def translate_publication(series_id: str, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, bool]:
    return _save_publication_translation(series_id, store)

def _save_publication_translation(series_id: str, store: Storage) -> dict[str, bool]:
    series = store.get_series(series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    publication = series.get("publication")
    if not publication:
        raise HTTPException(status_code=404, detail="No publication recorded for this series")

    config = effective_config(store.get_config())
    call_config = config["metadata_translation"]
    # titleEn is already set here whenever sync_handler.py's byte-for-byte
    # comparison found the book's raw title identical to the web novel's own
    # — in that case it's the reused canon titleEn, not a gap, and asking
    # DeepSeek to re-derive it would risk a rendering that quietly drifts
    # from the series' actual canonical title. Only ask for a title when this
    # book was never eligible for that reuse in the first place.
    needs_title = not publication.get("titleEn")
    title_field = f"<title>{publication['titleRaw']}</title>\n" if needs_title else ""
    prompt = f"<book_publication>\n{title_field}<catchphrase>{publication['catchphraseRaw']}</catchphrase>\n<introduction>{publication['introductionRaw']}</introduction>\n</book_publication>"
    try:
        result = json.loads(translator(config["deepseek"]).translate(
            PUBLICATION_PROMPT, prompt,
            max_output_tokens=call_config["max_output_tokens"],
            top_p=call_config["top_p"],
            thinking=call_config["thinking"],
        ))
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=502, detail="Publication translator returned invalid JSON") from exc
    expected_keys = ("titleEn", "catchphraseEn", "introductionEn") if needs_title else ("catchphraseEn", "introductionEn")
    if not isinstance(result, dict) or not all(isinstance(result.get(key), str) for key in expected_keys):
        raise HTTPException(status_code=502, detail="Publication translator returned an invalid shape")
    if not needs_title:
        result.pop("titleEn", None)  # never overwrite a reused canon title
    store.update_series_publication(series_id, {**publication, **result, "updatedAt": datetime.now(UTC).isoformat()})
    return {"ok": True}

@app.post("/api/episodes")
def save_episode(body: EpisodeInput, _: None = Depends(require_ingestion), store: Storage = Depends(get_storage)) -> dict[str, bool]:
    if not store.get_series(body.seriesId):
        raise HTTPException(status_code=404, detail="Series not found")
    store.save_episode(body.model_dump())
    return {"ok": True}

@app.get("/api/series/{series_id}/episodes")
def list_episodes(series_id: str, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, list[dict[str, Any]]]:
    if not store.get_series(series_id):
        raise HTTPException(status_code=404, detail="Series not found")
    episodes = []
    for episode in store.list_episodes(series_id):
        full = store.get_episode(series_id, episode["episodeId"]) or {}
        translated_text = full.get("translatedText")
        row = {key: episode.get(key) for key in ("episodeId", "order", "chapterRaw", "publishedAt")}
        # Same normalization normalize_series_index applies when it builds
        # the chapter cards — the frontend joins episodes to a chapter by
        # this id, so it has to match or a merged "Chapter 4" card would
        # still only show half its episodes when opened.
        row["chapterId"] = format_chapter_title(row["chapterRaw"]) if row["chapterRaw"] else None
        row["title"] = format_episode_title(episode["title"], _extract_h2(translated_text) if translated_text else None)
        row["translated"] = bool(translated_text)
        episodes.append(row)
    return {"episodes": episodes}

@app.get("/api/episodes/{series_id}/{episode_id}")
def get_episode(series_id: str, episode_id: str, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    episode = store.get_episode(series_id, episode_id)
    if not episode:
        raise HTTPException(status_code=404, detail="Episode not found")
    translated = episode.get("translatedText")
    # Same formatting list_episodes applies per row — the reader polls this
    # route while a translation is in flight and uses the response as the
    # episode's new canonical state, so without this the cached episode list
    # keeps showing the pre-translation raw title until a hard reload.
    title = format_episode_title(episode.get("title"), _extract_h2(translated) if translated else None)
    return {"rawText": episode["rawText"], "translatedText": translated, "translatedHtml": episode.get("translatedHtml") or (render_markdown(translated) if translated else None), "title": title}

@app.patch("/api/episodes/{series_id}/{episode_id}")
def edit_translation(series_id: str, episode_id: str, body: TranslationEdit, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    episode = store.get_episode(series_id, episode_id)
    if not episode:
        raise HTTPException(status_code=404, detail="Episode not found")
    html = render_markdown(body.translatedText)
    store.save_translation(series_id, episode_id, body.translatedText, html)
    # A hand edit changes canon. Drop the warmed transcript so the next
    # translation rebuilds its prior-episode prefix from the edited output.
    store.reset_conversation(series_id)
    title = format_episode_title(episode.get("title", episode_id), _extract_h2(body.translatedText))
    return {"translatedText": body.translatedText, "translatedHtml": html, "title": title}

@app.get("/api/episodes/{series_id}/{episode_id}/translation")
def get_translation_status(series_id: str, episode_id: str, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    episode = store.get_episode(series_id, episode_id)
    if not episode:
        raise HTTPException(status_code=404, detail="Episode not found")
    if episode.get("translatedText"):
        return {"status": "completed"}
    return store.get_translation_job(series_id, episode_id) or {"status": "idle"}

@app.post("/api/episodes/{series_id}/{episode_id}/translate", status_code=status.HTTP_202_ACCEPTED)
def translate_episode(series_id: str, episode_id: str, force: bool = Query(False), _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    episode = store.get_episode(series_id, episode_id)
    if not episode:
        raise HTTPException(status_code=404, detail="Episode not found")
    if episode.get("translatedText") and not force:
        return {"status": "completed"}
    try:
        return enqueue_translation(store, series_id, episode_id, force=force)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

def _translate_episode(series_id: str, episode_id: str, store: Storage, *, force: bool = False) -> dict[str, str]:
    """Shared by the SQS worker and the optional background sweep queue.

    The only route allowed to call this directly is a background worker; API
    Gateway requests only enqueue work and poll the durable result."""
    episode = store.get_episode(series_id, episode_id)
    if not episode:
        raise HTTPException(status_code=404, detail="Episode not found")
    if episode.get("translatedText") and not force:
        text = episode["translatedText"]
        return {"translatedText": text, "translatedHtml": episode.get("translatedHtml") or render_markdown(text)}
    series = store.get_series(series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    config = effective_config(store.get_config())
    call_config = config["episode_translation"]
    model_config = config["deepseek"]
    make_prompt = lambda item: episode_user_prompt(series, item)
    prior = [
        item for item in (store.get_episode(series_id, row["episodeId"]) for row in store.list_episodes(series_id))
        if item and item["order"] < episode["order"] and item.get("translatedText")
    ]
    conversation = ReaderConversation(
        series_id=series_id, model=model_config["model"], endpoint=model_config["endpoint"], system=EPISODE_PROMPT,
        config=model_config.get("conversation", {}), persisted=store.get_conversation(series_id),
    )
    conversation.synchronize(prior, make_prompt=make_prompt)
    prompt = make_prompt(episode)
    request = conversation.prepare(prompt, max_output_tokens=call_config["max_output_tokens"])
    client = translator(model_config)
    if request["checkpointRequired"]:
        checkpoint = client.complete(CHECKPOINT_SYSTEM, [{"role": "user", "content": conversation.checkpoint_input()}],
            max_output_tokens=model_config["conversation"]["checkpoint_max_output_tokens"], top_p=call_config["top_p"], thinking=call_config["thinking"])
        try:
            conversation.apply_checkpoint(checkpoint.text)
        except RuntimeError:
            if model_config["conversation"].get("fail_closed_on_checkpoint_error", True):
                raise
        request = conversation.prepare(prompt, max_output_tokens=call_config["max_output_tokens"])
    if request["overflow"]:
        raise HTTPException(status_code=422, detail="Conversation exceeds the configured DeepSeek context capacity")
    result = client.complete(
        request["system"], request["messages"],
        max_output_tokens=call_config["max_output_tokens"],
        top_p=call_config["top_p"],
        thinking=call_config["thinking"],
    )
    rendered = render_markdown(result.text)
    store.save_translation(series_id, episode_id, result.text, rendered)
    _archive_thinking_log(config, series_id=series_id, episode_id=episode_id, thinking=result.thinking_content)
    conversation.commit(episode=episode, prompt=prompt, text=result.text, usage=result.usage, caching=model_config.get("caching", {}))
    try:
        store.save_conversation(series_id, conversation.state, expected_version=conversation.version)
    except ConversationConflict:
        # Translation is already durable; a later request reseeds the canonical
        # episode order, which is safer than overwriting another Lambda's turn.
        pass
    return {"translatedText": result.text, "translatedHtml": rendered}

@app.patch("/api/progress/{series_id}")
def set_progress(series_id: str, body: ProgressInput, user: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, bool]:
    if not store.get_episode(series_id, body.lastReadEpisodeId):
        raise HTTPException(status_code=404, detail="Episode not found")
    store.set_progress(user, series_id, body.lastReadEpisodeId)
    return {"ok": True}

@app.get("/api/progress/{series_id}")
def get_progress(series_id: str, user: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    return store.get_progress(user, series_id) or {"lastReadEpisodeId": None}

def _extract_h2(translated: str) -> str | None:
    for line in translated.splitlines():
        if line.startswith("## "):
            return line[3:].strip()
    return None


def _translated_title(translated: str, fallback: str) -> str:
    """Read the optional translated H2 while retaining the scraped title as fallback."""
    return _extract_h2(translated) or fallback


def _build_manifest(series: dict[str, Any], store: Storage) -> dict[str, Any]:
    """Computed from Storage on every call, never persisted separately —
    Table Storage is already the source of truth; a stored second copy of
    this shape is exactly the drift risk a manifest is supposed to prevent."""
    episodes = []
    for episode in store.list_episodes(series["id"]):
        full = store.get_episode(series["id"], episode["episodeId"]) or {}
        episodes.append({
            "episodeId": episode["episodeId"],
            "order": episode["order"],
            "titleRaw": episode["title"],
            "chapterRaw": episode.get("chapterRaw"),
            "publishedAt": episode.get("publishedAt"),
            "translationStatus": "translated" if full.get("translatedText") else "untranslated",
        })
    return {
        "version": "1.0",
        "seriesId": series["id"],
        "platform": series.get("platform", "kakuyomu"),
        "createdAt": series.get("createdAt"),
        "updatedAt": series.get("updatedAt"),
        "syncState": {"status": series.get("status", "pending"), "episodeCount": len(episodes)},
        "metadata": {
            "titleRaw": series.get("titleRaw", ""),
            "authorRaw": series.get("authorRaw", ""),
            "synopsisRaw": series.get("synopsisRaw", ""),
        },
        "metadataEn": {
            "title": series.get("titleEn", ""),
            "author": series.get("authorEn", ""),
            "synopsis": series.get("synopsisEn", ""),
        },
        "chapters": series.get("chapters") or [],
        "episodes": episodes,
    }


@app.get("/api/series/{series_id}/manifest")
def get_manifest(series_id: str, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    series = store.get_series(series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    return _build_manifest(series, store)


@app.get("/api/config")
def get_config(_: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    return effective_config(store.get_config())


@app.patch("/api/config")
def patch_config(body: ConfigOverride, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    if body.model is not None:
        patch["deepseek"] = {"model": body.model}
    if body.episode_translation is not None:
        patch["episode_translation"] = body.episode_translation.model_dump(exclude_none=True)
    if body.metadata_translation is not None:
        patch["metadata_translation"] = body.metadata_translation.model_dump(exclude_none=True)
    if body.auto_translate is not None:
        patch["auto_translate"] = body.auto_translate.model_dump(exclude_none=True)
    if body.ingest_sync is not None:
        patch["ingest_sync"] = body.ingest_sync.model_dump(exclude_none=True)
    merged_override = deep_merge(store.get_config() or {}, patch)
    store.set_config(merged_override)
    return effective_config(merged_override)


@app.get("/api/series/{series_id}/export")
def export_series(series_id: str, _: str = Depends(interactive_user), store: Storage = Depends(get_storage)) -> Response:
    series = store.get_series(series_id)
    if not series:
        raise HTTPException(status_code=404, detail="Series not found")
    skipped = 0
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        for episode in store.list_episodes(series_id):
            full = store.get_episode(series_id, episode["episodeId"])
            if not full or not full.get("translatedText"):
                skipped += 1
                continue
            title = _translated_title(full["translatedText"], episode["episodeId"])
            slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", title).strip("-") or episode["episodeId"]
            archive.writestr(f"{episode['order']:03d}_{slug}.md", full["translatedText"])
        archive.writestr("manifest.json", json.dumps(_build_manifest(series, store), ensure_ascii=False, indent=2))
        archive.writestr("README.txt", f"Skipped untranslated episodes: {skipped}\n")
    return Response(stream.getvalue(), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{series_id}-translated.zip"', "X-Skipped-Episodes": str(skipped)})
