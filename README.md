# Dạo Sài Gòn | Multi-Agent Travel Assistant

Dạo Sài Gòn is an Android travel assistant for Ho Chi Minh City. Travelers can ask questions in Vietnamese, find places that meet their requirements, and turn the results into a day-by-day itinerary. They can then change the plan in chat or edit the route on a map.

## A trip in three turns

The following example is translated into English.

1. **Find places.** “Show me three cafés within 2 km of Ben Thanh Market.”
2. **Explore a result.** “What time does the second café open on Saturday?”
3. **Plan a visit.** “Include that café and Independence Palace in a one-day trip for two on Saturday.”

The assistant uses the previous list to identify the café. If a name matches several branches, the traveler can select one before the dependent tasks continue.

## How the system works

```mermaid
flowchart TD
    App[Android app] --> API[FastAPI]
    API --> O[Context Manager and Orchestrator]
    O --> R[Recommendation]
    O --> G[Tour Guide]
    O --> P[Planning]
    R & G & P --> Cards[Task answers, maps and itineraries]
    Cards --> App
```

| Component | Responsibility |
| --- | --- |
| Context Manager | Tracks previous results, trip constraints and unresolved questions within a conversation. |
| Orchestrator | Splits a message into tasks and selects the places each dependent task needs. |
| Recommendation | Filters and ranks restaurants, cafés, attractions and accommodation. |
| Tour Guide | Resolves place names and branches, answers questions and asks for clarification when needed. |
| Planning | Converts trip requirements into constraints and schedules visits with OR-Tools CP-SAT. |

Gemini interprets requests and writes explanations. The backend checks filters and schedules against the place catalog. The app displays each task's answer in a separate card, so users can inspect a map or edit a route directly.

## Run locally

1. Follow the [backend setup](backend/README.md) to configure the environment, start PostgreSQL, MongoDB and Typesense, import the catalog and start FastAPI.
2. Follow the [Android setup](frontend/README.md) to build the Expo app and connect it to the API.
3. Open a new chat or explore the bundled itinerary to compare routes.

The catalog covers Ho Chi Minh City. Prices, opening hours and travel times are estimates based on available data. The app does not confirm reservations or live availability.

## Evaluation

The backend passed **276 of 300 cases (92%)** across 405 user messages in a project-built Vietnamese benchmark. Each conversation counts once and passes only if every turn passes the programmatic checks.

| Suite | Cases passed | Pass rate |
| --- | ---: | ---: |
| [Single agent](experiments/E2E_benchmark/single_agent/result/summary.json) | 116/120 | 96.67% |
| [Multi-task](experiments/E2E_benchmark/multi_task/README.md) | 114/130 | 87.69% |
| [Multi-turn](experiments/E2E_benchmark/multi_turn/README.md) | 46/50 | 92.00% |

The [evaluation guide](experiments/README.md) explains the scoring rules, revisions after review and separate LLM assessments of answer quality. The benchmark exercises the backend directly and excludes the Android UI.
