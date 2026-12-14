# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Webserver for the Birdiary citizen-science project. Smart bird feeders ("stations") upload movement, video/audio/image, environment, and feed data. A Flask API classifies birds with a TensorFlow Lite model, stores everything in MongoDB, offloads heavy work (classification, video synthesis, statistics, Raspberry Pi image customization) to Redis/RQ workers, and serves a React dashboard plus static landing pages through nginx.

There is a companion `agents.md` in the repo root with a much deeper per-service breakdown (endpoint line ranges, worker queue assignments, data volumes). Read it when you need detail beyond this file.

## Running the stack

Everything runs via Docker Compose — there is no local (non-container) run path. Requires `server.env` in the repo root (secrets: `HOST`, `Mail_PWD`, `opensensemap_*`, `API_KEY`, `AES_KEY`, `AES_IV`, `ADMIN_EMAILS`, optional `SECRET_KEY`; also tuning vars below). Not checked into SCM — copy `server.env.example` and fill in real values.

```bash
# Development (hot-reload React UI mounted from source, dashboard, all workers)
docker-compose --file docker-compose-dev.yml up

# Production (multi-stage React build served by nginx + TLS via certbot)
docker-compose up
docker-compose up --build   # force image rebuild
```

- Dev platform: http://localhost:8080 — API at http://localhost:8080/api — Vite dev server also on :3001 — Flask on :5000.
- RQ dashboard (queue health, stuck jobs): http://localhost:9181.
- If the first `up` errors on MongoDB or HTTP timeouts, abort and retry.

Frontend `config.apiUrl` is set in `nginx/data_visualization_next/public/config.js` (defaults to `http://localhost:8080/api`); the prod image overwrites it with `/api`. Client-side AES secrets come from `VITE_SECRET_KEY`/`VITE_SECRET_IV` (prod: untracked `nginx/data_visualization_next/.env.production.local`, must equal `AES_KEY`/`AES_IV`).

### Frontend-only commands

Inside `nginx/data_visualization_next/` (Vite): `npm start`, `npm run build`, `npm test` (Vitest, specs under `src/**/*.test.jsx`; none exist yet). There is no Python test suite — `api/example_requests.py` is a manual script of example HTTP calls against the API.

## Architecture essentials

### Backend — one big Flask file
Nearly all backend logic lives in [api/api.py](api/api.py) (~3300 lines). Helpers are only [api/scripts/classify_birds.py](api/scripts/classify_birds.py) (TF Lite top-5 species ranking, model in [api/models/bird_classification](api/models/bird_classification)) and [api/scripts/email_service.py](api/scripts/email_service.py). Routes are plain `@app.route` decorators — grep `@app.route` in api.py to find endpoints.

