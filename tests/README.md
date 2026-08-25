# Dry-run prompt probes

## Local interpreter

Run every local probe through the repository environment created at `.venv`.
It installs the complete declared set from `requirements.txt` (which includes
`backend/requirements.txt`), including PyYAML:

```powershell
.\.venv\Scripts\python.exe tests\dry_run_deepseek.py --help
```

These scripts produce the exact `system` and `messages` values the backend sends
to DeepSeek, with `model`, endpoint, and `max_tokens` alongside them. They do
not import the SDK, read any secret, contact DeepSeek, or fetch Kakuyomu.
Kakuyomu access lives in `backend/kakuyomu_scraper.py`, called only by the
opt-in scheduled sync (`backend/sync_handler.py`; see `config.yaml`'s
`ingest_sync` block) — see `test_kakuyomu_scraper.py` for its own tests,
which run against the captured fixtures in `dev/*.xml` and never touch the
live site.

```powershell
python tests/dry_run_metadata.py https://kakuyomu.jp/works/16818093093152263860 --title '作品名' --author '著者' --synopsis '紹介文' --output metadata-request.json

python tests/dry_run_episode.py https://kakuyomu.jp/works/16818093093152263860/episodes/16818093094350221549 --series-title-en 'Localized Series Title' --series-title-raw '作品名' --episode-title '第1話　始まり' --raw-file .\RAW.md --output episode-request.json
```

`--raw-text` is available for very short episode fixtures. The episode probe
requires the same title metadata the real backend supplies, then emits its
full `<episode_input>` user packet. The scripts print JSON to stdout when
`--output` is omitted.
# DeepSeek transport dry run

This reaches the actual `DeepSeekTranslator.complete()` method with an in-memory
Anthropic recorder, so it exposes the precise `messages.create` payload without
reading `DEEPSEEK_API_KEY` or contacting DeepSeek. Add the four `--prior-*`
arguments to verify the multi-turn prefix.

```powershell
python tests/dry_run_deepseek.py https://kakuyomu.jp/works/12345678901234567890/episodes/98765432109876543210 --series-title-en 'Series' --episode-title 'Episode 2' --raw-text '第二話の本文。' --prior-url https://kakuyomu.jp/works/12345678901234567890/episodes/98765432109876543209 --prior-title 'Episode 1' --prior-raw-text '第一話の本文。' --prior-translation "## Episode 1`nAccepted English" --output .\deepseek-dry-run.json
```

### Hidden developer mode

Add `--developer-mode --extract-thinking-log` to archive any provider reasoning separately as
`THINKING/<episode-id>_THINKING.md`, following MTLS's UTF-8 Markdown artifact
shape. It does not enable model thinking or alter the request. A dry run has no
provider response, so use `--thinking-fixture 'fixture text'` to exercise the
writer deliberately:

```powershell
python tests/dry_run_deepseek.py https://kakuyomu.jp/works/12345678901234567890/episodes/98765432109876543210 --episode-title 'Episode 1' --raw-text '本文。' --developer-mode --extract-thinking-log --thinking-fixture 'Checked title and continuity.' --thinking-output-dir .\THINKING
```

## Bounded live DeepSeek smoke (developer-only)

`live_deepseek_smoke.py` is the one-request credential and transport probe. It
requires hidden `--developer-mode`, reads `DEEPSEEK_API_KEY` only from its
process environment, and invokes the real `translate_episode()` path with
`MemoryStorage`; AWS is not contacted. The output ceiling defaults to 1,024
tokens. Any provider thinking stays under `THINKING/` (ignored by Git), never
in the JSON receipt or reader storage.
