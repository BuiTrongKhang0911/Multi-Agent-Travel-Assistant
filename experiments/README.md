# Travel Assistant benchmarks

Two experiments answer different questions. The **E2E evaluation** measures how often the backend handles a complete request or conversation correctly. The **[Planning comparison](#planning-comparison)** measures itinerary quality on 150 tasks drawn from those same runs. The comparison reuses cases and does not increase the E2E sample size.

[Dataset design](#dataset-design) ? [Metrics](#metrics) ? [Run the benchmarks](#run-the-benchmarks) ? [Verify saved scores](#inspect-and-reproduce-a-score)

These benchmarks run the backend pipeline directly. Each case starts a fresh conversation. Single-agent cases test one specialist through the router. Multi-task cases also test routing and place handoffs within the same turn. The [multi-turn suite](E2E_benchmark/multi_turn/README.md) adds 50 conversations with 155 messages to test context across turns. None of these suites tests the Android UI.

## Published E2E results

| Suite | Designed | Scored | Passed | Failed | Pass rate among scored cases |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Single agent](E2E_benchmark/single_agent/result/summary.json) | 120 | 120 | 116 | 4 | 96.67% |
| [Multi-task](E2E_benchmark/multi_task/result/summary.json) | 130 | 130 | 114 | 16 | 87.69% |
| [Multi-turn](E2E_benchmark/multi_turn/result/summary.json) | 50 | 50 | 46 | 4 | 92.00% |
| **Total** | **300** | **300** | **276** | **24** | **92.00%** |

Each case has equal weight. A multi-turn case passes only if all turns pass. The 300 cases contain 405 user messages. The [multi-turn report](E2E_benchmark/multi_turn/README.md) documents the corrected question, the four remaining failures and two disputed judge decisions.

### Cases passed by difficulty

| Suite | Easy | Medium | Hard |
| --- | ---: | ---: | ---: |
| Single agent | 30/30 | 44/45 | 42/45 |
| Multi-task | 30/30 | 44/46 | 40/54 |
| Multi-turn | 15/15 | 18/20 | 13/15 |
| **All cases** | **75/75 (100%)** | **106/111 (95.50%)** | **95/114 (83.33%)** |

The hard multi-task group accounts for 14 of the 24 failed cases. Across all conversations, 144 of 155 individual turns passed. A failure early in a conversation can affect later references, so the headline rate counts each conversation once.

After reviewing the initial run, we updated the scorer to accept equivalent split Tour Guide answers. This changed two cases from failed to passed (112 to 114) using the same outputs and judgments.

A pass is determined by code. Answer Correctness and Groundedness are separate measures of the text shown to users. A case can pass the structured checks and still receive a low answer score.

## Dataset design

| [Single-agent cases](E2E_benchmark/single_agent/cases.jsonl) | Easy | Medium | Hard | Total |
| --- | ---: | ---: | ---: | ---: |
| Recommendation | 10 | 15 | 15 | 40 |
| Tour Guide | 10 | 10 | 10 | 30 |
| Planning | 10 | 20 | 20 | 50 |
| Total | 30 | 45 | 45 | 120 |

- **Recommendation** uses 0–1, 2–3 or at least 4 conditions. Required and excluded labels count separately. An OR group counts once. Geography, time, price, star rating and capacity each count as filters. POI type and requested count are separate.
- **Tour Guide** takes the harder of identification and answer content. Canonical names and contact details are easy. Unaccented names, opening hours, costs and visit duration are medium. Misspellings, branch selection by address and detailed explanations are hard. The suite includes 23 matches, 4 ambiguous requests and 3 missing places.
- **Planning** uses 1–2, 5–6 or 7–10 mandatory constraints beyond the core trip details. The 50 cases include 48 feasible trips and 2 deliberate conflicts.
- **Runtime labels** with independent reference sets appear in hard cases. Two recommendation cases cover delivery and air conditioning. Eight planning cases check air conditioning at room level. A run may reuse labels created earlier.

The [multi-task suite](E2E_benchmark/multi_task/README.md) combines these difficulty levels with dependency structures. Easy cases have two independent tasks. Medium cases have three independent tasks or two linked tasks. Hard cases connect three specialists through chains, branches or joins.

### Multi-turn difficulty

| Level | Conversations | Turns per conversation | Total turns |
| --- | ---: | ---: | ---: |
| Easy | 15 | 2 | 30 |
| Medium | 20 | 3 | 60 |
| Hard | 15 | 4 or 5 | 65 |

Each new request follows the specialist or multi-task criteria for its level. A follow-up can be brief even in a hard case. For example, selecting the second branch requires the assistant to recover the pending lookup and retain the earlier search constraints. The [conversation set](E2E_benchmark/multi_turn/cases.jsonl) also tests corrections after failed lookups, itinerary edits, topic switches and references across agents.

## Metrics

The [scorers](metrics/) join cases to gold by case ID. The pipeline receives the query and benchmark clock. Gold, difficulty and feature annotations stay with the evaluator.

| Metric | Single | Multi-task | Multi-turn |
| --- | ---: | ---: | ---: |
| Recommendation requirement coverage | 97.50% | 96.63% | 96.64% |
| Recommendation precision | 97.50% | 96.31% | 96.27% |
| Tour Guide exact match | 96.67% | 95.37% | 94.81% |
| Planning DR | 100% | 100% | 93.94% |
| Planning EPR micro / macro | 100% / 100% | 100% / 100% | 93.94% / 93.94% |
| Planning LPR micro / macro | 99.26% / 95.83% | 98.81% / 93.14% | 91.98% / 90.91% |
| Planning C-LPR | 99.26% | 98.81% | 91.98% |
| Planning FPR | 95.83% | 93.14% | 90.91% |

**Recommendation.** Precision is the fraction of returned POIs satisfying the requirements. Coverage is the fraction of requirement groups satisfied across all returned POIs. Both are averaged over cases and score zero for empty lists. Count is checked only when specified. Room or ticket conditions must hold on the same option. Passing also requires consistent selections and unique IDs.

**Tour Guide.** Exact match requires the expected status, ID set and result cardinality without duplicates. Ambiguous and missing-place responses each require one lookup result.

**Planning.** DR is the fraction of feasible cases with a delivered plan. EPR checks environmental rules, such as opening hours. LPR checks user constraints. Micro counts individual checks. Macro counts cases passing every check in the group. C-LPR credits satisfied user constraints only in environmentally valid plans, divided by all user constraints across feasible cases. FPR requires both groups to pass. The three suites include 48, 102 and 33 feasible planning tasks respectively. The first two suites separately report two and four detected conflicts.

### Answer evaluation

| Suite | Branch | Reviews | AC | Groundedness |
| --- | --- | ---: | ---: | ---: |
| Single | Recommendation | 40 | 95.00% | 97.40% |
| Single | Tour Guide | 30 | 90.00% | 98.50% |
| Multi-task | Recommendation | 104 | 90.38% | 97.73% |
| Multi-task | Tour Guide | 108 | 91.67% | 96.90% |
| Multi-turn | Recommendation | 67 | 94.03% | 97.01% |
| Multi-turn | Tour Guide | 77 | 93.51% | 98.16% |

Two expected Tour Guide tasks were missing in the multi-turn run. Their turns failed and there were no responses to send for review.

[Branch-specific judges](metrics/final_answer.py) receive the task question, displayed answer, programmatic checks and selected POI evidence. Recommendation includes the selected price and relevant options. Tour Guide uses place facts for matches, names and addresses for ambiguous choices, and lookup status for missing places. Raw gold stays outside the judge prompt.

Answer Correctness (AC) is 1 only when both the code checks and the answer review pass. Groundedness measures the fraction of supported claims per answer. A valid empty claim list scores zero. Planning uses programmatic checks only.

## Planning comparison

The [comparison cohort](planning_basline/README.md) contains **150 delivered Planning tasks** from the E2E reports, with 48 from Single and 102 from Multi-task. Six intentional conflicts and two upstream skips were excluded. There are 133 distinct request strings. The reference system's delivery rate is therefore conditional on selection.

| Method | Easy | Medium | Hard | Passed | FPR |
| --- | ---: | ---: | ---: | ---: | ---: |
| [ReAct one-shot](planning_basline/React_one-shot/result/summary.json) | 11/30 | 2/54 | 0/66 | 13/150 | 8.67% |
| [LLM-Modulo](planning_basline/LLM_Modulo/result/summary.json) | 13/30 | 3/54 | 0/66 | 16/150 | 10.67% |
| [Planning with DSL and CP-SAT](planning_basline/manifest.json) | 30/30 | 53/54 | 58/66 | 141/150 | 94.00% |

ReAct submits its first finished itinerary. LLM-Modulo can revise a proposal using feasibility feedback. The reference pipeline translates the request into a constraint specification and solves it with CP-SAT. All three methods use the same Planning metrics. The [full comparison](planning_basline/README.md#published-results) reports feasibility and request satisfaction for each method. The scores measure each planning method as a whole.

## Run the benchmarks

### First-time setup

Use Python 3.12 and PowerShell from the repository root. The following setup installs the backend packages and verifies the five frozen input files. Offline checks and Planning baselines read the files directly. Live E2E runs also require Docker Compose.

```powershell
python -m venv backend/.venv
.\backend\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt
python -B experiments/data/verify.py
```

### E2E

The runner uses Gemini 3.5 Flash Lite and a fixed benchmark clock of 2026-11-25 09:00 UTC+7. The mobile app, API server and PostgreSQL are unnecessary for these tests.

Start Docker, copy the template once and fill in the Gemini keys. All three E2E runners use `experiments/E2E_benchmark/.env`. Label keys 1 and 2 also handle Recommendation and Tour Guide judgments. Keys 3 to 5 are optional.

```powershell
if (!(Test-Path experiments/E2E_benchmark/.env)) {
    Copy-Item experiments/E2E_benchmark/.env.example experiments/E2E_benchmark/.env
}
docker compose -f experiments/compose.yaml up -d --wait
```

[Benchmark Compose](compose.yaml) hosts MongoDB on localhost port 27019 and Typesense on port 18108 with dedicated volumes. The runners read the published ports and local Typesense key directly from Compose. The key is public and intended only for local experiments. Each suite seeds a private database and search index from [the frozen snapshot](data/README.md). To stop the services, run `docker compose -f experiments/compose.yaml down`. Keep the volumes for resume.

Each E2E runner processes one case at a time. Multi-turn conversations also run one turn at a time. Within a case, the backend schedules independent tasks and label workers concurrently, waits for dependencies and runs at most one Planning task at a time. Published single-agent scores came from the earlier parallel runner. Each suite keeps the authors' results in `result/` and writes local comparisons to `runs/summary.json`, `runs/cases/` and `runs/cache/`. Git ignores these local runs.

```powershell
python -B -X utf8 experiments/E2E_benchmark/single_agent/run.py --resume
python -B -X utf8 experiments/E2E_benchmark/multi_task/run.py --resume
python -B -X utf8 experiments/E2E_benchmark/multi_turn/run.py --resume
```

Use `--dry-run` to validate inputs without model calls, `--limit 3` for a small run or `--case single_001` to select a case. With `--no-judge`, the pipeline still calls Gemini. Resume reuses compatible answers and judgments, including completed failures. Use a fresh output directory with `--out` for an independent run.

### Planning baselines

Copy the separate template once and fill in the five Gemini keys before launching either method. Each command runs five parallel batches of 30 cases. Run the two commands in sequence to avoid competing for the same keys.

```powershell
if (!(Test-Path experiments/planning_basline/.env)) {
    Copy-Item experiments/planning_basline/.env.example experiments/planning_basline/.env
}
# Fill in the keys before continuing.
python -B -X utf8 experiments/planning_basline/React_one-shot/run.py --resume
python -B -X utf8 experiments/planning_basline/LLM_Modulo/run.py --resume
```

For a smoke test, append `--batch 1 --limit 1`. Each method keeps its own `runs/cases/` checkpoints and writes `runs/summary.json` once all 150 cases finish. The baseline directory is spelled `planning_basline` in this repository.

## Inspect and reproduce a score

Open a [single-agent case](E2E_benchmark/single_agent/result/cases/single_001.json) or a [multi-task case](E2E_benchmark/multi_task/result/cases/multi_001.json). Each export includes routing, task outputs, available planner artifacts, judgments and scores. Local caches are excluded from Git.

```powershell
python -B -X utf8 experiments/E2E_benchmark/single_agent/export_single.py --verify
python -B -X utf8 experiments/E2E_benchmark/multi_task/export_cases.py --verify
python -B -X utf8 experiments/planning_basline/build.py --verify
```

The two E2E exporters recompute scores using saved judgments without requesting new answers. The Planning build check verifies the cohort and regrades the 150 reference plans. It does not generate baseline predictions. By default, the E2E exporters read the published results in verification mode. To check a completed local E2E run, also supply `--out` with its `runs/` path. Exporting from cache without `--verify` targets local runs only.