### Queues and background jobs
Four RQ queues are defined near [api/api.py:185](api/api.py#L185): default (`q`), `priority`, `image` (`q2`), `statistics` (`q3`). Functions meant to run on a worker are marked with the `@enqueueable` decorator (defined [api/api.py:873](api/api.py#L873)) — it rewrites `__module__` so the function pickles correctly for RQ. **When adding a new queue, register it in both api.py AND the `rq worker ...` commands in both compose files, or jobs will never be drained.** Worker layout differs between dev (`worker`, `worker3`) and prod (`worker`..`worker5`); the `--with-scheduler` worker handles time-shifted jobs (e.g. `deleteMovement`, nightly statistics).

### MongoDB — per-station collections
Uses raw pymongo (not an ODM). Collections are created dynamically per station: `movements_<station_id>`, `environments_<station_id>`, `feed_<station_id>`, plus a shared `statistics` collection. Environment/feed docs are nested monthly documents (time-series). Data persists in the bind-mounted `./db-data`.

### Statistics — two-tier caching (see README "Statistics cache behavior")
- **Full recompute** (heavy, `calculateStatistics`): rebuilds per-station + global stats, runs nightly via scheduler.
- **Range cache** (lightweight): `/api/statistics/<station_id>/range` is cache-first — always serves cache, queues an async refresh when stale. Movement/validation/environment/feed writes trigger refreshes for matching cached ranges via `enqueue_matching_range_cache_refreshes`.
- Tuning env vars (in `server.env`): `RANGE_STATS_CACHE_MINUTES`, `RANGE_STATS_REFRESH_MATCH_LIMIT`, `STATISTICS_*_LIMIT`, `STATISTICS_JOB_TIMEOUT_SECONDS`, `STATISTICS_NIGHTLY_HOUR`. `PREWARM_RANGES` and `BIRDS_OF_INTEREST` are hardcoded constants near the top of api.py.

### Movement API filtering (see README + [api/README.md](api/README.md))
`GET /api/movement/<station_id>` supports server-side `movements`/`offset`/`species`/`validation`/`undetected`/`date`/`days`/`from`+`to` for UI performance. `species` matches **any** detection in a movement (not just `detections[0]`). `validation=<latinName>` filters by validation entries (e.g. `validation=None` or `validation=Parus_major`). `validated_birds=true` keeps only movements with at least one user validation naming a bird (not `None`/`human`). `undetected=true` filters for movements with no bird detected (latinName = "None"). Date-filter precedence: `from`/`to` → `days` → `date`. Species filter uses `_` for spaces (e.g. `Parus_major`). `GET /api/station/<station_id>` paginates movements and returns `movementsMeta` for the UI "load more" flow. The UI request layer for all of this is [nginx/data_visualization_next/src/helpers/requests.jsx](nginx/data_visualization_next/src/helpers/requests.jsx).

### Frontend
Vite + React 19, MUI, react-router v7, in [nginx/data_visualization_next](nginx/data_visualization_next). Base path is `/view` (`base` in `vite.config.js`), so all routes are under `/view/...` — routes declared in [src/App.jsx](nginx/data_visualization_next/src/App.jsx). All API calls go through [helpers/requests.jsx](nginx/data_visualization_next/src/helpers/requests.jsx) (axios, Bearer-token auth headers). Bilingual (de/en) via [src/languages/languages.jsx](nginx/data_visualization_next/src/languages/languages.jsx). The old CRA app (`nginx/data_visualization`) was removed on 2026-12-14.

### nginx routing
`dev.conf` and `prod.conf` in `nginx/`. Prod terminates TLS, redirects HTTP→HTTPS, serves localized landing pages (`/`, `/de`, `/en`) from `nginx/templates/`, mounts the React dashboard at `/view`, and proxies `/api` + `/static` to Flask. Prod builds from `nginx/Dockerfile` (multi-stage: React build + `nginx:stable-alpine`), dev from `nginx/Dockerfile.dev`. Never pin an old nginx version — the university CERT scans the public server and flags outdated nginx.

### Auth
Cookie/Bearer-token auth with `werkzeug.security` password hashing; user + admin endpoints (`/api/register`, `/api/login`, `/api/me`, `/api/admin/*`) live at the bottom of api.py. Station ingestion endpoints are gated by `API_KEY`.

## Security rules
- Never build shell commands from request data (`shell=True` + string concatenation). Use argument lists via `run_command([...])` and validate ids with `is_valid_station_id` before they touch a file path.
- Only the worker that drains the `image` queue (prod `worker3`, dev `worker`) may be `privileged` (loop devices for `modify_image`). Do not add it elsewhere.
- Use `logger` (not `print`, not bare `except:`) for errors; `logger.error/exception` reaches Sentry.

## Conventions worth matching
- Keep endpoint + background-job logic in api.py alongside the existing routes rather than splitting into new modules (that is the established pattern here).
- Observability is Sentry (`sentry_sdk.init` near the top of api.py, with a custom `traces_sampler` that down-samples static/upload/high-frequency POST paths). ffmpeg is required in the API image for video jobs (gpac/MP4Box is gone from Debian; raw H.264 is remuxed via `remux_h264_to_mp4`).
- Whenever a route in api.py is added, removed, or has its parameters/behavior changed, update the matching path in [api/static/api.yaml](api/static/api.yaml) (the hand-maintained OpenAPI spec served by the Redoc docs page) in the same change.
