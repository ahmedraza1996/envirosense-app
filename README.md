# envirosense-app

Damage-assessment web app for the xBD capstone: pick a disaster tile or upload before/after imagery, run a damage model,
see damage on the image and on the street map, raise area alerts, review and export them, and rank the tiles of a disaster.

- **Uploads:** GeoTIFF or PNG/JPEG with corner coordinates, before image uploaded or found in an archive, learned registration
  (shift, rotation, zoom), images up to 8192 px a side processed in blocks, rename/delete.
- **Dispatch:** a confirmed alert is emailed to the unit's responders with the place, a map link, what is nearby and a response link (no account needed: Received, Team sent, Damage confirmed on the ground, Not as described); unacknowledged alerts escalate one unit up; field results give the field precision; an officer issues an event's situation report.
- **Alerts:** area alerts from severely damaged roof, analyst review (confirm / needs information / dismiss, notes), GeoJSON and CSV export,
  situation report, facilities and roads from OpenStreetMap around each alert.
- **Maps:** image view and street-map view with outlines on pixel edges, north-up images for rotated grids, image opacity slider.
- **Events:** an analyst records a disaster and uploads its before/after pairs as one ZIP; every pair is assessed automatically with the approved model, and the event page shows progress and the alerts waiting for review.
- **Agents:** a report drafter, an incident investigator and an audit assistant (A2A services) that read only through a read-only MCP tool
  server; every number they write is checked against the recorded tool results, and a person accepts, edits or rejects each output. They use
  any OpenAI-compatible language model (see below).
- **Governance:** `governance/` documents (intended use, risk register, control matrix, decision log, datasheet, model cards); approved default model; hash-chained audit log; named reviewers with history, reasons and retraction; provenance and quality flags on every new assessment.

- `api/`: FastAPI backend. Engines reuse the training code, so the app runs exactly the evaluated models
  (parity tests in `tests/`).
- `web/`: React + TypeScript + Vite + Leaflet frontend, built to `web/dist/` and served by the backend.
- `scripts/`: start the server, pre-compute demo tiles, user-space Node setup.
- `docs/app_log.md`: change log of the app.

## Layout requirement
This repo is checked out at `app/` inside the **envirosense-ai** repo (which ignores `app/`). The app reads the
training code (`src/`), data (`data/`) and trained models (`runs/`) from that parent checkout:

```
envirosense/                     <- envirosense-ai
  src/ data/ ...
  runs/S_r34_paired_mis/best.pt  <- the approved model, with its config.json and test_metrics.json (sh scripts/get_models.sh)
  app/                           <- envirosense-app (this repo)
    .env                         <- your settings, from .env.example
```

The models come from Google Drive through `sh scripts/get_models.sh` in the parent repo (see its README, "Where the models go"). To keep
them in another folder, set `ENVIROSENSE_MODELS_DIR` in `app/.env`; each model is a sub-folder named after its run.

