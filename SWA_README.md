# CoralCam — Azure Static Web App (Phase 1)

A React + TypeScript PWA (Vite) plus a managed TypeScript Azure Functions API,
backed by Azure Table Storage in the existing **coralcam** account.

**Phase 1 scope:** backend + ingest + serve. No real UI beyond a Vite scaffold.
Everything below is testable with `curl`.

## Layout

```
/shared                 @coralcam/shared — the EventRecord type, shared by both sides
/api                    TypeScript Azure Functions (v4 programming model)
  src/functions/*.ts      one file per endpoint
  src/lib/*.ts            auth, table mapping, validation, http helpers
  host.json, package.json, tsconfig.json
  local.settings.json.sample   copy -> local.settings.json and fill in
/app                    Vite + React + TS PWA (Phase 2: login gate + list + player)
staticwebapp.config.json   SWA routing + auth rules
swa-cli.config.json        `swa start` wiring for local end-to-end
```

See [**Frontend (Phase 2)**](#frontend-phase-2) below for the PWA.

## The shared type

`shared/types.ts` defines `EventRecord` once. It's a private workspace package
`@coralcam/shared` referenced by both `/api` and `/app` via `file:../shared`.
It is **type-only** (no runtime code), so `import type { EventRecord }` is erased
at compile time — nothing to build, and no runtime dependency leaks into the
Functions bundle.

```ts
interface EventRecord {
  eventId: string; deviceId: string; startTs: number;
  endTs?: number; duration?: number; labels: string[];
  maxScore: number; clipBlobName?: string; thumbnailRef?: string;
}
```

## App settings (required)

Set these in `api/local.settings.json` locally, and in the SWA resource's
**Configuration → Application settings** in Azure.

| Setting | Purpose |
| --- | --- |
| `AZURE_TABLES_CONNECTION` | Connection string (or SAS) for the Table Storage account. Backs the `events` table. |
| `AZURE_BLOB_READ_CONNECTION` | **Account-key** connection string with read on the `clips` container. Used only by the clip endpoint to mint read SAS tokens. Separate from the device's write-only SAS. |
| `AZURE_BLOB_CLIPS_CONTAINER` | Optional. Clips container name. Defaults to `clips`. |
| `DEVICE_INGEST_KEY` | Shared secret for device ingest. Sent by devices as the `x-device-key` header on POST/PATCH. |

> The clip endpoint needs the **account key** (via `AZURE_BLOB_READ_CONNECTION`)
> because a read SAS cannot be minted from another SAS. A `sr=c` container SAS
> like the one in `.env` will NOT work for `GET .../clip` — use a
> `DefaultEndpointsProtocol=...;AccountName=coralcam;AccountKey=...` string.

## Data model

Table `events`: `partitionKey = deviceId`, `rowKey = eventId`. Table Storage has
no array type, so `labels` is stored as JSON in a `labelsJson` column and
re-hydrated on read (see `api/src/lib/table.ts`).

## Endpoints

| Method | Route | Auth | Purpose |
| --- | --- | --- | --- |
| `POST` | `/api/events` | `x-device-key` | Ingest event start (Phase A). Validates, writes row, returns 201. |
| `PATCH` | `/api/events/{eventId}?deviceId=...` | `x-device-key` | Finalize (Phase B): merges `endTs`, `duration`, `clipBlobName`. Needs `deviceId` (query or `x-device-id` header) since it's the partition key. |
| `GET` | `/api/events?since={ts}` | SWA auth (authenticated) | List events, newest first. `since` = epoch seconds, default 0. |
| `GET` | `/api/events/{eventId}/clip` | SWA auth (authenticated) | 302-redirect to a 15-min read SAS URL for the clip blob. `?blob=<name>` overrides the row lookup (handy for testing). |

Auth split: device endpoints are `anonymous` to SWA and checked in code against
`DEVICE_INGEST_KEY`. The app-facing GETs carry no in-code key — they're gated by
SWA's built-in auth via `staticwebapp.config.json` (`authenticated` role). Note:
that gate is enforced by the SWA host in Azure / under `swa start`, **not** by a
bare `func start`.

## Running locally

Prereqs (install once):

```bash
npm i -g azure-functions-core-tools@4 --unsafe-perm true   # provides `func`
npm i -g @azure/static-web-apps-cli                         # provides `swa`
# For a local Table Storage emulator (optional — you can also point at real coralcam):
npm i -g azurite
```

Install deps:

```bash
npm --prefix api install
npm --prefix app install
```

Configure the API:

```bash
cp api/local.settings.json.sample api/local.settings.json
# edit api/local.settings.json — set AZURE_TABLES_CONNECTION, AZURE_BLOB_READ_CONNECTION,
# DEVICE_INGEST_KEY. For a local table emulator use:
#   AZURE_TABLES_CONNECTION = "UseDevelopmentStorage=true"   (with azurite running)
```

Start azurite (only if using the emulator) and the API:

```bash
azurite --silent --location ./.azurite &     # optional local emulator
npm --prefix api run build
cd api && func start                          # serves http://localhost:7071/api/*
```

`func start` alone does NOT enforce SWA auth, so the GET endpoints are open —
which is what makes the Phase-1 curl tests below work without logging in. To
exercise the real auth gate end-to-end, run the whole thing through the SWA CLI
instead:

```bash
swa start   # uses swa-cli.config.json; serves http://localhost:4280
```

## Phase 1 curl tests

Assuming `func start` on `:7071` and `DEVICE_INGEST_KEY=devkey`:

```bash
BASE=http://localhost:7071/api
KEY=devkey
DEV=frontdoor-cam
EID=evt-0001

# 1) POST — ingest event start -> expect 201 + the record
curl -sS -X POST "$BASE/events" \
  -H "x-device-key: $KEY" -H "Content-Type: application/json" \
  -d "{\"eventId\":\"$EID\",\"deviceId\":\"$DEV\",\"startTs\":1721599200.0,\"labels\":[\"car\",\"person\"],\"maxScore\":0.91}"

# wrong/missing key -> expect 401
curl -sS -o /dev/null -w "%{http_code}\n" -X POST "$BASE/events" \
  -H "x-device-key: wrong" -H "Content-Type: application/json" -d '{}'

# 2) PATCH — finalize the event -> expect 200 + updated record (duration derived)
curl -sS -X PATCH "$BASE/events/$EID?deviceId=$DEV" \
  -H "x-device-key: $KEY" -H "Content-Type: application/json" \
  -d '{"endTs":1721599230.0,"clipBlobName":"frontdoor-cam/evt-0001.mp4"}'

# 3) GET — list events newest first -> expect { count, since, events:[...] }
curl -sS "$BASE/events?since=0"

# 4) GET clip — 302 redirect to a working, time-limited SAS URL.
#    Use a REAL blob name from your clips container via ?blob= (or rely on the
#    clipBlobName set by the PATCH above). -i shows the Location header; the URL
#    is openable in a browser for 15 minutes.
curl -sS -i "$BASE/events/$EID/clip?blob=test_upload.txt"

# follow the redirect and actually download the blob:
curl -sSL "$BASE/events/$EID/clip?blob=test_upload.txt"
```

**Success = all four behave as noted**: POST creates the Table row, PATCH updates
it, GET returns the list, and the clip endpoint returns a 302 to a SAS URL you
can open.

## Deploying to Azure SWA

Create a Static Web App with `app_location: app`, `api_location: api`,
`output_location: dist`. Add the four app settings above to the SWA resource,
configure the **GitHub** identity provider (the app's login button targets
`/.auth/login/github`) so the `authenticated` role is populated, and the
routing/auth in `staticwebapp.config.json` applies automatically.

---

# Frontend (Phase 2)

The `/app` PWA is now a working three-view app: a **login gate**, an **event
history list**, and a **clip player** — reading the four Phase 1 endpoints at
relative `/api/...` paths (same-origin under SWA).

## Views

- **Login** — anonymous visitors (read from `/.auth/me`) get a "Sign in with
  GitHub" screen linking to `/.auth/login/github`. Signed-in users see their
  handle + "Sign out" (`/.auth/logout`) in the header account menu. If any
  `GET /api/events` fetch returns 401 (SWA auth gate), the app redirects to
  login.
- **Event list** — `GET /api/events?since=0`, newest-first, as a vertical
  **time-rail** with a node per event, grouped by day (Today / Yesterday / …).
  The most-recent event's node pulses. Each card shows relative time + 24h
  clock, color-coded label chips (person / vehicle / animal / other), a peak-
  score meter, duration, and a thumbnail (falls back to a lens placeholder when
  `thumbnailRef` is absent — it usually is). Refreshes on a 30s poll and via the
  header refresh button.
- **Player** — tapping an event opens `GET /api/events/{eventId}/clip?deviceId=…`
  in an HTML5 `<video>` (the endpoint 302-redirects to a fresh 15-min read SAS).
  Opening a clip is a history entry, so the Android back gesture returns to the
  feed. Event metadata (score / duration / device / blob name) shows below.

## Design

Mobile-first, AMOLED-friendly dark theme. Color is **functional** — hue encodes
meaning: amber = brand/recording/interactive; chips are coral (person), sky
(vehicle), mint (animal), slate (other). Type is Space Grotesk (UI) + JetBrains
Mono (all machine data: timestamps, scores, durations, blob names). Fonts are
bundled (`@fontsource*`) and precached, so the shell works offline. Reduced-
motion is respected.

## PWA installability

`vite-plugin-pwa` generates the manifest + service worker. Real 192/512 icons
(plus maskable + apple-touch + favicon) live in `app/public/` (a glowing lens
mark). The shell is precached (`globPatterns` includes fonts + icons); `/api`
and `/.auth` are excluded from the navigation fallback and never cached, so
event data and clips stay live-fetched. "Add to Home Screen" on Android Chrome
yields a standalone launcher.

## Config

`app/src/config.ts` — `DEVICE_ID = "funny-tornado"` (single-device for now;
multi-device is future scope) and `POLL_MS`.

## Running locally

The GET routes are gated to `authenticated`, and `/.auth/*` only exists under
SWA — so run the app through the SWA CLI, not bare `vite`:

```bash
npm --prefix app install
npm --prefix app run build         # or leave `vite` dev running; see swa-cli.config.json
# terminal A — the API (see Phase 1 setup):
cd api && npm run build && func start
# terminal B — SWA CLI fronts the app + API + auth emulator on http://localhost:4280
swa start
```

`swa start` serves a **mock login page** (pick any fake user) that behaves like
real SWA auth — no live GitHub app needed. Open http://localhost:4280.

## Verified in Phase 2

- All three views render correctly at phone width (headless-Chrome screenshots):
  login, the time-rail list with day grouping + colored chips, and both player
  states (playable-with-fallback and "no clip yet").
- **Clip content-type wrinkle CONFIRMED (fix is device-side).** Every existing
  `.mp4` in the `clips` container is stored as `content-type:
  application/octet-stream`, not `video/mp4`, so inline `<video>` playback will
  fail for existing clips. The player detects the `<video>` error and shows a
  "Can't play inline" panel with an **Open clip** link instead of breaking. The
  real fix belongs in the device uploader (`camera-stream/uploader.py`): set
  `content_settings=ContentSettings(content_type="video/mp4")` on
  `upload_blob(...)`. This only affects **new** clips; existing blobs would need
  a one-time content-type rewrite.
- Note: the `events` table currently has just the one Phase 1 test row, while
  the `clips` container already has many real clips — the device uploads clips
  but does not yet `POST`/`PATCH` events to the API. This is now wired up — see
  *Device → backend (event poster)* below.

---

# Device → backend (event poster)

`camera-stream/event_poster.py` is the device→backend link that makes real
detection events show up in the app. It's wired into the existing event state
machine in `app.py`:

- **On event start (IDLE→RECORDING):** mints a UUID `eventId` and `POST`s
  `{eventId, deviceId, startTs, labels, maxScore}` to `{BACKEND_URL}/api/events`
  with header `x-device-key: {BACKEND_API_KEY}`. Fires immediately so the app
  sees the event as soon as motion starts.
- **On clip-upload confirmed:** `PATCH`es `{BACKEND_URL}/api/events/{eventId}`
  with `{endTs, duration, clipBlobName}` and headers `x-device-key` +
  `x-device-id: {deviceId}` (the PATCH route needs the deviceId, per Phase 1).
  `clipBlobName` is the exact path the uploader wrote, so the app's clip
  endpoint resolves it.

How the two calls stay correlated and safe:

- The uploader (`uploader.py`) calls back into the poster via a new
  `on_uploaded(finalized, blob_name)` hook **only after** the blob is confirmed
  in storage, carrying the real blob name. So the PATCH never runs before the
  clip exists.
- `eventId` is matched from start→finalize by `FinalizedEvent.start_ts` (stable
  and unique per event). If the POST failed, the PATCH is skipped (the row was
  never created; the clip is still safely in Blob).
- All HTTP runs on the poster's **own worker thread** (queue-backed, stdlib
  `urllib`, short timeout) — a slow/hung backend never stalls inference or
  blocks the next clip upload. Failures are logged, never raised. A single
  serial worker also guarantees each event's POST is sent before its PATCH.

**New device variables** (balena device variables; posting is skipped if unset):

| Variable | Purpose |
| --- | --- |
| `BACKEND_URL` | Deployed SWA base URL, e.g. `https://<name>.azurestaticapps.net` |
| `BACKEND_API_KEY` | Must match `DEVICE_INGEST_KEY` in the SWA app settings |
| `BACKEND_TIMEOUT` | Optional HTTP timeout in seconds (default 5) |

Observability: the device's `GET /events` status endpoint now also reports
`backend_enabled`, `backend_posts_ok/failed`, `backend_patches_ok/failed`,
`backend_pending`, and `backend_last_error`.
