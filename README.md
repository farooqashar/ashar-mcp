# ashar-mcp

A personal [MCP](https://modelcontextprotocol.io) server built with [FastMCP](https://gofastmcp.com).
It lets Claude, or any other MCP client, answer questions about my trips, travel trackers and "Things Done" timeline.

All of its data is already public on [ashar-travel.vercel.app](https://ashar-travel.vercel.app) and
[done.asharfarooq.xyz](https://done.asharfarooq.xyz). The server is read-only and has no auth.

## Tools

| Tool | What it answers |
|---|---|
| `about_ashar` | Overview: travel stats, latest trips, tracker progress, Things Done per year |
| `list_trips(year?, country?)` | Trips, newest first |
| `get_trip(trip_id)` | One trip with cities and photo URLs |
| `countries_visited()` | All visited countries |
| `has_visited(place)` | "Has Ashar been to X?" across continents, countries, US states, cities, airports and trips |
| `list_places(kind, country?)` | Cities or airports, optionally by country |
| `travel_trackers()` / `get_tracker(id)` | Continents, countries, airlines, airports, "Stans" and other challenges, with done and remaining items |
| `things_done(year?, month?, query?, limit?)` | The month-by-month accomplishments log since 2017 |
| `life_highlights()` | Major life happenings, hackathons, conferences, fun facts |
| `search_everything(query)` | Keyword search across all of the above |
| `ask_notes(question, folder?, limit?)` | Semantic search over my Obsidian vault of web clippings, returning the most relevant passages with source links (see [Notes search](#notes-search)) |

The full datasets are also exposed as resources: `ashar://travel.json` and `ashar://things-done.json`.

## Notes search

`ask_notes` searches my [Obsidian vault](https://github.com/farooqashar/ashar-obsidian-vault)
(public web clippings) by meaning rather than keywords.

- The vault's `.github/scripts/ingest_notes.py` splits each note into chunks and syncs them into
  MongoDB Atlas (`vault.notes`) on every push. Only changed chunks are rewritten.
- Atlas [Automated Embedding](https://www.mongodb.com/docs/vector-search/crud-embeddings/automated-embedding/)
  embeds them with Voyage AI `voyage-4` through the `notes_vector` index, which the ingest script creates.
- This server sends the question as plain text (`query: {text: ...}`) in a `$vectorSearch` query;
  Atlas embeds it and returns the closest passages. The Claude calling the tool writes the answer.
- Mongo calls are capped at 10 seconds (`timeoutMS`), so a slow cluster returns an `error` instead
  of hanging the request.
- Questions are limited to 1,000 characters, and `folder` must name one of the vault's folders
  (case, spaces and punctuation are ignored). Errors give the error's class name only; the full
  message is logged to stderr.
- Successful answers are cached for 10 minutes (up to 256 questions, keyed by the question with case
  and spacing ignored, the folder and `limit`), so a repeat doesn't reach Atlas. Errors are never cached.
- Searches that reach Atlas are capped by a budget shared by every server process: 30 a minute and
  1,000 a UTC day by default (`NOTES_SEARCHES_PER_MINUTE`, `NOTES_SEARCHES_PER_DAY`). The counters are
  documents in `vault.notes_budget` (`NOTES_BUDGET_COLLECTION`), one per minute and per day, removed by
  a TTL index on `expiresAt`. Past the cap, `ask_notes` returns "Notes search is busy. Try again in a
  minute." or "Notes search has reached its daily limit. Try again tomorrow." without searching. If the
  counters can't be updated, it returns an error and doesn't search either.
- Each process also stops at 30 searches a minute on its own before touching the counters. That limit
  and the cache are per serverless instance on Vercel; they only save round trips.

Set `MONGODB_URI` (the Atlas connection string) wherever the server runs. Its database user needs
`readWrite` on `vault.notes_budget` (read on `vault.notes` is enough for the search itself). Without
`MONGODB_URI`, `ask_notes` returns a "not configured" message and every other tool works as before.

## Tracing (OpenTelemetry)

The server can send [OpenTelemetry](https://opentelemetry.io) traces, so every request shows up as a
timeline in a tracing backend such as Grafana Cloud. It's off unless configured; see `telemetry.py`.

Each HTTP request becomes one trace:

```
POST /mcp                      HTTP server span (ASGI instrumentation)
└─ tools/call ask_notes        MCP span, created by FastMCP itself (gen_ai.tool.name, mcp.method.name)
   └─ notes.vector_search      custom span around the Atlas query (hits, top score)
      └─ aggregate             MongoDB span (pymongo instrumentation; query contents not recorded)
```

`ask_notes` also tags its span with `notes.cache_hit`, `notes.folder`, `notes.results` and
`notes.rate_limited`, and marks it failed (`error.type`) when the search errors. The question text is
not recorded, only its length.

**Send traces to Grafana Cloud (free tier):**

1. In Grafana Cloud, open your stack → **Connections → OpenTelemetry (OTLP)** → **Configure**, and
   generate a token. It shows the endpoint and an `OTEL_EXPORTER_OTLP_HEADERS` value.
2. Set these on the Vercel project (Settings → Environment Variables), then redeploy:

   | Variable | Value |
   |---|---|
   | `OTEL_EXPORTER_OTLP_ENDPOINT` | e.g. `https://otlp-gateway-prod-us-east-0.grafana.net/otlp` |
   | `OTEL_EXPORTER_OTLP_HEADERS` | `Authorization=Basic%20<token from Grafana>` |
   | `OTEL_SERVICE_NAME` | optional, defaults to `ashar-mcp` |

3. Call a tool or two, then open **Explore → Tempo** (or **Drilldown → Traces**) and pick the
   `ashar-mcp` service.

Spans are flushed at the end of every request, because a serverless function can be frozen as soon as it
responds. That adds a short export call after each request.

**See spans locally without a backend:** `OTEL_TRACES_EXPORTER=console .venv/bin/python server.py` prints
each span to stderr as JSON.

## Run locally

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python server.py          # serves http://localhost:8000/mcp
```

To run the smoke test, activate the venv (`. .venv/bin/activate`) so `python` has the requirements
installed, then run `python scripts/smoke_test.py`, or `npm test`, which runs the same command.

To poke at it with the MCP Inspector, run `npx @modelcontextprotocol/inspector`, choose the
"Streamable HTTP" transport, and use the URL `http://localhost:8000/mcp`.

## Update the data

The JSON in `data/` is generated from the two site repos. To refresh it locally you need Node
and both site repos. Only `--pr` also needs the [GitHub CLI](https://cli.github.com) signed in
(`gh auth login`) with push access to this repo.

```bash
npm install
npm run refresh -- --pr
```

This regenerates `data/*.json` from `../ashar-travel` and `../ashar-things-done` (override with
`TRAVEL_REPO=… DONE_REPO=… npm run refresh -- --pr`) and compares it with `origin/main`:

- **Nothing changed:** it says so and exits.
- **Something changed:** it commits only the two data files on a fresh `data-refresh/<date>-<hash>`
  branch cut from `origin/main` (your current branch and any other local changes are left alone),
  pushes it and opens a PR labelled `data-refresh` with a one-line summary, e.g.
  `trips 41→43, countries 52→55, Things Done entries +6`. If other `data-refresh` PRs are still
  open, it lists them so you can close any this one replaces. `.github/release.yml` lists that label under **📦 Data refreshes** in the release notes.
- **A previous run failed partway** (say the push or PR step): run it again. Same data gives the
  same branch name, so it finishes that refresh instead of starting a new one.

Merge the PR and Vercel redeploys. Without `--pr`, the script only rewrites `data/`.

The **Refresh data from site repos** workflow (`.github/workflows/refresh-data.yml`) does this
automatically every Monday and from the Actions tab's **Run workflow** button: it rebuilds `data/`,
runs the smoke test, and commits straight to `main` only if the data changed, so Vercel redeploys
without a PR. It reads the two private site repos with a `SITE_REPOS_TOKEN` secret, a fine-grained
token with read-only Contents access to `ashar-travel` and `ashar-things-done`.

## Deploy (Vercel, free Hobby plan)

1. Import this repo at vercel.com/new. There is no build step: Vercel detects the ASGI `app` in `server.py` and installs `requirements.txt`.
2. Optionally add the domain `mcp.asharfarooq.xyz` to the project.
3. Check that it's live:
   ```bash
   curl -s -X POST https://<domain>/mcp \
     -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
     -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
   ```
4. In Claude, add a custom connector with the URL `https://<domain>/mcp`.

The server runs in stateless HTTP mode with JSON responses, so each request is self-contained.
That is what serverless hosting needs.


## Releases

Release notes are on the [Releases page](https://github.com/farooqashar/ashar-mcp/releases).
Changes go through labeled pull requests, and the labels group them in the generated notes (see `.github/release.yml`).

To cut a release:

```bash
# bump __version__ in server.py via a PR, merge it, then:
git tag v1.1.0 && git push origin v1.1.0
```

The tag runs `.github/workflows/release.yml`. It fails before creating anything if the tag (minus the `v`)
does not equal `server.__version__`, runs the smoke test (`python scripts/smoke_test.py`), then publishes
the release with generated notes. Pull requests run the same smoke test in `.github/workflows/ci.yml`.

## Layout

```
server.py                  FastMCP server: tools, resources, ASGI `app` (GET / = info, everything else = MCP)
telemetry.py               OpenTelemetry setup (off unless OTEL_* env vars are set)
api/index.py               Alternate entrypoint (re-exports `app`)
data/*.json                Generated data
scripts/export-data.mjs    Regenerates data/ from the site repos
scripts/smoke_test.py      In-memory smoke test run by CI and the release workflow
```