## Run it on your own machine (macOS or Linux)
You need [uv](https://docs.astral.sh/uv/), [Docker Desktop](https://www.docker.com/products/docker-desktop/) running, and the
**envirosense-ai** checkout set up as in its README (`uv sync` and `sh scripts/get_models.sh`). Then, from the project root (`envirosense/`):

```sh
sh app/scripts/db_docker.sh                                   # 1. database in Docker; writes the connection strings to .env.db
(cd app && uv run alembic -c alembic.ini upgrade head)        # 2. create the tables
sh app/scripts/setup_node.sh                                  # 3. Node 22 inside the project (once)
(cd app/web && PATH="../../.cache/node/bin:$PATH" npm ci && PATH="../../.cache/node/bin:$PATH" npm run build)   # 4. build the web pages
cp app/.env.example app/.env && chmod 600 app/.env            # 5. settings: language model, models folder, demo accounts, admin
uv run uvicorn app.api.main:app --host 127.0.0.1 --port 8000  # 6. start
```
Open http://127.0.0.1:8000 and pick one of the demo accounts on the sign-in page (password `abc12345`; see `docs/operations.md`).
To try it, **New assessment → Start from an example** offers the before/after pairs in `demo_set/` with everything filled in; to use your
own images (GeoTIFF, or PNG/JPEG with corner coordinates) see the parent README, "Try it: example images and your own".
Uploads work with any before/after pair, for example the folders in `demo_set/`. **Model check** (officers) compares the model with the xBD answer key, so it stays empty (with a note) until the xBD dataset is in `data/`; everything else works without it.

**Events (bulk upload).** **Events → New event** records the disaster once: name, hazard, date, place, where the imagery comes from, its licence, and the rights tick. **Add image pairs** then takes one ZIP (up to 50 pairs, 1 GB); every pair is queued at once and assessed in the background with the approved model, one at a time (about a minute each on a CPU). Nobody starts a batch: the analyst opens a pair when it is ready and reviews its alerts as usual. Layout of the ZIP, one folder per pair:
```
block-01/before.tif   block-01/after.tif                          GeoTIFF: the map position is inside the files
block-02/before.jpg   block-02/after.jpg   block-02/metadata.json  JPEG/PNG: metadata.json gives the corners
```
`metadata.json` holds `after_corners` (and `before_corners` if different) as `{"west": .., "south": .., "east": .., "north": ..}` in degrees, and optionally a `name`. `pre`/`post` and xBD's `*_pre_disaster`/`*_post_disaster` names are read too; a pair without a before image is still assessed. Sample ZIPs from xBD's hold split: `uv run --no-sync python app/scripts/make_sample_event.py` writes them to `runs/app/sample_events/`, and the New event and Add image pairs forms then offer them.

Next time only step 6 is needed (Docker Desktop must be running). Tests: `uv run python -m pytest app/tests -q` (they use their own database, `envirosense_test`, made by step 1; without the xBD dataset the 18 tests that compare against it are skipped, with the reason).
Port 5432 taken by another database? Run step 1 as `ENVIROSENSE_DB_PORT=5441 sh app/scripts/db_docker.sh`.

**Before any real use:** set `ENVIROSENSE_DEMO_ACCOUNTS=0` in `app/.env` so the shared demo password is switched off.

## Language model for the agents
The agents call any **OpenAI-compatible** chat-completions server with the official `openai` client: our GPUStack server, vLLM, SGLang,
Ollama, LM Studio, OpenRouter or OpenAI. Set it in `app/.env` (template: [`.env.example`](.env.example)):

| Setting | What it is |
| --- | --- |
| `LLM_BASE_URL` | base URL ending in `/v1`, for example `https://api.openai.com/v1` or `http://127.0.0.1:11434/v1` (Ollama) |
| `LLM_API_KEY` | the key; any text for a local server without keys |
| `MODEL_NAME` | main model; needs tool calling and JSON-schema output |
| `AGENT_MODEL_FAST` | cheaper model for short steps (may be the same) |
| `GUARD_MODEL` | model that flags prompt injection in untrusted text |
| `LLM_FLAVOUR` | `vllm` (GPUStack, vLLM, SGLang; default), `openai`, or `basic` (Ollama, LM Studio, OpenRouter, others): which optional fields are sent |

The older names `GPUSTACK_BASE_URL` and `GPUSTACK_API_KEY` still work. Then, from the project root:
```sh
sh app/scripts/agents.sh start      # MCP tool server :8104 and the three A2A agents :8101-8103 on 127.0.0.1 (stop | status)
```
A new agent version runs only after two administrators release it on the **Agents** page. The rest of the app works without a language model.

## On the project server
```sh
app/scripts/app.sh                             # server on 127.0.0.1:8000 in the background (CPU only, GPUs stay free for training)
```
From a laptop: `ssh -N -L 127.0.0.1:8765:127.0.0.1:8000 EnviroSense`, then open http://127.0.0.1:8765 (local port 8765 avoids clashes with other services on 8000).
