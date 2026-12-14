# Travel Assistant backend

The backend is a modular monolith. FastAPI and the travel agents run in one Python process. [API routes](app/api/) handle HTTP requests, [services](app/services/) coordinate application workflows, and [repositories](app/repositories/) access stored data.

## From a message to a trip

1. **Recover context.** The [Context Manager](travel_agent/orchestrator/context/) scopes history to the user and conversation. The router receives up to four recent messages, summaries of up to 30 recent tasks, an index of up to 70 older tasks and open questions. Editing a trip can reuse its previous specification.
2. **Route tasks.** The [Orchestrator](travel_agent/orchestrator/) identifies the requested agents and their dependencies. Independent tasks can run concurrently. When all sources are available, it selects a separate set of points of interest (POIs) for each dependent task.
3. **Resolve references.** For example, a guide can receive the second café while the planner receives all three. Local references such as `ref_1` only identify a place within one handoff. Historical references use persistent MongoDB IDs.
4. **Handle missing information.** An ambiguous place or an insufficient result set can block dependent tasks. Independent tasks can still finish. A clarification can resume the blocked work after the backend validates the selected place.
5. **Return results.** The app submits a job and polls for progress. Each task returns its own answer and structured results for maps, selections or itinerary editing.

## Specialist algorithms

| Module | Processing |
| --- | --- |
| [Recommendation](travel_agent/recommendation/) | Translates requests into filters for labels, location, hours, prices and other requirements. Evaluates applicable room or ticket options and ranks eligible places using quality and request-specific criteria. |
| [Tour Guide](travel_agent/place_lookup/) | Uses the shared name resolver for new places. Name and address hints distinguish branches. A supplied POI can be used directly for an explanation. An unresolved query can return alternatives or a missing-place response. |
| [Planning](travel_agent/planning/) | Parses a trip into a domain-specific language, resolves places and builds candidates. OR-Tools CP-SAT schedules visits around opening hours, meals, travel and trip constraints. The objective rewards visit quality and preferences while penalizing travel and repetition. A separate check validates the schedule. |

[Shared components](travel_agent/shared/) handle administrative boundaries, place lookup and labels. Recommendation and Planning reuse runtime labels. A new label is evaluated across the relevant POI category before each agent applies its own eligibility rules.

## First-time setup

Use Python 3.12, Docker Compose and PowerShell. Start at the repository root.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Set `POSTGRES_PASSWORD`, `TYPESENSE_API_KEY` and the Gemini agent keys in the local environment file. The template also provides five labeling worker keys. Keep credentials out of version control.

```powershell
docker compose --env-file .env -f backend/compose.yaml up -d --wait
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Run all remaining commands from this directory. For an empty MongoDB database, validate and import the snapshot. Skip both import commands for an existing catalog.

```powershell
.\.venv\Scripts\python.exe scripts/import_pois.py --prepare-only
.\.venv\Scripts\python.exe scripts/import_pois.py
```

Build the geographic indexes and synchronize Typesense.

```powershell
.\.venv\Scripts\python.exe scripts/setup_poi_search.py
```

## Start the API

```powershell
docker compose --env-file ../.env -f compose.yaml up -d --wait
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

Use one worker because the job queue and route cache live in process memory. [Health](http://127.0.0.1:8765/health) checks API responsiveness only. Explore endpoints in [Swagger UI](http://127.0.0.1:8765/docs).

Password reset uses `TRAVEL_SMTP_HOST` and `TRAVEL_SMTP_FROM`. Optional settings include `TRAVEL_SMTP_PORT`, `TRAVEL_SMTP_MODE` (starttls or ssl), `TRAVEL_SMTP_USER` and `TRAVEL_SMTP_PASSWORD`. For local tests, point `TRAVEL_RESET_OUTBOX` at a private directory.

## Data and maintenance

| Service | Local port | Responsibility |
| --- | ---: | --- |
| PostgreSQL | 5433 | Accounts, sessions, saved conversations and trips. [Alembic migrations](migrations/) manage the schema. |
| MongoDB | 27017 | The travel_assistant database stores place profiles, label definitions and assignments. |
| Typesense | 8108 | Searches names, aliases, addresses, areas and keywords. MongoDB supplies the records by ID. |

The [snapshot](data/) contains one MongoDB Extended JSON document per line. Restore all three files from the same export.

- `pois.mongo.jsonl` contains coordinates, prices and rooms. Preserve POI IDs and room IDs when editing records.
- `labels.mongo.jsonl` contains base and runtime definitions. Group members explain dish categories to the agents.
- `tags.mongo.jsonl` connects labels to places, rooms and dishes. Filters read direct assignments, so menu changes require reviewing both dish and group tags.

Pause writes before exporting because the script reads collections sequentially. Use a separate PostgreSQL backup for account and trip data.

```powershell
.\.venv\Scripts\python.exe scripts/export_mongo.py --out .\backup
```

Run the search setup script again after place or boundary changes. It checks record counts before switching the `travel_poi_names` alias. Restart the API after editing base labels or boundaries to refresh cached data.

## Tests

Start PostgreSQL first. Account and conversation tests migrate temporary schemas and clean them up after each test.

```powershell
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s . -t .
```

See [experiments](../experiments/README.md) for end-to-end evaluation.
